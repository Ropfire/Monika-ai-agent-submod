"""Tests for HAAccessPolicy (3-tier rules) and fail-closed PermissionGate."""
import pytest

from backend.smarthome.acl import HAAccessPolicy, PermissionGate


def test_default_allow_all_protects_security_and_cameras():
    acl = HAAccessPolicy(default_policy="allow_all", allow_cameras=False)

    assert acl.can_read("light.bedroom") and acl.can_control("light.bedroom")
    assert acl.can_read("climate.living_room") and acl.can_control("climate.living_room")

    # Protected domains stay read-only by default
    assert acl.can_read("lock.front_door") is True
    assert acl.can_control("lock.front_door") is False
    assert acl.can_control("alarm_control_panel.home") is False
    assert acl.can_control("siren.hall") is False

    # Cameras blocked until opt-in + explicit allow
    assert acl.can_snapshot_camera("camera.hall") is False


def test_precedence_bridge_labels_and_allowlist():
    acl = HAAccessPolicy(default_policy="allow_all", allow_cameras=True)
    acl.update_entity_labels({
        "switch.pc": ["monika_deny"],
        "light.hall": ["monika_ro"],
        "lock.front_door": ["monika"],
        "camera.balcony": ["monika"],
    })
    assert acl.can_read("switch.pc") is False
    assert acl.can_read("light.hall") is True and acl.can_control("light.hall") is False
    assert acl.can_control("lock.front_door") is True
    assert acl.can_snapshot_camera("camera.balcony") is True

    # Bridge overrides to allowlist & denies even labeled camera
    acl.update_bridge_policy({
        "mode": "allowlist",
        "denied_entities": ["camera.balcony"],
        "readonly_entities": ["sensor.temp"],
        "allowed_entities": ["light.desk"],
    })
    assert acl.can_read("camera.balcony") is False
    assert acl.can_read("light.kitchen") is False
    assert acl.can_read("sensor.temp") is True and acl.can_control("sensor.temp") is False
    assert acl.can_control("light.desk") is True


def test_permission_gate_fail_closed_narrowing_and_single_use_question(tmp_path):
    perm_file = tmp_path / "perms.json"
    perm_file.write_text("{CORRUPT JSON", encoding="utf-8")

    gate = PermissionGate(permissions_file=perm_file)
    assert gate.has_grant("lock.front_door") is False

    # Spoken approval narrows always -> once and is consumed once
    scope = gate.grant_spoken_once("lock.front_door", requested_scope="always")
    assert scope == "once"
    assert gate.has_grant("lock.front_door") is True
    gate.consume_once("lock.front_door")
    assert gate.has_grant("lock.front_door") is False

    # Click-only approval supports one-time question_id; replay raises KeyError
    qid = gate.issue_question("camera.porch", kind="camera")
    res = gate.approve_by_click(qid, scope="always")
    assert res["scope"] == "always"
    assert gate.has_grant("camera.porch") is True

    with pytest.raises(KeyError):
        gate.approve_by_click(qid, scope="always")

    # Reloaded gate preserves always_grants
    gate2 = PermissionGate(permissions_file=perm_file)
    assert gate2.has_grant("camera.porch") is True
