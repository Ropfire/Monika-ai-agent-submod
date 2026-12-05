# -*- coding: utf-8 -*-
"""Runs shipped song-resolution logic from the .rpy under real Python 2.7."""
import sys
sys.path.insert(0, 'lib/pythonlib2.7')
sys.path.append('lib/pythonlib2.7/encodings')
sys.path.insert(0, 'lib/windows-i686')
import re

source = open('game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy', 'rb').read().decode('utf-8')
match = re.search(r'(    def mas_ai_resolve_song\(.*?\):\n(?:        .*\n|\n)+)', source)
assert match, 'mas_ai_resolve_song not found'
code = '\n'.join(line[4:] for line in match.group(1).splitlines())

namespace = {'unicode': unicode}


class Songs(object):
    FP_PIANO_COVER = 'mod_assets/bgm/runereality.ogg'
    FP_JUST_MONIKA = 'bgm/m1.ogg'
    FP_YOURE_REAL = 'bgm/credits.ogg'
    FP_THIRTY_MIN_OF_SILENCE = '<silence 1800.0>'
    FP_NO_SONG = None


class Store(object):
    songs = Songs()


namespace['store'] = Store()
exec(code, namespace)
resolve = namespace['mas_ai_resolve_song']

found, song = resolve('piano')
assert found and song == Songs.FP_PIANO_COVER, 'piano'

found, song = resolve('MONIKA')
assert found and song == Songs.FP_JUST_MONIKA, 'case-insensitive monika'

found, song = resolve('your_reality')
assert found and song == Songs.FP_YOURE_REAL, 'your reality'

found, song = resolve('silence')
assert found and song == Songs.FP_THIRTY_MIN_OF_SILENCE, 'silence'

found, song = resolve('stop')
assert found is True and song is None, 'stop must be found with None song'

assert resolve('bogus') == (False, None), 'unknown track'
assert resolve('') == (False, None), 'empty track'
assert resolve(None) == (False, None), 'missing track'

found, song = resolve(u'  piano  ')
assert found and song == Songs.FP_PIANO_COVER, 'whitespace trimmed'

# Missing attribute in a damaged build must not raise.
class PartialSongs(object):
    FP_PIANO_COVER = 'x'


class PartialStore(object):
    songs = PartialSongs()


namespace['store'] = PartialStore()
assert resolve('monika') == (False, None), 'missing constant handled'

print('Client song helper OK: 9 cases')
