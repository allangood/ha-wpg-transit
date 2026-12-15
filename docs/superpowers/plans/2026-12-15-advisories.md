# Per-stop Service Advisories Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each stop device gets an **Advisories** sensor whose state is the number of Winnipeg Transit service advisories and system messages that affect that stop, with the items in an attribute.

**Architecture:** `api.py` gains an `Advisory` dataclass and two fetch methods. One `AdvisoryCoordinator` per config entry polls both endpoints every 10 minutes; `entry.runtime_data` becomes a `WinnipegTransitData` holding it next to the per-stop schedule coordinators. A pure function `advisories_for_stop()` filters by route key / stop number tokens; each stop's `AdvisoriesSensor` renders its result.

**Tech Stack:** Python 3.14, Home Assistant custom integration, `DataUpdateCoordinator`, pytest + `pytest-homeassistant-custom-component` (`aioclient_mock`, `freezer`).

**Spec:** `docs/superpowers/specs/2026-12-15-advisories-design.md`

## Global Constraints
- Never commit an API key. Tests use `test-api-key`. Before every commit: `WPG_TRANSIT_KEY=<key> bash scripts/check-secrets.sh` (skip only if the key is not available, and say so).
- Test first: write the test, run it, watch it fail, then write the code.
- `api.py` is the only module that does HTTP. Wrap `KeyError/TypeError/ValueError` as `WinnipegTransitError(...) from None`. Never put the URL or aiohttp error text in a message.
- Use `_as_list()` on every list from the API; use `parse_time()` for API timestamps (naive Winnipeg local).
- Every user-facing string goes in `translations/en.json`; entities use `translation_key`.
- Advisory polling: `ADVISORY_UPDATE_INTERVAL = timedelta(minutes=10)`; 2 requests per poll per entry.
- Entity: `sensor.stop_<stop>_<route>_advisories`, unique id `{stop}_{route_key}_advisories`, attribute `advisories` is unrecorded.
- Release version `0.5.0`.
- Commands: `.venv/bin/pytest -q` (run from `/workdir/ha-wpg-transit`).

## Review Focus
1. Advisory endpoints down at startup (HTTP 500/503): next-bus sensors still load and update; the Advisories sensor is `unavailable`, never `0`. → Task 4 `test_advisories_unavailable_when_fetch_fails_but_buses_work`.
2. Revoked key seen by both the advisory and schedule coordinators: exactly one reauth flow. → Task 3 `test_revoked_key_on_advisories_starts_one_reauth`.
3. Short numeric routes and numbers inside dates/times/addresses (`(DEC 7/26)`, `11:00`, `1100`, `D11`): no false match. → Task 2 parametrized `test_mentions`.
4. API returns a single advisory as an object, or `null`/missing list: parsed as one / zero items, no crash. → Task 1 `test_service_advisories_single_object_and_null`.
5. Advisory with missing optional fields (no body, priority, updatedAt, category): listed, sorted last, sensor renders. → Task 1 `test_service_advisory_minimal_fields`, Task 2 `test_ordering`.

---

### Task 1: API — `Advisory` and the two fetch methods

**Files:**
- Modify: `custom_components/winnipeg_transit/api.py`
- Modify: `tests/conftest.py` (URLs + payload builder)
- Create: `tests/fixtures/service_advisories.json` (live capture)
- Test: `tests/test_api.py`

**Interfaces:**
- Produces:
  - `api.Advisory` (frozen dataclass): `key: str, kind: str, title: str, body: str, priority: int | None, category: str | None, updated_at: datetime | None`
  - `api.KIND_SERVICE_ADVISORY = "service_advisory"`, `api.KIND_SYSTEM_MESSAGE = "system_message"`
  - `WinnipegTransitClient.async_get_service_advisories() -> list[Advisory]`
  - `WinnipegTransitClient.async_get_system_messages() -> list[Advisory]`
  - conftest: `SERVICE_ADVISORIES_URL`, `SYSTEM_MESSAGES_URL`, `service_advisory(**overrides) -> dict`
  - conftest autouse fixture `advisory_api` → `FakeAdvisoryApi` with mutable `service: Any` (the value of `serviceAdvisories`), `system: Any`, `status: int`, `text: str`, and `register()`

- [ ] **Step 1: Capture the live fixture**

Needs the key in the environment (ask the user to run `! export WPG_TRANSIT_KEY=...` if `echo ${WPG_TRANSIT_KEY:+set}` prints nothing).

```bash
cd /workdir/ha-wpg-transit
curl -s "https://api.winnipegtransit.com/v4/service-advisories.json?api-key=$WPG_TRANSIT_KEY&json-camel-case=true" \
  | python3 -m json.tool > tests/fixtures/service_advisories.json
grep -c -F "$WPG_TRANSIT_KEY" tests/fixtures/service_advisories.json   # must print 0
python3 -c "import json;d=json.load(open('tests/fixtures/service_advisories.json'));a=d['serviceAdvisories'];print(len(a));[print(x['key'],x['priority'],x['updatedAt'],x['title'][:80]) for x in a]"
curl -s "https://api.winnipegtransit.com/v4/system-messages.json?api-key=$WPG_TRANSIT_KEY&json-camel-case=true"
```

Probe on 2026-12-15 (already recorded in the spec): 1 advisory, key `6372`, priority 3, `updatedAt` 2026-12-07T08:20:06, an active detour; no stale items, so **no `max-age`**. `system-messages` was `{"systemMessages":[]}`. If the capture now differs, update the counts in the Step 2 live-fixture test to match. If `system-messages` is non-empty, save it as `tests/fixtures/system_messages.json` and add a parse test for it.

- [ ] **Step 2: Add conftest helpers and write failing API tests**

Append to `tests/conftest.py` (after `STATUS_URL`):

```python
SERVICE_ADVISORIES_URL = f"{BASE}/service-advisories.json"
SYSTEM_MESSAGES_URL = f"{BASE}/system-messages.json"
```

and at the end of the module:

```python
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
```

Add the import `from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker, AiohttpClientMockResponse` and append the shared fake. **Why a fake instead of `aioclient_mock.get(URL, ...)`:** from Task 3 on, every entry setup calls both advisory URLs, and `aioclient_mock` uses the *first* registered mock that matches a URL. An autouse fixture registers first, so tests must change the fake's fields rather than register these two URLs themselves.

```python
class FakeAdvisoryApi:
    """Serves service-advisories and system-messages from mutable state.

    Registered for every test, so entry setup never hits an unmocked URL.
    Tests change .service / .system / .status / .text instead of registering URLs.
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


@pytest.fixture(autouse=True)
def advisory_api(aioclient_mock: AiohttpClientMocker) -> FakeAdvisoryApi:
    return FakeAdvisoryApi(aioclient_mock)
```

Append to `tests/test_api.py` (add `FakeAdvisoryApi, service_advisory` to the `.conftest` import, `from typing import Any`, and `Advisory, KIND_SERVICE_ADVISORY, KIND_SYSTEM_MESSAGE` to the api import):

```python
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
```

Check that `datetime`, `pytest`, `WPG`, `InvalidApiKey`, `WinnipegTransitError` are already imported at the top of `tests/test_api.py`; add any that are missing.

- [ ] **Step 3: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_api.py -q`
Expected: collection error / FAIL: `ImportError: cannot import name 'Advisory'`.

- [ ] **Step 4: Implement in `api.py`**

Add after the `Departure` dataclass:

```python
KIND_SERVICE_ADVISORY = "service_advisory"
KIND_SYSTEM_MESSAGE = "system_message"


@dataclass(frozen=True)
class Advisory:
    """A service advisory or a system message."""

    key: str
    kind: str
    title: str
    body: str
    priority: int | None
    category: str | None
    updated_at: datetime | None
```

Add after `_parse_departure`:

```python
def _optional_str(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _parse_service_advisory(raw: dict[str, Any]) -> Advisory:
    priority = raw.get("priority")
    updated = raw.get("updatedAt")
    return Advisory(
        key=str(raw["key"]),
        kind=KIND_SERVICE_ADVISORY,
        title=str(raw["title"]).strip(),
        body=str(raw.get("body") or "").strip(),
        priority=int(priority) if priority not in (None, "") else None,
        category=_optional_str(raw.get("category")),
        updated_at=parse_time(updated) if updated else None,
    )


def _parse_system_message(raw: dict[str, Any], index: int) -> Advisory | None:
    """The live shape is unverified (always empty so far): use whichever text field exists."""

    def first(*fields: str) -> str | None:
        return next((t for f in fields if (t := _optional_str(raw.get(f)))), None)

    title = first("title", "message", "text", "description")
    if title is None:
        return None
    body = next(
        (t for f in ("message", "text", "body") if (t := _optional_str(raw.get(f))) and t != title),
        "",
    )
    updated = raw.get("updatedAt")
    priority = raw.get("priority")
    return Advisory(
        key=str(raw.get("key", index)),
        kind=KIND_SYSTEM_MESSAGE,
        title=title,
        body=body,
        priority=int(priority) if priority not in (None, "") else None,
        category=_optional_str(raw.get("category")),
        updated_at=parse_time(updated) if updated else None,
    )
```

Add to `WinnipegTransitClient`:

```python
    async def async_get_service_advisories(self) -> list[Advisory]:
        data = await self._get("service-advisories.json")
        try:
            return [_parse_service_advisory(raw) for raw in _as_list(data["serviceAdvisories"])]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WinnipegTransitError("Unexpected service advisories response") from None

    async def async_get_system_messages(self) -> list[Advisory]:
        data = await self._get("system-messages.json")
        try:
            parsed = (
                _parse_system_message(raw, index)
                for index, raw in enumerate(_as_list(data["systemMessages"]))
            )
            return [message for message in parsed if message is not None]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WinnipegTransitError("Unexpected system messages response") from None
```

Note `_get` builds `f"{API_BASE_URL}/{path}"`; existing calls pass paths like `"routes.json"`, so these paths are correct. If Step 1 decided on `max-age`, pass `{"max-age": "<value>"}` as params.

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_api.py -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
WPG_TRANSIT_KEY=$WPG_TRANSIT_KEY bash scripts/check-secrets.sh
git add custom_components/winnipeg_transit/api.py tests/conftest.py tests/test_api.py tests/fixtures/service_advisories.json
git commit -m "API: service advisories and system messages"
```

---

### Task 2: Matching — `advisories_for_stop()`

**Files:**
- Modify: `custom_components/winnipeg_transit/coordinator.py`
- Test: `tests/test_coordinator.py`

**Interfaces:**
- Consumes: `api.Advisory`, `api.KIND_SERVICE_ADVISORY`, `api.KIND_SYSTEM_MESSAGE`
- Produces:
  - `coordinator.MATCHED_BY_SYSTEM = "system"`, `MATCHED_BY_STOP = "stop"`, `MATCHED_BY_ROUTE = "route"`
  - `coordinator.MatchedAdvisory` (frozen dataclass): `advisory: Advisory, matched_by: str`
  - `coordinator.mentions(text: str, token: str) -> bool`
  - `coordinator.advisories_for_stop(advisories: list[Advisory], stop_number: int, route_key: str) -> list[MatchedAdvisory]`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_coordinator.py` (add imports `from custom_components.winnipeg_transit.api import Advisory` — extend the existing api import — and `MatchedAdvisory, advisories_for_stop, mentions` to the coordinator import):

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_coordinator.py -q`
Expected: FAIL with `ImportError: cannot import name 'MatchedAdvisory'`.

- [ ] **Step 3: Implement in `coordinator.py`**

Add `import re` at the top. Extend the api import with `Advisory, KIND_SYSTEM_MESSAGE`. Add after `build_schedule`:

```python
MATCHED_BY_SYSTEM = "system"
MATCHED_BY_STOP = "stop"
MATCHED_BY_ROUTE = "route"

# "(DEC 7/26) " or "(JAN 11) " at the start of an advisory title.
_DATE_TAG = re.compile(r"^\s*\([A-Za-z]{3,4}\.?\s*\d{1,2}(?:/\d{2,4})?\)\s*")


@dataclass(frozen=True)
class MatchedAdvisory:
    """An advisory that affects a stop, and why."""

    advisory: Advisory
    matched_by: str


def mentions(text: str, token: str) -> bool:
    """True when token appears as a whole word, not inside a number, time or date.

    The neighbours of the match may not be letters or digits, and may not be a
    ':' '/' '.' '-' that is itself next to a digit (11:00, 11/26, 11.5, 5-11, BLUE-1-U).
    """
    pattern = (
        r"(?<![A-Za-z0-9])(?<![0-9][:/.\-])"
        + re.escape(token)
        + r"(?![A-Za-z0-9])(?![:/.\-][0-9])"
    )
    return re.search(pattern, text, re.IGNORECASE) is not None


def _match_reason(advisory: Advisory, stop_number: int, route_key: str) -> str | None:
    if advisory.kind == KIND_SYSTEM_MESSAGE:
        return MATCHED_BY_SYSTEM
    text = f"{_DATE_TAG.sub('', advisory.title)}\n{advisory.body}"
    if mentions(text, str(stop_number)):
        return MATCHED_BY_STOP
    if mentions(text, route_key):
        return MATCHED_BY_ROUTE
    return None


def _sort_key(match: MatchedAdvisory) -> tuple[int, int, float]:
    advisory = match.advisory
    updated = advisory.updated_at
    return (
        0 if match.matched_by == MATCHED_BY_SYSTEM else 1,
        advisory.priority if advisory.priority is not None else 99,
        -updated.timestamp() if updated else float("inf"),
    )


def advisories_for_stop(
    advisories: list[Advisory], stop_number: int, route_key: str
) -> list[MatchedAdvisory]:
    """Advisories that affect one stop+route, most important first."""
    matches = [
        MatchedAdvisory(advisory, reason)
        for advisory in advisories
        if (reason := _match_reason(advisory, stop_number, route_key)) is not None
    ]
    return sorted(matches, key=_sort_key)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_coordinator.py -q`
Expected: all PASS.

- [ ] **Step 5: Run the matcher over the live fixture (sanity check, no commit of output)**

```bash
.venv/bin/python - <<'EOF'
import json
from custom_components.winnipeg_transit.api import _parse_service_advisory
from custom_components.winnipeg_transit.coordinator import advisories_for_stop
items=[_parse_service_advisory(r) for r in json.load(open("tests/fixtures/service_advisories.json"))["serviceAdvisories"]]
for stop, route in [(10641,"BLUE"),(10641,"11"),(10164,"43")]:
    print(stop, route, [(m.matched_by, m.advisory.title[:60]) for m in advisories_for_stop(items, stop, route)])
EOF
```

Read the output. Any match that is obviously wrong is a bug: add it as a `test_mentions` case and fix before committing.

- [ ] **Step 6: Commit**

```bash
git add custom_components/winnipeg_transit/coordinator.py tests/test_coordinator.py
git commit -m "Match advisories to a stop by route key or stop number"
```

---

### Task 3: `AdvisoryCoordinator` and `runtime_data` refactor

**Files:**
- Modify: `custom_components/winnipeg_transit/const.py`
- Modify: `custom_components/winnipeg_transit/coordinator.py`
- Modify: `custom_components/winnipeg_transit/__init__.py`
- Modify: `custom_components/winnipeg_transit/sensor.py` (only the `runtime_data` access)
- Modify: `tests/test_sensor.py:224`, `tests/test_config_flow.py:114` and `:294`
- Test: `tests/test_coordinator.py`, `tests/test_config_flow.py`

**Interfaces:**
- Consumes: `WinnipegTransitClient.async_get_service_advisories()`, `.async_get_system_messages()`, conftest `advisory_api` / `FakeAdvisoryApi` (Task 1)
- Produces:
  - `const.ADVISORY_UPDATE_INTERVAL = timedelta(minutes=10)`
  - `coordinator.AdvisoryCoordinator(hass, entry, client)`; `DataUpdateCoordinator[list[Advisory]]`
  - `coordinator.WinnipegTransitData` dataclass: `schedules: dict[str, WinnipegTransitCoordinator]`, `advisories: AdvisoryCoordinator`
  - `type WinnipegTransitConfigEntry = ConfigEntry[WinnipegTransitData]`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_coordinator.py` (import `AdvisoryCoordinator` from the coordinator module, and `FakeAdvisoryApi, service_advisory` from `.conftest`):

```python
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
```

Append to `tests/test_config_flow.py` (import `FakeAdvisoryApi` from `.conftest`):

```python
async def test_revoked_key_on_advisories_starts_one_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    advisory_api: FakeAdvisoryApi,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    """Review focus 2: both coordinators see the revoked key at setup; one reauth flow."""
    freezer.move_to(NOW)
    advisory_api.status, advisory_api.text = 500, "Invalid API Key"
    aioclient_mock.get(SCHEDULE_URL, status=500, text="Invalid API Key")
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == "reauth"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_coordinator.py tests/test_config_flow.py -q`
Expected: FAIL with `ImportError: cannot import name 'AdvisoryCoordinator'`.

- [ ] **Step 3: Implement**

`const.py`, after `LOOKBACK`:

```python
ADVISORY_UPDATE_INTERVAL = timedelta(minutes=10)
```

`coordinator.py`: import `ADVISORY_UPDATE_INTERVAL` from const; replace the `type WinnipegTransitConfigEntry = ...` line with:

```python
type WinnipegTransitConfigEntry = ConfigEntry[WinnipegTransitData]
```

and add at the end of the module:

```python
class AdvisoryCoordinator(DataUpdateCoordinator[list[Advisory]]):
    """Fetch service advisories and system messages for the whole entry."""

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
            name=f"{DOMAIN} advisories",
            update_interval=ADVISORY_UPDATE_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> list[Advisory]:
        try:
            service = await self.client.async_get_service_advisories()
            system = await self.client.async_get_system_messages()
        except InvalidApiKey as err:
            raise ConfigEntryAuthFailed("Winnipeg Transit rejected the API key") from err
        except WinnipegTransitError as err:
            raise UpdateFailed(str(err)) from err
        return service + system


@dataclass
class WinnipegTransitData:
    """What a loaded entry keeps in runtime_data."""

    schedules: dict[str, WinnipegTransitCoordinator]
    advisories: AdvisoryCoordinator
```

(`type` aliases are lazily evaluated, so referencing `WinnipegTransitData` before its definition is fine.)

`__init__.py` `async_setup_entry` becomes:

```python
async def async_setup_entry(hass: HomeAssistant, entry: WinnipegTransitConfigEntry) -> bool:
    """Create the advisory coordinator and one schedule coordinator per stop subentry."""
    client = WinnipegTransitClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    # async_refresh (not first_refresh): a failing fetch leaves its sensors unavailable
    # instead of failing setup. An invalid key still starts reauth from inside the coordinator.
    advisories = AdvisoryCoordinator(hass, entry, client)
    await advisories.async_refresh()
    schedules: dict[str, WinnipegTransitCoordinator] = {}
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != SUBENTRY_TYPE_STOP:
            continue
        coordinator = WinnipegTransitCoordinator(hass, entry, subentry, client)
        await coordinator.async_refresh()
        schedules[subentry_id] = coordinator
    entry.runtime_data = WinnipegTransitData(schedules=schedules, advisories=advisories)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True
```

and its import line becomes `from .coordinator import AdvisoryCoordinator, WinnipegTransitConfigEntry, WinnipegTransitCoordinator, WinnipegTransitData`.

`sensor.py` `async_setup_entry`: change `entry.runtime_data.items()` to `entry.runtime_data.schedules.items()`.

- [ ] **Step 4: Update existing tests for the new calls**

`tests/test_sensor.py` in `test_two_stops_create_four_sensors`, replace the `routes = ...` line with:

```python
    routes = sorted(
        url.query["route"] for _, url, _, _ in aioclient_mock.mock_calls if "route" in url.query
    )
```

`tests/test_config_flow.py`: in `test_key_step_errors_then_recover` and `test_revoked_key_with_two_stops_starts_one_reauth`, directly after each `aioclient_mock.clear_requests()`, add `advisory_api.register()` and add `advisory_api: FakeAdvisoryApi` to the test's parameters.

- [ ] **Step 5: Run the full suite**

Run: `.venv/bin/pytest -q`
Expected: all PASS. Also run `.venv/bin/pytest -q -p no:randomly 2>&1 | grep -i "no mock registered\|unexpected error"` → no output.

- [ ] **Step 6: Commit**

```bash
git add custom_components/winnipeg_transit tests
git commit -m "Advisory coordinator shared by all stops; runtime_data holds both"
```

---

### Task 4: `AdvisoriesSensor`

**Files:**
- Modify: `custom_components/winnipeg_transit/sensor.py`
- Create: `custom_components/winnipeg_transit/icons.json`
- Modify: `custom_components/winnipeg_transit/translations/en.json`
- Test: `tests/test_sensor.py`

**Interfaces:**
- Consumes: `AdvisoryCoordinator`, `advisories_for_stop`, `MatchedAdvisory`, `WinnipegTransitData`, `CONF_STOP_NUMBER`, `CONF_ROUTE_KEY`
- Produces: `sensor.AdvisoriesSensor(coordinator: AdvisoryCoordinator, subentry: ConfigSubentry)`; entity `sensor.stop_<stop>_<route>_advisories`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_sensor.py` (import `FakeAdvisoryApi, service_advisory` from `.conftest`):

```python
ADVISORIES = "sensor.stop_10641_blue_advisories"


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
            "updated_at": "2026-12-07T08:20:06-06:00",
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
```

Also update `test_removing_a_stop_removes_its_entities`: after the `NEXT_BUS` registry assertion add `assert er.async_get(hass).async_get(ADVISORIES) is None`. (Move the `ADVISORIES = ...` constant up next to `STATUS`.)

Note on `updated_at`: `service_advisory()` has `updatedAt: 2026-12-07T08:20:06`, Winnipeg is UTC−6 in December, so the ISO string is `2026-12-07T08:20:06-06:00`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_sensor.py -q`
Expected: the new tests FAIL (`state is None` for `sensor.stop_10641_blue_advisories`).

- [ ] **Step 3: Implement**

`sensor.py`: update imports:

```python
from homeassistant.config_entries import ConfigSubentry

from .const import ATTRIBUTION, CONF_ROUTE_KEY, CONF_STOP_NAME, CONF_STOP_NUMBER, DOMAIN, STATUS_OPTIONS
from .coordinator import (
    AdvisoryCoordinator,
    MatchedAdvisory,
    WinnipegTransitConfigEntry,
    WinnipegTransitCoordinator,
    advisories_for_stop,
    departure_status,
)
```

Replace `async_setup_entry` body:

```python
    data = entry.runtime_data
    for subentry_id, coordinator in data.schedules.items():
        async_add_entities(
            [
                NextBusSensor(coordinator),
                StatusSensor(coordinator),
                AdvisoriesSensor(data.advisories, coordinator.subentry),
            ],
            config_subentry_id=subentry_id,
        )
```

Add a device helper and use it in `WinnipegTransitEntity.__init__` (`self._attr_device_info = _stop_device_info(subentry)`):

```python
def _stop_device_info(subentry: ConfigSubentry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, str(subentry.unique_id))},
        name=subentry.title,
        manufacturer="Winnipeg Transit",
        model=subentry.data[CONF_STOP_NAME],
        entry_type=DeviceEntryType.SERVICE,
    )
```

Add at the end:

```python
def _advisory_attributes(match: MatchedAdvisory) -> dict[str, Any]:
    advisory = match.advisory
    return {
        "title": advisory.title,
        "body": advisory.body,
        "priority": advisory.priority,
        "category": advisory.category,
        "updated_at": _iso(advisory.updated_at),
        "type": advisory.kind,
        "matched_by": match.matched_by,
    }


class AdvisoriesSensor(CoordinatorEntity[AdvisoryCoordinator], SensorEntity):
    """How many advisories and system messages affect this stop+route."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    _attr_translation_key = "advisories"
    # Bodies are long markdown; keep them out of the recorder database.
    _unrecorded_attributes = frozenset({"advisories"})

    def __init__(self, coordinator: AdvisoryCoordinator, subentry: ConfigSubentry) -> None:
        super().__init__(coordinator)
        self._stop_number: int = subentry.data[CONF_STOP_NUMBER]
        self._route_key: str = subentry.data[CONF_ROUTE_KEY]
        self._attr_unique_id = f"{subentry.unique_id}_advisories"
        self._attr_device_info = _stop_device_info(subentry)

    def _matches(self) -> list[MatchedAdvisory]:
        return advisories_for_stop(self.coordinator.data, self._stop_number, self._route_key)

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self._matches())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self.coordinator.data is None:
            return {}
        return {"advisories": [_advisory_attributes(m) for m in self._matches()]}
```

Create `custom_components/winnipeg_transit/icons.json`:

```json
{
  "entity": {
    "sensor": {
      "advisories": {
        "default": "mdi:bus-alert"
      }
    }
  }
}
```

`translations/en.json`, inside `entity.sensor`, after `status`:

```json
      "advisories": {
        "name": "Advisories"
      }
```

- [ ] **Step 4: Run the full suite**

Run: `.venv/bin/pytest -q`
Expected: all PASS. (The icon comes from `icons.json`, which HA does not write to state; hassfest in CI validates the file.)

- [ ] **Step 5: Commit**

```bash
git add custom_components/winnipeg_transit tests/test_sensor.py
git commit -m "Advisories sensor per stop"
```

---

### Task 5: Docs, API skill, version 0.5.0

**Files:**
- Modify: `README.md`, `CLAUDE.md`, `.claude/skills/winnipeg-transit-api/SKILL.md`, `.claude/skills/winnipeg-transit-api/reference.md`, `custom_components/winnipeg_transit/manifest.json`

- [ ] **Step 1: README**

In the entity table, add a row after Status:

```markdown
| **Advisories** (`sensor.stop_<stop>_<route>_advisories`) | How many Winnipeg Transit service advisories and system messages affect this stop. An advisory counts when its title or text names the route (e.g. `BLUE`, `43`) or the stop number; every system message counts. Attribute `advisories`: a list of `title`, `body`, `priority` (1 is highest), `category`, `updated_at`, `type` and `matched_by` (`route`, `stop` or `system`). |
```

Change "Data refreshes every 60 seconds." to "Bus times refresh every 60 seconds; advisories every 10 minutes (shared by all stops)."

Add a section after the "notify when the bus is late" example:

````markdown
## Example: notify about a new advisory for your stop

```yaml
triggers:
  - trigger: state
    entity_id: sensor.stop_10641_blue_advisories
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.state | int(0) > trigger.from_state.state | int(0) }}"
actions:
  - action: notify.notify
    data:
      title: Winnipeg Transit advisory
      message: "{{ state_attr('sensor.stop_10641_blue_advisories', 'advisories')[0].title }}"
```

Advisories don't list affected routes or stops in a structured way, so matching is a text search.
An advisory that describes an area without naming your route or stop is missed, and a short
numeric route can occasionally match an unrelated number; `matched_by` shows why each one counted.
````

- [ ] **Step 2: Repo `CLAUDE.md`**

- Intro list: add `- **Advisories**: a count sensor of service advisories (route key or stop number named in the text) and system messages (always) affecting the stop.`
- Layout table, `coordinator.py` row: replace with `One schedule coordinator per stop subentry and one AdvisoryCoordinator per entry (10 min); entry.runtime_data is WinnipegTransitData(schedules: subentry_id → coordinator, advisories). Handles polling, the time window, sorting, departure_status(), advisories_for_stop() matching, and mapping errors to HA exceptions`.
- Add a row: `| icons.json | Entity icons (Advisories) |`.
- Tests row: append `. tests/conftest.py's autouse advisory_api fake serves the two advisory URLs; change its fields instead of registering them`.

- [ ] **Step 3: API skill**

`reference.md`, "Service advisories" section: add the request with no filters used by the integration, the 2026-12-15 probe (1 active advisory, 8 days old; no stale items, so no `max-age`), and the title date-tag format `(MON D/YY)`. In "Statuses, holidays, system messages": mark the `system-messages` item shape **unverified** and list the fields the parser accepts (`title|message|text|description`, body from `message|text|body`).

`SKILL.md`, step 4 of "Adding an endpoint or sensor": replace "(or add a second coordinator if the cadence differs; advisories don't need 60 s)" with "(or, if the cadence differs, a coordinator on the entry like `AdvisoryCoordinator`, stored on `WinnipegTransitData`)".

- [ ] **Step 4: Version**

`manifest.json`: `"version": "0.5.0"`.

- [ ] **Step 5: Verify and commit**

```bash
.venv/bin/pytest -q
WPG_TRANSIT_KEY=$WPG_TRANSIT_KEY bash scripts/check-secrets.sh
git add README.md CLAUDE.md .claude/skills custom_components/winnipeg_transit/manifest.json
git commit -m "Docs for the Advisories sensor; 0.5.0"
```

Expected: all PASS; `check-secrets: clean`.
