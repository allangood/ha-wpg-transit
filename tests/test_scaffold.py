"""Scaffold checks: the integration is discoverable and constants are sane."""
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from custom_components.winnipeg_transit.const import (
    DOMAIN,
    LOOKAHEAD,
    LOOKBACK,
    STATUS_OPTIONS,
    UPDATE_INTERVAL,
)


async def test_integration_is_discoverable(hass: HomeAssistant) -> None:
    integration = await async_get_integration(hass, DOMAIN)
    assert integration.name == "Winnipeg Transit"
    assert integration.config_flow is True


def test_constants() -> None:
    assert UPDATE_INTERVAL.total_seconds() == 60
    assert LOOKAHEAD.total_seconds() == 3600
    assert LOOKBACK.total_seconds() == 900
    assert STATUS_OPTIONS == ["on_time", "delayed", "early", "cancelled", "no_service"]
