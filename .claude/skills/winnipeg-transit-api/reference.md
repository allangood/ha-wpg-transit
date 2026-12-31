# Winnipeg Transit API v4 — endpoint reference

- Docs: https://api.winnipegtransit.com/home/api/v4. You need to log in to see the API Explorer and sample results.
- Sign up for a key: https://api.winnipegtransit.com/home/users/new.
- Terms: https://api.winnipegtransit.com/home/terms. The data is licensed under the PDDL. Attribution is encouraged ("Data provided by permission of Winnipeg Transit"). Winnipeg Transit or City of Winnipeg logos and trademarks may not be used without written consent.
- Static GTFS, updated daily: https://gtfs.winnipegtransit.com/google_transit.zip.

Legend: **✔ live** = a real response was checked on 2026-12-15 (stop 10641, route BLUE). **docs** = described in the docs only.
Every path below takes `.json`, `api-key` and `json-camel-case=true`. The shapes below are trimmed camelCase JSON.

## URL forms (all services)
| Form | Example |
|---|---|
| Identity | `stops/10641` |
| Filter | `stops?lat=49.888&lon=-97.135&distance=200` |
| Wildcard (name search) | `stops:union`, `locations:forks`, `routes:FX` |

Common params: `usage=long|short` and `json-camel-case=true|false`. Many services also accept `effective-on` (a datetime), which picks the schedule period in effect at that time. Schedule periods change seasonally, so check `effectiveFrom`/`effectiveTo`.

## Stops
| Request | Status | Shape |
|---|---|---|
| `stops/{n}` | ✔ live | `{"stop":{"key":10641,"number":10641,"name":"Southbound Main at Broadway (Union Station)","direction":"Southbound","side":"Farside","street":{key,name,type},"crossStreet":{key,name},"centre":{"utm":{zone,x,y},"geographic":{latitude,longitude}}},"queryTime":…}` |
| `stops?lat=&lon=&distance=` | ✔ live | `{"stops":[{…stop…,"distances":{"direct":0.47}}]}`. Distances are in metres, nearest first. |
| `stops?route=BLUE` | ✔ live | `{"stops":[…]}`, all stops on the route |
| `stops:union` | ✔ live | name search |
| `stops/{n}/features` | ✔ live | `{"stopFeatures":[{"name":"Bench","count":2},{"name":"Heated Shelter","count":1}]}` |
| Unknown stop | ✔ live | 404, body `Stop Not Found` |

## Stop schedules (used by the integration)
`stops/{n}/schedule?route=KEY[,KEY]&start=YYYY-mm-ddTHH:MM:SS&end=…&max-results-per-route=N` ✔ live
- `start` defaults to now. `end` defaults to start + 2 h. Both are naive Winnipeg local time and filter on *scheduled* time.
- An unknown stop returns 500 with body `Stop Schedule Not Found`.
```json
{"stopSchedule":{"stop":{…},"routeSchedules":[{"route":{"key":"BLUE","number":"BLUE","name":"BLUE","coverage":"rapid transit","badgeLabel":"B","badgeStyle":{"classNames":{"className":["badge-label","blue"]},"backgroundColor":"#0064b1",…}},
  "scheduledStops":[{"key":"36227117-28","tripKey":36227117,"cancelled":"false",
    "times":{"arrival":{"scheduled":"2026-12-15T08:15:00","estimated":"2026-12-15T08:18:02"},
             "departure":{"scheduled":"2026-12-15T08:15:00","estimated":"2026-12-15T08:18:02"}},
    "variant":{"key":"BLUE-1-U","name":"University of Manitoba"},
    "bus":{"key":776,"bikeRack":"false","wifi":"false"}}]}]},"queryTime":"2026-12-15T08:13:34"}
```
- If nothing runs in the window, the response is 200 with `"routeSchedules":[]`. This was confirmed overnight.
- `variant.name` is the destination headsign.
- There is no delay field. Compute the delay as `estimated − scheduled`.

## Routes
| Request | Status | Shape |
|---|---|---|
| `routes?stop={n}` | ✔ live | `{"routes":[{"key":"FX2","number":"FX2","name":"Route FX2 Main - St. Mary's","customerType":"regular","coverage":"regular","badgeLabel":"FX2","variants":[{"key":"FX2-0-D"},…]}]}`. BLUE's `name` is just `"BLUE"`. The `variants` list includes both directions. An unknown stop returns 200 with `[]`. |
| `routes/{key}` | ✔ live | `{"route":{…same fields…}}` |
| `routes:FX` | docs | wildcard |

Use the route **key** in the `route=` filters. `Route.label` in api.py strips the "Route " prefix for display.

## Variants and destinations
| Request | Status | Shape |
|---|---|---|
| `variants?stop={n}` | ✔ live | `{"variants":[{"key":"BLUE-1-U","name":"University of Manitoba"},{"key":"W311-0"}]}`. Only variants that actually serve the stop. `name` can be missing. |
| `variants/{key}` | ✔ live | `{"variant":{"key":"BLUE-1-U","name":"University of Manitoba"}}` |
| `variants/{key}/destinations` | ✔ live | `{"destinations":[{"key":36,"name":"Polo Park Hub"},{"key":93,"name":"U. of Manitoba"}]}`. The docs say `effective-on` is needed to choose the period. |
| `destinations?variant=` | ✔ live | **does not exist**: 500 `Invalid web service URL.` |

Variant key format: `ROUTE-DIRECTION-SUFFIX` (`BLUE-1-U`). `Variant.route_key` takes the part before the first `-`.

- `variants?stop=` is what the route dropdown uses (`async_get_variants`, captured 2026-12-16 as `tests/fixtures/variants.json`). It can list variants whose route is not in `routes?stop=` (`W301-0`, `W311-0`, nameless); the flow drops those.
- The stop schedule **ignores** `variant=` (checked live 2026-12-16: both BLUE variants came back). Request `route=` and filter on `Departure.variant_key` (`build_schedule(variant_key=…)`).
- Schedule `variant` objects also carry `effectiveFrom`/`effectiveTo` (the schedule period; on 2026-12-16 it was 2026-12-13 to 2027-04-11). Whether variant keys survive a period change is **unverified**: re-probe `variants?stop=10641` after 2027-04-11. If keys change, saved destination stops go to `no_service`.

## Trips
`trips/{tripKey}` ✔ live. `tripKey` comes from a scheduled stop.
```json
{"trip":{"key":36227117,"previousTripKey":36229658,"variant":{"key":"BLUE-1-U"},"scheduleType":"Weekday",
  "bus":{"key":776,"bikeRack":"false","wifi":"false"},
  "scheduledStops":[{"key":"36227117-1","stop":{…},"cancelled":"false",
    "times":{"arrival":{"scheduled":"07:35:00","estimated":"07:35:00"},"departure":{…}}}]}}
```
- Times here are **bare `HH:MM:SS`**, unlike the stop schedule.
- `scheduleType` is one of Weekday, Saturday, Sunday or Holiday.
- The docs also list `nextTripKey`.

## Service advisories
`service-advisories?priority=1..5&category=all|transit&max-age=DAYS&limit=N` ✔ live
```json
{"serviceAdvisories":[{"key":6372,"priority":3,"title":"(DEC 7/26) SB King Edward to WB Notre Dame blocked - routes D17, 43, 881",
  "body":"…markdown with stop numbers and reroutes…","category":"Transit","updatedAt":"2026-12-07T08:20:06","type":"service-advisory"}]}
```
- `priority`: 1 is highest and 5 is lowest. The filter returns that priority *or higher*.
- There is no structured route or stop list. Routes and stops are only mentioned in `title` and `body` text, so matching an advisory to a route means text search.
- The integration requests it with **no filters** (`AdvisoryCoordinator`, every 10 min). Probe on 2026-12-15: 1 advisory, an active detour updated 8 days earlier, nothing stale, so no `max-age` is used. Captured as `tests/fixtures/service_advisories.json`.
- Titles start with a date tag, `(MON D/YY)` such as `(DEC 7/26)`. `advisories_for_stop()` strips it before matching so route 7 doesn't match "DEC 7". Bodies also contain dates and times ("As of Dec 07, 2026 09:00"). Month-day dates ("Dec 11", "Dec. 11, 2026", "December 11th") are removed from title and body before matching; times like `09:00` are rejected by the token rule in `mentions()`.

## Statuses, holidays, system messages
| Request | Status | Shape |
|---|---|---|
| `statuses` | ✔ live | `{"statuses":[{"name":"omnibus","value":"normal","description":…,"updatedAt":…},{"name":"schedule","value":"regular","message":"Winnipeg Transit is currently operating regular service"}]}` |
| `statuses/schedule` | ✔ live | `{"status":{"name":"schedule","value":"regular","message":…}}` |
| `holidays` | ✔ live | `{"holidays":[{"date":"2026-12-25","description":"Christmas ","scheduleType":"Sunday"},…]}`. Note the trailing spaces in `description`. Lists a few months, including days just past. Captured as `tests/fixtures/holidays.json` (2026-12-31), read by `HolidayCoordinator`. |
| `system-messages` | ✔ live | `{"systemMessages":[],"queryTime":…}`. Always empty so far, so the **item shape is unverified**. The parser takes the title from the first of `title`, `message`, `text`, `description`, the body from `message`, `text` or `body` (when it differs from the title), and drops items with no text. Capture a fixture when one appears. |

`ServiceStatusCoordinator` reads the `schedule` item of `statuses` every 10 min (fixture `tests/fixtures/statuses.json`, captured 2026-12-31). `regular` is the only `value` seen so far, so don't turn it into an enum. Config flow key validation uses `statuses/schedule`.

## Locations, streets, trip planner (docs, partially live)
- `locations?lat=&lon=&distance=&max-results=` (distance defaults to 100 m, results to 5) and `locations:forks` (✔ live). Results are addresses, intersections (key `"{key}:{street}@{cross}"`) or monuments.
- `streets?name=portage&type=&leg=` and `streets:pem`.
- `trip-planner?origin=…&destination=…&date=YYYY-mm-dd&time=HH:MM&mode=depart-before|depart-after|arrive-before|arrive-after&walk-speed=&max-walk-time=&max-transfers=`
  - origin/destination formats: `addresses/{key}`, `intersections/{key}`, `monuments/{key}`, `stops/{key}`, `utm/{x},{y}` or `geo/{lat},{lon}`.
  - Results: `plans[].segments[]` with `type` walk, ride or transfer, and times.

## Errors (✔ live unless marked)
| Condition | Status | Body |
|---|---|---|
| Missing or bad key | 500 | `Invalid API Key` |
| Unknown stop (`stops/{n}`) | 404 | `Stop Not Found` |
| Unknown stop (schedule) | 500 | `Stop Schedule Not Found` |
| Unknown path | 500 | `Invalid web service URL.` |
| Throttled | ? | not documented, and not seen |
