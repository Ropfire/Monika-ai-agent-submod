# -*- coding: utf-8 -*-
"""Exercise the actual MAICA selector and Spaceroom speaker under Python 2.7."""
import sys
sys.path.insert(0, 'lib/pythonlib2.7')
sys.path.insert(0, 'lib/windows-i686')
sys.path.insert(0, 'game/python-packages')
import re
import types

# Only infrastructure is stubbed; the shipped selector runs unchanged.
bot = types.ModuleType('bot_interface')
bot.PY2, bot.PY3 = True, False
bot.Queue = None
class Logger(object):
    def warning(self, *args):
        pass
bot.logger = Logger()
sys.modules['bot_interface'] = bot
import emotion_analyze_v2
import json_exporter
selector = emotion_analyze_v2.EmoSelector(
    json_exporter.emotion_selector, json_exporter.emotion_power_storage,
    json_exporter.emotion_sentiment, eoc=json_exporter.emotion_eoc)
selector.emote_translate = json_exporter.emotion_etz
pairs = selector.analyze(u'[e:1eua] Привет! [e:1hua] Ха-ха! [e:1ekc] Мне грустно.')
assert [p[0] for p in pairs] == ['1eua', '1hua', '1ekc'], pairs
assert all('[e:' not in p[1] for p in pairs)
assert selector.analyze(u'[happy] Привет!')
assert selector.analyze(u'[e:9invalid] Привет!')

source = open('game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy', 'rb').read().decode('utf-8')
match = re.search(r'(    def mas_ai_speak_segments\(.*?)(?=\n    def )', source, re.S)
assert match
calls = []
class Renpy(object):
    def show(self, image):
        calls.append(('show', image))
    def say(self, who, text):
        calls.append(('say', text))
namespace = {'renpy': Renpy(), 'm': object(),
             'mas_ai_prepare_for_renpy': lambda text: text,
             'mas_ai_split_message_chunks': lambda text, max_len: [text]}
exec('\n'.join(line[4:] for line in match.group(1).splitlines()), namespace)
namespace['mas_ai_speak_segments']([{'expression': code, 'text': text} for code, text in pairs])
assert [v for kind, v in calls if kind == 'show'] == ['monika 1eua', 'monika 1hua', 'monika 1ekc'], calls
assert [kind for kind, v in calls] == ['show', 'say'] * 3
print('Client expressions OK: exact codes, legacy tags, sequential show/say')
