"""Record authorization before streaming and measure actual ASGI body bytes sent."""
import logging
import re

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from .db import AuditLog, uid


class TransferAudit:
    paths = re.compile(r'/api/(?:v1/)?(?:files/[^/]+/download|datasets/[^/]+/(?:rows|statistics|frame|query|export)|entities/[^/]+/records)/?$')

    def __init__(self, app, sessions):
        self.app = app
        self.sessions = sessions

    def persist(self, **fields):
        with self.sessions.begin() as s:
            s.add(AuditLog(**fields))

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        if scope['type'] != 'http' or not self.paths.fullmatch(path):
            return await self.app(scope, receive, send)
        state = scope.setdefault('state', {})
        action = 'download' if path.rstrip('/').endswith('/download') else 'data.read'
        headers = dict(scope['headers'])
        status, sent, finished, denied = 500, 0, False, False
        fields = None
        request_id = uid()
        detail = {}

        async def tracked(message):
            nonlocal fields, status, sent, finished, denied
            if denied:
                return
            if message['type'] == 'http.response.start':
                status = message['status']
                user = state.get('actor')
                if user:
                    detail.update(state.get('transfer', {}), endpoint=path[:512])
                    if action == 'download':
                        # Client correlation is only a hint. Identity always comes from authentication.
                        correlation = headers.get(b'x-atlas-download-id', b'')
                        detail['download_id'] = (correlation.decode('ascii') if re.fullmatch(
                            rb'[a-f0-9]{32}', correlation) else request_id)
                    fields = dict(token_id=user.token_id, actor=user.actor[:200], request_id=request_id,
                                  dataset_id=detail.get('dataset_id'), file_id=detail.get('file_id'),
                                  client_ip=(scope.get('client') or ('',))[0][:100],
                                  user_agent=headers.get(b'user-agent', b'')[:512].decode('latin1'))
                    try:
                        await run_in_threadpool(self.persist, **fields, action=action+'.start',
                                                detail=detail, status_code=status)
                    except Exception:
                        denied = True
                        fields = None
                        await JSONResponse({'detail': 'Audit unavailable'}, status_code=503)(scope, receive, send)
                        raise AuditUnavailable()
                    message['headers'].extend([(b'x-atlas-request-id', request_id.encode()),
                                               (b'cache-control', b'private, no-store')])
            await send(message)
            if message['type'] == 'http.response.body':
                sent += len(message.get('body', b''))
                finished = not message.get('more_body', False)

        try:
            await self.app(scope, receive, tracked)
        except AuditUnavailable:
            return
        finally:
            if fields:
                outcome = 'interrupted' if not finished else 'failed' if status >= 400 else 'sent'
                if action == 'download':
                    detail['response_bytes'] = sent
                try:
                    await run_in_threadpool(self.persist, **fields, action=action, bytes=sent if status < 400 else 0,
                                            status_code=status, detail={**detail, 'outcome': outcome})
                except Exception:
                    logging.getLogger(__name__).error('Transfer %s remains pending reconciliation', request_id)


class AuditUnavailable(Exception):
    pass
