"""Local file integrity checks and resumable, no-clobber downloads."""
import hashlib
import os
import re
import warnings
from pathlib import Path
from uuid import uuid4


class IntegrityError(ValueError):
    """The received data or offset disagrees with the manifest."""


def check_path(value: str) -> str:
    if (not value or any(part in ("", ".", "..") for part in value.split("/"))
            or any(c in "\\:" or ord(c) < 32 for c in value)):
        raise ValueError(f"Unsafe relative path: {value!r}")
    return value


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def destination(root: Path, relative: str) -> Path:
    target = root
    for segment in check_path(relative).split("/"):
        target = target / segment
        if target.is_symlink():
            raise ValueError(f"Refusing to write through symlink: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def download(client, item: dict, revision: str, target: Path, require_hash: bool) -> Path:
    size = int(item["size"])
    checksum = (item.get("sha256") or "").lower()
    if size < 0 or (checksum and not re.fullmatch("[a-f0-9]{64}", checksum)):
        raise IntegrityError("Invalid manifest size or checksum")
    if not checksum:
        if require_hash:
            raise IntegrityError(f"No published SHA-256 for {item['path']}")
        warnings.warn(f"No published SHA-256 for {item['path']}, checking size only", stacklevel=3)
    if target.exists():
        if checksum and target.is_file() and target.stat().st_size == size and digest(target) == checksum:
            return target
        raise FileExistsError(f"Existing file cannot be verified or differs: {target}")

    # A partial transfer is tied to the exact expected bytes, never just the filename.
    key = hashlib.sha256(f"{item['id']}:{checksum}:{target.name}".encode()).hexdigest()
    # Persist only a random correlation ID with the partial file, never a credential.
    parts = [p for p in target.parent.glob(f'.atlas-{key}.*.part')
             if re.fullmatch(r'[0-9a-f]{32}', p.name.split('.')[-2])]
    if len(parts) > 1:
        raise IntegrityError('Multiple partial downloads found for this target')
    download_id = parts[0].name.split('.')[-2] if parts else uuid4().hex
    part = target.with_name(f'.atlas-{key}.{download_id}.part')
    legacy = target.with_name(f'.atlas-{key}.part')
    if not parts and legacy.is_file() and not legacy.is_symlink() and legacy.stat().st_nlink == 1:
        part = legacy
    if part.is_symlink() or (part.exists() and (not part.is_file() or part.stat().st_nlink != 1)):
        raise ValueError(f"Unsafe temporary path: {part}")
    offset = part.stat().st_size if checksum and part.exists() else 0
    if offset >= size and (not checksum or offset != size or not part.exists() or digest(part) != checksum):
        offset = 0
    if not offset or offset < size:
        headers = {"Accept-Encoding": "identity", "X-Atlas-Download-ID": download_id}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        url = f"files/{client._id(item['id'])}/download"
        with client._http.stream("GET", url, headers=headers, params={"revision": revision}) as response:
            client._check(response)
            if response.status_code == 206:
                if response.headers.get("Content-Range") != f"bytes {offset}-{size - 1}/{size}":
                    raise IntegrityError("Incorrect Content-Range for resumed download")
            elif response.status_code == 200:
                offset = 0  # Server ignored Range. Restart with the complete response.
            else:
                raise IntegrityError(f"Unexpected download status {response.status_code}")
            with part.open("ab" if offset else "wb") as out:
                for chunk in response.iter_bytes():
                    if out.tell() + len(chunk) > size:
                        raise IntegrityError("Download exceeded declared size")
                    out.write(chunk)
    if part.stat().st_size != size:
        raise IntegrityError("Incomplete download, retry to resume")
    if checksum and digest(part) != checksum:
        raise IntegrityError(f"SHA-256 mismatch for {item['path']}")
    # Link in the same directory so publishing is atomic and cannot clobber user data.
    os.link(part, target)
    part.unlink()
    return target
