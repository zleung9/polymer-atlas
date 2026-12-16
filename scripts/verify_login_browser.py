"""End-to-end local test. Only temporary data, one ephemeral CA and a loopback mail sink."""
import base64
import hashlib
import json
import os
import re
import runpy
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

import uvicorn
from sqlalchemy import select


project = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(project))


def verify(folder):
    from scripts.verify_tls import temporary_cert
    cert = temporary_cert(folder)
    key = folder / 'privkey.pem'
    pub = subprocess.check_output(['openssl', 'x509', '-in', cert, '-pubkey', '-noout'])
    der = subprocess.check_output(['openssl', 'pkey', '-pubin', '-outform', 'DER'], input=pub)
    pin = base64.b64encode(hashlib.sha256(der).digest()).decode()
    # Set all application inputs before importing modules that initialise a default app.
    os.environ.pop('ATLAS_NFS_EXPORT', None)
    os.environ.update(DATABASE_URL=f'sqlite:///{folder}/temporary.db', DATA_ROOT=str(folder/'files'),
                      FRONTEND_DIST=str(project/'frontend/dist'), API_TOKEN=uuid4().hex,
                      SMTP_HOST='127.0.0.1', SMTP_USER='', SMTP_PASSWORD='', SMTP_SECURITY='ssl',
                      SMTP_FROM='browser-test@atlas.invalid', SSL_CERT_FILE=str(cert),
                      ATLAS_EMAIL_DOMAINS='xmu.edu.cn,stu.xmu.edu.cn')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        origin = f'https://127.0.0.1:{sock.getsockname()[1]}'
        os.environ['PUBLIC_BASE_URL'] = origin
        sink = runpy.run_path(str(project/'tests/test_login_delivery.py'))['MailSink']
        from backend.main import app
        from backend.db import AuditLog, Dataset, File, Version, VersionFile
        with socketserver.TCPServer(('127.0.0.1', 0), sink) as smtp:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            smtp.socket = tls.wrap_socket(smtp.socket, server_side=True)
            smtp.messages = []
            os.environ['SMTP_PORT'] = str(smtp.server_address[1])
            payload = b'polymer,Tg\nPolystyrene,370\n'
            (app.state.data_root/'qa.csv').write_bytes(payload)
            with app.state.sessions.begin() as s:
                d = Dataset(name='Browser sample', slug='browser-test', version='1', file_count=1,
                            total_bytes=len(payload), status='available')
                s.add(d)
                s.flush()
                f = File(dataset_id=d.id, path='qa.csv', storage_path='qa.csv', size=len(payload))
                v = Version(dataset_id=d.id, version='1', file_count=1, total_bytes=len(payload), snapshot={})
                s.add_all([f, v])
                s.flush()
                s.add(VersionFile(version_id=v.id, file_id=f.id))
            server = uvicorn.Server(uvicorn.Config(app, ssl_keyfile=str(key), ssl_certfile=str(cert),
                                                  access_log=False, log_level='error'))
            web = threading.Thread(target=server.run, kwargs={'sockets':[sock]}, daemon=True)
            mail = threading.Thread(target=smtp.serve_forever, daemon=True)
            mail.start()
            web.start()
            try:
                addresses = ['browser-' + uuid4().hex[:10] + '@' + domain
                             for domain in ('xmu.edu.cn', 'stu.xmu.edu.cn')]
                run_browser(origin, pin, addresses, smtp)
            finally:
                server.should_exit = True
                web.join(timeout=8)
                smtp.shutdown()
                mail.join(timeout=5)
            with app.state.sessions() as s:
                from backend.identity import Credential
                logs = s.scalars(select(AuditLog).where(AuditLog.action == 'download')).all()
                starts = s.scalars(select(AuditLog).where(AuditLog.action == 'download.start')).all()
                assert len(logs) == 4
                assert len(starts) == 4 and {e.request_id for e in starts} == {e.request_id for e in logs}
                for address in addresses:
                    own = [event for event in logs if event.detail['verified_email'] == address]
                    assert len(own) == 2 and len({event.token_id for event in own}) == 2
                    assert {e.detail['credential_kind'] for e in own} == {'personal', 'session'}
                    for e in own:
                        credential = s.get(Credential, e.token_id)
                        assert (credential.email, credential.kind) == (address, e.detail['credential_kind'])
                        assert any(item.token_id == e.token_id and item.request_id == e.request_id for item in starts)
                    assert all(e.bytes == len(payload) and e.detail['outcome'] == 'sent'
                               and e.detail['revision'] == '1' for e in own)
                print('PASS two distinct email accounts, four attributed transfers and revision audit')


def run_browser(origin, pin, addresses, smtp):
    # The mail proof is delivered only to the test driver over an anonymous pipe.
    with subprocess.Popen(['node', str(project/'scripts/verify_login_browser.cjs'), origin, pin, *addresses],
                          stdout=subprocess.PIPE, stdin=subprocess.PIPE, text=True,
                          env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','NODE_PATH','TMPDIR')}) as node:
        try:
            for address in addresses:
                if node.stdout.readline().strip() != 'mail' or len(smtp.messages) != 1:
                    raise RuntimeError('Expected one local login email')
                message = smtp.messages.pop()
                assert str(message['To']) == address
                text = message.get_content()
                link = re.search(re.escape(origin) + r'/login#token=[\w-]+', text).group(0)
                code = re.search(r'验证码 (\d{6})', text).group(1)
                node.stdin.write(json.dumps({'link': link, 'code': code}) + '\n')
                node.stdin.flush()
            if node.wait(timeout=45) != 0:
                raise RuntimeError('Browser flow failed')
        finally:
            if node.poll() is None:
                node.terminate()


if __name__ == '__main__':
    if not __debug__ or not (project/'frontend/dist/index.html').is_file():
        raise SystemExit('Build the frontend and enable Python assertions first')
    with tempfile.TemporaryDirectory(prefix='atlas-browser-') as tmp:
        verify(Path(tmp))
