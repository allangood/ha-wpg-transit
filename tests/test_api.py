"""Tests for the Winnipeg Transit API client."""
from __future__ import annotations

from datetime import datetime
from typing import Any

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.winnipeg_transit.api import (
    KIND_SERVICE_ADVISORY,
    KIND_SYSTEM_MESSAGE,
    Advisory,
    ServiceStatus,
    InvalidApiKey,
    Route,
    StopNotFound,
    Variant,
    WinnipegTransitClient,
    WinnipegTransitError,
    format_time,
    parse_time,
)

from .conftest import (
    API_KEY,
    SERVICE_ADVISORIES_URL,
    SYSTEM_MESSAGES_URL,
    FakeAdvisoryApi,
    FakeStatusApi,
    ROUTES_URL,
    SCHEDULE_URL,
    STOP_NAME,
    STATUS_URL,
    STOP_URL,
    VARIANTS_URL,
    WPG,
    load_fixture,
    schedule_payload,
    scheduled_stop,
    service_advisory,
)


def _client(hass: HomeAssistant) -> WinnipegTransitClient:
    return WinnipegTransitClient(async_get_clientsession(hass), API_KEY)


def test_parse_and_format_time() -> None:
    parsed = parse_time("2026-12-15T08:15:00")
    assert parsed == datetime(2026, 12, 15, 8, 15, tzinfo=WPG)
    assert format_time(parsed) == "2026-12-15T08:15:00"


@pytest.mark.parametrize(
    ("name", "number", "label"),
    [
        ("BLUE", "BLUE", "BLUE"),
        ("Route FX2 Main - St. Mary's", "FX2", "FX2 Main - St. Mary's"),
        ("", "D14", "D14"),
    ],
)
def test_route_label(name: str, number: str, label: str) -> None:
    assert Route(key=number, number=number, name=name).label == label


async def test_get_stop(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    stop = await _client(hass).async_get_stop(10641)
    assert stop.number == 10641
    assert stop.name == STOP_NAME
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["api-key"] == API_KEY
    assert url.query["json-camel-case"] == "true"


async def test_get_routes(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(ROUTES_URL, json=load_fixture("routes.json"))
    routes = await _client(hass).async_get_routes(10641)
    assert [r.key for r in routes] == ["BLUE", "D14", "D15", "FX2", "FX3"]
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["stop"] == "10641"


async def test_get_variants_live_fixture(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(VARIANTS_URL, json=load_fixture("variants.json"))
    variants = await _client(hass).async_get_variants(10641)
    assert Variant(key="BLUE-1-U", name="University of Manitoba") in variants
    assert Variant(key="BLUE-1-S", name="St. Norbert") in variants
    assert Variant(key="W311-0", name=None) in variants  # name missing in the live data
    assert len(variants) == 11
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["stop"] == "10641"


@pytest.mark.parametrize(
    ("key", "route_key"), [("BLUE-1-U", "BLUE"), ("FX2-1-V", "FX2"), ("W311-0", "W311")]
)
def test_variant_route_key(key: str, route_key: str) -> None:
    assert Variant(key=key, name=None).route_key == route_key


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {"variants": {"key": "BLUE-1-S", "name": "St. Norbert"}},  # one item as an object
            [Variant(key="BLUE-1-S", name="St. Norbert")],
        ),
        ({"variants": None}, []),
        ({}, []),
        ({"variants": [{"key": "BLUE-1-S", "name": "  "}]}, [Variant(key="BLUE-1-S", name=None)]),
    ],
)
async def test_get_variants_shapes(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, payload: dict, expected: list
) -> None:
    aioclient_mock.get(VARIANTS_URL, json=payload)
    assert await _client(hass).async_get_variants(10641) == expected


async def test_get_variants_bad_shape(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(VARIANTS_URL, json={"variants": [{"name": "no key"}]})
    with pytest.raises(WinnipegTransitError):
        await _client(hass).async_get_variants(10641)


async def test_get_departures_live_fixture(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    start = datetime(2026, 12, 15, 7, 59, tzinfo=WPG)
    end = datetime(2026, 12, 15, 9, 14, tzinfo=WPG)
    departures = await _client(hass).async_get_departures(10641, "BLUE", start, end)

    assert len(departures) == 20
    first = departures[0]
    assert first.scheduled == datetime(2026, 12, 15, 8, 15, tzinfo=WPG)
    assert first.estimated == datetime(2026, 12, 15, 8, 18, 2, tzinfo=WPG)
    assert first.effective == first.estimated
    assert first.delay_seconds == 182
    assert first.delay_minutes == 3.0
    assert first.cancelled is False
    assert first.variant_key == "BLUE-1-U"
    assert first.destination == "University of Manitoba"
    assert first.bus_id == 776

    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["route"] == "BLUE"
    assert url.query["start"] == "2026-12-15T07:59:00"
    assert url.query["end"] == "2026-12-15T09:14:00"


async def test_departure_without_estimate_or_bus(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        SCHEDULE_URL,
        json=schedule_payload(scheduled_stop("2026-12-15T08:30:00", bus=None, cancelled=True)),
    )
    now = datetime(2026, 12, 15, 8, 14, tzinfo=WPG)
    (dep,) = await _client(hass).async_get_departures(10641, "BLUE", now, now)
    assert dep.estimated is None
    assert dep.effective == dep.scheduled
    assert dep.delay_minutes == 0
    assert dep.bus_id is None
    assert dep.cancelled is True


async def test_single_scheduled_stop_as_object(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Review focus 1: XML-to-JSON may collapse one-item lists into objects."""
    payload = schedule_payload(scheduled_stop("2026-12-15T08:30:00"))
    route_schedule = payload["stopSchedule"]["routeSchedules"][0]
    route_schedule["scheduledStops"] = route_schedule["scheduledStops"][0]
    payload["stopSchedule"]["routeSchedules"] = route_schedule
    aioclient_mock.get(SCHEDULE_URL, json=payload)
    now = datetime(2026, 12, 15, 8, 14, tzinfo=WPG)
    departures = await _client(hass).async_get_departures(10641, "BLUE", now, now)
    assert len(departures) == 1


async def test_empty_schedule(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    payload = schedule_payload()
    payload["stopSchedule"]["routeSchedules"] = []
    aioclient_mock.get(SCHEDULE_URL, json=payload)
    now = datetime(2026, 12, 15, 8, 14, tzinfo=WPG)
    assert await _client(hass).async_get_departures(10641, "BLUE", now, now) == []


@pytest.mark.parametrize(
    ("status", "body", "exception"),
    [
        (500, "Invalid API Key", InvalidApiKey),
        (404, "Stop Not Found", StopNotFound),
        (500, "Stop Schedule Not Found", StopNotFound),
        (500, "Internal Server Error", WinnipegTransitError),
        (503, "", WinnipegTransitError),
        (200, "<html>maintenance</html>", WinnipegTransitError),  # review focus 3
    ],
)
async def test_error_bodies(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    body: str,
    exception: type[Exception],
) -> None:
    aioclient_mock.get(STOP_URL, status=status, text=body)
    with pytest.raises(exception):
        await _client(hass).async_get_stop(10641)


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError(),  # review focus 4
        aiohttp.ClientError(f"Cannot connect to {STOP_URL}?api-key={API_KEY}"),  # focus 5
    ],
)
async def test_transport_errors_hide_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, exc: Exception
) -> None:
    aioclient_mock.get(STOP_URL, exc=exc)
    with pytest.raises(WinnipegTransitError) as err:
        await _client(hass).async_get_stop(10641)
    assert API_KEY not in str(err.value)
    assert err.value.__cause__ is None
    assert err.value.__suppress_context__ is True


async def test_unexpected_json_shape(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STOP_URL, json={"something": "else"})
    with pytest.raises(WinnipegTransitError):
        await _client(hass).async_get_stop(10641)


async def test_validate_key_ok(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(
        STATUS_URL,
        json={"status": {"name": "schedule", "value": "regular"}, "queryTime": "2026-12-15T08:14:00"},
    )
    await _client(hass).async_validate_key()
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["api-key"] == API_KEY


@pytest.mark.parametrize(
    ("mock_kwargs", "exception"),
    [
        ({"status": 500, "text": "Invalid API Key"}, InvalidApiKey),
        ({"status": 503, "text": ""}, WinnipegTransitError),
        ({"exc": TimeoutError()}, WinnipegTransitError),
    ],
)
async def test_validate_key_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_kwargs: dict,
    exception: type[Exception],
) -> None:
    aioclient_mock.get(STATUS_URL, **mock_kwargs)
    with pytest.raises(exception):
        await _client(hass).async_validate_key()


async def test_service_advisories_live_fixture(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, advisory_api: FakeAdvisoryApi
) -> None:
    advisory_api.service = load_fixture("service_advisories.json")["serviceAdvisories"]
    advisories = await _client(hass).async_get_service_advisories()
    assert len(advisories) == 1
    first = advisories[0]
    assert first.kind == KIND_SERVICE_ADVISORY
    assert first.key == "6372"
    assert first.priority == 3
    assert first.title.startswith("(DEC 7/26)")
    assert "21020" in first.body
    assert first.updated_at == datetime(2026, 12, 7, 8, 20, 6, tzinfo=WPG)
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.path == "/v4/service-advisories.json"
    assert url.query["api-key"] == API_KEY


async def test_service_advisory_fields(hass: HomeAssistant, advisory_api: FakeAdvisoryApi) -> None:
    advisory_api.service = [service_advisory()]
    [advisory] = await _client(hass).async_get_service_advisories()
    assert advisory == Advisory(
        key="6372",
        kind=KIND_SERVICE_ADVISORY,
        title="(DEC 7/26) SB King Edward to WB Notre Dame blocked - routes D17, 43, 881",
        body="Buses are detoured. Stops 10164 and 10165 are not served.",
        priority=3,
        category="Transit",
        updated_at=datetime(2026, 12, 7, 8, 20, 6, tzinfo=WPG),
    )


async def test_service_advisory_minimal_fields(
    hass: HomeAssistant, advisory_api: FakeAdvisoryApi
) -> None:
    """Review focus 5: only key and title present."""
    advisory_api.service = [{"key": 1, "title": "Detour"}]
    [advisory] = await _client(hass).async_get_service_advisories()
    assert advisory.body == ""
    assert advisory.priority is None
    assert advisory.category is None
    assert advisory.updated_at is None


@pytest.mark.parametrize(
    ("value", "count"),
    [({"key": 1, "title": "One"}, 1), (None, 0), ([], 0)],
)
async def test_service_advisories_single_object_and_null(
    hass: HomeAssistant, advisory_api: FakeAdvisoryApi, value: Any, count: int
) -> None:
    """Review focus 4."""
    advisory_api.service = value
    assert len(await _client(hass).async_get_service_advisories()) == count


async def test_service_advisories_bad_shape(hass: HomeAssistant, advisory_api: FakeAdvisoryApi) -> None:
    advisory_api.service = [{"priority": 1}]
    with pytest.raises(WinnipegTransitError, match="Unexpected service advisories response"):
        await _client(hass).async_get_service_advisories()


async def test_service_advisories_invalid_key(
    hass: HomeAssistant, advisory_api: FakeAdvisoryApi
) -> None:
    advisory_api.status, advisory_api.text = 500, "Invalid API Key"
    with pytest.raises(InvalidApiKey):
        await _client(hass).async_get_service_advisories()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"key": 7, "title": "Snow", "message": "Reduced service today"}, ("7", "Snow", "Reduced service today")),
        ({"message": "Reduced service today"}, ("0", "Reduced service today", "")),
        ({"text": "Detours city-wide", "description": "Detours city-wide"}, ("0", "Detours city-wide", "")),
    ],
)
async def test_system_messages_shapes(
    hass: HomeAssistant, advisory_api: FakeAdvisoryApi, raw: dict, expected: tuple
) -> None:
    """Unverified shape: parse whichever text field is present."""
    advisory_api.system = [raw]
    [message] = await _client(hass).async_get_system_messages()
    assert message.kind == KIND_SYSTEM_MESSAGE
    assert (message.key, message.title, message.body) == expected


async def test_system_messages_empty_and_textless(
    hass: HomeAssistant, advisory_api: FakeAdvisoryApi
) -> None:
    advisory_api.system = [{"key": 3}, {"key": 4, "message": "  "}]
    assert await _client(hass).async_get_system_messages() == []
    advisory_api.system = []
    assert await _client(hass).async_get_system_messages() == []


@pytest.mark.parametrize("payload", [{}, {"queryTime": "2026-12-15T10:52:40"}])
async def test_missing_lists_are_empty(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, payload: dict
) -> None:
    """Final review Important 2: XML-derived JSON may omit an empty list entirely."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(SERVICE_ADVISORIES_URL, json=payload)
    aioclient_mock.get(SYSTEM_MESSAGES_URL, json=payload)
    client = _client(hass)
    assert await client.async_get_service_advisories() == []
    assert await client.async_get_system_messages() == []


async def test_service_status_live_fixture(hass: HomeAssistant, status_api: FakeStatusApi) -> None:
    assert await _client(hass).async_get_service_status() == ServiceStatus(
        value="regular", message="Winnipeg Transit is currently operating regular service"
    )


async def test_service_status_single_object_without_message(
    hass: HomeAssistant, status_api: FakeStatusApi
) -> None:
    status_api.statuses = {"name": "schedule", "value": "holiday"}
    assert await _client(hass).async_get_service_status() == ServiceStatus("holiday", None)


@pytest.mark.parametrize(
    "statuses",
    [
        None,
        [],
        ["text"],
        [{"name": "omnibus", "value": "normal"}],
        [{"name": "schedule"}],
        [{"name": "schedule", "value": " "}],
    ],
)
async def test_service_status_bad_shape(
    hass: HomeAssistant, status_api: FakeStatusApi, statuses: Any
) -> None:
    status_api.statuses = statuses
    with pytest.raises(WinnipegTransitError, match="Unexpected statuses response"):
        await _client(hass).async_get_service_status()


async def test_service_status_invalid_key(hass: HomeAssistant, status_api: FakeStatusApi) -> None:
    status_api.status, status_api.text = 500, "Invalid API Key"
    with pytest.raises(InvalidApiKey):
        await _client(hass).async_get_service_status()
