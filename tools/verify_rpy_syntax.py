# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, 'lib/pythonlib2.7')
sys.path.insert(0, 'lib/windows-i686')
import re

target = 'game/Submods/MAICA_ChatSubmod/spaceroom_chat.rpy'
with open(target, 'rb') as f:
    lines = f.readlines()

''.join(lines).decode('utf-8')
full_text = ''.join(lines)
assert not re.search(r'(?<![A-Za-z0-9_])[fF][\"\']', full_text), "Found Python 3 f-strings!"
assert 'async def ' not in full_text and 'await ' not in full_text, "Found async/await!"
assert 'pathlib' not in full_text, "Found pathlib!"

checked = 0
i = 0
in_py = False
py_indent = 0
curr = []
while i < len(lines):
    line = lines[i]
    stripped = line.strip()
    if not in_py:
        m = re.match(r'^([ \t]*)(?:init(?:\s+[-0-9]+)?\s+python:|\bpython:)\s*$', line)
        if m:
            in_py = True
            py_indent = len(m.group(1)) + 4
            curr = []
    else:
        if not stripped:
            curr.append(line)
        else:
            indent = len(line) - len(line.lstrip())
            if indent >= py_indent:
                curr.append(line[py_indent:])
            else:
                compile(''.join(curr), "block_%d.py" % checked, "exec")
                checked += 1
                in_py = False
                curr = []
                continue
    i += 1
if curr:
    compile(''.join(curr), "block_%d.py" % checked, "exec")
    checked += 1

# Inline '$' statements: only single-expression/simple statements, validated one by one.
inline = 0
for line in lines:
    st = line.strip()
    if st.startswith('$ '):
        expr = st[2:].strip()
        if re.match(r'^(if|for|while|def|class|try|elif|else)\b', expr):
            continue
        try:
            compile(expr, "inline_%d.py" % inline, "exec")
            inline += 1
        except SyntaxError:
            # Multi-line or renpy-specific inline forms are not Python-only;
            # report them so they can be reviewed instead of silently passing.
            print("REVIEW inline: %s" % expr)

print("Python 2.7 blocks OK: %d, inline OK: %d" % (checked, inline))
