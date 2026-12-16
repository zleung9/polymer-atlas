"""Run inside the isolated staging app only, never against production."""
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import pyarrow as pa
import pyarrow.parquet as pq

from sdk.polymer_atlas import AtlasClient, AtlasError


def run():
    if os.environ.get('DATA_ROOT') != '/data/staging' or not __debug__:
        raise RuntimeError('Expected isolated staging data root with assertions enabled')
    url = 'http://127.0.0.1:8000'
    auth = {'Authorization': 'Bearer ' + os.environ['API_TOKEN']}
    name = 'smoke-' + uuid4().hex[:12]
    with httpx.Client(base_url=url + '/api/v1/', headers=auth, timeout=30) as api, \
            AtlasClient(url, os.environ['API_TOKEN']) as client, TemporaryDirectory() as temp:
        root = Path(temp)
        assert api.get('datasets').is_success
        for n, label in enumerate(('Polystyrene', '聚苯乙烯')):
            slug = name + '-' + str(n)
            client.create_dataset(slug, 'Synthetic QA ' + str(n))
            b = client.begin_batch(slug, idempotency_key='initial')
            table = root / 'Tg.csv'
            table.write_text(f'id,polymer,Tg\n{n},{label},{370+n}\n')
            b.update_card(overview_markdown='# Synthetic QA')
            b.upload_file(table, 'data/Tg.csv', subset='Tg', chunk_size=9)
            assert client.get_card(slug)['file_count'] == 0
            assert b.validate().passed
            assert b.publish('initial')['version'] == '1'
            assert b.publish('retry')['version'] == '1'
        print('PASS staged isolation, atomic publication and idempotency')
        hits = client.search_entities('聚苯乙烯')['items']
        records = list(client.iter_records(hits[0]['id'], limit=1))
        assert {name+'-0', name+'-1'} <= {r['slug'] for r in records}
        assert client.get_card(slug, revision='1')['overview_markdown'] == '# Synthetic QA'
        b = client.begin_batch(slug)
        frames = root / 'raw.xyz'
        frames.write_text('2\ntime=0\nH 0 0 0\n')
        b.upload_file(frames, kind='trajectory')
        assert not b.validate().passed
        assert client.get_card(slug)['version'] == '1'
        print('PASS multilingual search, cursor, historical card and rejected trajectory')
        b = client.begin_batch(slug)
        frames.write_text('1\ntime=0\nH 0 0 0\n1\ntime=1\nH 1 0 0\n')
        b.upload_file(frames, kind='trajectory')
        pq.write_table(pa.Table.from_pylist([{'symbols':['C'], 'positions':[[0., 0., 0.]],
                       'energy':-1., 'forces':[[1., 2., 3.]]}]), root/'dft.parquet')
        b.upload_file(root/'dft.parquet', kind='dft', subset='DFT')
        table.write_text('id,polymer,Tg\n2,Polyethylene,240\n')
        b.upload_file(table, 'data/new.csv', subset='Tg')
        result = b.validate()
        assert result.passed, result.errors
        assert b.publish('additional')['version'] == '2'
        diff = client.compare_revisions(slug, '1', '2', page_size=2)
        assert (diff['added'], diff['removed'], diff['total'], len(diff['items'])) == (3, 0, 3, 2)
        assert diff['bytes_delta'] == sum((root/p).stat().st_size for p in ('raw.xyz', 'dft.parquet', 'Tg.csv'))
        reverse = client.compare_revisions(slug, '2', '1')
        assert reverse['removed'] == 3 and reverse['bytes_delta'] == -diff['bytes_delta']
        print('PASS published revision comparison, pagination and reverse comparison')
        assert client.get_frame(slug, subset='raw.xyz', index=1)['time'] == 1
        assert client.get_frame(slug, subset='dft.parquet')['atoms'][0]['force'] == [1, 2, 3]
        assert client.statistics(slug, subset='Tg')['total'] == 2
        assert client.query(slug, 'SELECT COUNT(*) AS n FROM records', subset='Tg')['rows'][0]['n'] == 2
        try:
            client.query(slug, 'DELETE FROM records', subset='Tg')
        except AtlasError as exc:
            assert exc.status_code == 422
        else:
            raise AssertionError('Non-read query accepted')
        print('PASS incremental update, XYZ, DFT Parquet, statistics and SQL controls')
        files = client.snapshot_download(slug, root/'snapshot', revision='1', require_hash=True)
        assert len(files) == 1 and '聚苯乙烯' in files[0].read_text()
        listing = api.get(f'datasets/{slug}/snapshot?directory=data/').json()
        assert listing['total'] == 2
        file_id = listing['items'][0]['id']
        route = f'files/{file_id}/download'
        assert httpx.get(url + '/api/v1/' + route).status_code == 401
        r = api.get(route, headers={'Range':'bytes=1-3'})
        assert r.status_code == 206 and len(r.content) == 3
        # The response must finish before the final byte count can be committed.
        # Wait only for this exact transfer, then check both immutable audit events.
        req_id = r.headers['x-atlas-request-id']
        deadline = time.monotonic() + 3
        while True:
            logs = api.get('audit-logs', params={'file_id':file_id}).raise_for_status().json()['items']
            events = [log for log in logs if log['request_id'] == req_id]
            if any(log['action'] == 'download' for log in events):
                break
            if time.monotonic() >= deadline:
                raise AssertionError(f'No completed audit for {req_id}')
            time.sleep(0.05)
        assert [e['action'] for e in events] == ['download', 'download.start']
        assert events[0]['bytes'] == 3 and events[0]['detail']['outcome'] == 'sent'
        print('PASS directory, versioned hash download, anonymous denial, partial download and audit')


if __name__ == '__main__':
    run()
