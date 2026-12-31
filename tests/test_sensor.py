"""Tests for entry setup and the two sensors."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ATTRIBUTION, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import (
    NOW,
    WPG,
    SCHEDULE_URL,
    load_fixture,
    schedule_payload,
    scheduled_stop,
    FakeAdvisoryApi,
    FakeStatusApi,
    service_advisory,
    stop_subentry,
)

NEXT_BUS = "sensor.stop_10641_blue_next_bus"
STATUS = "sensor.stop_10641_blue_status"
ADVISORIES = "sensor.stop_10641_blue_advisories"
SERVICE_STATUS = "sensor.winnipeg_transit_service_status"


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
    subentry_id = next(iter(mock_entry.subentries))
    assert device.config_entry_id == mock_entry.entry_id
    assert device.config_subentry_id == subentry_id


async def test_variant_stop_shows_only_its_destination(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    advisory_api: FakeAdvisoryApi,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    advisory_api.service = [service_advisory(title="BLUE detour", body="Detour on Main.")]
    entry = MockConfigEntry(
        domain="winnipeg_transit",
        title="Winnipeg Transit",
        version=2,
        data={"api_key": "test-api-key"},
        subentries_data=[stop_subentry(variant=("BLUE-1-S", "St. Norbert"))],
    )
    await _setup(hass, entry)

    next_bus = hass.states.get("sensor.stop_10641_blue_st_norbert_next_bus")
    assert next_bus is not None
    assert next_bus.attributes["scheduled"].startswith("2026-12-15T08:21:00")
    assert next_bus.attributes["destination"] == "St. Norbert"
    assert {u["variant"] for u in next_bus.attributes["upcoming"]} == {"BLUE-1-S"}
    assert next_bus.attributes["friendly_name"] == "Stop 10641 – BLUE → St. Norbert Next bus"
    assert hass.states.get("sensor.stop_10641_blue_st_norbert_status").state == "on_time"
    # Advisories still match on the route key.
    assert hass.states.get("sensor.stop_10641_blue_st_norbert_advisories").state == "1"
    entity = er.async_get(hass).async_get("sensor.stop_10641_blue_st_norbert_next_bus")
    assert entity is not None and entity.unique_id == "10641_BLUE-1-S_next_bus"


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


async def test_api_down_at_startup_loads_unavailable_then_recovers(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    """Review focus 2: the entry loads, sensors are unavailable, and the next poll recovers."""
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, status=503, text="")
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(NEXT_BUS).state == STATE_UNAVAILABLE

    aioclient_mock.clear_requests()
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "delayed"


async def test_two_stops_create_four_sensors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    entry = MockConfigEntry(
        domain="winnipeg_transit",
        title="Winnipeg Transit",
        version=2,
        data={"api_key": "test-api-key"},
        subentries_data=[stop_subentry(route="BLUE"), stop_subentry(route="FX2")],
    )
    await _setup(hass, entry)
    for entity_id in (
        NEXT_BUS,
        STATUS,
        "sensor.stop_10641_fx2_next_bus",
        "sensor.stop_10641_fx2_status",
    ):
        assert hass.states.get(entity_id) is not None, entity_id
    routes = sorted(
        url.query["route"] for _, url, _, _ in aioclient_mock.mock_calls if "route" in url.query
    )
    assert routes == ["BLUE", "FX2"]


async def test_one_broken_stop_does_not_affect_others(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Review focus 1."""
    freezer.move_to(NOW)
    gone_url = "https://api.winnipegtransit.com/v4/stops/99999/schedule.json"
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    aioclient_mock.get(gone_url, status=500, text="Stop Schedule Not Found")
    entry = MockConfigEntry(
        domain="winnipeg_transit",
        title="Winnipeg Transit",
        version=2,
        data={"api_key": "test-api-key"},
        subentries_data=[stop_subentry(), stop_subentry(stop=99999)],
    )
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(STATUS).state == "delayed"
    assert hass.states.get("sensor.stop_99999_blue_status").state == STATE_UNAVAILABLE


async def test_removing_a_stop_removes_its_entities(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    """Review focus 4."""
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    subentry_id = next(iter(mock_entry.subentries))

    assert hass.config_entries.async_remove_subentry(mock_entry, subentry_id)
    await hass.async_block_till_done()

    assert er.async_get(hass).async_get(NEXT_BUS) is None
    assert er.async_get(hass).async_get(ADVISORIES) is None
    assert hass.states.get(NEXT_BUS) is None
    assert (
        dr.async_get(hass).async_get_device_by_identifier(
            ("winnipeg_transit", "10641_BLUE"), mock_entry.entry_id
        )
        is None
    )
    assert mock_entry.state is ConfigEntryState.LOADED


async def test_version_1_entry_refuses_to_load(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    old = MockConfigEntry(
        domain="winnipeg_transit",
        title="Stop 10641 – BLUE",
        version=1,
        data={"api_key": "test-api-key", "stop_number": 10641},
    )
    old.add_to_hass(hass)
    await hass.config_entries.async_setup(old.entry_id)
    await hass.async_block_till_done()
    assert old.state is ConfigEntryState.MIGRATION_ERROR
    assert "Remove the integration and add it again" in caplog.text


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


async def test_advisories_zero_when_nothing_matches(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    advisory_api: FakeAdvisoryApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    advisory_api.service = [service_advisory()]  # routes D17, 43, 881; stops 10164/10165
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    state = hass.states.get(ADVISORIES)
    assert state is not None
    assert state.state == "0"
    assert state.attributes["advisories"] == []
    assert state.attributes["friendly_name"] == "Stop 10641 – BLUE Advisories"
    assert state.attributes[ATTR_ATTRIBUTION] == "Data provided by permission of Winnipeg Transit"


async def test_advisories_count_and_attributes(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    advisory_api: FakeAdvisoryApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    advisory_api.service = [
        service_advisory(),
        service_advisory(key=7000, priority=2, title="(DEC 14/26) BLUE detour", body="Use stop 10650."),
    ]
    advisory_api.system = [{"key": 1, "message": "Reduced service due to snow"}]
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)

    state = hass.states.get(ADVISORIES)
    assert state.state == "2"
    assert state.attributes["advisories"] == [
        {
            "title": "Reduced service due to snow",
            "body": "",
            "priority": None,
            "category": None,
            "updated_at": None,
            "type": "system_message",
            "matched_by": "system",
        },
        {
            "title": "(DEC 14/26) BLUE detour",
            "body": "Use stop 10650.",
            "priority": 2,
            "category": "Transit",
            # Offset from the tz database (UTC-5 from late 2026 in tzdata 2026f+), not hard-coded.
            "updated_at": datetime(2026, 12, 7, 8, 20, 6, tzinfo=WPG).isoformat(),
            "type": "service_advisory",
            "matched_by": "route",
        },
    ]
    entity = er.async_get(hass).async_get(ADVISORIES)
    assert entity.unique_id == "10641_BLUE_advisories"
    next_bus = er.async_get(hass).async_get(NEXT_BUS)
    assert entity.device_id == next_bus.device_id


async def test_advisories_unavailable_when_fetch_fails_but_buses_work(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    advisory_api: FakeAdvisoryApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    """Review focus 1: never 0 when we don't know."""
    freezer.move_to(NOW)
    advisory_api.status, advisory_api.text = 503, ""
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(ADVISORIES).state == STATE_UNAVAILABLE
    assert hass.states.get(STATUS).state == "delayed"

    advisory_api.status = 200
    advisory_api.service = [service_advisory(title="BLUE detour")]
    freezer.tick(timedelta(minutes=10, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ADVISORIES).state == "1"


async def test_advisories_fetched_once_for_two_stops(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    entry = MockConfigEntry(
        domain="winnipeg_transit",
        title="Winnipeg Transit",
        version=2,
        data={"api_key": "test-api-key"},
        subentries_data=[stop_subentry(route="BLUE"), stop_subentry(route="FX2")],
    )
    await _setup(hass, entry)
    assert hass.states.get("sensor.stop_10641_fx2_advisories") is not None
    paths = [url.path for _, url, _, _ in aioclient_mock.mock_calls]
    assert paths.count("/v4/service-advisories.json") == 1
    assert paths.count("/v4/system-messages.json") == 1


async def test_advisories_attribute_not_recorded(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    from custom_components.winnipeg_transit.sensor import AdvisoriesSensor

    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    entity = hass.data["entity_components"]["sensor"].get_entity(ADVISORIES)
    assert isinstance(entity, AdvisoriesSensor)
    assert "advisories" in entity._state_info["unrecorded_attributes"]


async def test_service_status_once_per_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """One sensor on its own device, however many stops there are."""
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    entry = MockConfigEntry(
        domain="winnipeg_transit",
        title="Winnipeg Transit",
        version=2,
        data={"api_key": "test-api-key"},
        subentries_data=[stop_subentry(route="BLUE"), stop_subentry(route="FX2")],
    )
    await _setup(hass, entry)
    state = hass.states.get(SERVICE_STATUS)
    assert state is not None
    assert state.state == "regular"
    assert state.attributes["message"] == "Winnipeg Transit is currently operating regular service"
    assert state.attributes["friendly_name"] == "Winnipeg Transit Service status"
    assert state.attributes[ATTR_ATTRIBUTION] == "Data provided by permission of Winnipeg Transit"

    registry = er.async_get(hass)
    entity = registry.async_get(SERVICE_STATUS)
    assert entity.unique_id == f"{entry.entry_id}_service_status"
    assert entity.config_subentry_id is None
    assert entity.device_id != registry.async_get(NEXT_BUS).device_id
    paths = [url.path for _, url, _, _ in aioclient_mock.mock_calls]
    assert paths.count("/v4/statuses.json") == 1


async def test_service_status_failure_is_isolated_and_recovers(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status_api: FakeStatusApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    status_api.status = 503
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    assert hass.states.get(SERVICE_STATUS).state == STATE_UNAVAILABLE
    assert hass.states.get(ADVISORIES).state == "0"
    assert hass.states.get(STATUS).state == "delayed"

    status_api.status = 200
    status_api.statuses = [{"name": "schedule", "value": "snow", "message": "Reduced service"}]
    freezer.tick(timedelta(minutes=10, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(SERVICE_STATUS)
    assert state.state == "snow"  # a value we have never seen still shows
    assert state.attributes["message"] == "Reduced service"


async def test_service_status_survives_advisory_failure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    advisory_api: FakeAdvisoryApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    advisory_api.status = 503
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    assert hass.states.get(ADVISORIES).state == STATE_UNAVAILABLE
    assert hass.states.get(SERVICE_STATUS).state == "regular"


async def test_service_status_invalid_key_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status_api: FakeStatusApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    status_api.status, status_api.text = 500, "Invalid API Key"
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    await _setup(hass, mock_entry)
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]
