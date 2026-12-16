"""SDK contract tests with synthetic data only. No server credentials or networking."""
import hashlib
import json

import httpx
import pytest

from sdk.polymer_atlas import AtlasClient, AtlasError, IntegrityError


def client(handler):
    def checked(request):
        assert request.url.host == 'atlas.invalid'
        assert request.url.path.startswith('/api/v1/')
        assert request.headers['authorization'] == 'Bearer synthetic'
        return handler(request)
    return AtlasClient('https://atlas.invalid', 'synthetic', transport=httpx.MockTransport(checked))


def ok(**body):
    return httpx.Response(200, json=body)


def test_login_environment_and_errors(monkeypatch):
    monkeypatch.setenv('ATLAS_URL', 'https://atlas.invalid/api/v1/')
    monkeypatch.setenv('ATLAS_TOKEN', 'synthetic')

    def handler(request):
        assert request.headers['authorization'] == 'Bearer synthetic'
        if request.url.path == '/api/v1/auth/me':
            return ok(email='test@atlas.invalid')
        return httpx.Response(403, json={'detail': 'Read only'})

    with AtlasClient.login(transport=httpx.MockTransport(handler)) as c:
        assert c.me()['email'] == 'test@atlas.invalid'
        with pytest.raises(AtlasError, match='Read only') as error:
            c.create_dataset('example', 'Example')
        assert error.value.status_code == 403
    monkeypatch.delenv('ATLAS_TOKEN')
    with pytest.raises(ValueError, match='ATLAS_TOKEN'):
        AtlasClient()
    monkeypatch.setattr('getpass.getpass', lambda prompt: 'synthetic')
    with AtlasClient.login(transport=httpx.MockTransport(handler)) as c:
        assert c.me()['email'] == 'test@atlas.invalid'
    with pytest.raises(ValueError, match='ATLAS_URL'):
        AtlasClient('https://hidden@atlas.invalid', 'synthetic')


def test_entity_search_and_lazy_paging():
    pages = []

    def handler(req):
        params = req.url.params
        if req.url.path.endswith('/search'):
            assert params['q'] == '聚苯乙烯' and params['scope'] == 'entities'
            return ok(items=[{'id': 'e1'}], coverage={'files': 2})
        assert req.url.path.endswith('/entities/e1/records') and params['property'] == 'Tg'
        pages.append(params.get('cursor'))
        return ok(items=[{'record': len(pages)}], next_cursor='next+1' if len(pages) == 1 else None)

    with client(handler) as c:
        data = c.search_entities('聚苯乙烯')
        assert data['coverage']['files'] == 2
        records = c.iter_records(data['items'][0]['id'], property='Tg')
        assert not pages
        assert next(records)['record'] == 1 and pages == [None]
        assert list(records) == [{'record': 2}] and pages == [None, 'next+1']
        with pytest.raises(ValueError, match='dataset'):
            next(c.iter_records('e1', revision='1'))


def test_rows_pin_revision_and_query():
    def handler(req):
        if req.url.path.endswith('/query'):
            assert json.loads(req.content) == {'sql': 'SELECT * FROM records', 'revision': '2', 'subset': 'Tg'}
            return ok(rows=[{'Tg': 300}], truncated=False)
        assert req.url.path.endswith('/datasets/tg/rows')
        params = req.url.params
        page = int(params['page'])
        assert params['subset'] == 'Tg' and params['page_size'] == '1'
        assert params.get('revision') == (None if page == 1 else '2')
        return ok(rows=[{'Tg': 300 + page}], page=page, total=2, revision='2')

    with client(handler) as c:
        rows = c.load_dataset('tg', subset='Tg', streaming=True, page_size=1)
        assert next(rows)['Tg'] == 301 and list(rows) == [{'Tg': 302}]
        data = c.load_dataset('tg', subset='Tg', page_size=1)
        assert data[1]['Tg'] == 302
        assert c.query('tg', 'SELECT * FROM records', revision='2', subset='Tg')['rows'][0]['Tg'] == 300


def test_batch_resumes_files_validates_and_publishes(tmp_path):
    raw = b'id,Tg\n1,320\n'
    staged = bytearray(raw[:3])
    source = tmp_path / 'exp'
    source.mkdir()
    (source / 'test.csv').write_bytes(raw)
    (source / '.credentials').write_bytes(b'never send')
    (source / 'link').symlink_to(source / 'test.csv')

    def handler(req):
        route = req.url.path.removeprefix('/api/v1/')
        if route == 'datasets':
            assert json.loads(req.content) == {'name': 'Tg', 'slug': 'tg'}
            return ok(id='xyz')
        if route == 'datasets/tg/batches':
            assert json.loads(req.content) == {'base_version': '1', 'idempotency_key': 'run-02'}
            return ok(id='b')
        if route == 'batches/b':
            return ok(id='b', state='draft')
        if route == 'batches/b/card':
            assert req.method == 'PUT' and json.loads(req.content) == {'overview_markdown': '# Tg'}
            return ok(id='b')
        if route == 'batches/b/files':
            body = json.loads(req.content)
            assert body == dict(path='run/exp/test.csv', subset='Tg', kind='table', size=len(raw),
                                sha256=hashlib.sha256(raw).hexdigest())
            return ok(id='f', offset=len(staged), **body)
        if route == 'batches/b/files/f':
            assert req.method == 'PATCH' and int(req.headers['Upload-Offset']) == len(staged)
            assert 0 < len(req.content) <= 4
            staged.extend(req.content)
            return ok(id='f', offset=len(staged))
        if route == 'batches/b/validate':
            return ok(passed=staged == raw, errors=[] if staged == raw else [{'code': 'incomplete'}])
        assert route == 'batches/b/publish' and json.loads(req.content) == {'message': 'run-02'}
        return ok(version='2', state='published')

    with client(handler) as c:
        assert c.create_dataset('tg', 'Tg')['id'] == 'xyz'
        b = c.begin_batch('tg', base_version='1', idempotency_key='run-02')
        assert b.validate().errors == [{'code': 'incomplete'}]
        b = c.get_batch(b.id)
        assert b.status()['state'] == 'draft'
        b.update_card(overview_markdown='# Tg')
        for _ in range(2):
            results = b.upload_folder(tmp_path, prefix='run', subset='Tg', kind='table', chunk_size=4)
            assert len(results) == 1 and bytes(staged) == raw
        assert b.validate().passed
        assert b.publish('run-02')['version'] == '2'


def manifest(path='data/test.csv', raw=b'abcdef'):
    return dict(id='f', path=path, size=len(raw), sha256=hashlib.sha256(raw).hexdigest())


def test_download_resume_pin_revision_and_no_clobber(tmp_path):
    calls = []
    identities = []

    def handler(req):
        params = req.url.params
        if req.url.path.endswith('/snapshot'):
            page = int(params['page'])
            if page == 1:
                return ok(page=1, total=2, revision='8', items=[manifest('skip.json')])
            assert params['revision'] == '8'
            return ok(page=2, total=2, revision='8', items=[manifest()])
        assert req.url.path == '/api/v1/files/f/download' and params['revision'] == '8'
        calls.append(req.headers.get('range'))
        identities.append(req.headers['x-atlas-download-id'])
        if len(calls) == 1:
            return httpx.Response(200, content=b'abc')
        return httpx.Response(206, headers={'Content-Range': 'bytes 3-5/6'}, content=b'def')

    with client(handler) as c:
        target = tmp_path / 'data' / 'test.csv'
        with pytest.raises(IntegrityError, match='Incomplete'):
            c.snapshot_download('tg', tmp_path, allow_patterns=['*.csv'])
        assert not target.exists()
        assert c.snapshot_download('tg', tmp_path, allow_patterns='*.csv') == [target]
        assert target.read_bytes() == b'abcdef'
        assert c.download_file('tg', 'data/test.csv', tmp_path, revision='8') == target
        target.write_bytes(b'keep')
        with pytest.raises(FileExistsError):
            c.download_file('tg', 'data/test.csv', tmp_path)
        assert target.read_bytes() == b'keep'
        assert calls == [None, 'bytes=3-']
        assert len(set(identities)) == 1 and len(identities[0]) == 32


def test_bad_checksum_or_missing_hash(tmp_path):
    item = manifest()

    def handler(req):
        if req.url.path.endswith('/snapshot'):
            return ok(page=1, total=1, revision='1', items=[item])
        return httpx.Response(200, content=b'broken')

    with client(handler) as c:
        with pytest.raises(IntegrityError, match='mismatch'):
            c.snapshot_download('tg', tmp_path)
        assert not (tmp_path / 'data' / 'test.csv').exists()
        item['sha256'] = None
        with pytest.raises(IntegrityError, match='No published'):
            c.snapshot_download('tg', tmp_path, require_hash=True)
        with pytest.warns(UserWarning, match='size only'):
            assert c.snapshot_download('tg', tmp_path)[0].read_bytes() == b'broken'


@pytest.mark.parametrize('path', ['../bad', '/tmp/bad', 'link/file', 'bad\\file', 'x/../bad', 'C:/bad'])
def test_reject_manifest_traversal(tmp_path, path):
    (tmp_path / 'link').symlink_to(tmp_path)
    with client(lambda r: ok(page=1, total=1, revision='1', items=[manifest(path)])) as c:
        with pytest.raises(ValueError):
            c.snapshot_download('tg', tmp_path)


def test_sdk_against_in_process_server(tmp_path, monkeypatch):
    """Check the documented sequence against actual routes, with no live service."""
    monkeypatch.setenv('DATA_ROOT', str(tmp_path / 'bootstrap'))
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}/bootstrap.db')
    monkeypatch.setenv('ATLAS_EMAIL_DOMAINS', 'atlas.invalid')
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from backend.identity import Account, _issue

    app = create_app(f'sqlite:///{tmp_path}/test.db', tmp_path / 'data', 'synthetic', 'http://testserver')
    with app.state.sessions.begin() as session:
        account = Account(email='sdk@atlas.invalid', can_write=True)
        session.add(account)
        session.flush()
        _, _, personal = _issue(session, account, 'personal', 'test', account.scopes)
    with TestClient(app) as server, AtlasClient.login(
        'http://testserver', personal, transport=server._transport
    ) as c:
        dataset = c.create_dataset('my-tg', 'My Tg')
        assert c.list_datasets('My Tg')['items'][0]['id'] == dataset['id']
        file = tmp_path / 'tg.csv'
        for i in (1, 2):
            file.write_text(f'id,polymer_name,Tg\n{i},Polystyrene,{370 + i}\n', encoding='utf-8')
            b = c.begin_batch('my-tg', idempotency_key=f'run-{i}')
            b.upload_file(file, f'run-{i}/tg.csv', subset='Tg', kind='table', chunk_size=16)
            b.update_card(overview_markdown=f'# Run {i}')
            report = b.validate()
            assert report.passed, report.errors
            assert b.publish(f'Run {i}')['version'] == str(i)
        assert c.get_card('my-tg', revision='1')['overview_markdown'] == '# Run 1'
        assert c.list_subsets('my-tg')['items'][0]['id'] == 'Tg'
        assert len(c.load_dataset('my-tg', subset='Tg', revision='1')) == 1
        assert len(list(c.load_dataset('my-tg', subset='Tg', streaming=True, page_size=1))) == 2
        assert c.statistics('my-tg', subset='Tg')['total'] == 2
        assert c.query('my-tg', 'SELECT * FROM records LIMIT 1', subset='Tg')['rows']
        hits = c.search_entities('Polystyrene')
        entity = c.get_entity(hits['items'][0]['id'])
        assert len(list(c.iter_records(entity['id'], limit=1))) == 2
        files = c.snapshot_download('my-tg', tmp_path / 'out', revision='1', require_hash=True)
        assert len(files) == 1 and '371' in files[0].read_text()
