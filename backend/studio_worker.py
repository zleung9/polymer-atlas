"""Short-lived Studio process. stdin/stdout are bounded JSON, not pickles."""
import csv
import io
import json
import math
import os
import re
import resource
import shlex
import sqlite3
import sys
import time


MAX_SCAN = 64 * 1024**2
MAX_RESPONSE = 4 * 1024**2
MAX_ROWS = 250_000
MAX_FIELDS = 128
MAX_ATOMS = 25_000

# Indices are atomic numbers. ColabFit's `elements` contains unique species only.
ELEMENTS = ('_ H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn '
            'Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba '
            'La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi '
            'Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds '
            'Rg Cn Nh Fl Mc Lv Ts Og').split()
OPOLY_FIELDS = ('atomic_numbers', 'positions', 'atomic_forces', 'energy', 'cell', 'cauchy_stress',
                'configuration_id', 'method', 'software', 'chemical_formula_hill')


class Problem(Exception):
    def __init__(self, message, status=422):
        self.message, self.status = message, status


def bounded(value, limit, message):
    if value > limit:
        raise Problem(message, 413)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise Problem('Non-finite numerical value')
    return number


def vector(value, lengths=(3,)):
    if value is None:
        return None
    if isinstance(value, str):
        value = value.split()
    if not isinstance(value, list):
        raise Problem('Expected a numeric vector')
    if value and isinstance(value[0], list):
        value = [v for row in value for v in vector(row)]
    if len(value) not in lengths:
        raise Problem('Unexpected vector length')
    return [finite(v) for v in value]


def atom(element, xyz, force):
    x, y, z = vector(xyz)
    return dict(element=str(element), x=x, y=y, z=z, force=vector(force))


def xyz_frame(comment, lines):
    # Extended XYZ uses Properties=name:type:width:... in arbitrary column order.
    meta = {}
    if '=' in comment:
        for token in shlex.split(comment):
            if '=' in token:
                key, value = token.split('=', 1)
                meta[key.lower()] = value
    fields = meta.get('properties', 'species:S:1:pos:R:3').split(':')
    if len(fields) % 3:
        raise Problem('Invalid XYZ Properties header')
    slices = {}
    width = 0
    for i in range(0, len(fields), 3):
        name, count = fields[i].lower(), int(fields[i + 2])
        if count <= 0 or name in slices:
            raise Problem('Invalid XYZ Properties declaration')
        slices[name] = slice(width, width + count)
        width += count
    position = slices.get('pos', slices.get('positions'))
    label = slices.get('species', slices.get('symbol'))
    force = slices.get('forces', slices.get('force'))
    if position is None or label is None:
        raise Problem('XYZ requires species and coordinates')
    atoms = []
    for line in lines:
        values = line.split()
        if len(values) < width:
            raise Problem('Incomplete XYZ atom record')
        atoms.append(atom(values[label][0], values[position], values[force] if force else None))
    return meta, atoms


def json_frame(obj):
    species = obj.pop('species', None) or obj.pop('symbols', None)
    positions = obj.pop('positions')
    forces = obj.pop('forces', [None] * len(positions))
    bounded(len(positions), MAX_ATOMS, 'Frame exceeds atom limit')
    atoms = [atom(*values) for values in zip(species, positions, forces, strict=True)]
    if not atoms:
        raise Problem('Empty configuration')
    return {k.lower(): v for k, v in obj.items()}, atoms


def opoly_configuration(obj):
    numbers = obj.pop('atomic_numbers', None)
    if not isinstance(numbers, list) or any(type(z) is not int or not 0 < z < len(ELEMENTS) for z in numbers):
        raise Problem('Invalid or missing atomic_numbers in OPoly26 configuration')
    bounded(len(numbers), MAX_ATOMS, 'Frame exceeds atom limit')
    obj['species'] = [ELEMENTS[z] for z in numbers]
    if obj.get('atomic_forces') is not None:
        obj['forces'] = obj.pop('atomic_forces')
    if obj.get('cauchy_stress') is not None:
        obj['stress'] = obj.pop('cauchy_stress')
    # A zero cell in an isolated structure has no drawable periodic box.
    # Keep the supplied matrix in metadata for provenance.
    cell = vector(obj.get('cell'), (9,))
    if cell and not any(cell):
        obj['lattice'] = None
    return json_frame(obj)


def frame(job):
    source = job['sources'][0]
    if source['format'] in {'parquet', 'json'}:
        index = job['index']
        if source['format'] == 'parquet':
            result = parquet_page(dict(sources=[source], page=index+1, page_size=1,
                                       adapter=job.get('adapter')), raw=True)
            rows, total = result['rows'], result['total']
        else:
            data = json_records(source)
            rows, total = data[index:index+1], len(data)
        if not rows:
            raise Problem('Frame index out of range', 404)
        decode = opoly_configuration if job.get('adapter') == 'opoly26' else json_frame
        meta, atoms = decode(rows[0])
        return configuration(index, index+1 < total, [], '', meta, atoms)
    is_json = source['format'] == 'jsonl'
    offsets = []
    with open(source['path'], 'rb') as stream:
        stream.seek(job['offset'])

        def read_line():
            line = stream.readline(MAX_RESPONSE + 1 if is_json else 65537)
            bounded(len(line), MAX_RESPONSE if is_json else 65536, 'Frame line too long')
            bounded(stream.tell() - job['offset'], MAX_SCAN, 'Frame too far from an indexed offset')
            return line

        def next_record():
            line = read_line()
            while line and not line.strip():
                line = read_line()
            return line

        for index in range(job['start'], job['index'] + 1):
            line = next_record()
            if not line:
                raise Problem('Frame index out of range', 404)
            current = index == job['index']
            if current or index % 64 == 0:
                offsets.append([index, stream.tell() - len(line)])
                if len(offsets) > 4096:
                    offsets = offsets[-2048:]
            if is_json:
                if current:
                    comment = ''
                    meta, atoms = json_frame(json.loads(line))
            else:
                count = int(line.decode('utf-8-sig'))
                if count < 1:
                    raise Problem('Empty XYZ frame')
                bounded(count, MAX_ATOMS, 'Frame exceeds atom limit')
                header = read_line()
                lines = []
                for _ in range(count):
                    row = read_line()
                    if not row:
                        raise Problem('Incomplete XYZ frame')
                    if current:
                        lines.append(row.decode('utf-8'))
                if current:
                    comment = header.decode('utf-8').strip()
                    meta, atoms = xyz_frame(comment, lines)
        end = stream.tell()
        has_next = bool(next_record())
        if has_next:
            offsets.append([index + 1, end])
    return configuration(index, has_next, offsets, comment, meta, atoms)


def configuration(index, has_next, offsets, comment, meta, atoms):
    return dict(index=index, has_next=has_next, offsets=offsets, atoms=atoms,
                comment=comment, metadata=meta,
                energy=finite(meta['energy']) if meta.get('energy') is not None else None,
                time=finite(meta['time']) if meta.get('time') is not None else None,
                lattice=vector(meta.get('lattice', meta.get('cell')), (9,)),
                stress=vector(meta.get('stress'), (6, 9)))


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def scalar(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, default=str, ensure_ascii=False, allow_nan=False)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, int) and not -(2**63) <= value < 2**63:
        return str(value)
    if isinstance(value, (str, int, float)) or value is None:
        return value
    return str(value)


_number = re.compile(r'[+-]?(?:0|[1-9][0-9]*)(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?')


def csv_value(value):
    if not value:
        return None
    if len(value) < 100 and _number.fullmatch(value):
        return scalar(float(value) if any(c in value for c in '.eE') else int(value))
    return value


def fields(names):
    bounded(len(names), MAX_FIELDS, 'Too many columns')
    if not names or any(not name or len(name) > 512 or '\x00' in name for name in names):
        raise Problem('Invalid column names')
    if len({name.casefold() for name in names}) != len(names):
        raise Problem('Column names must be unique')
    return names


def parquet(source):
    import pyarrow.parquet as pq
    # Positive buffered reads avoid materializing multi-GB column chunks.
    return pq.ParquetFile(source['path'], buffer_size=65536, pre_buffer=False,
                          thrift_string_size_limit=8_000_000,
                          thrift_container_size_limit=1_000_000)


def parquet_page(job, raw=False):
    # Page only relevant row groups, including on large archives.
    file = parquet(job['sources'][0])
    schema = file.schema_arrow
    projection = None
    if raw and job.get('adapter') == 'opoly26':
        projection = [name for name in OPOLY_FIELDS if name in schema.names]
    names = fields(schema.names if projection is None else projection)
    cols = [dict(name=n, type=str(schema.field(n).type)) for n in names]
    remaining = job['page_size']
    skip = (job['page'] - 1) * remaining
    rows = []
    for i in range(file.num_row_groups):
        count = file.metadata.row_group(i).num_rows
        if skip >= count:
            skip -= count
            continue
        for batch in file.iter_batches(batch_size=32 if raw else 512, columns=projection,
                                       row_groups=[i], use_threads=False):
            if skip >= len(batch):
                skip -= len(batch)
                continue
            chunk = batch.slice(skip, remaining)
            bounded(chunk.nbytes, MAX_RESPONSE, 'Reduce page size')
            if raw:
                rows.extend(chunk.to_pylist())
            else:
                rows.extend({k: scalar(v) for k, v in obj.items()} for obj in chunk.to_pylist())
            skip = 0
            remaining -= len(chunk)
            if not remaining:
                break
        if not remaining:
            break
    return dict(columns=cols, rows=rows, total=file.metadata.num_rows,
                page=job['page'], page_size=job['page_size'])


def json_records(source):
    bounded(os.stat(source['path']).st_size, MAX_SCAN, 'Use JSONL or Parquet for larger documents')
    with open(source['path'], encoding='utf-8-sig') as stream:
        obj = json.load(stream)
    return obj if isinstance(obj, list) else [obj]


def records(source):
    """Yield (names, row), using row=None for empty table headers."""
    fmt = source['format']
    if fmt == 'parquet':
        file = parquet(source)
        names = fields(file.schema_arrow.names)
        yield names, None
        for batch in file.iter_batches(batch_size=512, use_threads=False):
            bounded(batch.nbytes, MAX_SCAN, 'Parquet batch too large')
            for obj in batch.to_pylist():
                yield names, [scalar(obj[k]) for k in names]
        return
    if fmt == 'json':
        for obj in json_records(source):
            if not isinstance(obj, dict):
                raise Problem('Expected JSON object records')
            yield fields(list(obj)), [scalar(v) for v in obj.values()]
        return
    with open(source['path'], encoding='utf-8-sig', newline='') as stream:
        if fmt in {'jsonl', 'ndjson'}:
            for line in stream:
                if not line.strip():
                    continue
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    raise Problem('Expected one JSON object per line')
                yield fields(list(obj)), [scalar(v) for v in obj.values()]
        else:
            reader = csv.reader(stream, delimiter='\t' if fmt == 'tsv' else ',', strict=True)
            names = fields(next(reader, []))
            yield names, None
            for row in reader:
                if row:
                    if len(row) != len(names):
                        raise Problem('Row width differs from header')
                    yield names, [csv_value(v) for v in row]


def load(db, sources):
    bounded(sum(os.stat(s['path']).st_size for s in sources), MAX_SCAN, 'Select a smaller shard for analysis')
    cols = {}
    count = 0
    last_names = None
    for source in sources:
        for names, row in records(source):
            if last_names != names:
                for name in names:
                    if name not in cols:
                        fields([*cols, name])
                        db.execute(('ALTER TABLE records ADD COLUMN ' + quote(name)) if cols else
                                   'CREATE TABLE records (' + quote(name) + ')')
                        cols[name] = 'null'
                insert = 'INSERT INTO records (' + ','.join(map(quote, names)) + ') VALUES (' + ','.join('?' * len(names)) + ')'
                last_names = names
            if row is None:
                continue
            count += 1
            bounded(count, MAX_ROWS, 'Select fewer records for analysis')
            for name, value in zip(names, row):
                if value is not None and cols[name] != 'text':
                    if isinstance(value, str):
                        cols[name] = 'text'
                    elif isinstance(value, float):
                        cols[name] = 'real'
                    elif cols[name] == 'null':
                        cols[name] = 'integer'
            db.execute(insert, row)
    if not cols:
        raise Problem('No table schema available')
    db.commit()
    return [dict(name=k, type=v) for k, v in cols.items()], count


def statistics(db, columns, total):
    for col in columns:
        c = quote(col['name'])
        count, distinct = db.execute(f'SELECT count({c}),count(distinct {c}) FROM records').fetchone()
        col.update(missing=total-count, distinct=distinct, min=None, max=None, mean=None, histogram=[])
        if not count:
            continue
        if col['type'] in ('integer', 'real'):
            lo, hi, mean = db.execute(f'SELECT min({c}),max({c}),avg({c}) FROM records').fetchone()
            col.update(min=lo, max=hi, mean=mean)
            if hi != lo:
                width = (hi-lo)/10
                buckets = db.execute(f'SELECT min(9,CAST(({c}-?)/? AS INTEGER)),count(*) FROM records '
                                     f'WHERE {c} IS NOT NULL GROUP BY 1', (lo, width))
                counts = dict(buckets)
                col['histogram'] = [dict(label=f'{lo+i*width:.5g}–{lo+(i+1)*width:.5g}', count=counts.get(i, 0))
                                    for i in range(10)]
                continue
        top = db.execute(f'SELECT {c},count(*) FROM records WHERE {c} IS NOT NULL '
                         f'GROUP BY {c} ORDER BY 2 DESC,1 LIMIT 10')
        col['histogram'] = [dict(label=str(k)[:100], count=n) for k, n in top]
    return dict(total=total, columns=columns, sampled=False)


def page(db, columns, job):
    names = [c['name'] for c in columns]
    where, args = '', []
    if job['q']:
        where = ' WHERE ' + ' OR '.join(f'instr(lower(CAST({quote(n)} AS TEXT)),lower(?))>0' for n in names)
        args = [job['q']] * len(names)
    order = ''
    if job['sort']:
        if job['sort'] not in names:
            raise Problem('Unknown sort column')
        order = ' ORDER BY ' + quote(job['sort']) + (' DESC' if job['order'] == 'desc' else ' ASC')
    total = db.execute('SELECT count(*) FROM records' + where, args).fetchone()[0]
    offset = (job['page'] - 1) * job['page_size']
    rows = db.execute('SELECT * FROM records' + where + order + ' LIMIT ? OFFSET ?', [*args, job['page_size'], offset])
    return dict(columns=columns, rows=collect(rows, names), total=total, page=job['page'], page_size=job['page_size'])


def collect(cursor, names):
    result = []
    size = 0
    for values in cursor:
        row = dict(zip(names, values))
        size += len(encoded(row).encode())
        bounded(size, MAX_RESPONSE, 'Select fewer columns or rows')
        result.append(row)
        if len(result) > 500:
            break
    return result


_functions = frozenset('count min max avg sum total abs round ifnull nullif coalesce length lower upper trim substr instr like glob typeof'.split())


def authorize(action, first, second, schema, trigger):
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and first == 'records' and schema in ('main', None):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and (second or '').lower() in _functions:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def csv_safe(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def query(db, job):
    sql = job['sql'].strip()
    if not re.match(r'(?i)select\b', sql):
        raise Problem('Expected one read-only SELECT on records')
    db.execute('PRAGMA query_only=ON')
    db.set_authorizer(authorize)
    deadline = time.monotonic() + 2
    db.set_progress_handler(lambda: time.monotonic() > deadline, 5000)
    try:
        cursor = db.execute(sql)
        names = fields([desc[0] for desc in cursor.description])
        rows = collect(cursor, names)
    except sqlite3.Error as exc:
        if getattr(exc, 'sqlite_errorcode', None) == sqlite3.SQLITE_INTERRUPT:
            raise Problem('Query time budget exceeded', 408) from None
        raise Problem('Invalid or disallowed SELECT. Only records and approved functions are available') from None
    truncated = len(rows) > 500
    rows = rows[:500]
    if job['format'] == 'csv':
        stream = io.StringIO(newline='')
        writer = csv.writer(stream)
        writer.writerow(map(csv_safe, names))
        writer.writerows(map(csv_safe, row.values()) for row in rows)
        return dict(csv=stream.getvalue(), truncated=truncated)
    types = {int: 'integer', float: 'real', str: 'text'}
    cols = [dict(name=k, type=next((types.get(type(r[k]), 'text') for r in rows if r[k] is not None), 'null')) for k in names]
    return dict(columns=cols, rows=rows, truncated=truncated)


def main(job):
    if job['action'] == 'frame':
        return frame(job)
    if (job['action'] == 'rows' and not job['q'] and not job['sort'] and len(job['sources']) == 1
            and job['sources'][0]['format'] == 'parquet'):
        return parquet_page(job)
    db = sqlite3.connect(':memory:', cached_statements=0)
    db.execute('PRAGMA temp_store=MEMORY')
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('PRAGMA hard_heap_limit=268435456')
    for category, limit in [(sqlite3.SQLITE_LIMIT_LENGTH, MAX_RESPONSE), (sqlite3.SQLITE_LIMIT_SQL_LENGTH, 100_000),
                            (sqlite3.SQLITE_LIMIT_COLUMN, MAX_FIELDS), (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 256),
                            (sqlite3.SQLITE_LIMIT_ATTACHED, 0), (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 1),
                            (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 256)]:
        db.setlimit(category, limit)
    columns, total = load(db, job['sources'])
    if job['action'] == 'statistics':
        return statistics(db, columns, total)
    if job['action'] == 'rows':
        return page(db, columns, job)
    return query(db, job)


if __name__ == '__main__':
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (8, 9))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if sys.platform.startswith('linux'):
            resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2,) * 2)
        data = encoded(main(json.load(sys.stdin))).encode()
        bounded(len(data), MAX_RESPONSE, 'Studio response too large')
        sys.stdout.buffer.write(data)
    except Problem as err:
        print(encoded(dict(status=err.status, error=err.message)))
    except MemoryError:
        print(encoded(dict(status=413, error='Studio memory limit exceeded')))
    except Exception:
        print(encoded(dict(status=422, error='Unsupported or malformed Studio data')))
