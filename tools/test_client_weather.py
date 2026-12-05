# -*- coding: utf-8 -*-
"""Runs shipped client helpers from the .rpy under the real Python 2.7."""
import sys
sys.path.insert(0, 'lib/pythonlib2.7')
sys.path.append('lib/pythonlib2.7/encodings')
sys.path.insert(0, 'lib/windows-i686')
import re

source = open('game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy', 'rb').read().decode('utf-8')


def extract(name):
    pattern = r'(    def %s\(.*?\):\n(?:        .*\n|\n)+)' % re.escape(name)
    match = re.search(pattern, source)
    assert match, '%s not found' % name
    return '\n'.join(line[4:] for line in match.group(1).splitlines())


class FakeWeather(object):
    def __init__(self, weather_id):
        self.weather_id = weather_id


class FakeWeatherMap(object):
    def __init__(self, mapping):
        self._mapping = mapping

    def items(self):
        return list(self._mapping.items())


class FakeMasWeather(object):
    def __init__(self, weather_map):
        self.WEATHER_MAP = weather_map


class FakeStore(object):
    def __init__(self, mapping, default):
        self.mas_weather_def = default
        self.mas_weather = FakeMasWeather(FakeWeatherMap(mapping))


# --- mas_ai_find_weather -----------------------------------------------------
namespace = {'unicode': unicode}
exec(extract('mas_ai_find_weather'), namespace)
find_weather = namespace['mas_ai_find_weather']

rain = FakeWeather('rain')
snow = FakeWeather('snow')
clear = FakeWeather('def')

store = FakeStore({'Rain': rain, u'Снег': snow, 'def': clear}, clear)
namespace['store'] = store

assert find_weather('rain') is rain, 'by map key'
assert find_weather('RAIN') is rain, 'case-insensitive'
assert find_weather('snow') is snow, 'by weather_id'
assert find_weather('clear') is clear, 'clear maps to default'
assert find_weather('def') is clear, 'def maps to default'
assert find_weather('acid') is None, 'unknown weather rejected'
assert find_weather(None) is None, 'empty name rejected'
assert find_weather(u'  rain  ') is rain, 'whitespace trimmed'

# Missing WEATHER_MAP must not raise.
class BrokenStore(object):
    mas_weather_def = clear
    class mas_weather(object):
        pass

namespace['store'] = BrokenStore()
assert find_weather('rain') is None, 'broken catalog degrades to None'

print('Client weather helper OK: 9 cases')
