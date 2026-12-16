"""Copy the old read-only Atlas archive onto the dedicated NFS export without replacing files."""
import hashlib
import os
import stat
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


def replicate(src, dst):
    info = src.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'Unexpected source type: {src}')
    if dst.is_symlink():
        raise ValueError('Unexpected symbolic link')
    if dst.exists():
        if not dst.is_file() or dst.stat().st_size != info.st_size or digest(src) != digest(dst):
            raise ValueError(f'Existing data differs: {dst}')
    else:
        partial = dst.with_name('.copy-' + uuid.uuid4().hex)
        h = hashlib.sha256()
        with src.open('rb') as inp, partial.open('xb') as out:
            while chunk := inp.read(4 * 1024 * 1024):
                h.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if (partial.stat().st_size != info.st_size or h.digest() != digest(partial)
                or src.stat().st_mtime_ns != info.st_mtime_ns):
            raise OSError(f'Copy verification failed: {src}')
        os.utime(partial, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.link(partial, dst)  # Publish exclusively. Never overwrite a destination.
        partial.unlink()
    return info.st_size


def main():
    mounts = Path('/proc/self/mountinfo').read_text().splitlines()
    if not any(' /data ' in line and ' - nfs4 :/polymer-multi-modal/polymer-atlas ' in line
               and 'addr=172.16.8.1' in line for line in mounts):
        raise SystemExit('Expected Atlas NFS export missing')
    if not os.statvfs('/src').f_flag & os.ST_RDONLY:
        raise SystemExit('Source must be mounted read-only')
    os.umask(0o077)
    start = time.monotonic()
    pending = []
    total = 0
    def fail(error):
        raise error
    with ThreadPoolExecutor(max_workers=4) as pool:
        for folder in ('archive', 'objects'):
            source = Path('/src') / folder
            if source.is_symlink() or not source.is_dir():
                raise ValueError('Missing source')
            for directory, dirs, names in os.walk(source, onerror=fail):
                here = Path(directory)
                target = Path('/data') / here.relative_to('/src')
                if target.is_symlink() or any((here / name).is_symlink() for name in dirs):
                    raise ValueError('Unexpected directory symlink')
                target.mkdir(exist_ok=True)
                for name in names:
                    pending.append(pool.submit(replicate, here / name, target / name))
        for i, future in enumerate(as_completed(pending), 1):
            total += future.result()
            if i % 2000 == 0 or i == len(pending):
                print(i, 'verified files,', total, 'bytes,', round(time.monotonic() - start), 'seconds', flush=True)


if __name__ == '__main__':
    main()
