"""Backfill only enumerated, published files. Defaults to read-only resolution."""
import argparse
import json
import os
import sys
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.db import Dataset, File, Version, VersionFile
from backend.entities import FileIndex, index_file
from backend.storage import safe_path


def backfill(s, root, manifest, *, apply=False, resume=False, row_limit=None):
    if not isinstance(manifest, list) or not manifest:
        raise ValueError('Expected a non-empty JSON array')
    seen, results = set(), []
    for n, entry in enumerate(manifest, 1):
        required = {'dataset', 'revision', 'path'}
        if (not isinstance(entry, dict) or not required <= entry.keys() <= required | {'mapping'}
                or not all(isinstance(entry[k], str) and entry[k] for k in required)):
            raise ValueError(f'Invalid manifest entry {n}')
        target = (select(Dataset, File).select_from(Dataset)
                  .join(Version, Version.dataset_id == Dataset.id)
                  .join(VersionFile, Version.id == VersionFile.version_id)
                  .join(File, (File.id == VersionFile.file_id) & (File.dataset_id == Dataset.id))
                  .where(Dataset.slug == entry['dataset'], Version.version == entry['revision'],
                         File.path == entry['path']))
        found = s.execute(target.with_for_update(of=File) if apply else target).one_or_none()
        if found is None:
            raise ValueError(f'Entry {n} is not in the specified published manifest')
        d, f = found
        if f.id in seen:
            raise ValueError(f'Duplicate file at entry {n}')
        seen.add(f.id)
        path = safe_path(root, f.storage_path)
        if not path.is_file() or path.stat().st_size != f.size:
            raise ValueError(f'Entry {n} is missing or changed size')
        result = {'file_id': f.id, 'dataset': d.slug, 'revision': entry['revision'], 'path': f.path, 'size': f.size}
        existing = s.get(FileIndex, f.id) if resume else None
        if resume and (not isinstance(entry.get('mapping'), dict) or not entry['mapping']):
            raise ValueError('Resumable backfill requires an explicit mapping for every file')
        if existing:
            if existing.mapping != entry['mapping']:
                raise ValueError('Existing mapping differs. Review before rebuilding')
            result.update(skipped=True, mapped_rows=existing.mapped_rows, total_rows=existing.total_rows)
        elif apply:
            idx = index_file(s, d, f, root, entry.get('mapping'), row_limit=row_limit)
            if idx is None:
                raise ValueError(f'Entry {n} cannot be indexed. Check format and provide mapping.')
            result.update(mapped_rows=idx.mapped_rows, total_rows=idx.total_rows)
        results.append(result)
    return results


def resume_manifest(engine, root, manifest, *, apply=False, max_input_bytes, max_rows):
    """Preflight all selections, then commit individually. The index itself is the checkpoint."""
    if max_input_bytes <= 0 or max_rows <= 0:
        raise ValueError('Positive byte and row budgets required')
    with Session(engine) as s:
        plan = backfill(s, root, manifest, resume=True)
    if sum(item['size'] for item in plan if not item.get('skipped')) > max_input_bytes:
        raise ValueError('Input budget exceeded. Select a smaller manifest')
    if not apply:
        return plan
    results = []
    for entry in manifest:
        with Session(engine) as s, s.begin():
            if engine.dialect.name == 'sqlite':
                s.connection().exec_driver_sql('BEGIN IMMEDIATE')
            else:
                s.connection().exec_driver_sql("SET LOCAL lock_timeout = '5s'")
            result, = backfill(s, root, [entry], apply=True, resume=True, row_limit=max_rows)
        if not result.get('skipped'):
            max_rows -= result['total_rows']
        results.append(result)
        print(json.dumps(result, ensure_ascii=False), file=sys.stderr, flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--apply', action='store_true', help='Write the selected index rows')
    parser.add_argument('--resume', action='store_true', help='Commit each file separately, skip matching indexes')
    parser.add_argument('--max-input-mib', type=int)
    parser.add_argument('--max-rows', type=int)
    args = parser.parse_args()
    if not os.getenv('DATABASE_URL') or not os.getenv('DATA_ROOT'):
        parser.error('Set DATABASE_URL and DATA_ROOT explicitly')
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    engine = create_engine(os.environ['DATABASE_URL'])
    try:
        root = Path(os.environ['DATA_ROOT'])
        if args.resume:
            if not (args.max_input_mib and args.max_rows):
                parser.error('--resume requires --max-input-mib and --max-rows')
            result = resume_manifest(engine, root, manifest, apply=args.apply,
                                     max_input_bytes=args.max_input_mib * 1024**2, max_rows=args.max_rows)
        else:
            if args.max_input_mib is not None or args.max_rows is not None:
                parser.error('Budget options require --resume')
            with Session(engine) as s, s.begin():
                # Python sqlite3 legacy transaction mode otherwise commits the first SAVEPOINT.
                if engine.dialect.name == 'sqlite' and args.apply:
                    s.connection().exec_driver_sql('BEGIN IMMEDIATE')
                result = backfill(s, root, manifest, apply=args.apply)
        print(json.dumps({'applied': args.apply, 'files': result}, ensure_ascii=False))
    except HTTPException as exc:
        parser.error(str(exc.detail))
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
