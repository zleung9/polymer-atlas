"""Dataset portal REST API and authenticated official MCP Streamable HTTP server."""
import csv
import hashlib
import hmac
import io
import json
import mimetypes
import os
from contextlib import asynccontextmanager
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

from .db import Dataset, File, Upload, Version, VersionFile, database, now, uid
from .storage import relative_path, safe_path, upload_lock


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


def dataset_json(d):
    return {key: getattr(d, 'extra' if key == 'metadata' else key) for key in (
        'id', 'slug', 'name', 'subtitle', 'description', 'overview_markdown', 'category', 'tags', 'status',
        'source_url', 'license', 'owner', 'version', 'created_at', 'updated_at', 'file_count', 'total_bytes',
        'featured', 'source_path', 'metadata')}


def file_json(f):
    return {key: getattr(f, key) for key in ('id', 'path', 'size', 'sha256', 'media_type', 'modified_at')}


def create_app(database_url=None, data_root=None, token=None, public_base_url=None):
    root = Path(data_root or os.getenv('DATA_ROOT', './backend/data')).resolve()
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

    app = FastAPI(title='Polymer Atlas API', version='1.0.0', lifespan=lifespan)
    app.state.sessions = sessions
    app.state.data_root = root
    app.state.engine = engine

    def authorize(authorization: str | None = Header(None)):
        if not secret:
            raise HTTPException(503, 'Mutation and MCP access disabled: API_TOKEN is not configured')
        if not authorization or not hmac.compare_digest(authorization.encode('utf-8'), ('Bearer ' + secret).encode('utf-8')):
            raise HTTPException(401, 'Invalid bearer token', headers={'WWW-Authenticate': 'Bearer'})

    @app.middleware('http')
    async def security(request, call_next):
        if request.url.path == '/mcp' or request.url.path.startswith('/mcp/'):
            try:
                authorize(request.headers.get('authorization'))
            except HTTPException as exc:
                return JSONResponse({'detail': exc.detail}, status_code=exc.status_code, headers=exc.headers)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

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
                stmt = stmt.where(or_(Dataset.name.icontains(q, autoescape=True), Dataset.description.icontains(q, autoescape=True), Dataset.subtitle.icontains(q, autoescape=True)))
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

    @app.post('/api/datasets', dependencies=[Depends(authorize)], status_code=201)
    def create_dataset(body: DatasetInput):
        values = body.model_dump()
        values['extra'] = values.pop('metadata')
        with sessions.begin() as s:
            d = Dataset(**values)
            s.add(d)
            s.flush()
            return dataset_json(d)

    @app.patch('/api/datasets/{identifier}', dependencies=[Depends(authorize)])
    def patch_dataset(identifier: str, body: DatasetPatch):
        with sessions.begin() as s:
            d = get_dataset_row(s, identifier)
            for key, value in body.model_dump(exclude_unset=True).items():
                if value is None:
                    raise HTTPException(422, 'Metadata fields cannot be null')
                setattr(d, 'extra' if key == 'metadata' else key, value)
            d.updated_at = now()
            s.flush()
            return dataset_json(d)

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
    def download(identifier: str):
        f, path = resolve_file(identifier)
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

    @app.post('/api/uploads', dependencies=[Depends(authorize)], status_code=201)
    def begin_upload(body: UploadInput):
        with sessions.begin() as s:
            d = get_dataset_row(s, body.dataset_id)
            if s.scalar(select(File.id).where(File.dataset_id == d.id, File.path == body.path)):
                raise HTTPException(409, 'File path already exists; create a new path for new content')
            u = Upload(**body.model_dump())
            u.dataset_id = d.id
            s.add(u)
            s.flush()
            return {'id': u.id, 'upload_url': f'{base_url}/api/uploads/{u.id}', 'offset': 0}

    @app.get('/api/uploads/{identifier}', dependencies=[Depends(authorize)])
    def upload_status(identifier: str) -> dict[str, Any]:
        with sessions() as s:
            u = get_upload(s, identifier)
            return {'id': u.id, 'dataset_id': u.dataset_id, 'path': u.path, 'size': u.size, 'offset': u.offset, 'sha256': u.sha256, 'completed': bool(u.file_id), 'file_id': u.file_id}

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

    @app.patch('/api/uploads/{identifier}', dependencies=[Depends(authorize)])
    async def append_upload(identifier: str, request: Request, upload_offset: int = Header(..., ge=0)):
        chunk = bytearray()
        async for data in request.stream():
            if len(chunk) + len(data) > max_chunk:
                raise HTTPException(413, f'Chunk limit is {max_chunk} bytes')
            chunk.extend(data)
        return await run_in_threadpool(write_chunk, identifier, upload_offset, chunk)

    @app.post('/api/uploads/{identifier}/complete', dependencies=[Depends(authorize)])
    def complete_upload(identifier: str) -> dict[str, Any]:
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
            return file_json(f)

    @app.get('/api/datasets/{identifier}/versions')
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

    @app.post('/api/datasets/{identifier}/versions', dependencies=[Depends(authorize)], status_code=201)
    def commit_version(identifier: str, body: VersionInput):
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
            return {k: getattr(v, k) for k in ('version', 'created_at', 'file_count', 'total_bytes', 'message')}

    # Tools delegate to the same validated service functions as REST, with bearer
    # protection at the complete mounted ASGI transport boundary.
    @mcp.tool(name='search_datasets')
    def tool_search(q: str = '', category: str = '', tag: str = '', page: int = 1, page_size: int = 24) -> dict[str, Any]:
        if page < 1 or not 1 <= page_size <= 100:
            raise ValueError('Invalid pagination')
        return search_datasets(q, category, tag, '', 'updated', page, page_size)

    @mcp.tool(name='get_dataset')
    def tool_get(identifier: str) -> dict[str, Any]:
        return get_dataset(identifier)

    @mcp.tool(name='list_files')
    def tool_files(identifier: str, prefix: str = '', q: str = '', page: int = 1, page_size: int = 50) -> dict[str, Any]:
        if page < 1 or not 1 <= page_size <= 200:
            raise ValueError('Invalid pagination')
        return list_files(identifier, prefix, q, page, page_size)

    @mcp.tool(name='create_dataset')
    def tool_create(dataset: DatasetInput) -> dict[str, Any]:
        return create_dataset(dataset)

    @mcp.tool(name='begin_upload')
    def tool_begin(upload: UploadInput) -> dict[str, Any]:
        return begin_upload(upload)

    mcp.tool(name='get_upload_status')(upload_status)
    mcp.tool(name='complete_upload')(complete_upload)

    @mcp.tool(name='commit_version')
    def tool_commit(identifier: str, message: str = '') -> dict[str, Any]:
        return commit_version(identifier, VersionInput(message=message))

    @mcp.tool(name='get_download_url')
    def tool_download(identifier: str) -> dict[str, Any]:
        f, _ = resolve_file(identifier)
        return {'url': f'{base_url}/api/files/{f.id}/download', **file_json(f)}

    app.mount('/mcp', mcp.streamable_http_app())
    dist = Path(os.getenv('FRONTEND_DIST', 'frontend/dist'))
    if dist.is_dir():
        assets = dist / 'assets'
        if assets.is_dir():
            app.mount('/assets', StaticFiles(directory=assets), name='assets')

        @app.get('/{path:path}', include_in_schema=False)
        def frontend(path: str):
            if path.startswith(('api/', 'mcp/')):
                raise HTTPException(404)
            return FileResponse(dist / 'index.html')
    return app


app = create_app()
