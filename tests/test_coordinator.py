"""Tests for schedule windowing, status rules and the coordinator."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.winnipeg_transit.api import Departure, WinnipegTransitClient
from custom_components.winnipeg_transit.coordinator import (
    WinnipegTransitCoordinator,
    build_schedule,
    departure_status,
)

from .conftest import API_KEY, NOW, SCHEDULE_URL, WPG, load_fixture


def dep(
    scheduled: str,
    estimated: str | None = None,
    *,
    cancelled: bool = False,
    key: str | None = None,
) -> Departure:
    """Departure on 2026-12-15; times as 'HH:MM' or 'HH:MM:SS'."""

    def t(value: str) -> datetime:
        return datetime.fromisoformat(f"2026-12-15T{value}").replace(tzinfo=WPG)

    return Departure(
        key=key or scheduled,
        scheduled=t(scheduled),
        estimated=t(estimated) if estimated else None,
        cancelled=cancelled,
        variant_key="BLUE-1-U",
        destination="University of Manitoba",
        bus_id=1,
    )


@pytest.mark.parametrize(
    ("departure", "status"),
    [
        (None, "no_service"),
        (dep("08:20", "08:25", cancelled=True), "cancelled"),
        (dep("08:20", "08:21"), "delayed"),
        (dep("08:20", "08:20:59"), "on_time"),
        (dep("08:20", "08:19:01"), "on_time"),
        (dep("08:20", "08:19"), "early"),
        (dep("08:20"), "on_time"),
    ],
)
def test_departure_status(departure: Departure | None, status: str) -> None:
    assert departure_status(departure) == status


def test_build_schedule_window_and_order() -> None:
    departures = [
        dep("08:10", "08:16", key="late"),  # scheduled before now, still coming: kept
        dep("08:12", "08:12", key="gone"),  # already left: dropped
        dep("08:15", "08:18", key="a"),
        dep("08:17", key="b"),
        dep("09:14", key="edge"),  # exactly now + 60 min: kept
        dep("09:20", key="beyond"),  # past the window: dropped
    ]
    data = build_schedule(departures, NOW)
    assert [d.key for d in data.departures] == ["late", "b", "a", "edge"]
    assert data.first is not None and data.first.key == "late"
    assert data.next_running is data.first


def test_build_schedule_cancelled_first() -> None:
    data = build_schedule([dep("08:20", cancelled=True, key="x"), dep("08:30", key="y")], NOW)
    assert data.first is not None and data.first.key == "x"
    assert data.next_running is not None and data.next_running.key == "y"


def test_build_schedule_empty() -> None:
    data = build_schedule([], NOW)
    assert data.departures == []
    assert data.first is None
    assert data.next_running is None


def test_build_schedule_live_fixture_order() -> None:
    """The 08:53 bus estimated at 09:00:55 must sort after the 08:55 and 08:59 buses."""
    raw_stops = load_fixture("schedule_blue.json")["stopSchedule"]["routeSchedules"][0][
        "scheduledStops"
    ]
    departures = [
        Departure(
            key=r["key"],
            scheduled=datetime.fromisoformat(r["times"]["departure"]["scheduled"]).replace(tzinfo=WPG),
            estimated=datetime.fromisoformat(r["times"]["departure"]["estimated"]).replace(tzinfo=WPG),
            cancelled=False,
            variant_key=r["variant"]["key"],
            destination=r["variant"]["name"],
            bus_id=r["bus"]["key"],
        )
        for r in raw_stops
    ]
    data = build_schedule(departures, NOW)
    times = [d.effective.strftime("%H:%M:%S") for d in data.departures]
    assert times == sorted(times)
    assert times.index("09:00:55") > times.index("08:59:00")


async def _coordinator(hass: HomeAssistant, entry: MockConfigEntry) -> WinnipegTransitCoordinator:
    entry.add_to_hass(hass)
    subentry = next(iter(entry.subentries.values()))
    client = WinnipegTransitClient(async_get_clientsession(hass), API_KEY)
    return WinnipegTransitCoordinator(hass, entry, subentry, client)


async def test_coordinator_update(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    coordinator = await _coordinator(hass, mock_entry)
    data = await coordinator._async_update_data()

    assert coordinator.update_interval == timedelta(seconds=60)
    assert data.first is not None
    assert data.first.scheduled == datetime(2026, 12, 15, 8, 15, tzinfo=WPG)
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["route"] == "BLUE"
    assert url.query["start"] == "2026-12-15T07:59:00"
    assert url.query["end"] == "2026-12-15T09:14:00"


async def test_coordinator_window_crosses_midnight(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    """Review focus 2."""
    freezer.move_to(datetime(2026, 12, 15, 23, 30, tzinfo=WPG))
    aioclient_mock.get(SCHEDULE_URL, json={"stopSchedule": {"routeSchedules": []}})
    coordinator = await _coordinator(hass, mock_entry)
    await coordinator._async_update_data()
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["start"] == "2026-12-15T23:15:00"
    assert url.query["end"] == "2026-12-16T00:30:00"


async def test_coordinator_invalid_key_raises_auth_failed(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(SCHEDULE_URL, status=500, text="Invalid API Key")
    coordinator = await _coordinator(hass, mock_entry)
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_coordinator_other_error_raises_update_failed(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(SCHEDULE_URL, status=500, text="Internal Server Error")
    coordinator = await _coordinator(hass, mock_entry)
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
