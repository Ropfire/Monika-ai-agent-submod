"""Monika AI Bridge custom component for Home Assistant."""
from __future__ import annotations

from typing import Any

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import (
    CONF_ALLOWED_CAMERAS,
    CONF_ALLOWED_ENTITIES,
    CONF_DENIED_ENTITIES,
    CONF_MODE,
    CONF_PROACTIVE_EVENTS,
    CONF_READONLY_ENTITIES,
    DOMAIN,
    EVENT_POLICY_UPDATED,
    MODE_ALLOW_ALL,
    PLATFORMS,
    SIGNAL_STATUS_UPDATED,
)


def _extract_policy(entry: ConfigEntry) -> dict[str, Any]:
    merged = {**entry.data, **entry.options}
    return {
        "mode": merged.get(CONF_MODE, MODE_ALLOW_ALL),
        "denied_entities": list(merged.get(CONF_DENIED_ENTITIES, [])),
        "readonly_entities": list(merged.get(CONF_READONLY_ENTITIES, [])),
        "allowed_entities": list(merged.get(CONF_ALLOWED_ENTITIES, [])),
        "allowed_cameras": list(merged.get(CONF_ALLOWED_CAMERAS, [])),
        "proactive_events": bool(merged.get(CONF_PROACTIVE_EVENTS, True)),
    }


class MonikaBridgePolicyView(HomeAssistantView):
    """Expose Monika access policy configured in HA UI."""

    url = "/api/monika_bridge/policy"
    name = "api:monika_bridge:policy"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        data = hass.data.get(DOMAIN) or {}
        policy = data.get("policy") or {
            "mode": MODE_ALLOW_ALL,
            "denied_entities": [],
            "readonly_entities": [],
            "allowed_entities": [],
            "allowed_cameras": [],
            "proactive_events": True,
        }
        return self.json(policy)


class MonikaBridgeStatusView(HomeAssistantView):
    """Receive status/mood updates pushed by monika-ai-backend."""

    url = "/api/monika_bridge/status"
    name = "api:monika_bridge:status"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        try:
            body = await request.json()
        except Exception:
            return self.json_message("Invalid JSON", status_code=400)
        if not isinstance(body, dict):
            return self.json_message("Object payload expected", status_code=400)

        store = hass.data.setdefault(DOMAIN, {})
        store["runtime_status"] = {
            "status": str(body.get("status") or "online")[:40],
            "mood": str(body.get("mood") or "спокойная")[:80],
            "activity": str(body.get("activity") or "")[:140],
        }
        async_dispatcher_send(hass, SIGNAL_STATUS_UPDATED)
        return self.json({"ok": True})


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Register HTTP views once on integration load."""
    data = hass.data.setdefault(DOMAIN, {})
    if not data.get("views_registered"):
        hass.http.register_view(MonikaBridgePolicyView())
        hass.http.register_view(MonikaBridgeStatusView())
        data["views_registered"] = True
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Monika AI Bridge from a config entry."""
    data = hass.data.setdefault(DOMAIN, {})
    if not data.get("views_registered"):
        hass.http.register_view(MonikaBridgePolicyView())
        hass.http.register_view(MonikaBridgeStatusView())
        data["views_registered"] = True

    data["policy"] = _extract_policy(entry)
    data.setdefault("runtime_status", {"status": "online", "mood": "нежная", "activity": ""})

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    hass.bus.async_fire(EVENT_POLICY_UPDATED, {"policy": data["policy"]})
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    data = hass.data.setdefault(DOMAIN, {})
    data["policy"] = _extract_policy(entry)
    hass.bus.async_fire(EVENT_POLICY_UPDATED, {"policy": data["policy"]})


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload Monika AI Bridge sensors cleanly."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
