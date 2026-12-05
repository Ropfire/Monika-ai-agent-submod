"""Config Flow and Options Flow for Monika AI Bridge."""
from __future__ import annotations

from typing import Any

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
import voluptuous as vol

from .const import (
    CONF_ALLOWED_CAMERAS,
    CONF_ALLOWED_ENTITIES,
    CONF_DENIED_ENTITIES,
    CONF_MODE,
    CONF_PROACTIVE_EVENTS,
    CONF_READONLY_ENTITIES,
    DOMAIN,
    MODE_ALLOW_ALL,
    MODE_ALLOWLIST,
)


def _build_policy_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_MODE, default=defaults.get(CONF_MODE, MODE_ALLOW_ALL)): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        selector.SelectOptionDict(value=MODE_ALLOW_ALL, label="Всё разрешено, кроме исключений"),
                        selector.SelectOptionDict(value=MODE_ALLOWLIST, label="Только выбранные устройства"),
                    ],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_DENIED_ENTITIES,
                default=list(defaults.get(CONF_DENIED_ENTITIES, [])),
            ): selector.EntitySelector(selector.EntitySelectorConfig(multiple=True)),
            vol.Optional(
                CONF_READONLY_ENTITIES,
                default=list(defaults.get(CONF_READONLY_ENTITIES, [])),
            ): selector.EntitySelector(selector.EntitySelectorConfig(multiple=True)),
            vol.Optional(
                CONF_ALLOWED_ENTITIES,
                default=list(defaults.get(CONF_ALLOWED_ENTITIES, [])),
            ): selector.EntitySelector(selector.EntitySelectorConfig(multiple=True)),
            vol.Optional(
                CONF_ALLOWED_CAMERAS,
                default=list(defaults.get(CONF_ALLOWED_CAMERAS, [])),
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="camera", multiple=True)),
            vol.Required(
                CONF_PROACTIVE_EVENTS,
                default=bool(defaults.get(CONF_PROACTIVE_EVENTS, True)),
            ): selector.BooleanSelector(),
        }
    )


class MonikaBridgeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle initial setup for Monika AI Bridge."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title="Monika AI Bridge", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_build_policy_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return MonikaBridgeOptionsFlow(config_entry)


class MonikaBridgeOptionsFlow(config_entries.OptionsFlow):
    """Handle post-setup policy options for Monika AI Bridge."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        defaults = {**self._entry.data, **self._entry.options}
        return self.async_show_form(step_id="init", data_schema=_build_policy_schema(defaults))
