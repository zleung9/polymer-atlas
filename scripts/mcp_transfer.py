"""Local MCP client: metadata/tools over MCP, file bytes over authenticated HTTP.

Requires backend/requirements.txt. Token is read only from ATLAS_TOKEN.
Never sends an arbitrary local path for the remote server to open.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


def checksum(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


async def call(session, name, args):
    result = await session.call_tool(name, args)
    if result.isError:
        raise RuntimeError('MCP tool failed: ' + str(result.content))
    if result.structuredContent is not None:
        return result.structuredContent
    return json.loads(next(x.text for x in result.content if x.type == 'text'))


def same_origin(url, base):
    a, b = urlsplit(url), urlsplit(base)
    if (a.scheme, a.netloc) != (b.scheme, b.netloc):
        raise RuntimeError('Server returned a transfer URL outside the configured origin')
    return url


async def run(args):
    token = os.environ.get('ATLAS_TOKEN')
    if not token:
        raise SystemExit('Set ATLAS_TOKEN in your environment; do not put credentials in commands or Git.')
    base = args.url.rstrip('/')
    headers = {'Authorization': 'Bearer ' + token}
    async with streamablehttp_client(base + '/mcp/', headers=headers) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            if args.command == 'search':
                result = await call(session, 'search_datasets', {'q': args.query})
            elif args.command == 'create':
                dataset = json.loads(Path(args.metadata).read_text())
                result = await call(session, 'create_dataset', {'dataset': dataset})
            elif args.command == 'upload':
                file = Path(args.file).expanduser().resolve(strict=True)
                if not file.is_file():
                    raise SystemExit('Upload input must be a regular file')
                digest = await asyncio.to_thread(checksum, file)
                size = file.stat().st_size
                dataset = await call(session, 'get_dataset', {'identifier': args.dataset})
                if args.resume_id:
                    upload = await call(session, 'get_upload_status', {'identifier': args.resume_id})
                    if upload.get('dataset_id') != dataset['id'] or upload.get('size') != size or upload.get('path') != (args.remote_path or file.name) or upload.get('sha256') != digest:
                        raise RuntimeError('Resume session does not match this dataset, path, size and checksum')
                else:
                    upload = await call(session, 'begin_upload', {'upload': {'dataset_id': dataset['id'], 'path': args.remote_path or file.name, 'size': size, 'sha256': digest}})
                print(json.dumps({'upload_id': upload['id'], 'offset': upload['offset']}, ensure_ascii=False), flush=True)
                transfer_url = same_origin(upload.get('upload_url') or base + '/api/uploads/' + upload['id'], base)
                async with httpx.AsyncClient(headers=headers, timeout=120) as client:
                    with file.open('rb') as f:
                        offset = upload['offset']
                        f.seek(offset)
                        while chunk := f.read(8 * 1024 * 1024):
                            response = await client.patch(transfer_url, content=chunk, headers={'Upload-Offset': str(offset), 'Content-Type': 'application/octet-stream'})
                            response.raise_for_status()
                            offset = response.json()['offset']
                result = await call(session, 'complete_upload', {'identifier': upload['id']})
                if result.get('sha256') != digest:
                    raise RuntimeError('Completed upload returned a different checksum')
                if args.commit:
                    version = await call(session, 'commit_version', {'identifier': dataset['id'], 'message': args.commit})
                    result = {'file': result, 'version': version}
            elif args.command == 'download':
                result = await call(session, 'get_download_url', {'identifier': args.file_id})
                url = same_origin(result['url'], base)
                target = Path(args.output).expanduser().resolve()
                if target.exists():
                    raise SystemExit('Destination already exists; choose a new output path')
                h = hashlib.sha256()
                size = 0
                async with httpx.AsyncClient(headers=headers, timeout=120) as client:
                    async with client.stream('GET', url) as response:
                        response.raise_for_status()
                        with target.open('xb') as out:
                            async for chunk in response.aiter_bytes(1024 * 1024):
                                out.write(chunk)
                                h.update(chunk)
                                size += len(chunk)
                if size != result['size'] or (result.get('sha256') and h.hexdigest() != result['sha256']):
                    raise RuntimeError('Downloaded file failed integrity check; do not use the output')
                result = {'output': str(target), 'bytes': size, 'sha256': h.hexdigest(), 'server_sha256_verified': bool(result.get('sha256'))}
            print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default=os.getenv('ATLAS_URL', 'http://10.26.15.53:18802'))
    sub = parser.add_subparsers(dest='command', required=True)
    search = sub.add_parser('search'); search.add_argument('query', nargs='?', default='')
    create = sub.add_parser('create'); create.add_argument('metadata', help='JSON dataset metadata')
    upload = sub.add_parser('upload'); upload.add_argument('--dataset', required=True); upload.add_argument('--file', required=True); upload.add_argument('--remote-path'); upload.add_argument('--resume-id'); upload.add_argument('--commit', help='Commit a version after upload with this message')
    download = sub.add_parser('download'); download.add_argument('--file-id', required=True); download.add_argument('--output', required=True)
    asyncio.run(run(parser.parse_args()))


if __name__ == '__main__':
    main()
