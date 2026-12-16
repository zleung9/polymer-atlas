"""Synchronous, version-aware client for the Polymer Atlas v1 HTTP API."""
from __future__ import annotations

import getpass
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from .transfer import IntegrityError, check_path, destination, digest, download


class AtlasError(RuntimeError):
    """An Atlas response error. Inspect status_code and detail for recovery."""

    def __init__(self, status_code: int, detail):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Atlas HTTP {status_code}: {detail}")


class Dataset(list):
    """Materialized rows. Use streaming=True instead for large datasets."""

    def to_pandas(self):
        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError("Install polymer-atlas with the pandas extra, or install pandas>=2") from exc
        return pd.DataFrame.from_records(self)


@dataclass(frozen=True)
class ValidationReport:
    passed: bool
    errors: list[dict]
    raw: dict


class AtlasClient:
    def __init__(self, url: str | None = None, token: str | None = None, *,
                 timeout: float = 120, transport: httpx.BaseTransport | None = None):
        url = (url or os.environ.get("ATLAS_URL", "")).rstrip("/")
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
                or parts.query or parts.fragment):
            raise ValueError("Set ATLAS_URL to the Atlas site URL without credentials or query parameters")
        token = (token or os.environ.get("ATLAS_TOKEN", "")).strip()
        if not token or any(c.isspace() for c in token):
            raise ValueError("Set ATLAS_TOKEN to a personal access token or use AtlasClient.login()")
        self._http = httpx.Client(
            base_url=url.removesuffix("/api/v1") + "/api/v1/", timeout=timeout,
            headers={"Authorization": f"Bearer {token}"}, transport=transport, follow_redirects=False,
        )

    @classmethod
    def login(cls, url: str | None = None, token: str | None = None, **options) -> AtlasClient:
        """Verify a personal token, prompting without echo if none was supplied."""
        token = token or os.environ.get("ATLAS_TOKEN") or getpass.getpass("Atlas personal token: ")
        client = cls(url, token, **options)
        try:
            client.me()
        except BaseException:
            client.close()
            raise
        return client

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._http.close()

    @staticmethod
    def _id(value: str) -> str:
        if not value or value in (".", "..") or "/" in value or "\\" in value:
            raise ValueError("Expected a single dataset slug or identifier")
        return quote(value, safe="")

    @staticmethod
    def _check(response: httpx.Response):
        if not response.is_success:
            response.read()
            try:
                detail = response.json().get("detail", response.reason_phrase)
            except (ValueError, AttributeError):
                detail = response.reason_phrase
            raise AtlasError(response.status_code, detail)

    def _request(self, method, path, **kwargs) -> dict:
        response = self._http.request(method, path, **kwargs)
        self._check(response)
        return response.json()

    def _get(self, path, **params) -> dict:
        return self._request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def me(self) -> dict:
        return self._get("auth/me")

    def list_datasets(self, search="", *, page=1, page_size=24, category=None, tag=None,
                      status=None, sort=None) -> dict:
        return self._get("datasets", q=search, page=page, page_size=page_size, category=category,
                         tag=tag, status=status, sort=sort)

    def create_dataset(self, slug: str, name: str, **fields) -> dict:
        return self._request("POST", "datasets", json={"slug": slug, "name": name, **fields})

    def get_card(self, dataset: str, *, revision=None) -> dict:
        return self._get(f"datasets/{self._id(dataset)}/card", revision=revision)

    def compare_revisions(self, dataset: str, base: str | int, target: str | int, *,
                          page=1, page_size=25) -> dict:
        """Return card changes, totals and one page of file changes from base to target."""
        return self._get(f"datasets/{self._id(dataset)}/compare", base=base, target=target,
                         page=page, page_size=page_size)

    def search_entities(self, query: str, *, page=1, page_size=20) -> dict:
        return self._get("search", q=query, scope="entities", page=page, page_size=page_size)

    def get_entity(self, entity_id: str) -> dict:
        return self._get(f"entities/{self._id(entity_id)}")

    def iter_records(self, entity_id: str, *, kind=None, property=None, dataset=None,
                     revision=None, limit=50) -> Iterator[dict]:
        if revision is not None and not dataset:
            raise ValueError("Specify dataset when selecting a revision")
        cursor = None
        while True:
            data = self._get(f"entities/{self._id(entity_id)}/records", cursor=cursor, limit=limit,
                             kind=kind, property=property, dataset=dataset, revision=revision)
            yield from data["items"]
            if not data.get("next_cursor"):
                return
            if data["next_cursor"] == cursor:
                raise IntegrityError("Record cursor did not advance")
            cursor = data["next_cursor"]

    def list_subsets(self, dataset: str, *, revision=None) -> dict:
        return self._get(f"datasets/{self._id(dataset)}/subsets", revision=revision)

    def statistics(self, dataset: str, *, subset=None, revision=None) -> dict:
        return self._get(f"datasets/{self._id(dataset)}/statistics", subset=subset, revision=revision)

    def get_frame(self, dataset: str, *, subset: str, index=0, revision=None) -> dict:
        return self._get(f"datasets/{self._id(dataset)}/frame", subset=subset, index=index,
                         revision=revision)

    def query(self, dataset: str, sql: str, *, subset=None, revision=None) -> dict:
        body = {"sql": sql, "subset": subset, "revision": revision}
        return self._request("POST", f"datasets/{self._id(dataset)}/query",
                             json={k: v for k, v in body.items() if v is not None})

    def _pages(self, dataset, endpoint, revision, page_size, **params):
        path = f"datasets/{self._id(dataset)}/{endpoint}"
        page = 1
        count = 0
        while True:
            data = self._get(path, page=page, page_size=page_size, revision=revision, **params)
            if revision is None:
                revision = data["revision"]
            if not revision or str(data["revision"]) != str(revision) or data["page"] != page:
                raise IntegrityError("Unexpected revision or page number")
            items = data["rows" if endpoint == "rows" else "items"]
            for item in items:
                yield revision, item
            count += len(items)
            if count >= data["total"]:
                return
            if not items:
                raise IntegrityError("Incomplete pagination")
            page += 1

    def load_dataset(self, dataset: str, *, subset=None, revision=None, streaming=False,
                     page_size=100, q=None, sort=None, order=None) -> Dataset | Iterator[dict]:
        """Read a table. Pagination is pinned to the first response's revision."""
        pages = self._pages(dataset, "rows", revision, page_size, subset=subset, q=q, sort=sort, order=order)
        rows = (row for _, row in pages)
        return rows if streaming else Dataset(rows)

    def snapshot_download(self, dataset: str, local_dir, *, revision=None, allow_patterns=None,
                          require_hash=False) -> list[Path]:
        """Download matching files. Existing verified files are reused, never overwritten."""
        root = Path(local_dir).expanduser().resolve()
        if isinstance(allow_patterns, str):
            allow_patterns = [allow_patterns]
        paths = []
        for version, item in self._pages(dataset, "snapshot", revision, 100):
            if allow_patterns is not None and not any(fnmatchcase(item["path"], p) for p in allow_patterns):
                continue
            paths.append(download(self, item, version, destination(root, item["path"]), require_hash))
        return paths

    def download_file(self, dataset: str, path: str, local_dir, *, revision=None,
                      require_hash=False) -> Path:
        """Resolve an exact logical path via the version manifest, then verify its bytes."""
        check_path(path)
        for version, item in self._pages(dataset, "snapshot", revision, 100, prefix=path):
            if item["path"] == path:
                target = destination(Path(local_dir).expanduser().resolve(), path)
                return download(self, item, version, target, require_hash)
        raise FileNotFoundError(path)

    def begin_batch(self, dataset: str, *, base_version=None, idempotency_key=None) -> Batch:
        key = idempotency_key if idempotency_key is not None else uuid.uuid4().hex
        body = {"idempotency_key": key}
        if base_version is not None:
            body["base_version"] = str(base_version)
        data = self._request("POST", f"datasets/{self._id(dataset)}/batches", json=body)
        return Batch(self, data["id"])

    def get_batch(self, batch_id: str) -> Batch:
        """Reopen a batch by its saved identifier, including after a restart."""
        return Batch(self, self._get(f"batches/{self._id(batch_id)}")["id"])


class Batch:
    def __init__(self, client: AtlasClient, batch_id: str):
        self.client = client
        self.id = batch_id
        self._path = f"batches/{client._id(batch_id)}"

    def status(self) -> dict:
        return self.client._get(self._path)

    def update_card(self, **fields) -> dict:
        return self.client._request("PUT", f"{self._path}/card", json=fields)

    def upload_file(self, file, path=None, *, subset=None, kind="auto", chunk_size=8 * 1024 * 1024) -> dict:
        """Re-registering the same content returns its last server-acknowledged offset."""
        source = Path(file).expanduser()
        if source.is_symlink() or not source.is_file():
            raise ValueError(f"Expected a regular file: {source}")
        if not 1 <= chunk_size <= 16 * 1024 * 1024:
            raise ValueError("chunk_size must be between 1 byte and 16 MiB")
        size = source.stat().st_size
        body = {"path": check_path(path if path is not None else source.name),
                "size": size, "sha256": digest(source), "kind": kind}
        if subset is not None:
            body["subset"] = subset
        base = f"{self._path}/files"
        result = self.client._request("POST", base, json=body)
        if any(result[k] != body[k] for k in ("size", "sha256", "path")) or not 0 <= result["offset"] <= size:
            raise IntegrityError("Upload session does not match local file")
        url = f"{base}/{self.client._id(result['id'])}"
        with source.open("rb") as fp:
            fp.seek(result["offset"])
            while fp.tell() < size:
                headers = {"Upload-Offset": str(fp.tell()), "Content-Type": "application/octet-stream"}
                chunk = fp.read(min(chunk_size, size - fp.tell()))
                if not chunk:
                    raise IntegrityError("Local file was truncated during upload")
                result = self.client._request("PATCH", url, headers=headers, content=chunk)
                if result["offset"] != fp.tell():
                    raise IntegrityError("Server acknowledged an unexpected upload offset")
            if fp.read(1):
                raise IntegrityError("Local file grew during upload")
        return result

    def upload_folder(self, folder, *, prefix="", **options) -> list[dict]:
        """Upload a directory in path order, excluding hidden files and symbolic links."""
        root = Path(folder).expanduser()
        if root.is_symlink() or not root.is_dir():
            raise NotADirectoryError(root)
        results = []
        for source in sorted(root.rglob("*")):
            relative = source.relative_to(root)
            if source.is_symlink() or not source.is_file() or any(p.startswith(".") for p in relative.parts):
                continue
            path = f"{prefix}/{relative.as_posix()}" if prefix else relative.as_posix()
            results.append(self.upload_file(source, path, **options))
        if not results:
            raise ValueError("No visible regular files to upload")
        return results

    def validate(self) -> ValidationReport:
        data = self.client._request("POST", f"{self._path}/validate")
        return ValidationReport(data["passed"], data["errors"], data)

    def publish(self, message="") -> dict:
        return self.client._request("POST", f"{self._path}/publish", json={"message": message})
