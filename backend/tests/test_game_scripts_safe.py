"""No shipped script may delete project files on startup."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GAME = ROOT / "game"


@pytest.mark.skipif(not GAME.is_dir(), reason="игровые исходники недоступны")
def test_no_script_deletes_readme():
    offenders = []
    for path in GAME.rglob("*.rpy"):
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        for number, line in enumerate(lines, 1):
            code = line.strip()
            if code.startswith("#"):
                continue
            lowered = code.lower()
            if "trydel" in lowered and "readme" in lowered:
                offenders.append("%s:%d" % (path.relative_to(ROOT), number))
    assert offenders == [], "Скрипты удаляют README при запуске: %s" % offenders
