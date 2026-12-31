"""Calendar of the holidays Winnipeg Transit runs a special schedule on."""
from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Holiday
from .coordinator import WinnipegTransitConfigEntry
from .entity import HolidayEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WinnipegTransitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([HolidaysCalendar(entry.runtime_data.holidays, "holidays")])


def _event(holiday: Holiday) -> CalendarEvent:
    """An all-day event; the end date is exclusive."""
    return CalendarEvent(
        start=holiday.date,
        end=holiday.date + timedelta(days=1),
        summary=holiday.name,
        description=f"{holiday.schedule_type} schedule" if holiday.schedule_type else None,
    )


class HolidaysCalendar(HolidayEntity, CalendarEntity):
    """Every holiday the API lists, as all-day events."""

    @property
    def event(self) -> CalendarEvent | None:
        upcoming = self.upcoming
        return _event(upcoming[0]) if upcoming else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        events = [_event(holiday) for holiday in self.coordinator.data or []]
        return [
            event
            for event in events
            if event.start_datetime_local < end_date and event.end_datetime_local > start_date
        ]
