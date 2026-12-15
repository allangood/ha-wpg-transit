"""Polling coordinator and schedule rules for Winnipeg Transit."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import Departure, InvalidApiKey, WinnipegTransitClient, WinnipegTransitError
from .const import (
    CONF_ROUTE_KEY,
    CONF_STOP_NUMBER,
    DOMAIN,
    LOOKAHEAD,
    LOOKBACK,
    STATUS_CANCELLED,
    STATUS_DELAYED,
    STATUS_EARLY,
    STATUS_NO_SERVICE,
    STATUS_ON_TIME,
    UPDATE_INTERVAL,
    WINNIPEG_TZ,
)

_LOGGER = logging.getLogger(__name__)

DELAY_THRESHOLD_SECONDS = 60

type WinnipegTransitConfigEntry = ConfigEntry[dict[str, WinnipegTransitCoordinator]]


@dataclass(frozen=True)
class ScheduleData:
    """Departures in the look-ahead window, sorted by effective departure."""

    departures: list[Departure]
    first: Departure | None
    next_running: Departure | None


def departure_status(departure: Departure | None) -> str:
    """Status value for one departure (or no_service when there is none)."""
    if departure is None:
        return STATUS_NO_SERVICE
    if departure.cancelled:
        return STATUS_CANCELLED
    if departure.delay_seconds >= DELAY_THRESHOLD_SECONDS:
        return STATUS_DELAYED
    if departure.delay_seconds <= -DELAY_THRESHOLD_SECONDS:
        return STATUS_EARLY
    return STATUS_ON_TIME


def build_schedule(
    departures: list[Departure], now: datetime, lookahead: timedelta = LOOKAHEAD
) -> ScheduleData:
    """Keep departures leaving between now and now + lookahead, ordered by effective time."""
    end = now + lookahead
    upcoming = sorted(
        (d for d in departures if now <= d.effective <= end),
        key=lambda d: (d.effective, d.scheduled),
    )
    first = upcoming[0] if upcoming else None
    next_running = next((d for d in upcoming if not d.cancelled), None)
    return ScheduleData(departures=upcoming, first=first, next_running=next_running)


class WinnipegTransitCoordinator(DataUpdateCoordinator[ScheduleData]):
    """Fetch one stop+route schedule every minute."""

    config_entry: WinnipegTransitConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WinnipegTransitConfigEntry,
        subentry: ConfigSubentry,
        client: WinnipegTransitClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {subentry.unique_id}",
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.subentry = subentry
        self._stop_number: int = subentry.data[CONF_STOP_NUMBER]
        self._route_key: str = subentry.data[CONF_ROUTE_KEY]

    async def _async_update_data(self) -> ScheduleData:
        now = dt_util.now(WINNIPEG_TZ)
        try:
            departures = await self.client.async_get_departures(
                self._stop_number, self._route_key, now - LOOKBACK, now + LOOKAHEAD
            )
        except InvalidApiKey as err:
            raise ConfigEntryAuthFailed("Winnipeg Transit rejected the API key") from err
        except WinnipegTransitError as err:
            raise UpdateFailed(str(err)) from err
        return build_schedule(departures, now)
