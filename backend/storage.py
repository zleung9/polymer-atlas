"""Local immutable object storage with strict relative path validation."""
import fcntl
import os
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from fastapi import HTTPException


def relative_path(value: str) -> str:
    if not value or '\\' in value or '\x00' in value or any(ord(c) < 32 for c in value):
        raise ValueError('Invalid relative path')
    p = PurePosixPath(value)
    if p.is_absolute() or any(x in ('', '.', '..') for x in value.split('/')) or ':' in value:
        raise ValueError('Path must be a normalized relative POSIX path')
    return value


def safe_path(root: Path, value: str) -> Path:
    relative_path(value)
    candidate = root / value
    current = root
    for part in PurePosixPath(value).parts:
        current = current / part
        if current.is_symlink():
            raise HTTPException(400, 'Symlink storage paths are forbidden')
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise HTTPException(400, 'Storage path escapes data root')
    return candidate


@contextmanager
def upload_lock(root: Path, upload_id: str):
    # flock is shared across worker processes and released after process crashes.
    directory = safe_path(root, 'uploads')
    directory.mkdir(parents=True, exist_ok=True)
    lock = safe_path(root, f'uploads/{upload_id}.lock')
    with open(lock, 'a+b') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
