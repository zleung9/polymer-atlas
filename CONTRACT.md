# Implementation contract

Build a production-minded small lab dataset portal. No active collectors. CPU75 aarch64 Docker deployment. Public intranet catalog/preview; bearer token required for every upload and download, mutations and MCP. Every upload/download is appended to an audit log. Do not expose tokens in UI or Git. Lead owns deployment/import/docs/root files. Backend teammate owns backend/ and tests/. Frontend teammate owns frontend/ only. Shared API contract below; coordinate changes with lead.

Stack: FastAPI + SQLAlchemy with PostgreSQL in deployment (SQLite usable tests). React/TypeScript Vite frontend built static served by backend. Official Python mcp SDK Streamable HTTP mounted /mcp (support /mcp/ endpoint); authenticated middleware. Persistent DATA_ROOT=/data; imported files under /data/archive/<source-directory>/..., new uploads /data/objects/.... DB separate local bind directory.

GET /api/stats -> {datasets,total_files,total_bytes,categories:[{name,count}],status_counts:{...}}
GET /api/datasets?q=&category=&tag=&status=&sort=updated&page=1&page_size=24 -> {items:Dataset[],total,page,page_size}
GET /api/datasets/{id_or_slug} -> Dataset
Dataset: {id:string,slug,name,subtitle,description,overview_markdown,category,tags:string[],status:'available'|'partial'|'metadata_only',source_url,license,owner,version,created_at,updated_at,file_count,total_bytes,featured:boolean,source_path,metadata:object}
GET /api/datasets/{id_or_slug}/files?prefix=&q=&page=1&page_size=50 -> {items:File[],total,page,page_size}
File: {id:string,path,size,sha256:string|null,media_type,modified_at}
GET /api/files/{id}/download -> streaming FileResponse (range supported); bearer token required; audit logged
GET /api/files/{id}/preview -> {kind:'text'|'table'|'unsupported',content?:string,columns?:string[],rows?:any[][],truncated:boolean}. bounded text/CSV/JSON; never execute serialized formats or render raw HTML.
GET /api/datasets/{id_or_slug}/versions -> {items:[{version,created_at,file_count,total_bytes,message}]}
POST /api/datasets (bearer auth) -> Dataset
PATCH /api/datasets/{id} (bearer auth) -> Dataset (descriptive metadata only)
POST /api/uploads {dataset_id,path,size,sha256?} (auth) -> {id,upload_url,offset}
PATCH /api/uploads/{id} raw binary body with Upload-Offset header (auth) -> {id,offset}; bounded chunks, sequential consistent offset, persist sessions/restart safety.
POST /api/uploads/{id}/complete (auth) -> File; validate expected size/checksum. File visible after completed. No overwrite historical files.
GET /api/uploads/{id} auth -> status
POST /api/datasets/{id}/versions {message} auth -> version snapshot
GET /api/v1 -> discovery; /api/v1/datasets, /api/v1/datasets/{id}/files read APIs require bearer token
POST /api/v1/uploads, PATCH /api/v1/uploads/{id}, POST /api/v1/uploads/{id}/complete -> token-protected upload same semantics as /api/uploads
GET /api/v1/files/{id}/download -> token-protected download
POST /api/v1/tokens (admin) -> issue member token {name,owner,scopes}; GET /api/v1/tokens; POST /api/v1/tokens/{id}/revoke
GET /api/v1/audit-logs (admin) -> upload/download audit records
MCP tools: search_datasets,get_dataset,list_files,create_dataset,begin_upload,get_upload_status,complete_upload,commit_version,get_download_url. Large file bytes transferred HTTP by client, not as tool payload. URLs based on PUBLIC_BASE_URL.
GET /api/health -> health and database status.

Frontend: reference Intern InkStone warm ivory (#faf9f6), ink/navy typography, fixed pale sidebar (~220px), restrained serif Chinese headings, scientific geometric colored card covers. Search and category/tag filters; stats + featured three-column row then dataset cards. Detail header cover/name/meta + tabs 概述/文件/版本/MCP 使用 and related sidebar. File search/list/pagination, preview modal, actual downloads. Responsive. Routes /dataset, /dataset/:slug, /connect, /storage. No fake metrics, no active collection or fake user actions. API errors/loading/empty states. No frontend credentials hardcoded. Brand 暂名 'Polymer Atlas · 课题组数据平台'. MCP docs explain bearer env config and local HTTP upload, not arbitrary server local path reading.

Import lead will populate via backend service/model helper or command. Backend must expose documented ingest helper that registers a Dataset and file records for ALREADY COPIED files inside DATA_ROOT, preserving relative paths and bulk performance. Lead supplies catalog JSON and file manifest JSONL including sha256 if computed; imported files immutable and no external symlink following. Provide backend/import_catalog.py CLI --catalog ... --manifest ... supporting idempotent inserts. Manifest rows {dataset_slug,path,storage_path,size,sha256,modified_at}; storage_path relative to DATA_ROOT. Catalog list Dataset-like metadata. Never store source credentials.
