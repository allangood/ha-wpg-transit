# Route variants (destinations) in the route dropdown

## Problem
A route key such as `BLUE` covers several variants with different destinations
(`BLUE-1-U` University of Manitoba, `BLUE-1-S` St. Norbert). Today a stop follows
the whole route, so the Next bus sensor can show a bus going somewhere else.

## API facts (probed live 2026-12-16, stop 10641)
- `variants?stop={n}` lists only the variants that serve the stop, with the
  destination as `name`. `name` can be missing (`W301-0`, `W311-0`). Captured as
  `tests/fixtures/variants.json`.
- `routes?stop={n}` lists variant keys for both directions, without names.
- The stop schedule **ignores** a `variant=` parameter. Filter client-side on
  `Departure.variant_key`.
- Variant key format is `ROUTE-DIRECTION-SUFFIX`, so the route key is the part
  before the first `-`.

## Design
- **api.py**: `Variant(key, name | None)` with a `route_key` property, and
  `async_get_variants(stop_number)`.
- **Config flow** (main and subentry): the stop lookup also fetches variants. The
  route dropdown shows, for each route, an "any destination" option (value = route
  key, label = `Route.label`, as today) followed by its variants sorted by name
  (value = variant key, label `BLUE → St. Norbert`; the key when the name is
  missing). Variants whose route is not served at the stop are dropped.
- **Subentry data**: unchanged for "any". A variant adds `variant_key` and
  `variant_name`. Unique id `{stop}_{variant_key}` (any stays `{stop}_{route_key}`),
  title `Stop 10641 – BLUE → St. Norbert`. Any and each variant can coexist.
- **Coordinator**: still requests `route={route_key}`; `build_schedule()` gets an
  optional `variant_key` and keeps only matching departures.
- **Advisories**: unchanged (matched on route key and stop number).
- **Compatibility**: existing subentries have no `variant_key` and behave exactly
  as before; no migration, entity IDs unchanged.
