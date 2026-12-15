"""The Winnipeg Transit integration."""
from __future__ import annotations

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import WinnipegTransitClient
from .coordinator import WinnipegTransitConfigEntry, WinnipegTransitCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Set up one stop+route from a config entry."""
    client = WinnipegTransitClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    coordinator = WinnipegTransitCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
