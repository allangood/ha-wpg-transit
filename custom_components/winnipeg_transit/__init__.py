"""The Winnipeg Transit integration: one API key, one subentry per stop+route."""
from __future__ import annotations

import logging

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import WinnipegTransitClient
from .const import SUBENTRY_TYPE_STOP
from .coordinator import (
    AdvisoryCoordinator,
    HolidayCoordinator,
    ServiceStatusCoordinator,
    WinnipegTransitConfigEntry,
    WinnipegTransitCoordinator,
    WinnipegTransitData,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.CALENDAR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Create the entry-wide coordinators (advisories, service status, holidays) and one schedule coordinator per stop subentry."""
    client = WinnipegTransitClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    # async_refresh (not first_refresh): a failing fetch leaves its sensors unavailable
    # instead of failing setup, and one failing stop must not block the others.
    # An invalid key still starts reauth from inside the coordinator.
    advisories = AdvisoryCoordinator(hass, entry, client)
    await advisories.async_refresh()
    service_status = ServiceStatusCoordinator(hass, entry, client)
    await service_status.async_refresh()
    holidays = HolidayCoordinator(hass, entry, client)
    await holidays.async_refresh()
    schedules: dict[str, WinnipegTransitCoordinator] = {}
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != SUBENTRY_TYPE_STOP:
            continue
        coordinator = WinnipegTransitCoordinator(hass, entry, subentry, client)
        await coordinator.async_refresh()
        schedules[subentry_id] = coordinator
    entry.runtime_data = WinnipegTransitData(
        schedules=schedules,
        advisories=advisories,
        service_status=service_status,
        holidays=holidays,
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> None:
    """Reload when a stop is added or removed."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_migrate_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """0.3.0 changed the storage layout; old entries are not migrated."""
    if entry.version == 1:
        _LOGGER.error(
            "Winnipeg Transit 0.3 stores all stops under one entry. "
            "Remove the integration and add it again; entity IDs stay the same"
        )
        return False
    return True
