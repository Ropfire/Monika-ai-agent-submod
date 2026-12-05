"""Constants for the Monika AI Bridge Home Assistant integration."""

DOMAIN = "monika_bridge"
PLATFORMS = ["sensor"]

CONF_MODE = "mode"
CONF_DENIED_ENTITIES = "denied_entities"
CONF_READONLY_ENTITIES = "readonly_entities"
CONF_ALLOWED_ENTITIES = "allowed_entities"
CONF_ALLOWED_CAMERAS = "allowed_cameras"
CONF_PROACTIVE_EVENTS = "proactive_events"

MODE_ALLOW_ALL = "allow_all"
MODE_ALLOWLIST = "allowlist"

EVENT_POLICY_UPDATED = "monika_bridge_policy_updated"
SIGNAL_STATUS_UPDATED = "monika_bridge_status_updated"
