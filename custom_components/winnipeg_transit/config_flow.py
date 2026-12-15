"""Config flow for Winnipeg Transit: API key + stop, then route; plus reauth."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_KEY
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import InvalidApiKey, Route, Stop, StopNotFound, WinnipegTransitClient, WinnipegTransitError
from .const import (
    CONF_ROUTE_KEY,
    CONF_ROUTE_NUMBER,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    DOMAIN,
)

SIGNUP_URL = "https://api.winnipegtransit.com/home/users/new"
API_KEY_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class WinnipegTransitConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Winnipeg Transit."""

    VERSION = 2

    def __init__(self) -> None:
        self._api_key: str = ""
        self._stop: Stop | None = None
        self._routes: list[Route] = []

    def _client(self, api_key: str) -> WinnipegTransitClient:
        return WinnipegTransitClient(async_get_clientsession(self.hass), api_key)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            client = self._client(api_key)
            try:
                stop = await client.async_get_stop(user_input[CONF_STOP_NUMBER])
                routes = await client.async_get_routes(stop.number)
            except InvalidApiKey:
                errors[CONF_API_KEY] = "invalid_api_key"
            except StopNotFound:
                errors[CONF_STOP_NUMBER] = "stop_not_found"
            except WinnipegTransitError:
                errors["base"] = "cannot_connect"
            else:
                if not routes:
                    return self.async_abort(reason="no_routes")
                self._api_key = api_key
                self._stop = stop
                self._routes = routes
                return await self.async_step_route()

        schema = vol.Schema(
            {
                vol.Required(CONF_API_KEY): API_KEY_SELECTOR,
                vol.Required(CONF_STOP_NUMBER): vol.All(vol.Coerce(int), vol.Range(min=1)),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"signup_url": SIGNUP_URL},
        )

    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._stop is not None
        stop = self._stop
        if user_input is not None:
            route = next(r for r in self._routes if r.key == user_input[CONF_ROUTE_KEY])
            await self.async_set_unique_id(f"{stop.number}_{route.key}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"Stop {stop.number} – {route.number}",
                data={
                    CONF_API_KEY: self._api_key,
                    CONF_STOP_NUMBER: stop.number,
                    CONF_STOP_NAME: stop.name,
                    CONF_ROUTE_KEY: route.key,
                    CONF_ROUTE_NUMBER: route.number,
                },
            )

        options = [SelectOptionDict(value=r.key, label=r.label) for r in self._routes]
        schema = vol.Schema(
            {
                vol.Required(CONF_ROUTE_KEY): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
            }
        )
        return self.async_show_form(
            step_id="route",
            data_schema=schema,
            description_placeholders={"stop_number": str(stop.number), "stop_name": stop.name},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            try:
                await self._client(api_key).async_get_stop(
                    entry.data[CONF_STOP_NUMBER]
                )
            except InvalidApiKey:
                errors[CONF_API_KEY] = "invalid_api_key"
            except StopNotFound:
                errors["base"] = "stop_not_found"
            except WinnipegTransitError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: api_key}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): API_KEY_SELECTOR}),
            errors=errors,
            description_placeholders={"stop_number": str(entry.data[CONF_STOP_NUMBER])},
        )
