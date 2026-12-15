"""Tests for the config flow and reauth."""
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
    DOMAIN,
)

from .conftest import (
    API_KEY,
    NOW,
    ROUTES_URL,
    SCHEDULE_URL,
    STOP_NAME,
    STOP_URL,
    load_fixture,
)


@pytest.fixture
def mock_setup_entry() -> Generator[None]:
    with patch("custom_components.winnipeg_transit.async_setup_entry", return_value=True):
        yield


def _mock_happy_api(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    aioclient_mock.get(ROUTES_URL, json=load_fixture("routes.json"))


async def _start(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_full_flow(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_setup_entry: None
) -> None:
    _mock_happy_api(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "route"
    assert result["description_placeholders"] == {"stop_number": "10641", "stop_name": STOP_NAME}

    options = result["data_schema"].schema[CONF_ROUTE_KEY].config["options"]
    assert {"value": "BLUE", "label": "BLUE"} in options
    assert {"value": "FX2", "label": "FX2 Main - St. Mary's"} in options
    assert [o["value"] for o in options] == ["BLUE", "D14", "D15", "FX2", "FX3"]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "FX2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Stop 10641 – FX2"
    assert result["data"] == {
        CONF_API_KEY: API_KEY,
        CONF_STOP_NUMBER: 10641,
        CONF_STOP_NAME: STOP_NAME,
        CONF_ROUTE_KEY: "FX2",
        CONF_ROUTE_NUMBER: "FX2",
    }
    assert result["result"].unique_id == "10641_FX2"


@pytest.mark.parametrize(
    ("mock_kwargs", "errors"),
    [
        ({"status": 500, "text": "Invalid API Key"}, {CONF_API_KEY: "invalid_api_key"}),
        ({"status": 404, "text": "Stop Not Found"}, {CONF_STOP_NUMBER: "stop_not_found"}),
        ({"exc": aiohttp.ClientError()}, {"base": "cannot_connect"}),
        ({"exc": TimeoutError()}, {"base": "cannot_connect"}),
    ],
)
async def test_user_step_errors_then_recover(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_setup_entry: None,
    mock_kwargs: dict,
    errors: dict,
) -> None:
    aioclient_mock.get(STOP_URL, **mock_kwargs)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == errors

    aioclient_mock.clear_requests()
    _mock_happy_api(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    assert result["step_id"] == "route"


async def test_no_routes_aborts(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    aioclient_mock.get(ROUTES_URL, json={"routes": [], "queryTime": "2026-12-15T08:14:00"})
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_routes"


async def test_duplicate_aborts(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    _mock_happy_api(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, CONF_STOP_NUMBER: 10641}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "BLUE"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_success(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    result = await mock_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "new-test-key"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_API_KEY] == "new-test-key"
    _, url, _, _ = aioclient_mock.mock_calls[-1]
    assert url.query["api-key"] == "new-test-key"


async def test_reauth_invalid_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STOP_URL, status=500, text="Invalid API Key")
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "still-bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_API_KEY: "invalid_api_key"}
    assert mock_entry.data[CONF_API_KEY] == API_KEY


async def test_revoked_key_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_entry: MockConfigEntry,
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(SCHEDULE_URL, json=load_fixture("schedule_blue.json"))
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.get(SCHEDULE_URL, status=500, text="Invalid API Key")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == "reauth"
    assert flows[0]["step_id"] == "reauth_confirm"


async def test_pasted_key_is_stripped(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_setup_entry: None
) -> None:
    _mock_happy_api(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f"  {API_KEY}\n", CONF_STOP_NUMBER: 10641}
    )
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["api-key"] == API_KEY
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ROUTE_KEY: "BLUE"}
    )
    assert result["data"][CONF_API_KEY] == API_KEY


async def test_reauth_pasted_key_is_stripped(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_entry: MockConfigEntry,
    mock_setup_entry: None,
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(STOP_URL, json=load_fixture("stop.json"))
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: " new-test-key "}
    )
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_API_KEY] == "new-test-key"
