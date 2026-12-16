"""Synthetic records only. Exercise the same publish transaction and manifest joins."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.db import Dataset, File, Version, VersionFile, database
from backend.entities import Evidence, FileIndex, index_file, register

AUTH = {'Authorization': 'Bearer reader'}


@pytest.fixture
def archive(tmp_path):
    url = f'sqlite:///{tmp_path}/synthetic.db'
    engine, sessions = database(url)
    app = FastAPI()
    audit = []

    def require(scope):
        assert scope == 'read'

        def check(authorization: str | None = Header(None)):
            if authorization != AUTH['Authorization']:
                raise HTTPException(401)
            return 'reader'
        return check

    def dataset(s, slug):
        return s.scalar(select(Dataset).where(Dataset.slug == slug))

    def log(request, user, action, **kwargs):
        audit.append((user, action, kwargs))

    register(app, sessions, tmp_path, require, dataset, log)

    def publish(slug, path, text, mapping=None, *, index=True, include_old=True):
        with sessions.begin() as s:
            d = dataset(s, slug)
            if d is None:
                d = Dataset(slug=slug, name=slug)
                s.add(d)
                s.flush()
            d.version = str(int(d.version) + 1)
            raw = text.encode()
            f = File(dataset_id=d.id, path=path, storage_path=slug + '-' + path, size=len(raw))
            (tmp_path / f.storage_path).write_bytes(raw)
            s.add(f)
            s.flush()
            if index:
                index_file(s, d, f, tmp_path, mapping)
            files = list(s.scalars(select(File).where(File.dataset_id == d.id))) if include_old else [f]
            v = Version(dataset_id=d.id, version=d.version, file_count=len(files),
                        total_bytes=sum(r.size for r in files), snapshot={})
            s.add(v)
            s.flush()
            s.add_all(VersionFile(file_id=r.id, version_id=v.id) for r in files)
            return f.id

    with TestClient(app) as client:
        yield client, publish, audit, sessions, url
    engine.dispose()


def search(client, q):
    resp = client.get('/api/v1/search', params={'q': q})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_identity_ambiguity_audit_and_sources(archive):
    c, publish, audit, _, _ = archive
    publish('lab', 'a.csv', '\ufeffpolymer,Tg,id,comment\r\n聚苯乙烯,371,a1,"x\ny"\r\n')
    publish('sim', 'b.jsonl', '\n{"label":"Polystyrene","property":"density","values":[1,2]}\n',
            {'name': 'label', 'property': 'property', 'subset': 'density', 'kind': 'simulation'})
    publish('other', 'c.tsv', 'polymer\tTg\nPS\t345\n')
    publish('other', 'd.txt', 'unmapped file')
    for q in (' PS ', '聚苯乙烯', 'polystyrene', 'ＰＳ'):
        result = search(c, q)
        assert result['total'] == 2
        assert result['coverage']['indexed_files'] == 3
        assert result['coverage']['unmapped_files'] == 1
        confirmed, candidate = result['items']
        assert not confirmed['ambiguous'] and candidate['ambiguous']
        assert confirmed['record_count'] == confirmed['dataset_count'] == 2
        assert candidate['record_count'] == 1
    assert search(c, 'polysty')['items'][0]['match'] == 'prefix'
    assert search(c, '%')['total'] == 0
    url = '/api/v1/entities/' + confirmed['id']
    info = c.get(url).json()
    assert {r['slug'] for r in info['datasets']} == {'lab', 'sim'}
    assert '371' not in str(info['datasets'])
    url += '/records'
    assert c.get(url).status_code == 401
    result = c.get(url, headers=AUTH, params={'property': 'Tg'}).json()
    row, = result['items']
    assert row['values']['Tg'] == '371' and row['values']['comment'] == 'x\ny'
    assert row['record_id'] == 'a1' and row['source_url'].endswith('&row=1')
    assert row['file_id'] in row['source_url']
    result = c.get(url, headers=AUTH, params={'kind': 'simulation', 'property': 'DENSITY'}).json()
    assert result['items'][0]['values']['values'] == [1, 2]
    assert result['items'][0]['subset'] == 'density'
    assert audit[-1][0:2] == ('reader', 'entity.records')
    assert audit[-1][2]['detail']['rows'] == 1


def test_exact_structure_alias_and_incremental_revisions(archive):
    c, publish, _, _, _ = archive
    publish('lab', 'data.csv', 'polymer,psmiles,aliases\nAAA,[*]Cc[*],Alpha;Beta\nBBB,[*]CC[*],Beta\n')
    result = search(c, 'Alpha')
    assert result['total'] == 1 and search(c, 'Beta')['total'] == 2
    entity = result['items'][0]['id']
    assert search(c, '[*]Cc[*]')['items'][0]['id'] == entity
    assert search(c, '[*]CC[*]')['items'][0]['id'] != entity
    publish('lab', 'new.tsv', 'psmiles\n[*]Cc[*]\n')
    url = f'/api/v1/entities/{entity}/records'
    first = c.get(url, params={'limit': 1}, headers=AUTH).json()
    assert first['total'] == 2
    params = {'cursor': first['next_cursor'], 'limit': 1}
    second = c.get(url, params=params, headers=AUTH).json()
    assert first['items'][0]['file_id'] != second['items'][0]['file_id']
    assert not second['next_cursor'] and second['items'][0]['revision'] == '2'
    publish('lab', 'replacement.csv', 'psmiles\n[*]Cc[*]\n', include_old=False)
    assert c.get(url, params=params, headers=AUTH).status_code == 409
    assert search(c, 'Alpha')['total'] == 0
    assert c.get(url, headers=AUTH).json()['total'] == 1
    historical = c.get(url, headers=AUTH, params={'dataset': 'lab', 'revision': '2'}).json()
    assert historical['total'] == 2
    assert c.get(url, headers=AUTH, params={'revision': '1'}).status_code == 422


def test_explicit_manifest_and_atomic_rebuild(archive, tmp_path):
    c, publish, _, sessions, url = archive
    publish('one', 'a.csv', 'other,measurement\n聚乙烯,11\n', index=False)
    publish('one', 'b.csv', 'polymer\n聚丙烯\n', index=False)
    manifest = tmp_path / 'manifest.json'
    project = Path(__file__).resolve().parents[1]
    cmd = [sys.executable, '-m', 'scripts.index_entities', '--manifest', str(manifest)]
    env = dict(os.environ, DATABASE_URL=url, DATA_ROOT=str(tmp_path))
    entry = {'dataset': 'one', 'path': 'a.csv', 'revision': '2', 'mapping': {'name': 'other'}}
    manifest.write_text(json.dumps([entry, {**entry, 'path': 'missing.csv'}]))
    assert subprocess.run([*cmd, '--apply'], env=env, cwd=project, capture_output=True).returncode
    assert search(c, '聚乙烯')['total'] == 0
    manifest.write_text(json.dumps([entry]))
    subprocess.run(cmd, env=env, cwd=project, check=True, capture_output=True)
    assert search(c, '聚乙烯')['total'] == 0
    for _ in range(2):
        subprocess.run([*cmd, '--apply'], env=env, cwd=project, check=True, capture_output=True)
    assert search(c, '聚乙烯')['total'] == 1
    assert search(c, '聚丙烯')['total'] == 0
    with sessions() as s:
        assert s.scalar(select(func.count()).select_from(FileIndex)) == 1
        assert s.scalar(select(func.count()).select_from(Evidence)) == 1


def test_invalid_explicit_mapping_and_failed_publish(archive):
    c, publish, _, sessions, _ = archive
    with pytest.raises(HTTPException) as invalid:
        publish('lab', 'a.csv', 'polymer,Tg\nPolyethylene,370\n', {'name': 'missing'})
    assert invalid.value.status_code == 422
    with sessions() as s:
        assert not s.scalar(select(File))
    content = 'polymer,Tg\n' + 'Polyethylene,370\n' * 501 + 'bad,too,many\n'
    publish('lab', 'bad.csv', content)
    assert search(c, 'Polyethylene')['total'] == 0
    assert c.get('/api/v1/search?q=%20').status_code == 422
    assert c.get('/api/v1/entities/invisible').status_code == 404
