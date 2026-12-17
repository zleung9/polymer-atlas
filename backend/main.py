"""Dataset portal REST API and authenticated official MCP Streamable HTTP server."""
import csv
import hashlib
import hmac
import io
import logging
import mimetypes
import os
import secrets
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, insert, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from .db import ApiToken, AuditLog, Dataset, File, Upload, Version, VersionFile, database, now, uid
from .storage import relative_path, safe_path, upload_lock
from . import batches, entities, identity, studio
from .mounts import require_shared
from .transfers import TransferAudit


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Principal:
    token_id: str | None
    name: str
    owner: str
    scopes: tuple[str, ...]
    user_id: str | None = None

    @property
    def actor(self) -> str:
        return f'{self.name} <{self.owner}>' if self.owner else self.name


def token_digest(raw: str) -> str:
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


class DatasetInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    slug: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_-]{0,199}$')
    name: str = Field(min_length=1, max_length=500)
    subtitle: str = ''
    description: str = ''
    overview_markdown: str = ''
    category: str = 'Uncategorized'
    tags: list[str] = Field(default_factory=list, max_length=100)
    status: Literal['available', 'partial', 'metadata_only'] = 'metadata_only'
    source_url: str = ''
    license: str = ''
    owner: str = ''
    featured: bool = False
    source_path: str = ''
    metadata: dict = Field(default_factory=dict)


class DatasetPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(None, min_length=1, max_length=500)
    subtitle: str | None = None
    description: str | None = None
    overview_markdown: str | None = None
    category: str | None = None
    tags: list[str] | None = Field(None, max_length=100)
    status: Literal['available', 'partial', 'metadata_only'] | None = None
    source_url: str | None = None
    license: str | None = None
    owner: str | None = None
    featured: bool | None = None
    metadata: dict | None = None


class UploadInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    dataset_id: str
    path: str = Field(max_length=4096)
    size: int = Field(ge=0, le=10**15)
    sha256: str | None = Field(None, pattern=r'^[a-fA-F0-9]{64}$')

    @field_validator('path')
    @classmethod
    def path_valid(cls, value):
        return relative_path(value)

    @field_validator('sha256')
    @classmethod
    def checksum_lower(cls, value):
        return value.lower() if value else value


class VersionInput(BaseModel):
    message: str = Field('', max_length=10000)


class TokenInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=200)
    owner: str = Field('', max_length=200)
    scopes: list[Literal['read', 'write']] = Field(default_factory=lambda: ['read'], min_length=1, max_length=2)


def dataset_json(d):
    return {key: getattr(d, 'extra' if key == 'metadata' else key) for key in (
        'id', 'slug', 'name', 'subtitle', 'description', 'overview_markdown', 'category', 'tags', 'status',
        'source_url', 'license', 'owner', 'version', 'created_at', 'updated_at', 'file_count', 'total_bytes',
        'featured', 'source_path', 'metadata')}


def file_json(f):
    return {key: getattr(f, key) for key in ('id', 'path', 'size', 'sha256', 'media_type', 'modified_at')}


def create_app(database_url=None, data_root=None, token=None, public_base_url=None, *, legacy_writes=False):
    root = Path(data_root or os.getenv('DATA_ROOT', './backend/data')).resolve()
    require_shared(root)
    root.mkdir(parents=True, exist_ok=True)
    engine, sessions = database(database_url or os.getenv('DATABASE_URL', f'sqlite:///{root}/catalog.db'))
    secret = token if token is not None else os.getenv('API_TOKEN', '')
    base_url = (public_base_url or os.getenv('PUBLIC_BASE_URL', 'http://localhost:8000')).rstrip('/')
    max_chunk = int(os.getenv('MAX_UPLOAD_CHUNK_BYTES', str(16 * 1024 * 1024)))
    public = urlsplit(base_url)
    if public.scheme not in {'http', 'https'} or not public.netloc or public.username or public.password:
        raise ValueError('PUBLIC_BASE_URL must be an HTTP(S) URL without credentials')
    mcp = FastMCP('Polymer Atlas', stateless_http=True, json_response=True, streamable_http_path='/',
                  transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
                      allowed_hosts=[public.netloc, 'localhost:*', '127.0.0.1:*', '[::1]:*'],
                      allowed_origins=[f'{public.scheme}://{public.netloc}']))

    @asynccontextmanager
    async def lifespan(app):
        async with mcp.session_manager.run():
            yield
        engine.dispose()

    app = FastAPI(title='Polymer Atlas API', version='2.0.0', lifespan=lifespan)
    app.state.sessions = sessions
    app.state.data_root = root
    app.state.engine = engine

    bootstrap = Principal(None, 'bootstrap', '', ('read', 'write', 'admin'))
    caller = ContextVar('mcp_caller', default=None)

    def tool_actor(scope):
        actor = caller.get()
        if not actor or scope not in actor.scopes:
            raise PermissionError('Required permission: ' + scope)
        return actor

    def guard_legacy():
        if not legacy_writes:
            raise HTTPException(410, 'Use /api/v1/datasets/{id}/batches for validated updates')

    def authenticate(authorization: str | None) -> Principal:
        if not secret:
            raise HTTPException(503, 'API access disabled: API_TOKEN is not configured')
        if not authorization:
            raise HTTPException(401, 'Missing bearer token', headers={'WWW-Authenticate': 'Bearer'})
        scheme, _, credential = authorization.partition(' ')
        if scheme.lower() != 'bearer' or not credential:
            raise HTTPException(401, 'Invalid Authorization header', headers={'WWW-Authenticate': 'Bearer'})
        if hmac.compare_digest(credential.encode('utf-8'), secret.encode('utf-8')):
            return bootstrap
        digest = token_digest(credential)
        with sessions.begin() as s:
            token = s.scalar(select(ApiToken).where(ApiToken.token_hash == digest, ApiToken.revoked_at.is_(None)))
            if not token:
                raise HTTPException(401, 'Invalid or revoked bearer token', headers={'WWW-Authenticate': 'Bearer'})
            user_id = identity.validate_token(s, token)
            principal = Principal(token.id, token.name, token.owner, tuple(token.scopes), user_id)
            token.last_used_at = now()
        return principal

    def client_ip(request: Request | None) -> str:
        return request.client.host if request and request.client else ''

    def record_audit(request: Request | None, principal: Principal | None, action: str,
                     *, status_code: int = 200, dataset_id: str | None = None,
                     file_id: str | None = None, upload_id: str | None = None,
                     transferred: int = 0, detail: dict | None = None) -> None:
        """Append one immutable audit record. Failures here must not hide the data operation."""
        if request is not None and hasattr(request.state, 'transfer') and action.startswith(('studio.', 'entity.')):
            request.state.transfer.update(detail or {})
            request.state.transfer.update(dataset_id=dataset_id, file_id=file_id)
        try:
            with sessions.begin() as s:
                s.add(AuditLog(
                    token_id=principal.token_id if principal else None,
                    actor=principal.actor[:200] if principal else 'anonymous',
                    action=action,
                    dataset_id=dataset_id,
                    file_id=file_id,
                    upload_id=upload_id,
                    bytes=transferred,
                    status_code=status_code,
                    client_ip=client_ip(request),
                    user_agent=(request.headers.get('user-agent') if request else '')[:512],
                    detail=detail or {},
                ))
        except Exception:
            log.exception('Failed to append audit record for action %s', action)

    def require(scope: str):
        def dependency(request: Request, authorization: str | None = Header(None)) -> Principal:
            try:
                cookie = identity.resolve_session(sessions, request)
                principal = (Principal(cookie.id, cookie.name, cookie.owner, tuple(cookie.scopes), cookie.owner)
                             if cookie else authenticate(authorization))
            except HTTPException as exc:
                record_audit(request, None, 'auth.denied', status_code=exc.status_code,
                             detail={'required_scope': scope})
                raise
            if scope != 'any' and scope not in principal.scopes and 'admin' not in principal.scopes:
                record_audit(request, principal, 'auth.denied', status_code=403,
                             detail={'required_scope': scope})
                raise HTTPException(403, f'Token lacks required scope: {scope}')
            request.state.actor = principal
            kind = ('session' if cookie else 'personal' if principal.user_id else
                    'service' if principal.token_id else 'bootstrap')
            temporary = identity.is_temporary(principal.user_id)
            request.state.transfer = {'revision': request.query_params.get('revision', '')[:50],
                                      'verified_email': None if temporary else principal.user_id,
                                      'temporary_account_id': principal.user_id if temporary else None,
                                      'credential_kind': kind}
            return principal
        return dependency

    @app.middleware('http')
    async def security(request, call_next):
        context = None
        if request.method not in ('GET', 'HEAD', 'OPTIONS') or request.url.path == '/api/health':
            try:
                await run_in_threadpool(require_shared, root)
            except RuntimeError:
                return JSONResponse({'detail': 'Shared storage unavailable'}, status_code=503)
        if request.url.path == '/mcp' or request.url.path.startswith('/mcp/'):
            try:
                context = caller.set(await run_in_threadpool(authenticate, request.headers.get('authorization')))
            except HTTPException as exc:
                return JSONResponse({'detail': exc.detail}, status_code=exc.status_code, headers=exc.headers)
        try:
            response = await call_next(request)
        finally:
            if context is not None:
                caller.reset(context)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    app.add_middleware(TransferAudit, sessions=sessions)
    identity.register(app, sessions, require, base_url, secret)

    @app.exception_handler(IntegrityError)
    async def conflict(request, exc):
        return JSONResponse({'detail': 'Record conflicts with existing immutable data'}, status_code=409)

    def get_dataset_row(s, identifier):
        d = s.scalar(select(Dataset).where(or_(Dataset.id == identifier, Dataset.slug == identifier)))
        if not d:
            raise HTTPException(404, 'Dataset not found')
        return d

    def get_upload(s, identifier):
        u = s.get(Upload, identifier)
        if not u:
            raise HTTPException(404, 'Upload not found')
        return u

    @app.get('/api/health')
    def health():
        with sessions() as s:
            s.execute(select(1))
        return {'status': 'ok', 'database': 'ok'}

    @app.get('/api/stats')
    def stats():
        with sessions() as s:
            totals = s.execute(select(func.count(Dataset.id), func.coalesce(func.sum(Dataset.file_count), 0), func.coalesce(func.sum(Dataset.total_bytes), 0))).one()
            return {'datasets': totals[0], 'total_files': totals[1], 'total_bytes': totals[2],
                    'categories': [{'name': name, 'count': count} for name, count in s.execute(select(Dataset.category, func.count()).group_by(Dataset.category))],
                    'status_counts': dict(s.execute(select(Dataset.status, func.count()).group_by(Dataset.status)).all())}

    @app.get('/api/datasets')
    def search_datasets(q: str = '', category: str = '', tag: str = '', status: str = '', sort: str = 'updated', page: int = Query(1, ge=1), page_size: int = Query(24, ge=1, le=100)):
        with sessions() as s:
            stmt = select(Dataset)
            if q:
                stmt = stmt.where(or_(Dataset.name.icontains(q, autoescape=True), Dataset.slug.icontains(q, autoescape=True),
                                      Dataset.description.icontains(q, autoescape=True), Dataset.subtitle.icontains(q, autoescape=True)))
            if category:
                stmt = stmt.where(Dataset.category == category)
            if status:
                stmt = stmt.where(Dataset.status == status)
            if tag:
                # Portable exact JSON array membership on PostgreSQL and SQLite.
                if engine.dialect.name == 'sqlite':
                    tags = func.json_each(Dataset.tags).table_valued('value')
                    stmt = stmt.where(select(1).select_from(tags).where(tags.c.value == tag).exists())
                else:
                    tags = func.json_array_elements_text(Dataset.tags).table_valued('value')
                    stmt = stmt.where(select(1).select_from(tags).where(tags.c.value == tag).exists())
            total = s.scalar(select(func.count()).select_from(stmt.subquery()))
            order = {'name': Dataset.name.asc(), 'size': Dataset.total_bytes.desc(), 'updated': Dataset.updated_at.desc(), 'created': Dataset.created_at.desc()}.get(sort, Dataset.updated_at.desc())
            rows = s.scalars(stmt.order_by(order, Dataset.id).offset((page - 1) * page_size).limit(page_size))
            return {'items': [dataset_json(d) for d in rows], 'total': total, 'page': page, 'page_size': page_size}

    @app.get('/api/datasets/{identifier}')
    def get_dataset(identifier: str):
        with sessions() as s:
            return dataset_json(get_dataset_row(s, identifier))

    def create_dataset_record(body: DatasetInput, principal: Principal, request: Request | None) -> dict:
        values = body.model_dump()
        values['extra'] = values.pop('metadata')
        with sessions.begin() as s:
            d = Dataset(**values)
            s.add(d)
            s.flush()
            payload = dataset_json(d)
        record_audit(request, principal, 'dataset.create', status_code=201, dataset_id=d.id,
                     detail={'slug': d.slug})
        return payload

    @app.post('/api/datasets', status_code=201)
    @app.post('/api/v1/datasets', status_code=201)
    def create_dataset(body: DatasetInput, request: Request, principal: Principal = Depends(require('write'))):
        return create_dataset_record(body, principal, request)

    def patch_dataset_record(identifier: str, body: DatasetPatch, principal: Principal, request: Request | None) -> dict:
        with sessions.begin() as s:
            d = get_dataset_row(s, identifier)
            for key, value in body.model_dump(exclude_unset=True).items():
                if value is None:
                    raise HTTPException(422, 'Metadata fields cannot be null')
                setattr(d, 'extra' if key == 'metadata' else key, value)
            d.updated_at = now()
            s.flush()
            payload = dataset_json(d)
        record_audit(request, principal, 'dataset.update', dataset_id=d.id,
                     detail={'fields': sorted(body.model_dump(exclude_unset=True))})
        return payload

    @app.patch('/api/datasets/{identifier}')
    def patch_dataset(identifier: str, body: DatasetPatch, request: Request, principal: Principal = Depends(require('write'))):
        guard_legacy()
        return patch_dataset_record(identifier, body, principal, request)

    @app.get('/api/datasets/{identifier}/files')
    def list_files(identifier: str, prefix: str = '', q: str = '', page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
        with sessions() as s:
            d = get_dataset_row(s, identifier)
            stmt = select(File).where(File.dataset_id == d.id)
            if prefix:
                stmt = stmt.where(File.path.startswith(prefix, autoescape=True))
            if q:
                stmt = stmt.where(File.path.icontains(q, autoescape=True))
            total = s.scalar(select(func.count()).select_from(stmt.subquery()))
            return {'items': [file_json(f) for f in s.scalars(stmt.order_by(File.path).offset((page - 1) * page_size).limit(page_size))], 'total': total, 'page': page, 'page_size': page_size}

    def resolve_file(identifier):
        with sessions() as s:
            f = s.get(File, identifier)
            if not f:
                raise HTTPException(404, 'File not found')
            path = safe_path(root, f.storage_path)
            if not path.is_file():
                raise HTTPException(404, 'File bytes unavailable')
            return f, path

    @app.get('/api/files/{identifier}/download')
    @app.get('/api/v1/files/{identifier}/download')
    def download(identifier: str, request: Request, revision: str = '', principal: Principal = Depends(require('read'))):
        f, path = resolve_file(identifier)
        request.state.transfer.update(dataset_id=f.dataset_id, file_id=f.id,
                                      path=f.path, size=f.size, range=request.headers.get('range', '')[:200])
        with sessions() as s:
            revision = revision or s.get(Dataset, f.dataset_id).version
            if not legacy_writes or request.query_params.get('revision'):
                membership = s.scalar(select(Version.id).join(VersionFile).where(
                    Version.dataset_id == f.dataset_id, Version.version == revision, VersionFile.file_id == f.id))
                if not membership:
                    raise HTTPException(404, 'File not in the requested revision')
        request.state.transfer['revision'] = revision
        return FileResponse(path, filename=Path(f.path).name, media_type='application/octet-stream')

    @app.get('/api/files/{identifier}/preview')
    def preview(identifier: str):
        f, path = resolve_file(identifier)
        suffix = path.suffix.lower() if Path(f.path).suffix == '' else Path(f.path).suffix.lower()
        if suffix not in {'.txt', '.md', '.csv', '.tsv', '.json', '.jsonl', '.log', '.yaml', '.yml', '.xyz'}:
            return {'kind': 'unsupported', 'truncated': False}
        with path.open('rb') as handle:
            raw = handle.read(65537)
        truncated = len(raw) > 65536
        content = raw[:65536].decode('utf-8', errors='replace')
        if suffix in {'.csv', '.tsv'}:
            table_content = content.lstrip('\ufeff')
            if truncated:
                # A byte limit may split a field. Keep only complete physical lines;
                # strict CSV parsing below also discards an unfinished quoted record.
                last_newline = max(table_content.rfind('\n'), table_content.rfind('\r'))
                table_content = table_content[:last_newline + 1]
            delimiter = '\t' if suffix == '.tsv' else ','
            sample = table_content[:8192]
            if len(table_content) > len(sample):
                sample = sample[:max(sample.rfind('\n'), sample.rfind('\r')) + 1]
            for candidate in (sample, sample.splitlines()[0] if sample else ''):
                if not candidate:
                    continue
                try:
                    delimiter = csv.Sniffer().sniff(candidate, delimiters=',;\t|').delimiter
                    break
                except csv.Error:
                    pass
            reader = csv.reader(io.StringIO(table_content, newline=''), delimiter=delimiter, strict=True)
            columns, rows = [], []
            try:
                columns = next(reader, [])
                for row in reader:
                    if len(rows) == 100:
                        truncated = True
                        break
                    rows.append(row)
            except csv.Error:
                if not truncated or not columns:
                    return {'kind': 'text', 'content': content, 'truncated': truncated}
            return {'kind': 'table', 'columns': columns, 'rows': rows, 'truncated': truncated}
        return {'kind': 'text', 'content': content, 'truncated': truncated}

    def begin_upload_record(body: UploadInput, principal: Principal, request: Request | None) -> dict:
        if not legacy_writes:
            info = begin_single(body, principal, request)
            return {**info, 'upload_url': f"{base_url}/api/v1/uploads/{info['id']}"}
        with sessions.begin() as s:
            d = get_dataset_row(s, body.dataset_id)
            if s.scalar(select(File.id).where(File.dataset_id == d.id, File.path == body.path)):
                raise HTTPException(409, 'File path already exists; create a new path for new content')
            u = Upload(**body.model_dump())
            u.dataset_id = d.id
            s.add(u)
            s.flush()
            payload = {'id': u.id, 'dataset_id': d.id, 'path': u.path, 'size': u.size,
                       'upload_url': f'{base_url}/api/v1/uploads/{u.id}', 'offset': 0}
        record_audit(request, principal, 'upload.begin', status_code=201, dataset_id=d.id,
                     upload_id=u.id, transferred=body.size, detail={'path': body.path, 'sha256': body.sha256})
        return payload

    @app.post('/api/uploads', status_code=201)
    def begin_upload(body: UploadInput, request: Request, principal: Principal = Depends(require('write'))):
        return begin_upload_record(body, principal, request)

    def fetch_upload_status(identifier: str) -> dict[str, Any]:
        with sessions() as s:
            u = get_upload(s, identifier)
            return {'id': u.id, 'dataset_id': u.dataset_id, 'path': u.path, 'size': u.size, 'offset': u.offset, 'sha256': u.sha256, 'completed': bool(u.file_id), 'file_id': u.file_id}

    @app.get('/api/uploads/{identifier}')
    def upload_status(identifier: str, principal: Principal = Depends(require('write'))) -> dict[str, Any]:
        return fetch_upload_status(identifier) if legacy_writes else single_status(identifier, principal)

    def write_chunk(identifier, offset, chunk):
        # Verify identifier before using it in local lock paths.
        with sessions() as s:
            get_upload(s, identifier)
        with upload_lock(root, identifier), sessions.begin() as s:
            u = get_upload(s, identifier)
            if u.file_id:
                raise HTTPException(409, 'Upload already completed')
            if offset != u.offset:
                raise HTTPException(409, f'Offset mismatch; expected {u.offset}', headers={'Upload-Offset': str(u.offset)})
            if u.offset + len(chunk) > u.size:
                raise HTTPException(413, 'Chunk exceeds declared file size')
            path = safe_path(root, f'uploads/{u.id}.part')
            with open(path, 'r+b' if path.exists() else 'w+b') as handle:
                handle.seek(0, os.SEEK_END)
                if handle.tell() < u.offset:
                    raise HTTPException(409, 'Stored upload shorter than committed offset')
                # Discard bytes from a crash before the preceding database commit.
                handle.truncate(u.offset)
                handle.seek(u.offset)
                handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            u.offset += len(chunk)
            return {'id': u.id, 'offset': u.offset}

    @app.post('/api/uploads/{identifier}/complete')
    @app.post('/api/v1/uploads/{identifier}/complete')
    def complete_upload(identifier: str, request: Request, principal: Principal = Depends(require('write'))):
        return complete_upload_record(identifier, principal, request)

    @app.patch('/api/uploads/{identifier}')
    @app.patch('/api/v1/uploads/{identifier}')
    async def append_upload(identifier: str, request: Request, upload_offset: int = Header(..., ge=0),
                            principal: Principal = Depends(require('write'))):
        chunk = bytearray()
        async for data in request.stream():
            if len(chunk) + len(data) > max_chunk:
                raise HTTPException(413, f'Chunk limit is {max_chunk} bytes')
            chunk.extend(data)
        if not legacy_writes:
            return await run_in_threadpool(append_single, identifier, upload_offset, chunk, request, principal)
        return await run_in_threadpool(write_chunk, identifier, upload_offset, chunk)

    def complete_upload_record(identifier: str, principal: Principal, request: Request | None) -> dict[str, Any]:
        if not legacy_writes:
            return file_json(finish_single(identifier, principal, request))
        with sessions() as s:
            get_upload(s, identifier)
        with upload_lock(root, identifier), sessions.begin() as s:
            u = get_upload(s, identifier)
            if u.file_id:
                return file_json(s.get(File, u.file_id))
            if u.offset != u.size:
                raise HTTPException(409, 'Upload is incomplete')
            part = safe_path(root, f'uploads/{u.id}.part')
            destination = safe_path(root, f'objects/{u.id[:2]}/{u.id}')
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Rename may have completed before a process crash and DB rollback.
            candidate = destination if destination.exists() else part
            if not candidate.exists() and u.size == 0:
                candidate.touch(exist_ok=False)
            if not candidate.exists() or candidate.stat().st_size != u.size:
                raise HTTPException(409, 'Stored size differs from declared size')
            digest = hashlib.sha256()
            with candidate.open('rb') as handle:
                for block in iter(lambda: handle.read(4 * 1024 * 1024), b''):
                    digest.update(block)
            checksum = digest.hexdigest()
            if u.sha256 and not hmac.compare_digest(u.sha256, checksum):
                raise HTTPException(422, 'SHA-256 checksum mismatch; begin a new upload')
            if s.scalar(select(File.id).where(File.dataset_id == u.dataset_id, File.path == u.path)):
                raise HTTPException(409, 'File path already exists')
            if candidate == part:
                os.rename(part, destination)
                fd = os.open(destination.parent, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            f = File(dataset_id=u.dataset_id, path=u.path, storage_path=destination.relative_to(root).as_posix(), size=u.size, sha256=checksum, media_type=mimetypes.guess_type(u.path)[0] or 'application/octet-stream')
            s.add(f)
            s.flush()
            u.file_id = f.id
            s.execute(update(Dataset).where(Dataset.id == u.dataset_id).values(file_count=Dataset.file_count + 1, total_bytes=Dataset.total_bytes + u.size, updated_at=now(), status='available'))
            payload = file_json(f)
            dataset_id = u.dataset_id
            stored_path = u.path
        record_audit(request, principal, 'upload.complete', dataset_id=dataset_id, file_id=payload['id'],
                     upload_id=identifier, transferred=payload['size'], detail={'path': stored_path, 'sha256': payload['sha256']})
        return payload

    @app.get('/api/datasets/{identifier}/versions')
    @app.get('/api/v1/datasets/{identifier}/revisions')
    def versions(identifier: str):
        with sessions() as s:
            d = get_dataset_row(s, identifier)
            return {'items': [{k: getattr(v, k) for k in ('version', 'created_at', 'file_count', 'total_bytes', 'message')} for v in s.scalars(select(Version).where(Version.dataset_id == d.id).order_by(Version.created_at.desc()))]}

    @app.get('/api/datasets/{identifier}/versions/{version}')
    def version_detail(identifier: str, version: str):
        with sessions() as s:
            d = get_dataset_row(s, identifier)
            v = s.scalar(select(Version).where(Version.dataset_id == d.id, Version.version == version))
            if not v:
                raise HTTPException(404, 'Version not found')
            return {**{k: getattr(v, k) for k in ('version', 'created_at', 'file_count', 'total_bytes', 'message')}, 'dataset': v.snapshot}

    @app.get('/api/datasets/{identifier}/versions/{version}/files')
    def version_files(identifier: str, version: str, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
        with sessions() as s:
            d = get_dataset_row(s, identifier)
            v = s.scalar(select(Version).where(Version.dataset_id == d.id, Version.version == version))
            if not v:
                raise HTTPException(404, 'Version not found')
            stmt = select(File).join(VersionFile, VersionFile.file_id == File.id).where(VersionFile.version_id == v.id)
            return {'items': [file_json(f) for f in s.scalars(stmt.order_by(File.path).offset((page - 1) * page_size).limit(page_size))], 'total': v.file_count, 'page': page, 'page_size': page_size}

    @app.get('/api/v1/datasets/{identifier}/compare')
    def compare_revisions(identifier: str, base: str = Query(min_length=1, max_length=50),
                          target: str = Query(min_length=1, max_length=50),
                          page: int = Query(1, ge=1, le=10**9), page_size: int = Query(25, ge=1, le=100)):
        """Compare published manifests in one dataset, without opening any scientific files."""
        with sessions() as s:
            d = get_dataset_row(s, identifier)
            versions = {v.version: v for v in s.scalars(select(Version).where(
                Version.dataset_id == d.id, Version.version.in_((base, target))))}
            if base not in versions or target not in versions:
                raise HTTPException(404, 'Version not found in this dataset')
            left, right = versions[base], versions[target]
            fields = [{'field': key, 'before': left.snapshot.get(key), 'after': right.snapshot.get(key)}
                      for key in DatasetInput.model_fields if left.snapshot.get(key) != right.snapshot.get(key)]
            result = dict(base=base, target=target, fields=fields, bytes_delta=right.total_bytes-left.total_bytes,
                          added=0, removed=0, items=[], total=0, page=page, page_size=page_size)
            if base == target:
                return result
            # File rows are immutable. Use the membership key to compare manifests without
            # materialising lists of file paths or relying on optional historical hashes.
            vf = VersionFile.__table__
            other = vf.alias('other_manifest')

            def changes(source, exclude, change):
                present = select(1).select_from(other).where(
                    other.c.version_id == exclude.id, other.c.file_id == vf.c.file_id).exists()
                return select(vf.c.file_id, literal(change).label('change')).where(
                    vf.c.version_id == source.id, ~present)

            delta = changes(right, left, 'added').union_all(changes(left, right, 'removed')).subquery()
            files = select(delta.c.change, File.id, File.path, File.size).join_from(
                delta, File, File.id == delta.c.file_id).where(File.dataset_id == d.id)
            counts = files.with_only_columns(delta.c.change, func.count()).group_by(delta.c.change)
            result.update(dict(s.execute(counts).all()))
            result['total'] = result['added'] + result['removed']
            if result['total'] > (page - 1) * page_size:
                rows = files.order_by(File.path, File.id).offset((page-1)*page_size).limit(page_size)
                result['items'] = [dict(row) for row in s.execute(rows).mappings()]
            return result

    @app.get('/api/v1/datasets/{identifier}/snapshot')
    def snapshot(identifier: str, revision: str = '', directory: str | None = None, prefix: str = '',
                 file_id: str = '', q: str = '', page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=200)):
        with sessions() as s:
            d = get_dataset_row(s, identifier)
            revision = revision or d.version
            v = s.scalar(select(Version).where(Version.dataset_id == d.id, Version.version == revision))
            if not v:
                if revision == d.version == '0':
                    return dict(items=[], folders=[], total=0, revision='0', page=page, page_size=page_size)
                raise HTTPException(404, 'Version not found')
            stmt = select(File).join(VersionFile).where(VersionFile.version_id == v.id)
            if prefix:
                stmt = stmt.where(File.path.startswith(prefix, autoescape=True))
            if file_id:
                stmt = stmt.where(File.id == file_id)
            if q:
                stmt = stmt.where(File.path.icontains(q, autoescape=True))
            folders = []
            if directory is not None:
                directory = directory.rstrip('/') + '/' if directory else ''
                stmt = stmt.where(File.path.startswith(directory, autoescape=True))
                tail = func.substr(File.path, len(directory) + 1)
                folder = (func.split_part(tail, '/', 1) if engine.dialect.name == 'postgresql'
                          else func.substr(tail, 1, func.instr(tail, '/') - 1))
                folders = sorted(s.scalars(stmt.with_only_columns(folder, maintain_column_froms=True)
                                           .where(tail.contains('/')).distinct()))
                stmt = stmt.where(~tail.contains('/'))
            total = s.scalar(select(func.count()).select_from(stmt.subquery()))
            files = s.scalars(stmt.order_by(File.path).offset((page - 1) * page_size).limit(page_size))
            return dict(items=[file_json(f) for f in files], folders=folders, total=total,
                        revision=v.version, page=page, page_size=page_size)

    def commit_version_record(identifier: str, body: VersionInput, principal: Principal, request: Request | None) -> dict:
        guard_legacy()
        with sessions.begin() as s:
            d = get_dataset_row(s, identifier)
            # Row lock serializes version numbers and freezes the file membership boundary.
            d = s.scalar(select(Dataset).where(Dataset.id == d.id).with_for_update())
            number = str(int(d.version) + 1)
            snapshot = dataset_json(d)
            snapshot['version'] = number
            v = Version(dataset_id=d.id, version=number, file_count=d.file_count, total_bytes=d.total_bytes, message=body.message, snapshot=snapshot)
            d.version = number
            d.updated_at = now()
            s.add(v)
            s.flush()
            # Database-side membership copy avoids loading millions of file IDs.
            s.execute(insert(VersionFile).from_select(['version_id', 'file_id'], select(literal(v.id), File.id).where(File.dataset_id == d.id)))
            payload = {k: getattr(v, k) for k in ('version', 'created_at', 'file_count', 'total_bytes', 'message')}
            dataset_id = d.id
        record_audit(request, principal, 'version.commit', status_code=201, dataset_id=dataset_id,
                     transferred=payload['total_bytes'], detail={'version': payload['version'], 'message': body.message})
        return payload

    @app.post('/api/datasets/{identifier}/versions', status_code=201)
    def commit_version(identifier: str, body: VersionInput, request: Request,
                       principal: Principal = Depends(require('write'))):
        return commit_version_record(identifier, body, principal, request)

    # Versioned public API. Uploads and downloads both require a bearer token and
    # every transfer is written to audit_logs.
    @app.get('/api/v1')
    def api_v1():
        return {
            'api_version': 'v1',
            'service': 'Polymer Atlas',
            'authentication': 'Authorization: Bearer <token> (required for uploads and downloads)',
            'links': {
                'datasets': '/api/v1/datasets',
                'dataset': '/api/v1/datasets/{identifier}',
                'files': '/api/v1/datasets/{identifier}/files',
                'batches': '/api/v1/datasets/{identifier}/batches',
                'snapshot': '/api/v1/datasets/{identifier}/snapshot',
                'search': '/api/v1/search',
                'download': '/api/v1/files/{file_id}/download',
                'tokens': '/api/v1/tokens',
                'audit_logs': '/api/v1/audit-logs',
                'openapi': '/api/v1/openapi.json',
            },
        }

    @app.get('/api/v1/openapi.json')
    def api_v1_openapi():
        return JSONResponse(app.openapi())

    @app.get('/api/v1/datasets')
    def v1_datasets(q: str = '', category: str = '', tag: str = '', status: str = '',
                    sort: str = 'updated', page: int = Query(1, ge=1),
                    page_size: int = Query(24, ge=1, le=100),
                    principal: Principal = Depends(require('read'))):
        return search_datasets(q, category, tag, status, sort, page, page_size)

    @app.get('/api/v1/datasets/{identifier}')
    def v1_dataset(identifier: str, principal: Principal = Depends(require('read'))):
        return get_dataset(identifier)

    @app.get('/api/v1/datasets/{identifier}/files')
    def v1_files(identifier: str, prefix: str = '', q: str = '', page: int = Query(1, ge=1),
                 page_size: int = Query(50, ge=1, le=200),
                 principal: Principal = Depends(require('read'))):
        return list_files(identifier, prefix, q, page, page_size)

    @app.post('/api/v1/uploads', status_code=201)
    def v1_begin_upload(body: UploadInput, request: Request, principal: Principal = Depends(require('write'))):
        return begin_upload_record(body, principal, request)

    @app.get('/api/v1/uploads/{identifier}')
    def v1_upload_status(identifier: str, principal: Principal = Depends(require('write'))):
        return upload_status(identifier, principal)

    def token_json(token: ApiToken) -> dict:
        return {
            'id': token.id,
            'name': token.name,
            'owner': token.owner,
            'prefix': token.prefix,
            'scopes': token.scopes,
            'created_at': token.created_at,
            'last_used_at': token.last_used_at,
            'revoked_at': token.revoked_at,
        }

    @app.post('/api/v1/tokens', status_code=201)
    def create_token(body: TokenInput, request: Request, principal: Principal = Depends(require('admin'))):
        raw = 'pat_' + secrets.token_urlsafe(32)
        with sessions.begin() as s:
            token = ApiToken(name=body.name, owner=body.owner, token_hash=token_digest(raw),
                             prefix=raw[:12], scopes=body.scopes)
            s.add(token)
            s.flush()
            payload = token_json(token)
        record_audit(request, principal, 'token.create', status_code=201,
                     detail={'token_id': payload['id'], 'name': body.name, 'scopes': body.scopes})
        return {**payload, 'token': raw}

    @app.get('/api/v1/tokens')
    def list_tokens(principal: Principal = Depends(require('admin'))):
        with sessions() as s:
            return {'items': [token_json(t) for t in s.scalars(select(ApiToken).order_by(ApiToken.created_at.desc()))]}

    @app.post('/api/v1/tokens/{identifier}/revoke')
    def revoke_token(identifier: str, request: Request, principal: Principal = Depends(require('admin'))):
        with sessions.begin() as s:
            token = s.get(ApiToken, identifier)
            if not token:
                raise HTTPException(404, 'Token not found')
            token.revoked_at = now()
            payload = token_json(token)
        record_audit(request, principal, 'token.revoke', detail={'token_id': identifier})
        return payload

    def audit_json(entry: AuditLog) -> dict:
        return {key: getattr(entry, key) for key in (
            'id', 'occurred_at', 'token_id', 'actor', 'action', 'dataset_id', 'file_id',
            'upload_id', 'bytes', 'status_code', 'client_ip', 'user_agent', 'request_id', 'detail')}

    @app.get('/api/v1/audit-logs')
    def audit_logs(action: str = '', token_id: str = '', dataset_id: str = '', file_id: str = '',
                   upload_id: str = '', limit: int = Query(50, ge=1, le=200),
                   offset: int = Query(0, ge=0),
                   principal: Principal = Depends(require('admin'))):
        with sessions() as s:
            stmt = select(AuditLog)
            if action:
                stmt = stmt.where(AuditLog.action == action)
            if token_id:
                stmt = stmt.where(AuditLog.token_id == token_id)
            if dataset_id:
                stmt = stmt.where(AuditLog.dataset_id == dataset_id)
            if file_id:
                stmt = stmt.where(AuditLog.file_id == file_id)
            if upload_id:
                stmt = stmt.where(AuditLog.upload_id == upload_id)
            total = s.scalar(select(func.count()).select_from(stmt.subquery()))
            rows = s.scalars(stmt.order_by(AuditLog.occurred_at.desc(), AuditLog.id).offset(offset).limit(limit))
            return {'items': [audit_json(row) for row in rows], 'total': total, 'limit': limit, 'offset': offset}

    # Tools delegate to the same validated service functions as REST, with bearer
    # protection at the complete mounted ASGI transport boundary.
    @mcp.tool(name='search_datasets')
    def tool_search(q: str = '', category: str = '', tag: str = '', page: int = 1, page_size: int = 24) -> dict[str, Any]:
        tool_actor('read')
        if page < 1 or not 1 <= page_size <= 100:
            raise ValueError('Invalid pagination')
        return search_datasets(q, category, tag, '', 'updated', page, page_size)

    @mcp.tool(name='get_dataset')
    def tool_get(identifier: str) -> dict[str, Any]:
        tool_actor('read')
        return get_dataset(identifier)

    @mcp.tool(name='list_files')
    def tool_files(identifier: str, prefix: str = '', q: str = '', page: int = 1, page_size: int = 50) -> dict[str, Any]:
        tool_actor('read')
        if page < 1 or not 1 <= page_size <= 200:
            raise ValueError('Invalid pagination')
        return list_files(identifier, prefix, q, page, page_size)

    @mcp.tool(name='create_dataset')
    def tool_create(dataset: DatasetInput) -> dict[str, Any]:
        return create_dataset_record(dataset, tool_actor('write'), None)

    @mcp.tool(name='begin_upload')
    def tool_begin(upload: UploadInput) -> dict[str, Any]:
        return begin_upload_record(upload, tool_actor('write'), None)

    @mcp.tool(name='get_upload_status')
    def tool_status(identifier: str) -> dict[str, Any]:
        return upload_status(identifier, tool_actor('write'))

    @mcp.tool(name='complete_upload')
    def tool_complete(identifier: str) -> dict[str, Any]:
        return complete_upload_record(identifier, tool_actor('write'), None)

    @mcp.tool(name='commit_version')
    def tool_commit(identifier: str, message: str = '') -> dict[str, Any]:
        return commit_version_record(identifier, VersionInput(message=message), tool_actor('write'), None)

    @mcp.tool(name='get_download_url')
    def tool_download(identifier: str) -> dict[str, Any]:
        tool_actor('read')
        f, _ = resolve_file(identifier)
        return {'url': f'{base_url}/api/files/{f.id}/download', **file_json(f)}

    begin_single, single_status, append_single, finish_single = batches.register(
        app, sessions, root, require, get_dataset_row, dataset_json, record_audit)
    entities.register(app, sessions, root, require, get_dataset_row, record_audit)
    studio.register(app, sessions, root, require, get_dataset_row, record_audit)
    app.mount('/mcp', mcp.streamable_http_app())
    dist = Path(os.getenv('FRONTEND_DIST', 'frontend/dist'))
    if dist.is_dir():
        assets = dist / 'assets'
        if assets.is_dir():
            app.mount('/assets', StaticFiles(directory=assets), name='assets')

        @app.get('/guide', include_in_schema=False)
        @app.get('/api-guide', include_in_schema=False)
        def api_guide():
            guide = dist / 'guide.html'
            if not guide.is_file():
                guide = dist / 'api-guide.html'
            if not guide.is_file():
                raise HTTPException(404)
            return FileResponse(guide)

        @app.get('/{path:path}', include_in_schema=False)
        def frontend(path: str):
            if path.startswith(('api/', 'mcp/')):
                raise HTTPException(404)
            return FileResponse(dist / 'index.html')
    return app


app = create_app()
