import hashlib

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.transfers import TransferAudit


@pytest.fixture
def client(tmp_path):
    app = create_app(data_root=tmp_path, token='synthetic', public_base_url='http://testserver')
    with TestClient(app, headers={'Authorization': 'Bearer synthetic'}) as c:
        assert c.post('/api/v1/datasets', json={'slug': 'pilot', 'name': 'Lab'}).is_success
        yield c


def put(c, path, content):
    route = '/api/v1/uploads'
    start = c.post(route, json={'dataset_id':'pilot','path':path,'size':len(content),
                                'sha256':hashlib.sha256(content).hexdigest()})
    assert start.status_code == 201
    upload = start.json()['upload_url']
    assert c.patch(upload, headers={'Upload-Offset':'0'}, content=content).is_success
    assert not c.get(upload).json()['completed']
    return c.post(upload + '/complete')


def test_no_legacy_bypass_and_audit(client, monkeypatch):
    assert put(client, 'broken.xyz', b'2\nframe\nH 1 0 0\n').status_code == 422
    assert client.get('/api/v1/datasets/pilot/snapshot').json()['total'] == 0
    f = put(client, 'raw/sample.csv', b'polymer,Tg\nPolystyrene,373\n').json()
    assert client.get('/api/v1/search?q=聚苯乙烯').json()['total'] == 1
    assert client.get('/api/v1/datasets/pilot/snapshot?directory=').json()['folders'] == ['raw']
    assert client.get('/api/v1/datasets/pilot/snapshot?directory=raw').json()['items'][0]['id'] == f['id']
    url = '/api/v1/files/' + f['id'] + '/download'
    missing = client.get(url + '?revision=9')
    assert missing.status_code == 404
    failed = client.get('/api/v1/audit-logs?action=download&file_id=' + f['id']).json()['items'][0]
    assert failed['request_id'] == missing.headers['x-atlas-request-id']
    assert failed['bytes'] == 0 and failed['detail']['response_bytes'] == len(missing.content)
    assert failed['detail']['outcome'] == 'failed' and failed['detail']['revision'] == '9'
    response = client.get(url + '?revision=1', headers={'Range':'bytes=-3', 'X-Atlas-Download-ID':'a'*32})
    assert response.status_code == 206 and response.content == b'73\n'
    log = client.get('/api/v1/audit-logs?action=download').json()['items'][0]
    assert log['request_id'] == response.headers['x-atlas-request-id']
    assert log['bytes'] == 3 and log['detail']['revision'] == '1'
    assert log['detail']['download_id'] == 'a'*32 and log['detail']['verified_email'] is None

    def unavailable(*args, **kwargs):
        raise RuntimeError('Simulated database failure')
    monkeypatch.setattr(TransferAudit, 'persist', unavailable)
    blocked = client.get(url)
    assert blocked.status_code == 503 and b'Polystyrene' not in blocked.content


def test_missing_shared_volume_blocks_startup(tmp_path, monkeypatch):
    monkeypatch.setenv('ATLAS_NFS_EXPORT', '192.0.2.1:/not-mounted')
    with pytest.raises(RuntimeError, match='NFS'):
        create_app(data_root=tmp_path/'must-not-create')
    assert not (tmp_path/'must-not-create').exists()
