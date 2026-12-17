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

from custom_components.winnipeg_transit.api import Advisory, Departure, WinnipegTransitClient
from custom_components.winnipeg_transit.coordinator import (
    AdvisoryCoordinator,
    MatchedAdvisory,
    advisories_for_stop,
    mentions,
    WinnipegTransitCoordinator,
    build_schedule,
    departure_status,
)

from .conftest import (
    API_KEY,
    NOW,
    SCHEDULE_URL,
    WPG,
    FakeAdvisoryApi,
    load_fixture,
    service_advisory,
    stop_subentry,
)


def dep(
    scheduled: str,
    estimated: str | None = None,
    *,
    cancelled: bool = False,
    key: str | None = None,
    variant: str = "BLUE-1-U",
) -> Departure:
    """Departure on 2026-12-15; times as 'HH:MM' or 'HH:MM:SS'."""

    def t(value: str) -> datetime:
        return datetime.fromisoformat(f"2026-12-15T{value}").replace(tzinfo=WPG)

    return Departure(
        key=key or scheduled,
        scheduled=t(scheduled),
        estimated=t(estimated) if estimated else None,
        cancelled=cancelled,
        variant_key=variant,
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


def test_build_schedule_filters_variant() -> None:
    departures = [
        dep("08:20", key="u1"),
        dep("08:22", key="s1", variant="BLUE-1-S"),
        dep("08:30", key="u2"),
        dep("08:40", key="s2", variant="BLUE-1-S"),
    ]
    data = build_schedule(departures, NOW, variant_key="BLUE-1-S")
    assert [d.key for d in data.departures] == ["s1", "s2"]
    assert data.first is not None and data.first.key == "s1"
    # No variant: every departure on the route, as before.
    assert len(build_schedule(departures, NOW).departures) == 4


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


async def test_coordinator_follows_one_variant(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """The API ignores a variant filter: ask for the route, keep only the variant."""
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    entry = MockConfigEntry(
        domain="winnipeg_transit",
        version=2,
        data={"api_key": API_KEY},
        subentries_data=[stop_subentry(variant=("BLUE-1-S", "St. Norbert"))],
    )
    coordinator = await _coordinator(hass, entry)
    data = await coordinator._async_update_data()

    assert {d.variant_key for d in data.departures} == {"BLUE-1-S"}
    assert data.first is not None
    assert data.first.scheduled == datetime(2026, 12, 15, 8, 21, tzinfo=WPG)
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["route"] == "BLUE"
    assert "variant" not in url.query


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


def adv(
    title: str,
    body: str = "",
    *,
    kind: str = "service_advisory",
    priority: int | None = 3,
    updated: str | None = "2026-12-07T08:00:00",
    key: str | None = None,
) -> Advisory:
    return Advisory(
        key=key or title,
        kind=kind,
        title=title,
        body=body,
        priority=priority,
        category="Transit",
        updated_at=datetime.fromisoformat(updated).replace(tzinfo=WPG) if updated else None,
    )


@pytest.mark.parametrize(
    ("text", "token", "expected"),
    [
        ("routes D17, 43, 11 detoured", "11", True),
        ("Route 11.", "11", True),
        ("(11) detour", "11", True),
        ("Starting at 11:00 buses", "11", False),
        ("Closed until 11/26", "11", False),
        ("1100 Portage Ave", "11", False),
        ("route D11 only", "11", False),
        ("about 11.5 km", "11", False),
        ("stops 5-11 closed", "11", False),
        ("Blue line detour", "BLUE", True),
        ("BLUE.", "BLUE", True),
        ("variant BLUE-1-U only", "BLUE", False),
        ("BLUELINE", "BLUE", False),
        ("Stop 10641 closed", "10641", True),
        ("Stop 106412 closed", "10641", False),
    ],
)
def test_mentions(text: str, token: str, expected: bool) -> None:
    """Review focus 3."""
    assert mentions(text, token) is expected


def test_date_tag_is_ignored() -> None:
    """'(DEC 7/26)' and '(JAN 11)' must not match routes 7 / 11."""
    items = [adv("(DEC 7/26) Main St closed"), adv("(JAN 11) Portage closed")]
    assert advisories_for_stop(items, 10641, "7") == []
    assert advisories_for_stop(items, 10641, "11") == []


def test_matching_rules_and_matched_by() -> None:
    system = adv("Reduced service", kind="system_message", priority=None)
    by_route = adv("(DEC 7/26) Detour - routes BLUE, 43")
    by_stop = adv("Stop closure", "Stop 10641 is not served.")
    both = adv("Blue detour", "Stop 10641 moved")
    other = adv("Route 43 detour", "Stop 10165 closed")
    result = advisories_for_stop([other, by_route, by_stop, both, system], 10641, "BLUE")
    got = {m.advisory.title: m.matched_by for m in result}
    assert got == {
        "Reduced service": "system",
        "(DEC 7/26) Detour - routes BLUE, 43": "route",
        "Stop closure": "stop",
        "Blue detour": "stop",
    }


def test_system_messages_match_every_stop() -> None:
    system = adv("Snow day", kind="system_message", priority=None)
    assert advisories_for_stop([system], 99999, "FX2") == [MatchedAdvisory(system, "system")]


def test_ordering() -> None:
    """System first, then priority ascending (None last), then newest first. Review focus 5."""
    p3_old = adv("BLUE a", priority=3, updated="2026-12-01T00:00:00")
    p3_new = adv("BLUE b", priority=3, updated="2026-12-10T00:00:00")
    p1 = adv("BLUE c", priority=1, updated="2026-11-01T00:00:00")
    none = adv("BLUE d", priority=None, updated=None)
    p3_undated = adv("BLUE e", priority=3, updated=None)
    system = adv("System", kind="system_message", priority=None, updated=None)
    result = advisories_for_stop([none, p3_old, p3_undated, system, p3_new, p1], 10641, "BLUE")
    assert [m.advisory.title for m in result] == [
        "System", "BLUE c", "BLUE b", "BLUE a", "BLUE e", "BLUE d"
    ]


def test_no_advisories() -> None:
    assert advisories_for_stop([], 10641, "BLUE") == []


async def _advisory_coordinator(hass: HomeAssistant, entry: MockConfigEntry) -> AdvisoryCoordinator:
    entry.add_to_hass(hass)
    client = WinnipegTransitClient(async_get_clientsession(hass), API_KEY)
    return AdvisoryCoordinator(hass, entry, client)


async def test_advisory_coordinator_merges_both_endpoints(
    hass: HomeAssistant, advisory_api: FakeAdvisoryApi, mock_entry: MockConfigEntry
) -> None:
    advisory_api.service = [service_advisory()]
    advisory_api.system = [{"key": 1, "message": "Snow day"}]
    coordinator = await _advisory_coordinator(hass, mock_entry)
    data = await coordinator._async_update_data()
    assert coordinator.update_interval == timedelta(minutes=10)
    assert [(a.kind, a.key) for a in data] == [("service_advisory", "6372"), ("system_message", "1")]


async def test_advisory_coordinator_invalid_key(
    hass: HomeAssistant, advisory_api: FakeAdvisoryApi, mock_entry: MockConfigEntry
) -> None:
    advisory_api.status, advisory_api.text = 500, "Invalid API Key"
    coordinator = await _advisory_coordinator(hass, mock_entry)
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_advisory_coordinator_other_error(
    hass: HomeAssistant, advisory_api: FakeAdvisoryApi, mock_entry: MockConfigEntry
) -> None:
    advisory_api.status, advisory_api.text = 503, ""
    coordinator = await _advisory_coordinator(hass, mock_entry)
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


@pytest.mark.parametrize(
    "body",
    [
        "As of Dec 11, 2026 09:00, routes D17 and 43 are under the effects of a detour.",
        "Starting Dec. 11 buses on route 43 will detour.",
        "From December 11th until further notice, route 43 detours.",
        "Until Jan 11 2027, route 43 detours.",
    ],
)
def test_dates_in_body_do_not_match_routes(body: str) -> None:
    """Final review Important 1: a month-day date in the body must not match route 11."""
    assert advisories_for_stop([adv("Detour", body)], 10641, "11") == []
    assert [m.matched_by for m in advisories_for_stop([adv("Detour", body)], 10641, "43")] == ["route"]
