"""One-command verification for the whole project.

Runs backend tests, Python 2.7 syntax checks, client helper checks and, with
--with-lint, a full Ren'Py lint. Exits non-zero if any step fails.
"""
import argparse
import subprocess
import sys
from pathlib import Path

# Консоль Windows часто в cp1251: без этого печать кириллицы падает.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
PY3 = ROOT / "backend" / ".venv" / "Scripts" / "python.exe"
PY27 = ROOT / "lib" / "windows-i686" / "python.exe"
PY27_LIBS = "lib/pythonlib2.7;lib/windows-i686"


def run(label, command, env_extra=None, timeout=600):
    print("\n=== %s ===" % label)
    env = None
    if env_extra:
        import os
        env = dict(os.environ)
        env.update(env_extra)
    completed = subprocess.run(
        command, cwd=str(ROOT), env=env, capture_output=True, timeout=timeout
    )
    output = (completed.stdout + completed.stderr).decode("utf-8", "replace")
    tail = output.strip().splitlines()[-8:]
    for line in tail:
        print("  " + line)
    ok = completed.returncode == 0
    print("  -> %s" % ("OK" if ok else "FAILED (exit %d)" % completed.returncode))
    return ok


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-lint", action="store_true", help="run Ren'Py lint too")
    args = parser.parse_args()

    checks = []

    if PY3.is_file():
        checks.append(("Backend tests", [str(PY3), "-m", "pytest", "backend/tests", "-q",
                                         "-p", "no:cacheprovider"],
                       {"PYTHONDONTWRITEBYTECODE": "1"}))
    else:
        checks.append(("Backend interpreter", [sys.executable, "-c", "raise SystemExit(1)"], None))

    if PY27.is_file():
        checks.append(("Ren'Py 2.7 syntax", [str(PY27), "-O", "-S", "tools/verify_rpy_syntax.py"], None))
        for script, label in (
            ("tools/test_client_escaping.py", "Client escaping"),
            ("tools/test_client_weather.py", "Client weather helper"),
            ("tools/test_client_music.py", "Client music helper"),
            ("tools/test_client_expressions.py", "Client expressions"),
            ("tools/test_client_telemetry.py", "Client telemetry"),
            ("tools/test_client_affection.py", "Client affection"),
            ("tools/test_client_pairing.py", "Client pairing"),
        ):
            if (ROOT / script).is_file():
                checks.append((label, [str(PY27), "-O", script], {"PYTHONPATH": PY27_LIBS}))
    else:
        checks.append(("Ren'Py interpreter", [sys.executable, "-c", "raise SystemExit(1)"], None))

    if args.with_lint and PY27.is_file():
        checks.append(("Ren'Py lint", [str(PY27), "-O", "DDLC.py", ".", "lint"],
                       {"SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy"}))

    results = []
    for label, command, env_extra in checks:
        try:
            results.append((label, run(label, command, env_extra)))
        except subprocess.TimeoutExpired:
            print("\n=== %s ===\n  -> TIMEOUT" % label)
            results.append((label, False))

    failed = [label for label, ok in results if not ok]
    print("\n=== SUMMARY ===")
    for label, ok in results:
        print("  %-24s %s" % (label, "OK" if ok else "FAILED"))
    print("  %d/%d passed" % (len(results) - len(failed), len(results)))
    if failed:
        print("  failing: %s" % ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
