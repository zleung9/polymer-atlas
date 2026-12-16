"""Compare published revisions through the public API and the Python client."""
import pytest
from fastapi.testclient import TestClient

from sdk.polymer_atlas import AtlasClient, AtlasError


COMPARE = '/api/v1/datasets/samples/compare'


def publish(batch):
    report = batch.validate()
    assert report.passed, report.errors
    return batch.publish()


@pytest.fixture
def revisions(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_ROOT', str(tmp_path / 'bootstrap'))
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}/bootstrap.db')
    from backend.main import create_app

    app = create_app(f'sqlite:///{tmp_path}/test.db', tmp_path / 'data', 'synthetic', 'http://testserver')
    with TestClient(app) as server, AtlasClient(
        'http://testserver', 'synthetic', transport=server._transport
    ) as client:
        client.create_dataset('samples', 'Samples', description='Original')
        source = tmp_path / 'sample.txt'
        first = client.begin_batch('samples')
        source.write_bytes(b'unchanged')
        first.upload_file(source, 'shared.txt')
        assert publish(first)['version'] == '1'

        second = client.begin_batch('samples')
        second.update_card(description='Extended')
        for path, data in [('b.txt', b'xyz'), ('a.txt', b'ab')]:
            source.write_bytes(data)
            second.upload_file(source, path)
        result = publish(second)
        assert result['version'] == '2'
        yield server, client, {item['path']: item['file_id'] for item in result['files']}


def test_compare_public_forward_and_reverse(revisions):
    server, client, ids = revisions
    items = [dict(change='added', id=ids['a.txt'], path='a.txt', size=2),
             dict(change='added', id=ids['b.txt'], path='b.txt', size=3)]
    response = server.get(COMPARE, params={'base': 1, 'target': 2})
    assert response.status_code == 200, response.text
    assert response.json() == dict(
        base='1', target='2', added=2, removed=0, bytes_delta=5, items=items, total=2,
        fields=[dict(field='description', before='Original', after='Extended')], page=1, page_size=25,
    )
    assert client.compare_revisions('samples', 1, 2) == response.json()
    assert client.compare_revisions('samples', '2', '1') == dict(
        base='2', target='1', added=0, removed=2, bytes_delta=-5, total=2, page=1, page_size=25,
        items=[dict(item, change='removed') for item in items],
        fields=[dict(field='description', before='Extended', after='Original')],
    )


def test_compare_same_revision_and_card_only(revisions):
    _, client, _ = revisions
    empty = dict(added=0, removed=0, bytes_delta=0, total=0, items=[], page=1, page_size=25)
    assert client.compare_revisions('samples', 2, 2) == dict(empty, base='2', target='2', fields=[])

    third = client.begin_batch('samples')
    third.update_card(metadata={'units': {'Tg': 'K'}})
    assert publish(third)['version'] == '3'
    assert client.compare_revisions('samples', 2, 3) == dict(
        empty, base='2', target='3', fields=[dict(field='metadata', before={}, after={'units': {'Tg': 'K'}})],
    )


def test_compare_pagination_and_limits(revisions):
    server, client, _ = revisions
    full = client.compare_revisions('samples', 1, 2, page_size=100)
    assert full['page_size'] == 100 and len(full['items']) == 2
    for page in (1, 2, 3):
        result = client.compare_revisions('samples', 1, 2, page=page, page_size=1)
        assert result == dict(full, items=full['items'][page - 1:page], page=page, page_size=1)
    for invalid in ({'page': 0}, {'page_size': 0}, {'page_size': 101}):
        assert server.get(COMPARE, params={'base': 1, 'target': 2, **invalid}).status_code == 422


def test_compare_requires_both_revisions_in_this_dataset(revisions):
    _, client, _ = revisions
    client.create_dataset('other', 'Other')
    first = client.begin_batch('other')
    first.update_card(description='Other dataset')
    assert publish(first)['version'] == '1'
    assert client.compare_revisions('other', 1, 1)['total'] == 0
    # Revision 2 exists only in samples. Equal version numbers must also be checked.
    for base, target in [(1, 2), (2, 1), (2, 2), ('unknown', 1)]:
        with pytest.raises(AtlasError) as error:
            client.compare_revisions('other', base, target)
        assert error.value.status_code == 404
