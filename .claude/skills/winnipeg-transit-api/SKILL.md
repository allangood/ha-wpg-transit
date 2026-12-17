---
name: winnipeg-transit-api
description: Use when writing or changing code that calls the Winnipeg Transit Open Data API (api.winnipegtransit.com v4) — stop schedules, routes, variants, destinations, trips, service advisories, statuses, holidays, stops or locations — or when adding a sensor, endpoint or config option to the winnipeg_transit Home Assistant integration, or debugging its parsing, timezones or API errors.
---

# Winnipeg Transit Open Data API v4

## Overview
`api.py` is the **only** module that talks HTTP. It turns XML-derived JSON into frozen dataclasses. Everything else consumes those dataclasses. Read `reference.md` (in this folder) for the full endpoint catalog and real response shapes, verified live on 2026-12-15.

## Request basics
`GET https://api.winnipegtransit.com/v4/<path>.json?api-key=KEY&json-camel-case=true[&usage=long|short]`
- The `.json` suffix is required; without it you get XML.
- `json-camel-case=true` gives keys like `stopSchedule`. Without it, keys are hyphenated (`stop-schedule`).
- `usage=short` abbreviates names ("SB Main@Broadway"). Keep the default `long` for UI text.
- Throttling: 100 requests per key per IP per minute. One entry = one request per 60 s poll.

## Quirks that break naive code
| Quirk | Handle with (api.py) |
|---|---|
| Booleans are strings: `"cancelled":"false"`, `"bikeRack":"false"` | `_as_bool()` |
| A one-item list may arrive as an object; an empty one may be missing or `null` | `_as_list()` on every list |
| Schedule times are **naive Winnipeg local** (`2026-12-15T08:15:00`) | `parse_time()` / `format_time()`, `const.WINNIPEG_TZ` |
| `trips/{key}` times are **bare `HH:MM:SS`**, with no date | Combine with the service date yourself |
| Errors are **plain text, matched by body**, not by status code | See the table below |
| The stop schedule is sorted by *scheduled* time; a late bus can sit ahead of earlier-departing ones | Sort by `Departure.effective` |
| `start` filters on scheduled time, so a late bus scheduled before now drops out | Query from `now − LOOKBACK`, then filter on `effective ≥ now` |
| No buses in the window → 200 with `routeSchedules: []` (not an error) | Treat as an empty list → `no_service` |
| `estimated` and `bus` can be missing | `Departure.effective` falls back to `scheduled` |
| The schedule ignores a `variant=` filter | Ask for `route=`, filter on `Departure.variant_key` |

| Body (stripped) | Status | Raise |
|---|---|---|
| `Invalid API Key` | 500 | `InvalidApiKey` → `ConfigEntryAuthFailed` (reauth) |
| `Stop Not Found` | 404 | `StopNotFound` |
| `Stop Schedule Not Found` | 500 | `StopNotFound` |
| `Invalid web service URL.` | 500 | `WinnipegTransitError` (wrong path) |
| anything else, timeout, bad JSON | — | `WinnipegTransitError` → `UpdateFailed` |

## Adding an endpoint or sensor (the pattern)
1. **Capture a real response** with the key from an env var: `curl -s "https://api.winnipegtransit.com/v4/<path>.json?api-key=$WPG_TRANSIT_KEY&json-camel-case=true"`. Save it in `tests/fixtures/`, then `grep -F "$WPG_TRANSIT_KEY"` the file to confirm the key isn't in it. Claude's Bash calls don't inherit an `export` the user typed, so set the variable inside the same command.
2. **Test first** in `tests/test_api.py` with `aioclient_mock.get(URL, json=load_fixture(...))`. Cover the object-instead-of-list case and the error bodies.
3. **api.py**: add a frozen dataclass and an `async_get_<thing>()` that goes through `self._get(path, params)`. Wrap `KeyError/TypeError/ValueError` as `WinnipegTransitError(...) from None`.
4. **Coordinator**: put new data on `ScheduleData` (or, if the cadence differs, a coordinator on the entry like `AdvisoryCoordinator`, stored on `WinnipegTransitData`). Pure functions go in `coordinator.py`.
5. **Entity**: entities belong to a stop subentry. Subclass `WinnipegTransitEntity(coordinator, "<translation_key>")`; its unique id and device come from `coordinator.subentry`. Add it in `sensor.async_setup_entry` inside the per-subentry `async_add_entities(..., config_subentry_id=subentry_id)` call. Add the name and states to `translations/en.json`. Put attributes that change every poll in `_unrecorded_attributes`. Data shared by all stops (advisories, statuses) belongs on the entry, not on a subentry: such an entity subclasses `CoordinatorEntity` of the entry coordinator and takes the subentry for its unique id and device (see `AdvisoriesSensor`). New subentry fields are optional: old stops don't have them, so read them with `.get()`.
6. Before committing, run `WPG_TRANSIT_KEY=… bash scripts/check-secrets.sh`.

## Common mistakes
- Using the HA or host timezone: always use `WINNIPEG_TZ`.
- Treating `"false"` as truthy (`bool("false") is True`).
- Indexing `data["x"][0]` without `_as_list`.
- Putting the request URL or the aiohttp error text in an exception or log line. The URL contains the key.
- Using the `route` param with the display label ("FX2 Main - St. Mary's") instead of the route **key** (`FX2`).
- Expecting `destinations?variant=…`: it doesn't exist. Use `variants/{key}/destinations`.
- Passing `variant=` to the stop schedule: it is silently ignored. Filter on `Departure.variant_key`.
- Building the destination list from `routes?stop=`: its `variants` have no names and include both directions. Use `variants?stop=`.
