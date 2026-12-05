# -*- coding: utf-8 -*-
"""Shipped client profile must send MAS numeric affection, not category ordinal."""
import json
import re
import sys

source = open(
    'game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy', 'rb'
).read().decode('utf-8')


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


match = re.search(
    r'(    def mas_ai_current_profile\(\):.*?)(?=\n    def )', source, re.S
)
require(match is not None, 'mas_ai_current_profile missing')
namespace = {'unicode': unicode}
exec(
    '\n'.join(
        line[4:] if line.startswith('    ') else line
        for line in match.group(1).splitlines()
    ),
    namespace,
)


class Store(object):
    player = u'Egor'
    mas_curr_affection = 8

    @staticmethod
    def _mas_getAffection():
        return 3370.03


namespace['store'] = Store()
name, affection = namespace['mas_ai_current_profile']()
require(name == u'Egor', (name, affection))
require(affection == 3370.03, (name, affection))


class ByteStore(object):
    player = u'Егор'.encode('utf-8')

    @staticmethod
    def _mas_getAffection():
        return 3370.03


namespace['store'] = ByteStore()
byte_name, byte_affection = namespace['mas_ai_current_profile']()
require(isinstance(byte_name, unicode), (byte_name, type(byte_name)))
require(byte_name == u'Егор', (byte_name, byte_affection))
require(byte_affection == 3370.03, (byte_name, byte_affection))
encoded = json.dumps({'player_name': byte_name}, ensure_ascii=False).encode('utf-8')
require(bool(encoded), encoded)
print('Client affection OK: numeric MAS value, not category ordinal; byte-name JSON safe')
