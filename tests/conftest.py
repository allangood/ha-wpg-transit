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

from custom_components.winnipeg_transit.const import (
    CONF_ROUTE_KEY,
    CONF_ROUTE_NUMBER,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    DOMAIN,
)

FIXTURES = Path(__file__).parent / "fixtures"
API_KEY = "test-api-key"
BASE = "https://api.winnipegtransit.com/v4"
STOP_URL = f"{BASE}/stops/10641.json"
ROUTES_URL = f"{BASE}/routes.json"
SCHEDULE_URL = f"{BASE}/stops/10641/schedule.json"
STATUS_URL = f"{BASE}/statuses/schedule.json"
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


def stop_subentry(stop: int = 10641, route: str = "BLUE") -> ConfigSubentryData:
    return ConfigSubentryData(
        subentry_type="stop",
        title=f"Stop {stop} – {route}",
        unique_id=f"{stop}_{route}",
        data={
            CONF_STOP_NUMBER: stop,
            CONF_STOP_NAME: STOP_NAME,
            CONF_ROUTE_KEY: route,
            CONF_ROUTE_NUMBER: route,
        },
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
