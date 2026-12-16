import hashlib
import io
from concurrent.futures import ThreadPoolExecutor

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend import entities
from backend.db import AuditLog, File, Version
from backend.main import create_app


AUTH = {'Authorization': 'Bearer batch-tests'}
DATASET = '/api/v1/datasets/synthetic'


@pytest.fixture
def client(tmp_path):
    app = create_app(f'sqlite:///{tmp_path}/testing.db', tmp_path / 'data', 'batch-tests', 'http://testserver')
    with TestClient(app) as c:
        r = c.post('/api/v1/datasets', headers=AUTH, json={'slug': 'synthetic', 'name': 'Synthetic',
                   'metadata': {'owner_note': 'keep'}})
        assert r.status_code == 201, r.text
        yield c


def begin(c, key='sample'):
    r = c.post(DATASET + '/batches', headers=AUTH, json={'idempotency_key': key})
    assert r.status_code == 200, r.text
    return '/api/v1/batches/' + r.json()['id']


def stage(c, batch, path, data, **extra):
    entry = dict(path=path, size=len(data), sha256=hashlib.sha256(data).hexdigest())
    r = c.post(batch + '/files', headers=AUTH, json={**entry, **extra})
    assert r.status_code == 200, r.text
    return batch + '/files/' + r.json()['id'], r.json()['offset']


def send(c, url, data, offset=0):
    return c.patch(url, content=data, headers={**AUTH, 'Upload-Offset': str(offset)})


def upload(c, batch, path, data, **extra):
    url, offset = stage(c, batch, path, data, **extra)
    r = send(c, url, data[offset:], offset)
    assert r.status_code == 200, r.text
    return url


def validate(c, batch):
    r = c.post(batch + '/validate', headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def publish(c, batch):
    return c.post(batch + '/publish', headers=AUTH, json={'message': 'synthetic'})


def test_sealed_batch_resume_card_snapshot_and_immutable_revision(client):
    c, data = client, b'polymer,id\nPolystyrene,1\n'
    batch = begin(c)
    url, offset = stage(c, batch, 'a.csv', data)
    assert offset == 0
    assert send(c, url, data[:10]).json()['offset'] == 10
    assert send(c, url, data).headers['Upload-Offset'] == '10'
    assert stage(c, batch, 'a.csv', data) == (url, 10)
    assert validate(c, batch)['errors'][0]['code'] == 'incomplete'
    assert send(c, url, data[10:], 10).json()['offset'] == len(data)
    card = {'overview_markdown': 'first', 'metadata': {'lab': 'abc'}}
    assert c.put(batch + '/card', headers=AUTH, json=card).status_code == 200
    assert publish(c, batch).status_code == 409
    assert validate(c, batch)['passed']
    assert c.get(DATASET + '/card').json()['overview_markdown'] == ''
    assert c.get(DATASET + '/files', headers=AUTH).json()['total'] == 0
    assert c.put(batch + '/card', headers=AUTH, json={'name': 'other'}).status_code == 409
    assert send(c, url, b'new').status_code == 409
    result = publish(c, batch).json()
    assert result['version'] == '1'
    first_id = result['files'][0]['file_id']
    assert c.get(f'/api/v1/files/{first_id}/download', headers=AUTH).content == data
    assert begin(c) == batch
    assert c.post(DATASET + '/batches', headers=AUTH, json={'idempotency_key': 'sample', 'base_version': '1'}).status_code == 409
    assert publish(c, batch).json() == result
    second = begin(c, 'second')
    assert c.post(second + '/files', headers=AUTH, json={'path': 'a.csv', 'size': 1, 'sha256': '0' * 64}).status_code == 409
    upload(c, second, 'b.csv', b'polymer,id\nPolyethylene,2\n')
    assert validate(c, second)['passed']
    assert publish(c, second).json()['version'] == '2'
    third = begin(c, 'third')
    assert c.put(third + '/card', headers=AUTH, json={'overview_markdown': 'latest'}).is_success
    assert validate(c, third)['passed']
    assert publish(c, third).json()['version'] == '3'
    current = c.get(DATASET + '/card').json()
    assert current['overview_markdown'] == 'latest' and current['file_count'] == 2
    assert current['metadata'] == {'lab': 'abc', 'owner_note': 'keep'}
    historical = c.get(DATASET + '/card?revision=1').json()
    assert historical['file_count'] == 1 and historical['overview_markdown'] == 'first'
    for revision, count in [('1', 1), ('2', 2), ('3', 2)]:
        files = c.get(f'/api/datasets/synthetic/versions/{revision}/files').json()['items']
        assert len(files) == count and files[0]['id'] == first_id


@pytest.mark.parametrize('path,data,code', [
    ('bad.csv', b'id,name\n1\n', 'columns'),
    ('bad.tsv', b'id\tid\n1\t2', 'header'),
    ('bad.jsonl', b'{"a":1}\nnot-json', 'json'),
    ('bad.json', b'[{"a":1,"a":2}]', 'duplicate_field'),
    ('bad.xyz', b'2\nTime=0\nH 0 0 0\n', 'truncated'),
    ('bad.xyz', b'1\nTime=0\nH 0 0 0\n1\nTime=1\nC 0 0 1\n', 'topology'),
    ('bad.xyz', b'1\nTime=2\nH 0 0 0\n1\nTime=1\nH 0 0 1\n', 'time'),
    ('bad.jsonl', b'{"species":["H"],"positions":[[0,0,0]],"forces":[[0,1]],"energy":1}', 'shape'),
    ('bad.extxyz', b'1\nProperties=species:S:1:pos:R:3:forces:R:3 energy=nan\nH 0 0 0 0 0 1\n', 'energy'),
    ('bad.pkl', b'pickle', 'format'),
    ('bad.parquet', b'invalid', 'parse'),
])
def test_one_bad_file_rejects_whole_batch(client, path, data, code):
    batch = begin(client)
    upload(client, batch, 'ok.txt', b'notes')
    upload(client, batch, path, data)
    report = validate(client, batch)
    assert report['state'] == 'rejected' and report['errors'][0]['code'] == code
    assert publish(client, batch).status_code == 409
    assert client.get(DATASET + '/card').json()['file_count'] == 0


def test_scientific_data_and_required_columns(client):
    c, batch = client, begin(client)
    buffer = io.BytesIO()
    pq.write_table(pa.table({'sample': [1], 'Tg': [330.0]}), buffer)
    upload(c, batch, 'a.parquet', buffer.getvalue(), subset='Tg')
    upload(c, batch, 'b.xyz', b'1\nTime=0\nH 0 0 1\n1\nTime=1\nH 0 0 2\n')
    upload(c, batch, 'c.extxyz', b'1\nProperties=species:S:1:pos:R:3:forces:R:3 energy=-1\nH 0 0 0 0 0 1\n')
    upload(c, batch, 'd.jsonl', b'{"species":["H"],"positions":[[0,0,0]],"forces":[[0,0,1]],"energy":-3.4}')
    cfg = {'Tg': {'primary_key': 'sample', 'types': {'Tg': 'number'}, 'units': {'Tg': 'K'}}}
    assert c.put(batch + '/card', headers=AUTH, json={'metadata': {'validation': cfg}}).is_success
    report = validate(c, batch)
    assert report['passed'], report
    assert [(f['kind'], f['records']) for f in report['files']] == [('table', 1), ('trajectory', 2), ('dft', 1), ('dft', 1)]
    assert publish(c, batch).is_success
    for key, row in [('duplicate_key', '1,330,K'), ('unit', '2,325,C'), ('type', '2,NaN,K'), ('required', '2,,K')]:
        batch = begin(c, key)
        upload(c, batch, 'next.csv', f'sample,Tg,Tg_unit\n{row}'.encode(), subset='Tg')
        assert validate(c, batch)['errors'][0]['code'] == key
    assert c.get(DATASET + '/card').json()['version'] == '1'


def test_authorization_and_content_integrity(client):
    c, batch = client, begin(client)
    assert c.get(batch).status_code == 401
    token = c.post('/api/v1/tokens', headers=AUTH, json={'name': 'other', 'scopes': ['write']}).json()['token']
    other = {'Authorization': f'Bearer {token}'}
    assert c.get(batch, headers=other).status_code == 404
    assert c.post(batch + '/validate', headers=other).status_code == 404
    assert c.post(batch + '/files', headers=AUTH, json={'path': '../data.csv', 'size': 0, 'sha256': '0'*64}).status_code == 422
    upload(c, batch, 'tampered.txt', b'bytes', sha256='0'*64)
    assert validate(c, batch)['errors'][0]['code'] == 'checksum'
    batch = begin(c, 'changed-after-validation')
    upload(c, batch, 'sealed.txt', b'bytes')
    assert validate(c, batch)['passed']
    report = c.get(batch, headers=AUTH).json()
    part = c.app.state.data_root / 'batches' / report['id'] / (report['files'][0]['id'] + '.part')
    part.write_bytes(b'wrong')
    assert publish(c, batch).status_code == 422
    assert c.get(DATASET + '/card').json()['version'] == '0'


def test_concurrent_retries_and_stale_base(client):
    c = client
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert len(set(pool.map(lambda _: begin(c), range(3)))) == 1
        first, second = begin(c), begin(c, 'other')
        url, _ = stage(c, first, 'first.txt', b'one')
        assert sorted(pool.map(lambda _: send(c, url, b'one').status_code, range(2))) == [200, 409]
        upload(c, second, 'second.txt', b'two')
        for batch in (first, second):
            assert validate(c, batch)['passed']
        results = list(pool.map(lambda b: publish(c, b).status_code, (first, second)))
        assert sorted(results) == [200, 409]
        winner = (first, second)[results.index(200)]
        assert list(pool.map(lambda _: publish(c, winner).json()['version'], range(2))) == ['1', '1']
    with c.app.state.sessions() as s:
        assert s.scalar(select(func.count()).select_from(Version)) == 1
        assert s.scalar(select(func.count()).select_from(File)) == 1
        assert s.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == 'batch.publish')) == 1


def test_index_failure_rolls_back_and_can_retry(client, monkeypatch):
    c, batch = client, begin(client)
    upload(c, batch, 'first.csv', b'polymer\nPolystyrene\n')
    upload(c, batch, 'second.csv', b'polymer\nPolyethylene\n')
    assert validate(c, batch)['passed']
    original = entities.index_file

    def fail_second(s, d, f, root):
        if f.path == 'second.csv':
            raise HTTPException(422, 'indexing failed')
        original(s, d, f, root)

    with monkeypatch.context() as m:
        m.setattr(entities, 'index_file', fail_second)
        assert publish(c, batch).status_code == 422
    assert c.get(DATASET + '/files', headers=AUTH).json()['total'] == 0
    assert c.get(DATASET + '/card').json()['version'] == '0'
    assert publish(c, batch).json()['version'] == '1'
    assert c.get(DATASET + '/files', headers=AUTH).json()['total'] == 2
