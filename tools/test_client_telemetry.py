# -*- coding: utf-8 -*-
"""Run the shipped client snapshot helper under Ren'Py Python 2.7."""
import sys
sys.path.insert(0, 'lib/pythonlib2.7')
sys.path.insert(0, 'lib/windows-i686')
import ctypes
import re

source = open('game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy', 'rb').read().decode('utf-8')
match = re.search(r'(    def mas_ai_get_local_window_snapshot\(\):.*?)(?=\n    mas_ai_last_mouse_pos)', source, re.S)
def require(condition, detail):
    if not condition:
        raise AssertionError(detail)

require(match is not None, 'snapshot helper missing')
namespace = {}
exec('\n'.join(line[4:] if line.startswith('    ') else line for line in match.group(1).splitlines()), namespace)

heartbeat_match = re.search(r'(    def _mas_ai_send_client_telemetry_worker.*?(?=\n    def _mas_ai_get_proactive_thought_worker))', source, re.S)
require(heartbeat_match is not None, 'telemetry heartbeat worker missing')
requests_calls = []
class Response(object):
    status_code = 200
    def close(self):
        requests_calls.append('closed')

class FakeRequests(object):
    def post(self, url, data, headers, timeout, allow_redirects=True):
        require(allow_redirects is False, 'redirects enabled')
        requests_calls.append((url, data, headers, timeout))
        return Response()

class Log(object):
    def debug(self, *args):
        pass

class Store(object):
    mas_submod_utils = type('Utils', (), {'submod_log': Log()})()
namespace['requests'] = FakeRequests()
namespace['urllib2'] = None
namespace['json'] = __import__('json')
namespace['persistent'] = type('Persistent', (), {'_mas_ai_backend_url': 'http://192.168.0.40:23334'})()
namespace['store'] = Store()
heartbeat_namespace = dict(namespace)
heartbeat_namespace['mas_ai_backend_base_url'] = lambda: 'http://127.0.0.1:23333'
heartbeat_namespace['mas_ai_telemetry_endpoint_allowed'] = lambda url: True
heartbeat_namespace['mas_ai_telemetry_authorization'] = lambda: 'Bearer test-only-012345678901234567890123456789'
heartbeat_namespace['mas_ai_get_local_window_snapshot'] = lambda: {
    'window': {'title': u'Editor', 'process': 'code.exe'},
    'system': {'memory_used_percent': 63},
}
exec('\n'.join(line[4:] if line.startswith('    ') else line for line in heartbeat_match.group(1).splitlines()), heartbeat_namespace)


class Api(object):
    def __init__(self, callback):
        self.callback = callback
    def __call__(self, *args):
        return self.callback(*args)

closed = []
class User32(object):
    GetForegroundWindow = Api(lambda: 123)
    GetWindowTextLengthW = Api(lambda hwnd: 6)
    @staticmethod
    def GetWindowTextW(hwnd, buf, size):
        buf.value = u'Editor'
        return 6
    @staticmethod
    def GetWindowThreadProcessId(hwnd, pid):
        pid._obj.value = 456
        return 1

class Kernel32(object):
    OpenProcess = Api(lambda access, inherit, pid: 789)
    @staticmethod
    def QueryFullProcessImageNameW(handle, flags, buf, size):
        buf.value = u'C:\\Windows\\notepad.exe'
        return 1
    CloseHandle = Api(lambda handle: closed.append(handle) or 1)
    @staticmethod
    def GlobalMemoryStatusEx(status):
        status._obj.dwMemoryLoad = 63
        return 1
    ticks = 0
    @staticmethod
    def GetSystemTimes(idle, kernel, user):
        Kernel32.ticks += 1
        idle._obj.value = 20 * Kernel32.ticks
        kernel._obj.value = 60 * Kernel32.ticks
        user._obj.value = 40 * Kernel32.ticks
        return 1

class Libraries(object):
    user32 = User32()
    kernel32 = Kernel32()

original = ctypes.windll
try:
    ctypes.windll = Libraries()
    snapshot = namespace['mas_ai_get_local_window_snapshot']()
    require(snapshot['window'].get('process') == 'notepad.exe', snapshot)
    require(snapshot['window']['title'] == u'Editor', snapshot)
    require(snapshot['window']['pid'] == 456, snapshot)
    require(closed == [789], closed)
    require(snapshot.get('system', {}).get('memory_used_percent') == 63, snapshot)
    require(snapshot.get('system', {}).get('cpu_percent') is None, snapshot)
    second = namespace['mas_ai_get_local_window_snapshot']()
    require(second.get('system', {}).get('cpu_percent') == 80.0, second)
    ctypes.windll.kernel32.OpenProcess = Api(lambda *args: 0)
    denied = namespace['mas_ai_get_local_window_snapshot']()
    require(denied['window']['title'] == u'Editor', denied)
    require(denied['window'].get('process') is None, denied)

    closed[:] = []
    ctypes.windll.kernel32.OpenProcess = Api(lambda *args: 789)
    ctypes.windll.kernel32.QueryFullProcessImageNameW = Api(lambda *args: 0)
    failed_query = namespace['mas_ai_get_local_window_snapshot']()
    require(failed_query['window'].get('process') is None, failed_query)
    require(closed == [789], closed)

    ctypes.windll.kernel32.GetSystemTimes = Api(lambda *args: 0)
    no_cpu = namespace['mas_ai_get_local_window_snapshot']()
    require(no_cpu.get('system', {}).get('cpu_percent') is None, no_cpu)

    original_user32 = ctypes.windll.user32
    ctypes.windll = Libraries()
    ctypes.windll.user32.GetForegroundWindow = Api(lambda: 0)
    require(namespace['mas_ai_get_local_window_snapshot']() is None, 'foreground missing')
    ctypes.windll.user32 = original_user32
finally:
    ctypes.windll = original

require(heartbeat_namespace['_mas_ai_send_client_telemetry_worker']() is True, requests_calls)
require(len(requests_calls) == 2 and requests_calls[1] == 'closed', requests_calls)
require('/api/perception/client-heartbeat' in requests_calls[0][0], requests_calls)
require(u'Editor' in requests_calls[0][1], requests_calls)
require(requests_calls[0][3] == 5.0, requests_calls)
print('Client telemetry OK: process name, title, PID, handle cleanup, access denied')
