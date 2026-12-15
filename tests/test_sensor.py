"""Tests for entry setup and the two sensors."""
from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ATTRIBUTION, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import NOW, SCHEDULE_URL, load_fixture, schedule_payload, scheduled_stop

NEXT_BUS = "sensor.stop_10641_blue_next_bus"
STATUS = "sensor.stop_10641_blue_status"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_sensors_from_live_fixture(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)

    next_bus = hass.states.get(NEXT_BUS)
    assert next_bus is not None
    attrs = next_bus.attributes
    # The state is written in UTC: compare as datetimes, never as strings.
    assert dt_util.parse_datetime(next_bus.state) == dt_util.parse_datetime(attrs["estimated"])
    assert attrs["device_class"] == "timestamp"
    assert attrs["scheduled"].startswith("2026-12-15T08:15:00")
    assert attrs["estimated"].startswith("2026-12-15T08:18:02")
    assert attrs["destination"] == "University of Manitoba"
    assert attrs["variant"] == "BLUE-1-U"
    assert attrs["bus_id"] == 776
    assert attrs["delay_minutes"] == 3.0
    assert attrs["cancelled"] is False
    assert attrs["next_running"] == attrs["estimated"]
    assert len(attrs["upcoming"]) == 20
    assert attrs["upcoming"][0] == {
        "time": attrs["estimated"],
        "scheduled": attrs["scheduled"],
        "destination": "University of Manitoba",
        "variant": "BLUE-1-U",
        "status": "delayed",
    }
    assert attrs[ATTR_ATTRIBUTION] == "Data provided by permission of Winnipeg Transit"
    assert attrs["friendly_name"] == "Stop 10641 – BLUE Next bus"

    status = hass.states.get(STATUS)
    assert status is not None
    assert status.state == "delayed"
    assert status.attributes["options"] == ["on_time", "delayed", "early", "cancelled", "no_service"]
    assert status.attributes["friendly_name"] == "Stop 10641 – BLUE Status"

    entity = er.async_get(hass).async_get(NEXT_BUS)
    assert entity is not None and entity.device_id is not None
    device = dr.async_get(hass).async_get(entity.device_id)
    assert device is not None
    assert device.identifiers == {("winnipeg_transit", "10641_BLUE")}
    assert device.name == "Stop 10641 – BLUE"
    assert device.manufacturer == "Winnipeg Transit"
    assert device.model == "Southbound Main at Broadway (Union Station)"


async def test_next_bus_state_is_estimated_time(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(
        SCHEDULE_URL,
        json=schedule_payload(scheduled_stop("2026-12-15T08:20:00", "2026-12-15T08:19:00")),
    )
    await _setup(hass, mock_entry)
    state = hass.states.get(NEXT_BUS)
    assert state is not None
    assert dt_util.parse_datetime(state.state) == dt_util.parse_datetime(
        state.attributes["estimated"]
    )
    assert hass.states.get(STATUS).state == "early"


async def test_cancelled_first_bus(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(
        SCHEDULE_URL,
        json=schedule_payload(
            scheduled_stop("2026-12-15T08:20:00", cancelled=True),
            scheduled_stop("2026-12-15T08:30:00", "2026-12-15T08:30:00"),
        ),
    )
    await _setup(hass, mock_entry)
    attrs = hass.states.get(NEXT_BUS).attributes
    assert attrs["cancelled"] is True
    assert attrs["next_running"].startswith("2026-12-15T08:30:00")
    assert hass.states.get(STATUS).state == "cancelled"


async def test_on_time(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(
        SCHEDULE_URL,
        json=schedule_payload(scheduled_stop("2026-12-15T08:20:00", "2026-12-15T08:20:30")),
    )
    await _setup(hass, mock_entry)
    assert hass.states.get(STATUS).state == "on_time"


async def test_no_service(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=schedule_payload())
    await _setup(hass, mock_entry)
    next_bus = hass.states.get(NEXT_BUS)
    assert next_bus.state == STATE_UNKNOWN
    assert next_bus.attributes["upcoming"] == []
    assert next_bus.attributes["next_running"] is None
    assert hass.states.get(STATUS).state == "no_service"


async def test_unavailable_when_api_fails(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)

    aioclient_mock.clear_requests()
    aioclient_mock.get(SCHEDULE_URL, status=500, text="Internal Server Error")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(NEXT_BUS).state == STATE_UNAVAILABLE
    assert hass.states.get(STATUS).state == STATE_UNAVAILABLE


async def test_setup_retry_when_api_down(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(SCHEDULE_URL, status=503, text="")
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.NOT_LOADED


async def test_bulky_attributes_not_recorded(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    """The per-minute schedule list must not be written to the recorder database."""
    from custom_components.winnipeg_transit.sensor import NextBusSensor

    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    entity = hass.data["entity_components"]["sensor"].get_entity(NEXT_BUS)
    assert isinstance(entity, NextBusSensor)
    assert {"upcoming", "next_running", "estimated", "delay_minutes", "bus_id"} <= (
        entity._state_info["unrecorded_attributes"]
    )
