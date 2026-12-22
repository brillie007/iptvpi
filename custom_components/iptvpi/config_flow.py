"""Koppelen met de IPTVPi-server: adres + de 6-cijferige sleutel (zoals in de webinterface)."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import IPTVPiApi, IPTVPiAuthError, IPTVPiError
from .const import CONF_DEVICE_ID, CONF_KEY, CONF_TOKEN, DEFAULT_PORT, DOMAIN


async def _pair(hass, host: str, port: int, key: str) -> tuple[str, dict]:
    api = IPTVPiApi(async_get_clientsession(hass), host, port)
    token = await api.login(key.strip())
    info = await api.whoami()
    if not info.get("paired"):
        raise IPTVPiAuthError("Koppelen mislukt")
    return token, info


class IPTVPiConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                token, info = await _pair(self.hass, user_input[CONF_HOST], user_input[CONF_PORT], user_input[CONF_KEY])
            except IPTVPiAuthError:
                errors[CONF_KEY] = "invalid_auth"
            except IPTVPiError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(info.get("device_id") or user_input[CONF_HOST])
                self._abort_if_unique_id_configured(updates={CONF_HOST: user_input[CONF_HOST], CONF_PORT: user_input[CONF_PORT]})
                return self.async_create_entry(
                    title=f"IPTVPi ({info.get('name') or user_input[CONF_HOST]})",
                    data={CONF_HOST: user_input[CONF_HOST], CONF_PORT: user_input[CONF_PORT], CONF_TOKEN: token,
                          CONF_DEVICE_ID: info.get("device_id") or user_input[CONF_HOST]})
        schema = vol.Schema({
            vol.Required(CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=(user_input or {}).get(CONF_PORT, DEFAULT_PORT)): int,
            vol.Required(CONF_KEY): str,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            try:
                token, _ = await _pair(self.hass, entry.data[CONF_HOST], entry.data[CONF_PORT], user_input[CONF_KEY])
            except IPTVPiAuthError:
                errors[CONF_KEY] = "invalid_auth"
            except IPTVPiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
        return self.async_show_form(step_id="reauth_confirm", data_schema=vol.Schema({vol.Required(CONF_KEY): str}), errors=errors)
