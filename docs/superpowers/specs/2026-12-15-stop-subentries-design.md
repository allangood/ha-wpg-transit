# One API key, stops as subentries — design

_Date: 2026-12-15 · Target release: 0.3.0 (breaking) · Builds on `2026-12-15-winnipeg-transit-design.md`_

## Goal
Ask for the Winnipeg Transit API key once. Each stop+route then becomes a subentry of a single
integration entry, added with an **"Add stop"** button that asks only for the stop and the route.

**Success criteria**
- Installing asks for the API key, then the first stop number and route, and creates one entry titled "Winnipeg Transit" with that stop as its first subentry.
- The integration page shows **Add stop**. That flow asks for the stop number, then the route, and creates a subentry. Adding the same stop+route again aborts with `already_configured`.
- The integration can be installed only once (`single_config_entry`).
- Re-authentication on the one entry updates the key used by every stop.
- Entity and device unique ids are unchanged (`{stop}_{route}_next_bus`, `{stop}_{route}_status`; device `(winnipeg_transit, "{stop}_{route}")`), so a re-added stop gets the same entity IDs as before.
- Adding or removing a stop reloads the entry, so its sensors appear or disappear without a restart.

**Breaking change (accepted by the user):** there is no migration from 0.2.x. The entry `VERSION` becomes 2, and `async_migrate_entry` refuses version-1 entries with a log message telling the user to remove the integration and add it again. Minimum Home Assistant becomes 2025.3.0 (config subentries).

**Out of scope:** reconfiguring a stop (delete it and add it again), more than one API key, any migration.

## Data model
| Object | Contents |
|---|---|
| Config entry (VERSION 2, title "Winnipeg Transit", unique_id `None`) | `data = {api_key}` |
| Subentry, `subentry_type = "stop"` | title `"Stop {stop} – {route_number}"`; unique_id `"{stop}_{route_key}"`; `data = {stop_number, stop_name, route_key, route_number}` |

`entry.runtime_data` is a `dict[str, WinnipegTransitCoordinator]` keyed by `subentry_id`.

## API addition
`WinnipegTransitClient.async_validate_key() -> None`: calls `GET statuses/schedule.json` (verified live 2026-12-15: 200 with `{"status":{…}}`, or 500 `Invalid API Key`). It raises `InvalidApiKey` or `WinnipegTransitError`.

## Flows
**Main config flow (`ConfigFlow`, VERSION 2)**
1. `user`: an `api_key` field. Strip it, then `async_validate_key`. Errors: `invalid_api_key` on the field, `cannot_connect` on base.
2. `stop`: `stop_number`. Uses `async_get_stop` + `async_get_routes`. Errors: `stop_not_found`, `cannot_connect`. No routes aborts with `no_routes`.
3. `route`: dropdown, same labels as today. Creates the entry with `data={api_key}` and `subentries=[ConfigSubentryData(subentry_type="stop", title=…, unique_id=…, data=…)]`.
4. `reauth` / `reauth_confirm`: asks for a new key and validates it with `async_validate_key`, then `async_update_reload_and_abort(data_updates={api_key})`.
5. `async_get_supported_subentry_types` returns `{"stop": StopSubentryFlow}`.

**Stop subentry flow (`ConfigSubentryFlow`)**
1. `user`: `stop_number`, using the parent entry's key (`self._get_entry().data[CONF_API_KEY]`). Same errors as the main `stop` step. `InvalidApiKey` shows `invalid_api_key` on base.
2. `route`: dropdown. If a subentry of the parent already has unique_id `"{stop}_{route}"`, abort with `already_configured`. Otherwise `async_create_entry(title, data, unique_id)`.

The stop and route steps share code with the main flow through module-level helpers, `_stop_schema()`, `_route_schema(routes)` and `_lookup_stop(client, stop_number)`, so the two flows can't drift apart.

## Setup
- `async_setup_entry` builds one client from `entry.data[api_key]` and one coordinator per subentry of type `stop`. It runs `async_config_entry_first_refresh` on each, stores them in `runtime_data`, forwards the sensor platform, and registers `entry.add_update_listener` → `hass.config_entries.async_reload`.
- The coordinator takes `(hass, entry, subentry, client)` and reads stop and route from `subentry.data`.
- `sensor.async_setup_entry` loops over the coordinators and calls `async_add_entities([...], config_subentry_id=subentry_id)` once for each subentry.
- `WinnipegTransitEntity` takes its device name (the subentry title), model (stop name) and unique ids from the subentry.
- `async_migrate_entry`: version 1 → log an error and return `False`. Nothing else is migrated.

## Testing (test-first)
- **api:** `async_validate_key` succeeds, raises `InvalidApiKey` on a bad key, and raises the generic error on a timeout.
- **main flow:** the happy path creates an entry with one subentry whose data matches. Errors on each step, with recovery. Key stripping. A second install aborts (`single_instance_allowed`). Reauth succeeds and handles an invalid key.
- **subentry flow:** the happy path adds a subentry and the entry reloads, so new sensors appear. Duplicate aborts. Unknown stop, no routes, cannot connect.
- **setup and sensors:** two subentries give four sensors with the expected entity ids, both devices are linked to their subentries, and removing a subentry removes its entities. A revoked key starts one reauth. Every existing sensor behaviour test still passes when ported to the subentry fixture.
- **migrate:** a version-1 entry fails to load and logs the message.

## Docs and release
- README: install steps (key and first stop, then **Add stop**), plus an "Upgrading from 0.2.x" note: remove the integration and add it again.
- `CLAUDE.md` layout table and the skill's "Adding an endpoint or sensor" pattern (entities belong to subentries).
- `hacs.json` homeassistant `2025.3.0`, and `manifest.json` gets `"single_config_entry": true` and `version` 0.3.0.
