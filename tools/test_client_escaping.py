# -*- coding: utf-8 -*-
"""Executes the shipped escape function from the .rpy file under Python 2.7."""
import sys
sys.path.insert(0, 'lib/pythonlib2.7')
sys.path.append('lib/pythonlib2.7/encodings')
sys.path.insert(0, 'lib/windows-i686')
import re

source = open('game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy', 'rb').read().decode('utf-8')
match = re.search(r'(    def mas_ai_escape_text\(text\):\n(?:        .*\n|\n)+)', source)
assert match, 'mas_ai_escape_text not found'

namespace = {'unicode': unicode}
exec(dedent_source(match.group(1)) if False else '\n'.join(
    line[4:] for line in match.group(1).splitlines()
), namespace)
escape = namespace['mas_ai_escape_text']

cases = {
    u'Привет, Егор!': u'Привет, Егор!',
    u'{bogus}': u'{{bogus}',
    u'{w=999}': u'{{w=999}',
    u'[unknown]': u'[[unknown]',
    u'{b}bold{/b}': u'{{b}bold{{/b}',
    u'': u'',
}
for raw, expected in cases.items():
    got = escape(raw)
    assert got == expected, 'escape(%r) -> %r, expected %r' % (raw, got, expected)

# Byte input must not raise.
assert escape('ascii text') == 'ascii text'
assert escape(None) == u''

print('Client escaping OK: %d cases' % len(cases))
