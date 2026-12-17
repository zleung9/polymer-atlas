"""Email login and an explicitly enabled, isolated temporary identity provider."""
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import ssl
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import BigInteger, ForeignKey, Integer, String, delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Mapped, mapped_column

from .db import ApiToken, AuditLog, Base, now, uid


LINK_TTL = 600
SESSION_TTL = 12 * 3600
TOKEN_TTL = 90 * 86400
MAX_ATTEMPTS = 5
PREFIX = '/api/v1/auth'


class Account(Base):
    __tablename__ = 'identity_accounts'
    email: Mapped[str] = mapped_column(String(150), primary_key=True)
    can_write: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[str] = mapped_column(String(50), default=now)

    @property
    def scopes(self):
        return ['read', 'write'] if self.can_write else ['read']


class TemporaryAccount(Base):
    # Only the opaque account ID is shared with the permission and credential tables.
    # The claimed address must never be treated as a verified university identity.
    __tablename__ = 'identity_temporary_accounts'
    account_id: Mapped[str] = mapped_column(ForeignKey('identity_accounts.email'), primary_key=True)
    username: Mapped[str] = mapped_column(String(150), unique=True)
    code_hash: Mapped[str] = mapped_column(String(64))


def temporary_mode():
    return os.getenv('ATLAS_AUTH_MODE', 'email') == 'temporary'


def is_temporary(account_id):
    return bool(account_id and re.fullmatch(r'tmp-[0-9a-f]{32}', account_id))


class Credential(Base):
    """Explicit binding. An old token's free-form owner is never proof of identity."""
    __tablename__ = 'identity_credentials'
    token_id: Mapped[str] = mapped_column(ForeignKey('api_tokens.id'), primary_key=True)
    email: Mapped[str] = mapped_column(ForeignKey('identity_accounts.email'), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    expires: Mapped[int] = mapped_column(BigInteger)


class Challenge(Base):
    __tablename__ = 'identity_challenges'
    email: Mapped[str] = mapped_column(String(150), primary_key=True)
    link_hash: Mapped[str] = mapped_column(String(64), unique=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer)
    expires: Mapped[int] = mapped_column(BigInteger, index=True)


class Limit(Base):
    __tablename__ = 'identity_rate_limits'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
    until: Mapped[int] = mapped_column(BigInteger, index=True)


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class _PrivateRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def protected(request):
            try:
                response = await handle(request)
            except RequestValidationError:
                # Default validation errors include the original value, which may be a login secret.
                raise HTTPException(422, '请检查登录或令牌请求的字段') from None
            response.headers['Cache-Control'] = 'no-store'
            return response

        return protected


class Start(Input):
    email: str = Field(max_length=150)


class TemporaryLogin(Start):
    login_code: str = Field(max_length=128)


class Verify(Input):
    email: str | None = None
    code: str | None = None
    token: str | None = None


class Grant(Input):
    scopes: list[Literal['read', 'write']] = Field(min_length=1, max_length=2)


class NewToken(Grant):
    name: str = Field(min_length=1, max_length=80, pattern=r'^[^<>\x00-\x1f\x7f]+$')
    scopes: list[Literal['read', 'write']] = Field(default_factory=lambda: ['read'], min_length=1, max_length=2)


def _domains() -> list[str]:
    configured = os.getenv('ATLAS_EMAIL_DOMAINS', 'xmu.edu.cn,stu.xmu.edu.cn')
    names = (name.strip().lower() for name in configured.split(','))
    label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
    return list(dict.fromkeys(name for name in names if len(name) <= 148
                              and re.fullmatch(rf'{label}(?:\.{label})+', name)))


def _email(value: str) -> str:
    local, _, domain = value.lower().partition('@')
    if not (value.isascii() and len(value) <= 150 and len(local) <= 64
            and re.fullmatch(r'[a-z0-9_+-]+(?:\.[a-z0-9_+-]+)*', local)
            and domain in _domains()):
        raise HTTPException(422, '请使用允许的学校邮箱地址')
    return value.lower()


def _mail_settings():
    host = os.getenv('SMTP_HOST', '').strip()
    mode = os.getenv('SMTP_SECURITY', 'ssl').lower()
    port = int(os.getenv('SMTP_PORT') or (465 if mode == 'ssl' else 587))
    user = os.getenv('SMTP_USER')
    password = os.getenv('SMTP_PASSWORD')
    sender = os.getenv('SMTP_FROM') or user or ''
    if (not host or re.search(r'[\s/@]', host) or not 1 <= port <= 65535
            or mode not in {'ssl', 'starttls'} or bool(user) != bool(password)
            or (user and (not user.strip() or not password.strip()))):
        raise ValueError('Invalid SMTP settings')
    header = EmailMessage()
    header['From'] = sender
    address = header['From']
    if (address.defects or len(address.addresses) != 1 or not address.addresses[0].username
            or not address.addresses[0].domain):
        raise ValueError('Invalid sender')
    return host, port, mode, user, password, sender


def _send_email(recipient: str, link: str, code: str):
    host, port, mode, user, password, sender = _mail_settings()
    message = EmailMessage()
    message['From'], message['To'] = sender, recipient
    message['Subject'] = 'Polymer Atlas 登录验证'
    message.set_content(f'请在 10 分钟内打开以下链接登录 Polymer Atlas，或在登录页输入验证码 {code}。\n'
                        f'\n{link}\n\n两种方式仅能使用一次。若非本人操作，请忽略此邮件，不要转发。')
    context = ssl.create_default_context()
    # Avoid a workstation DNS lookup after connecting to a loopback mail sink.
    local = {'local_hostname': 'localhost'} if host in {'127.0.0.1', '::1'} else {}
    client = (smtplib.SMTP_SSL(host, port, timeout=10, context=context, **local) if mode == 'ssl'
              else smtplib.SMTP(host, port, timeout=10, **local))
    with client as smtp:
        if mode == 'starttls':
            smtp.starttls(context=context)
        if user:
            smtp.login(user, password)
        smtp.send_message(message)


def _insert(s, model):
    return (sqlite_insert if s.get_bind().dialect.name == 'sqlite' else pg_insert)(model)


def _limit(s, key, timestamp, seconds, maximum):
    # Row-level atomic reservation, shared across processes. First request starts the window.
    stmt = _insert(s, Limit).values(key=key, count=1, until=timestamp + seconds)
    stmt = stmt.on_conflict_do_update(index_elements=[Limit.key], set_={'count': Limit.count + 1},
                                      where=Limit.count < maximum).returning(Limit.count)
    if s.scalar(stmt) is None:
        remaining = s.get(Limit, key).until - timestamp
        raise HTTPException(429, '请求过于频繁，请稍后再试', headers={'Retry-After': str(max(1, remaining))})


def _csrf(request):
    if request.method in {'GET', 'HEAD', 'OPTIONS'}:
        return
    origin = request.headers.get('origin')
    if (request.headers.get('x-atlas-csrf') != '1'
            or (origin is not None and origin != request.app.state.identity_origin)
            or request.headers.get('sec-fetch-site', 'same-origin') != 'same-origin'):
        raise HTTPException(403, '请从平台同源页面发起请求')


def _denied():
    return HTTPException(401, '登录凭据无效或已过期')


def _validate(s, token, kind):
    if token is None or token.revoked_at:
        raise _denied()
    binding = s.get(Credential, token.id)
    if not binding:
        if kind == 'session':
            raise _denied()
        return None  # Legacy bearer credentials retain their pre-existing semantics.
    if binding.kind != kind or binding.expires <= time.time():
        raise _denied()
    account = s.get(Account, binding.email)
    if not account or token.owner != account.email or not set(token.scopes) <= set(account.scopes):
        raise _denied()
    if is_temporary(account.email):
        local = s.get(TemporaryAccount, account.email)
        if not temporary_mode() or not local or local.username.partition('@')[2] not in _domains():
            raise _denied()
        return account.email
    try:
        return _email(account.email)
    except HTTPException:
        raise _denied() from None


def validate_token(s, token) -> str | None:
    """Return the account key, which may be a temporary ID or a verified email."""
    return _validate(s, token, 'personal')


def _digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def resolve_session(sessions, request: Request) -> ApiToken | None:
    if 'authorization' in request.headers:
        return None
    raw = request.cookies.get(request.app.state.identity_cookie, '')
    if not re.fullmatch(r'ses_[A-Za-z0-9_-]{43}', raw):
        return None
    _csrf(request)
    with sessions.begin() as s:
        token = s.scalar(select(ApiToken).where(ApiToken.token_hash == _digest(raw)))
        _validate(s, token, 'session')
        token.last_used_at = now()
        return token


def _audit(s, request, action, actor, token_id, **detail):
    s.add(AuditLog(action=action, actor=actor, token_id=token_id, detail=detail,
                   client_ip=request.client.host[:100] if request.client else ''))


def _lock_account(s, email):
    # SQLite ignores FOR UPDATE. Acquire a write lock before reading the permission snapshot.
    if s.get_bind().dialect.name == 'sqlite':
        s.execute(update(Account).where(Account.email == email).values(email=Account.email))
    return s.get(Account, email, with_for_update=True)


def _issue(s, account, kind, name, scopes):
    browser = kind == 'session'
    raw = ('ses_' if browser else 'pat_') + secrets.token_urlsafe(32)
    token = ApiToken(name=name, token_hash=_digest(raw), owner=account.email, scopes=scopes,
                     prefix='session' if browser else raw[:12])
    s.add(token)
    s.flush()
    binding = Credential(token_id=token.id, email=account.email, kind=kind,
                         expires=int(time.time()) + (SESSION_TTL if browser else TOKEN_TTL))
    s.add(binding)
    return token, binding, raw


def _metadata(token, binding):
    payload = {k: getattr(token, k) for k in ('id', 'name', 'prefix', 'scopes', 'created_at', 'last_used_at', 'revoked_at')}
    payload['expires_at'] = datetime.fromtimestamp(binding.expires, timezone.utc).isoformat()
    return payload


def register(app, sessions, require, base_url, secret):
    public = urlsplit(base_url)
    secure = public.scheme == 'https'
    cookie = '__Host-atlas_session' if secure else 'atlas_session'
    if temporary_mode() and not secure:
        cookie = 'atlas_temporary_session'
    cookie_path = '/api' if cookie == 'atlas_temporary_session' else '/'
    app.state.identity_cookie = cookie
    app.state.identity_origin = f'{public.scheme}://{public.netloc}'
    app.state.identity_send = _send_email

    def keyed(text):
        return hmac.digest(secret.encode(), text.encode(), 'sha256').hex()

    def login_configured():
        return bool(secret and secret.strip() and public.hostname and public.path in ('', '/')
                    and not (public.query or public.fragment or public.username or public.password)
                    and (secure or (public.scheme == 'http' and (
                        public.hostname in {'localhost', '127.0.0.1', '::1'}
                        or os.getenv('ATLAS_ALLOW_HTTP_LOGIN') == '1'))))

    def can_send():
        # This check is local and must never disclose or contact the mail server.
        try:
            _mail_settings()
        except Exception:
            return False
        return callable(app.state.identity_send)

    unavailable = '邮箱登录暂未开放。你仍可浏览数据目录、检索聚合物、查看数据卡和部分样本。'

    router = APIRouter(prefix=PREFIX, route_class=_PrivateRoute)

    @router.get('/status')
    def status():
        """仅检查邮箱登录配置是否完整，不连接邮件服务器或测试实际投递。"""
        domains = _domains()
        if temporary_mode():
            ready = bool(domains and secret.strip() and public.hostname and public.path in ('', '/')
                         and not public.query and not public.fragment)
            return {'ready': ready, 'mode': 'temporary', 'domains': domains,
                    'message': '邮箱仅作用户名，注册不发送邮件。' if ready else unavailable}
        ready = bool(domains) and login_configured() and can_send()
        return {'ready': ready, 'domains': domains, 'message': '邮箱登录配置已就绪。' if ready else unavailable}

    def temporary_request(request, email, operation):
        _csrf(request)
        if not temporary_mode() or not status()['ready']:
            raise HTTPException(403, '临时账号入口未启用')
        username = _email(email.strip())
        ip = request.client.host if request.client else 'unknown'
        timestamp = int(time.time())
        # Committed independently so unsuccessful attempts still count against the limits.
        with sessions.begin() as s:
            s.execute(delete(Limit).where(Limit.until <= timestamp))
            _limit(s, keyed(f'tmp:{operation}:ip:{ip}'), timestamp, 600, 30 if operation == 'register' else 120)
            _limit(s, keyed(f'tmp:{operation}:user:{username}'), timestamp, 600, 12)
        return username

    def temporary_result(local, scopes):
        return {'email': local.username, 'account_id': local.account_id,
                'temporary': True, 'scopes': list(scopes)}

    def temporary_session(s, account, local, request, response):
        token, _, raw = _issue(s, account, 'session', 'browser', account.scopes)
        _audit(s, request, 'auth.temporary.login', local.account_id, token.id)
        response.set_cookie(cookie, raw, max_age=SESSION_TTL, path=cookie_path,
                            secure=secure, httponly=True, samesite='strict')
        return temporary_result(local, token.scopes)

    @router.post('/temporary/register', status_code=201)
    def register_temporary(body: Start, request: Request, response: Response):
        username = temporary_request(request, body.email, 'register')
        account_id = 'tmp-' + uid()
        code = 'AT-' + secrets.token_urlsafe(18)
        with sessions.begin() as s:
            account = Account(email=account_id)
            s.add(account)
            s.flush()
            create = _insert(s, TemporaryAccount).values(account_id=account_id, username=username,
                code_hash=keyed(f'temporary:{username}:{code}')).on_conflict_do_nothing(
                    index_elements=[TemporaryAccount.username]).returning(TemporaryAccount.account_id)
            if not s.scalar(create):
                raise HTTPException(409, '该用户名已注册，请使用平台登录码登录。')
            local = s.get(TemporaryAccount, account_id)
            _audit(s, request, 'auth.temporary.register', account_id, None)
            result = temporary_session(s, account, local, request, response)
        return {**result, 'login_code': code}

    @router.post('/temporary/login')
    def login_temporary(body: TemporaryLogin, request: Request, response: Response):
        username = temporary_request(request, body.email, 'login')
        check = keyed(f'temporary:{username}:{body.login_code.strip()}')
        with sessions.begin() as s:
            local = s.scalar(select(TemporaryAccount).where(TemporaryAccount.username == username))
            if not hmac.compare_digest(check, local.code_hash if local else '0' * 64) or not local:
                raise HTTPException(401, '邮箱或平台登录码有误')
            account = _lock_account(s, local.account_id)
            return temporary_session(s, account, local, request, response)

    @router.post('/start', status_code=202)
    def start(body: Start, request: Request):
        _csrf(request)
        if temporary_mode() or not status()['ready']:
            raise HTTPException(503, unavailable)
        email = _email(body.email)
        timestamp = int(time.time())
        link = secrets.token_urlsafe(32)
        code = f'{secrets.randbelow(1_000_000):06d}'
        fields = dict(link_hash=keyed('link:' + link), code_hash=keyed(f'code:{email}:{code}'),
                      expires=timestamp + LINK_TTL, attempts=0)
        ip = request.client.host if request.client else 'unknown'
        with sessions.begin() as s:
            s.execute(delete(Limit).where(Limit.until <= timestamp))
            _limit(s, keyed('global'), timestamp, 3600, 300)
            _limit(s, keyed('ip:' + ip), timestamp, 600, 30)
            _limit(s, keyed('hour:' + email), timestamp, 3600, 6)
            _limit(s, keyed('minute:' + email), timestamp, 60, 1)
            s.execute(delete(Challenge).where(Challenge.expires <= timestamp))
            stmt = _insert(s, Challenge).values(email=email, **fields)
            s.execute(stmt.on_conflict_do_update(index_elements=[Challenge.email], set_=fields))
        try:
            app.state.identity_send(email, f'{base_url.rstrip("/")}/login#token={link}', code)
        except Exception:
            with sessions.begin() as s:
                s.execute(delete(Challenge).where(Challenge.link_hash == fields['link_hash']))
            raise HTTPException(503, '登录邮件发送失败，请联系管理员或稍后重试') from None
        return {'ok': True, 'expires_in': LINK_TTL, 'retry_after': 60}

    @router.post('/verify')
    def verify(body: Verify, request: Request, response: Response):
        _csrf(request)
        # A working mail relay is not needed to redeem a previously issued challenge.
        if temporary_mode() or not login_configured():
            raise HTTPException(503, unavailable)
        timestamp = int(time.time())
        if body.token is not None and body.email is None and body.code is None:
            if not re.fullmatch(r'[A-Za-z0-9_-]{43}', body.token):
                raise _denied()
            match = Challenge.link_hash == keyed('link:' + body.token)
        elif body.token is None and body.email and re.fullmatch('[0-9]{6}', body.code or ''):
            match = Challenge.email == _email(body.email)
        else:
            raise _denied()
        with sessions.begin() as s:
            s.execute(delete(Limit).where(Limit.until <= timestamp))
            ip = request.client.host if request.client else 'unknown'
            _limit(s, keyed('verify:' + ip), timestamp, 600, 120)
            # UPDATE first to serialize concurrent code/link redemption, including on SQLite.
            row = s.scalar(update(Challenge).where(match, Challenge.attempts < MAX_ATTEMPTS,
                           Challenge.expires > timestamp).values(attempts=Challenge.attempts + 1).returning(Challenge))
            valid = row is not None and (body.token is not None or hmac.compare_digest(
                row.code_hash, keyed(f'code:{row.email}:{body.code}')))
            if valid:
                email = _email(row.email)
                s.delete(row)
                s.execute(_insert(s, Account).values(email=email).on_conflict_do_nothing(index_elements=[Account.email]))
                account = s.get(Account, email, with_for_update=True)
                token, _, raw = _issue(s, account, 'session', 'browser', account.scopes)
                _audit(s, request, 'auth.login', email, token.id)
        if not valid:  # Commit the failed attempt before returning an error.
            raise _denied()
        response.set_cookie(cookie, raw, max_age=SESSION_TTL, path='/', secure=secure, httponly=True, samesite='strict')
        return {'email': email, 'scopes': token.scopes}

    def browser(request: Request):
        token = resolve_session(sessions, request)
        if token is None:
            raise _denied()
        return token

    @router.get('/me')
    def me(principal=Depends(require('any'))):
        with sessions() as s:
            binding = s.get(Credential, principal.token_id) if principal.token_id else None
            if not binding:
                raise _denied()
            if is_temporary(binding.email):
                return temporary_result(s.get(TemporaryAccount, binding.email), principal.scopes)
            return {'email': binding.email, 'scopes': list(principal.scopes)}

    @router.post('/logout')
    def logout(request: Request, response: Response, session=Depends(browser)):
        with sessions.begin() as s:
            s.execute(update(ApiToken).where(ApiToken.id == session.id).values(revoked_at=now()))
            _audit(s, request, 'auth.logout', session.owner, session.id)
        response.delete_cookie(cookie, path=cookie_path, secure=secure, httponly=True, samesite='strict')
        return {'ok': True}

    @router.get('/tokens')
    def tokens(session=Depends(browser)):
        with sessions() as s:
            rows = s.execute(select(ApiToken, Credential).join(Credential).where(
                Credential.email == session.owner, Credential.kind == 'personal').order_by(ApiToken.created_at.desc()))
            return {'items': [_metadata(*row) for row in rows]}

    @router.post('/tokens', status_code=201)
    def create_token(body: NewToken, request: Request, session=Depends(browser)):
        scopes = sorted(set(body.scopes))
        if not body.name.strip():
            raise HTTPException(422, '请填写令牌名称')
        with sessions.begin() as s:
            account = _lock_account(s, session.owner)
            current = s.get(ApiToken, session.id, with_for_update=True)
            _validate(s, current, 'session')
            if not set(scopes) <= set(current.scopes) & set(session.scopes):
                raise HTTPException(403, '不能授予超出当前账号范围的权限')
            token, binding, raw = _issue(s, account, 'personal', body.name.strip(), scopes)
            _audit(s, request, 'auth.token.create', session.owner, session.id, issued_id=token.id, scopes=scopes)
            return {**_metadata(token, binding), 'token': raw}

    @router.delete('/tokens/{identifier}')
    def revoke(identifier: str, request: Request, session=Depends(browser)):
        with sessions.begin() as s:
            token = s.scalar(select(ApiToken).join(Credential).where(Credential.email == session.owner,
                             Credential.kind == 'personal', ApiToken.id == identifier).with_for_update())
            if not token:
                raise HTTPException(404, '未找到个人令牌')
            if not token.revoked_at:
                token.revoked_at = now()
                _audit(s, request, 'auth.token.revoke', session.owner, session.id, revoked_id=identifier)
        return {'ok': True}

    @router.put('/users/{email}/scopes')
    def grant(email: str, body: Grant, request: Request, admin=Depends(require('admin'))):
        if not (temporary_mode() and is_temporary(email)):
            email = _email(email)
        if 'read' not in body.scopes:
            raise HTTPException(422, '账号需要保留读取权限')
        with sessions.begin() as s:
            account = _lock_account(s, email)
            if not account:
                raise HTTPException(404, '该邮箱尚未完成注册')
            account.can_write = 'write' in body.scopes
            for token, binding in s.execute(select(ApiToken, Credential).join(Credential).where(
                    Credential.email == email, ApiToken.revoked_at.is_(None)).with_for_update()):
                if binding.kind == 'session':
                    token.scopes = account.scopes
                elif not account.can_write and 'write' in token.scopes:
                    token.revoked_at = now()
            _audit(s, request, 'auth.grant', admin.actor, admin.token_id, email=email, scopes=account.scopes)
            return {'email': email, 'scopes': account.scopes}

    app.include_router(router)
