"""Tests for the Winnipeg Transit API client."""
from __future__ import annotations

from datetime import datetime

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.winnipeg_transit.api import (
    InvalidApiKey,
    Route,
    StopNotFound,
    WinnipegTransitClient,
    WinnipegTransitError,
    format_time,
    parse_time,
)

from .conftest import (
    API_KEY,
    ROUTES_URL,
    SCHEDULE_URL,
    STOP_NAME,
    STATUS_URL,
    STOP_URL,
    WPG,
    load_fixture,
    schedule_payload,
    scheduled_stop,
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
