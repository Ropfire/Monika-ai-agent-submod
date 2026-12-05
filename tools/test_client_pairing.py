# -*- coding: utf-8 -*-
import sys
sys.path[:0] = ['lib/pythonlib2.7', 'lib/windows-i686']
import os
import re
import tempfile

source = open('game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy', 'rb').read().decode('utf-8')
match = re.search(r'(    def mas_ai_telemetry_authorization\(\):.*?)(?=\n    def )', source, re.S)
if match is None:
    raise AssertionError('pairing loader missing')
ns = {}
exec('\n'.join(line[4:] if line.startswith('    ') else line for line in match.group(1).splitlines()), ns)
old = dict((key, os.environ.get(key)) for key in ('MONIKA_TELEMETRY_TOKEN', 'MONIKA_TELEMETRY_TOKEN_FILE'))
try:
    for key in old:
        os.environ.pop(key, None)
    if ns['mas_ai_telemetry_authorization']() is not None:
        raise AssertionError('unpaired must fail closed')
    os.environ['MONIKA_TELEMETRY_TOKEN'] = 'short'
    if ns['mas_ai_telemetry_authorization']() is not None:
        raise AssertionError('short credential accepted')
    token = 'test-only-012345678901234567890123456789'
    os.environ['MONIKA_TELEMETRY_TOKEN'] = token
    if ns['mas_ai_telemetry_authorization']() != 'Bearer ' + token:
        raise AssertionError('valid credential not used')
    os.environ['MONIKA_TELEMETRY_TOKEN'] = token + '\nInjected: yes'
    if ns['mas_ai_telemetry_authorization']() is not None:
        raise AssertionError('header injection accepted')
    os.environ.pop('MONIKA_TELEMETRY_TOKEN', None)
    descriptor, token_path = tempfile.mkstemp(prefix='monika-pairing-test-')
    os.close(descriptor)
    try:
        os.environ['MONIKA_TELEMETRY_TOKEN_FILE'] = token_path
        with open(token_path, 'wb') as handle:
            handle.write(token + '\n')
        if ns['mas_ai_telemetry_authorization']() != 'Bearer ' + token:
            raise AssertionError('token file newline handling failed')
        with open(token_path, 'wb') as handle:
            handle.write('x' * 4097)
        if ns['mas_ai_telemetry_authorization']() is not None:
            raise AssertionError('oversized token file accepted')
        os.environ['MONIKA_TELEMETRY_TOKEN'] = token
        if ns['mas_ai_telemetry_authorization']() != 'Bearer ' + token:
            raise AssertionError('environment precedence ignored')
        os.environ.pop('MONIKA_TELEMETRY_TOKEN', None)
        os.remove(token_path)
        if ns['mas_ai_telemetry_authorization']() is not None:
            raise AssertionError('missing token file accepted')
    finally:
        if os.path.exists(token_path):
            os.remove(token_path)
finally:
    for key, value in old.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
guard = re.search(r'(    def mas_ai_telemetry_endpoint_allowed\(.*?)(?=\n    def )', source, re.S)
if guard is None:
    raise AssertionError('telemetry endpoint guard missing')
exec('\n'.join(l[4:] if l.startswith('    ') else l for l in guard.group(1).splitlines()), ns)
previous_lan = os.environ.pop('MONIKA_TELEMETRY_ALLOW_LAN_HTTP', None)
try:
    for url, allowed in [
        ('https://backend.example', True), ('http://127.0.0.1:23333', True),
        ('http://192.168.0.40:23334', False), ('http://example.com', False),
        ('https://user:password@backend.example', False), ('https://backend.example?q=x', False),
        ('https://backend.example#fragment', False), ('file:///tmp/file', False),
    ]:
        if ns['mas_ai_telemetry_endpoint_allowed'](url) != allowed:
            raise AssertionError('endpoint policy mismatch: ' + url)
    os.environ['MONIKA_TELEMETRY_ALLOW_LAN_HTTP'] = '1'
    if not ns['mas_ai_telemetry_endpoint_allowed']('http://192.168.0.40:23334'):
        raise AssertionError('explicit LAN transport opt-in ignored')
    if ns['mas_ai_telemetry_endpoint_allowed']('http://example.com'):
        raise AssertionError('public HTTP allowed')
finally:
    if previous_lan is None:
        os.environ.pop('MONIKA_TELEMETRY_ALLOW_LAN_HTTP', None)
    else:
        os.environ['MONIKA_TELEMETRY_ALLOW_LAN_HTTP'] = previous_lan
resolver = re.search(r'(    def mas_ai_backend_base_url\(\):.*?)(?=\n    def )', source, re.S)
if resolver is None:
    raise AssertionError('backend address resolver missing')
ns['persistent'] = type('P', (), {'_mas_ai_backend_url': 'http://192.168.0.40:23334'})()
exec('\n'.join(l[4:] if l.startswith('    ') else l for l in resolver.group(1).splitlines()), ns)
previous_url = os.environ.get('MONIKA_BACKEND_URL')
try:
    os.environ['MONIKA_BACKEND_URL'] = 'http://127.0.0.1:23336'
    if ns['mas_ai_backend_base_url']() != 'http://127.0.0.1:23336':
        raise AssertionError('tunnel override ignored')
    if ns['persistent']._mas_ai_backend_url != 'http://192.168.0.40:23334':
        raise AssertionError('persistent changed')
finally:
    if previous_url is None:
        os.environ.pop('MONIKA_BACKEND_URL', None)
    else:
        os.environ['MONIKA_BACKEND_URL'] = previous_url
import json
import time
import random

for worker_name, args in [('_mas_ai_get_proactive_thought_worker', ()), ('_mas_ai_post_chat_worker', (u'Привет', 'test-turn'))]:
    worker = re.search(r'(    def ' + worker_name + r'\(.*?)(?=\n    def )', source, re.S)
    if worker is None:
        raise AssertionError('dialogue worker missing')
    for paired in (False, True):
        sent = []
        snapshots = []
        class Response(object):
            status_code = 200
            def json(self):
                return {'response': u'Ответ'}
            def close(self):
                pass
        class Requests(object):
            def post(self, url, data, headers, timeout, allow_redirects=True):
                if allow_redirects:
                    raise AssertionError('redirects enabled')
                sent.append((json.loads(data), headers))
                return Response()
        def snapshot():
            snapshots.append(True)
            return {'window': {'title': 'editor'}}
        scope = {
            'persistent': type('P', (), {'_mas_ai_backend_url': 'http://127.0.0.1:23333'})(),
            'requests': Requests(), 'urllib2': None, 'json': json, 'time': time, 'random': random,
            'mas_ai_backend_base_url': lambda: 'http://127.0.0.1:23333',
            'mas_ai_current_profile': lambda: (u'Егор', 3370.03),
            'mas_ai_get_local_window_snapshot': snapshot,
            'mas_ai_telemetry_authorization': lambda: ('Bearer ' + token) if paired else None,
            'mas_ai_telemetry_endpoint_allowed': ns['mas_ai_telemetry_endpoint_allowed'],
        }
        exec('\n'.join(line[4:] if line.startswith('    ') else line for line in worker.group(1).splitlines()), scope)
        scope[worker_name](*args)
        if len(sent) != 1:
            raise AssertionError('dialogue not delivered')
        payload, headers = sent[0]
        if bool(snapshots) != paired:
            raise AssertionError('unpaired snapshot collected')
        if bool(payload.get('context', {}).get('client_telemetry')) != paired:
            raise AssertionError('wrong telemetry attachment')
        if headers.get('Authorization') != (('Bearer ' + token) if paired else None):
            raise AssertionError('wrong pairing header')
print('Client pairing OK: loader and both dialogue workers')
