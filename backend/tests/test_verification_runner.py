"""Verification must not force pytest into a shared, stale temp directory."""
from tools import verify_all


class _Interpreter(object):
    def __init__(self, available):
        self.available = available

    def is_file(self):
        return self.available

    def __str__(self):
        return "interpreter"


def test_backend_and_client_checks_are_registered_deterministically(monkeypatch):
    calls = []
    monkeypatch.setattr(verify_all.sys, "argv", ["verify_all.py"])
    monkeypatch.setattr(verify_all, "PY3", _Interpreter(True))
    monkeypatch.setattr(verify_all, "PY27", _Interpreter(True))
    monkeypatch.setattr(verify_all, "run", lambda label, command, env_extra=None: calls.append((label, command)) or True)
    assert verify_all.main() == 0
    backend = next(command for label, command in calls if label == "Backend tests")
    assert not any(arg == "--basetemp" or arg.startswith("--basetemp=") for arg in backend)
    client_labels = {label for label, _ in calls if label.startswith("Client ")}
    assert client_labels == {
        "Client escaping",
        "Client weather helper",
        "Client music helper",
        "Client expressions",
        "Client telemetry",
        "Client affection",
        "Client pairing",
    }
