import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from backend.main import create_app
from backend.db import File, Version, VersionFile
from backend.import_catalog import ingest_catalog

AUTH = {'Authorization': 'Bearer test-secret'}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('MAX_UPLOAD_CHUNK_BYTES', '16')
    root = tmp_path / 'data'
    root.mkdir()
    url = f'sqlite:///{tmp_path}/test.db'
    return root, url


def make_app(env, token='test-secret'):
    root, url = env
    return create_app(url, root, token, 'http://testserver', legacy_writes=True)


@pytest.fixture
def client(env):
    with TestClient(make_app(env)) as client:
        yield client


def dataset(client, slug='polymer'):
    response = client.post('/api/datasets', headers=AUTH, json={'slug': slug, 'name': 'Polymer', 'tags': ['MD', 'DFT'], 'metadata': {'provenance': 'local'}})
    assert response.status_code == 201, response.text
    return response.json()


def begin(client, d, path='folder/test.txt', content=b'hello world', checksum=None):
    body = {'dataset_id': d['id'], 'path': path, 'size': len(content)}
    if checksum:
        body['sha256'] = checksum
    r = client.post('/api/uploads', headers=AUTH, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def append(client, u, offset, body):
    return client.patch('/api/uploads/' + u['id'], headers={**AUTH, 'Upload-Offset': str(offset)}, content=body)


def complete(client, u):
    return client.post('/api/uploads/' + u['id'] + '/complete', headers=AUTH)


def uploaded(client, d, path='file.txt', content=b'hello'):
    u = begin(client, d, path, content)
    assert append(client, u, 0, content).status_code == 200
    r = complete(client, u)
    assert r.status_code == 200, r.text
    return r.json()


def test_catalog_security_and_filters(client):
    assert client.get('/api/health').json()['database'] == 'ok'
    assert client.post('/api/datasets', json={'slug': 'x', 'name': 'x'}).status_code == 401
    assert client.post('/api/datasets', headers={'Authorization': 'Bearer wrong'}, json={}).status_code == 401
    d = dataset(client)
    assert isinstance(d['id'], str)
    assert client.get('/api/datasets/polymer').json()['id'] == d['id']
    assert client.get('/api/datasets?tag=MD&q=Poly').json()['total'] == 1
    assert client.get('/api/datasets?tag=M').json()['total'] == 0
    assert client.get('/api/datasets?q=%').json()['total'] == 0
    assert client.get('/api/datasets?page_size=999999').status_code == 422
    assert client.patch('/api/datasets/' + d['id'], headers=AUTH, json={'file_count': 100}).status_code == 422
    assert client.patch('/api/datasets/' + d['id'], headers=AUTH, json={'name': None}).status_code == 422
    assert client.patch('/api/datasets/' + d['id'], headers=AUTH, json={'description': 'changed'}).json()['description'] == 'changed'
    assert client.get('/api/stats').json()['datasets'] == 1


@pytest.mark.parametrize('path', ['../secret', '/absolute', 'a/../../b', 'a\\b', 'a//b', './a', 'a/./b', 'a\x00b', 'C:/temp', 'a/'])
def test_upload_path_validation(client, path):
    d = dataset(client)
    assert client.post('/api/uploads', headers=AUTH, json={'dataset_id': d['id'], 'path': path, 'size': 0}).status_code == 422


def test_resume_restart_checksum_range_and_snapshot(env):
    payload = b'hello world'
    with TestClient(make_app(env)) as c:
        d = dataset(c)
        u = begin(c, d, content=payload, checksum=hashlib.sha256(payload).hexdigest().upper())
        assert append(c, u, 0, payload[:5]).json()['offset'] == 5
        assert append(c, u, 0, b'oops').status_code == 409
        assert complete(c, u).status_code == 409
        assert c.get(f'/api/datasets/{d["id"]}/files').json()['total'] == 0
    # Simulate a crash after bytes flushed but before committed database offset.
    part = env[0] / 'uploads' / (u['id'] + '.part')
    with part.open('ab') as f:
        f.write(b'uncommitted')
    with TestClient(make_app(env)) as c:
        assert c.get('/api/uploads/' + u['id']).status_code == 401
        assert c.get('/api/uploads/' + u['id'], headers=AUTH).json()['offset'] == 5
        assert append(c, u, 5, payload[5:]).json()['offset'] == len(payload)
        f = complete(c, u).json()
        assert f['sha256'] == hashlib.sha256(payload).hexdigest()
        assert complete(c, u).json()['id'] == f['id']
        assert c.get('/api/files/' + f['id'] + '/download', headers=AUTH).content == payload
        partial = c.get('/api/files/' + f['id'] + '/download', headers={**AUTH, 'Range': 'bytes=1-4'})
        assert partial.status_code == 206
        assert partial.content == payload[1:5]
        assert c.get('/api/files/' + f['id'] + '/preview').json()['content'] == payload.decode()
        assert c.post('/api/uploads', headers=AUTH, json={'dataset_id': d['id'], 'path': f['path'], 'size': 0}).status_code == 409
        v = c.post(f'/api/datasets/{d["id"]}/versions', headers=AUTH, json={'message': 'baseline'})
        assert v.status_code == 201, v.text
        assert v.json()['file_count'] == 1
        uploaded(c, d, 'new.txt')
        versions = c.get(f'/api/datasets/{d["id"]}/versions').json()['items']
        assert versions[0]['total_bytes'] == len(payload)
        historical = c.get(f'/api/datasets/{d["id"]}/versions/1/files').json()
        assert historical['total'] == 1 and historical['items'][0]['id'] == f['id']
        assert c.get(f'/api/datasets/{d["id"]}/versions/1').json()['dataset']['version'] == '1'
        assert c.get(f'/api/datasets/{d["id"]}/versions/999').status_code == 404
        assert c.get('/api/stats').json()['total_files'] == 2
        with c.app.state.sessions() as s:
            assert s.scalar(select(func.count()).select_from(VersionFile)) == 1
            assert s.scalar(select(Version)).snapshot['name'] == 'Polymer'


def test_chunk_limits_checksums_zero_and_concurrency(client):
    d = dataset(client)
    u = begin(client, d, content=b'x' * 30)
    assert append(client, u, 0, b'x' * 17).status_code == 413
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: append(client, u, 0, b'abc').status_code, range(2)))
    assert sorted(results) == [200, 409]
    bad = begin(client, d, 'bad.txt', b'a', '0' * 64)
    assert append(client, bad, 0, b'xx').status_code == 413
    assert append(client, bad, 0, b'a').status_code == 200
    assert complete(client, bad).status_code == 422
    assert client.get(f'/api/datasets/{d["id"]}/files').json()['total'] == 0
    empty = begin(client, d, 'empty.txt', b'')
    assert complete(client, empty).json()['size'] == 0


def test_symlink_download_and_preview_bounds(client, env):
    d = dataset(client)
    f = uploaded(client, d, 'evil.html', b'<script>x')
    assert client.get('/api/files/' + f['id'] + '/preview').json()['kind'] == 'unsupported'
    with client.app.state.sessions() as s:
        storage = s.get(File, f['id']).storage_path
    target = env[0] / storage
    target.unlink()
    target.symlink_to('/etc/passwd')
    assert client.get('/api/files/' + f['id'] + '/download', headers=AUTH).status_code == 400


def test_mcp_streamable_protocol_and_auth(client):
    assert client.post('/mcp/', json={}).status_code == 401
    assert client.post('/mcp', json={}).status_code == 401
    headers = {**AUTH, 'Accept': 'application/json, text/event-stream'}
    r = client.post('/mcp/', headers=headers, json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}})
    assert r.status_code == 200, r.text
    assert r.json()['result']['serverInfo']['name'] == 'Polymer Atlas'
    r = client.post('/mcp/', headers=headers, json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}})
    assert r.status_code == 200, r.text
    names = {t['name'] for t in r.json()['result']['tools']}
    assert names == {'search_datasets', 'get_dataset', 'list_files', 'create_dataset', 'begin_upload', 'get_upload_status', 'complete_upload', 'commit_version', 'get_download_url'}
    dataset(client)
    r = client.post('/mcp/', headers=headers, json={'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'search_datasets', 'arguments': {'q': 'Polymer'}}})
    assert not r.json()['result'].get('isError'), r.text
    assert 'Polymer' in r.text
    assert r.json()['result']['structuredContent']['total'] == 1
    hostile = client.post('/mcp/', headers={**headers, 'Origin': 'https://evil.invalid'}, json={})
    assert hostile.status_code == 403


def test_unconfigured_auth_is_closed(env):
    with TestClient(make_app(env, token='')) as c:
        assert c.get('/api/stats').status_code == 200
        assert c.post('/api/datasets', json={}).status_code == 503
        assert c.post('/mcp/', json={}).status_code == 503


def test_v1_tokens_scopes_audit_and_token_protected_transfer(client):
    d = dataset(client)
    assert client.get('/api/v1').status_code == 200
    assert client.get('/api/v1/datasets').status_code == 401
    assert client.get('/api/v1/datasets', headers=AUTH).json()['total'] == 1

    reader_response = client.post('/api/v1/tokens', headers=AUTH, json={'name': 'reader', 'owner': 'lab', 'scopes': ['read']})
    assert reader_response.status_code == 201, reader_response.text
    reader_token = reader_response.json()['token']
    reader = {'Authorization': f'Bearer {reader_token}'}
    assert reader_token.startswith('pat_')
    assert client.get('/api/v1/datasets', headers=reader).status_code == 200
    assert client.post('/api/v1/uploads', headers=reader, json={'dataset_id': d['id'], 'path': 'x.txt', 'size': 1}).status_code == 403

    writer_response = client.post('/api/v1/tokens', headers=AUTH, json={'name': 'writer', 'scopes': ['read', 'write']})
    writer = {'Authorization': f"Bearer {writer_response.json()['token']}"}
    begin_response = client.post('/api/v1/uploads', headers=writer, json={'dataset_id': d['id'], 'path': 'v1.txt', 'size': 5})
    assert begin_response.status_code == 201, begin_response.text
    upload = begin_response.json()
    assert upload['upload_url'].endswith('/api/v1/uploads/' + upload['id'])
    assert client.patch(upload['upload_url'], headers={**writer, 'Upload-Offset': '0'}, content=b'hello').status_code == 200
    complete_response = client.post(upload['upload_url'] + '/complete', headers=writer)
    assert complete_response.status_code == 200, complete_response.text
    f = complete_response.json()

    downloaded = client.get('/api/v1/files/' + f['id'] + '/download', headers=reader)
    assert downloaded.status_code == 200 and downloaded.content == b'hello'
    assert client.get('/api/v1/files/' + f['id'] + '/download').status_code == 401

    uploads = client.get('/api/v1/audit-logs?action=upload.complete', headers=AUTH).json()
    assert uploads['total'] == 1
    assert uploads['items'][0]['file_id'] == f['id']
    assert uploads['items'][0]['bytes'] == 5
    downloads = client.get('/api/v1/audit-logs?action=download&file_id=' + f['id'], headers=AUTH).json()
    assert downloads['total'] == 1
    assert downloads['items'][0]['actor'] == 'reader <lab>'
    assert downloads['items'][0]['bytes'] == 5
    denied = client.get('/api/v1/audit-logs?action=auth.denied', headers=AUTH).json()
    assert denied['total'] >= 1

    assert client.get('/api/v1/tokens', headers=reader).status_code == 403
    assert client.post('/api/v1/tokens/' + reader_response.json()['id'] + '/revoke', headers=AUTH).status_code == 200
    assert client.get('/api/v1/datasets', headers=reader).status_code == 401


def test_v1_upload_requires_token_and_ambiguity(client):
    d = dataset(client)
    assert client.post('/api/v1/uploads', json={'dataset_id': d['id'], 'path': 'x.txt', 'size': 1}).status_code == 401
    assert client.get('/api/v1/openapi.json').status_code == 200
    assert '/api/v1/uploads' in client.get('/api/v1/openapi.json').json()['paths']
    assert client.get('/api-guide').status_code == 200


def test_completion_recovers_rename_before_database_commit(client, env):
    d = dataset(client)
    u = begin(client, d, content=b'abc')
    assert append(client, u, 0, b'abc').status_code == 200
    destination = env[0] / 'objects' / u['id'][:2] / u['id']
    destination.parent.mkdir(parents=True)
    (env[0] / 'uploads' / (u['id'] + '.part')).rename(destination)
    f = complete(client, u).json()
    assert client.get('/api/files/' + f['id'] + '/download', headers=AUTH).content == b'abc'


def test_preview_limits_for_large_imported_files(env):
    root, url = env
    archive = root / 'archive' / 'large'
    archive.mkdir(parents=True)
    (archive / 'large.txt').write_text('a' * 100000)
    (archive / 'table.csv').write_text('a,b\n' + '1,2\n' * 200)
    rows = [{'dataset_slug': 'large', 'path': p.name, 'storage_path': p.relative_to(root).as_posix(), 'size': p.stat().st_size} for p in archive.iterdir()]
    ingest_catalog([{'slug': 'large', 'name': 'Large'}], rows, data_root=root, database_url=url)
    with TestClient(make_app(env)) as c:
        files = c.get('/api/datasets/large/files').json()['items']
        previews = {f['path']: c.get('/api/files/' + f['id'] + '/preview').json() for f in files}
        assert len(previews['large.txt']['content']) == 65536
        assert previews['large.txt']['truncated']
        assert len(previews['table.csv']['rows']) == 100
        assert previews['table.csv']['truncated']


@pytest.mark.parametrize('delimiter', [',', ';', '\t', '|'])
def test_csv_delimiters_quoted_fields_and_bom(env, delimiter):
    root, url = env
    archive = root / 'archive' / 'csv'
    archive.mkdir(parents=True)
    path = archive / 'polysol.csv'
    path.write_text('\ufeffpolymer' + delimiter + 'solubility\r\n"poly;mer, A|B"' + delimiter + '"1,25"\r\n', encoding='utf-8')
    ingest_catalog([{'slug': 'csv', 'name': 'CSV'}], [{'dataset_slug': 'csv', 'path': path.name, 'storage_path': path.relative_to(root).as_posix(), 'size': path.stat().st_size}], data_root=root, database_url=url)
    with TestClient(make_app(env)) as c:
        f = c.get('/api/datasets/csv/files').json()['items'][0]
        preview = c.get('/api/files/' + f['id'] + '/preview').json()
        assert preview == {'kind': 'table', 'columns': ['polymer', 'solubility'], 'rows': [['poly;mer, A|B', '1,25']], 'truncated': False}


@pytest.mark.parametrize('tail', ['incomplete;' + 'x' * 70000, '"multiline\n' + 'x' * 70000 + '";value\n'])
def test_csv_truncation_discards_incomplete_records(env, tail):
    root, url = env
    archive = root / 'archive' / 'csv'
    archive.mkdir(parents=True)
    path = archive / 'truncated.csv'
    path.write_text('polymer;value\ncomplete;1\n' + tail, encoding='utf-8')
    ingest_catalog([{'slug': 'csv', 'name': 'CSV'}], [{'dataset_slug': 'csv', 'path': path.name, 'storage_path': path.relative_to(root).as_posix(), 'size': path.stat().st_size}], data_root=root, database_url=url)
    with TestClient(make_app(env)) as c:
        f = c.get('/api/datasets/csv/files').json()['items'][0]
        preview = c.get('/api/files/' + f['id'] + '/preview').json()
        assert preview == {'kind': 'table', 'columns': ['polymer', 'value'], 'rows': [['complete', '1']], 'truncated': True}


def test_official_mcp_client_roundtrip(env):
    import anyio
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def run():
        app = make_app(env)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), headers=AUTH) as http:
                async with streamable_http_client('http://testserver/mcp/', http_client=http) as (reader, writer, _):
                    async with ClientSession(reader, writer) as session:
                        await session.initialize()
                        result = await session.call_tool('create_dataset', {'dataset': {'slug': 'sdk', 'name': 'SDK'}})
                        assert not result.isError
                        d = result.structuredContent
                        result = await session.call_tool('begin_upload', {'upload': {'dataset_id': d['id'], 'path': 'sdk.txt', 'size': 3}})
                        u = result.structuredContent
                        response = await http.patch(u['upload_url'], headers={'Upload-Offset': '0'}, content=b'abc')
                        assert response.status_code == 200
                        status = await session.call_tool('get_upload_status', {'identifier': u['id']})
                        assert status.structuredContent['offset'] == 3
                        complete_result = await session.call_tool('complete_upload', {'identifier': u['id']})
                        assert not complete_result.isError
                        f = complete_result.structuredContent
                        assert f['sha256'] == hashlib.sha256(b'abc').hexdigest()
                        download_result = await session.call_tool('get_download_url', {'identifier': f['id']})
                        response = await http.get(download_result.structuredContent['url'])
                        assert response.content == b'abc'
    anyio.run(run)


def test_import_bounded_idempotent_and_immutable(env):
    root, url = env
    archive = root / 'archive' / 'source'
    archive.mkdir(parents=True)
    rows = []
    for n in range(7):
        p = archive / f'{n}.txt'
        p.write_text(str(n))
        rows.append({'dataset_slug': 'imported', 'path': p.name, 'storage_path': p.relative_to(root).as_posix(), 'size': 1, 'sha256': None})
    catalog = [{'slug': 'imported', 'name': 'Imported', 'status': 'available'}]
    assert ingest_catalog(catalog, iter(rows), data_root=root, database_url=url, batch_size=2) == {'examined': 7, 'inserted': 7}
    assert ingest_catalog(catalog, iter(rows), data_root=root, database_url=url, batch_size=2)['inserted'] == 0
    with TestClient(make_app(env)) as c:
        d = c.get('/api/datasets/imported').json()
        assert d['file_count'] == 7 and d['total_bytes'] == 7
        assert c.get('/api/datasets/imported/files?page_size=2&page=2').json()['total'] == 7
    with pytest.raises(ValueError, match='Immutable file conflict'):
        ingest_catalog(catalog, [{**rows[0], 'sha256': 'a' * 64}], data_root=root, database_url=url)
    link = archive / 'link.txt'
    link.symlink_to('/etc/passwd')
    with pytest.raises(ValueError):
        ingest_catalog(catalog, [{**rows[0], 'storage_path': 'archive/source/link.txt'}], data_root=root, database_url=url)
    with pytest.raises(ValueError):
        ingest_catalog(catalog, [{**rows[0], 'storage_path': '../outside'}], data_root=root, database_url=url)
