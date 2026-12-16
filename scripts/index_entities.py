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
from backend.entities import index_file
from backend.storage import safe_path


def backfill(s, root, manifest, *, apply=False):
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
        result = {'file_id': f.id, 'dataset': d.slug, 'revision': entry['revision'], 'path': f.path}
        if apply:
            idx = index_file(s, d, f, root, entry.get('mapping'))
            if idx is None:
                raise ValueError(f'Entry {n} cannot be indexed. Check format and provide mapping.')
            result.update(mapped_rows=idx.mapped_rows, total_rows=idx.total_rows)
        results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--apply', action='store_true', help='Write index rows in one transaction')
    args = parser.parse_args()
    if not os.getenv('DATABASE_URL') or not os.getenv('DATA_ROOT'):
        parser.error('Set DATABASE_URL and DATA_ROOT explicitly')
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    engine = create_engine(os.environ['DATABASE_URL'])
    try:
        with Session(engine) as s, s.begin():
            # Python sqlite3 legacy transaction mode otherwise commits the first SAVEPOINT.
            if engine.dialect.name == 'sqlite' and args.apply:
                s.connection().exec_driver_sql('BEGIN IMMEDIATE')
            result = backfill(s, Path(os.environ['DATA_ROOT']), manifest, apply=args.apply)
        print(json.dumps({'applied': args.apply, 'files': result}, ensure_ascii=False))
    except HTTPException as exc:
        parser.error(str(exc.detail))
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
