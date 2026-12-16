"""Offline certificate check, isolated loopback test or read-only HTTPS health probe."""
import argparse
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import tempfile
import time
from urllib.parse import urlsplit


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def origin(value):
    parsed = urlsplit(value)
    check(parsed.scheme == 'https' and parsed.hostname and parsed.username is None
          and not parsed.path and not parsed.query and not parsed.fragment
          and parsed.port != 0 and value == 'https://' + parsed.netloc,
          'Use an HTTPS origin without credentials, trailing slash, query or fragment')
    return parsed


def run(*args):
    # Command output can contain internal configuration. Never echo it on failure.
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if result.returncode:
        raise RuntimeError(f'{args[0]} {args[1]} failed (exit {result.returncode})')
    return result.stdout.decode().strip()


def preflight(url, folder, ca):
    cert, key = folder / 'fullchain.pem', folder / 'privkey.pem'
    for path in (cert, key):
        check(path.is_file() and not path.is_symlink(), 'Missing or linked certificate file')
    check(key.stat().st_mode & 0o077 == 0, 'Key permissions must be 0400 or 0600')
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key, password=lambda: '')
    # Prove chain validity, SAN match and key possession using memory BIOs only.
    client = ssl.create_default_context(cafile=ca)
    client.hostname_checks_common_name = False
    left, right = ssl.MemoryBIO(), ssl.MemoryBIO()
    c = client.wrap_bio(left, right, server_hostname=url.hostname)
    s = server.wrap_bio(right, left, server_side=True)
    for _ in range(10):
        for peer in (c, s):
            try:
                peer.do_handshake()
            except ssl.SSLWantReadError:
                pass
        if c.version() and s.version():
            expires = ssl.cert_time_to_seconds(c.getpeercert()['notAfter'])
            check(expires > time.time() + 3600, 'Certificate expires within one hour')
            print('PASS offline handshake, key, hostname, certificate trust and expiration')
            return
    raise RuntimeError('Handshake incomplete')


def probe(url, ca):
    ctx = ssl.create_default_context(cafile=ca)
    ctx.hostname_checks_common_name = False
    connection = http.client.HTTPSConnection(url.hostname, url.port, context=ctx, timeout=10)
    try:
        connection.request('GET', '/api/health')
        response = connection.getresponse()
        check(response.status == 200 and json.loads(response.read(4096)).get('status') == 'ok',
              'Unexpected API health response')
        print('PASS trusted HTTPS and application health')
    finally:
        connection.close()


def temporary_cert(folder):
    run('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
        '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1,DNS:localhost',
        '-keyout', folder / 'privkey.pem', '-out', folder / 'fullchain.pem')
    (folder / 'privkey.pem').chmod(0o600)
    return folder / 'fullchain.pem'


MOCK = '''
import http.server, json
class Probe(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def send(self, code, data, headers=()):
        self.send_response(code)
        for k,v in headers: self.send_header(k,v)
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        if self.path == '/api/health': self.send(200, b'{"status":"ok"}')
        elif self.headers.get('Range')=='bytes=1-3':
            self.send(206,b'bcd',[('Content-Range','bytes 1-3/5')])
        else: self.send(400,b'')
    def do_PATCH(self):
        data=self.rfile.read(int(self.headers.get('Content-Length', '0')))
        keys=['Host','Origin','X-Forwarded-For','X-Forwarded-Proto','Upload-Offset','X-Atlas-CSRF']
        self.send(200, json.dumps([len(data), *[self.headers.get(k) for k in keys]]).encode())
http.server.ThreadingHTTPServer(('127.0.0.1',8000),Probe).serve_forever()
'''


def isolated(folder, ca, conf):
    check(os.getuid() != 0, 'Run this isolated test as an unprivileged Docker user')
    check(conf.is_file(), 'Proxy configuration is missing')
    containers = []
    try:
        app = run('docker', 'run', '--pull=never', '--rm', '-d', '-p', '127.0.0.1::8443',
                  '--read-only', '--cap-drop=ALL', '--user=65534:65534', 'python:3.12-slim', 'python', '-c', MOCK)
        containers.append(app)
        addr = run('docker', 'port', app, '8443/tcp')
        check(addr.startswith('127.0.0.1:'), 'Test endpoint must be local')
        proxy = run('docker', 'run', '--pull=never', '--rm', '-d', '--network', 'container:' + app,
                    '--user', f'{os.getuid()}:{os.getgid()}', '--read-only', '--cap-drop=ALL',
                    '--tmpfs', '/tmp:size=16m,mode=1777', '-v', f'{conf}:/etc/nginx/nginx.conf:ro',
                    '-v', f'{folder}:/etc/atlas-tls:ro', '--entrypoint', 'nginx', 'nginx:alpine',
                    '-c', '/etc/nginx/nginx.conf', '-g', 'daemon off;')
        containers.append(proxy)
        url = origin('https://' + addr)
        for i in range(20):
            try:
                probe(url, ca)
                break
            except (ConnectionError, socket.timeout):
                if i == 19:
                    raise
                time.sleep(0.1)
        c = http.client.HTTPSConnection(url.hostname, url.port, context=ssl.create_default_context(cafile=ca), timeout=15)
        marker = secrets.token_hex(16)
        route = '/api/v1/test?query=' + marker
        headers = {'X-Forwarded-For': '192.0.2.1', 'Origin': url.geturl(), 'X-Atlas-CSRF': '1',
                   'Authorization': 'Bearer ' + marker, 'Upload-Offset': '12'}
        c.request('PATCH', route, b'x' * 16777216, headers)
        result = c.getresponse()
        check(result.status == 200, 'Maximum-size chunk failed')
        size, host, site, address, proto, offset, csrf = json.loads(result.read())
        check([size, host, site, proto, offset, csrf] == [16777216, addr, url.geturl(), 'https', '12', '1']
              and address and '192.0.2.1' not in address, 'Forwarded metadata mismatch')
        c.request('GET', route, headers={'Range': 'bytes=1-3'})
        result = c.getresponse()
        check(result.status == 206 and result.getheader('Content-Range') == 'bytes 1-3/5'
              and result.read() == b'bcd', 'Range download failed')
        c.close()
        logs = subprocess.run(['docker', 'logs', proxy], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              check=True, timeout=10).stdout
        check(marker.encode() not in logs and b'PATCH 200' in logs, 'Unexpected proxy log content')
        print('PASS isolated Host, origin, forwarding, 16 MiB upload, byte range and minimal logs')
    finally:
        for container in reversed(containers):
            if len(container) == 64 and all(x in '0123456789abcdef' for x in container):
                subprocess.run(['docker', 'stop', '-t', '2', container], stdout=subprocess.DEVNULL, timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('self-test', 'isolated', 'preflight', 'probe'))
    parser.add_argument('--origin', type=origin)
    parser.add_argument('--cert-dir', type=Path)
    parser.add_argument('--ca-file', type=Path)
    parser.add_argument('--config', type=Path, default=Path(__file__).resolve().parents[1] / 'deploy/nginx-atlas.conf')
    args = parser.parse_args()
    if args.mode in ('self-test', 'isolated'):
        with tempfile.TemporaryDirectory(prefix='atlas-tls-') as directory:
            folder = Path(directory)
            ca = temporary_cert(folder)
            preflight(origin('https://127.0.0.1'), folder, ca)
            try:
                preflight(origin('https://invalid.example'), folder, ca)
            except ssl.SSLCertVerificationError:
                print('PASS hostname mismatch rejected')
            else:
                raise RuntimeError('Incorrect hostname accepted')
            if args.mode == 'isolated':
                isolated(folder.resolve(), ca.resolve(), args.config.resolve())
    elif args.mode == 'probe' and args.origin:
        probe(args.origin, args.ca_file)
    elif args.mode == 'preflight' and args.origin and args.cert_dir:
        preflight(args.origin, args.cert_dir, args.ca_file)
    else:
        parser.error('Supply --origin and, for preflight, --cert-dir')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        raise SystemExit(f'TLS verification failed: {type(exc).__name__}. Check the selected mode and inputs.') from None
