"""Register already-copied files without copying or hashing 427 GB of bytes.

Run from repository root: python -m backend.import_catalog --catalog catalog.json
--manifest manifest.jsonl. DATA_ROOT and DATABASE_URL match the API. Each bounded
batch is committed independently, so interruption can safely be rerun. Existing
records must match immutable size/storage/checksum metadata; conflicts fail loudly.
Only trusted local operators should run this CLI, never expose it as an API tool.
"""
import argparse
import json
import mimetypes
import os
import re
from pathlib import Path
from sqlalchemy import select, update
from .db import Dataset, File, database, now, uid
from .storage import relative_path, safe_path


def ingest_catalog(catalog, manifest, *, data_root, database_url, batch_size=1000):
    """Ingest an iterable of manifest dicts in bounded batches. Never follow symlinks.

    Files must already exist beneath data_root, with exact sizes. No content reads
    are performed. Metadata on existing datasets is refreshed; existing files are
    immutable. Returns counts of examined and newly inserted files.
    """
    if not 1 <= batch_size <= 5000:
        raise ValueError('batch_size must be between 1 and 5000')
    root = Path(data_root).resolve(strict=True)
    engine, sessions = database(database_url)
    counts = {'examined': 0, 'inserted': 0}
    mapping = {}
    allowed = {'name', 'subtitle', 'description', 'overview_markdown', 'category', 'tags', 'status', 'source_url', 'license', 'owner', 'featured', 'source_path'}
    try:
        with sessions.begin() as s:
            for item in catalog:
                slug = item['slug']
                if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,199}', slug):
                    raise ValueError(f'Invalid dataset slug: {slug}')
                if item.get('status', 'metadata_only') not in {'available', 'partial', 'metadata_only'}:
                    raise ValueError(f'Invalid status for {slug}')
                d = s.scalar(select(Dataset).where(Dataset.slug == slug))
                if d is None:
                    d = Dataset(slug=slug, name=item.get('name', slug))
                    s.add(d)
                for key in allowed:
                    if key in item:
                        setattr(d, key, item[key])
                if 'metadata' in item:
                    d.extra = item['metadata']
                d.updated_at = now()
                s.flush()
                mapping[slug] = d.id

        def flush(batch):
            if not batch:
                return
            with sessions.begin() as s:
                # Fetch each involved dataset/path group once per batch (not N+1).
                grouped = {}
                for row in batch:
                    grouped.setdefault(row['dataset_id'], []).append(row['path'])
                existing = {}
                for dataset_id, paths in grouped.items():
                    for f in s.scalars(select(File).where(File.dataset_id == dataset_id, File.path.in_(paths))):
                        existing[(f.dataset_id, f.path)] = f
                new_rows = []
                for row in batch:
                    key = (row['dataset_id'], row['path'])
                    old = existing.get(key)
                    if old:
                        old_values = old if isinstance(old, dict) else {k: getattr(old, k) for k in ('size', 'storage_path', 'sha256')}
                        if any(old_values[k] != row[k] for k in ('size', 'storage_path', 'sha256')):
                            raise ValueError(f'Immutable file conflict: {row["path"]}')
                        continue
                    existing[key] = row
                    new_rows.append(row)
                if new_rows:
                    # Parameter-bounded executemany bulk insert, no ORM object per file.
                    s.execute(File.__table__.insert(), new_rows)
                    deltas = {}
                    for row in new_rows:
                        n, size = deltas.get(row['dataset_id'], (0, 0))
                        deltas[row['dataset_id']] = (n + 1, size + row['size'])
                    for dataset_id, (n, size) in deltas.items():
                        s.execute(update(Dataset).where(Dataset.id == dataset_id).values(file_count=Dataset.file_count + n, total_bytes=Dataset.total_bytes + size, updated_at=now()))
                    counts['inserted'] += len(new_rows)
            counts['examined'] += len(batch)

        batch = []
        for line_number, row in enumerate(manifest, 1):
            try:
                dataset_id = mapping[row['dataset_slug']]
                path = relative_path(row['path'])
                storage = relative_path(row['storage_path'])
                # Restrict import registration to the archive namespace.
                if not storage.startswith('archive/'):
                    raise ValueError('Imported storage_path must be below archive/')
                size = row['size']
                if not isinstance(size, int) or isinstance(size, bool) or size < 0:
                    raise ValueError('Invalid file size')
                target = safe_path(root, storage)
                if not target.is_file() or target.stat().st_size != size:
                    raise ValueError(f'Missing file or size mismatch: {storage}')
                checksum = row.get('sha256')
                if checksum is not None and not re.fullmatch('[a-fA-F0-9]{64}', checksum):
                    raise ValueError('Invalid sha256')
                batch.append({'id': uid(), 'dataset_id': dataset_id, 'path': path, 'storage_path': storage,
                              'size': size, 'sha256': checksum.lower() if checksum else None,
                              'modified_at': row.get('modified_at') or now(),
                              'media_type': mimetypes.guess_type(path)[0] or 'application/octet-stream'})
                if len(batch) >= batch_size:
                    flush(batch)
                    batch = []
            except Exception as exc:
                raise ValueError(f'Manifest row {line_number}: {exc}') from exc
        flush(batch)
        return counts
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--batch-size', type=int, default=1000)
    args = parser.parse_args()
    root = os.getenv('DATA_ROOT', './backend/data')
    url = os.getenv('DATABASE_URL', f'sqlite:///{Path(root).resolve()}/catalog.db')
    with open(args.catalog, encoding='utf-8') as catalog_handle, open(args.manifest, encoding='utf-8') as manifest_handle:
        catalog = json.load(catalog_handle)
        rows = (json.loads(line) for line in manifest_handle if line.strip())
        print(json.dumps(ingest_catalog(catalog, rows, data_root=root, database_url=url, batch_size=args.batch_size)))


if __name__ == '__main__':
    main()
