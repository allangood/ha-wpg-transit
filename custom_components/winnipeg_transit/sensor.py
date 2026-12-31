"""Next bus, status, advisories, service status and next holiday sensors."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Holiday
from .const import (
    ATTRIBUTION,
    CONF_ROUTE_KEY,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    DOMAIN,
    STATUS_OPTIONS,
)
from .coordinator import (
    AdvisoryCoordinator,
    MatchedAdvisory,
    ServiceStatusCoordinator,
    WinnipegTransitConfigEntry,
    WinnipegTransitCoordinator,
    advisories_for_stop,
    departure_status,
    winnipeg_today,
)
from .entity import HolidayEntity, entry_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WinnipegTransitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    data = entry.runtime_data
    async_add_entities(
        [
            ServiceStatusSensor(data.service_status),
            NextHolidaySensor(data.holidays, "next_holiday"),
        ]
    )
    for subentry_id, coordinator in data.schedules.items():
        async_add_entities(
            [
                NextBusSensor(coordinator),
                StatusSensor(coordinator),
                AdvisoriesSensor(data.advisories, coordinator.subentry),
            ],
            config_subentry_id=subentry_id,
        )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _stop_device_info(subentry: ConfigSubentry) -> DeviceInfo:
    """One device per stop subentry, shared by all of its sensors."""
    return DeviceInfo(
        identifiers={(DOMAIN, str(subentry.unique_id))},
        name=subentry.title,
        manufacturer="Winnipeg Transit",
        model=subentry.data[CONF_STOP_NAME],
        entry_type=DeviceEntryType.SERVICE,
    )


class WinnipegTransitEntity(CoordinatorEntity[WinnipegTransitCoordinator]):
    """Common device, naming and attribution for both sensors."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(self, coordinator: WinnipegTransitCoordinator, key: str) -> None:
        super().__init__(coordinator)
        subentry = coordinator.subentry
        self._attr_translation_key = key
        self._attr_unique_id = f"{subentry.unique_id}_{key}"
        self._attr_device_info = _stop_device_info(subentry)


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


def _advisory_attributes(match: MatchedAdvisory) -> dict[str, Any]:
    advisory = match.advisory
    return {
        "title": advisory.title,
        "body": advisory.body,
        "priority": advisory.priority,
        "category": advisory.category,
        "updated_at": _iso(advisory.updated_at),
        "type": advisory.kind,
        "matched_by": match.matched_by,
    }


class AdvisoriesSensor(CoordinatorEntity[AdvisoryCoordinator], SensorEntity):
    """How many advisories and system messages affect this stop+route."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    _attr_translation_key = "advisories"
    # Bodies are long markdown; keep them out of the recorder database.
    _unrecorded_attributes = frozenset({"advisories"})

    def __init__(self, coordinator: AdvisoryCoordinator, subentry: ConfigSubentry) -> None:
        super().__init__(coordinator)
        self._stop_number: int = subentry.data[CONF_STOP_NUMBER]
        self._route_key: str = subentry.data[CONF_ROUTE_KEY]
        self._attr_unique_id = f"{subentry.unique_id}_advisories"
        self._attr_device_info = _stop_device_info(subentry)

    def _matches(self) -> list[MatchedAdvisory]:
        return advisories_for_stop(self.coordinator.data, self._stop_number, self._route_key)

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self._matches())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self.coordinator.data is None:
            return {}
        return {"advisories": [_advisory_attributes(m) for m in self._matches()]}


class ServiceStatusSensor(CoordinatorEntity[ServiceStatusCoordinator], SensorEntity):
    """The city-wide schedule status and its message; one per entry, not per stop.

    Plain text rather than an enum: 'regular' is the only value seen so far.
    """

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    _attr_translation_key = "service_status"

    def __init__(self, coordinator: ServiceStatusCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_service_status"
        self._attr_device_info = entry_device_info(entry)

    @property
    def native_value(self) -> str | None:
        return self.coordinator.data.value if self.coordinator.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"message": self.coordinator.data.message} if self.coordinator.data else {}


def _holiday_attributes(holiday: Holiday) -> dict[str, Any]:
    return {
        "date": holiday.date.isoformat(),
        "name": holiday.name,
        "schedule_type": holiday.schedule_type,
    }


class NextHolidaySensor(HolidayEntity, SensorEntity):
    """Date of the next holiday (today's, on a holiday); one per entry."""

    _attr_device_class = SensorDeviceClass.DATE
    _unrecorded_attributes = frozenset({"upcoming"})

    @property
    def native_value(self) -> date | None:
        upcoming = self.upcoming
        return upcoming[0].date if upcoming else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        upcoming = self.upcoming
        if not upcoming:
            return {}
        first, *later = upcoming
        return {
            "name": first.name,
            "schedule_type": first.schedule_type,
            "days_until": (first.date - winnipeg_today()).days,
            "upcoming": [_holiday_attributes(holiday) for holiday in later],
        }
