# Winnipeg Transit for Home Assistant

Next-bus sensors for a Winnipeg Transit stop, using the official
[Winnipeg Transit Open Data API v4](https://api.winnipegtransit.com/home/api/v4).

For one stop and one route you get:

| Entity | What it shows |
|---|---|
| **Next bus** (`sensor.stop_<stop>_<route>_next_bus`) | When the first bus in the next 60 minutes leaves, using the live estimate when there is one. Attributes: `scheduled`, `estimated`, `destination`, `variant`, `bus_id`, `delay_minutes`, `cancelled`, `next_running`, `upcoming` (every departure in the hour). |
| **Status** (`sensor.stop_<stop>_<route>_status`) | `on_time`, `delayed`, `early` (a minute or more off schedule), `cancelled`, or `no_service` when no bus is due within the hour. |

Data refreshes every 60 seconds.

## Install

1. Get a free API key: sign up at https://api.winnipegtransit.com/home/users/new.
2. In HACS → ⋮ → **Custom repositories**, add `https://github.com/allangood/ha-wpg-transit` with category **Integration**, then install **Winnipeg Transit** and restart Home Assistant.
3. Settings → Devices & services → **Add integration** → **Winnipeg Transit**. Enter the API key and the stop number (shown on the stop sign or at winnipegtransit.com), then pick a route.

Add the integration again for each extra stop or route.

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

## License

Apache License 2.0. See [LICENSE](LICENSE).
