"""Pytest configuration for Windows ACL-safe temporary directories and isolated action log."""
import os
import sys

import pytest

if sys.platform.startswith("win"):
    _orig_mkdir = os.mkdir

    def _acl_safe_mkdir(path, mode=0o777, *args, **kwargs):
        # Python 3.12 tempfile/pytest pass mode=0o700, which strips inherited
        # ACLs on Windows and causes PermissionError [WinError 5] in sandboxes.
        return _orig_mkdir(path, 0o777, *args, **kwargs)

    os.mkdir = _acl_safe_mkdir


@pytest.fixture(autouse=True)
def _isolate_action_log(tmp_path, monkeypatch):
    """Prevent tests from writing entries into the live backend/data/actions.log."""
    from backend.security.action_log import reset_action_logger

    target = tmp_path / "actions.log"
    monkeypatch.setenv("MONIKA_ACTION_LOG_PATH", str(target))
    reset_action_logger(target)
    yield
    reset_action_logger(None)
