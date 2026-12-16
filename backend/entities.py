"""Published, file-local entity index. Scientific values stay in immutable files."""
import csv
import base64
import datetime as dt
import decimal
import hashlib
import io
import json
import math
import re
import unicodedata
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy import JSON, BigInteger, ForeignKey, String, Text, case, delete, func, insert, or_, select, tuple_
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, Dataset, File, Version, VersionFile, now
from .storage import safe_path


class FileIndex(Base):
    __tablename__ = 'entity_indexes'
    file_id: Mapped[str] = mapped_column(ForeignKey('files.id'), primary_key=True)
    indexed_at: Mapped[str] = mapped_column(String(50), default=now)
    mapped_rows: Mapped[int] = mapped_column(BigInteger)
    total_rows: Mapped[int] = mapped_column(BigInteger)
    subset: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(80))
    # The original header order is required for random access to delimited files.
    header: Mapped[list] = mapped_column(JSON)
    mapping: Mapped[dict] = mapped_column(JSON)


class Term(Base):
    __tablename__ = 'entity_terms'
    file_id: Mapped[str] = mapped_column(ForeignKey('files.id'), primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    term_key: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    prefix: Mapped[str] = mapped_column(String(192), index=True)
    label: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(20))


class Evidence(Base):
    __tablename__ = 'entity_evidence'
    entity_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    file_id: Mapped[str] = mapped_column(ForeignKey('files.id'), primary_key=True, index=True)
    row_number: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Text stores (byte offset, byte count). Parquet stores (row group, row in group).
    offset: Mapped[int] = mapped_column(BigInteger)
    length: Mapped[int] = mapped_column(BigInteger)
    record_id: Mapped[str] = mapped_column(Text)
    property_key: Mapped[str] = mapped_column(Text)
    basis: Mapped[str] = mapped_column(String(30))


# Only full names are automatic identity keys. A bare abbreviation stays separate.
_NAMES = (
    ('Polystyrene', '聚苯乙烯', 'poly(styrene)', 'PS'),
    ('Polyethylene', '聚乙烯', 'poly(ethylene)', 'PE'),
    ('Polypropylene', '聚丙烯', 'poly(propylene)', 'PP'),
    ('Polyvinyl chloride', '聚氯乙烯', 'poly(vinyl chloride)', 'PVC'),
    ('Polyethylene terephthalate', '聚对苯二甲酸乙二醇酯', 'poly(ethylene terephthalate)', 'PET'),
    ('Polymethyl methacrylate', '聚甲基丙烯酸甲酯', 'poly(methyl methacrylate)', 'PMMA'),
)
_MAX_RECORD = 2 * 1024 * 1024
_FORMATS = {'.csv', '.tsv', '.jsonl', '.ndjson', '.parquet'}
_AUTO_PARQUET_ROWS = 250_000
_AUTO_PARQUET_BYTES = 128 * 1024 * 1024
_FIELDS = {
    'name': ('polymer_name', 'polymer', 'polymer name', '聚合物名称', '聚合物', '聚合物名'),
    'structure': ('psmiles', 'polymer_smiles', 'smiles_polymer', 'bigsmiles', 'smiles'),
    'aliases': ('aliases', 'alias', 'synonyms', '别名'),
    'record_id': ('record_id', 'sample_id', 'polymer_id', 'id'),
    'property': ('property', 'property_name', 'property type', '物性'),
}


def _fold(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


_FULL = {_fold(name): group for group in _NAMES for name in group[:-1]}


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _prefix(value):
    # Hex keeps the prefix range independent of punctuation and SQL wildcards.
    return value.encode()[:96].hex()


def _text(value):
    if value is None:
        return ''
    if not isinstance(value, (str, int, float)) or '\x00' in str(value) or len(str(value)) > 8192:
        raise ValueError('Invalid identity field')
    return str(value).strip()


def _identity(row, mapping, dataset_id):
    def value(key):
        return _text(row.get(mapping[key])) if key in mapping else ''

    name, structure, key = value('name'), value('structure'), value('entity_key')
    if not (name or structure or key):
        return None
    folded = _fold(name)
    group = _FULL.get(folded)
    # Only explicit identifiers may override conflicting structural representations.
    if key:
        identity, basis = key, 'declared'
    elif structure:
        identity, basis = structure, 'structure'
    elif group:
        identity, basis = group[0], 'dictionary'
    elif re.fullmatch(r'[A-Za-z]{1,5}', name):
        identity, basis = dataset_id + ':' + folded, 'candidate'
    else:
        identity, basis = folded, 'name'
    eid = _digest('atlas:1:' + basis + ':' + identity)
    labels = []
    if name:
        labels.append(('candidate' if basis == 'candidate' else 'name', name))
    if key:
        labels.append(('alias', key))
    if structure:
        labels.append(('structure', structure))
    if group:
        labels.extend(('alias', a) for a in group)
    if 'aliases' in mapping:
        raw = row.get(mapping['aliases'])
        aliases = raw if isinstance(raw, list) else re.split(r'[;|；]', _text(raw))
        if len(aliases) > 64:
            raise ValueError('Too many aliases')
        labels.extend(('alias', _text(a)) for a in aliases if _text(a))
    return eid, basis, labels, value('record_id'), _fold(value('property'))


class _Lines:
    """Bounded binary reader. csv.reader may consume several lines per record."""
    def __init__(self, stream):
        self.stream = stream
        self.start = 0

    def __iter__(self):
        return self

    def __next__(self):
        left = _MAX_RECORD - (self.stream.tell() - self.start)
        data = self.stream.readline(left + 1)
        if not data:
            raise StopIteration
        if len(data) > left:
            raise ValueError('Record exceeds indexable size')
        return data.decode('utf-8-sig' if self.start == 0 else 'utf-8')


def _rows(stream, ext):
    lines = _Lines(stream)
    if ext in ('.csv', '.tsv'):
        sample = stream.readline(8192).decode('utf-8-sig', 'replace')
        stream.seek(0)
        delimiter = '\t' if ext == '.tsv' else ';' if sample.count(';') > sample.count(',') else ','
        reader = csv.reader(lines, delimiter=delimiter, strict=True)
        header = next(reader, [])
        if not header or len(set(header)) != len(header):
            raise ValueError('Missing or duplicate columns')
        yield header
        while True:
            lines.start = stream.tell()
            values = next(reader, None)
            if values is None:
                return
            if values:
                yield lines.start, stream.tell() - lines.start, dict(zip(header, values, strict=True))
    else:
        first = True
        while True:
            lines.start = stream.tell()
            line = next(lines, None)
            if line is None:
                return
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError('JSON record must be an object')
                if first:
                    yield list(row)
                    first = False
                yield lines.start, stream.tell() - lines.start, row


def _columns(header, config):
    if config is None:
        by_name = {_fold(key): key for key in header}
        return {field: by_name[key] for field, keys in _FIELDS.items()
                if (key := next((k for k in keys if k in by_name), None)) is not None}
    if not isinstance(config, dict) or not config.keys() <= {*_FIELDS, 'entity_key', 'kind', 'subset'}:
        raise ValueError('Invalid entity mapping')
    if not all(isinstance(v, str) and v.strip() and len(v) <= 200 for v in config.values()):
        raise ValueError('Invalid column name')
    if len(config.get('kind', '')) > 80:
        raise ValueError('Invalid kind')
    if not any(k in config for k in ('name', 'structure', 'entity_key')):
        raise ValueError('Expected name, structure or entity_key column')
    if any(v not in header for k, v in config.items() if k not in ('kind', 'subset')):
        raise ValueError('Declared columns are missing')
    return config


def _parquet(stream):
    import pyarrow.parquet as pq
    return pq.ParquetFile(stream, thrift_string_size_limit=8_000_000,
                          thrift_container_size_limit=1_000_000, pre_buffer=False)


def _parquet_batches(table, group, columns=None):
    # Bound the number of decoded rows, especially on wide, array-valued DFT inputs.
    info = table.metadata.row_group(group)
    width = max(1, info.total_byte_size // max(1, info.num_rows))
    size = max(1, min(512, _MAX_RECORD // width))
    for batch in table.iter_batches(batch_size=size, row_groups=[group], columns=columns, use_threads=False):
        if batch.nbytes > 32 * 1024 * 1024:
            raise ValueError('Oversized Parquet batch')
        yield batch


def _parquet_rows(table, mapping):
    columns = sorted({v for k, v in mapping.items() if k not in ('subset', 'kind')})
    for group in range(table.num_row_groups):
        position = 0
        for batch in _parquet_batches(table, group, columns):
            if not set(columns) <= set(batch.schema.names):
                raise ValueError('Missing Parquet mapping column')
            for i in range(len(batch)):
                yield group, position, {key: batch.column(key)[i].as_py() for key in columns}
                position += 1
        if position != table.metadata.row_group(group).num_rows:
            raise ValueError('Incomplete Parquet row group')


def _store(s, terms, evidence):
    if evidence:
        dialect = postgresql if s.get_bind().dialect.name == 'postgresql' else sqlite
        s.execute(dialect.insert(Term.__table__).on_conflict_do_nothing(), list(terms.values()))
        if s.get_bind().dialect.driver == 'psycopg':
            # Use the caller's transaction. No extra connection or commit may expose a partial file.
            dbapi = s.connection().connection.driver_connection
            with dbapi.cursor() as cur, cur.copy(
                'COPY entity_evidence (file_id, entity_id, row_number, "offset", length, '
                'record_id, property_key, basis) FROM STDIN'
            ) as stream:
                for row in evidence:
                    stream.write_row((row['file_id'], row['entity_id'], row['row_number'], row['offset'],
                                      row['length'], row['record_id'], row['property_key'], row['basis']))
        else:
            s.execute(insert(Evidence.__table__), evidence)
        terms.clear()
        evidence.clear()


def _index(s, d, f, root, config, ext, row_limit=None):
    with ExitStack() as stack:
        stream = stack.enter_context(safe_path(root, f.storage_path).open('rb'))
        if ext == '.parquet':
            if config is None and f.size > _AUTO_PARQUET_BYTES:
                return None
            table = stack.enter_context(_parquet(stream))
            if config is None and table.metadata.num_rows > _AUTO_PARQUET_ROWS:
                return None
            header = table.schema_arrow.names
            if not header or len(set(header)) != len(header):
                raise ValueError('Missing or duplicate Parquet columns')
        else:
            rows = _rows(stream, ext)
            header = next(rows, [])
        mapping = _columns(header, config)
        if not any(k in mapping for k in ('name', 'structure', 'entity_key')):
            return None
        if ext == '.parquet':
            rows = _parquet_rows(table, mapping)
        kind, subset = 'table', 'default'
        batch_table = Base.metadata.tables.get('batch_files')
        if batch_table is not None:
            bf = batch_table.c
            meta = s.execute(select(bf.kind, bf.subset).where(bf.file_id == f.id)).first()
            if meta:
                kind, subset = meta
        for table in (Term, Evidence, FileIndex):
            s.execute(delete(table).where(table.file_id == f.id))
        terms, evidence = {}, []
        mapped = total = 0
        for total, (offset, length, row) in enumerate(rows, 1):
            if row_limit is not None and total > row_limit:
                raise HTTPException(413, 'Row budget exceeded. Rolled back the current file')
            item = _identity(row, mapping, d.id)
            if item is None:
                continue
            entity_id, basis, labels, record_id, prop = item
            mapped += 1
            for role, label in labels:
                structural = role == 'structure'
                normalized = label if structural else _fold(label)
                term_key = _digest(('s:' if structural else 'n:') + normalized)
                terms.setdefault((entity_id, term_key), dict(entity_id=entity_id, file_id=f.id,
                    term_key=term_key, prefix='' if structural else _prefix(normalized), label=label, role=role))
            evidence.append(dict(file_id=f.id, entity_id=entity_id, row_number=total, offset=offset,
                length=length, record_id=record_id or str(total), property_key=prop, basis=basis))
            if len(evidence) >= 500 or len(terms) >= 1000:
                _store(s, terms, evidence)
        _store(s, terms, evidence)
        if config is not None and mapped == 0:
            raise ValueError('No indexable identities')
        index = FileIndex(file_id=f.id, total_rows=total, mapped_rows=mapped, header=header,
                          mapping=mapping, kind=mapping.get('kind', kind), subset=mapping.get('subset', subset))
        s.add(index)
        s.flush()
        return index


def index_file(s, d, f, root, mapping=None, *, row_limit=None):
    """Index one immutable file inside the caller's transaction, never a directory."""
    if not f.id or f.dataset_id != d.id:
        raise ValueError('Expected a persisted file of this dataset')
    ext = Path(f.path).suffix.lower()
    extra = d.extra or {}
    configs = extra.get('entity_mappings', {})
    if not isinstance(configs, dict):
        raise HTTPException(422, 'Expected entity_mappings keyed by file path')
    if mapping is None:
        mapping = configs.get(f.path)
    if ext not in _FORMATS:
        if mapping is not None:
            raise HTTPException(422, 'Provide a tabular sidecar for non-tabular files')
        return None
    if mapping is None:
        mapping = extra.get('entity_mapping')
    try:
        with s.begin_nested():
            return _index(s, d, f, root, mapping, ext, row_limit)
    except (ValueError, csv.Error, RecursionError) as exc:
        if mapping is not None:
            raise HTTPException(422, f'Invalid entity mapping or data in {f.path}') from exc
        # Optional auto-detection cannot reject unrelated data or expose partial results.
        return None


def _published(stmt, table, revision=None):
    """Resolve a file through its published manifest, never through a draft."""
    return (stmt.select_from(table).join(File, table.file_id == File.id)
            .join(Dataset, Dataset.id == File.dataset_id)
            .join(Version, (Version.dataset_id == Dataset.id) &
                  (Version.version == (revision if revision else Dataset.version)))
            .join(VersionFile, (VersionFile.version_id == Version.id) & (VersionFile.file_id == File.id)))


def _coverage(s, dataset_id=None, revision=None):
    files = (select(func.sum(Version.file_count)).select_from(Dataset)
             .join(Version, Version.dataset_id == Dataset.id)
             .where(Version.version == (revision if revision else Dataset.version)))
    indexes = _published(select(func.count(), func.max(FileIndex.indexed_at),
        func.sum(FileIndex.mapped_rows), func.sum(FileIndex.total_rows)), FileIndex, revision)
    if dataset_id:
        files = files.where(Dataset.id == dataset_id)
        indexes = indexes.where(Dataset.id == dataset_id)
    count, last, mapped, rows = s.execute(indexes).one()
    total = s.scalar(files) or 0
    return dict(indexed_files=count, total_files=total, unmapped_files=total - count,
                indexed_at=last, mapped_rows=mapped or 0, total_rows=rows or 0)


def _summaries(s, hits):
    if not hits:
        return []
    ids = list(hits)
    terms = _published(select(Term.entity_id, Term.role, Term.label), Term).where(Term.entity_id.in_(ids))
    counts = _published(select(Evidence.entity_id, Dataset.id, Dataset.slug, Dataset.name,
                                Version.version, func.count()), Evidence).where(Evidence.entity_id.in_(ids))
    labels = {eid: {} for eid in ids}
    sources = {eid: [] for eid in ids}
    for eid, role, label in s.execute(terms.distinct().order_by(Term.label)):
        labels[eid].setdefault(role, []).append(label)
    for eid, dataset_id, slug, name, revision, n in s.execute(counts.group_by(
            Evidence.entity_id, Dataset.id, Dataset.slug, Dataset.name, Version.version).order_by(Dataset.slug)):
        sources[eid].append(dict(id=dataset_id, slug=slug, name=name, revision=revision, record_count=n))
    result = []
    for eid, match in hits.items():
        if not sources[eid]:
            continue
        roles = labels[eid]
        names = list(dict.fromkeys(label for role in ('name', 'candidate', 'alias') for label in roles.get(role, [])))
        structures = roles.get('structure', [])
        result.append(dict(id=eid, name=names[0] if names else structures[0], aliases=names[1:],
                           structure=structures[0] if structures else '', structures=structures,
                           match=match, ambiguous='candidate' in roles or match == 'prefix',
                           datasets=sources[eid], dataset_count=len(sources[eid]),
                           record_count=sum(ds['record_count'] for ds in sources[eid])))
    return result


def _search(s, q, page, page_size):
    text = _fold(q)
    if not text or '\x00' in q:
        raise HTTPException(422, 'A non-empty search term is required')
    exact = Term.term_key.in_([_digest('n:' + text), _digest('s:' + q.strip())])
    conditions = [exact]
    if len(text.encode()) <= 96:
        prefix = _prefix(text)
        conditions.append((Term.prefix >= prefix) & (Term.prefix < prefix + 'g'))
    if text in _FULL:
        abbreviation = _fold(_FULL[text][-1])
        conditions.append((Term.term_key == _digest('n:' + abbreviation)) & (Term.role == 'candidate'))
    rank = case((Term.role == 'candidate', 4), (~exact, 3), (Term.role == 'name', 0),
                (Term.role == 'alias', 1), else_=2)
    found = _published(select(Term.entity_id, func.min(rank).label('rank')), Term).where(
        or_(*conditions)).group_by(Term.entity_id).subquery()
    total = s.scalar(select(func.count()).select_from(found))
    stmt = select(found).order_by(found.c.rank, found.c.entity_id).offset((page - 1) * page_size).limit(page_size)
    kinds = ('name', 'alias', 'structure', 'prefix', 'candidate')
    items = _summaries(s, {eid: kinds[priority] for eid, priority in s.execute(stmt)})
    for item in items:
        item.pop('datasets')
    return dict(items=items, page=page, page_size=page_size, total=total, coverage=_coverage(s))


def _values(stream, f, idx, hit):
    stream.seek(hit.offset)
    data = stream.read(hit.length)
    if len(data) != hit.length:
        raise ValueError('Truncated source')
    text = data.decode('utf-8-sig')
    ext = Path(f.path).suffix.lower()
    if ext in ('.csv', '.tsv'):
        stream.seek(0)
        sample = stream.readline(8192)
        delimiter = '\t' if ext == '.tsv' else ';' if sample.count(b';') > sample.count(b',') else ','
        row = next(csv.reader(io.StringIO(text, newline=''), delimiter=delimiter))
        return dict(zip(idx.header, row, strict=True))
    values = json.loads(text)
    json.dumps(values, allow_nan=False)
    return values


def _json_value(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (dt.timedelta, decimal.Decimal)):
        return str(value)
    if isinstance(value, bytes):
        return {'base64': base64.b64encode(value).decode('ascii')}
    if isinstance(value, dict):
        return {k: _json_value(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(v) for v in value]
    return value


class _ParquetReader:
    """Page rows arrive in file order. Decode each requested group at most once."""
    def __init__(self, table):
        self.table = table
        self.group = None

    def read(self, group, position):
        if self.group != group:
            self.group = group
            self.batches = _parquet_batches(self.table, group)
            self.start = 0
            self.batch = next(self.batches)
        while position >= self.start + len(self.batch):
            self.start += len(self.batch)
            self.batch = next(self.batches)
        row = self.batch.slice(position - self.start, 1)
        if row.nbytes > _MAX_RECORD:
            raise ValueError('Oversized Parquet evidence row')
        return _json_value(row.to_pylist()[0])


def _records(s, root, eid, limit, cursor, kind, prop, dataset_id, revision):
    stmt = _published(select(Evidence, FileIndex, File, Dataset.slug, Dataset.name, Version.version),
                      Evidence, revision).join(FileIndex, FileIndex.file_id == Evidence.file_id)
    stmt = stmt.where(Evidence.entity_id == eid)
    if dataset_id:
        stmt = stmt.where(Dataset.id == dataset_id)
    # Bind cursors to the selected index generation and filters to avoid silent page drift.
    metadata = stmt.with_only_columns(FileIndex.file_id, FileIndex.indexed_at, Version.version,
                                      FileIndex.header, FileIndex.kind).group_by(
                                          FileIndex.file_id, Version.version).order_by(FileIndex.file_id)
    meta = s.execute(metadata).all()
    if not meta:
        raise HTTPException(404, 'Entity not found in this published scope')
    snapshot = _digest(json.dumps([eid, kind, prop, dataset_id, revision, [r[:3] for r in meta]]))
    if kind:
        stmt = stmt.where(FileIndex.kind == kind)
    if prop:
        wide = [r.file_id for r in meta if any(_fold(key) == _fold(prop) for key in r.header)]
        stmt = stmt.where(or_(Evidence.property_key == _fold(prop),
                             (Evidence.property_key == '') & Evidence.file_id.in_(wide)))
    total = s.scalar(stmt.with_only_columns(func.count(Evidence.row_number)))
    if cursor:
        parts = cursor.split('.')
        if len(parts) != 3 or not re.fullmatch('[0-9]{1,18}', parts[2]):
            raise HTTPException(422, 'Invalid cursor')
        if parts[0] != snapshot:
            raise HTTPException(409, 'Index or filters changed. Restart pagination.')
        stmt = stmt.where(tuple_(Evidence.file_id, Evidence.row_number) > (parts[1], int(parts[2])))
    rows = s.execute(stmt.order_by(Evidence.file_id, Evidence.row_number).limit(limit + 1)).all()
    items, remaining = [], 4 * 1024 * 1024
    with ExitStack() as stack:
        current_file = None
        for hit, idx, f, slug, name, rev in rows[:limit]:
            try:
                if current_file != f.id:
                    stack.close()
                    current_file = f.id
                    stream = stack.enter_context(safe_path(root, f.storage_path).open('rb'))
                    reader = (_ParquetReader(stack.enter_context(_parquet(stream)))
                              if Path(f.path).suffix.lower() == '.parquet' else None)
                if reader:
                    values = reader.read(hit.offset, hit.length)
                    size = len(json.dumps(values, allow_nan=False, ensure_ascii=False).encode())
                    locator = {'row_group': hit.offset, 'row_in_group': hit.length}
                else:
                    values = _values(stream, f, idx, hit)
                    size = hit.length
                    locator = {'byte_offset': hit.offset, 'byte_length': hit.length}
                if size > remaining:
                    if not items:
                        raise HTTPException(413, 'Record exceeds response budget. Download the source file.')
                    break
                remaining -= size
            except (OSError, ValueError, TypeError, csv.Error, StopIteration) as exc:
                raise HTTPException(503, 'Source record unavailable') from exc
            args = urlencode(dict(tab='files', revision=rev, file=f.id, row=hit.row_number))
            items.append(dict(dataset_id=f.dataset_id, dataset_name=name, slug=slug, revision=rev,
                              path=f.path, file_id=f.id, row_number=hit.row_number, record_id=hit.record_id,
                              subset=idx.subset, kind=idx.kind, evidence=hit.basis, values=values, locator=locator,
                              source_url=f'/dataset/{quote(slug, safe="")}?{args}'))
    following = None
    if len(rows) > len(items):
        last = items[-1]
        following = f"{snapshot}.{last['file_id']}.{last['row_number']}"
    return dict(items=items, total=total, next_cursor=following, coverage=_coverage(s, dataset_id, revision))


def register(app, sessions, root, require, get_dataset_row, record_audit):
    @app.get('/api/v1/search')
    def search(q: str = Query(min_length=1, max_length=8192), scope: str = Query('entities', pattern='^entities$'),
               page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
        with sessions() as s:
            return _search(s, q, page, page_size)

    @app.get('/api/v1/entities/{entity_id}')
    def summary(entity_id: str):
        with sessions() as s:
            items = _summaries(s, {entity_id: 'id'})
            if not items:
                raise HTTPException(404, 'Entity not found')
            return {**items[0], 'coverage': _coverage(s)}

    @app.get('/api/v1/entities/{entity_id}/records')
    def records(entity_id: str, request: Request, limit: int = Query(50, ge=1, le=100),
                cursor: str = Query('', max_length=256), kind: str = Query('', max_length=80),
                prop: str = Query('', alias='property', max_length=200), dataset: str = '', revision: str = '',
                principal=Depends(require('read'))):
        if revision and not dataset:
            raise HTTPException(422, 'Specify dataset with revision')
        with sessions() as s:
            did = get_dataset_row(s, dataset).id if dataset else None
            result = _records(s, root, entity_id, limit, cursor, kind, prop, did, revision)
        record_audit(request, principal, 'entity.records', dataset_id=did,
                     detail={'entity_id': entity_id, 'rows': len(result['items']), 'revision': revision})
        return result
