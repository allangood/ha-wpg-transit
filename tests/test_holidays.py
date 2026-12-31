"""Tests for holidays: parsing, the next holiday sensor and the calendar."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.winnipeg_transit.api import (
    Holiday,
    InvalidApiKey,
    WinnipegTransitClient,
    WinnipegTransitError,
)

from .conftest import API_KEY, NOW, SCHEDULE_URL, WPG, FakeHolidayApi, schedule_payload

NEXT_HOLIDAY = "sensor.winnipeg_transit_next_holiday"
CALENDAR = "calendar.winnipeg_transit_holidays"


def _client(hass: HomeAssistant) -> WinnipegTransitClient:
    return WinnipegTransitClient(async_get_clientsession(hass), API_KEY)


@pytest.fixture
def schedule(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(SCHEDULE_URL, json=schedule_payload())


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: datetime) -> None:
    freezer.move_to(when)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_holidays_live_fixture(hass: HomeAssistant) -> None:
    holidays = await _client(hass).async_get_holidays()
    assert len(holidays) == 6
    assert holidays[0] == Holiday(date(2026, 12, 25), "Christmas", "Sunday")  # trimmed


async def test_holidays_sorted_and_minimal(
    hass: HomeAssistant, holiday_api: FakeHolidayApi
) -> None:
    holiday_api.holidays = [{"date": "2027-07-01"}, {"date": "2027-05-24", "description": "Victoria"}]
    assert await _client(hass).async_get_holidays() == [
        Holiday(date(2027, 5, 24), "Victoria", None),
        Holiday(date(2027, 7, 1), "Holiday", None),
    ]


@pytest.mark.parametrize(
    ("value", "count"), [(None, 0), ([], 0), ({"date": "2027-07-01"}, 1)]
)
async def test_holidays_null_and_single_object(
    hass: HomeAssistant, holiday_api: FakeHolidayApi, value: Any, count: int
) -> None:
    holiday_api.holidays = value
    assert len(await _client(hass).async_get_holidays()) == count


@pytest.mark.parametrize("value", [["text"], [{"description": "x"}], [{"date": "soon"}]])
async def test_holidays_bad_shape(
    hass: HomeAssistant, holiday_api: FakeHolidayApi, value: Any
) -> None:
    holiday_api.holidays = value
    with pytest.raises(WinnipegTransitError, match="Unexpected holidays response"):
        await _client(hass).async_get_holidays()


async def test_holidays_invalid_key(hass: HomeAssistant, holiday_api: FakeHolidayApi) -> None:
    holiday_api.status, holiday_api.text = 500, "Invalid API Key"
    with pytest.raises(InvalidApiKey):
        await _client(hass).async_get_holidays()


async def test_next_holiday_sensor(
    hass: HomeAssistant, schedule: None, freezer: FrozenDateTimeFactory, mock_entry: MockConfigEntry
) -> None:
    freezer.move_to(NOW)
    await _setup(hass, mock_entry)
    state = hass.states.get(NEXT_HOLIDAY)
    assert state is not None
    assert state.state == "2026-12-25"
    assert state.attributes["device_class"] == "date"
    assert state.attributes["name"] == "Christmas"
    assert state.attributes["schedule_type"] == "Sunday"
    assert state.attributes["days_until"] == 10
    assert len(state.attributes["upcoming"]) == 5
    assert state.attributes["upcoming"][0] == {
        "date": "2026-12-26",
        "name": "Boxing Day",
        "schedule_type": "Sunday",
    }
    assert "message" not in state.attributes

    registry = er.async_get(hass)
    entity = registry.async_get(NEXT_HOLIDAY)
    status = registry.async_get("sensor.winnipeg_transit_service_status")
    assert entity.unique_id == f"{mock_entry.entry_id}_next_holiday"
    assert entity.device_id == status.device_id == registry.async_get(CALENDAR).device_id
    assert entity.config_subentry_id is None


async def test_next_holiday_rolls_over_at_winnipeg_midnight(
    hass: HomeAssistant, schedule: None, freezer: FrozenDateTimeFactory, mock_entry: MockConfigEntry
) -> None:
    """The test HA runs in another timezone, so this also checks we use Winnipeg's."""
    freezer.move_to(datetime(2027, 1, 1, 21, 30, tzinfo=WPG))
    await _setup(hass, mock_entry)
    await _advance(hass, freezer, datetime(2027, 1, 1, 23, 59, 50, tzinfo=WPG))
    state = hass.states.get(NEXT_HOLIDAY)
    assert (state.state, state.attributes["days_until"]) == ("2027-01-01", 0)

    await _advance(hass, freezer, datetime(2027, 1, 2, 0, 0, 1, tzinfo=WPG))
    state = hass.states.get(NEXT_HOLIDAY)
    assert (state.state, state.attributes["name"]) == ("2027-02-15", "Louis Riel")


async def test_no_holidays_left(
    hass: HomeAssistant,
    schedule: None,
    holiday_api: FakeHolidayApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    holiday_api.holidays = [{"date": "2026-12-14", "description": "Past"}]
    await _setup(hass, mock_entry)
    assert hass.states.get(NEXT_HOLIDAY).state == STATE_UNKNOWN
    assert hass.states.get(CALENDAR).state == "off"


async def test_holidays_failure_is_isolated_and_retried_soon(
    hass: HomeAssistant,
    schedule: None,
    aioclient_mock: AiohttpClientMocker,
    holiday_api: FakeHolidayApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    """A failed fetch is retried after 10 minutes, not after the usual 12 hours."""

    def fetches() -> int:
        return [url.path for _, url, _, _ in aioclient_mock.mock_calls].count("/v4/holidays.json")

    freezer.move_to(NOW)
    holiday_api.status = 503
    await _setup(hass, mock_entry)
    assert hass.states.get(NEXT_HOLIDAY).state == STATE_UNAVAILABLE
    assert hass.states.get(CALENDAR).state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.winnipeg_transit_service_status").state == "regular"

    holiday_api.status = 200
    await _advance(hass, freezer, NOW + timedelta(minutes=10, seconds=1))
    assert hass.states.get(NEXT_HOLIDAY).state == "2026-12-25"
    assert fetches() == 2
    await _advance(hass, freezer, NOW + timedelta(hours=11))
    assert fetches() == 2
    await _advance(hass, freezer, NOW + timedelta(hours=12, minutes=11))
    assert fetches() == 3


async def test_calendar_state(
    hass: HomeAssistant, schedule: None, freezer: FrozenDateTimeFactory, mock_entry: MockConfigEntry
) -> None:
    freezer.move_to(NOW)
    await _setup(hass, mock_entry)
    state = hass.states.get(CALENDAR)
    assert state.state == "off"
    assert state.attributes["message"] == "Christmas"
    assert state.attributes["all_day"] is True
    assert state.attributes["description"] == "Sunday schedule"
    await _advance(hass, freezer, datetime(2026, 12, 25, 12, 0, 1, tzinfo=WPG))
    assert hass.states.get(CALENDAR).state == "on"


async def test_calendar_events_in_range(
    hass: HomeAssistant, schedule: None, freezer: FrozenDateTimeFactory, mock_entry: MockConfigEntry
) -> None:
    freezer.move_to(NOW)
    await _setup(hass, mock_entry)
    response = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": CALENDAR,
            "start_date_time": "2026-12-26 00:00:00",
            "end_date_time": "2027-01-02 00:00:00",
        },
        blocking=True,
        return_response=True,
    )
    events = response[CALENDAR]["events"]
    assert [(e["start"], e["end"], e["summary"]) for e in events] == [
        ("2026-12-26", "2026-12-27", "Boxing Day"),
        ("2027-01-01", "2027-01-02", "New Year's Day"),
    ]
