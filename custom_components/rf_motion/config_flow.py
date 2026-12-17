"""Config and options flow for RF Motion."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector as sel

from .const import (
    CONF_END,
    CONF_EVENT_WINDOW,
    CONF_EVENTS_REQUIRED,
    CONF_HOLD_MINUTES,
    CONF_LIGHTS,
    CONF_POLL_SECONDS,
    CONF_START,
    CONF_THRESHOLD_DB,
    DEFAULTS,
    DOMAIN,
    SECTION_ADVANCED,
    SECTION_SCHEDULE,
)


def _num(lo: float, hi: float, step: float, unit: str | None = None) -> sel.NumberSelector:
    extra = {"unit_of_measurement": unit} if unit else {}
    return sel.NumberSelector(
        sel.NumberSelectorConfig(
            min=lo,
            max=hi,
            step=step,
            mode=sel.NumberSelectorMode.BOX,
            **extra,
        )
    )


def _flatten(user_input: dict[str, Any]) -> dict[str, Any]:
    """Flatten nested section dicts into a single flat config dict."""
    flat: dict[str, Any] = {}
    for key, val in user_input.items():
        if key in (SECTION_SCHEDULE, SECTION_ADVANCED) and isinstance(val, dict):
            flat.update(val)
        else:
            flat[key] = val
    return flat


def _fields(cur: dict[str, Any]) -> dict[Any, Any]:
    def g(k: str) -> Any:
        return cur.get(k, DEFAULTS.get(k))

    return {
        vol.Required(CONF_LIGHTS, default=cur.get(CONF_LIGHTS, [])): sel.EntitySelector(
            sel.EntitySelectorConfig(domain="light", integration="zha", multiple=True)
        ),
        vol.Required(CONF_HOLD_MINUTES, default=g(CONF_HOLD_MINUTES)): _num(1, 60, 1, "min"),
        vol.Required(SECTION_SCHEDULE): section(
            vol.Schema(
                {
                    vol.Required(CONF_START, default=g(CONF_START)): sel.TimeSelector(),
                    vol.Required(CONF_END, default=g(CONF_END)): sel.TimeSelector(),
                }
            ),
            {"collapsed": True},
        ),
        vol.Required(SECTION_ADVANCED): section(
            vol.Schema(
                {
                    vol.Required(CONF_THRESHOLD_DB, default=g(CONF_THRESHOLD_DB)): _num(1, 10, 0.5, "dB"),
                    vol.Required(CONF_EVENTS_REQUIRED, default=g(CONF_EVENTS_REQUIRED)): _num(1, 10, 1),
                    vol.Required(CONF_EVENT_WINDOW, default=g(CONF_EVENT_WINDOW)): _num(10, 600, 5, "s"),
                    vol.Required(CONF_POLL_SECONDS, default=g(CONF_POLL_SECONDS)): _num(1, 30, 0.5, "s"),
                }
            ),
            {"collapsed": True},
        ),
    }


class RFMotionConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle initial setup of RF Motion."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        flat: dict[str, Any] = {}
        if user_input is not None:
            flat = _flatten(user_input)
            if len(flat.get(CONF_LIGHTS, [])) < 1:
                errors[CONF_LIGHTS] = "no_lights"
            else:
                name = str(flat.pop(CONF_NAME, "RF Motion")).strip() or "RF Motion"
                return self.async_create_entry(title=name, data=flat)

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=flat.get(CONF_NAME, "RF Motion")): str,
                **_fields(flat),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return RFMotionOptionsFlow()


class RFMotionOptionsFlow(OptionsFlow):
    """Handle reconfiguring RF Motion options."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        flat: dict[str, Any] | None = None
        if user_input is not None:
            flat = _flatten(user_input)
            if len(flat.get(CONF_LIGHTS, [])) < 1:
                errors[CONF_LIGHTS] = "no_lights"
            else:
                return self.async_create_entry(data=flat)

        cur = flat if flat is not None else {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=vol.Schema(_fields(cur)), errors=errors)
