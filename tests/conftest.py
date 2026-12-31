"""Shared fixtures and payload builders."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_API_KEY
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.winnipeg_transit.const import (
    CONF_ROUTE_KEY,
    CONF_ROUTE_NUMBER,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    CONF_VARIANT_KEY,
    CONF_VARIANT_NAME,
    DOMAIN,
)

FIXTURES = Path(__file__).parent / "fixtures"
API_KEY = "test-api-key"
BASE = "https://api.winnipegtransit.com/v4"
STOP_URL = f"{BASE}/stops/10641.json"
ROUTES_URL = f"{BASE}/routes.json"
VARIANTS_URL = f"{BASE}/variants.json"
SCHEDULE_URL = f"{BASE}/stops/10641/schedule.json"
STATUS_URL = f"{BASE}/statuses/schedule.json"
SERVICE_ADVISORIES_URL = f"{BASE}/service-advisories.json"
SYSTEM_MESSAGES_URL = f"{BASE}/system-messages.json"
STATUSES_URL = f"{BASE}/statuses.json"
HOLIDAYS_URL = f"{BASE}/holidays.json"
STOP_NAME = "Southbound Main at Broadway (Union Station)"
WPG = ZoneInfo("America/Winnipeg")
NOW = datetime(2026, 12, 15, 8, 14, 0, tzinfo=WPG)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load custom_components/ in every test."""


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def scheduled_stop(
    scheduled: str,
    estimated: str | None = None,
    *,
    cancelled: bool = False,
    variant: tuple[str, str] = ("BLUE-1-U", "University of Manitoba"),
    bus: int | None = 776,
) -> dict[str, Any]:
    """Build one scheduledStop in the v4 camelCase shape. Times are 'YYYY-mm-ddTHH:MM:SS'."""
    times: dict[str, str] = {"scheduled": scheduled}
    if estimated is not None:
        times["estimated"] = estimated
    raw: dict[str, Any] = {
        "key": f"trip-{scheduled}",
        "tripKey": 1,
        "cancelled": "true" if cancelled else "false",
        "times": {"arrival": dict(times), "departure": dict(times)},
        "variant": {"key": variant[0], "name": variant[1]},
    }
    if bus is not None:
        raw["bus"] = {"key": bus, "bikeRack": "false", "wifi": "false"}
    return raw


def schedule_payload(*stops: dict[str, Any]) -> dict[str, Any]:
    """Wrap scheduled stops in a stop-schedule response for route BLUE."""
    return {
        "stopSchedule": {
            "stop": {"key": 10641, "number": 10641, "name": STOP_NAME},
            "routeSchedules": [
                {
                    "route": {"key": "BLUE", "number": "BLUE", "name": "BLUE"},
                    "scheduledStops": list(stops),
                }
            ],
        },
        "queryTime": "2026-12-15T08:14:00",
    }


def stop_subentry(
    stop: int = 10641, route: str = "BLUE", variant: tuple[str, str] | None = None
) -> ConfigSubentryData:
    """A stop subentry for any destination, or for one variant (key, name)."""
    data: dict[str, Any] = {
        CONF_STOP_NUMBER: stop,
        CONF_STOP_NAME: STOP_NAME,
        CONF_ROUTE_KEY: route,
        CONF_ROUTE_NUMBER: route,
    }
    title, unique_id = f"Stop {stop} – {route}", f"{stop}_{route}"
    if variant is not None:
        data[CONF_VARIANT_KEY], data[CONF_VARIANT_NAME] = variant
        title, unique_id = f"{title} → {variant[1]}", f"{stop}_{variant[0]}"
    return ConfigSubentryData(
        subentry_type="stop", title=title, unique_id=unique_id, data=data
    )


@pytest.fixture
def mock_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Winnipeg Transit",
        version=2,
        data={CONF_API_KEY: API_KEY},
        subentries_data=[stop_subentry()],
    )


def service_advisory(**overrides: Any) -> dict[str, Any]:
    """One serviceAdvisory in the v4 camelCase shape (as in reference.md)."""
    raw: dict[str, Any] = {
        "key": 6372,
        "priority": 3,
        "title": "(DEC 7/26) SB King Edward to WB Notre Dame blocked - routes D17, 43, 881",
        "body": "Buses are detoured. Stops 10164 and 10165 are not served.",
        "category": "Transit",
        "updatedAt": "2026-12-07T08:20:06",
        "type": "service-advisory",
    }
    raw.update(overrides)
    return raw


class FakeAdvisoryApi:
    """Serves service-advisories and system-messages from mutable state.

    Registered for every test, so entry setup never hits an unmocked URL.
    aioclient_mock answers with the first registered mock that matches, so tests
    change .service / .system / .status / .text instead of registering these URLs.
    Call register() again after aioclient_mock.clear_requests().
    """

    def __init__(self, mocker: AiohttpClientMocker) -> None:
        self._mocker = mocker
        self.service: Any = []
        self.system: Any = []
        self.status = 200
        self.text = ""
        self.register()

    def register(self) -> None:
        self._mocker.get(SERVICE_ADVISORIES_URL, side_effect=self._service)
        self._mocker.get(SYSTEM_MESSAGES_URL, side_effect=self._system)

    def _response(self, url: Any, payload: dict[str, Any]) -> AiohttpClientMockResponse:
        if self.status != 200:
            return AiohttpClientMockResponse("GET", url, status=self.status, text=self.text)
        return AiohttpClientMockResponse("GET", url, json=payload)

    async def _service(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return self._response(url, {"serviceAdvisories": self.service})

    async def _system(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return self._response(url, {"systemMessages": self.system})


class FakeStatusApi:
    """Serves statuses.json from mutable state, for every test (like FakeAdvisoryApi)."""

    def __init__(self, mocker: AiohttpClientMocker) -> None:
        self._mocker = mocker
        self.statuses: Any = load_fixture("statuses.json")["statuses"]
        self.status = 200
        self.text = ""
        self.register()

    def register(self) -> None:
        self._mocker.get(STATUSES_URL, side_effect=self._statuses)

    async def _statuses(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if self.status != 200:
            return AiohttpClientMockResponse("GET", url, status=self.status, text=self.text)
        return AiohttpClientMockResponse("GET", url, json={"statuses": self.statuses})


@pytest.fixture(autouse=True)
def status_api(aioclient_mock: AiohttpClientMocker) -> FakeStatusApi:
    return FakeStatusApi(aioclient_mock)


class FakeHolidayApi:
    """Serves holidays.json from mutable state, for every test (like FakeAdvisoryApi)."""

    def __init__(self, mocker: AiohttpClientMocker) -> None:
        self._mocker = mocker
        self.holidays: Any = load_fixture("holidays.json")["holidays"]
        self.status = 200
        self.text = ""
        self.register()

    def register(self) -> None:
        self._mocker.get(HOLIDAYS_URL, side_effect=self._holidays)

    async def _holidays(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if self.status != 200:
            return AiohttpClientMockResponse("GET", url, status=self.status, text=self.text)
        return AiohttpClientMockResponse("GET", url, json={"holidays": self.holidays})


@pytest.fixture(autouse=True)
def holiday_api(aioclient_mock: AiohttpClientMocker) -> FakeHolidayApi:
    return FakeHolidayApi(aioclient_mock)


@pytest.fixture(autouse=True)
def advisory_api(aioclient_mock: AiohttpClientMocker) -> FakeAdvisoryApi:
    return FakeAdvisoryApi(aioclient_mock)
