"""Append-only batch ingestion. Only publication creates public File rows."""
import csv
import hashlib
import mimetypes
import os
from contextlib import contextmanager
from typing import Literal

from fastapi import Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import (JSON, BigInteger, ForeignKey, Index, String, Text, UniqueConstraint,
                        delete, func, insert, literal, select)
from sqlalchemy.orm import Mapped, mapped_column
from starlette.concurrency import run_in_threadpool

from .batch_validation import Invalid, Rule, inspect_file, verify_bytes
from .db import AuditLog, Base, Dataset, File, Version, VersionFile, now, uid
from .storage import relative_path, safe_path


class Batch(Base):
    __tablename__ = 'batches'
    __table_args__ = (UniqueConstraint('dataset_id', 'actor_id', 'key'),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    dataset_id: Mapped[str] = mapped_column(ForeignKey('datasets.id'))
    actor_id: Mapped[str] = mapped_column(String(320))
    key: Mapped[str] = mapped_column(String(128))
    base_version: Mapped[str] = mapped_column(String(50))
    version: Mapped[str | None] = mapped_column(String(50))
    state: Mapped[str] = mapped_column(String(20), default='draft')
    card: Mapped[dict] = mapped_column(JSON, default=dict)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    rules: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[str] = mapped_column(String(50), default=now)


class BatchFile(Base):
    __tablename__ = 'batch_files'
    __table_args__ = (UniqueConstraint('batch_id', 'path'),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    batch_id: Mapped[str] = mapped_column(ForeignKey('batches.id'))
    file_id: Mapped[str | None] = mapped_column(ForeignKey('files.id'), unique=True)
    path: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    offset: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str] = mapped_column(String(64))
    subset: Mapped[str] = mapped_column(String(128))
    requested_kind: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))
    records: Mapped[int] = mapped_column(BigInteger, default=0)


class SampleKey(Base):
    """Only explicitly configured sample identifiers are indexed for uniqueness."""
    __tablename__ = 'batch_sample_keys'
    __table_args__ = (Index('ix_batch_sample_digest', 'dataset_id', 'digest'),)
    batch_id: Mapped[str] = mapped_column(ForeignKey('batches.id'), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey('datasets.id'))


class StrictBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class Start(StrictBody):
    base_version: str | None = Field(None, min_length=1, max_length=50)
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r'^[^\s\x00-\x1F\x7F]+$')


class ManifestEntry(StrictBody):
    path: str = Field(min_length=1, max_length=4096)
    size: int = Field(ge=0, le=10**15)
    sha256: str = Field(pattern=r'^[a-fA-F0-9]{64}$')
    subset: str = Field('default', min_length=1, max_length=128, pattern=r'^[^\x00-\x1F\x7F]+$')
    kind: Literal['auto', 'table', 'dft', 'trajectory', 'attachment'] = 'auto'

    @field_validator('path')
    @classmethod
    def normalized(cls, value):
        if len(value.encode()) > 2048:
            raise ValueError('Path exceeds 2048 bytes')
        return relative_path(value)

    @field_validator('subset')
    @classmethod
    def check_subset(cls, value):
        if value.strip() != value:
            raise ValueError('Use a trimmed subset name')
        return value


class Card(StrictBody):
    name: str = Field(default='', min_length=1, max_length=500)
    subtitle: str = ''
    description: str = ''
    overview_markdown: str = ''
    category: str = Field(default='', max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=100)
    source_url: str = ''
    license: str = ''
    metadata: dict = Field(default_factory=dict)


class Publish(StrictBody):
    message: str = Field('', max_length=10000)


def _actor(principal):
    user = getattr(principal, 'user_id', None)
    if user:
        return 'user:' + str(user)
    return 'token:' + principal.token_id if principal.token_id else 'service:' + principal.name


@contextmanager
def _write(sessions):
    with sessions.begin() as s:
        # SQLite ignores FOR UPDATE. Acquire the writer reservation before reading.
        if s.get_bind().dialect.name == 'sqlite':
            s.connection().exec_driver_sql('BEGIN IMMEDIATE')
        yield s


def _get(s, batch_id, principal, lock=True):
    b = s.get(Batch, batch_id, with_for_update=lock)
    if b is None or b.actor_id != _actor(principal):
        raise HTTPException(404, 'Batch not found')
    return b


def _dataset(s, b):
    d = s.get(Dataset, b.dataset_id, with_for_update=True, populate_existing=True)
    if d.version != b.base_version:
        raise HTTPException(409, 'Base revision changed. Review the latest version and create another batch')
    return d


def _files(s, b):
    return s.scalars(select(BatchFile).where(BatchFile.batch_id == b.id).order_by(BatchFile.path)).all()


def _file_json(item):
    return {k: getattr(item, k) for k in ('id', 'file_id', 'path', 'size', 'offset', 'sha256', 'kind', 'subset', 'records')}


def _result(s, b):
    return {'id': b.id, 'dataset_id': b.dataset_id, 'base_version': b.base_version,
            'state': b.state, 'version': b.version, 'passed': b.state in ('ready', 'published'),
            'files': [_file_json(i) for i in _files(s, b)], 'errors': b.errors, 'card': b.card}


def _audit(s, request, principal, b, action, item=None, transferred=0, **detail):
    # A missing audit insert aborts the transaction, including a publication.
    s.add(AuditLog(token_id=principal.token_id, actor=principal.actor[:200], action='batch.' + action,
                   dataset_id=b.dataset_id, upload_id=item.id if item else b.id, bytes=transferred,
                    user_agent=request.headers.get('user-agent', '')[:512] if request else 'MCP',
                    client_ip=request.client.host[:100] if request and request.client else '',
                   detail={'batch_id': b.id, **detail}))


def _editable(b):
    if b.state not in ('draft', 'rejected'):
        raise HTTPException(409, 'This batch is sealed')
    b.state, b.errors = 'draft', []


def _part(root, item):
    return safe_path(root, f'batches/{item.batch_id}/{item.id}.part')


def _save_keys(s, b, pending, primary_key):
    if not pending:
        return
    duplicate = s.scalar(select(SampleKey.digest).join(Batch, Batch.id == SampleKey.batch_id).where(
        SampleKey.dataset_id == b.dataset_id, SampleKey.digest.in_(list(pending)),
        (Batch.state == 'published') | (Batch.id == b.id)).limit(1))
    if duplicate:
        raise Invalid('duplicate_key', 'Duplicate sample identifier', pending[duplicate], primary_key)
    s.execute(insert(SampleKey), [{'digest': digest, 'dataset_id': b.dataset_id, 'batch_id': b.id}
                                  for digest in pending])
    pending.clear()


def _check_files(s, root, d, b, items):
    metadata = {**d.extra, **b.card.get('metadata', {})}
    config = metadata.get('validation', {})
    previous = d.extra.get('validation', {})
    if not isinstance(config, dict):
        raise Invalid('rules', 'validation must be keyed by subset name')
    try:
        rules = {name: Rule.model_validate(value) for name, value in config.items()}
    except ValidationError as exc:
        raise Invalid('rules', 'Invalid required, types, units or primary_key declaration') from exc
    # Existing subsets cannot lose validation constraints through a metadata patch.
    if isinstance(previous, dict) and any(config.get(k) != v for k, v in previous.items()):
        raise Invalid('rules', 'Use a new subset for changes to existing validation rules')
    for subset in config.keys() - previous.keys() if isinstance(previous, dict) else ():
        if s.scalar(select(BatchFile.id).join(Batch).where(Batch.dataset_id == d.id,
                    Batch.state == 'published', BatchFile.subset == subset).limit(1)):
            raise Invalid('rules', 'Existing records require a new subset for a new schema')
    b.rules = {'version': 1, 'validation': config}
    if not items and not b.card:
        raise Invalid('empty', 'No files or card changes')
    seen, errors = set(), []
    for item in items:
        try:
            path = _part(root, item)
            verify_bytes(item, path)
            if item.sha256 in seen or s.scalar(select(File.id).where(
                    File.dataset_id == d.id, File.sha256 == item.sha256).limit(1)):
                raise Invalid('duplicate_content', 'File already exists in this batch or dataset')
            seen.add(item.sha256)
            rule = rules.get(item.subset, Rule())
            pending = {}

            def key(value, row):
                digest = hashlib.sha256(f'{item.subset}\0{value}'.encode()).hexdigest()
                if digest in pending:
                    raise Invalid('duplicate_key', 'Duplicate sample identifier', row, rule.primary_key)
                pending[digest] = row
                if len(pending) >= 500:
                    _save_keys(s, b, pending, rule.primary_key)

            item.kind, item.records = inspect_file(item, path, rule, key)
            _save_keys(s, b, pending, rule.primary_key)
        except Invalid as exc:
            errors.append({'path': item.path, **exc.report})
        except (ValueError, csv.Error, OverflowError, RecursionError, OSError):
            errors.append({'path': item.path, 'code': 'parse', 'message': 'Unreadable or malformed data'})
    return errors


def _publish(s, root, b, d, items, message, dataset_json):
    from .entities import index_file

    previous = s.scalar(select(Version).where(Version.dataset_id == d.id, Version.version == b.base_version))
    if previous is None and (b.base_version != '0' or d.file_count):
        raise HTTPException(409, 'Base manifest missing. Publish the legacy inventory before appending')
    for name, value in b.card.items():
        if name == 'metadata':
            d.extra = {**d.extra, **value}
        else:
            setattr(d, name, value)
    b.version = d.version = str(int(d.version) + 1)
    d.updated_at = now()
    d.file_count = (previous.file_count if previous else 0) + len(items)
    d.total_bytes = (previous.total_bytes if previous else 0) + sum(i.size for i in items)
    if items and d.status == 'metadata_only':
        d.status = 'available'
    version = Version(dataset_id=d.id, version=d.version, file_count=d.file_count,
                      total_bytes=d.total_bytes, message=message, snapshot=dataset_json(d))
    s.add(version)
    s.flush()
    if previous:
        s.execute(insert(VersionFile).from_select(['version_id', 'file_id'],
                  select(literal(version.id), VersionFile.file_id).where(VersionFile.version_id == previous.id)))
    for item in items:
        part = _part(root, item)
        try:
            verify_bytes(item, part)
        except Invalid as exc:
            raise HTTPException(422, {'path': item.path, **exc.report}) from exc
        storage_path = f'objects/{item.id[:2]}/{item.id}'
        dest = safe_path(root, storage_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Keep the staged inode until the transaction commits. A retry after rollback
        # may encounter an existing private link. Never overwrite unrelated bytes.
        try:
            os.link(part, dest)
        except FileExistsError:
            if not part.samefile(dest):
                raise HTTPException(409, 'Unexpected object collision')
        fd = os.open(dest.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        f = File(dataset_id=d.id, path=item.path, storage_path=storage_path, size=item.size,
                 sha256=item.sha256, media_type=mimetypes.guess_type(item.path)[0] or 'application/octet-stream')
        s.add(f)
        s.flush()
        item.file_id = f.id
        s.add(VersionFile(version_id=version.id, file_id=f.id))
        s.flush()
        index_file(s, d, f, root)
    b.state = 'published'


def register(app, sessions, root, require, get_dataset_row, dataset_json, record_audit):
    write = Depends(require('write'))
    limit = int(os.getenv('MAX_UPLOAD_CHUNK_BYTES', str(16 * 1024**2)))
    prefix = '/api/v1/batches/{batch_id}'

    @app.get('/api/v1/datasets/{identifier}/card')
    def get_card(identifier: str, revision: str | None = None):
        with sessions() as s:
            d = get_dataset_row(s, identifier)
            if revision is None or revision == 'latest':
                return dataset_json(d)
            v = s.scalar(select(Version).where(Version.dataset_id == d.id, Version.version == revision))
            if v is None:
                raise HTTPException(404, 'Version not found')
            return v.snapshot

    @app.post('/api/v1/datasets/{identifier}/batches')
    def start_batch(identifier: str, body: Start, request: Request, principal=write):
        with _write(sessions) as s:
            d = get_dataset_row(s, identifier)
            d = s.get(Dataset, d.id, populate_existing=True, with_for_update=True)
            owner = _actor(principal)
            b = s.scalar(select(Batch).where(Batch.dataset_id == d.id, Batch.actor_id == owner,
                                             Batch.key == body.idempotency_key))
            if body.base_version is not None and body.base_version != (b.base_version if b else d.version):
                raise HTTPException(409, 'Conflicting base revision')
            if not b:
                b = Batch(dataset_id=d.id, actor_id=owner, key=body.idempotency_key, base_version=d.version)
                s.add(b)
                s.flush()
                _audit(s, request, principal, b, 'create', base_version=b.base_version)
            return _result(s, b)

    @app.get(prefix)
    def get_batch(batch_id: str, principal=write):
        with sessions() as s:
            return _result(s, _get(s, batch_id, principal, lock=False))

    @app.put(prefix + '/card')
    def update_card(batch_id: str, body: Card, request: Request, principal=write):
        with _write(sessions) as s:
            b = _get(s, batch_id, principal)
            patch = body.model_dump(exclude_unset=True)
            if not patch:
                raise HTTPException(422, 'Empty card patch')
            if patch != b.card:
                _editable(b)
                b.card = patch
                _audit(s, request, principal, b, 'card', fields=sorted(patch))
            return _result(s, b)

    @app.post(prefix + '/files')
    def stage_file(batch_id: str, body: ManifestEntry, request: Request, principal=write):
        with _write(sessions) as s:
            b = _get(s, batch_id, principal)
            item = s.scalar(select(BatchFile).where(BatchFile.batch_id == b.id, BatchFile.path == body.path))
            sha = body.sha256.lower()
            if item:
                if (item.size, item.sha256, item.subset, item.requested_kind) != (body.size, sha, body.subset, body.kind):
                    raise HTTPException(409, 'Conflicting manifest entry')
                return _file_json(item)
            _editable(b)
            if s.scalar(select(File.id).where(File.dataset_id == b.dataset_id, File.path == body.path)):
                raise HTTPException(409, 'Immutable path exists. Use a new path')
            item = BatchFile(batch_id=b.id, path=body.path, size=body.size, sha256=sha,
                             subset=body.subset, requested_kind=body.kind, kind=body.kind)
            s.add(item)
            s.flush()
            part = _part(root, item)
            part.parent.mkdir(parents=True, exist_ok=True)
            part.touch(mode=0o600, exist_ok=False)
            _audit(s, request, principal, b, 'file', item, size=item.size)
            return _file_json(item)

    def write_chunk(batch_id, file_id, offset, data, request, principal):
        with _write(sessions) as s:
            b = _get(s, batch_id, principal)
            _editable(b)
            item = s.get(BatchFile, file_id)
            if item is None or item.batch_id != b.id:
                raise HTTPException(404, 'Batch file not found')
            if item.offset != offset:
                raise HTTPException(409, 'Offset mismatch', headers={'Upload-Offset': str(item.offset)})
            if offset + len(data) > item.size:
                raise HTTPException(413, 'Exceeds declared size')
            with _part(root, item).open('r+b') as stream:
                if stream.seek(0, os.SEEK_END) < offset:
                    raise HTTPException(409, 'Staged bytes missing')
                stream.truncate(offset)
                stream.seek(offset)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            item.offset += len(data)
            _audit(s, request, principal, b, 'chunk', item, len(data), offset=offset)
            return _file_json(item)

    @app.patch(prefix + '/files/{file_id}')
    async def upload_chunk(batch_id: str, file_id: str, request: Request,
                           upload_offset: int = Header(..., ge=0), principal=write):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                raise HTTPException(413, f'Chunk limit is {limit} bytes')
            data.extend(chunk)
        if not data:
            raise HTTPException(422, 'Empty chunk')
        return await run_in_threadpool(write_chunk, batch_id, file_id, upload_offset, data, request, principal)

    @app.post(prefix + '/validate')
    def validate_batch(batch_id: str, request: Request, principal=write):
        with _write(sessions) as s:
            b = _get(s, batch_id, principal)
            if b.state in ('ready', 'published'):
                return _result(s, b)
            d = _dataset(s, b)
            try:
                b.errors = _check_files(s, root, d, b, _files(s, b))
            except Invalid as exc:
                b.errors = [{'path': '', **exc.report}]
            if b.errors:
                s.execute(delete(SampleKey).where(SampleKey.batch_id == b.id))
            b.state = 'rejected' if b.errors else 'ready'
            _audit(s, request, principal, b, 'validate', state=b.state, error_count=len(b.errors))
            return _result(s, b)

    @app.post(prefix + '/publish')
    def publish_batch(batch_id: str, request: Request, body: Publish = Publish(), principal=write):
        with _write(sessions) as s:
            b = _get(s, batch_id, principal)
            if b.state == 'published':
                return _result(s, b)
            if b.state != 'ready':
                raise HTTPException(409, 'Validate the entire batch before publication')
            d = _dataset(s, b)
            items = _files(s, b)
            _publish(s, root, b, d, items, body.message, dataset_json)
            _audit(s, request, principal, b, 'publish', version=b.version, files=len(items))
            result = _result(s, b)
        # Remove only our temporary hard links. The object links remain immutable.
        for item in items:
            try:
                _part(root, item).unlink(missing_ok=True)
            except OSError:
                # An interrupted cleanup may leave an extra link but never loses file data.
                pass
        return result

    # Single-file compatibility calls must use the very same checks as the batch API.
    def begin_single(body, principal, request):
        if not body.sha256:
            raise HTTPException(422, 'SHA-256 is required for validated single-file uploads')
        try:
            entry = ManifestEntry(path=body.path, size=body.size, sha256=body.sha256)
        except ValidationError as exc:
            raise HTTPException(422, 'Invalid upload entry') from exc
        batch = start_batch(body.dataset_id, Start(idempotency_key='single-' + uid()), request, principal)
        item = stage_file(batch['id'], entry, request, principal)
        return {**item, 'id': batch['id'], 'dataset_id': batch['dataset_id']}

    def single_status(batch_id, principal):
        with sessions() as s:
            b = _get(s, batch_id, principal, lock=False)
            files = _files(s, b)
            if not b.key.startswith('single-') or len(files) != 1:
                raise HTTPException(404, 'Single-file upload not found')
            return {**_file_json(files[0]), 'dataset_id': b.dataset_id, 'id': batch_id,
                    'part_id': files[0].id, 'completed': b.state == 'published'}

    def append_single(batch_id, offset, chunk, request, principal):
        info = single_status(batch_id, principal)
        item = write_chunk(batch_id, info['part_id'], offset, chunk, request, principal)
        return {'id': batch_id, 'offset': item['offset']}

    def finish_single(batch_id, principal, request):
        info = single_status(batch_id, principal)
        if info['offset'] != info['size']:
            raise HTTPException(409, 'Upload is incomplete')
        result = validate_batch(batch_id, request, principal)
        if not result['passed']:
            raise HTTPException(422, result['errors'])
        published = publish_batch(batch_id, request, Publish(message='Validated upload'), principal)
        with sessions() as s:
            return s.get(File, published['files'][0]['file_id'])

    return begin_single, single_status, append_single, finish_single
