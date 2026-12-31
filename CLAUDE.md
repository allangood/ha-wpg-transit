# Winnipeg Transit — Home Assistant custom integration

HACS integration `winnipeg_transit`. One config entry (single instance, VERSION 2) holds the API key. Each stop + route (or one route variant, i.e. destination: `variant_key` in the subentry data) is a config **subentry** of type `stop`, added with "Add stop". Each stop exposes:
- **Next bus**: a timestamp sensor. It holds the first departure in the next 60 min, using the live estimate if there is one and the scheduled time otherwise. A destination (variant) stop only counts that variant's buses.
- **Status**: an enum sensor with `on_time`, `delayed`, `early`, `cancelled` or `no_service`.
- **Advisories**: a count sensor of service advisories that name the route key or stop number in their text, plus every system message. Attribute `advisories` holds the items.

The entry itself (not a stop) has one **Service status** sensor on its own device: the `schedule` item of `statuses`, with attribute `message`. It is plain text, not an enum, because only `regular` has been seen. The same device has a **Next holiday** date sensor and a **Holidays** calendar, both from `holidays`. They expose only what the API says; the sentence the official app shows is not in the API, so it lives in a README card.

Data comes from the Winnipeg Transit Open Data API **v4**. Before touching `api.py` or adding anything that calls the API, load the project skill **`winnipeg-transit-api`** (`.claude/skills/winnipeg-transit-api/`). It covers endpoints, response quirks and the patterns this code uses.

## Layout
| File | Responsibility |
|---|---|
| `custom_components/winnipeg_transit/api.py` | The only module that talks HTTP: client, exceptions, dataclasses, parsing |
| `coordinator.py` | One schedule coordinator per stop subentry (60 s) and one `AdvisoryCoordinator` and one `ServiceStatusCoordinator` per entry (10 min each; separate so one failing leaves the other working), plus one `HolidayCoordinator` (12 h, 10 min after a failure). `entry.runtime_data` is `WinnipegTransitData(schedules: subentry_id → coordinator, advisories, service_status, holidays)`. Handles the time window, sorting, variant filtering (`build_schedule(variant_key=…)`: the API can't filter by variant), `departure_status()`, `advisories_for_stop()` matching, and mapping errors to HA exceptions |
| `sensor.py`, `calendar.py` | Entities. They only render `coordinator.data` |
| `entity.py` | Shared by entry-wide entities: `entry_device_info()` and `HolidayEntity`, which rewrites its state hourly so the date rolls over at Winnipeg midnight |
| `config_flow.py` | Main flow (key → first stop → route), `StopSubentryFlow` (stop → route). The route dropdown is built by `_route_choices()` from `routes?stop=` + `variants?stop=`: each route ("any destination", option value = route key) then its variants (value = variant key), as `RouteChoice`s. Reauth and reconfigure (change the one key for all stops; both use `_async_change_key`). The flows share module-level helpers |
| `const.py` | Constants, status values, windows |
| `icons.json` | Entity icons: Next bus `mdi:bus-clock`, Status `mdi:clock-outline`, Advisories `mdi:alert`, Service status `mdi:bus-alert`, Next holiday and Holidays `mdi:calendar-star` |
| `translations/en.json` | Every UI string (config flow, entity names, enum states) |
| `brand/` | `icon.png` / `icon@2x.png`. Regenerate with `scripts/draw_icon.py` |
| `tests/` | pytest + `pytest-homeassistant-custom-component`. HTTP is mocked with `aioclient_mock`, and `tests/fixtures/` holds real API captures. `conftest.py`'s autouse `advisory_api` fake serves the two advisory URLs: change its fields instead of registering them. `status_api` does the same for `statuses.json`, and `holiday_api` for `holidays.json`. `stop_subentry(variant=(key, name))` builds a destination stop. A flow test that reaches the route step must mock `VARIANTS_URL` too (`_mock_stop_api` does) |
| `docs/superpowers/` | Design specs and implementation plans |

## Rules
- **Never commit an API key.** Tests use `test-api-key`. Before every commit run `WPG_TRANSIT_KEY=<key> bash scripts/check-secrets.sh`. Never put the key in fixtures, logs, exception messages or docs.
- **Test first.** Write the test and watch it fail before writing the code. New API shapes get a fixture captured from the real API, with the key removed.
- Entities stay thin. Logic goes in `coordinator.py` (pure functions are easiest to test) and parsing goes in `api.py`.
- Every new user-facing string goes in `translations/en.json`, and entities use `translation_key`.
- Attributes that change every poll go in `_unrecorded_attributes`, so the recorder database doesn't grow.
- **Subentry data must stay backward compatible.** Stops created by older versions lack newer keys, so read optional keys with `.get()` (as `CONF_VARIANT_KEY`) and keep existing unique ids unchanged (`{stop}_{route}` for any destination, `{stop}_{variant}` for one), or entity IDs break.
- Times are Winnipeg local time. Use `const.WINNIPEG_TZ` and never the host or HA timezone. Never hard-code the UTC offset: tzdata 2026f+ has Winnipeg on UTC−5 year-round from late 2026, older tzdata says −6 in winter. In tests, build expected times with `WPG`.

## Commands
Each Bash command Claude runs starts a fresh shell, so an `export WPG_TRANSIT_KEY=…` typed with `!` does not carry over. Pass the key inline (`WPG_TRANSIT_KEY=… bash scripts/check-secrets.sh`) or set it in the shell profile.
```bash
uv venv --python 3.14 .venv            # 3.14: HA for 3.13 needs gcc to build lru-dict
uv pip install --python .venv -r requirements_test.txt
.venv/bin/pytest -q                    # full suite
.venv/bin/python scripts/draw_icon.py  # rebuild icons
```

## Releases
SemVer. The `version` field in `custom_components/winnipeg_transit/manifest.json` is the source of truth.
1. Bump `version` in a PR and merge it.
2. Run `git tag -a vX.Y.Z -m vX.Y.Z && git push origin vX.Y.Z`.
3. `.github/workflows/release.yml` checks that the tag matches the manifest and publishes the GitHub release. HACS shows that release. Check it with `gh run list --workflow release.yml --limit 1` and `gh release view vX.Y.Z`.

CI (`validate.yml`) runs hassfest, HACS validation and pytest on every push and PR. Work on a branch and open a PR to `main`.
