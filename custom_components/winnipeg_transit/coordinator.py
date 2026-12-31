"""Polling coordinator and schedule rules for Winnipeg Transit."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    KIND_SYSTEM_MESSAGE,
    Advisory,
    Departure,
    Holiday,
    InvalidApiKey,
    ServiceStatus,
    WinnipegTransitClient,
    WinnipegTransitError,
)
from .const import (
    ADVISORY_UPDATE_INTERVAL,
    CONF_ROUTE_KEY,
    CONF_STOP_NUMBER,
    CONF_VARIANT_KEY,
    DOMAIN,
    HOLIDAY_RETRY_INTERVAL,
    HOLIDAY_UPDATE_INTERVAL,
    LOOKAHEAD,
    LOOKBACK,
    SERVICE_STATUS_UPDATE_INTERVAL,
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

type WinnipegTransitConfigEntry = ConfigEntry[WinnipegTransitData]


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
    departures: list[Departure],
    now: datetime,
    lookahead: timedelta = LOOKAHEAD,
    variant_key: str | None = None,
) -> ScheduleData:
    """Keep departures leaving between now and now + lookahead, ordered by effective time.

    With a variant_key, keep only that variant (the API cannot filter by variant).
    """
    end = now + lookahead
    upcoming = sorted(
        (
            d
            for d in departures
            if now <= d.effective <= end and variant_key in (None, d.variant_key)
        ),
        key=lambda d: (d.effective, d.scheduled),
    )
    first = upcoming[0] if upcoming else None
    next_running = next((d for d in upcoming if not d.cancelled), None)
    return ScheduleData(departures=upcoming, first=first, next_running=next_running)


MATCHED_BY_SYSTEM = "system"
MATCHED_BY_STOP = "stop"
MATCHED_BY_ROUTE = "route"

# "(DEC 7/26) " or "(JAN 11) " at the start of an advisory title.
_DATE_TAG = re.compile(r"^\s*\([A-Za-z]{3,4}\.?\s*\d{1,2}(?:/\d{2,4})?\)\s*")
# "Dec 11", "Dec. 11, 2026", "December 11th", "Jan 11 2027" anywhere in the text.
_MONTH_DAY = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+"
    r"\d{1,2}(?:st|nd|rd|th)?\b(?:,?\s*\d{4}\b)?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MatchedAdvisory:
    """An advisory that affects a stop, and why."""

    advisory: Advisory
    matched_by: str


def mentions(text: str, token: str) -> bool:
    """True when token appears as a whole word, not inside a number, time or date.

    The neighbours of the match may not be letters or digits, and may not be a
    ':' '/' '.' '-' that is itself next to a digit (11:00, 11/26, 11.5, 5-11, BLUE-1-U).
    """
    pattern = (
        r"(?<![A-Za-z0-9])(?<![0-9][:/.\-])"
        + re.escape(token)
        + r"(?![A-Za-z0-9])(?![:/.\-][0-9])"
    )
    return re.search(pattern, text, re.IGNORECASE) is not None


def _match_reason(advisory: Advisory, stop_number: int, route_key: str) -> str | None:
    if advisory.kind == KIND_SYSTEM_MESSAGE:
        return MATCHED_BY_SYSTEM
    text = _MONTH_DAY.sub(" ", f"{_DATE_TAG.sub('', advisory.title)}\n{advisory.body}")
    if mentions(text, str(stop_number)):
        return MATCHED_BY_STOP
    if mentions(text, route_key):
        return MATCHED_BY_ROUTE
    return None


def _sort_key(match: MatchedAdvisory) -> tuple[int, int, float]:
    advisory = match.advisory
    updated = advisory.updated_at
    return (
        0 if match.matched_by == MATCHED_BY_SYSTEM else 1,
        advisory.priority if advisory.priority is not None else 99,
        -updated.timestamp() if updated else float("inf"),
    )


def advisories_for_stop(
    advisories: list[Advisory], stop_number: int, route_key: str
) -> list[MatchedAdvisory]:
    """Advisories that affect one stop+route, most important first."""
    matches = [
        MatchedAdvisory(advisory, reason)
        for advisory in advisories
        if (reason := _match_reason(advisory, stop_number, route_key)) is not None
    ]
    return sorted(matches, key=_sort_key)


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
        # Missing for "any destination" subentries (and every subentry before 0.6.0).
        self._variant_key: str | None = subentry.data.get(CONF_VARIANT_KEY)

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
        return build_schedule(departures, now, variant_key=self._variant_key)


class AdvisoryCoordinator(DataUpdateCoordinator[list[Advisory]]):
    """Fetch service advisories and system messages for the whole entry."""

    config_entry: WinnipegTransitConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WinnipegTransitConfigEntry,
        client: WinnipegTransitClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} advisories",
            update_interval=ADVISORY_UPDATE_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> list[Advisory]:
        try:
            service = await self.client.async_get_service_advisories()
            system = await self.client.async_get_system_messages()
        except InvalidApiKey as err:
            raise ConfigEntryAuthFailed("Winnipeg Transit rejected the API key") from err
        except WinnipegTransitError as err:
            raise UpdateFailed(str(err)) from err
        return service + system


class ServiceStatusCoordinator(DataUpdateCoordinator[ServiceStatus]):
    """Fetch the city-wide service status for the whole entry.

    Separate from AdvisoryCoordinator so that one failing doesn't affect the other.
    """

    config_entry: WinnipegTransitConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WinnipegTransitConfigEntry,
        client: WinnipegTransitClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} service status",
            update_interval=SERVICE_STATUS_UPDATE_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> ServiceStatus:
        try:
            return await self.client.async_get_service_status()
        except InvalidApiKey as err:
            raise ConfigEntryAuthFailed("Winnipeg Transit rejected the API key") from err
        except WinnipegTransitError as err:
            raise UpdateFailed(str(err)) from err


def winnipeg_today() -> date:
    return dt_util.now(WINNIPEG_TZ).date()


def upcoming_holidays(holidays: list[Holiday], today: date) -> list[Holiday]:
    """Holidays that aren't over yet; today's counts until midnight."""
    return [holiday for holiday in holidays if holiday.date >= today]


class HolidayCoordinator(DataUpdateCoordinator[list[Holiday]]):
    """Fetch the holiday list for the whole entry; it rarely changes."""

    config_entry: WinnipegTransitConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WinnipegTransitConfigEntry,
        client: WinnipegTransitClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} holidays",
            update_interval=HOLIDAY_UPDATE_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> list[Holiday]:
        # Until a fetch succeeds, retry soon instead of staying unavailable for 12 hours.
        self.update_interval = HOLIDAY_RETRY_INTERVAL
        try:
            holidays = await self.client.async_get_holidays()
        except InvalidApiKey as err:
            raise ConfigEntryAuthFailed("Winnipeg Transit rejected the API key") from err
        except WinnipegTransitError as err:
            raise UpdateFailed(str(err)) from err
        self.update_interval = HOLIDAY_UPDATE_INTERVAL
        return holidays


@dataclass
class WinnipegTransitData:
    """What a loaded entry keeps in runtime_data."""

    schedules: dict[str, WinnipegTransitCoordinator]
    advisories: AdvisoryCoordinator
    service_status: ServiceStatusCoordinator
    holidays: HolidayCoordinator
