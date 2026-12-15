# Winnipeg Transit Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A HACS-installable Home Assistant custom integration that, for one stop and one route, exposes a "Next bus" timestamp sensor and a "Status" enum sensor covering the next 60 minutes.

**Architecture:** `api.py` is the only module that speaks HTTP to the Winnipeg Transit Open Data API v4 and turns responses into dataclasses. `coordinator.py` polls every 60 s, applies the time window and ordering (pure function `build_schedule`), and maps errors to HA's auth-failed/update-failed paths. `sensor.py` renders coordinator data; `config_flow.py` collects API key → stop → route and handles reauth.

**Tech Stack:** Python 3.13, Home Assistant custom integration APIs (ConfigFlow, DataUpdateCoordinator, CoordinatorEntity, selectors), aiohttp via HA's shared session, pytest + `pytest-homeassistant-custom-component` (fixtures `hass`, `aioclient_mock`, `freezer`), uv for the virtualenv, GitHub Actions (hassfest, HACS action, pytest).

**Spec:** `docs/superpowers/specs/2026-12-15-winnipeg-transit-design.md`

## Global Constraints

- Domain `winnipeg_transit`; integration name "Winnipeg Transit"; repo https://github.com/allangood/ha-wpg-transit.
- API base `https://api.winnipegtransit.com/v4`; every request sends `api-key` and `json-camel-case=true`; paths end in `.json`.
- Timestamps from/to the API are naive local time; attach/convert `America/Winnipeg`; send `start`/`end` as `YYYY-mm-ddTHH:MM:SS`.
- API booleans are strings (`"true"`/`"false"`).
- Errors by body text: `Invalid API Key` (500) → invalid key; `Stop Not Found` (404) / `Stop Schedule Not Found` (500) → stop not found; anything else non-200, timeout, or bad JSON → generic error.
- Poll interval 60 s; request window now − 15 min … now + 60 min; keep `now ≤ effective ≤ now + 60 min`; sort by effective departure, then scheduled.
- Status values exactly: `on_time`, `delayed`, `early`, `cancelled`, `no_service`; delayed/early threshold ±60 s.
- Entry title `Stop {stop} – {route_number}` (en dash); unique id `{stop}_{route_key}`.
- Attribution string: `Data provided by permission of Winnipeg Transit`.
- **The real API key never appears in any committed file.** Tests use `test-api-key`. Every commit step runs `scripts/check-secrets.sh` first. The key for that check is read from `/tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key` (outside the repo).
- The API key is never logged and never put in exception messages.

## Review Focus

1. **A route with exactly one scheduled stop** — the v4 JSON is converted from XML (note `classNames: {"className": [...]}`), so a single child may arrive as an object instead of a list. Expected: parsed as a one-item list. Test in Task 2.
2. **A window that crosses midnight** (e.g. checked at 23:30) — expected: `end` carries the next day's date. Test in Task 3.
3. **A 200 response that isn't JSON** (maintenance HTML page) — expected: generic error → sensors unavailable, no crash. Test in Task 2.
4. **A request timeout** — expected: generic error (`cannot_connect` in the flow, unavailable at runtime). Test in Task 2.
5. **An aiohttp error whose message contains the request URL (and therefore the key)** — expected: the raised exception's text does not contain the key. Test in Task 2.

---

## File structure

```
.gitignore                         (exists)
pyproject.toml                     pytest config
requirements_test.txt              test dependencies
hacs.json                          HACS metadata
README.md                          install + usage (replaces stub)
scripts/check-secrets.sh           refuse to commit the real key
.github/workflows/validate.yml     hassfest + HACS + pytest
custom_components/__init__.py      empty, makes the package importable in tests
custom_components/winnipeg_transit/
  manifest.json
  const.py                         constants only
  api.py                           HTTP client, exceptions, dataclasses, parsing
  coordinator.py                   ScheduleData, departure_status, build_schedule, coordinator
  __init__.py                      entry setup/unload
  sensor.py                        NextBusSensor, StatusSensor
  config_flow.py                   user, route, reauth steps
  translations/en.json             all UI strings
tests/
  __init__.py
  conftest.py                      shared constants, fixtures, payload builders
  fixtures/stop.json               live capture 2026-12-15
  fixtures/routes.json             live capture 2026-12-15
  fixtures/schedule_blue.json      live capture 2026-12-15 (BLUE, 08:13–09:13)
  test_api.py
  test_coordinator.py
  test_sensor.py
  test_config_flow.py
```

Facts about `tests/fixtures/schedule_blue.json` that tests rely on: 20 scheduled stops, all `cancelled: "false"`; first entry scheduled `2026-12-15T08:15:00`, estimated `2026-12-15T08:18:02`, variant `BLUE-1-U` "University of Manitoba", bus key `776`; the entry scheduled `08:53:00` is estimated `09:00:55` (St. Norbert); last entry scheduled `09:13:00`. Tests freeze time at **2026-12-15 08:14:00 America/Winnipeg**.

---

### Task 1: Scaffold, test harness and secret guard

**Files:**
- Create: `pyproject.toml`, `requirements_test.txt`, `hacs.json`, `scripts/check-secrets.sh`, `custom_components/__init__.py`, `custom_components/winnipeg_transit/manifest.json`, `custom_components/winnipeg_transit/const.py`, `tests/__init__.py`, `tests/conftest.py`, `tests/fixtures/*.json`
- Test: `tests/test_scaffold.py`

**Interfaces:**
- Produces (`const.py`): `DOMAIN`, `API_BASE_URL`, `ATTRIBUTION`, `WINNIPEG_TZ`, `CONF_STOP_NUMBER`, `CONF_STOP_NAME`, `CONF_ROUTE_KEY`, `CONF_ROUTE_NUMBER`, `UPDATE_INTERVAL`, `LOOKAHEAD`, `LOOKBACK`, `STATUS_ON_TIME`, `STATUS_DELAYED`, `STATUS_EARLY`, `STATUS_CANCELLED`, `STATUS_NO_SERVICE`, `STATUS_OPTIONS`.
- Produces (`tests/conftest.py`): `API_KEY`, `STOP_URL`, `ROUTES_URL`, `SCHEDULE_URL`, `WPG`, `NOW`, `load_fixture(name)`, `scheduled_stop(...)`, `schedule_payload(*stops)`, fixture `mock_entry`.

- [ ] **Step 1: Create the virtualenv and test dependencies**

`requirements_test.txt`:
```
pytest-homeassistant-custom-component
```

`pyproject.toml`:
```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
pythonpath = ["."]
```

Run:
```bash
cd /workdir/ha-wpg-transit
uv venv --python 3.13 .venv
uv pip install --python .venv -r requirements_test.txt
.venv/bin/python -c "import homeassistant.const as c; print(c.__version__)"
```
Expected: prints an HA version (2025.x or 2026.x).

- [ ] **Step 2: Write the secret guard**

`scripts/check-secrets.sh`:
```bash
#!/usr/bin/env bash
# Refuse to commit when the real Winnipeg Transit API key is in the staged tree.
# The key is read from WPG_TRANSIT_KEY; it is never stored in this repository.
set -euo pipefail
if [[ -z "${WPG_TRANSIT_KEY:-}" ]]; then
  echo "check-secrets: WPG_TRANSIT_KEY is not set, cannot check" >&2
  exit 1
fi
if git grep --cached -q -F -- "$WPG_TRANSIT_KEY"; then
  echo "check-secrets: API key found in staged files, aborting" >&2
  git grep --cached -l -F -- "$WPG_TRANSIT_KEY" >&2
  exit 1
fi
echo "check-secrets: clean"
```
Run: `chmod +x scripts/check-secrets.sh`

- [ ] **Step 3: Write the failing scaffold test**

`tests/test_scaffold.py`:
```python
"""Scaffold checks: the integration is discoverable and constants are sane."""
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from custom_components.winnipeg_transit.const import (
    DOMAIN,
    LOOKAHEAD,
    LOOKBACK,
    STATUS_OPTIONS,
    UPDATE_INTERVAL,
)


async def test_integration_is_discoverable(hass: HomeAssistant) -> None:
    integration = await async_get_integration(hass, DOMAIN)
    assert integration.name == "Winnipeg Transit"
    assert integration.config_flow is True


def test_constants() -> None:
    assert UPDATE_INTERVAL.total_seconds() == 60
    assert LOOKAHEAD.total_seconds() == 3600
    assert LOOKBACK.total_seconds() == 900
    assert STATUS_OPTIONS == ["on_time", "delayed", "early", "cancelled", "no_service"]
```

`tests/__init__.py`:
```python
"""Tests for the Winnipeg Transit integration."""
```

`tests/conftest.py`:
```python
"""Shared fixtures and payload builders."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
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


@pytest.fixture
def mock_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Stop 10641 – BLUE",
        unique_id="10641_BLUE",
        data={
            CONF_API_KEY: API_KEY,
            CONF_STOP_NUMBER: 10641,
            CONF_STOP_NAME: STOP_NAME,
            CONF_ROUTE_KEY: "BLUE",
            CONF_ROUTE_NUMBER: "BLUE",
        },
    )
```

Copy the live captures (they contain no key; verified 2026-12-15):
```bash
mkdir -p tests/fixtures
S=/tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/v4
cp $S/stop.json $S/routes.json $S/schedule_blue.json tests/fixtures/
```

- [ ] **Step 4: Run the test to verify it fails**

Run: `.venv/bin/pytest tests/test_scaffold.py -v`
Expected: FAIL / collection error — `ModuleNotFoundError: No module named 'custom_components.winnipeg_transit'`.

- [ ] **Step 5: Write the scaffold**

`custom_components/__init__.py`:
```python
"""Custom integrations (package marker so tests can import them)."""
```

`custom_components/winnipeg_transit/manifest.json`:
```json
{
  "domain": "winnipeg_transit",
  "name": "Winnipeg Transit",
  "codeowners": ["@allangood"],
  "config_flow": true,
  "documentation": "https://github.com/allangood/ha-wpg-transit",
  "integration_type": "service",
  "iot_class": "cloud_polling",
  "issue_tracker": "https://github.com/allangood/ha-wpg-transit/issues",
  "requirements": [],
  "version": "0.1.0"
}
```

`custom_components/winnipeg_transit/const.py`:
```python
"""Constants for the Winnipeg Transit integration."""
from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

DOMAIN = "winnipeg_transit"
API_BASE_URL = "https://api.winnipegtransit.com/v4"
ATTRIBUTION = "Data provided by permission of Winnipeg Transit"
WINNIPEG_TZ = ZoneInfo("America/Winnipeg")

CONF_STOP_NUMBER = "stop_number"
CONF_STOP_NAME = "stop_name"
CONF_ROUTE_KEY = "route_key"
CONF_ROUTE_NUMBER = "route_number"

UPDATE_INTERVAL = timedelta(seconds=60)
LOOKAHEAD = timedelta(minutes=60)
LOOKBACK = timedelta(minutes=15)

STATUS_ON_TIME = "on_time"
STATUS_DELAYED = "delayed"
STATUS_EARLY = "early"
STATUS_CANCELLED = "cancelled"
STATUS_NO_SERVICE = "no_service"
STATUS_OPTIONS = [
    STATUS_ON_TIME,
    STATUS_DELAYED,
    STATUS_EARLY,
    STATUS_CANCELLED,
    STATUS_NO_SERVICE,
]
```

`hacs.json`:
```json
{
  "name": "Winnipeg Transit",
  "homeassistant": "2025.2.0",
  "render_readme": true
}
```

- [ ] **Step 6: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/test_scaffold.py -v`
Expected: 2 passed.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml requirements_test.txt hacs.json scripts custom_components tests
WPG_TRANSIT_KEY=$(cat /tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key) scripts/check-secrets.sh
git commit -m "Scaffold integration, test harness and secret guard"
```
(Append the session's Co-Authored-By / Claude-Session trailer lines to every commit message.)

---

### Task 2: API client

**Files:**
- Create: `custom_components/winnipeg_transit/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `API_BASE_URL`, `WINNIPEG_TZ` from `const.py`.
- Produces:
  - Exceptions `WinnipegTransitError(Exception)`, `InvalidApiKey(WinnipegTransitError)`, `StopNotFound(WinnipegTransitError)`.
  - `@dataclass(frozen=True) Stop(number: int, name: str)`.
  - `@dataclass(frozen=True) Route(key: str, number: str, name: str)` with property `label -> str`.
  - `@dataclass(frozen=True) Departure(key: str, scheduled: datetime, estimated: datetime | None, cancelled: bool, variant_key: str, destination: str, bus_id: int | None)` with properties `effective -> datetime`, `delay_seconds -> float`, `delay_minutes -> float`.
  - `parse_time(value: str) -> datetime`, `format_time(value: datetime) -> str`.
  - `WinnipegTransitClient(session: aiohttp.ClientSession, api_key: str)` with `async_get_stop(stop_number: int) -> Stop`, `async_get_routes(stop_number: int) -> list[Route]`, `async_get_departures(stop_number: int, route_key: str, start: datetime, end: datetime) -> list[Departure]`.

- [ ] **Step 1: Write the failing tests**

`tests/test_api.py`:
```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_api.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'custom_components.winnipeg_transit.api'`.

- [ ] **Step 3: Implement `api.py`**

`custom_components/winnipeg_transit/api.py`:
```python
"""Client for the Winnipeg Transit Open Data API v4.

This is the only module that knows the HTTP API. Error messages never include
the request URL, because the URL carries the API key.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiohttp

from .const import API_BASE_URL, WINNIPEG_TZ

TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)
INVALID_KEY_BODY = "Invalid API Key"
STOP_NOT_FOUND_BODIES = frozenset({"Stop Not Found", "Stop Schedule Not Found"})


class WinnipegTransitError(Exception):
    """Any failure talking to the API."""


class InvalidApiKey(WinnipegTransitError):
    """The API rejected the key."""


class StopNotFound(WinnipegTransitError):
    """The stop number does not exist."""


@dataclass(frozen=True)
class Stop:
    number: int
    name: str


@dataclass(frozen=True)
class Route:
    key: str
    number: str
    name: str

    @property
    def label(self) -> str:
        """Dropdown label: 'BLUE', or "FX2 Main - St. Mary's" without the 'Route ' prefix."""
        name = self.name.removeprefix("Route ").strip()
        return name or self.number


@dataclass(frozen=True)
class Departure:
    key: str
    scheduled: datetime
    estimated: datetime | None
    cancelled: bool
    variant_key: str
    destination: str
    bus_id: int | None

    @property
    def effective(self) -> datetime:
        """Best guess of when the bus leaves: the estimate, else the schedule."""
        return self.estimated or self.scheduled

    @property
    def delay_seconds(self) -> float:
        return (self.effective - self.scheduled).total_seconds()

    @property
    def delay_minutes(self) -> float:
        return round(self.delay_seconds / 60, 1)


def parse_time(value: str) -> datetime:
    """Parse an API timestamp (naive, Winnipeg local time) into an aware datetime."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=WINNIPEG_TZ)
    return parsed


def format_time(value: datetime) -> str:
    """Format an aware datetime the way the API expects (Winnipeg local, no offset)."""
    return value.astimezone(WINNIPEG_TZ).strftime(TIME_FORMAT)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() == "true"


def _as_list(value: Any) -> list[Any]:
    """XML-derived JSON may give an object for a one-item list, or nothing at all."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _parse_departure(raw: dict[str, Any]) -> Departure:
    departure = raw["times"]["departure"]
    estimated = departure.get("estimated")
    variant = raw.get("variant") or {}
    bus = raw.get("bus") or {}
    return Departure(
        key=str(raw["key"]),
        scheduled=parse_time(departure["scheduled"]),
        estimated=parse_time(estimated) if estimated else None,
        cancelled=_as_bool(raw.get("cancelled", False)),
        variant_key=str(variant.get("key", "")),
        destination=str(variant.get("name", "")),
        bus_id=int(bus["key"]) if "key" in bus else None,
    )


class WinnipegTransitClient:
    """Thin async wrapper around the v4 endpoints this integration uses."""

    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        self._session = session
        self._api_key = api_key

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        query = {"api-key": self._api_key, "json-camel-case": "true", **(params or {})}
        try:
            response = await self._session.get(
                f"{API_BASE_URL}/{path}", params=query, timeout=REQUEST_TIMEOUT
            )
            body = await response.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            # Deliberately drop the original exception: its text can contain the URL and key.
            raise WinnipegTransitError(
                f"Error talking to Winnipeg Transit ({type(err).__name__})"
            ) from None

        if response.status != 200:
            text = body.strip()
            if text == INVALID_KEY_BODY:
                raise InvalidApiKey("Invalid API key")
            if text in STOP_NOT_FOUND_BODIES:
                raise StopNotFound(text)
            raise WinnipegTransitError(f"Unexpected HTTP status {response.status}")

        try:
            return json.loads(body)
        except ValueError:
            raise WinnipegTransitError("Response was not valid JSON") from None

    async def async_get_stop(self, stop_number: int) -> Stop:
        data = await self._get(f"stops/{stop_number}.json")
        try:
            stop = data["stop"]
            return Stop(number=int(stop["number"]), name=str(stop["name"]))
        except (KeyError, TypeError, ValueError):
            raise WinnipegTransitError("Unexpected stop response") from None

    async def async_get_routes(self, stop_number: int) -> list[Route]:
        data = await self._get("routes.json", {"stop": str(stop_number)})
        try:
            routes = [
                Route(
                    key=str(raw["key"]),
                    number=str(raw.get("number") or raw["key"]),
                    name=str(raw.get("name") or ""),
                )
                for raw in _as_list(data["routes"])
            ]
        except (KeyError, TypeError, ValueError):
            raise WinnipegTransitError("Unexpected routes response") from None
        return sorted(routes, key=lambda route: route.number)

    async def async_get_departures(
        self, stop_number: int, route_key: str, start: datetime, end: datetime
    ) -> list[Departure]:
        data = await self._get(
            f"stops/{stop_number}/schedule.json",
            {"route": route_key, "start": format_time(start), "end": format_time(end)},
        )
        try:
            schedule = data["stopSchedule"]
            return [
                _parse_departure(raw)
                for route_schedule in _as_list(schedule.get("routeSchedules"))
                for raw in _as_list(route_schedule.get("scheduledStops"))
            ]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WinnipegTransitError("Unexpected schedule response") from None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_api.py -v`
Expected: all pass (≈19 tests including parametrized cases).

- [ ] **Step 5: Commit**

```bash
git add custom_components/winnipeg_transit/api.py tests/test_api.py
WPG_TRANSIT_KEY=$(cat /tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key) scripts/check-secrets.sh
git commit -m "Add Winnipeg Transit v4 API client"
```

---

### Task 3: Schedule logic and coordinator

**Files:**
- Create: `custom_components/winnipeg_transit/coordinator.py`
- Test: `tests/test_coordinator.py`

**Interfaces:**
- Consumes: `Departure`, `WinnipegTransitClient`, `InvalidApiKey`, `WinnipegTransitError` (Task 2); constants (Task 1).
- Produces:
  - `type WinnipegTransitConfigEntry = ConfigEntry[WinnipegTransitCoordinator]`
  - `@dataclass(frozen=True) ScheduleData(departures: list[Departure], first: Departure | None, next_running: Departure | None)`
  - `departure_status(departure: Departure | None) -> str`
  - `build_schedule(departures: list[Departure], now: datetime, lookahead: timedelta = LOOKAHEAD) -> ScheduleData`
  - `WinnipegTransitCoordinator(hass, entry: WinnipegTransitConfigEntry, client: WinnipegTransitClient)`; attribute `client`; `data: ScheduleData`.

- [ ] **Step 1: Write the failing tests**

`tests/test_coordinator.py`:
```python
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
    client = WinnipegTransitClient(async_get_clientsession(hass), API_KEY)
    return WinnipegTransitCoordinator(hass, entry, client)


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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_coordinator.py -v`
Expected: collection error — `No module named 'custom_components.winnipeg_transit.coordinator'`.

- [ ] **Step 3: Implement `coordinator.py`**

`custom_components/winnipeg_transit/coordinator.py`:
```python
"""Polling coordinator and schedule rules for Winnipeg Transit."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import Departure, InvalidApiKey, WinnipegTransitClient, WinnipegTransitError
from .const import (
    CONF_ROUTE_KEY,
    CONF_STOP_NUMBER,
    DOMAIN,
    LOOKAHEAD,
    LOOKBACK,
    STATUS_CANCELLED,
    STATUS_DELAYED,
    STATUS_EARLY,
    STATUS_NO_SERVICE,
    STATUS_ON_TIME,
    UPDATE_INTERVAL,
    WINNIPEG_TZ,
)

_LOGGER = logging.getLogger(__name__)

DELAY_THRESHOLD_SECONDS = 60

type WinnipegTransitConfigEntry = ConfigEntry[WinnipegTransitCoordinator]


@dataclass(frozen=True)
class ScheduleData:
    """Departures in the look-ahead window, sorted by effective departure."""

    departures: list[Departure]
    first: Departure | None
    next_running: Departure | None


def departure_status(departure: Departure | None) -> str:
    """Status value for one departure (or no_service when there is none)."""
    if departure is None:
        return STATUS_NO_SERVICE
    if departure.cancelled:
        return STATUS_CANCELLED
    if departure.delay_seconds >= DELAY_THRESHOLD_SECONDS:
        return STATUS_DELAYED
    if departure.delay_seconds <= -DELAY_THRESHOLD_SECONDS:
        return STATUS_EARLY
    return STATUS_ON_TIME


def build_schedule(
    departures: list[Departure], now: datetime, lookahead: timedelta = LOOKAHEAD
) -> ScheduleData:
    """Keep departures leaving between now and now + lookahead, ordered by effective time."""
    end = now + lookahead
    upcoming = sorted(
        (d for d in departures if now <= d.effective <= end),
        key=lambda d: (d.effective, d.scheduled),
    )
    first = upcoming[0] if upcoming else None
    next_running = next((d for d in upcoming if not d.cancelled), None)
    return ScheduleData(departures=upcoming, first=first, next_running=next_running)


class WinnipegTransitCoordinator(DataUpdateCoordinator[ScheduleData]):
    """Fetch one stop+route schedule every minute."""

    config_entry: WinnipegTransitConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WinnipegTransitConfigEntry,
        client: WinnipegTransitClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.unique_id}",
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self._stop_number: int = entry.data[CONF_STOP_NUMBER]
        self._route_key: str = entry.data[CONF_ROUTE_KEY]

    async def _async_update_data(self) -> ScheduleData:
        now = dt_util.now(WINNIPEG_TZ)
        try:
            departures = await self.client.async_get_departures(
                self._stop_number, self._route_key, now - LOOKBACK, now + LOOKAHEAD
            )
        except InvalidApiKey as err:
            raise ConfigEntryAuthFailed("Winnipeg Transit rejected the API key") from err
        except WinnipegTransitError as err:
            raise UpdateFailed(str(err)) from err
        return build_schedule(departures, now)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_coordinator.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add custom_components/winnipeg_transit/coordinator.py tests/test_coordinator.py
WPG_TRANSIT_KEY=$(cat /tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key) scripts/check-secrets.sh
git commit -m "Add schedule rules and polling coordinator"
```

---

### Task 4: Entry setup, sensors and translations

**Files:**
- Create: `custom_components/winnipeg_transit/__init__.py`, `custom_components/winnipeg_transit/sensor.py`, `custom_components/winnipeg_transit/translations/en.json`
- Test: `tests/test_sensor.py`

**Interfaces:**
- Consumes: `WinnipegTransitCoordinator`, `WinnipegTransitConfigEntry`, `ScheduleData`, `departure_status` (Task 3); `WinnipegTransitClient` (Task 2); constants (Task 1).
- Produces: `async_setup_entry(hass, entry) -> bool`, `async_unload_entry(hass, entry) -> bool`; entities `sensor.stop_10641_blue_next_bus` and `sensor.stop_10641_blue_status` for the `mock_entry`; `translations/en.json` containing every config-flow string Task 5 uses.

- [ ] **Step 1: Write the failing tests**

`tests/test_sensor.py`:
```python
"""Tests for entry setup and the two sensors."""
from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ATTRIBUTION, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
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

    device = dr.async_get(hass).async_get_device(identifiers={("winnipeg_transit", "10641_BLUE")})
    assert device is not None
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_sensor.py -v`
Expected: FAIL — setup returns False / integration has no `async_setup_entry`.

- [ ] **Step 3: Implement setup, sensors and translations**

`custom_components/winnipeg_transit/__init__.py`:
```python
"""The Winnipeg Transit integration."""
from __future__ import annotations

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import WinnipegTransitClient
from .coordinator import WinnipegTransitConfigEntry, WinnipegTransitCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Set up one stop+route from a config entry."""
    client = WinnipegTransitClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    coordinator = WinnipegTransitCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
```

`custom_components/winnipeg_transit/sensor.py`:
```python
"""Next bus and status sensors."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, CONF_STOP_NAME, DOMAIN, STATUS_OPTIONS
from .coordinator import (
    WinnipegTransitConfigEntry,
    WinnipegTransitCoordinator,
    departure_status,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WinnipegTransitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([NextBusSensor(coordinator), StatusSensor(coordinator)])


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class WinnipegTransitEntity(CoordinatorEntity[WinnipegTransitCoordinator]):
    """Common device, naming and attribution for both sensors."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(self, coordinator: WinnipegTransitCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))},
            name=entry.title,
            manufacturer="Winnipeg Transit",
            model=entry.data[CONF_STOP_NAME],
            entry_type=DeviceEntryType.SERVICE,
        )


class NextBusSensor(WinnipegTransitEntity, SensorEntity):
    """When the first bus in the next hour leaves (live estimate when available)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: WinnipegTransitCoordinator) -> None:
        super().__init__(coordinator, "next_bus")

    @property
    def native_value(self) -> datetime | None:
        first = self.coordinator.data.first
        return first.effective if first else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        first = data.first
        return {
            "scheduled": _iso(first.scheduled) if first else None,
            "estimated": _iso(first.estimated) if first else None,
            "destination": first.destination if first else None,
            "variant": first.variant_key if first else None,
            "bus_id": first.bus_id if first else None,
            "delay_minutes": first.delay_minutes if first else None,
            "cancelled": first.cancelled if first else None,
            "next_running": _iso(data.next_running.effective) if data.next_running else None,
            "upcoming": [
                {
                    "time": _iso(d.effective),
                    "scheduled": _iso(d.scheduled),
                    "destination": d.destination,
                    "variant": d.variant_key,
                    "status": departure_status(d),
                }
                for d in data.departures
            ],
        }


class StatusSensor(WinnipegTransitEntity, SensorEntity):
    """Whether the first bus is on time, delayed, early, cancelled, or there is none."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS_OPTIONS

    def __init__(self, coordinator: WinnipegTransitCoordinator) -> None:
        super().__init__(coordinator, "status")

    @property
    def native_value(self) -> str:
        return departure_status(self.coordinator.data.first)
```

Note: the `estimated` attribute for a departure that has an estimate equals `_iso(first.effective)`, so `next_running == estimated` holds in the live-fixture test.

`custom_components/winnipeg_transit/translations/en.json`:
```json
{
  "config": {
    "step": {
      "user": {
        "title": "Winnipeg Transit",
        "description": "Enter your Winnipeg Transit Open Data API key and the stop number. Get a free key at {signup_url}.",
        "data": {
          "api_key": "API key",
          "stop_number": "Stop number"
        }
      },
      "route": {
        "title": "Choose a route",
        "description": "Routes that serve stop {stop_number} ({stop_name}).",
        "data": {
          "route_key": "Route"
        }
      },
      "reauth_confirm": {
        "title": "Re-enter API key",
        "description": "Winnipeg Transit rejected the API key for stop {stop_number}. Enter a new key.",
        "data": {
          "api_key": "API key"
        }
      }
    },
    "error": {
      "invalid_api_key": "Invalid API key",
      "stop_not_found": "Stop not found",
      "cannot_connect": "Could not connect to the Winnipeg Transit API"
    },
    "abort": {
      "already_configured": "This stop and route are already configured",
      "no_routes": "No routes serve this stop",
      "reauth_successful": "API key updated"
    }
  },
  "entity": {
    "sensor": {
      "next_bus": {
        "name": "Next bus"
      },
      "status": {
        "name": "Status",
        "state": {
          "on_time": "On time",
          "delayed": "Delayed",
          "early": "Early",
          "cancelled": "Cancelled",
          "no_service": "No service"
        }
      }
    }
  }
}
```

If `AddConfigEntryEntitiesCallback` cannot be imported in the installed HA version, check with `.venv/bin/python -c "from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback"`; it exists from HA 2025.2, which is the `hacs.json` minimum.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_sensor.py -v`
Expected: all pass. Then run the whole suite: `.venv/bin/pytest -q` — all pass.

- [ ] **Step 5: Commit**

```bash
git add custom_components/winnipeg_transit tests/test_sensor.py
WPG_TRANSIT_KEY=$(cat /tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key) scripts/check-secrets.sh
git commit -m "Add entry setup, next bus and status sensors"
```

---

### Task 5: Config flow and reauth

**Files:**
- Create: `custom_components/winnipeg_transit/config_flow.py`
- Test: `tests/test_config_flow.py`

**Interfaces:**
- Consumes: `WinnipegTransitClient`, `Route`, `InvalidApiKey`, `StopNotFound`, `WinnipegTransitError` (Task 2); constants (Task 1); translations (Task 4); setup (Task 4).
- Produces: `WinnipegTransitConfigFlow` with steps `user`, `route`, `reauth`, `reauth_confirm`. Entry data keys: `api_key`, `stop_number`, `stop_name`, `route_key`, `route_number`.

- [ ] **Step 1: Write the failing tests**

`tests/test_config_flow.py`:
```python
"""Tests for the config flow and reauth."""
from __future__ import annotations

from collections.abc import Generator
from datetime import timedelta
from unittest.mock import patch

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.winnipeg_transit.const import (
    CONF_ROUTE_KEY,
    CONF_ROUTE_NUMBER,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    DOMAIN,
)

from .conftest import (
    API_KEY,
    NOW,
    ROUTES_URL,
    SCHEDULE_URL,
    STOP_NAME,
    STOP_URL,
    load_fixture,
)


@pytest.fixture
def mock_setup_entry() -> Generator[None]:
    with patch("custom_components.winnipeg_transit.async_setup_entry", return_value=True):
        yield


def _mock_happy_api(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    aioclient_mock.get(ROUTES_URL, json=load_fixture("routes.json"))


async def _start(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_full_flow(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_setup_entry: None
) -> None:
    _mock_happy_api(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "route"
    assert result["description_placeholders"] == {"stop_number": "10641", "stop_name": STOP_NAME}

    options = result["data_schema"].schema[CONF_ROUTE_KEY].config["options"]
    assert {"value": "BLUE", "label": "BLUE"} in options
    assert {"value": "FX2", "label": "FX2 Main - St. Mary's"} in options
    assert [o["value"] for o in options] == ["BLUE", "D14", "D15", "FX2", "FX3"]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "FX2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Stop 10641 – FX2"
    assert result["data"] == {
        CONF_API_KEY: API_KEY,
        CONF_STOP_NUMBER: 10641,
        CONF_STOP_NAME: STOP_NAME,
        CONF_ROUTE_KEY: "FX2",
        CONF_ROUTE_NUMBER: "FX2",
    }
    assert result["result"].unique_id == "10641_FX2"


@pytest.mark.parametrize(
    ("mock_kwargs", "errors"),
    [
        ({"status": 500, "text": "Invalid API Key"}, {CONF_API_KEY: "invalid_api_key"}),
        ({"status": 404, "text": "Stop Not Found"}, {CONF_STOP_NUMBER: "stop_not_found"}),
        ({"exc": aiohttp.ClientError()}, {"base": "cannot_connect"}),
        ({"exc": TimeoutError()}, {"base": "cannot_connect"}),
    ],
)
async def test_user_step_errors_then_recover(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_setup_entry: None,
    mock_kwargs: dict,
    errors: dict,
) -> None:
    aioclient_mock.get(STOP_URL, **mock_kwargs)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == errors

    aioclient_mock.clear_requests()
    _mock_happy_api(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    assert result["step_id"] == "route"


async def test_no_routes_aborts(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    aioclient_mock.get(ROUTES_URL, json={"routes": [], "queryTime": "2026-12-15T08:14:00"})
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_routes"


async def test_duplicate_aborts(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    _mock_happy_api(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "BLUE"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_success(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    result = await mock_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "new-test-key"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_API_KEY] == "new-test-key"
    _, url, _, _ = aioclient_mock.mock_calls[-1]
    assert url.query["api-key"] == "new-test-key"


async def test_reauth_invalid_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STOP_URL, status=500, text="Invalid API Key")
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "still-bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_API_KEY: "invalid_api_key"}
    assert mock_entry.data[CONF_API_KEY] == API_KEY


async def test_revoked_key_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.get(SCHEDULE_URL, status=500, text="Invalid API Key")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == "reauth"
    assert flows[0]["step_id"] == "reauth_confirm"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_config_flow.py -v`
Expected: FAIL — `UnknownFlow` / "Invalid flow specified" because `config_flow.py` does not exist.

- [ ] **Step 3: Implement `config_flow.py`**

`custom_components/winnipeg_transit/config_flow.py`:
```python
"""Config flow for Winnipeg Transit: API key + stop, then route; plus reauth."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_KEY
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import InvalidApiKey, Route, Stop, StopNotFound, WinnipegTransitClient, WinnipegTransitError
from .const import (
    CONF_ROUTE_KEY,
    CONF_ROUTE_NUMBER,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    DOMAIN,
)

SIGNUP_URL = "https://api.winnipegtransit.com/home/users/new"
API_KEY_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class WinnipegTransitConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Winnipeg Transit."""

    VERSION = 1

    def __init__(self) -> None:
        self._api_key: str = ""
        self._stop: Stop | None = None
        self._routes: list[Route] = []

    def _client(self, api_key: str) -> WinnipegTransitClient:
        return WinnipegTransitClient(async_get_clientsession(self.hass), api_key)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            client = self._client(user_input[CONF_API_KEY])
            try:
                stop = await client.async_get_stop(user_input[CONF_STOP_NUMBER])
                routes = await client.async_get_routes(stop.number)
            except InvalidApiKey:
                errors[CONF_API_KEY] = "invalid_api_key"
            except StopNotFound:
                errors[CONF_STOP_NUMBER] = "stop_not_found"
            except WinnipegTransitError:
                errors["base"] = "cannot_connect"
            else:
                if not routes:
                    return self.async_abort(reason="no_routes")
                self._api_key = user_input[CONF_API_KEY]
                self._stop = stop
                self._routes = routes
                return await self.async_step_route()

        schema = vol.Schema(
            {
                vol.Required(CONF_API_KEY): API_KEY_SELECTOR,
                vol.Required(CONF_STOP_NUMBER): vol.All(vol.Coerce(int), vol.Range(min=1)),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"signup_url": SIGNUP_URL},
        )

    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._stop is not None
        stop = self._stop
        if user_input is not None:
            route = next(r for r in self._routes if r.key == user_input[CONF_ROUTE_KEY])
            await self.async_set_unique_id(f"{stop.number}_{route.key}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"Stop {stop.number} – {route.number}",
                data={
                    CONF_API_KEY: self._api_key,
                    CONF_STOP_NUMBER: stop.number,
                    CONF_STOP_NAME: stop.name,
                    CONF_ROUTE_KEY: route.key,
                    CONF_ROUTE_NUMBER: route.number,
                },
            )

        options = [SelectOptionDict(value=r.key, label=r.label) for r in self._routes]
        schema = vol.Schema(
            {
                vol.Required(CONF_ROUTE_KEY): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
            }
        )
        return self.async_show_form(
            step_id="route",
            data_schema=schema,
            description_placeholders={"stop_number": str(stop.number), "stop_name": stop.name},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._client(user_input[CONF_API_KEY]).async_get_stop(
                    entry.data[CONF_STOP_NUMBER]
                )
            except InvalidApiKey:
                errors[CONF_API_KEY] = "invalid_api_key"
            except StopNotFound:
                errors["base"] = "stop_not_found"
            except WinnipegTransitError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: user_input[CONF_API_KEY]}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): API_KEY_SELECTOR}),
            errors=errors,
            description_placeholders={"stop_number": str(entry.data[CONF_STOP_NUMBER])},
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_config_flow.py -v`, then `.venv/bin/pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add custom_components/winnipeg_transit/config_flow.py tests/test_config_flow.py
WPG_TRANSIT_KEY=$(cat /tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key) scripts/check-secrets.sh
git commit -m "Add config flow with route picker and reauth"
```

---

### Task 6: README, CI, live smoke check and push

**Files:**
- Modify: `README.md` (replace the stub)
- Create: `.github/workflows/validate.yml`

**Interfaces:**
- Consumes: everything above.
- Produces: branch `feature/initial-integration` pushed to `origin`.

- [ ] **Step 1: Write the README**

`README.md`:
````markdown
# Winnipeg Transit for Home Assistant

Next-bus sensors for a Winnipeg Transit stop, using the official
[Winnipeg Transit Open Data API v4](https://api.winnipegtransit.com/home/api/v4).

For one stop and one route you get:

| Entity | What it shows |
|---|---|
| **Next bus** (`sensor.stop_<stop>_<route>_next_bus`) | When the first bus in the next 60 minutes leaves, using the live estimate when there is one. Attributes: `scheduled`, `estimated`, `destination`, `variant`, `bus_id`, `delay_minutes`, `cancelled`, `next_running`, `upcoming` (every departure in the hour). |
| **Status** (`sensor.stop_<stop>_<route>_status`) | `on_time`, `delayed`, `early` (a minute or more off schedule), `cancelled`, or `no_service` when no bus is due within the hour. |

Data refreshes every 60 seconds.

## Install

1. Get a free API key: sign up at https://api.winnipegtransit.com/home/users/new.
2. In HACS → ⋮ → **Custom repositories**, add `https://github.com/allangood/ha-wpg-transit` with category **Integration**, then install **Winnipeg Transit** and restart Home Assistant.
3. Settings → Devices & services → **Add integration** → **Winnipeg Transit**. Enter the API key and the stop number (shown on the stop sign or at winnipegtransit.com), then pick a route.

Add the integration again for each extra stop or route.

## Example: notify when the bus is late

```yaml
triggers:
  - trigger: state
    entity_id: sensor.stop_10641_blue_status
    to: delayed
actions:
  - action: notify.notify
    data:
      message: >
        The {{ state_attr('sensor.stop_10641_blue_next_bus', 'destination') }} bus is
        {{ state_attr('sensor.stop_10641_blue_next_bus', 'delay_minutes') }} min late.
```

## Development

```bash
uv venv --python 3.13 .venv
uv pip install --python .venv -r requirements_test.txt
.venv/bin/pytest
```

Never commit an API key. Tests use a dummy key and mocked HTTP. Before committing, run
`WPG_TRANSIT_KEY=<your key> scripts/check-secrets.sh`.

Data provided by permission of Winnipeg Transit, a department of The City of Winnipeg.
This project is not affiliated with or endorsed by Winnipeg Transit or The City of Winnipeg.
````

- [ ] **Step 2: Write the CI workflow**

`.github/workflows/validate.yml`:
```yaml
name: Validate

on:
  push:
  pull_request:

jobs:
  hassfest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: home-assistant/actions/hassfest@master

  hacs:
    runs-on: ubuntu-latest
    steps:
      - uses: hacs/action@main
        with:
          category: integration
          ignore: brands

  tests:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv venv --python 3.13 .venv
      - run: uv pip install --python .venv -r requirements_test.txt
      - run: .venv/bin/pytest -q
```

- [ ] **Step 3: Run the full suite and a live smoke check**

Run: `.venv/bin/pytest -q`
Expected: all pass.

Live smoke check against the real API (key from the env var only, nothing written to the repo):
```bash
WPG_TRANSIT_KEY=$(cat /tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key) \
.venv/bin/python - <<'EOF'
import asyncio, os
from datetime import datetime, timedelta
import aiohttp
from custom_components.winnipeg_transit.api import WinnipegTransitClient
from custom_components.winnipeg_transit.const import WINNIPEG_TZ
from custom_components.winnipeg_transit.coordinator import build_schedule, departure_status

async def main():
    async with aiohttp.ClientSession() as s:
        c = WinnipegTransitClient(s, os.environ["WPG_TRANSIT_KEY"])
        print(await c.async_get_stop(10641))
        print([r.label for r in await c.async_get_routes(10641)])
        now = datetime.now(WINNIPEG_TZ)
        deps = await c.async_get_departures(10641, "BLUE", now - timedelta(minutes=15), now + timedelta(minutes=60))
        data = build_schedule(deps, now)
        print(len(data.departures), data.first and data.first.effective, departure_status(data.first))
asyncio.run(main())
EOF
```
Expected: the stop name, the five route labels, and a count + next time + status for BLUE.

- [ ] **Step 4: Commit and push**

```bash
git add README.md .github
WPG_TRANSIT_KEY=$(cat /tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key) scripts/check-secrets.sh
git log -p --all | grep -qF "$(cat /tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key)" && echo "KEY IN HISTORY - STOP" || echo "history clean"
git commit -m "Add README and CI validation"
git push -u origin feature/initial-integration
```
Expected: `check-secrets: clean`, `history clean`, branch pushed. Report the CI result (`gh run list --branch feature/initial-integration`).

- [ ] **Step 5: Hand-off notes for the user (no code)**

Tell the user: merge the branch (or open a PR) into `main`; HACS also wants a repo description and topics set on GitHub; after installing in HA, the entries will be added and `/workdir/homeassistant/CLAUDE.md` updated (Custom integrations list) — that is a separate step done through the HA MCP after install.
