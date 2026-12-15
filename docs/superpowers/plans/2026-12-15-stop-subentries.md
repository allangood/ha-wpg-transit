# Stop Subentries Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ask for the API key once. Each stop+route becomes a config subentry, added with an "Add stop" button.

**Architecture:** The config entry (VERSION 2) holds only the API key. Each `stop` subentry gets its own `WinnipegTransitCoordinator`, and `entry.runtime_data` maps `subentry_id` to its coordinator. Entities are added per subentry with `config_subentry_id`. The main flow is key → stop → route, which creates the entry plus its first subentry. `StopSubentryFlow` is stop → route. Both share module-level helpers.

**Tech Stack:** Home Assistant config subentries (`ConfigSubentryFlow`, `ConfigSubentryData`, `async_add_entities(config_subentry_id=…)`), pytest-homeassistant-custom-component (`MockConfigEntry(subentries_data=…)`, `hass.config_entries.subentries`).

**Spec:** `docs/superpowers/specs/2026-12-15-stop-subentries-design.md`

## Global Constraints
- Entry `VERSION = 2`, title `Winnipeg Transit`, `data = {api_key}`. There is no migration: `async_migrate_entry` returns `False` for version 1 and logs `Remove the integration and add it again`.
- Subentry type `stop`. Title `Stop {stop} – {route_number}` (en dash). unique_id `{stop}_{route_key}`. Data `{stop_number, stop_name, route_key, route_number}`.
- Entity unique ids are unchanged: `{subentry.unique_id}_next_bus` and `{subentry.unique_id}_status`. The device identifier is `(winnipeg_transit, subentry.unique_id)`.
- `manifest.json`: `"single_config_entry": true` and `"version": "0.3.0"`. `hacs.json`: `"homeassistant": "2025.3.0"`.
- Key validation uses `GET statuses/schedule.json`, which returns 500 `Invalid API Key` for a bad key (verified live).
- Never commit the real key. Run `scripts/check-secrets.sh` before every commit. The key file is `/tmp/claude-1000/-workdir-homeassistant/27b828ee-5d4e-43a5-bb00-0f6254854aca/scratchpad/wt/.key`.

## Review Focus
1. **One broken stop must not take down the others.** If a stop starts returning `Stop Schedule Not Found` (it was removed), only that stop's sensors should be unavailable. *The plan departs from the spec here.* Setup uses `coordinator.async_refresh()` per stop instead of `async_config_entry_first_refresh`, so the entry loads and the failed stops show unavailable. Test in Task 2.
2. **The API is down at HA startup.** The entry still loads, every sensor is unavailable, and the stops recover on the next poll. They are not left stuck. Test in Task 2.
3. **A revoked key with several stops** starts exactly one reauth flow, not one per stop. Test in Task 3.
4. **Removing a stop** removes its device and entities. They must not linger as "unavailable" orphans. Test in Task 2.
5. **A second "Add integration"** aborts with `single_instance_allowed`, with readable text, because custom integrations can't use `[%key:…%]` references. Test in Task 3.

---

### Task 1: Key validation call

**Files:** Modify `custom_components/winnipeg_transit/api.py`, `tests/conftest.py`. Test: `tests/test_api.py`.

**Interfaces:** Produces `WinnipegTransitClient.async_validate_key() -> None` (raises `InvalidApiKey` / `WinnipegTransitError`), plus `STATUS_URL` in `tests/conftest.py`.

- [ ] **Step 1: Write the failing tests.** In `tests/conftest.py`, add after `SCHEDULE_URL`:
```python
STATUS_URL = f"{BASE}/statuses/schedule.json"
```
Append to `tests/test_api.py` (and add `STATUS_URL` to its `from .conftest import (...)`):
```python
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
```
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_api.py -q`. Expected: the 4 new tests FAIL with `AttributeError: ... has no attribute 'async_validate_key'`.
- [ ] **Step 3: Implement.** In `api.py`, add this method to `WinnipegTransitClient` after `_get`:
```python
    async def async_validate_key(self) -> None:
        """Check the key with a cheap call; raises InvalidApiKey if it is rejected."""
        await self._get("statuses/schedule.json")
```
- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_api.py -q`. Expected: all pass.
- [ ] **Step 5: Commit.** Run `git add custom_components/winnipeg_transit/api.py tests/conftest.py tests/test_api.py`, then the secret check, then `git commit -m "Add API key validation call"`.

---

### Task 2: Subentry data model: setup, coordinators, sensors

**Files:**
- Modify: `const.py`, `coordinator.py`, `__init__.py`, `sensor.py`, `config_flow.py` (only `VERSION = 2` here; Task 3 rewrites it), `manifest.json`, `hacs.json`, `tests/conftest.py`, `tests/test_coordinator.py`, `tests/test_sensor.py`.
- Test: `tests/test_sensor.py`, `tests/test_coordinator.py`.

**Interfaces:**
- Produces:
  - `const.SUBENTRY_TYPE_STOP = "stop"`
  - `type WinnipegTransitConfigEntry = ConfigEntry[dict[str, WinnipegTransitCoordinator]]`
  - `WinnipegTransitCoordinator(hass, entry, subentry: ConfigSubentry, client)` with attribute `subentry`
  - `async_migrate_entry`
  - conftest `stop_subentry(stop=10641, route="BLUE") -> ConfigSubentryData` and fixture `mock_entry` (version 2, one BLUE subentry)
- Note: `tests/test_config_flow.py` is replaced in Task 3, so this task's test command leaves it out.

- [ ] **Step 1: Update the test fixtures and write the failing tests.**

In `tests/conftest.py`, replace the `mock_entry` fixture and add the helper and imports:
```python
from homeassistant.config_entries import ConfigSubentryData
```
```python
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
```

In `tests/test_coordinator.py`, replace the `_coordinator` helper:
```python
async def _coordinator(hass: HomeAssistant, entry: MockConfigEntry) -> WinnipegTransitCoordinator:
    entry.add_to_hass(hass)
    subentry = next(iter(entry.subentries.values()))
    client = WinnipegTransitClient(async_get_clientsession(hass), API_KEY)
    return WinnipegTransitCoordinator(hass, entry, subentry, client)
```

In `tests/test_sensor.py`:
- Add `from homeassistant.config_entries import ConfigEntryState` if it's missing, plus `from homeassistant.helpers import entity_registry as er`.
- Add `from .conftest import stop_subentry` (and `ROUTES_URL` / `STOP_URL` are not needed).
- Replace `test_setup_retry_when_api_down` with the tests below.
- In `test_sensors_from_live_fixture`, after the device assertions, add:
```python
    subentry_id = next(iter(mock_entry.subentries))
    assert device.config_entries_subentries == {mock_entry.entry_id: {subentry_id}}
```
New and replacement tests:
```python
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
    routes = sorted(url.query["route"] for _, url, _, _ in aioclient_mock.mock_calls)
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
```
Also add `import pytest` to the `tests/test_sensor.py` imports.

- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_sensor.py tests/test_coordinator.py -q`. Expected: FAIL. The coordinator `__init__` signature doesn't match yet, and setup reads `entry.data[CONF_STOP_NUMBER]`.

- [ ] **Step 3: Implement.**

`const.py`, add:
```python
SUBENTRY_TYPE_STOP = "stop"
```

`coordinator.py`:
- Change the import line to `from homeassistant.config_entries import ConfigEntry, ConfigSubentry`.
- Change the type alias to `type WinnipegTransitConfigEntry = ConfigEntry[dict[str, WinnipegTransitCoordinator]]`.
- Replace `__init__` with:
```python
    def __init__(
        self,
        hass: HomeAssistant,
        entry: WinnipegTransitConfigEntry,
        subentry: ConfigSubentry,
        client: WinnipegTransitClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {subentry.unique_id}",
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.subentry = subentry
        self._stop_number: int = subentry.data[CONF_STOP_NUMBER]
        self._route_key: str = subentry.data[CONF_ROUTE_KEY]
```

`__init__.py`, the full file:
```python
"""The Winnipeg Transit integration: one API key, one subentry per stop+route."""
from __future__ import annotations

import logging

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import WinnipegTransitClient
from .const import SUBENTRY_TYPE_STOP
from .coordinator import WinnipegTransitConfigEntry, WinnipegTransitCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Create one coordinator per stop subentry and set up the sensors."""
    client = WinnipegTransitClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    coordinators: dict[str, WinnipegTransitCoordinator] = {}
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != SUBENTRY_TYPE_STOP:
            continue
        coordinator = WinnipegTransitCoordinator(hass, entry, subentry, client)
        # async_refresh (not first_refresh): one failing stop must not block the others.
        # An invalid key still starts reauth from inside the coordinator.
        await coordinator.async_refresh()
        coordinators[subentry_id] = coordinator
    entry.runtime_data = coordinators
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> None:
    """Reload when a stop is added or removed."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_migrate_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """0.3.0 changed the storage layout; old entries are not migrated."""
    if entry.version == 1:
        _LOGGER.error(
            "Winnipeg Transit 0.3 stores all stops under one entry. "
            "Remove the integration and add it again; entity IDs stay the same"
        )
        return False
    return True
```

`sensor.py`:
- Change the import to `from .const import ATTRIBUTION, CONF_STOP_NAME, DOMAIN, STATUS_OPTIONS`. It stays as is, because nothing new is needed.
- Replace `async_setup_entry` and `WinnipegTransitEntity.__init__`:
```python
async def async_setup_entry(
    hass: HomeAssistant,
    entry: WinnipegTransitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for subentry_id, coordinator in entry.runtime_data.items():
        async_add_entities(
            [NextBusSensor(coordinator), StatusSensor(coordinator)],
            config_subentry_id=subentry_id,
        )
```
```python
    def __init__(self, coordinator: WinnipegTransitCoordinator, key: str) -> None:
        super().__init__(coordinator)
        subentry = coordinator.subentry
        self._attr_translation_key = key
        self._attr_unique_id = f"{subentry.unique_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(subentry.unique_id))},
            name=subentry.title,
            manufacturer="Winnipeg Transit",
            model=subentry.data[CONF_STOP_NAME],
            entry_type=DeviceEntryType.SERVICE,
        )
```
- `NextBusSensor.native_value` and `extra_state_attributes` and `StatusSensor.native_value`: guard against `coordinator.data` being `None`. The first refresh may have failed, and HA can still read the value while the entity is unavailable. Add this at the start of each:
```python
        if self.coordinator.data is None:
            return None
```
  Use `return {}` instead in `extra_state_attributes`.

`config_flow.py`: change `VERSION = 1` to `VERSION = 2`. This is an interim change, and Task 3 replaces the file.

`manifest.json`: add `"single_config_entry": true` after `"requirements": [],`. Hassfest wants the keys sorted after domain and name, and `single_config_entry` sorts after `requirements` and before `version`. Set `"version": "0.3.0"`.

`hacs.json`: set `"homeassistant": "2025.3.0"`.

- [ ] **Step 4:** Run `.venv/bin/pytest tests/test_sensor.py tests/test_coordinator.py tests/test_api.py tests/test_packaging.py tests/test_scaffold.py -q`. Expected: all pass.
- [ ] **Step 5: Commit.** Run `git add -A custom_components hacs.json tests/conftest.py tests/test_sensor.py tests/test_coordinator.py`, then the secret check, then `git commit -m "Store stops as subentries: one coordinator and device per stop"`.

---

### Task 3: Config flow: key once, stop subentry flow, reauth

**Files:** Replace `custom_components/winnipeg_transit/config_flow.py`, `custom_components/winnipeg_transit/translations/en.json`, `tests/test_config_flow.py`.

**Interfaces:**
- Consumes: `async_validate_key` (Task 1), `SUBENTRY_TYPE_STOP`, the `mock_entry` fixture and `stop_subentry` (Task 2).
- Produces: `WinnipegTransitConfigFlow` (VERSION 2; steps `user`, `stop`, `route`, `reauth`, `reauth_confirm`) and `StopSubentryFlow` (steps `user`, `route`).

- [ ] **Step 1: Write the failing tests.**

`tests/test_config_flow.py`:
```python
"""Tests for the config flow, the stop subentry flow and reauth."""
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
    STATUS_URL,
    STOP_NAME,
    STOP_URL,
    load_fixture,
    stop_subentry,
)

STATUS_OK = {"status": {"name": "schedule", "value": "regular"}, "queryTime": "2026-12-15T08:14:00"}


@pytest.fixture
def mock_setup_entry() -> Generator[None]:
    with patch("custom_components.winnipeg_transit.async_setup_entry", return_value=True):
        yield


def _mock_stop_api(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    aioclient_mock.get(ROUTES_URL, json=load_fixture("routes.json"))


async def _start(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_full_flow_creates_entry_with_first_stop(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_setup_entry: None
) -> None:
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    _mock_stop_api(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f"  {API_KEY}\n"}
    )
    assert result["step_id"] == "stop"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    assert result["step_id"] == "route"
    assert result["description_placeholders"] == {"stop_number": "10641", "stop_name": STOP_NAME}
    options = result["data_schema"].schema[CONF_ROUTE_KEY].config["options"]
    assert {"value": "FX2", "label": "FX2 Main - St. Mary's"} in options

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "FX2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Winnipeg Transit"
    assert result["data"] == {CONF_API_KEY: API_KEY}
    entry = result["result"]
    assert entry.version == 2
    (subentry,) = entry.subentries.values()
    assert subentry.subentry_type == "stop"
    assert subentry.title == "Stop 10641 – FX2"
    assert subentry.unique_id == "10641_FX2"
    assert dict(subentry.data) == {
        CONF_STOP_NUMBER: 10641,
        CONF_STOP_NAME: STOP_NAME,
        CONF_ROUTE_KEY: "FX2",
        CONF_ROUTE_NUMBER: "FX2",
    }


@pytest.mark.parametrize(
    ("mock_kwargs", "errors"),
    [
        ({"status": 500, "text": "Invalid API Key"}, {CONF_API_KEY: "invalid_api_key"}),
        ({"exc": aiohttp.ClientError()}, {"base": "cannot_connect"}),
        ({"exc": TimeoutError()}, {"base": "cannot_connect"}),
    ],
)
async def test_key_step_errors_then_recover(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_kwargs: dict, errors: dict
) -> None:
    aioclient_mock.get(STATUS_URL, **mock_kwargs)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: API_KEY})
    assert result["step_id"] == "user"
    assert result["errors"] == errors

    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: API_KEY})
    assert result["step_id"] == "stop"


@pytest.mark.parametrize(
    ("mock_kwargs", "errors"),
    [
        ({"status": 404, "text": "Stop Not Found"}, {CONF_STOP_NUMBER: "stop_not_found"}),
        ({"exc": aiohttp.ClientError()}, {"base": "cannot_connect"}),
    ],
)
async def test_stop_step_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_kwargs: dict, errors: dict
) -> None:
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    aioclient_mock.get(STOP_URL, **mock_kwargs)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: API_KEY})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_STOP_NUMBER: 10641})
    assert result["step_id"] == "stop"
    assert result["errors"] == errors


async def test_second_install_aborts(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """Review focus 5."""
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def _start_subentry(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "stop"), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_add_stop_subentry_reloads_and_creates_sensors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    _mock_stop_api(aioclient_mock)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    assert result["step_id"] == "route"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "FX2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert {s.unique_id for s in mock_entry.subentries.values()} == {"10641_BLUE", "10641_FX2"}
    assert hass.states.get("sensor.stop_10641_fx2_next_bus") is not None
    _, url, _, _ = next(c for c in aioclient_mock.mock_calls if c[1].path.endswith("/stops/10641.json"))
    assert url.query["api-key"] == API_KEY


async def test_add_duplicate_stop_aborts(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    _mock_stop_api(aioclient_mock)
    mock_entry.add_to_hass(hass)
    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "BLUE"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("stop_kwargs", "routes_json", "expected"),
    [
        ({"status": 404, "text": "Stop Not Found"}, None, ("form", {CONF_STOP_NUMBER: "stop_not_found"})),
        ({"exc": TimeoutError()}, None, ("form", {"base": "cannot_connect"})),
        ({"status": 500, "text": "Invalid API Key"}, None, ("form", {"base": "invalid_api_key"})),
        (None, {"routes": []}, ("abort", "no_routes")),
    ],
)
async def test_add_stop_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
    stop_kwargs: dict | None,
    routes_json: dict | None,
    expected: tuple,
) -> None:
    if stop_kwargs is None:
        aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    else:
        aioclient_mock.get(STOP_URL, **stop_kwargs)
    aioclient_mock.get(ROUTES_URL, json=routes_json or load_fixture("routes.json"))
    mock_entry.add_to_hass(hass)
    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    kind, value = expected
    if kind == "abort":
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == value
    else:
        assert result["step_id"] == "user"
        assert result["errors"] == value


async def test_reauth_success(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: " new-test-key "}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_API_KEY] == "new-test-key"


async def test_reauth_invalid_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STATUS_URL, status=500, text="Invalid API Key")
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "still-bad"}
    )
    assert result["errors"] == {CONF_API_KEY: "invalid_api_key"}
    assert mock_entry.data[CONF_API_KEY] == API_KEY


async def test_revoked_key_with_two_stops_starts_one_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Review focus 3."""
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Winnipeg Transit",
        version=2,
        data={CONF_API_KEY: API_KEY},
        subentries_data=[stop_subentry(route="BLUE"), stop_subentry(route="FX2")],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.get(SCHEDULE_URL, status=500, text="Invalid API Key")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == "reauth"
```

- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_config_flow.py -q`. Expected: most tests FAIL, because there is no `stop` step and no subentry flow yet.

- [ ] **Step 3: Implement.**

`custom_components/winnipeg_transit/config_flow.py`:
```python
"""Config flow for Winnipeg Transit.

The API key is entered once, on the config entry. Each stop+route is a subentry
of type "stop", added from the integration page with "Add stop".
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant, callback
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

from .api import (
    InvalidApiKey,
    Route,
    Stop,
    StopNotFound,
    WinnipegTransitClient,
    WinnipegTransitError,
)
from .const import (
    CONF_ROUTE_KEY,
    CONF_ROUTE_NUMBER,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    DOMAIN,
    SUBENTRY_TYPE_STOP,
)

SIGNUP_URL = "https://api.winnipegtransit.com/home/users/new"
ENTRY_TITLE = "Winnipeg Transit"
KEY_SCHEMA = vol.Schema(
    {vol.Required(CONF_API_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}
)
STOP_SCHEMA = vol.Schema(
    {vol.Required(CONF_STOP_NUMBER): vol.All(vol.Coerce(int), vol.Range(min=1))}
)


def _client(hass: HomeAssistant, api_key: str) -> WinnipegTransitClient:
    return WinnipegTransitClient(async_get_clientsession(hass), api_key)


async def _lookup_stop(
    client: WinnipegTransitClient, stop_number: int
) -> tuple[Stop | None, list[Route], dict[str, str]]:
    """Fetch a stop and its routes; return (stop, routes, errors)."""
    try:
        stop = await client.async_get_stop(stop_number)
        routes = await client.async_get_routes(stop.number)
    except InvalidApiKey:
        return None, [], {"base": "invalid_api_key"}
    except StopNotFound:
        return None, [], {CONF_STOP_NUMBER: "stop_not_found"}
    except WinnipegTransitError:
        return None, [], {"base": "cannot_connect"}
    return stop, routes, {}


def _route_schema(routes: list[Route]) -> vol.Schema:
    options = [SelectOptionDict(value=r.key, label=r.label) for r in routes]
    return vol.Schema(
        {
            vol.Required(CONF_ROUTE_KEY): SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
            )
        }
    )


def _stop_placeholders(stop: Stop) -> dict[str, str]:
    return {"stop_number": str(stop.number), "stop_name": stop.name}


def _find_route(routes: list[Route], key: str) -> Route:
    return next(r for r in routes if r.key == key)


def _subentry_unique_id(stop: Stop, route: Route) -> str:
    return f"{stop.number}_{route.key}"


def _subentry_title(stop: Stop, route: Route) -> str:
    return f"Stop {stop.number} – {route.number}"


def _subentry_data(stop: Stop, route: Route) -> dict[str, Any]:
    return {
        CONF_STOP_NUMBER: stop.number,
        CONF_STOP_NAME: stop.name,
        CONF_ROUTE_KEY: route.key,
        CONF_ROUTE_NUMBER: route.number,
    }


class WinnipegTransitConfigFlow(ConfigFlow, domain=DOMAIN):
    """API key, then the first stop and route."""

    VERSION = 2

    def __init__(self) -> None:
        self._api_key = ""
        self._stop: Stop | None = None
        self._routes: list[Route] = []

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_TYPE_STOP: StopSubentryFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            try:
                await _client(self.hass, api_key).async_validate_key()
            except InvalidApiKey:
                errors[CONF_API_KEY] = "invalid_api_key"
            except WinnipegTransitError:
                errors["base"] = "cannot_connect"
            else:
                self._api_key = api_key
                return await self.async_step_stop()
        return self.async_show_form(
            step_id="user",
            data_schema=KEY_SCHEMA,
            errors=errors,
            description_placeholders={"signup_url": SIGNUP_URL},
        )

    async def async_step_stop(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            stop, routes, errors = await _lookup_stop(
                _client(self.hass, self._api_key), user_input[CONF_STOP_NUMBER]
            )
            if stop is not None:
                if not routes:
                    return self.async_abort(reason="no_routes")
                self._stop, self._routes = stop, routes
                return await self.async_step_route()
        return self.async_show_form(
            step_id="stop",
            data_schema=self.add_suggested_values_to_schema(STOP_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._stop is not None
        stop = self._stop
        if user_input is not None:
            route = _find_route(self._routes, user_input[CONF_ROUTE_KEY])
            return self.async_create_entry(
                title=ENTRY_TITLE,
                data={CONF_API_KEY: self._api_key},
                subentries=[
                    ConfigSubentryData(
                        subentry_type=SUBENTRY_TYPE_STOP,
                        title=_subentry_title(stop, route),
                        unique_id=_subentry_unique_id(stop, route),
                        data=_subentry_data(stop, route),
                    )
                ],
            )
        return self.async_show_form(
            step_id="route",
            data_schema=_route_schema(self._routes),
            description_placeholders=_stop_placeholders(stop),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            try:
                await _client(self.hass, api_key).async_validate_key()
            except InvalidApiKey:
                errors[CONF_API_KEY] = "invalid_api_key"
            except WinnipegTransitError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), data_updates={CONF_API_KEY: api_key}
                )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=KEY_SCHEMA, errors=errors
        )


class StopSubentryFlow(ConfigSubentryFlow):
    """Add one stop+route, using the entry's API key."""

    def __init__(self) -> None:
        self._stop: Stop | None = None
        self._routes: list[Route] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = self._get_entry().data[CONF_API_KEY]
            stop, routes, errors = await _lookup_stop(
                _client(self.hass, api_key), user_input[CONF_STOP_NUMBER]
            )
            if stop is not None:
                if not routes:
                    return self.async_abort(reason="no_routes")
                self._stop, self._routes = stop, routes
                return await self.async_step_route()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(STOP_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        assert self._stop is not None
        stop = self._stop
        if user_input is not None:
            route = _find_route(self._routes, user_input[CONF_ROUTE_KEY])
            unique_id = _subentry_unique_id(stop, route)
            if any(s.unique_id == unique_id for s in self._get_entry().subentries.values()):
                return self.async_abort(reason="already_configured")
            return self.async_create_entry(
                title=_subentry_title(stop, route),
                data=_subentry_data(stop, route),
                unique_id=unique_id,
            )
        return self.async_show_form(
            step_id="route",
            data_schema=_route_schema(self._routes),
            description_placeholders=_stop_placeholders(stop),
        )
```

`custom_components/winnipeg_transit/translations/en.json`:
```json
{
  "config": {
    "step": {
      "user": {
        "title": "Winnipeg Transit",
        "description": "Enter your Winnipeg Transit Open Data API key. Get a free key at {signup_url}.",
        "data": {
          "api_key": "API key"
        }
      },
      "stop": {
        "title": "First stop",
        "description": "Enter the stop number shown on the bus stop sign. You can add more stops later with \"Add stop\".",
        "data": {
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
        "description": "Winnipeg Transit rejected the API key. Enter a new key; it is used for every stop.",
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
      "single_instance_allowed": "Winnipeg Transit is already set up. Use \"Add stop\" on the integration page to add more stops.",
      "no_routes": "No routes serve this stop",
      "reauth_successful": "API key updated"
    }
  },
  "config_subentries": {
    "stop": {
      "initiate_flow": {
        "user": "Add stop"
      },
      "entry_type": "Stop",
      "step": {
        "user": {
          "title": "Add a stop",
          "description": "Enter the stop number shown on the bus stop sign.",
          "data": {
            "stop_number": "Stop number"
          }
        },
        "route": {
          "title": "Choose a route",
          "description": "Routes that serve stop {stop_number} ({stop_name}).",
          "data": {
            "route_key": "Route"
          }
        }
      },
      "error": {
        "invalid_api_key": "The API key was rejected. Re-authenticate the integration first.",
        "stop_not_found": "Stop not found",
        "cannot_connect": "Could not connect to the Winnipeg Transit API"
      },
      "abort": {
        "already_configured": "This stop and route are already added",
        "no_routes": "No routes serve this stop"
      }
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

- [ ] **Step 4:** Run `.venv/bin/pytest -q`. Expected: the whole suite passes.
- [ ] **Step 5: Commit.** Run `git add custom_components/winnipeg_transit/config_flow.py custom_components/winnipeg_transit/translations/en.json tests/test_config_flow.py`, then the secret check, then `git commit -m "Config flow: API key once, Add stop subentry flow, single reauth"`.

---

### Task 4: Docs, live check, push and PR

**Files:** Modify `README.md`, `CLAUDE.md`, `.claude/skills/winnipeg-transit-api/SKILL.md`.

- [ ] **Step 1: README.** Replace Install step 3 with:
  `3. Settings → Devices & services → **Add integration** → **Winnipeg Transit**. Enter the API key, then the first stop number and route. To add more stops, open the integration and click **Add stop**. It asks only for the stop and route, and every stop shares the key.`
  Replace `Add the integration again for each extra stop or route.` with a section:
  ```markdown
  ## Upgrading from 0.2.x
  0.3.0 keeps the API key once and every stop as a sub-entry, and it can't convert old entries. After updating, delete the old Winnipeg Transit entries and add the integration again. The sensors come back with the same entity IDs, so automations and dashboards keep working.
  ```
- [ ] **Step 2: CLAUDE.md.**
  - Change the first paragraph's "One config entry = one stop + one route" to "One config entry holds the API key; each stop + route is a config **subentry** (type `stop`) added with "Add stop"".
  - In the layout table, update `config_flow.py` to "Main flow (key → first stop → route), `StopSubentryFlow`, reauth".
  - Update `coordinator.py` to "one coordinator per stop subentry; `runtime_data` maps subentry_id → coordinator".
- [ ] **Step 3: Skill pattern.** In `SKILL.md` "Adding an endpoint or sensor", replace step 5 with:
  `5. **Entity**: entities belong to a stop subentry. Subclass \`WinnipegTransitEntity(coordinator, "<translation_key>")\`, whose unique id and device come from \`coordinator.subentry\`, and add it in \`sensor.async_setup_entry\` inside the per-subentry \`async_add_entities(..., config_subentry_id=subentry_id)\` call. Add the name and states to \`translations/en.json\`. Put attributes that change every poll in \`_unrecorded_attributes\`. Data shared by all stops (advisories, statuses) belongs on the entry, not on a subentry.`
- [ ] **Step 4: Run the suite and a live check.** Run `.venv/bin/pytest -q`, which should pass. Then run the live check with the real key from the env var: build a client and call `async_validate_key()` (expect no exception), then call `async_validate_key()` on a client with key `bad` (expect `InvalidApiKey`).
- [ ] **Step 5: Commit, push and open the PR.** Run the secret check, commit "Docs for subentries; release 0.3.0 notes", then `git push -u origin feature/subentries` and `gh pr create` against `main`. Then report the CI result.
