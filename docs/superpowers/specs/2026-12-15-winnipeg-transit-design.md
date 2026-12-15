# Winnipeg Transit — Home Assistant integration design

_Date: 2026-12-15 · Repo: https://github.com/allangood/ha-wpg-transit_

## Goal

A HACS-installable Home Assistant custom integration that, for one bus stop and
one route, tells you when the next bus leaves and whether it is on time —
looking one hour ahead.

**Success criteria**
- Added entirely from the HA UI (no YAML), with three inputs: API key, stop
  number, route.
- Exposes a **Next bus** timestamp sensor and a **Status** enum sensor for the
  first bus of that route at that stop within the next 60 minutes.
- The full next-hour schedule for that route is available as an attribute.
- Installs through HACS as a custom repository; passes hassfest and HACS
  validation.

**Out of scope (YAGNI):** several routes per entry (add the integration once
per stop+route instead), service advisories, trip tracking, maps, GTFS,
options flow for changing the window or poll interval.

## Data source: Winnipeg Transit Open Data API v4

Docs: https://api.winnipegtransit.com/home/api/v4. Facts below were confirmed
against live responses on 2026-12-15 (stop 10641).

- Base URL `https://api.winnipegtransit.com/v4`; every request carries the
  query parameter `api-key`. Append `.json` to the path for JSON and pass
  `json-camel-case=true` for camelCase keys.
- Rate limit: 100 requests per key per IP per minute.
- Attribution is encouraged: "Data provided by permission of Winnipeg
  Transit".

| Purpose | Request | Used fields |
|---|---|---|
| Validate key + stop, get stop name | `GET /stops/{stop}.json` | `stop.number`, `stop.name` |
| Routes serving the stop | `GET /routes.json?stop={stop}` | `routes[].key`, `routes[].number`, `routes[].name` |
| Schedule | `GET /stops/{stop}/schedule.json?route={route}&start={t}&end={t}` | see below |

Schedule response: `stopSchedule.routeSchedules[]` (one per route; with the
`route` filter, at most one) → `scheduledStops[]`, each with:
- `key` (string, unique per scheduled stop)
- `cancelled` — **a string**, `"true"` / `"false"`
- `times.departure.scheduled`, `times.departure.estimated` (estimated may be
  absent)
- `variant.key` (e.g. `BLUE-1-U`), `variant.name` (destination, e.g.
  `St. Norbert`)
- `bus.key` (may be absent for non-today results)

**Timestamps** are local Winnipeg time without an offset
(`2026-12-15T08:15:00`). Parse them as naive and attach
`America/Winnipeg`; `start`/`end` are sent in the same format.

**Errors** are distinguished by plain-text body, not status code:

| Condition | Status | Body |
|---|---|---|
| Bad or missing key | 500 | `Invalid API Key` |
| Unknown stop (stop endpoint) | 404 | `Stop Not Found` |
| Unknown stop (schedule endpoint) | 500 | `Stop Schedule Not Found` |

Any other non-2xx, timeout or unparseable body is a generic connection error.

**Ordering quirk:** scheduled stops come sorted by *scheduled* time, so a late
bus can sit ahead of buses that will actually leave before it. The integration
sorts by effective departure itself.

## Architecture

```
custom_components/winnipeg_transit/
  __init__.py        setup/unload entry, create coordinator
  api.py             WinnipegTransitClient + exceptions + Departure parsing
  config_flow.py     user step, route step, reauth
  coordinator.py     DataUpdateCoordinator: fetch, window, sort, pick first bus
  sensor.py          NextBusSensor, StatusSensor
  const.py           DOMAIN, defaults, status values, attribution
  manifest.json
  translations/en.json   (custom integrations ship translations directly)
hacs.json                (minimum Home Assistant 2025.2.0)
README.md
tests/ (pytest-homeassistant-custom-component)
.github/workflows/validate.yml  (hassfest + HACS action + pytest)
```

### `api.py` — the only module that knows the HTTP API

`WinnipegTransitClient(session, api_key)`, using HA's shared aiohttp session:
- `async_get_stop(stop) -> Stop(number, name)`
- `async_get_routes(stop) -> list[Route(key, number, name)]`
- `async_get_departures(stop, route, start, end) -> list[Departure]`

Exceptions: `InvalidApiKey`, `StopNotFound`, `WinnipegTransitError` (base;
also used for connection/parse failures).

`Departure` (frozen dataclass): `key`, `scheduled: datetime`,
`estimated: datetime | None`, `cancelled: bool`, `variant_key`,
`destination`, `bus_id: int | None`, plus
`effective` (estimated or scheduled) and `delay_minutes` (effective −
scheduled, rounded to one decimal).

The API key is never logged; request URLs are not logged with it.

### Config flow

1. **user step** — fields `api_key` (password selector) and `stop_number`
   (positive int). Calls `async_get_stop`.
   Errors: `invalid_api_key` (field api_key), `stop_not_found` (field
   stop_number), `cannot_connect` (base).
2. **route step** — dropdown built from `async_get_routes(stop)`. Option label:
   `"{number}"` when `name` equals `number` (BLUE), otherwise `name` with a
   leading `"Route "` stripped (`"FX2 Main - St. Mary's"`). Value: route key.
   An empty route list aborts with `no_routes`.
3. Unique id `"{stop}_{route_key}"`; a duplicate aborts with
   `already_configured`.
4. Entry title `"Stop {stop} – {route_number}"`; data `api_key`,
   `stop_number`, `stop_name`, `route_key`, `route_number`.
5. **reauth** — on `InvalidApiKey` during updates, start reauth; the confirm
   step asks for a new key, validates it with `async_get_stop`, updates the
   entry and reloads it.

### Coordinator

`WinnipegTransitCoordinator(DataUpdateCoordinator[ScheduleData])`, one per
entry, `update_interval = 60 s`.

Each update:
1. `now` = current time in America/Winnipeg.
2. Request window `start = now − 15 min`, `end = now + 60 min` (the look-back
   catches late buses whose scheduled time has passed).
3. Keep departures with `now ≤ effective ≤ now + 60 min`; sort by
   `effective`, then `scheduled`.
4. `first` = first departure (may be cancelled); `next_running` = first
   non-cancelled departure.

`InvalidApiKey` → `ConfigEntryAuthFailed` (starts reauth). Other errors →
`UpdateFailed` (entities unavailable, retried next interval). At setup,
`async_config_entry_first_refresh` turns failures into setup retries.

`ScheduleData`: `departures: list[Departure]`, `first: Departure | None`,
`next_running: Departure | None`.

### Entities

One device per entry: name `"Stop {stop} – {route_number}"`, model
`stop_name`, manufacturer "Winnipeg Transit", entry type service.
`has_entity_name = True`, translated entity names, attribution set.

**Next bus** (`translation_key="next_bus"`, entity id e.g.
`sensor.stop_10641_blue_next_bus`)
- device_class `timestamp`; state = `first.effective`, or `None` when there is
  no bus in the hour.
- Attributes: `scheduled`, `estimated`, `destination`, `variant`, `bus_id`,
  `delay_minutes`, `cancelled`, `next_running` (ISO time of next
  non-cancelled bus or null), `upcoming` — list of
  `{time, scheduled, destination, variant, status}` for every departure in the
  window.

**Status** (`translation_key="status"`)
- device_class `enum`, options and English names:

| value | name | rule (for `first`) |
|---|---|---|
| `cancelled` | Cancelled | `cancelled` is true |
| `delayed` | Delayed | `delay_minutes ≥ 1` |
| `early` | Early | `delay_minutes ≤ −1` |
| `on_time` | On time | otherwise |
| `no_service` | No service | no departure in the window |

The same status function fills `upcoming[].status`.

## Error handling summary

| Situation | Result |
|---|---|
| Bad key during setup | form error `invalid_api_key` |
| Unknown stop during setup | form error `stop_not_found` |
| Network / server error during setup | form error `cannot_connect` |
| Key revoked later | reauth notification, entities unavailable until fixed |
| Network / server error later | entities unavailable, retried every 60 s |
| No bus in next hour | Next bus `unknown`, Status `no_service` |

## Testing

`pytest-homeassistant-custom-component`, HTTP mocked with
`aioclient_mock`. Fixtures are the live responses captured on 2026-12-15
(stop, routes, BLUE schedule, error bodies); the API key appears in none of
them. Edited copies cover the cases live data did not show.

- api: parsing (string booleans, naive local times, missing estimate/bus),
  each error body → right exception.
- config flow: happy path, invalid key, unknown stop, cannot connect, route
  label formatting, duplicate abort, no routes abort, reauth success and
  invalid key.
- coordinator: window filter (drops past/beyond-60-min), late bus with
  scheduled time before now is kept, sort by effective departure,
  `next_running` skips cancelled, auth failure → reauth, other error →
  UpdateFailed.
- sensors: state and attributes for on_time, delayed, early, cancelled and
  no_service; unavailable on failure.

Validation in CI: hassfest, HACS action, pytest.

## API key hygiene

- The key never appears in code, tests, fixtures, docs or commit history.
  Tests use the dummy key `test-api-key`; HTTP is always mocked.
- During development the real key lives only in an untracked file
  (`.env`, or outside the repo) and is read via the `WPG_TRANSIT_KEY`
  environment variable for any manual live check.
- `.gitignore` excludes `.env`, `.env.*`, `*.key`, `secrets.yaml` and
  `api_key*`.
- Before every commit, `git grep` the staged tree for the key and refuse to
  commit on a match.

## Deployment

1. Push to `allangood/ha-wpg-transit`; add it to HACS as a custom repository
   (category Integration) and install; restart HA.
2. Add **Winnipeg Transit** from Settings → Devices & services.
3. Update the Integrations/Custom integrations section of the HA notes
   (`/workdir/homeassistant/CLAUDE.md`).
