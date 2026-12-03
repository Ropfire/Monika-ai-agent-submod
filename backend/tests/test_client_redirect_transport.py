"""Exercise the shipped urllib2 helper with the real Python 2.7 HTTP stack."""
import os
from pathlib import Path
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


def test_python27_redirect_does_not_forward_pairing_token():
    root = Path(__file__).resolve().parents[2]
    interpreter = root / 'lib/windows-i686/python.exe'
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append((self.path, self.headers.get('Authorization')))
            if self.path == '/start':
                self.send_response(302)
                self.send_header('Location', '/destination')
            else:
                self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    script = r'''
import sys
sys.path[:0] = ['lib/pythonlib2.7', 'lib/windows-i686']
import urllib2, re
source = open('game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy', 'rb').read().decode('utf-8')
m = re.search(r'(    def mas_ai_urlopen_no_redirect\(.*?)(?=\n    def )', source, re.S)
if m is None:
    raise RuntimeError('helper missing')
scope = {'urllib2': urllib2}
exec('\n'.join(l[4:] if l.startswith('    ') else l for l in m.group(1).splitlines()), scope)
request = urllib2.Request('http://127.0.0.1:%d/start' % int(sys.argv[1]), headers={'Authorization': 'Bearer test-only-redirect-token'})
try:
    response = scope['mas_ai_urlopen_no_redirect'](request, timeout=5)
except ValueError:
    print('PASS redirect blocked')
else:
    response.close()
    raise RuntimeError('redirect followed')
'''
    try:
        result = subprocess.run(
            [str(interpreter), '-O', '-B', '-S', '-', str(server.server_port)],
            input=script.encode('ascii'), cwd=root, capture_output=True, timeout=15,
            env=dict(os.environ, PYTHONPATH='lib/pythonlib2.7;lib/windows-i686'),
        )
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert b'PASS redirect blocked' in result.stdout
        assert received == [('/start', 'Bearer test-only-redirect-token')]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
