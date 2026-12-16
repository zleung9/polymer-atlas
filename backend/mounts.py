"""Fail closed when the production data volume is missing or points elsewhere."""
import os
from pathlib import Path


def require_shared(root: Path):
    export = os.getenv('ATLAS_NFS_EXPORT')
    if not export:
        return
    source, path = export.split(':', 1)
    try:
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            mount, _, options = line.partition(' - ')
            fields, fs = mount.split(), options.split()
            if len(fields) < 6 or len(fs) < 3 or fs[0] not in ('nfs', 'nfs4'):
                continue
            target = Path(fields[4])
            if (root.is_relative_to(target) and fs[1] in (export, ':' + path)
                    and 'addr=' + source in fs[2].split(',') and 'rw' in fields[5].split(',')
                    and Path(fields[3]) == Path('/') and root.is_dir()
                    and root.stat().st_dev == target.stat().st_dev):
                return
    except OSError as exc:
        raise RuntimeError('Cannot verify the Atlas NFS volume') from exc
    raise RuntimeError('Atlas NFS mount missing or incorrect')
