"""What the entry-wide entities (one per integration, not per stop) share."""
from __future__ import annotations

from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.event import async_track_utc_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Holiday
from .const import ATTRIBUTION, DOMAIN
from .coordinator import HolidayCoordinator, upcoming_holidays, winnipeg_today


def entry_device_info(entry: ConfigEntry) -> DeviceInfo:
    """The 'Winnipeg Transit' device, for data that isn't about one stop."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Winnipeg Transit",
        manufacturer="Winnipeg Transit",
        entry_type=DeviceEntryType.SERVICE,
    )


class HolidayEntity(CoordinatorEntity[HolidayCoordinator]):
    """Base of the next holiday sensor and the holiday calendar."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(self, coordinator: HolidayCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = entry_device_info(entry)

    async def async_added_to_hass(self) -> None:
        """The state depends on the date, and fetches are 12 hours apart.

        Refresh every hour on the hour: that includes midnight in Winnipeg whatever
        its UTC offset and Home Assistant's timezone are.
        """
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_utc_time_change(self.hass, self._async_hour_passed, minute=0, second=0)
        )

    @callback
    def _async_hour_passed(self, now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def upcoming(self) -> list[Holiday]:
        """Holidays from today (in Winnipeg) on, soonest first."""
        return upcoming_holidays(self.coordinator.data or [], winnipeg_today())
