"""Inventory a copied archive and verify it against its read-only source.

Files are indexed only after the copy succeeds. Hidden repository/cache metadata
remain in the archive but are not published in the web file browser. Symlinks
are never followed. SHA-256 is computed for files <=8 MiB; larger files use the
successful rsync transfer checksum plus source/destination size+mtime verification.
"""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--source', required=True)
    p.add_argument('--archive', required=True)
    p.add_argument('--catalog', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--report', required=True)
    p.add_argument('--hash-max', type=int, default=8 * 1024 * 1024)
    p.add_argument('--exclude-top', action='append', default=[])
    p.add_argument('--only-top', action='append', default=[])
    args = p.parse_args()
    source, archive = Path(args.source).resolve(), Path(args.archive).resolve()
    if not source.is_dir() or not archive.is_dir() or source == archive:
        raise SystemExit('Source and archive must be existing distinct directories')
    catalog = json.loads(Path(args.catalog).read_text())
    mapping = {x['metadata']['directory']: x['slug'] for x in catalog}
    summary = defaultdict(lambda: {'files': 0, 'bytes': 0, 'sha256_files': 0})
    report = {'source': str(source), 'archive': str(archive), 'excluded': [], 'errors': [], 'indexed_files': 0, 'indexed_bytes': 0, 'verification': 'all indexed regular files: size+mtime; SHA-256 comparison <= hash_max; rsync transfer checksums for copied payload', 'hash_max': args.hash_max}
    with Path(args.output).open('w') as out:
        for current, dirs, files in os.walk(source, followlinks=False):
            if Path(current) == source:
                dirs[:] = [name for name in dirs if name not in args.exclude_top and (not args.only_top or name in args.only_top)]
                if '.' in args.exclude_top or (args.only_top and '.' not in args.only_top):
                    files = []
            valid_dirs = []
            for name in sorted(dirs):
                rel = (Path(current) / name).relative_to(source)
                if name.startswith('.') or (Path(current) / name).is_symlink() or name in ('__pycache__', 'node_modules', '.venv', 'venv'):
                    report['excluded'].append({'path': str(rel), 'reason': 'repository/cache metadata or symlink directory'})
                else:
                    valid_dirs.append(name)
            dirs[:] = valid_dirs
            for name in sorted(files):
                src = Path(current) / name
                rel = src.relative_to(source)
                if name.startswith('.') or name.endswith('.pyc') or src.is_symlink():
                    report['excluded'].append({'path': str(rel), 'reason': 'hidden/cache file or symlink'})
                    continue
                st = src.stat()
                if not stat.S_ISREG(st.st_mode):
                    report['excluded'].append({'path': str(rel), 'reason': 'non-regular file'})
                    continue
                key = rel.parts[0] if len(rel.parts) > 1 else '.'
                if key not in mapping:
                    report['errors'].append({'path': str(rel), 'reason': 'no dataset mapping'})
                    continue
                dst = archive / rel
                try:
                    if dst.is_symlink():
                        raise ValueError('destination symlink')
                    dt = dst.stat()
                    if dt.st_size != st.st_size or abs(dt.st_mtime-st.st_mtime) > 1:
                        raise ValueError('source/destination size or mtime mismatch')
                    checksum = None
                    if st.st_size <= args.hash_max:
                        checksum = sha(src)
                        if sha(dst) != checksum:
                            raise ValueError('SHA-256 mismatch')
                    final = src.stat()
                    if final.st_size != st.st_size or final.st_mtime_ns != st.st_mtime_ns:
                        raise ValueError('source changed during verification')
                    row = {'dataset_slug': mapping[key], 'path': '/'.join(rel.parts[1:]) if key != '.' else name, 'storage_path': 'archive/' + rel.as_posix(), 'size': st.st_size, 'sha256': checksum, 'modified_at': datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()}
                    out.write(json.dumps(row, ensure_ascii=False)+'\n')
                    summary[mapping[key]]['files'] += 1
                    summary[mapping[key]]['bytes'] += st.st_size
                    summary[mapping[key]]['sha256_files'] += int(checksum is not None)
                    report['indexed_files'] += 1
                    report['indexed_bytes'] += st.st_size
                except (OSError, ValueError) as exc:
                    report['errors'].append({'path': str(rel), 'reason': str(exc)})
    report['datasets'] = dict(summary)
    report['selection'] = {'only_top': args.only_top, 'exclude_top': args.exclude_top}
    report['completed_at'] = datetime.now(timezone.utc).isoformat()
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps({k: report[k] for k in ('indexed_files','indexed_bytes','completed_at')}), flush=True)
    print('Errors:', len(report['errors']), 'Excluded:', len(report['excluded']), flush=True)
    if report['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
