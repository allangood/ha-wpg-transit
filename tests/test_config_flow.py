"""Tests for the config flow, the stop subentry flow and reauth."""
from __future__ import annotations

from collections.abc import Generator
from datetime import timedelta
from unittest.mock import patch

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.winnipeg_transit.const import (
    CONF_ROUTE_KEY,
    CONF_ROUTE_NUMBER,
    CONF_STOP_NAME,
    CONF_STOP_NUMBER,
    CONF_VARIANT_KEY,
    CONF_VARIANT_NAME,
    DOMAIN,
)

from .conftest import (
    API_KEY,
    NOW,
    FakeAdvisoryApi,
    ROUTES_URL,
    SCHEDULE_URL,
    STATUS_URL,
    STOP_NAME,
    STOP_URL,
    VARIANTS_URL,
    load_fixture,
    stop_subentry,
)

STATUS_OK = {"status": {"name": "schedule", "value": "regular"}, "queryTime": "2026-12-15T08:14:00"}


@pytest.fixture
def mock_setup_entry() -> Generator[None]:
    with patch("custom_components.winnipeg_transit.async_setup_entry", return_value=True):
        yield


def _mock_stop_api(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    aioclient_mock.get(ROUTES_URL, json=load_fixture("routes.json"))
    aioclient_mock.get(VARIANTS_URL, json=load_fixture("variants.json"))


async def _start(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_full_flow_creates_entry_with_first_stop(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_setup_entry: None
) -> None:
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    _mock_stop_api(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f"  {API_KEY}\n"}
    )
    assert result["step_id"] == "stop"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    assert result["step_id"] == "route"
    assert result["description_placeholders"] == {"stop_number": "10641", "stop_name": STOP_NAME}
    options = result["data_schema"].schema[CONF_ROUTE_KEY].config["options"]
    assert {"value": "FX2", "label": "FX2 Main - St. Mary's"} in options
    assert {"value": "FX2-1-V", "label": "FX2 → St. Vital Centre"} in options

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "FX2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Winnipeg Transit"
    assert result["data"] == {CONF_API_KEY: API_KEY}
    entry = result["result"]
    assert entry.version == 2
    (subentry,) = entry.subentries.values()
    assert subentry.subentry_type == "stop"
    assert subentry.title == "Stop 10641 – FX2"
    assert subentry.unique_id == "10641_FX2"
    assert dict(subentry.data) == {
        CONF_STOP_NUMBER: 10641,
        CONF_STOP_NAME: STOP_NAME,
        CONF_ROUTE_KEY: "FX2",
        CONF_ROUTE_NUMBER: "FX2",
    }


@pytest.mark.parametrize(
    ("mock_kwargs", "errors"),
    [
        ({"status": 500, "text": "Invalid API Key"}, {CONF_API_KEY: "invalid_api_key"}),
        ({"exc": aiohttp.ClientError()}, {"base": "cannot_connect"}),
        ({"exc": TimeoutError()}, {"base": "cannot_connect"}),
    ],
)
async def test_key_step_errors_then_recover(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker,
    advisory_api: FakeAdvisoryApi, mock_kwargs: dict, errors: dict
) -> None:
    aioclient_mock.get(STATUS_URL, **mock_kwargs)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: API_KEY})
    assert result["step_id"] == "user"
    assert result["errors"] == errors

    aioclient_mock.clear_requests()
    advisory_api.register()
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: API_KEY})
    assert result["step_id"] == "stop"


@pytest.mark.parametrize(
    ("mock_kwargs", "errors"),
    [
        ({"status": 404, "text": "Stop Not Found"}, {CONF_STOP_NUMBER: "stop_not_found"}),
        ({"exc": aiohttp.ClientError()}, {"base": "cannot_connect"}),
    ],
)
async def test_stop_step_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_kwargs: dict, errors: dict
) -> None:
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    aioclient_mock.get(STOP_URL, **mock_kwargs)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: API_KEY})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_STOP_NUMBER: 10641})
    assert result["step_id"] == "stop"
    assert result["errors"] == errors


async def test_second_install_aborts(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """Review focus 5."""
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def _start_subentry(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "stop"), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_add_stop_subentry_reloads_and_creates_sensors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    _mock_stop_api(aioclient_mock)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    assert result["step_id"] == "route"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "FX2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert {s.unique_id for s in mock_entry.subentries.values()} == {"10641_BLUE", "10641_FX2"}
    assert hass.states.get("sensor.stop_10641_fx2_next_bus") is not None
    _, url, _, _ = next(c for c in aioclient_mock.mock_calls if c[1].path.endswith("/stops/10641.json"))
    assert url.query["api-key"] == API_KEY


async def test_route_options_list_any_then_each_destination(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    _mock_stop_api(aioclient_mock)
    mock_entry.add_to_hass(hass)
    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    options = result["data_schema"].schema[CONF_ROUTE_KEY].config["options"]
    assert options == [
        {"value": "BLUE", "label": "BLUE"},
        {"value": "BLUE-1-S", "label": "BLUE → St. Norbert"},
        {"value": "BLUE-1-U", "label": "BLUE → University of Manitoba"},
        {"value": "D14", "label": "D14 Dugald - Broadway"},
        {"value": "D14-0-R", "label": "D14 → Redonda & Pandora"},
        {"value": "D15", "label": "D15 Archibald - Ness"},
        {"value": "D15-0-D", "label": "D15 → Downtown"},
        {"value": "D15-0-S", "label": "D15 → Sage Creek"},
        {"value": "FX2", "label": "FX2 Main - St. Mary's"},
        {"value": "FX2-1-V", "label": "FX2 → St. Vital Centre"},
        {"value": "FX3", "label": "FX3 Regent - Grant"},
        {"value": "FX3-1-D", "label": "FX3 → Downtown"},
        {"value": "FX3-1-L", "label": "FX3 → Grant at Laxdal"},
        {"value": "FX3-1-S", "label": "FX3 → Sturgeon & Murray Park"},
    ]  # W301-0 and W311-0 have no route at this stop: left out


async def test_nameless_variant_is_labelled_by_key(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    aioclient_mock.get(ROUTES_URL, json=load_fixture("routes.json"))
    aioclient_mock.get(VARIANTS_URL, json={"variants": [{"key": "BLUE-0-D"}]})
    mock_entry.add_to_hass(hass)
    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    options = result["data_schema"].schema[CONF_ROUTE_KEY].config["options"]
    assert {"value": "BLUE-0-D", "label": "BLUE → BLUE-0-D"} in options


async def test_add_variant_next_to_any(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    """The entry already follows BLUE (any): BLUE → St. Norbert is a separate stop."""
    _mock_stop_api(aioclient_mock)
    mock_entry.add_to_hass(hass)
    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "BLUE-1-S"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Stop 10641 – BLUE → St. Norbert"
    assert result["unique_id"] == "10641_BLUE-1-S"
    assert result["data"] == {
        CONF_STOP_NUMBER: 10641,
        CONF_STOP_NAME: STOP_NAME,
        CONF_ROUTE_KEY: "BLUE",
        CONF_ROUTE_NUMBER: "BLUE",
        CONF_VARIANT_KEY: "BLUE-1-S",
        CONF_VARIANT_NAME: "St. Norbert",
    }


async def test_add_duplicate_variant_aborts(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_setup_entry: None,
) -> None:
    _mock_stop_api(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Winnipeg Transit",
        version=2,
        data={CONF_API_KEY: API_KEY},
        subentries_data=[stop_subentry(variant=("BLUE-1-S", "St. Norbert"))],
    )
    entry.add_to_hass(hass)
    result = await _start_subentry(hass, entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "BLUE-1-S"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_first_stop_can_be_a_variant(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_setup_entry: None
) -> None:
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    _mock_stop_api(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: API_KEY})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_STOP_NUMBER: 10641})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "BLUE-1-U"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (subentry,) = result["result"].subentries.values()
    assert subentry.title == "Stop 10641 – BLUE → University of Manitoba"
    assert subentry.unique_id == "10641_BLUE-1-U"
    assert subentry.data[CONF_VARIANT_KEY] == "BLUE-1-U"


@pytest.mark.parametrize(
    ("variants_kwargs", "errors"),
    [
        ({"exc": TimeoutError()}, {"base": "cannot_connect"}),
        ({"status": 500, "text": "Invalid API Key"}, {"base": "invalid_api_key"}),
    ],
)
async def test_variants_lookup_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
    variants_kwargs: dict,
    errors: dict,
) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    aioclient_mock.get(ROUTES_URL, json=load_fixture("routes.json"))
    aioclient_mock.get(VARIANTS_URL, **variants_kwargs)
    mock_entry.add_to_hass(hass)
    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    assert result["step_id"] == "user"
    assert result["errors"] == errors


async def test_add_duplicate_stop_aborts(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    _mock_stop_api(aioclient_mock)
    mock_entry.add_to_hass(hass)
    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "BLUE"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("stop_kwargs", "routes_json", "expected"),
    [
        ({"status": 404, "text": "Stop Not Found"}, None, ("form", {CONF_STOP_NUMBER: "stop_not_found"})),
        ({"exc": TimeoutError()}, None, ("form", {"base": "cannot_connect"})),
        ({"status": 500, "text": "Invalid API Key"}, None, ("form", {"base": "invalid_api_key"})),
        (None, {"routes": []}, ("abort", "no_routes")),
    ],
)
async def test_add_stop_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
    stop_kwargs: dict | None,
    routes_json: dict | None,
    expected: tuple,
) -> None:
    if stop_kwargs is None:
        aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    else:
        aioclient_mock.get(STOP_URL, **stop_kwargs)
    aioclient_mock.get(ROUTES_URL, json=routes_json or load_fixture("routes.json"))
    aioclient_mock.get(VARIANTS_URL, json=load_fixture("variants.json"))
    mock_entry.add_to_hass(hass)
    result = await _start_subentry(hass, mock_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_STOP_NUMBER: 10641}
    )
    kind, value = expected
    if kind == "abort":
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == value
    else:
        assert result["step_id"] == "user"
        assert result["errors"] == value


async def test_reauth_success(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: " new-test-key "}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_API_KEY] == "new-test-key"


async def test_reauth_invalid_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STATUS_URL, status=500, text="Invalid API Key")
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "still-bad"}
    )
    assert result["errors"] == {CONF_API_KEY: "invalid_api_key"}
    assert mock_entry.data[CONF_API_KEY] == API_KEY


async def test_revoked_key_with_two_stops_starts_one_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    advisory_api: FakeAdvisoryApi,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Review focus 3."""
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Winnipeg Transit",
        version=2,
        data={CONF_API_KEY: API_KEY},
        subentries_data=[stop_subentry(route="BLUE"), stop_subentry(route="FX2")],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    advisory_api.register()
    aioclient_mock.get(SCHEDULE_URL, status=500, text="Invalid API Key")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == "reauth"


async def test_reauth_reloads_once_without_warning(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reauth must reload the entry exactly once and not trip HA's update-listener warning."""
    from custom_components import winnipeg_transit

    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    with patch.object(
        winnipeg_transit, "async_setup_entry", wraps=winnipeg_transit.async_setup_entry
    ) as setup_spy:
        result = await mock_entry.start_reauth_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "new-test-key"}
        )
        await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_API_KEY] == "new-test-key"
    assert setup_spy.call_count == 1
    assert "update listener" not in caplog.text


async def test_reconfigure_changes_key_and_reloads_once(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The API key can be changed at any time from the entry's Reconfigure menu."""
    from custom_components import winnipeg_transit

    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    aioclient_mock.get(STATUS_URL, json=STATUS_OK)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    subentries_before = dict(mock_entry.subentries)

    with patch.object(
        winnipeg_transit, "async_setup_entry", wraps=winnipeg_transit.async_setup_entry
    ) as setup_spy:
        result = await mock_entry.start_reconfigure_flow(hass)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "reconfigure"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "  rotated-key\n"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_entry.data[CONF_API_KEY] == "rotated-key"
    assert dict(mock_entry.subentries) == subentries_before
    assert setup_spy.call_count == 1
    assert "update listener" not in caplog.text
    _, url, _, _ = [c for c in aioclient_mock.mock_calls if c[1].path.endswith("statuses/schedule.json")][-1]
    assert url.query["api-key"] == "rotated-key"


@pytest.mark.parametrize(
    ("mock_kwargs", "errors"),
    [
        ({"status": 500, "text": "Invalid API Key"}, {CONF_API_KEY: "invalid_api_key"}),
        ({"exc": TimeoutError()}, {"base": "cannot_connect"}),
    ],
)
async def test_reconfigure_errors_keep_old_key(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
    mock_kwargs: dict,
    errors: dict,
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STATUS_URL, **mock_kwargs)
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "bad-key"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"] == errors
    assert mock_entry.data[CONF_API_KEY] == API_KEY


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
