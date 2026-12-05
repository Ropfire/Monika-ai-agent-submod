"""Three-layer Access Control Policy & Fail-Closed PermissionGate for Home Assistant."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
import uuid

logger = logging.getLogger("monika.smarthome.acl")

DEFAULT_PROTECTED_DOMAINS = frozenset({"lock", "alarm_control_panel", "siren"})
DEFAULT_ALLOW_DOMAINS = frozenset({
    "light",
    "switch",
    "climate",
    "fan",
    "media_player",
    "scene",
    "script",
    "input_boolean",
    "input_select",
    "input_number",
    "sensor",
    "binary_sensor",
    "person",
    "weather",
    "vacuum",
    "humidifier",
    "cover",
    "sun",
    "zone",
})


class PermissionGate:
    """
    Fail-closed persistent permission gate with spoken-approval narrowing (from N.E.K.O.):
    - Corrupt/unparseable `permissions.json` -> deny by default (empty grants).
    - Spoken/text approvals can grant AT MOST `once` (single-action ephemeral token).
    - Permanent grants (`session` / `always`) require an explicit UI click via one-time `question_id`
      (409 Conflict on replay).
    """

    def __init__(self, permissions_file: Optional[Path] = None) -> None:
        self.permissions_file = Path(permissions_file) if permissions_file else None
        self._always_grants: Set[str] = set()
        self._session_grants: Set[str] = set()
        self._once_grants: Dict[str, float] = {}
        self._pending_questions: Dict[str, Tuple[str, str, float]] = {}  # qid -> (entity_id, kind, exp)
        self._load_fail_closed()

    def _load_fail_closed(self) -> None:
        if self.permissions_file is None or not self.permissions_file.is_file():
            return
        try:
            raw = json.loads(self.permissions_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("permissions.json root must be object")
            grants = raw.get("always_grants")
            if not isinstance(grants, list):
                raise ValueError("always_grants must be list")
            self._always_grants = {str(g).strip().lower() for g in grants if isinstance(g, str) and g.strip()}
        except Exception as exc:
            logger.warning("Fail-closed PermissionGate reset on corrupt file %s: %s", self.permissions_file, exc)
            self._always_grants = set()

    def _save(self) -> None:
        if self.permissions_file is None:
            return
        try:
            self.permissions_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.permissions_file.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"always_grants": sorted(self._always_grants)}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(self.permissions_file)
        except Exception as exc:
            logger.warning("Failed to persist PermissionGate: %s", exc)

    def grant_spoken_once(self, entity_id: str, *, ttl_seconds: float = 120.0, requested_scope: str = "once") -> str:
        """Spoken/chat approval is strictly narrowed to `once` regardless of requested scope."""
        del requested_scope  # enforced narrowing
        eid = entity_id.strip().lower()
        self._once_grants[eid] = time.monotonic() + max(10.0, float(ttl_seconds))
        return "once"

    def issue_question(self, entity_id: str, kind: str = "control", ttl_seconds: float = 300.0) -> str:
        qid = uuid.uuid4().hex[:12]
        self._pending_questions[qid] = (
            entity_id.strip().lower(),
            kind,
            time.monotonic() + max(30.0, float(ttl_seconds)),
        )
        if len(self._pending_questions) > 64:
            oldest = next(iter(self._pending_questions))
            if oldest != qid:
                self._pending_questions.pop(oldest, None)
        return qid

    def approve_by_click(self, question_id: str, *, scope: str = "session") -> Dict[str, Any]:
        """Consume one-time UI approval `question_id` (raises KeyError/ValueError on replay/expired)."""
        entry = self._pending_questions.pop(question_id, None)
        if entry is None:
            raise KeyError("Approval question not found or already consumed")
        eid, kind, expires = entry
        if time.monotonic() > expires:
            raise ValueError("Approval question expired")
        norm_scope = scope if scope in ("once", "session", "always") else "session"
        if norm_scope == "once":
            self._once_grants[eid] = time.monotonic() + 180.0
        elif norm_scope == "session":
            self._session_grants.add(eid)
        else:
            self._always_grants.add(eid)
            self._save()
        return {"entity_id": eid, "kind": kind, "scope": norm_scope}

    def revoke(self, entity_id: str) -> None:
        eid = entity_id.strip().lower()
        self._once_grants.pop(eid, None)
        self._session_grants.discard(eid)
        if eid in self._always_grants:
            self._always_grants.discard(eid)
            self._save()

    def has_grant(self, entity_id: str) -> bool:
        eid = entity_id.strip().lower()
        if eid in self._always_grants or eid in self._session_grants:
            return True
        exp = self._once_grants.get(eid)
        if exp is not None:
            if time.monotonic() <= exp:
                return True
            self._once_grants.pop(eid, None)
        return False

    def consume_once(self, entity_id: str) -> None:
        self._once_grants.pop(entity_id.strip().lower(), None)


class HAAccessPolicy:
    """
    Combines `monika_bridge` config > HA entity Labels > default policy & PermissionGate.
    Protected domains (`lock`, `alarm_control_panel`, `siren`) and `camera` require
    explicit authorization even when `default_policy == "allow_all"`.
    """

    def __init__(
        self,
        *,
        default_policy: str = "allow_all",
        protected_domains: Optional[Iterable[str]] = None,
        allow_cameras: bool = False,
        permission_gate: Optional[PermissionGate] = None,
    ) -> None:
        self.default_policy = "allowlist" if str(default_policy).lower() in ("allowlist", "allowlist_only") else "allow_all"
        self.protected_domains: Set[str] = {
            str(d).strip().lower() for d in (protected_domains or DEFAULT_PROTECTED_DOMAINS) if str(d).strip()
        }
        self.allow_cameras: bool = bool(allow_cameras)
        self.gate = permission_gate or PermissionGate()

        # Source 1: monika_bridge component policy
        self.bridge_installed: bool = False
        self.bridge_mode: Optional[str] = None
        self.bridge_denied: Set[str] = set()
        self.bridge_readonly: Set[str] = set()
        self.bridge_allowed: Set[str] = set()
        self.bridge_allowed_cameras: Set[str] = set()
        self.bridge_proactive_events: bool = True

        # Source 2: native HA entity registry labels (entity_id -> set[str])
        self.entity_labels: Dict[str, Set[str]] = {}

    @staticmethod
    def _domain(entity_id: str) -> str:
        clean = (entity_id or "").strip().lower()
        return clean.split(".", 1)[0] if "." in clean else ""

    def update_bridge_policy(self, payload: Optional[Dict[str, Any]]) -> None:
        if not isinstance(payload, dict):
            self.bridge_installed = False
            self.bridge_mode = None
            return
        self.bridge_installed = True
        raw_mode = str(payload.get("mode") or "allow_all").strip().lower()
        self.bridge_mode = "allowlist" if raw_mode in ("allowlist", "allow_only_selected", "allowlist_only") else "allow_all"
        self.bridge_denied = {str(x).strip().lower() for x in (payload.get("denied_entities") or []) if x}
        self.bridge_readonly = {str(x).strip().lower() for x in (payload.get("readonly_entities") or []) if x}
        self.bridge_allowed = {str(x).strip().lower() for x in (payload.get("allowed_entities") or []) if x}
        self.bridge_allowed_cameras = {str(x).strip().lower() for x in (payload.get("allowed_cameras") or []) if x}
        if "proactive_events" in payload:
            self.bridge_proactive_events = bool(payload["proactive_events"])

    def update_entity_labels(self, labels_map: Dict[str, Iterable[str]]) -> None:
        cleaned: Dict[str, Set[str]] = {}
        for eid, lbls in (labels_map or {}).items():
            clean_eid = str(eid).strip().lower()
            clean_lbls = {str(l).strip().lower() for l in (lbls or []) if str(l).strip()}
            if clean_eid and clean_lbls:
                cleaned[clean_eid] = clean_lbls
        self.entity_labels = cleaned

    def _effective_mode(self) -> str:
        return self.bridge_mode or self.default_policy

    def _labels(self, eid: str) -> Set[str]:
        return self.entity_labels.get(eid, set())

    def evaluate(self, entity_id: str) -> Dict[str, Any]:
        eid = (entity_id or "").strip().lower()
        domain = self._domain(eid)
        if not eid or not domain:
            return {"read": False, "control": False, "camera": False, "source": "invalid"}

        labels = self._labels(eid)

        # Priority 1: bridge denied > label monika_deny
        if eid in self.bridge_denied:
            return {"read": False, "control": False, "camera": False, "source": "bridge:denied"}
        if "monika_deny" in labels:
            return {"read": False, "control": False, "camera": False, "source": "label:monika_deny"}

        is_camera = domain == "camera"
        is_protected = domain in self.protected_domains

        explicitly_allowed = (
            eid in self.bridge_allowed
            or (is_camera and eid in self.bridge_allowed_cameras)
            or ("monika" in labels)
            or self.gate.has_grant(eid)
        )
        explicitly_ro = (eid in self.bridge_readonly) or ("monika_ro" in labels)

        if self._effective_mode() == "allowlist":
            if not explicitly_allowed and not explicitly_ro:
                return {"read": False, "control": False, "camera": False, "source": "allowlist:unlisted"}
            if explicitly_ro:
                src = "bridge:readonly" if eid in self.bridge_readonly else "label:monika_ro"
                return {"read": True, "control": False, "camera": False, "source": src}
            if is_camera:
                can_cam = self.allow_cameras and (
                    eid in self.bridge_allowed_cameras or eid in self.bridge_allowed or "monika" in labels or self.gate.has_grant(eid)
                )
                return {"read": True, "control": False, "camera": can_cam, "source": "allowlist:camera"}
            return {"read": True, "control": True, "camera": False, "source": "allowlist:allowed"}

        # Default `allow_all` mode
        if explicitly_ro:
            src = "bridge:readonly" if eid in self.bridge_readonly else "label:monika_ro"
            return {"read": True, "control": False, "camera": False, "source": src}

        if is_protected:
            if explicitly_allowed:
                return {"read": True, "control": True, "camera": False, "source": "protected:explicit_allow"}
            return {"read": True, "control": False, "camera": False, "source": "protected:readonly_default"}

        if is_camera:
            can_cam = bool(
                self.allow_cameras
                and (eid in self.bridge_allowed_cameras or eid in self.bridge_allowed or "monika" in labels or self.gate.has_grant(eid))
            )
            return {
                "read": True,
                "control": False,
                "camera": can_cam,
                "source": "camera:allowed" if can_cam else "camera:opt_in_required",
            }

        return {"read": True, "control": True, "camera": False, "source": "default:allow_all"}

    def can_read(self, entity_id: str) -> bool:
        return bool(self.evaluate(entity_id)["read"])

    def can_control(self, entity_id: str) -> bool:
        return bool(self.evaluate(entity_id)["control"])

    def can_snapshot_camera(self, entity_id: str) -> bool:
        return bool(self.evaluate(entity_id)["camera"])

    def explain(self, entity_id: str) -> str:
        ev = self.evaluate(entity_id)
        if not ev["read"]:
            return f"denied ({ev['source']})"
        if ev["camera"]:
            return f"read+camera ({ev['source']})"
        if ev["control"]:
            return f"read+control ({ev['source']})"
        return f"read-only ({ev['source']})"
