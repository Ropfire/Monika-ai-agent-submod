"""Native Home Assistant sensors representing Monika status & mood."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SIGNAL_STATUS_UPDATED


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(
        [
            MonikaStatusSensor(hass, entry),
            MonikaMoodSensor(hass, entry),
        ]
    )


class _MonikaBaseSensor(SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self._entry = entry
        self._unsub = None

    async def async_added_to_hass(self) -> None:
        @callback
        def _handle_update() -> None:
            self.async_write_ha_state()

        self._unsub = async_dispatcher_connect(self.hass, SIGNAL_STATUS_UPDATED, _handle_update)

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    def _runtime(self) -> dict:
        return (self.hass.data.get(DOMAIN) or {}).get("runtime_status") or {}


class MonikaStatusSensor(_MonikaBaseSensor):
    _attr_name = "Monika Status"
    _attr_icon = "mdi:heart-circle"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry)
        self._attr_unique_id = f"{entry.entry_id}_monika_status"
        self.entity_id = "sensor.monika_status"

    @property
    def native_value(self) -> str:
        return str(self._runtime().get("status") or "online")

    @property
    def extra_state_attributes(self) -> dict:
        return {"activity": self._runtime().get("activity") or ""}


class MonikaMoodSensor(_MonikaBaseSensor):
    _attr_name = "Monika Mood"
    _attr_icon = "mdi:emoticon-happy-outline"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry)
        self._attr_unique_id = f"{entry.entry_id}_monika_mood"
        self.entity_id = "sensor.monika_mood"

    @property
    def native_value(self) -> str:
        return str(self._runtime().get("mood") or "нежная")
