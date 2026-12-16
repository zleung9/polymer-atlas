"""Exercise the real SMTP client over TLS to a non-forwarding loopback sink."""
import os
import re
import socketserver
import ssl
import subprocess
import threading
from email import policy
from email.parser import BytesParser
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.main import create_app


class MailSink(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        self.wfile.write(b'220 localhost\r\n')
        while line := self.rfile.readline(8192):
            command = line.split()[0].upper()
            if command == b'QUIT':
                self.wfile.write(b'221 goodbye\r\n')
                return
            if command == b'DATA':
                self.wfile.write(b'354 send data\r\n')
                lines = []
                while chunk := self.rfile.readline(8192):
                    if chunk == b'.\r\n':
                        break
                    lines.append(chunk)
                self.server.messages.append(BytesParser(policy=policy.default).parsebytes(b''.join(lines)))
            else:
                assert command in {b'EHLO', b'HELO', b'MAIL', b'RCPT'}
            self.wfile.write(b'250 OK\r\n')


def test_real_mail_transport_to_loopback(tmp_path, monkeypatch):
    cert, key = tmp_path / 'test.pem', tmp_path / 'key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1',
                    '-keyout', key, '-out', cert], capture_output=True, check=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    with socketserver.TCPServer(('127.0.0.1', 0), MailSink) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        server.messages = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for name, value in dict(SMTP_HOST='127.0.0.1', SMTP_PORT=str(server.server_address[1]),
                                    SMTP_USER='', SMTP_PASSWORD='', SMTP_SECURITY='ssl',
                                    SMTP_FROM='qa@atlas.invalid', SSL_CERT_FILE=str(cert),
                                    ATLAS_EMAIL_DOMAINS='xmu.edu.cn,stu.xmu.edu.cn').items():
                monkeypatch.setenv(name, value)
            origin = 'https://atlas.invalid'
            db = os.environ.get('DATABASE_URL') if os.getenv('DATA_ROOT') == '/data/staging' else None
            app = create_app(database_url=db or f'sqlite:///{tmp_path}/qa.db',
                             data_root='/data/staging' if db else tmp_path, token=uuid4().hex,
                             public_base_url=origin)
            with TestClient(app, base_url=origin, headers={'X-Atlas-CSRF':'1', 'Origin':origin}) as c:
                auth = '/api/v1/auth/'
                assert c.get(auth+'status').json()['ready'] and not server.messages
                for domain in ('xmu.edu.cn', 'stu.xmu.edu.cn'):
                    email = f'qa-{uuid4().hex[:12]}@{domain}'
                    assert c.post(auth+'start', json={'email':email}).status_code == 202
                    message = server.messages.pop()
                    assert str(message['To']) == email
                    text = message.get_content()
                    link = re.search(r'https://atlas\.invalid/login#token=([\w-]+)', text).group(1)
                    code = re.search(r'验证码 (\d{6})', text).group(1)
                    proofs = [{'token':link}, {'email':email, 'code':code}]
                    if domain.startswith('stu'):
                        proofs.reverse()
                    assert c.post(auth+'verify', json=proofs[0]).is_success
                    assert c.post(auth+'verify', json=proofs[1]).status_code == 401
                    assert c.get(auth+'me').json()['email'] == email
                    assert c.post(auth+'logout').is_success
        finally:
            server.shutdown()
            thread.join(timeout=5)
