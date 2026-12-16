"""Isolated Studio API contract tests. No application bootstrap or live storage."""
import io
import json
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend import studio
from backend.batches import Batch, BatchFile
from backend.db import Dataset, File, Version, VersionFile, database


@pytest.fixture
def api(tmp_path):
    app = FastAPI()
    engine, sessions = database('sqlite:///' + str(tmp_path / 'test.sqlite'))
    logs = []

    def require(scope):
        assert scope == 'read'

        def check(authorization: str = Header('')):
            if authorization != 'Bearer reader':
                raise HTTPException(401, 'No reader')
            return 'member'
        return check

    def lookup(session, identifier):
        return session.scalar(select(Dataset).where(Dataset.slug == identifier))

    def audit(request, principal, action, **kwargs):
        logs.append(dict(principal=principal, action=action, **kwargs))

    def publish(path, data, revision='2', file_id=None, dataset='demo', kind=None, subset='data'):
        file_id = file_id or path
        raw = data if isinstance(data, bytes) else data.encode()
        storage_path = 'raw-' + file_id
        (tmp_path / storage_path).write_bytes(raw)
        with sessions.begin() as s:
            s.add(File(id=file_id, dataset_id=dataset, path=path, storage_path=storage_path, size=len(raw)))
            s.flush()
            if revision:
                s.add(VersionFile(version_id=dataset+revision, file_id=file_id))
            if kind:
                batch = Batch(dataset_id=dataset, actor_id='member', key=file_id, base_version='1',
                              version=revision, state='published')
                s.add(batch)
                s.flush()
                s.add(BatchFile(batch_id=batch.id, file_id=file_id, path=path, size=len(raw),
                                sha256='0'*64, subset=subset, requested_kind='auto', kind=kind))

    with sessions.begin() as s:
        for dataset in ('demo', 'other'):
            s.add(Dataset(id=dataset, slug=dataset, name=dataset, version='2'))
            s.flush()
            for revision in ('1', '2'):
                s.add(Version(id=dataset+revision, version=revision, dataset_id=dataset,
                              file_count=1, total_bytes=1, snapshot={}))
    studio.register(app, sessions, tmp_path, require, lookup, audit)
    with TestClient(app, base_url='http://testserver/api/v1/datasets/demo/',
                    headers={'Authorization': 'Bearer reader'}) as client:
        yield SimpleNamespace(client=client, publish=publish, logs=logs, root=tmp_path, sessions=sessions)
    engine.dispose()


def test_published_only_and_logged(api):
    api.publish('one.tsv', 'key\tvalue\nA\t15\n', '1', 'old')
    api.publish('two.csv', 'key,value\nB,22\n', file_id='new')
    api.publish('unsent.csv', 'key\nC\n', None)
    api.publish('elsewhere.csv', 'key\nD\n', dataset='other')
    api.publish('notes.txt', 'context')
    for action in ('subsets', 'rows', 'statistics', 'frame', 'query'):
        result = api.client.request('POST' if action == 'query' else 'GET', action,
                                    headers={'Authorization': ''}, json={'sql': 'select * from records'})
        assert result.status_code == 401
    assert not api.logs
    info = api.client.get('subsets').json()
    assert info['revision'] == '2' and info['unsupported'] == 1
    assert [f['id'] for f in info['items']] == ['new']
    for bad in ('rows?revision=1&subset=new', 'rows?subset=old', 'rows?revision=6',
                'rows?subset=unsent.csv', 'rows?subset=elsewhere.csv', 'rows?subset=../one.tsv'):
        assert api.client.get(bad).status_code == 404
    assert api.client.get('rows?revision=1&subset=one.tsv').json()['rows'] == [{'key': 'A', 'value': 15}]
    assert api.logs[-1]['file_id'] == 'old'
    assert api.logs[-1]['detail']['revision'] == '1'
    assert len(api.logs) == 8 and all(log['principal'] == 'member' for log in api.logs)


def test_filter_paginate_and_statistics(api):
    api.publish('samples.csv', 'id,Tg,material\n001,400,PS\n002,350,PS\n003,,PE\n004,420,PS\n')
    result = api.client.get('rows?q=ps&sort=Tg&order=desc&page=2&page_size=1').json()
    assert result['total'] == 3 and result['rows'] == [{'id': '001', 'Tg': 400, 'material': 'PS'}]
    assert api.client.get('rows?sort=notacolumn').status_code == 422
    assert api.client.get('rows?q=%25').json()['total'] == 0
    stats = api.client.get('statistics').json()
    assert stats['total'] == 4 and stats['sampled'] is False
    temp = stats['columns'][1]
    assert temp['missing'] == 1 and temp['distinct'] == 3
    assert temp['mean'] == pytest.approx(390)
    assert sum(p['count'] for p in temp['histogram']) == 3
    assert stats['columns'][2]['histogram'][0] == {'label': 'PS', 'count': 3}


def test_jsonl_and_parquet(api):
    api.publish('samples.jsonl', '{"A":1}\n{"B":2,"A":3,"obj":[1,2]}\n')
    result = api.client.get('rows').json()['rows']
    assert result == [{'A': 1, 'B': None, 'obj': None}, {'A': 3, 'B': 2, 'obj': '[1, 2]'}]
    data = io.BytesIO()
    pq.write_table(pa.table({'name': ['A', 'B', 'C', 'D', 'E'], 'n': [1, 2, 3, 4, 5]}), data, row_group_size=2)
    api.publish('run.parquet', data.getvalue())
    assert api.client.get('rows').status_code == 422
    page = api.client.get('rows?subset=run.parquet&page_size=3&page=2')
    assert page.status_code == 200, page.text
    assert page.json()['rows'] == [{'name': 'D', 'n': 4}, {'name': 'E', 'n': 5}]
    assert api.client.get('rows?subset=run.parquet&q=c').json()['rows'] == [{'name': 'C', 'n': 3}]
    assert api.client.get('statistics?subset=run.parquet').json()['columns'][1]['mean'] == 3


def test_read_only_sql_and_export(api):
    api.publish('samples.csv', 'name,Tg\nPS,425\nPS,375\nPE,200\n=1+2,11\n')
    result = api.client.post('query', json={'sql': 'SELECT name, AVG(Tg) AS mean FROM records '
                                                    'WHERE Tg >= 300 GROUP BY name'})
    assert result.json()['rows'] == [{'name': 'PS', 'mean': 400.0}]
    assert 'SELECT' not in str(api.logs) and 'query_sha256' in api.logs[-1]['detail']
    result = api.client.post('query', json={'sql': 'SELECT * FROM records ORDER BY Tg', 'format': 'csv'})
    assert result.headers['X-Atlas-Truncated'] == 'false'
    assert result.text.startswith("name,Tg\r\n'=1+2,11")
    assert api.logs[-1]['action'] == 'studio.export'
    for sql in ['PRAGMA table_info(records)', 'DELETE FROM records', 'SELECT * FROM records; SELECT 3',
                'SELECT * FROM sqlite_schema', 'SELECT * FROM pragma_table_list()',
                "SELECT load_extension('x')", "SELECT readfile('x')", 'SELECT sqlite_version()',
                'SELECT randomblob(200)', 'ATTACH DATABASE \'x\' AS copy', 'SELECT * FROM audit_logs',
                'SELECT * FROM records UNION ALL SELECT * FROM records']:
        error = api.client.post('query', json={'sql': sql})
        assert error.status_code == 422, (sql, error.text)
        assert api.logs[-1]['status_code'] == 422
    result = api.client.post('query', json={'sql': 'SELECT COUNT(*) AS n FROM records'})
    assert result.json()['rows'] == [{'n': 4}]


def test_bounded_sql(api):
    api.publish('samples.csv', 'id\n' + ''.join(f'{i}\n' for i in range(600)))
    result = api.client.post('query', json={'sql': 'SELECT * FROM records'}).json()
    assert result['truncated'] and len(result['rows']) == 500
    assert api.client.post('query', json={'sql': 'SELECT * FROM records', 'format': 'csv'}).headers['X-Atlas-Truncated'] == 'true'


def test_frames(api):
    frame = ('2\nProperties=species:S:1:pos:R:3:forces:R:3 energy=-3.5 time=1 '
             'Lattice="1 0 0 0 1 0 0 0 1" stress="1 2 3 4 5 6"\nH 0 0 0 0 0 1\nC 1 2 3 0 0 -1\n')
    api.publish('frames.extxyz', '1\ninitial frame\nH 0 0 0\n\n' + frame)
    first = api.client.get('frame?index=0').json()
    assert first['has_next'] and first['atoms'][0]['force'] is None and first['time'] is None
    last = api.client.get('frame?index=1').json()
    assert not last['has_next'] and last['time'] == 1 and last['energy'] == -3.5
    assert last['atoms'][1] == {'element': 'C', 'x': 1, 'y': 2, 'z': 3, 'force': [0, 0, -1]}
    assert len(last['lattice']) == 9 and last['stress'] == [1, 2, 3, 4, 5, 6]
    assert api.client.get('frame?index=2').status_code == 404
    api.publish('bad.xyz', '2\ntruncated\nH 0 0 0\n')
    assert api.client.get('frame?subset=bad.xyz').status_code == 422


@pytest.mark.parametrize('fmt', ['jsonl', 'json', 'parquet'])
def test_configuration_and_subsets(api, fmt):
    obj = {'symbols': ['O'], 'positions': [[1, 2, 3]], 'forces': [[4, 5, 6]], 'energy': -2}
    if fmt == 'parquet':
        data = io.BytesIO()
        pq.write_table(pa.Table.from_pylist([obj]), data)
        payload = data.getvalue()
    else:
        payload = json.dumps([obj] if fmt == 'json' else obj)
    api.publish('configs.' + fmt, payload, file_id='cfg', kind='dft')
    api.publish('a.csv', 'v\n1\n', kind='table')
    api.publish('b.json', '[{"v":2}]', kind='table')
    items = api.client.get('subsets').json()['items']
    assert [item['kind'] for item in items] == ['table', 'configuration']
    assert items[0]['file_count'] == 2 and items[1]['id'] == 'cfg'
    assert api.client.get('rows?subset=data').json()['rows'] == [{'v': 1}, {'v': 2}]
    result = api.client.get('frame?subset=cfg').json()
    assert result['atoms'][0]['element'] == 'O' and result['atoms'][0]['force'] == [4, 5, 6]
    assert result['energy'] == -2


def test_opoly26_dual_view_in_one_large_row_group(api):
    # Synthetic ColabFit-style records. `elements` alone cannot label both H atoms.
    sample = dict(atomic_numbers=[1, 8, 1], elements=['H', 'O'],
                  positions=[[0, 0, 0], [1, 0, 0], [1, 1, 0]],
                  atomic_forces=[[1, 0, 0], [0, 1, 0], [-1, -1, 0]],
                  cell=[[0, 0, 0]] * 3, cauchy_stress=[[1, 0, 0], [0, 2, 0], [0, 0, 3]],
                  method='synthetic', software='test', chemical_formula_hill='H2O',
                  other_property='table only')
    objects = [dict(sample, configuration_id=f'CO_{i}', energy=-i) for i in range(1025)]
    objects[-1]['cell'] = [[2, 0, 0], [0, 2, 0], [0, 0, 2]]
    data = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(objects), data, row_group_size=len(objects))
    path = 'OPoly26-train/co/co_12.parquet'
    api.publish(path, data.getvalue(), file_id='shard')
    api.publish('OPoly26-train/ds.parquet', data.getvalue(), file_id='metadata')
    assert api.client.get('subsets').json()['total'] == 2  # unrelated dataset
    with api.sessions.begin() as session:
        session.get(Dataset, 'demo').slug = '19-opoly26'
    api.client.base_url = 'http://testserver/api/v1/datasets/19-opoly26/'
    items = api.client.get('subsets').json()['items']
    assert [(item['kind'], item['id']) for item in items] == [
        ('table', 'shard'), ('configuration', 'configuration:shard'), ('table', 'metadata')]
    assert api.client.get('frame?subset=metadata').status_code == 404
    assert api.client.get('frame?subset=configuration:shard&revision=1').status_code == 404
    page = api.client.get('rows?subset=shard&page_size=1').json()
    assert page['total'] == len(objects) and page['rows'][0]['other_property'] == 'table only'
    result = api.client.get('frame?subset=configuration:shard&index=65')
    assert result.status_code == 200, result.text
    frame = result.json()
    assert [a['element'] for a in frame['atoms']] == ['H', 'O', 'H']
    assert frame['atoms'][2]['force'] == [-1, -1, 0] and frame['atoms'][2]['y'] == 1
    assert frame['energy'] == -65 and frame['lattice'] is None and frame['has_next']
    assert frame['stress'] == [1, 0, 0, 0, 2, 0, 0, 0, 3]
    assert frame['metadata']['configuration_id'] == 'CO_65'
    assert frame['metadata']['chemical_formula_hill'] == 'H2O'
    assert frame['metadata']['cell'] == sample['cell'] and 'other_property' not in frame['metadata']
    assert api.logs[-1]['file_id'] == 'shard' and api.logs[-1]['detail']['index'] == 65
    last = api.client.get('frame', params={'subset': path, 'index': 1024}).json()
    assert last['energy'] == -1024 and not last['has_next']
    assert last['lattice'] == [2, 0, 0, 0, 2, 0, 0, 0, 2]
    assert api.client.get('frame?subset=shard&index=1025').status_code == 404
