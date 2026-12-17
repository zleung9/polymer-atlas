"""Exercise temporary accounts against the full application, without a mail server."""
import hashlib
import re
import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from backend import identity
from backend.db import AuditLog
from backend.main import create_app


ORIGIN = 'http://testserver'
HEADERS = {'Origin': ORIGIN, 'X-Atlas-CSRF': '1'}
EMAIL = 'visitor@campus.invalid'
AUTH = '/api/v1/auth'
REGISTER = AUTH + '/temporary/register'
LOGIN = AUTH + '/temporary/login'


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv('PUBLIC_BASE_URL', ORIGIN)
    monkeypatch.delenv('ATLAS_ALLOW_HTTP_LOGIN', raising=False)
    monkeypatch.setenv('ATLAS_AUTH_MODE', 'temporary')
    monkeypatch.setenv('ATLAS_EMAIL_DOMAINS', 'campus.invalid')
    monkeypatch.delenv('SMTP_HOST', raising=False)
    secret = secrets.token_hex(32)

    def no_mail(*args, **kwargs):
        pytest.fail('Temporary authentication must not send mail')

    monkeypatch.setattr(identity, '_send_email', no_mail)

    def open_site():
        app = create_app(database_url=f'sqlite:///{tmp_path}/auth.db', data_root=tmp_path, token=secret)
        return TestClient(app, base_url=ORIGIN, headers=HEADERS)

    return open_site, {'Authorization': 'Bearer ' + secret}


@pytest.fixture
def client(site):
    open_site, _ = site
    with open_site() as c:
        yield c


def register(c):
    response = c.post(REGISTER, json={'email': EMAIL.upper()})
    assert response.status_code == 201
    assert response.headers['cache-control'] == 'no-store'
    account = response.json()
    code = account.pop('login_code')
    assert re.fullmatch(r'AT-[A-Za-z0-9_-]{24}', code)
    assert re.fullmatch(r'tmp-[0-9a-f]{32}', account['account_id'])
    assert account == {'account_id': account['account_id'], 'email': EMAIL, 'temporary': True, 'scopes': ['read']}
    assert c.get(AUTH + '/me').json() == account
    return account, code


def personal_token(c):
    response = c.post(AUTH + '/tokens', json={'name': 'reader'})
    assert response.status_code == 201
    payload = response.json()
    assert payload['scopes'] == ['read']
    return payload['id'], {'Authorization': 'Bearer ' + payload['token']}


def test_register_once_logout_and_login_without_mail(client):
    status = client.get(AUTH + '/status')
    assert status.status_code == 200
    assert status.json()['ready'] is True and status.json()['mode'] == 'temporary'
    account, code = register(client)
    with client.app.state.sessions() as s:
        local = s.get(identity.TemporaryAccount, account['account_id'])
        assert local.username == EMAIL and code not in local.code_hash
        assert s.get(identity.Account, EMAIL) is None
        assert s.get(identity.Challenge, EMAIL) is None

    cookie = client.app.state.identity_cookie
    raw = client.cookies[cookie]
    assert client.post(AUTH + '/logout').status_code == 200
    assert cookie not in client.cookies
    assert client.get(AUTH + '/me', headers={'Cookie': f'{cookie}={raw}'}).status_code == 401
    duplicate = client.post(REGISTER, json={'email': EMAIL})
    assert duplicate.status_code == 409 and code not in duplicate.text
    wrong = code[:-1] + ('A' if code[-1] != 'A' else 'B')
    denied = client.post(LOGIN, json={'email': EMAIL, 'login_code': wrong})
    assert denied.status_code == 401 and wrong not in denied.text
    assert client.get(AUTH + '/me').status_code == 401

    response = client.post(LOGIN, json={'email': EMAIL, 'login_code': code})
    assert response.status_code == 200
    assert response.json() == client.get(AUTH + '/me').json() == account
    assert client.cookies[cookie] != raw
    with client.app.state.sessions() as s:
        assert all(code not in str(log.detail) for log in s.scalars(select(AuditLog)))


def test_temporary_mode_disables_email_login(client, monkeypatch):
    monkeypatch.setenv('ATLAS_ALLOW_HTTP_LOGIN', '1')
    assert client.post(AUTH + '/start', json={'email': EMAIL}).status_code == 503
    assert client.post(AUTH + '/verify', json={'email': EMAIL, 'code': '123456'}).status_code == 503
    with client.app.state.sessions() as s:
        assert s.get(identity.Challenge, EMAIL) is None


def test_whitelist_and_same_origin(client):
    for url, fields in ((REGISTER, {}), (LOGIN, {'login_code': 'AT-' + 'a' * 24})):
        denied = client.post(url, json={'email': 'visitor@sub.campus.invalid', **fields})
        assert denied.status_code == 422
        for headers in ({'Origin': 'https://other.invalid'}, {'X-Atlas-CSRF': ''}):
            assert client.post(url, headers=headers, json={'email': EMAIL, **fields}).status_code == 403
    assert client.get(AUTH + '/me').status_code == 401


def test_read_only_personal_tokens_and_audit(client, site):
    _, admin = site
    content = b'polymer,Tg\nPolystyrene,373\n'
    dataset = {'slug': 'sample', 'name': 'Sample'}
    assert client.post('/api/v1/datasets', headers=admin, json=dataset).status_code == 201
    upload = client.post('/api/v1/uploads', headers=admin, json={
        'dataset_id': 'sample', 'path': 'sample.csv', 'size': len(content),
        'sha256': hashlib.sha256(content).hexdigest(),
    }).json()['upload_url']
    assert client.patch(upload, headers={**admin, 'Upload-Offset': '0'}, content=content).is_success
    file_id = client.post(upload + '/complete', headers=admin).json()['id']

    account, code = register(client)
    elevated = {'name': 'writer', 'scopes': ['read', 'write']}
    assert client.post(AUTH + '/tokens', json=elevated).status_code == 403
    token_id, bearer = personal_token(client)
    listing = client.get(AUTH + '/tokens')
    assert [item['id'] for item in listing.json()['items']] == [token_id]
    assert code not in listing.text and bearer['Authorization'][7:] not in listing.text
    for headers in ({}, bearer):
        assert client.get(AUTH + '/me', headers=headers).json() == account
        assert client.post('/api/v1/datasets', headers=headers, json={'slug': 'new', 'name': 'New'}).status_code == 403
        read = client.get(f'/api/v1/files/{file_id}/download', headers=headers)
        assert read.status_code == 200 and read.content == content
        with client.app.state.sessions() as s:
            log = s.scalar(select(AuditLog).where(AuditLog.action == 'download',
                                                  AuditLog.request_id == read.headers['x-atlas-request-id']))
            assert log.detail['verified_email'] is None
            assert log.detail['temporary_account_id'] == account['account_id']
    assert client.delete(AUTH + '/tokens/' + token_id).status_code == 200
    assert client.get(AUTH + '/me', headers=bearer).status_code == 401
    assert client.get(AUTH + '/me').json() == account


def test_expired_session_and_personal_token(client):
    register(client)
    _, bearer = personal_token(client)
    with client.app.state.sessions.begin() as s:
        s.execute(update(identity.Credential).values(expires=0))
    assert client.get(AUTH + '/me').status_code == 401
    assert client.get(AUTH + '/me', headers=bearer).status_code == 401


@pytest.mark.parametrize('mode', ['email', None])
def test_email_mode_rejects_temporary_credentials_after_restart(site, monkeypatch, mode):
    open_site, _ = site
    with open_site() as c:
        # A previously verified account with this address must not confer its write access.
        with c.app.state.sessions.begin() as s:
            s.add(identity.Account(email=EMAIL, can_write=True))
        account, code = register(c)
        _, bearer = personal_token(c)
        assert c.get(AUTH + '/me', headers=bearer).json() == account
        raw = c.cookies[c.app.state.identity_cookie]

    if mode is None:
        monkeypatch.delenv('ATLAS_AUTH_MODE')
    else:
        monkeypatch.setenv('ATLAS_AUTH_MODE', mode)
    with open_site() as c:
        # Exercise credential validation even when the two modes use different cookie names.
        c.cookies.set(c.app.state.identity_cookie, raw)
        assert c.get(AUTH + '/me').status_code == 401
        assert c.get(AUTH + '/me', headers=bearer).status_code == 401
        assert c.post(AUTH + '/tokens', json={'name': 'new'}).status_code == 401
        assert c.post(REGISTER, json={'email': 'new@campus.invalid'}).status_code == 403
        assert c.post(LOGIN, json={'email': EMAIL, 'login_code': code}).status_code == 403
        with c.app.state.sessions() as s:
            assert s.get(identity.Account, EMAIL).can_write is True
