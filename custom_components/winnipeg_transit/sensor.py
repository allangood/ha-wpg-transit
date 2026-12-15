"""Next bus and status sensors."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, CONF_STOP_NAME, DOMAIN, STATUS_OPTIONS
from .coordinator import (
    WinnipegTransitConfigEntry,
    WinnipegTransitCoordinator,
    departure_status,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WinnipegTransitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for subentry_id, coordinator in entry.runtime_data.schedules.items():
        async_add_entities(
            [NextBusSensor(coordinator), StatusSensor(coordinator)],
            config_subentry_id=subentry_id,
        )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class WinnipegTransitEntity(CoordinatorEntity[WinnipegTransitCoordinator]):
    """Common device, naming and attribution for both sensors."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(self, coordinator: WinnipegTransitCoordinator, key: str) -> None:
        super().__init__(coordinator)
        subentry = coordinator.subentry
        self._attr_translation_key = key
        self._attr_unique_id = f"{subentry.unique_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(subentry.unique_id))},
            name=subentry.title,
            manufacturer="Winnipeg Transit",
            model=subentry.data[CONF_STOP_NAME],
            entry_type=DeviceEntryType.SERVICE,
        )


class NextBusSensor(WinnipegTransitEntity, SensorEntity):
    """When the first bus in the next hour leaves (live estimate when available)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    # These change every poll; keep them out of the recorder database.
    _unrecorded_attributes = frozenset(
        {"upcoming", "next_running", "estimated", "delay_minutes", "bus_id"}
    )

    def __init__(self, coordinator: WinnipegTransitCoordinator) -> None:
        super().__init__(coordinator, "next_bus")

    @property
    def native_value(self) -> datetime | None:
        if self.coordinator.data is None:
            return None
        first = self.coordinator.data.first
        return first.effective if first else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self.coordinator.data is None:
            return {}
        data = self.coordinator.data
        first = data.first
        return {
            "scheduled": _iso(first.scheduled) if first else None,
            "estimated": _iso(first.estimated) if first else None,
            "destination": first.destination if first else None,
            "variant": first.variant_key if first else None,
            "bus_id": first.bus_id if first else None,
            "delay_minutes": first.delay_minutes if first else None,
            "cancelled": first.cancelled if first else None,
            "next_running": _iso(data.next_running.effective) if data.next_running else None,
            "upcoming": [
                {
                    "time": _iso(d.effective),
                    "scheduled": _iso(d.scheduled),
                    "destination": d.destination,
                    "variant": d.variant_key,
                    "status": departure_status(d),
                }
                for d in data.departures
            ],
        }


class StatusSensor(WinnipegTransitEntity, SensorEntity):
    """Whether the first bus is on time, delayed, early, cancelled, or there is none."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS_OPTIONS

    def __init__(self, coordinator: WinnipegTransitCoordinator) -> None:
        super().__init__(coordinator, "status")

    @property
    def native_value(self) -> str | None:
        if self.coordinator.data is None:
            return None
        return departure_status(self.coordinator.data.first)
