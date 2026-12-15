"""Config flow for Winnipeg Transit.

The API key is entered once, on the config entry. Each stop+route is a subentry
of type "stop", added from the integration page with "Add stop".
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant, callback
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

from .api import (
    InvalidApiKey,
    Route,
    Stop,
    StopNotFound,
    WinnipegTransitClient,
    WinnipegTransitError,
)
from .const import (
    CONF_ROUTE_KEY,
    CONF_ROUTE_NUMBER,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    DOMAIN,
    SUBENTRY_TYPE_STOP,
)

SIGNUP_URL = "https://api.winnipegtransit.com/home/users/new"
ENTRY_TITLE = "Winnipeg Transit"
KEY_SCHEMA = vol.Schema(
    {vol.Required(CONF_API_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}
)
STOP_SCHEMA = vol.Schema(
    {vol.Required(CONF_STOP_NUMBER): vol.All(vol.Coerce(int), vol.Range(min=1))}
)


def _client(hass: HomeAssistant, api_key: str) -> WinnipegTransitClient:
    return WinnipegTransitClient(async_get_clientsession(hass), api_key)


async def _validate_key(hass: HomeAssistant, api_key: str) -> dict[str, str]:
    """Check an API key; return form errors (empty when the key is accepted)."""
    try:
        await _client(hass, api_key).async_validate_key()
    except InvalidApiKey:
        return {CONF_API_KEY: "invalid_api_key"}
    except WinnipegTransitError:
        return {"base": "cannot_connect"}
    return {}


async def _lookup_stop(
    client: WinnipegTransitClient, stop_number: int
) -> tuple[Stop | None, list[Route], dict[str, str]]:
    """Fetch a stop and its routes; return (stop, routes, errors)."""
    try:
        stop = await client.async_get_stop(stop_number)
        routes = await client.async_get_routes(stop.number)
    except InvalidApiKey:
        return None, [], {"base": "invalid_api_key"}
    except StopNotFound:
        return None, [], {CONF_STOP_NUMBER: "stop_not_found"}
    except WinnipegTransitError:
        return None, [], {"base": "cannot_connect"}
    return stop, routes, {}


def _route_schema(routes: list[Route]) -> vol.Schema:
    options = [SelectOptionDict(value=r.key, label=r.label) for r in routes]
    return vol.Schema(
        {
            vol.Required(CONF_ROUTE_KEY): SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
            )
        }
    )


def _stop_placeholders(stop: Stop) -> dict[str, str]:
    return {"stop_number": str(stop.number), "stop_name": stop.name}


def _find_route(routes: list[Route], key: str) -> Route:
    return next(r for r in routes if r.key == key)


def _subentry_unique_id(stop: Stop, route: Route) -> str:
    return f"{stop.number}_{route.key}"


def _subentry_title(stop: Stop, route: Route) -> str:
    return f"Stop {stop.number} – {route.number}"


def _subentry_data(stop: Stop, route: Route) -> dict[str, Any]:
    return {
        CONF_STOP_NUMBER: stop.number,
        CONF_STOP_NAME: stop.name,
        CONF_ROUTE_KEY: route.key,
        CONF_ROUTE_NUMBER: route.number,
    }


class WinnipegTransitConfigFlow(ConfigFlow, domain=DOMAIN):
    """API key, then the first stop and route."""

    VERSION = 2

    def __init__(self) -> None:
        self._api_key = ""
        self._stop: Stop | None = None
        self._routes: list[Route] = []

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_TYPE_STOP: StopSubentryFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            errors = await _validate_key(self.hass, api_key)
            if not errors:
                self._api_key = api_key
                return await self.async_step_stop()
        return self.async_show_form(
            step_id="user",
            data_schema=KEY_SCHEMA,
            errors=errors,
            description_placeholders={"signup_url": SIGNUP_URL},
        )

    async def async_step_stop(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            stop, routes, errors = await _lookup_stop(
                _client(self.hass, self._api_key), user_input[CONF_STOP_NUMBER]
            )
            if stop is not None:
                if not routes:
                    return self.async_abort(reason="no_routes")
                self._stop, self._routes = stop, routes
                return await self.async_step_route()
        return self.async_show_form(
            step_id="stop",
            data_schema=self.add_suggested_values_to_schema(STOP_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._stop is not None
        stop = self._stop
        if user_input is not None:
            route = _find_route(self._routes, user_input[CONF_ROUTE_KEY])
            return self.async_create_entry(
                title=ENTRY_TITLE,
                data={CONF_API_KEY: self._api_key},
                subentries=[
                    ConfigSubentryData(
                        subentry_type=SUBENTRY_TYPE_STOP,
                        title=_subentry_title(stop, route),
                        unique_id=_subentry_unique_id(stop, route),
                        data=_subentry_data(stop, route),
                    )
                ],
            )
        return self.async_show_form(
            step_id="route",
            data_schema=_route_schema(self._routes),
            description_placeholders=_stop_placeholders(stop),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The API rejected the key: ask for a new one."""
        return await self._async_change_key(
            self._get_reauth_entry(), user_input, "reauth_confirm", "reauth_successful"
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the API key at any time (entry menu → Reconfigure)."""
        return await self._async_change_key(
            self._get_reconfigure_entry(), user_input, "reconfigure", "reconfigure_successful"
        )

    async def _async_change_key(
        self,
        entry: ConfigEntry,
        user_input: dict[str, Any] | None,
        step_id: str,
        success_reason: str,
    ) -> ConfigFlowResult:
        """Validate a new key and store it; shared by reauth and reconfigure."""
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            errors = await _validate_key(self.hass, api_key)
            if not errors:
                # Update only; the entry's update listener does the single reload.
                # (async_update_reload_and_abort would reload a second time.)
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_API_KEY: api_key}
                )
                return self.async_abort(reason=success_reason)
        return self.async_show_form(step_id=step_id, data_schema=KEY_SCHEMA, errors=errors)


class StopSubentryFlow(ConfigSubentryFlow):
    """Add one stop+route, using the entry's API key."""

    def __init__(self) -> None:
        self._stop: Stop | None = None
        self._routes: list[Route] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = self._get_entry().data[CONF_API_KEY]
            stop, routes, errors = await _lookup_stop(
                _client(self.hass, api_key), user_input[CONF_STOP_NUMBER]
            )
            if stop is not None:
                if not routes:
                    return self.async_abort(reason="no_routes")
                self._stop, self._routes = stop, routes
                return await self.async_step_route()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(STOP_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        assert self._stop is not None
        stop = self._stop
        if user_input is not None:
            route = _find_route(self._routes, user_input[CONF_ROUTE_KEY])
            unique_id = _subentry_unique_id(stop, route)
            if any(s.unique_id == unique_id for s in self._get_entry().subentries.values()):
                return self.async_abort(reason="already_configured")
            return self.async_create_entry(
                title=_subentry_title(stop, route),
                data=_subentry_data(stop, route),
                unique_id=unique_id,
            )
        return self.async_show_form(
            step_id="route",
            data_schema=_route_schema(self._routes),
            description_placeholders=_stop_placeholders(stop),
        )
