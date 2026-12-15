# Per-stop service advisories — design

_Date: 2026-12-15 · Target release: 0.5.0 (additive) · Builds on `2026-12-15-stop-subentries-design.md`_

## Goal
Tell the user when Winnipeg Transit publishes something that affects one of their stops, the way
weather integrations expose alerts: a sensor whose state is the number of active items, with the
items themselves in an attribute.

**Decisions made with the user**
- Purpose: alerts for *my* routes, not a city-wide feed.
- A service advisory affects a stop subentry when its text mentions the **route key or the stop number**.
- A **system message affects every stop**.
- Shape: one count sensor per stop (approach A). No binary sensor, no event entity.

**Success criteria**
- Each stop device gets a sensor **Advisories** (`sensor.stop_<stop>_<route>_advisories`, unique id `{stop}_{route_key}_advisories`).
- Its state is the number of matching items (system messages + matching service advisories). `0` when nothing matches.
- Its `advisories` attribute lists the matching items with title, body, priority and why each one matched.
- Advisories are fetched once per entry, not once per stop: 2 requests every 10 minutes regardless of how many stops exist.
- If the advisory fetch fails, the sensor becomes unavailable; it never falls back to `0`.
- An advisory fetch failure never prevents the next-bus sensors from setting up or updating.
- A rejected API key starts the existing reauth flow.

**Out of scope:** a city-wide sensor, an event entity, per-stop priority filters or options, notifications
built into the integration, holidays and `statuses`.

## API (`api.py`)
New frozen dataclass:

```python
@dataclass(frozen=True)
class Advisory:
    key: str
    kind: str            # "service_advisory" | "system_message"
    title: str
    body: str            # markdown for service advisories; "" if absent
    priority: int | None # 1 (highest) … 5; None for system messages without one
    category: str | None
    updated_at: datetime | None  # parse_time(); naive Winnipeg local
```

New client methods, both through `self._get` and wrapping `KeyError/TypeError/ValueError` as
`WinnipegTransitError(...) from None`:

| Method | Request | Parsing |
|---|---|---|
| `async_get_service_advisories()` | `GET service-advisories.json` (no filters) | `_as_list(data["serviceAdvisories"])`; fields `key, priority, title, body, category, updatedAt` (verified live, see the skill's `reference.md`) |
| `async_get_system_messages()` | `GET system-messages.json` | `_as_list(data["systemMessages"])` |

**System-message shape is unverified:** the live response was `{"systemMessages":[]}` on 2026-12-15.
Parse defensively: `key` from `key` (else the index), `title` from the first present of
`title`, `message`, `text`, `description`, and `body` from `message`/`text`/`body` when it differs from the title.
Items with no text are dropped. Document this in `reference.md` as unverified; replace with a real
fixture once one is seen.

**Expired advisories:** checked live on 2026-12-15: the list held 1 advisory (key 6372, priority 3,
updated 2026-12-07, an active detour) and nothing stale, so no `max-age` filter is used. The live
response is saved as `tests/fixtures/service_advisories.json` (key removed, `grep -F` checked).

## Matching (pure function in `coordinator.py`)

```python
def advisories_for_stop(
    advisories: list[Advisory], stop_number: int, route_key: str
) -> list[MatchedAdvisory]
```

`MatchedAdvisory` is a frozen dataclass `(advisory: Advisory, matched_by: str)` with
`matched_by` ∈ `"system"`, `"stop"`, `"route"` (first that applies, in that order).

Rules:
1. `kind == "system_message"` → always matches, `matched_by="system"`.
2. Text = title with a leading date tag removed (regex `^\s*\([A-Za-z]{3,4}\.?\s*\d{1,2}(/\d{2,4})?\)\s*`, e.g. `(DEC 7/26)`), plus `"\n"` plus body.
3. **Stop:** the stop number as a token.
4. **Route:** the route key as a token, case-insensitive.
5. A **token** match: the character before and the character after the match are not letters or digits,
   and are not one of `:` `/` `.` `-` when *that* separator is itself next to a digit on its far side.
   Examples for `11`: no match in `11:00`, `7/26`-style `11/26`, `1100`, `D11`, `11.5`, `5-11`; match in
   `routes 11, 43`, `Route 11.`, `(11)`. For `BLUE`: matches `Blue` and `BLUE.`; does not match `BLUE-1-U` (variant key).

Ordering of the result: system messages first, then priority ascending (1 first, `None` last), then
`updated_at` descending.

Known limit (documented in the README): this is text search, so an advisory can be missed if it
describes the area without naming the route or stop, and a short numeric route can still match an
unrelated number. `matched_by` exists so the user can see why something counted.

## Coordinator
`AdvisoryCoordinator(DataUpdateCoordinator[list[Advisory]])` in `coordinator.py`:
- One per config entry, `update_interval = ADVISORY_UPDATE_INTERVAL = timedelta(minutes=10)` (const).
- `_async_update_data` fetches both endpoints (sequentially; 2 requests) and returns service advisories + system messages.
- `InvalidApiKey` → `ConfigEntryAuthFailed`; `WinnipegTransitError` → `UpdateFailed`.

`entry.runtime_data` changes from `dict[str, WinnipegTransitCoordinator]` to:

```python
@dataclass
class WinnipegTransitData:
    schedules: dict[str, WinnipegTransitCoordinator]  # subentry_id → coordinator
    advisories: AdvisoryCoordinator
```

`async_setup_entry` creates the advisory coordinator first and calls `async_refresh()` (not
`async_config_entry_first_refresh`), so a failure leaves the sensors unavailable instead of failing setup.
Reauth is started at most once per entry by HA even if both coordinators see `InvalidApiKey`.

## Entity (`sensor.py`)
- Refactor: device info moves to a helper `_stop_device_info(subentry)` so both the schedule entities and
  the new entity build the same device. `WinnipegTransitEntity` keeps its behaviour.
- `AdvisoriesSensor(CoordinatorEntity[AdvisoryCoordinator], SensorEntity)`, constructed with the
  advisory coordinator and one subentry; `translation_key="advisories"`, `has_entity_name`, attribution.
- `native_value`: `len(advisories_for_stop(...))`, or `None` when `coordinator.data is None`.
- `extra_state_attributes`: `{"advisories": [{"title", "body", "priority", "category", "updated_at" (ISO), "type" (kind), "matched_by"}, …]}`.
- `_unrecorded_attributes = frozenset({"advisories"})` (bodies are long markdown).
- Added in the same per-subentry `async_add_entities(..., config_subentry_id=subentry_id)` call.
- Icon via a new `icons.json`: `entity.sensor.advisories.default = "mdi:bus-alert"`.
- `translations/en.json`: `entity.sensor.advisories.name = "Advisories"`.

No state class and no unit: the count is not a measurement we want long-term statistics for.

## Testing (test first)
- `tests/fixtures/service_advisories.json`: live capture, key removed.
- `test_api.py`: parse the fixture; one-item object instead of list; `null`/missing list → `[]`;
  `Invalid API Key` → `InvalidApiKey`; system messages with `title`, with only `message`, and with no text (dropped).
- `test_coordinator.py`: matching table — date prefix not matched, `11:00`/`7/26`/`1100`/`D11` not matched,
  `routes 11, 43` matched, case-insensitive `Blue`, stop number match, system always matches, `matched_by`
  precedence, ordering. Coordinator maps `InvalidApiKey` → reauth and other errors → `UpdateFailed`.
- `test_sensor.py`: state `0` with no matches, count and attributes with matches, unavailable when the
  advisory fetch fails while next-bus sensors still work, entity id `sensor.stop_10641_blue_advisories`.
- Existing tests updated for the `runtime_data` change.

## Docs and release
- README: the new sensor in the entity table, the matching rule and its limits, an example automation
  (notify when `sensor.stop_10641_blue_advisories` goes up, listing titles).
- Repo `CLAUDE.md` layout table and the API skill (`SKILL.md`, `reference.md`) updated.
- `manifest.json` version `0.5.0`.
