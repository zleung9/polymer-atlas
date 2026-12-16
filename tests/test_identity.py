"""Isolated authentication tests. No network connections or real credentials."""
import secrets
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

from backend import identity as auth
from backend.db import ApiToken, AuditLog, database


ROOT = 'https://atlas.test'
EMAIL = 'demo@stu.xmu.edu.cn'
CSRF = {'Origin': ROOT, 'X-Atlas-CSRF': '1'}
AUTH = '/api/v1/auth'


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.delenv('ATLAS_EMAIL_DOMAINS', raising=False)
    monkeypatch.setenv('SMTP_HOST', 'smtp.test')
    monkeypatch.setenv('SMTP_FROM', 'service@example.test')
    for name in ('SMTP_USER', 'SMTP_PASSWORD', 'SMTP_SECURITY', 'SMTP_PORT'):
        monkeypatch.delenv(name, raising=False)
    engine, sessions = database('sqlite:///' + str(tmp_path / 'identity.db'))
    app = FastAPI()
    admin = 'Bearer ' + secrets.token_hex(32)
    outbox = []

    def require(scope):
        def resolve(request: Request):
            bearer = request.headers.get('authorization')
            if bearer == admin:
                return SimpleNamespace(actor='admin', token_id=None)
            if bearer:
                with sessions() as s:
                    token = s.scalar(select(ApiToken).where(ApiToken.token_hash == auth._digest(bearer[7:])))
                    auth.validate_token(s, token)
            else:
                token = auth.resolve_session(sessions, request)
            if not token:
                raise HTTPException(401)
            if scope == 'admin':
                raise HTTPException(403)
            return SimpleNamespace(token_id=token.id, scopes=token.scopes)
        return resolve

    auth.register(app, sessions, require, ROOT, secrets.token_hex(32))
    app.state.identity_send = lambda *args: outbox.append(args)
    with TestClient(app, base_url=ROOT, headers=CSRF) as client:
        yield SimpleNamespace(app=app, client=client, sessions=sessions, admin=admin, mail=outbox)
    engine.dispose()


def start(site, email=EMAIL):
    response = site.client.post(AUTH + '/start', json={'email': email})
    assert response.status_code == 202
    to, url, code = site.mail[-1]
    link = urlsplit(url)
    assert to == email.lower() and link.path == '/login' and not link.query
    assert len(code) == 6 and code.isdigit() and link.fragment.startswith('token=')
    return link.fragment[6:], code


def login(site, email=EMAIL):
    link, _ = start(site, email)
    response = site.client.post(AUTH + '/verify', json={'token': link})
    assert response.status_code == 200
    return response


@pytest.mark.parametrize('email', ['a@xmu.edu.cn.example', 'x@sub.xmu.edu.cn', 'a@@xmu.edu.cn',
                                   'a@stu.xmu.edu.cn.', 'x@xmu.edu.cn\r\nTo: y@xmu.edu.cn',
                                   'x@хmu.edu.cn', 'a..b@xmu.edu.cn', ' a@xmu.edu.cn'])
def test_exact_domains(site, email):
    assert site.client.post(AUTH + '/start', json={'email': email}).status_code == 422
    assert not site.mail


def test_configurable_whitelist(site, monkeypatch):
    monkeypatch.setenv('ATLAS_EMAIL_DOMAINS', 'XMU.EDU.CN')
    assert site.client.post(AUTH + '/start', json={'email': EMAIL}).status_code == 422
    assert login(site, 'Demo@XMU.edu.cn').json()['email'] == 'demo@xmu.edu.cn'
    monkeypatch.setenv('ATLAS_EMAIL_DOMAINS', '')
    assert site.client.get(AUTH + '/me').status_code == 401


def test_code_login_cookie_logout_and_replay(site):
    c = site.client
    assert c.get(AUTH + '/me').status_code == 401
    token, code = start(site)
    with site.sessions() as s:
        challenge = s.get(auth.Challenge, EMAIL)
        assert challenge.link_hash != token and challenge.code_hash != code
        assert s.get(auth.Account, EMAIL) is None
    response = c.post(AUTH + '/verify', json={'email': EMAIL, 'code': code})
    assert response.json() == c.get(AUTH + '/me').json() == {'email': EMAIL, 'scopes': ['read']}
    cookie = response.headers['set-cookie'].lower()
    assert all(flag in cookie for flag in ('httponly', 'secure', 'samesite=strict', 'path=/'))
    raw = c.cookies.get(site.app.state.identity_cookie)
    assert c.post(AUTH + '/verify', json={'token': token}).status_code == 401
    assert c.post(AUTH + '/verify', json={'email': EMAIL, 'code': code}).status_code == 401
    assert c.get(AUTH + '/me', headers={'Authorization': 'Bearer ' + raw}).status_code == 401
    assert c.post(AUTH + '/logout').status_code == 200
    assert c.get(AUTH + '/me').status_code == 401
    c.cookies.set(site.app.state.identity_cookie, raw)
    assert c.get(AUTH + '/me').status_code == 401
    with site.sessions() as s:
        assert list(s.scalars(select(AuditLog.action))) == ['auth.login', 'auth.logout']


def test_failed_attempts_persist_and_expiry(site):
    token, code = start(site)
    wrong = '000001' if code == '000000' else '000000'
    for _ in range(auth.MAX_ATTEMPTS):
        assert site.client.post(AUTH + '/verify', json={'email': EMAIL, 'code': wrong}).status_code == 401
    assert site.client.post(AUTH + '/verify', json={'token': token}).status_code == 401
    token, _ = start(site, 'other@xmu.edu.cn')
    with site.sessions.begin() as s:
        s.execute(update(auth.Challenge).values(expires=0))
    assert site.client.post(AUTH + '/verify', json={'token': token}).status_code == 401


def test_rate_limit_and_resend(site):
    token, _ = start(site)
    response = site.client.post(AUTH + '/start', json={'email': EMAIL.upper()})
    assert response.status_code == 429 and int(response.headers['Retry-After']) > 0
    assert len(site.mail) == 1
    with site.sessions.begin() as s:
        s.execute(delete(auth.Limit))
    replacement, _ = start(site)
    assert site.client.post(AUTH + '/verify', json={'token': token}).status_code == 401
    assert site.client.post(AUTH + '/verify', json={'token': replacement}).status_code == 200


def test_racing_sends_and_redemptions(site):
    def send(_):
        return site.client.post(AUTH + '/start', json={'email': EMAIL}).status_code

    def redeem(payload):
        with TestClient(site.app, base_url=ROOT, headers=CSRF) as c:
            return c.post(AUTH + '/verify', json=payload).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(send, range(4))) == [202, 429, 429, 429]
        assert len(site.mail) == 1
        email, link, code = site.mail[0]
        data = [{'token': urlsplit(link).fragment[6:]}, {'email': email, 'code': code}]
        assert sorted(pool.map(redeem, data * 2)) == [200, 401, 401, 401]
    with site.sessions() as s:
        assert len(list(s.scalars(select(ApiToken)))) == 1


def test_csrf_and_private_errors(site):
    c = site.client
    for headers in ({'Origin': 'https://other.test'}, {'Origin': 'null'}, {'X-Atlas-CSRF': ''},
                    {'Sec-Fetch-Site': 'cross-site'}):
        assert c.post(AUTH + '/start', headers=headers, json={'email': EMAIL}).status_code == 403
    private = secrets.token_hex(32)
    error = c.post(AUTH + '/verify', json={'token': [private]})
    assert error.status_code == 422 and private not in error.text
    login(site)
    assert c.post(AUTH + '/tokens', json={'name': 'sample'}, headers={'X-Atlas-CSRF': ''}).status_code == 403
    assert c.post(AUTH + '/logout', headers={'Origin': 'https://other.test'}).status_code == 403
    assert c.get(AUTH + '/me').status_code == 200


def test_grant_personal_token_and_downgrade(site):
    c = site.client
    login(site)
    url = AUTH + '/users/' + EMAIL + '/scopes'
    scopes = {'scopes': ['read', 'write']}
    admin = {'Authorization': site.admin}
    assert c.put(url, json=scopes).status_code == 403
    assert c.post(AUTH + '/tokens', json={'name': 't', **scopes}).status_code == 403
    assert c.put(url, json=scopes, headers=admin).status_code == 200
    response = c.post(AUTH + '/tokens', json={'name': 't', **scopes})
    assert response.status_code == 201 and response.headers['Cache-Control'] == 'no-store'
    raw = response.json()['token']
    bearer = {'Authorization': 'Bearer ' + raw}
    assert c.get(AUTH + '/me', headers=bearer).json() == {'email': EMAIL, **scopes}
    assert c.post(AUTH + '/tokens', json={'name': 'child'}, headers=bearer).status_code == 401
    assert raw not in c.get(AUTH + '/tokens').text
    assert c.put(url, json={'scopes': ['read']}, headers=admin).status_code == 200
    assert c.get(AUTH + '/me', headers=bearer).status_code == 401
    assert c.get(AUTH + '/me').json()['scopes'] == ['read']
    assert c.put(url, json=scopes, headers=admin).status_code == 200
    assert c.get(AUTH + '/me', headers=bearer).status_code == 401


def test_credential_isolation_and_expiry(site):
    c = site.client
    login(site)
    pat = c.post(AUTH + '/tokens', json={'name': 'sdk'}).json()
    assert pat['scopes'] == ['read']
    with site.sessions.begin() as s:
        credential = s.get(auth.Credential, pat['id'])
        assert auth.validate_token(s, s.get(ApiToken, pat['id'])) == EMAIL
        credential.expires = 0
        forged = ApiToken(name='legacy', owner=EMAIL, token_hash=secrets.token_hex(32))
        s.add(forged)
        s.flush()
        assert auth.validate_token(s, forged) is None
    assert c.get(AUTH + '/me', headers={'Authorization': 'Bearer ' + pat['token']}).status_code == 401
    assert len(c.get(AUTH + '/tokens').json()['items']) == 1
    login(site, 'other@xmu.edu.cn')
    assert not c.get(AUTH + '/tokens').json()['items']
    assert c.delete(AUTH + '/tokens/' + pat['id']).status_code == 404
    other = c.post(AUTH + '/tokens', json={'name': 'other'}).json()
    assert c.delete(AUTH + '/tokens/' + other['id']).status_code == 200
    assert c.get(AUTH + '/me', headers={'Authorization': 'Bearer ' + other['token']}).status_code == 401
    with site.sessions.begin() as s:
        s.execute(update(auth.Credential).values(expires=0))
    assert c.get(AUTH + '/me').status_code == 401


def test_failed_delivery_invalidates_login(site):
    def fail(*args):
        raise OSError('private mail details')

    site.app.state.identity_send = fail
    response = site.client.post(AUTH + '/start', json={'email': EMAIL})
    assert response.status_code == 503 and 'private mail details' not in response.text
    with site.sessions() as s:
        assert s.get(auth.Challenge, EMAIL) is None


@pytest.mark.parametrize('mode', ['ssl', 'starttls'])
def test_smtp_requires_encryption(monkeypatch, mode):
    calls = []

    class Mail:
        def __init__(self, host, port, **kw):
            if mode == 'ssl':
                assert kw['context'].check_hostname and port == 465
                calls.append('encrypted')

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def starttls(self, context):
            assert context.check_hostname
            calls.append('encrypted')

        def login(self, *_args):
            calls.append('login')

        def send_message(self, msg):
            assert msg['To'] == EMAIL and '/login#token=' in msg.get_content()
            calls.append('sent')

    monkeypatch.setattr(auth.smtplib, 'SMTP', Mail)
    monkeypatch.setattr(auth.smtplib, 'SMTP_SSL', Mail)
    monkeypatch.setenv('SMTP_SECURITY', mode)
    monkeypatch.setenv('SMTP_HOST', 'smtp.test')
    monkeypatch.delenv('SMTP_PORT', raising=False)
    monkeypatch.setenv('SMTP_FROM', 'service@example.test')
    monkeypatch.setenv('SMTP_USER', 'service@example.test')
    monkeypatch.setenv('SMTP_PASSWORD', secrets.token_hex())
    auth._send_email(EMAIL, ROOT + '/login#token=example', '012345')
    assert calls == ['encrypted', 'login', 'sent']
    monkeypatch.setenv('SMTP_SECURITY', 'plain')
    with pytest.raises(ValueError):
        auth._send_email(EMAIL, ROOT, '012345')


@pytest.fixture
def configured(site, monkeypatch):
    site.app.state.identity_send = auth._send_email
    monkeypatch.setenv('SMTP_SECURITY', 'starttls')
    monkeypatch.setenv('SMTP_HOST', 'not-public.mail.test')
    monkeypatch.setenv('SMTP_PORT', '587')
    monkeypatch.setenv('SMTP_FROM', 'Atlas <service@example.test>')
    monkeypatch.setenv('SMTP_USER', 'not-public-user')
    monkeypatch.setenv('SMTP_PASSWORD', secrets.token_hex(12))
    monkeypatch.setattr(auth.smtplib, 'SMTP', lambda *a, **kw: pytest.fail('Unexpected mail connection'))
    monkeypatch.setattr(auth.smtplib, 'SMTP_SSL', lambda *a, **kw: pytest.fail('Unexpected mail connection'))
    return site


def test_status_is_public_private_and_read_only(configured, monkeypatch):
    monkeypatch.setenv('ATLAS_EMAIL_DOMAINS', ' XMU.edu.cn, xmu.edu.cn,stu.xmu.edu.cn,invalid@domain.org,')
    with TestClient(configured.app, base_url=ROOT) as c:
        response = c.get(AUTH + '/status')
        assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
        assert response.json() == {'ready': True, 'domains': ['xmu.edu.cn', 'stu.xmu.edu.cn'],
                                   'message': '邮箱登录配置已就绪。'}
        assert not response.cookies
        monkeypatch.setenv('SMTP_USER', '')
        monkeypatch.setenv('SMTP_PASSWORD', '')
        assert c.get(AUTH + '/status').json()['ready'] is True
    with configured.sessions() as s:
        for model in (auth.Account, auth.Challenge, auth.Limit, ApiToken, AuditLog):
            assert not s.scalar(select(model))


@pytest.mark.parametrize('name,value', [
    ('SMTP_HOST', ''), ('SMTP_SECURITY', 'plain'), ('SMTP_PORT', 'abc'), ('SMTP_PORT', '65536'),
    ('SMTP_USER', ''), ('SMTP_PASSWORD', ''), ('SMTP_FROM', 'unusable'), ('ATLAS_EMAIL_DOMAINS', ' , '),
])
def test_status_unavailable_rejects_before_challenge(configured, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    response = configured.client.get(AUTH + '/status')
    assert response.status_code == 200 and not response.json()['ready']
    assert '浏览' in response.json()['message'] and 'not-public' not in response.text
    rejected = configured.client.post(AUTH + '/start', json={'email': EMAIL})
    assert rejected.status_code == 503 and rejected.json()['detail'] == response.json()['message']
    with configured.sessions() as s:
        assert s.get(auth.Challenge, EMAIL) is None
        assert not s.scalar(select(auth.Limit))


@pytest.mark.parametrize('url,secret', [('http://atlas.test', 'synthetic'), (ROOT, ''), (ROOT + '?v=1', 'synthetic')])
def test_status_requires_secure_origin_and_secret(configured, monkeypatch, url, secret):
    monkeypatch.delenv('ATLAS_ALLOW_HTTP_LOGIN', raising=False)
    app = FastAPI()
    auth.register(app, configured.sessions, lambda _: lambda: None, url, secret)
    with TestClient(app) as c:
        assert c.get(AUTH + '/status').json()['ready'] is False


def test_mail_outage_does_not_break_existing_link(site, monkeypatch):
    link, _ = start(site)
    site.app.state.identity_send = auth._send_email
    monkeypatch.delenv('SMTP_HOST', raising=False)
    assert site.client.get(AUTH + '/status').json()['ready'] is False
    assert site.client.post(AUTH + '/verify', json={'token': link}).status_code == 200
