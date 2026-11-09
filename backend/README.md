# Backend operations

Python 3.12+ on Linux or macOS. Deployment uses PostgreSQL; tests use SQLite. No active collectors or arbitrary server-path upload tools exist.

From repository root:

```sh
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
export DATA_ROOT=/data
export DATABASE_URL='postgresql+psycopg://USER:PASSWORD@postgres:5432/polymer'
export PUBLIC_BASE_URL='http://your-intranet-host:8000'
# Inject API_TOKEN from the deployment secret environment; do not commit it.
backend/.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8000
backend/.venv/bin/python -m pytest tests -q
```

`FRONTEND_DIST` defaults to `frontend/dist`; if present, the backend serves its assets and SPA routes. `MAX_UPLOAD_CHUNK_BYTES` defaults to 16 MiB. API and MCP mutation access fail closed with 503 if `API_TOKEN` is absent. Public catalog, preview, download, and version reads need no token. MCP requests, including initialization and reads, require `Authorization: Bearer ...`. TLS termination belongs at the intranet proxy when required; never expose a bearer token over untrusted plain HTTP.

Official Python MCP SDK Streamable HTTP transport is mounted at `/mcp/`; `/mcp` redirects to it. `PUBLIC_BASE_URL` sets generated upload/download URLs and the SDK allowed Host/Origin. Tools return JSON dictionaries (`structuredContent`), with text content provided by the SDK. `create_dataset` accepts `{dataset:{slug,name,...}}`; `begin_upload` accepts `{upload:{dataset_id,path,size,sha256?}}`; dataset/file/upload references in other tools use `identifier`. `commit_version` takes `identifier,message`. `search_datasets` accepts `q,category,tag,page,page_size`; `list_files` accepts `identifier,prefix,q,page,page_size`.

Upload lifecycle: POST `/api/uploads`; PATCH its upload URL with raw bytes, bearer token and `Upload-Offset`; GET the upload session to recover the committed offset after interruption; POST `/complete`. Chunks are bounded and buffered up to the configured limit. Concurrent writers serialize through POSIX `flock`; NFS storage must support working POSIX locks (NFSv4, no `nolock`). Data is flushed before the database offset commits; uncommitted bytes are truncated on retry. Completion performs a streaming SHA-256 pass and atomic rename on the same filesystem. A retry recovers a rename that preceded a database crash. Existing logical file paths return 409: use a new path or dataset for changed content. Completed files are immutable. Failed checksums require a fresh upload session. Abandoned upload sessions and their bytes are retained for operator inspection; there is no automated deletion policy.

The service user needs read access to `archive/` and write access to `objects/` and `uploads/` beneath `DATA_ROOT`; database storage is independent in PostgreSQL deployments. Keep archive directories read-only to the service in production. Local storage paths and every component are checked for symlinks. The data root and its parent directories must be trusted and must not be writable by untrusted operating-system users.

## Register an existing archive

Copy files into `DATA_ROOT/archive/<source-directory>/...` first. The importer never reads file contents or hashes the archive. It checks path containment, rejects symlinks, and verifies file sizes using metadata calls. Catalog JSON is an array of dataset metadata objects; `slug` is required. Explicit status values and `sha256:null` are accepted. Versions begin at `"0"`; supplied catalog `version` is ignored. Existing dataset metadata supplied by the catalog is refreshed. Manifest JSONL rows:

```json
{"dataset_slug":"example","path":"folder/file.csv","storage_path":"archive/example/folder/file.csv","size":1234,"sha256":null,"modified_at":"2026-01-01T00:00:00+00:00"}
```

```sh
backend/.venv/bin/python -m backend.import_catalog --catalog seed/catalog.json --manifest /data/manifest.jsonl --batch-size 1000
```

Use the same `DATA_ROOT` and `DATABASE_URL` as the running service. The library entry point is `backend.import_catalog.ingest_catalog(catalog, manifest_iterable, data_root=..., database_url=..., batch_size=1000)`. It streams manifest rows, batches SQL inserts, and updates counters incrementally. It performs no per-file database queries. Each batch commits independently; rerun after interruption. Existing file rows with matching path, storage path, size and checksum are skipped; conflicting immutable metadata fails clearly. Run one importer per catalog at a time. Files must stay immutable after registration. The importer reports `examined` and `inserted` counts.

Publish with POST `/api/datasets/{id}/versions` and `{message:"..."}`. Version numbers are numeric strings. Snapshots preserve descriptive metadata, counts and immutable file membership through a database-side insert/select. GET `/api/datasets/{id}/versions/{version}` returns metadata; append `/files?page=1&page_size=50` for snapshot file records and their permanent download IDs. No file-list materialization in Python is required when publishing large datasets.

Schema initialization uses SQLAlchemy `create_all` for this initial release. Back up database and archive/object storage together; future schema changes need explicit migrations before upgrading. PostgreSQL is the production database; SQLite is for tests and local single-node evaluation.
