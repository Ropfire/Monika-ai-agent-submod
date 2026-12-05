"""Async Home Assistant REST + WebSocket client with ACL, KV-cache-safe prompt & camera Vision."""
from __future__ import annotations

import asyncio
import base64
from collections import deque
import contextlib
import json
import logging
from pathlib import Path
import time
from typing import Any, Callable, Deque, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from backend.smarthome.acl import HAAccessPolicy, PermissionGate
from backend.smarthome.delivery import AsyncOutbox, CapabilityGateway, ProactiveDeliveryManager
from backend.smarthome.events import HAEventRouter, is_hardware_sensor

logger = logging.getLogger("monika.smarthome")

_VOLATILE_PROMPT_DOMAINS = frozenset({"sun", "sensor", "binary_sensor"})
_PROMPT_NOISE_HINTS = ("power", "voltage", "current", "energy", "rssi", "linkquality", "uptime", "battery")
_CONTROL_SERVICE_MAP = {
    "turn_on": "turn_on",
    "turn_off": "turn_off",
    "toggle": "toggle",
    "set_temperature": "set_temperature",
    "media_play_pause": "media_play_pause",
    "media_pause": "media_pause",
    "media_play": "media_play",
    "media_next_track": "media_next_track",
    "volume_set": "volume_set",
    "volume_mute": "volume_mute",
    "play_media": "play_media",
    "tts_say": "play_media",
    "open_cover": "open_cover",
    "close_cover": "close_cover",
}


class SmartHomeError(Exception):
    pass


class SmartHomeAccessDenied(SmartHomeError):
    pass


def validate_ha_url(raw_url: str) -> str:
    clean = (raw_url or "").strip().rstrip("/")
    parsed = urlsplit(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL Home Assistant должен начинаться с http:// или https://")
    return clean


class HomeAssistantService:
    """
    Integrates Monika AI Agent with Home Assistant 2026.x:
    - Direct LAN REST (`httpx.AsyncClient(trust_env=False)`) + persistent `/api/websocket`.
    - 3-tier `HAAccessPolicy` (monika_bridge > HA Labels > allow_all + protected guard).
    - KV-cache-stable `prompt_block()` and opt-in RAM-only `analyze_camera_snapshot()`.
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        ha_url: str = "http://192.168.0.40:8123",
        ha_token: str = "",
        default_policy: str = "allow_all",
        protected_domains: Optional[List[str]] = None,
        allow_cameras: bool = False,
        ws_enabled: bool = True,
        proactive_events_enabled: bool = True,
        proactive_cooldown_seconds: int = 1800,
        timeout_seconds: float = 10.0,
        state_file: Optional[str] = "backend/data/smarthome_state.json",
        permissions_file: Optional[str] = "backend/data/smarthome_permissions.json",
        vision_analyzer: Optional[Any] = None,
        voice_service: Optional[Any] = None,
        perception_provider: Optional[Callable[[], Any]] = None,
        telegram_provider: Optional[Callable[[], Any]] = None,
        agent_provider: Optional[Callable[[], Any]] = None,
        http_client_factory: Optional[Callable[..., httpx.AsyncClient]] = None,
        ws_connector: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.enabled: bool = bool(enabled)
        self.ha_url: str = (ha_url or "http://192.168.0.40:8123").strip().rstrip("/")
        self._ha_token: str = (ha_token or "").strip()
        self.ws_enabled: bool = bool(ws_enabled)
        self.timeout_seconds: float = max(2.0, float(timeout_seconds))
        self._state_file: Optional[Path] = Path(state_file) if state_file else None
        self.vision_analyzer = vision_analyzer
        self._http_client_factory = http_client_factory
        self._ws_connector = ws_connector

        self.permission_gate = PermissionGate(permissions_file=Path(permissions_file) if permissions_file else None)
        self.acl = HAAccessPolicy(
            default_policy=default_policy,
            protected_domains=protected_domains,
            allow_cameras=allow_cameras,
            permission_gate=self.permission_gate,
        )
        self.delivery = ProactiveDeliveryManager(voice_service=voice_service)
        self.event_router = HAEventRouter(
            acl=self.acl,
            delivery=self.delivery,
            perception_provider=perception_provider,
            telegram_provider=telegram_provider,
            agent_provider=agent_provider,
            enabled=proactive_events_enabled,
            cooldown_seconds=proactive_cooldown_seconds,
        )
        self.gateway = CapabilityGateway()
        self.outbox = AsyncOutbox()

        self._states: Dict[str, Dict[str, Any]] = {}
        self._recent_actions: Deque[Dict[str, Any]] = deque(maxlen=20)
        self._ws_task: Optional[asyncio.Task] = None
        self.ws_connected: bool = False
        self.rest_connected: bool = False
        self.last_error: Optional[str] = None
        self.last_sync_at: Optional[str] = None
        self._ws_msg_id: int = 1
        self._load_runtime_state()
        self._register_gateway_capabilities()

    def _load_runtime_state(self) -> None:
        if self._state_file is None or not self._state_file.is_file():
            return
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if isinstance(data.get("ha_url"), str) and data["ha_url"].strip():
                self.ha_url = validate_ha_url(data["ha_url"])
            if isinstance(data.get("enabled"), bool):
                self.enabled = data["enabled"]
            if isinstance(data.get("allow_cameras"), bool):
                self.acl.allow_cameras = data["allow_cameras"]
            if isinstance(data.get("proactive_events_enabled"), bool):
                self.event_router.enabled = data["proactive_events_enabled"]
            if isinstance(data.get("ha_token"), str) and data["ha_token"].strip() and not self._ha_token:
                self._ha_token = data["ha_token"].strip()
        except Exception as exc:
            logger.warning("Failed to load smarthome state %s: %s", self._state_file, exc)

    def _persist_runtime_state(self, *, save_token: bool = False) -> None:
        if self._state_file is None:
            return
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            existing: Dict[str, Any] = {}
            if self._state_file.is_file():
                try:
                    existing = json.loads(self._state_file.read_text(encoding="utf-8")) or {}
                except Exception:
                    existing = {}
            payload = {
                "enabled": self.enabled,
                "ha_url": self.ha_url,
                "allow_cameras": self.acl.allow_cameras,
                "proactive_events_enabled": self.event_router.enabled,
            }
            if save_token and self._ha_token:
                payload["ha_token"] = self._ha_token
            elif isinstance(existing.get("ha_token"), str) and existing["ha_token"]:
                payload["ha_token"] = existing["ha_token"]
            tmp = self._state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._state_file)
        except Exception as exc:
            logger.warning("Failed to persist smarthome state: %s", exc)

    def _register_gateway_capabilities(self) -> None:
        self.gateway.register(
            "ha_sync",
            "Принудительно синхронизировать состояния, метки и политику monika_bridge с Home Assistant",
            {"type": "object", "properties": {}},
            lambda _args: self.sync_all(),
        )

    def _build_client(self) -> httpx.AsyncClient:
        if self._http_client_factory is not None:
            return self._http_client_factory(timeout=self.timeout_seconds)
        return httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_seconds), trust_env=False)

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._ha_token:
            headers["Authorization"] = f"Bearer {self._ha_token}"
        return headers

    def is_configured(self) -> bool:
        return bool(self.enabled and self.ha_url and self._ha_token)

    async def start(self) -> None:
        if not self.is_configured():
            return
        await self.sync_all()
        if self.ws_enabled and (self._ws_task is None or self._ws_task.done()):
            self._ws_task = asyncio.create_task(self._ws_loop())

    async def stop(self) -> None:
        task, self._ws_task = self._ws_task, None
        self.ws_connected = False
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def update_runtime_config(
        self,
        *,
        enabled: Optional[bool] = None,
        ha_url: Optional[str] = None,
        ha_token: Optional[str] = None,
        allow_cameras: Optional[bool] = None,
        proactive_events_enabled: Optional[bool] = None,
        reconnect: bool = True,
    ) -> Dict[str, Any]:
        if ha_url is not None and str(ha_url).strip():
            self.ha_url = validate_ha_url(str(ha_url))
        save_token = False
        if ha_token is not None and str(ha_token).strip():
            self._ha_token = str(ha_token).strip()
            save_token = True
        if enabled is not None:
            self.enabled = bool(enabled)
        if allow_cameras is not None:
            self.acl.allow_cameras = bool(allow_cameras)
        if proactive_events_enabled is not None:
            self.event_router.enabled = bool(proactive_events_enabled)

        self._persist_runtime_state(save_token=save_token)
        if reconnect:
            await self.stop()
            if self.is_configured():
                await self.start()
        return self.status()

    # --- Sync & REST ---------------------------------------------------

    async def sync_bridge_policy(self, client: Optional[httpx.AsyncClient] = None) -> bool:
        if not self.is_configured():
            return False
        own_client = client is None
        c = client or self._build_client()
        try:
            resp = await c.get(f"{self.ha_url}/api/monika_bridge/policy", headers=self._headers())
            if resp.status_code == 200:
                self.acl.update_bridge_policy(resp.json())
                return True
            if resp.status_code == 404:
                self.acl.update_bridge_policy(None)
                return False
        except Exception as exc:
            logger.debug("monika_bridge policy sync skipped: %s", exc)
        finally:
            if own_client:
                await c.aclose()
        return False

    async def sync_states(self, client: Optional[httpx.AsyncClient] = None) -> int:
        if not self.is_configured():
            return 0
        own_client = client is None
        c = client or self._build_client()
        try:
            resp = await c.get(f"{self.ha_url}/api/states", headers=self._headers())
            resp.raise_for_status()
            rows = resp.json()
            if isinstance(rows, list):
                new_map: Dict[str, Dict[str, Any]] = {}
                for row in rows:
                    if isinstance(row, dict) and row.get("entity_id"):
                        new_map[str(row["entity_id"]).lower()] = row
                self._states = new_map
                self.rest_connected = True
                self.last_error = None
                self.last_sync_at = time.strftime("%Y-%m-%dT%H:%M:%S")
                return len(new_map)
        except Exception as exc:
            self.rest_connected = False
            self.last_error = str(exc)[:180]
            logger.warning("Home Assistant state sync failed: %s", self.last_error)
        finally:
            if own_client:
                await c.aclose()
        return 0

    async def sync_all(self) -> Dict[str, Any]:
        if not self.is_configured():
            return {"synced": False, "reason": "not_configured"}
        async with self._build_client() as client:
            await self.sync_bridge_policy(client=client)
            count = await self.sync_states(client=client)
        return {"synced": self.rest_connected, "entities": count, "bridge_installed": self.acl.bridge_installed}

    async def push_monika_status(self, *, mood: str, activity: str, online: bool = True) -> bool:
        if not self.is_configured() or not self.acl.bridge_installed:
            return False
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    f"{self.ha_url}/api/monika_bridge/status",
                    headers=self._headers(),
                    json={"status": "online" if online else "offline", "mood": mood, "activity": activity[:140]},
                )
                return resp.status_code == 200
        except Exception:
            return False

    # --- Query & Control API -------------------------------------------

    def list_devices(
        self,
        *,
        domain: Optional[str] = None,
        area: Optional[str] = None,
        include_denied: bool = False,
    ) -> List[Dict[str, Any]]:
        dom_filter = (domain or "").strip().lower()
        area_filter = (area or "").strip().lower()
        results: List[Dict[str, Any]] = []
        for eid, st in sorted(self._states.items()):
            ev = self.acl.evaluate(eid)
            if not include_denied and not ev["read"]:
                continue
            cur_dom = eid.split(".", 1)[0] if "." in eid else ""
            if dom_filter and cur_dom != dom_filter:
                continue
            attrs = st.get("attributes") or {}
            friendly = str(attrs.get("friendly_name") or eid)
            if area_filter and area_filter not in friendly.lower() and area_filter not in eid:
                continue
            results.append({
                "entity_id": eid,
                "domain": cur_dom,
                "name": friendly,
                "state": st.get("state"),
                "unit": attrs.get("unit_of_measurement"),
                "controllable": ev["control"],
                "camera_allowed": ev["camera"],
                "access": self.acl.explain(eid),
            })
        return results

    async def get_state(self, entity_id: str) -> Dict[str, Any]:
        eid = (entity_id or "").strip().lower()
        if not self.acl.can_read(eid):
            raise SmartHomeAccessDenied(f"Доступ к сущности '{eid}' запрещён политикой HA")
        if eid in self._states and self.rest_connected:
            return self._states[eid]
        if not self.is_configured():
            raise SmartHomeError("Home Assistant не настроен")
        async with self._build_client() as client:
            resp = await client.get(f"{self.ha_url}/api/states/{eid}", headers=self._headers())
            if resp.status_code == 404:
                raise SmartHomeError(f"Сущность '{eid}' не найдена в Home Assistant")
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and data.get("entity_id"):
                self._states[eid] = data
            return data

    async def call_service(
        self,
        entity_id: str,
        action: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        eid = (entity_id or "").strip().lower()
        if not self.acl.can_control(eid):
            raise SmartHomeAccessDenied(f"Управление '{eid}' запрещено ({self.acl.explain(eid)})")
        if not self.is_configured():
            raise SmartHomeError("Home Assistant не настроен")

        act = _CONTROL_SERVICE_MAP.get((action or "").strip().lower())
        if not act:
            raise SmartHomeError(f"Неподдерживаемое действие: {action}")

        domain = eid.split(".", 1)[0] if "." in eid else "homeassistant"
        svc_domain = "homeassistant" if act in ("turn_on", "turn_off", "toggle") and domain in ("switch", "light", "fan", "input_boolean", "script", "scene") else domain
        if domain == "media_player" and act in ("media_play_pause", "media_pause", "media_play", "media_next_track", "volume_set", "volume_mute", "play_media"):
            svc_domain = "media_player"
        elif domain == "climate" and act == "set_temperature":
            svc_domain = "climate"

        payload: Dict[str, Any] = {"entity_id": eid}
        for k, v in (params or {}).items():
            if v is not None and k in (
                "brightness",
                "brightness_pct",
                "rgb_color",
                "temperature",
                "volume_level",
                "is_volume_muted",
                "hvac_mode",
                "media_content_id",
                "media_content_type",
            ):
                payload[k] = v

        # Защита от частой ошибки LLM: передача brightness (0..255) в brightness_pct (0..100)
        if "brightness_pct" in payload:
            try:
                bpct = float(payload["brightness_pct"])
                if bpct > 100:
                    payload.pop("brightness_pct", None)
                    payload.setdefault("brightness", max(0, min(255, int(round(bpct)))))
                elif bpct < 0:
                    payload["brightness_pct"] = 0
            except (TypeError, ValueError):
                payload.pop("brightness_pct", None)
        if "brightness" in payload:
            try:
                payload["brightness"] = max(0, min(255, int(round(float(payload["brightness"])))))
            except (TypeError, ValueError):
                payload.pop("brightness", None)

        if act == "play_media":
            text_or_id = str(payload.get("media_content_id") or "").strip()
            if not text_or_id:
                raise SmartHomeError("Для play_media необходимо указать media_content_id")
            payload["media_content_id"] = text_or_id
            if not str(payload.get("media_content_type") or "").strip():
                payload["media_content_type"] = "text"

        async def _exec(_args: Dict[str, Any]) -> Dict[str, Any]:
            async with self._build_client() as client:
                resp = await client.post(
                    f"{self.ha_url}/api/services/{svc_domain}/{act}",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
            self.permission_gate.consume_once(eid)
            self._recent_actions.append({
                "entity_id": eid,
                "action": f"{svc_domain}.{act}",
                "at": time.strftime("%H:%M:%S"),
            })
            try:
                from backend.security.action_log import log_action

                log_action("smarthome", "smarthome.service", actor="monika", details={"entity_id": eid, "service": f"{svc_domain}.{act}"})
            except Exception:
                pass
            return {"ok": True, "entity_id": eid, "service": f"{svc_domain}.{act}", "payload": payload}

        if idempotency_key:
            cap_name = f"_ha_exec_{svc_domain}_{act}_{eid}"
            self.gateway.register(cap_name, "HA service call", {"type": "object"}, _exec)
            return await self.gateway.call(cap_name, payload, idempotency_key=idempotency_key)
        return await _exec(payload)

    async def analyze_camera_snapshot(self, entity_id: str, question: Optional[str] = None) -> Dict[str, Any]:
        eid = (entity_id or "").strip().lower()
        if not self.acl.can_snapshot_camera(eid):
            raise SmartHomeAccessDenied(f"Доступ к камере '{eid}' запрещён ({self.acl.explain(eid)})")
        if self.vision_analyzer is None:
            raise SmartHomeError("VisionAnalyzer не инициализирован")
        if not getattr(self.vision_analyzer, "allow_screenshots", False) or getattr(self.vision_analyzer, "privacy_mode", False):
            raise SmartHomeAccessDenied("Анализ изображений сейчас выключен (allow_screenshots=False или privacy_mode=True)")
        if not self.is_configured():
            raise SmartHomeError("Home Assistant не настроен")

        async with self._build_client() as client:
            resp = await client.get(f"{self.ha_url}/api/camera_proxy/{eid}", headers=self._headers())
            resp.raise_for_status()
            raw_bytes = resp.content
        if len(raw_bytes) > 2_000_000:
            raise SmartHomeError("Снимок камеры превышает 2 МБ")
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        mime = "image/png" if raw_bytes.startswith(b"\x89PNG") else "image/jpeg"
        hint = (question or f"Камера умного дома {eid}").strip()[:180]
        res = await self.vision_analyzer.analyze_base64(f"data:{mime};base64,{b64}", hint=hint)
        self.permission_gate.consume_once(eid)
        return {"entity_id": eid, "summary": res.get("summary"), "model": res.get("model")}

    # --- WebSocket Listener --------------------------------------------

    async def _ws_loop(self) -> None:  # pragma: no cover - background network loop
        backoff = 2.0
        ws_url = self.ha_url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
        try:
            import websockets
        except ImportError:
            logger.warning("websockets library unavailable; HA WS listener disabled")
            return

        while True:
            try:
                async with websockets.connect(ws_url, proxy=None, open_timeout=10, close_timeout=5) as ws:
                    auth_req = json.loads(await ws.recv())
                    if auth_req.get("type") == "auth_required":
                        await ws.send(json.dumps({"type": "auth", "access_token": self._ha_token}))
                        auth_res = json.loads(await ws.recv())
                        if auth_res.get("type") != "auth_ok":
                            raise SmartHomeError(f"HA WS auth failed: {auth_res.get('message')}")
                    self.ws_connected = True
                    backoff = 2.0
                    logger.info("Home Assistant WebSocket connected (%s)", ws_url)

                    # Subscribe to events and fetch registry labels
                    await self._ws_send(ws, {"type": "subscribe_events", "event_type": "state_changed"})
                    await self._ws_send(ws, {"type": "subscribe_events", "event_type": "entity_registry_updated"})
                    await self._ws_send(ws, {"type": "subscribe_events", "event_type": "monika_bridge_policy_updated"})
                    await self._ws_send(ws, {"type": "config/entity_registry/list"})

                    async for raw_msg in ws:
                        await self._handle_ws_message(json.loads(raw_msg))
            except asyncio.CancelledError:
                self.ws_connected = False
                raise
            except Exception as exc:
                self.ws_connected = False
                self.last_error = f"WS: {str(exc)[:140]}"
                logger.warning("Home Assistant WS reconnecting in %.0fs: %s", backoff, self.last_error)
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2.0)

    async def _ws_send(self, ws: Any, payload: Dict[str, Any]) -> int:
        mid = self._ws_msg_id
        self._ws_msg_id += 1
        await ws.send(json.dumps({"id": mid, **payload}))
        return mid

    async def _handle_ws_message(self, msg: Dict[str, Any]) -> None:
        mtype = msg.get("type")
        if mtype == "result" and msg.get("success") and isinstance(msg.get("result"), list):
            labels_map: Dict[str, List[str]] = {}
            for entry in msg["result"]:
                if isinstance(entry, dict) and entry.get("entity_id") and entry.get("labels"):
                    labels_map[str(entry["entity_id"])] = list(entry["labels"])
            if labels_map:
                self.acl.update_entity_labels(labels_map)
            return

        if mtype != "event":
            return
        event = msg.get("event") or {}
        etype = event.get("event_type")
        data = event.get("data") or {}
        if etype == "state_changed":
            eid = str(data.get("entity_id") or "").lower()
            new_st = data.get("new_state")
            old_st = data.get("old_state")
            if eid and isinstance(new_st, dict):
                self._states[eid] = new_st
                await self.event_router.handle_state_changed(eid, old_st, new_st)
        elif etype == "monika_bridge_policy_updated":
            await self.sync_bridge_policy()
        elif etype == "entity_registry_updated":
            await self.sync_all()

    # --- KV-Cache-Stable Prompt & Status -------------------------------

    def prompt_block(self) -> str:
        """Compact, KV-cache-friendly summary (~150-200 tokens, quantized temps, no volatile ticks)."""
        if not self.enabled or not self._states:
            return ""
        people: List[str] = []
        climate: List[str] = []
        active_devs: List[str] = []

        for eid, st in sorted(self._states.items()):
            if not self.acl.can_read(eid):
                continue
            dom = eid.split(".", 1)[0]
            val = str(st.get("state") or "")
            if val in ("unavailable", "unknown"):
                continue
            attrs = st.get("attributes") or {}
            name = str(attrs.get("friendly_name") or eid)[:40]

            if dom == "person":
                people.append(f"{name}: {val}")
            elif dom == "sensor":
                if any(h in eid for h in _PROMPT_NOISE_HINTS) or is_hardware_sensor(eid, name):
                    continue
                dcls = str(attrs.get("device_class") or "").lower()
                if dcls == "temperature" or "temp" in eid:
                    try:
                        q_temp = round(float(val) * 2.0) / 2.0
                        climate.append(f"{name}: {q_temp:.1f}°C")
                    except ValueError:
                        pass
                elif dcls == "humidity":
                    try:
                        climate.append(f"{name}: {round(float(val) / 5.0) * 5:.0f}%")
                    except ValueError:
                        pass
            elif dom in ("light", "switch", "fan", "humidifier", "climate") and val not in ("off", "idle"):
                active_devs.append(f"{name}={val}")
            elif dom == "media_player" and val in ("playing", "paused"):
                media_t = str(attrs.get("media_title") or "")[:36]
                active_devs.append(f"{name}={val}" + (f" ({media_t})" if media_t else ""))

        lines: List[str] = []
        if people:
            lines.append("- Дома: " + "; ".join(people[:4]))
        if climate:
            lines.append("- Климат: " + "; ".join(climate[:5]))
        if active_devs:
            lines.append("- Включено: " + "; ".join(active_devs[:8]))
        if not lines:
            return ""
        return "=== СОСТОЯНИЕ УМНОГО ДОМА (HOME ASSISTANT) ===\n" + "\n".join(lines)

    def status(self) -> Dict[str, Any]:
        readable = sum(1 for eid in self._states if self.acl.can_read(eid))
        return {
            "enabled": self.enabled,
            "configured": self.is_configured(),
            "ha_url": self.ha_url,
            "rest_connected": self.rest_connected,
            "ws_connected": self.ws_connected,
            "bridge_installed": self.acl.bridge_installed,
            "policy_mode": self.acl.bridge_mode or self.acl.default_policy,
            "allow_cameras": self.acl.allow_cameras,
            "proactive_events_enabled": self.event_router.enabled,
            "proactive_cooldown_seconds": self.event_router.cooldown_seconds,
            "total_entities": len(self._states),
            "visible_entities": readable,
            "pending_mas_events": self.delivery.pending_count(),
            "recent_events": list(self.event_router.recent_events)[-6:],
            "recent_actions": list(self._recent_actions)[-6:],
            "last_sync_at": self.last_sync_at,
            "last_error": self.last_error,
        }


def create_smarthome_service(
    cfg: Any,
    *,
    vision_analyzer: Optional[Any] = None,
    voice_service: Optional[Any] = None,
    perception_provider: Optional[Callable[[], Any]] = None,
    telegram_provider: Optional[Callable[[], Any]] = None,
    agent_provider: Optional[Callable[[], Any]] = None,
) -> HomeAssistantService:
    sh = getattr(cfg, "smarthome", cfg)
    return HomeAssistantService(
        enabled=getattr(sh, "enabled", False),
        ha_url=getattr(sh, "ha_url", "http://192.168.0.40:8123"),
        ha_token=getattr(sh, "ha_token", ""),
        default_policy=getattr(sh, "default_policy", "allow_all"),
        protected_domains=getattr(sh, "protected_domains", None),
        allow_cameras=getattr(sh, "allow_cameras", False),
        ws_enabled=getattr(sh, "ws_enabled", True),
        proactive_events_enabled=getattr(sh, "proactive_events_enabled", True),
        proactive_cooldown_seconds=getattr(sh, "proactive_cooldown_seconds", 1800),
        timeout_seconds=getattr(sh, "timeout_seconds", 10.0),
        state_file=getattr(sh, "state_file", "backend/data/smarthome_state.json"),
        vision_analyzer=vision_analyzer,
        voice_service=voice_service,
        perception_provider=perception_provider,
        telegram_provider=telegram_provider,
        agent_provider=agent_provider,
    )
