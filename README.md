<img src="https://raw.githubusercontent.com/allangood/ha-wpg-transit/main/custom_components/winnipeg_transit/brand/icon@2x.png" alt="" width="96" align="right">

# Winnipeg Transit for Home Assistant

Next-bus sensors for a Winnipeg Transit stop, using the official
[Winnipeg Transit Open Data API v4](https://api.winnipegtransit.com/home/api/v4).

[![Open your Home Assistant instance and open this repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=allangood&repository=ha-wpg-transit&category=integration)
[![Open your Home Assistant instance and start setting up the Winnipeg Transit integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=winnipeg_transit)

For one stop and one route you get the entities below. For a destination stop, `<route>` becomes the route
and destination, e.g. `blue_st_norbert`.

| Entity | What it shows |
|---|---|
| **Next bus** (`sensor.stop_<stop>_<route>_next_bus`) | When the first bus in the next 60 minutes leaves, using the live estimate when there is one. Attributes: `scheduled`, `estimated`, `destination`, `variant`, `bus_id`, `delay_minutes`, `cancelled`, `next_running`, `upcoming` (every departure in the hour). |
| **Status** (`sensor.stop_<stop>_<route>_status`) | `on_time`, `delayed`, `early` (a minute or more off schedule), `cancelled`, or `no_service` when no bus is due within the hour. |
| **Advisories** (`sensor.stop_<stop>_<route>_advisories`) | How many Winnipeg Transit service advisories and system messages affect this stop. An advisory counts when its title or text names the route (e.g. `BLUE`, `43`) or the stop number; every system message counts. Attribute `advisories`: a list of `title`, `body`, `priority` (1 is highest), `category`, `updated_at`, `type` and `matched_by` (`route`, `stop` or `system`), system messages first, then by priority and newest. |

These cover the whole system, however many stops you add:

| Entity | What it shows |
|---|---|
| **Service status** (`sensor.winnipeg_transit_service_status`) | The schedule Winnipeg Transit is running on, as the API reports it: `regular` on a normal day. Attribute `message`: the full text, e.g. "Winnipeg Transit is currently operating regular service". |
| **Next holiday** (`sensor.winnipeg_transit_next_holiday`) | The date of the next holiday with a special schedule (today's date on the holiday itself). Attributes: `name`, `schedule_type` (the schedule that runs, e.g. `Sunday`), `days_until`, `upcoming` (the holidays after it). |
| **Holidays** (`calendar.winnipeg_transit_holidays`) | The same holidays as all-day events. It appears in Home Assistant's Calendar panel by itself. |

Holiday names and dates come from Winnipeg Transit, which lists only the next few months; later ones
appear when it adds them.

Most routes have several destinations (BLUE goes to University of Manitoba or St. Norbert). When you
pick the route you can follow every bus on it (`BLUE`) or only the buses going to one destination
(`BLUE → St. Norbert`). A destination stop gets its own entities, such as
`sensor.stop_10641_blue_st_norbert_next_bus`, and you can add both kinds for the same stop.
Advisories still match on the route and stop number.

Destinations come from Winnipeg Transit's schedule periods (the current one runs until April 11, 2027).
If a new period renames a destination, its stop shows `no_service` all the time: remove it and add it again.

Bus times refresh every 60 seconds; advisories and the service status
every 10 minutes, and holidays every 12 hours (one fetch shared by all stops).

## Install

1. Get a free API key: sign up at https://api.winnipegtransit.com/home/users/new.
2. Install with HACS, then restart Home Assistant. This button opens the repository in HACS:

   [![Open your Home Assistant instance and open this repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=allangood&repository=ha-wpg-transit&category=integration)

   Or add it by hand: in HACS → ⋮ → **Custom repositories**, add `https://github.com/allangood/ha-wpg-transit` with category **Integration**, then install **Winnipeg Transit**.
3. Add the integration with this button, or go to Settings → Devices & services → **Add integration** → **Winnipeg Transit**:

   [![Open your Home Assistant instance and start setting up the Winnipeg Transit integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=winnipeg_transit)

   Enter the API key, then the first stop number (shown on the stop sign or at winnipegtransit.com) and pick a route or a route's destination.
4. To add more stops, open the integration and click **Add stop**. It asks only for the stop and the route (or destination), and every stop shares the one API key. If the key is ever rejected, re-authenticate once and every stop picks up the new key.
5. To change the API key at any time (for example, to rotate it), open the integration, then ⋮ → **Reconfigure**, and enter the new key. Your stops are kept.

## Upgrading from 0.2.x

0.3.0 stores the API key once and each stop as a sub-entry, and it can't convert old entries. After updating, delete the old Winnipeg Transit entries and add the integration again. The sensors come back with the same entity IDs, so automations and dashboards keep working.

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

## Example: notify about a new advisory for your stop

```yaml
triggers:
  - trigger: state
    entity_id: sensor.stop_10641_blue_advisories
conditions:
  - condition: template
    value_template: >
      {{ trigger.from_state.state not in ['unavailable', 'unknown']
         and trigger.to_state.state | int(0) > trigger.from_state.state | int(0) }}
actions:
  - action: notify.notify
    data:
      title: Winnipeg Transit advisory
      message: >
        {{ state_attr('sensor.stop_10641_blue_advisories', 'advisories')
           | map(attribute='title') | join('\n') }}
```

The message lists every current advisory, because the list is sorted by importance, not by age.
The trigger fires when the count goes up, so if one advisory ends and another starts within the same
10 minutes, no notification is sent.

Advisories don't list affected routes or stops in a structured way, so matching is a text search.
An advisory that describes an area without naming your route or stop is missed, and a short
numeric route can occasionally match an unrelated number; `matched_by` shows why each one counted.
If the advisory fetch fails, the sensor is `unavailable` rather than `0`.

## Example: show a holiday message on a dashboard

This Markdown card appears a week before a holiday and is hidden the rest of the time. The sentence is
the card's, so change or translate it as you like.

```yaml
type: markdown
show_empty: false
content: >-
  {% set holiday = 'sensor.winnipeg_transit_next_holiday' %}
  {% if has_value(holiday) and state_attr(holiday, 'days_until') <= 7 %}
  Transit is operating holiday service on
  {{ strptime(states(holiday), '%Y-%m-%d').strftime('%B %-d, %Y') }}
  for {{ state_attr(holiday, 'name') }}
  {% endif %}
```

## Example: remind me the evening before a holiday

```yaml
triggers:
  - trigger: time
    at: "20:00:00"
conditions:
  - condition: numeric_state
    entity_id: sensor.winnipeg_transit_next_holiday
    attribute: days_until
    above: 0
    below: 2
actions:
  - action: notify.notify
    data:
      title: Winnipeg Transit
      message: >
        Tomorrow is {{ state_attr('sensor.winnipeg_transit_next_holiday', 'name') }}: buses run on the
        {{ state_attr('sensor.winnipeg_transit_next_holiday', 'schedule_type') }} schedule.
```

## Development

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv -r requirements_test.txt
.venv/bin/pytest
```

Never commit an API key. Tests use a dummy key and mocked HTTP. Before committing, run
`WPG_TRANSIT_KEY=<your key> scripts/check-secrets.sh`.

Data provided by permission of Winnipeg Transit, a department of The City of Winnipeg.
This project is not affiliated with or endorsed by Winnipeg Transit or The City of Winnipeg.

## Releasing

Versions follow [Semantic Versioning](https://semver.org) (`MAJOR.MINOR.PATCH`). The
`version` in `custom_components/winnipeg_transit/manifest.json` is the source of truth.

1. Bump `version` in `manifest.json` in a pull request and merge it.
2. Tag the merge commit and push the tag:
   ```bash
   git checkout main && git pull
   git tag -a vX.Y.Z -m vX.Y.Z
   git push origin vX.Y.Z
   ```
3. The **Release** workflow checks that the tag matches `manifest.json` and publishes a
   GitHub release with generated notes. HACS shows that release as the installed version.

The icon in `custom_components/winnipeg_transit/brand/` is generated by
`scripts/draw_icon.py`.

## License

Apache License 2.0. See [LICENSE](LICENSE).
