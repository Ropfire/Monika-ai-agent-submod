"""Attention policy and window sampling without touching a real desktop."""
from backend.perception import attention_policy as policy


def sample(process=None, title="", exe=None):
    return {"window": {"process": process, "title": title, "exe": exe or process}}


def test_classification_of_known_categories():
    assert policy.classify(sample("eldenring.exe", "ELDEN RING")) == "game"
    assert policy.classify(sample("Code.exe", "main.py")) == "work"
    assert policy.classify(sample("chrome.exe", "GitHub")) == "browser"
    assert policy.classify(sample("DDLC.exe", "Monika After Story")) == "self"
    assert policy.classify(sample("weird.exe", "Something")) == "unknown"


def test_classification_uses_exe_when_process_missing():
    assert policy.classify({"window": {"exe": r"C:\Games\Factorio\factorio.exe"}}) == "game"


def test_classification_handles_empty_snapshot():
    assert policy.classify({}) == "unknown"
    assert policy.classify({"window": None}) == "unknown"


def test_intervals_follow_policy():
    assert policy.next_interval("self") == 0
    assert policy.next_interval("game") > policy.next_interval("unknown")
    assert policy.next_interval("nonsense") == policy.POLICY["unknown"]["interval_seconds"]


def test_escalation_only_for_unknown_and_unremembered():
    assert policy.should_escalate(sample("newapp.exe")) is True
    assert policy.should_escalate(sample("newapp.exe"), known_apps=["newapp.exe"]) is False
    assert policy.should_escalate(sample("Code.exe")) is False
    assert policy.should_escalate({"window": None}) is False


def test_describe_is_human_readable():
    assert "игре" in policy.describe(sample("factorio.exe", "Factorio"))
    assert "работает" in policy.describe(sample("Code.exe", "main.py"))
    assert "браузере" in policy.describe(sample("chrome.exe", "Docs"))
    assert "собственной комнате" in policy.describe(sample("DDLC.exe", "Monika"))
    assert "неизвестная программа" not in policy.describe(sample("Code.exe", "main.py"))
