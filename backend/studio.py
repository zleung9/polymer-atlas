"""Revision-scoped data viewers. Only the server resolves file paths."""
import hashlib
import json
import subprocess
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .batches import BatchFile
from .db import File, Version, VersionFile
from .storage import safe_path


class StudioQuery(BaseModel):
    model_config = ConfigDict(extra='forbid', coerce_numbers_to_str=True)
    subset: str | None = Field(None, max_length=4096)
    revision: str | None = Field(None, max_length=50)
    sql: str = Field(min_length=1, max_length=8192)
    format: Literal['json', 'csv'] = 'json'


@dataclass
class Subset:
    id: str
    name: str
    kind: str
    files: list[File] = field(default_factory=list)
    adapter: str | None = None

    def describe(self):
        first = self.files[0]
        formats = {Path(f.path).suffix.lower()[1:] for f in self.files}
        return dict(id=self.id, name=self.name, kind=self.kind,
                    path=first.path, file_id=first.id, file_count=len(self.files),
                    size=sum(f.size for f in self.files),
                    format=next(iter(formats)) if len(formats) == 1 else 'mixed')


def _subsets(session, dataset_id, revision, slug):
    version_id = session.scalar(select(Version.id).where(
        Version.dataset_id == dataset_id, Version.version == revision))
    if not version_id:
        if revision == '0':
            return [], 0
        raise HTTPException(404, 'Published revision not found')
    # Archived files predate batch metadata. They remain individually addressable.
    stmt = (select(File, BatchFile.subset, BatchFile.kind)
            .join(VersionFile, VersionFile.file_id == File.id)
            .outerjoin(BatchFile, BatchFile.file_id == File.id)
            .where(VersionFile.version_id == version_id, File.dataset_id == dataset_id)
            .order_by(File.path))
    groups = {}
    skipped = 0
    for f, label, declared in session.execute(stmt):
        suffix = Path(f.path).suffix.lower()
        if declared == 'attachment':
            skipped += 1
            continue
        if declared in {'dft', 'trajectory'} and suffix in {'.json', '.jsonl', '.parquet', '.xyz', '.extxyz'}:
            kind = 'configuration' if declared == 'dft' else 'trajectory'
        elif suffix in {'.xyz', '.extxyz'}:
            kind = 'trajectory'
        elif suffix in {'.csv', '.tsv', '.json', '.jsonl', '.ndjson', '.parquet'}:
            kind = 'table'
        else:
            skipped += 1
            continue
        grouped = kind == 'table' and label
        key = ('table', label) if grouped else ('file', f.id)
        if key not in groups:
            groups[key] = Subset(label if grouped else f.id, label if grouped else f.path, kind)
        groups[key].files.append(f)
        # Archived ColabFit configuration shards expose both the complete table
        # and an atom-wise viewer. Dataset-level ds.parquet stays tabular.
        if (slug == '19-opoly26' and declared is None and kind == 'table'
                and Path(f.path).match('co/co_*.parquet')):
            groups['configuration', f.id] = Subset('configuration:' + f.id, f.path,
                                                    'configuration', [f], 'opoly26')
    return list(groups.values()), skipped


def _choose(groups, subset, action):
    qualified = [g for g in groups if (g.kind == 'table') == (action != 'frame')]
    if subset is not None:
        qualified = [g for g in qualified if g.id == subset] or [
            Subset(f.id, f.path, g.kind, [f], g.adapter) for g in qualified for f in g.files
            if subset in (f.path, f.id)]
    if not qualified:
        raise HTTPException(404, 'No matching published subset for this viewer')
    if len(qualified) != 1:
        raise HTTPException(422, 'Choose one subset from /subsets')
    return qualified[0]


_slots = BoundedSemaphore(2)
_worker = Path(__file__).with_name('studio_worker.py').resolve()


def _run(job):
    if not _slots.acquire(timeout=0.1):
        raise HTTPException(429, 'Studio workers busy, retry later')
    try:
        # Each request gets a new interpreter with no application environment,
        # database connection, inherited client sockets or persistent SQL state.
        result = subprocess.run([sys.executable, '-I', '-B', str(_worker)],
                                input=json.dumps(job).encode(), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, cwd='/', timeout=12,
                                env={'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'})
        if result.returncode:
            raise HTTPException(413, 'Studio worker limit exceeded or invalid data')
        payload = json.loads(result.stdout)
        if 'error' in payload:
            raise HTTPException(payload['status'], payload['error'])
        return payload
    except subprocess.TimeoutExpired:
        raise HTTPException(408, 'Studio worker timeout') from None
    finally:
        _slots.release()


# Sparse offsets are derived from immutable source bytes, never from client input.
_offsets = OrderedDict()
_offset_lock = Lock()


def _frame_job(job, path, index):
    st = path.stat()
    key = (path, st.st_ino, st.st_size, st.st_mtime_ns)
    with _offset_lock:
        cached = _offsets.get(key, {})
        start = max((i for i in cached if i <= index), default=0)
        job.update(start=start, offset=cached.get(start, 0))
    result = _run(job)
    with _offset_lock:
        cache = _offsets.setdefault(key, OrderedDict())
        _offsets.move_to_end(key)
        cache.update(result.pop('offsets'))
        while len(cache) > 4096:
            cache.popitem(last=False)
        if len(_offsets) > 64:
            _offsets.popitem(last=False)
    return result


def register(app, sessions, root, require, get_dataset_row, record_audit):
    read = Depends(require('read'))
    base = '/api/v1/datasets/{identifier}'

    def run(action, request, principal, identifier, revision, subset=None, **options):
        audit = {'detail': {'revision': revision}}
        label = 'studio.' + ('export' if options.get('format') == 'csv' else action)
        if 'sql' in options:
            audit['detail']['query_sha256'] = hashlib.sha256(options['sql'].encode()).hexdigest()
        try:
            with sessions() as session:
                d = get_dataset_row(session, identifier)
                revision = revision or d.version
                audit['dataset_id'] = d.id
                audit['detail']['revision'] = revision
                groups, skipped = _subsets(session, d.id, revision, d.slug)
            if action == 'subsets':
                result = dict(revision=revision, items=[g.describe() for g in groups],
                              total=len(groups), unsupported=skipped)
            else:
                chosen = _choose(groups, subset, action)
                audit['detail']['subset'] = chosen.id
                if len(chosen.files) == 1:
                    audit['file_id'] = chosen.files[0].id
                if len(chosen.files) > 512:
                    raise HTTPException(413, 'Select a single file or smaller subset')
                sources = []
                for f in chosen.files:
                    path = safe_path(root, f.storage_path).absolute()
                    if not path.is_file() or path.stat().st_size != f.size:
                        raise HTTPException(409, 'File bytes unavailable or size changed')
                    sources.append({'path': str(path), 'format': Path(f.path).suffix.lower()[1:]})
                job = dict(action=action, sources=sources, adapter=chosen.adapter, **options)
                output = _frame_job(job, path, options['index']) if action == 'frame' else _run(job)
                result = dict(revision=revision, subset=chosen.id, **output)
                if action == 'frame':
                    audit['detail']['index'] = options['index']
                if 'csv' in output:
                    result = Response(output['csv'], media_type='text/csv', headers={
                        'Content-Disposition': 'attachment; filename="studio.csv"',
                        'X-Atlas-Truncated': str(output['truncated']).lower(), 'Cache-Control': 'no-store'})
        except HTTPException as exc:
            record_audit(request, principal, label, status_code=exc.status_code, **audit)
            raise
        record_audit(request, principal, label, **audit)
        return result

    @app.get(base + '/subsets')
    def studio_subsets(identifier: str, request: Request, revision: str | None = None, principal=read):
        return run('subsets', request, principal, identifier, revision)

    @app.get(base + '/rows')
    def studio_rows(identifier: str, request: Request, revision: str | None = None,
                    subset: str | None = None, page: int = Query(1, ge=1, le=10**9),
                    page_size: int = Query(50, ge=1, le=200), q: str = Query('', max_length=256),
                    sort: str | None = None, order: Literal['asc', 'desc'] = 'asc', principal=read):
        return run('rows', request, principal, identifier, revision, subset, page=page,
                   page_size=page_size, q=q, sort=sort, order=order)

    @app.get(base + '/statistics')
    def studio_statistics(identifier: str, request: Request, revision: str | None = None,
                          subset: str | None = None, principal=read):
        return run('statistics', request, principal, identifier, revision, subset)

    @app.post(base + '/query')
    def studio_query(identifier: str, request: Request, body: StudioQuery, principal=read):
        return run('query', request, principal, identifier, **body.model_dump())

    @app.get(base + '/frame')
    def studio_frame(identifier: str, request: Request, revision: str | None = None,
                     subset: str | None = None, index: int = Query(0, ge=0, le=10**9), principal=read):
        return run('frame', request, principal, identifier, revision, subset, index=index)
