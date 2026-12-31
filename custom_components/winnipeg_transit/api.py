"""Client for the Winnipeg Transit Open Data API v4.

This is the only module that knows the HTTP API. Error messages never include
the request URL, because the URL carries the API key.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import aiohttp

from .const import API_BASE_URL, WINNIPEG_TZ

TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)
INVALID_KEY_BODY = "Invalid API Key"
STOP_NOT_FOUND_BODIES = frozenset({"Stop Not Found", "Stop Schedule Not Found"})


class WinnipegTransitError(Exception):
    """Any failure talking to the API."""


class InvalidApiKey(WinnipegTransitError):
    """The API rejected the key."""


class StopNotFound(WinnipegTransitError):
    """The stop number does not exist."""


@dataclass(frozen=True)
class Stop:
    number: int
    name: str


@dataclass(frozen=True)
class Route:
    key: str
    number: str
    name: str

    @property
    def label(self) -> str:
        """Dropdown label: 'BLUE', or "FX2 Main - St. Mary's" without the 'Route ' prefix."""
        name = self.name.removeprefix("Route ").strip()
        return name or self.number


@dataclass(frozen=True)
class Variant:
    """One pattern of a route, named after where it goes ('BLUE-1-S', 'St. Norbert')."""

    key: str
    name: str | None

    @property
    def route_key(self) -> str:
        """Keys look like ROUTE-DIRECTION-SUFFIX, so the route is the part before the first '-'."""
        return self.key.split("-", 1)[0]


@dataclass(frozen=True)
class Departure:
    key: str
    scheduled: datetime
    estimated: datetime | None
    cancelled: bool
    variant_key: str
    destination: str
    bus_id: int | None

    @property
    def effective(self) -> datetime:
        """Best guess of when the bus leaves: the estimate, else the schedule."""
        return self.estimated or self.scheduled

    @property
    def delay_seconds(self) -> float:
        return (self.effective - self.scheduled).total_seconds()

    @property
    def delay_minutes(self) -> float:
        return round(self.delay_seconds / 60, 1)


KIND_SERVICE_ADVISORY = "service_advisory"
KIND_SYSTEM_MESSAGE = "system_message"


@dataclass(frozen=True)
class Advisory:
    """A service advisory or a system message."""

    key: str
    kind: str
    title: str
    body: str
    priority: int | None
    category: str | None
    updated_at: datetime | None


@dataclass(frozen=True)
class ServiceStatus:
    """The schedule Winnipeg Transit is running on, city-wide ('regular')."""

    value: str
    message: str | None


@dataclass(frozen=True)
class Holiday:
    """A day with a special schedule; schedule_type is the one that runs ('Sunday')."""

    date: date
    name: str
    schedule_type: str | None


def parse_time(value: str) -> datetime:
    """Parse an API timestamp (naive, Winnipeg local time) into an aware datetime."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=WINNIPEG_TZ)
    return parsed


def format_time(value: datetime) -> str:
    """Format an aware datetime the way the API expects (Winnipeg local, no offset)."""
    return value.astimezone(WINNIPEG_TZ).strftime(TIME_FORMAT)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() == "true"


def _as_list(value: Any) -> list[Any]:
    """XML-derived JSON may give an object for a one-item list, or nothing at all."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _parse_departure(raw: dict[str, Any]) -> Departure:
    departure = raw["times"]["departure"]
    estimated = departure.get("estimated")
    variant = raw.get("variant") or {}
    bus = raw.get("bus") or {}
    return Departure(
        key=str(raw["key"]),
        scheduled=parse_time(departure["scheduled"]),
        estimated=parse_time(estimated) if estimated else None,
        cancelled=_as_bool(raw.get("cancelled", False)),
        variant_key=str(variant.get("key", "")),
        destination=str(variant.get("name", "")),
        bus_id=int(bus["key"]) if "key" in bus else None,
    )


def _optional_str(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _optional_int(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


def _parse_service_advisory(raw: dict[str, Any]) -> Advisory:
    updated = raw.get("updatedAt")
    return Advisory(
        key=str(raw["key"]),
        kind=KIND_SERVICE_ADVISORY,
        title=str(raw["title"]).strip(),
        body=str(raw.get("body") or "").strip(),
        priority=_optional_int(raw.get("priority")),
        category=_optional_str(raw.get("category")),
        updated_at=parse_time(updated) if updated else None,
    )


def _parse_system_message(raw: dict[str, Any], index: int) -> Advisory | None:
    """The live shape is unverified (always empty so far): use whichever text field exists."""

    def first(*fields: str) -> str | None:
        return next((t for f in fields if (t := _optional_str(raw.get(f)))), None)

    title = first("title", "message", "text", "description")
    if title is None:
        return None
    body = next(
        (t for f in ("message", "text", "body") if (t := _optional_str(raw.get(f))) and t != title),
        "",
    )
    updated = raw.get("updatedAt")
    return Advisory(
        key=str(raw.get("key", index)),
        kind=KIND_SYSTEM_MESSAGE,
        title=title,
        body=body,
        priority=_optional_int(raw.get("priority")),
        category=_optional_str(raw.get("category")),
        updated_at=parse_time(updated) if updated else None,
    )


class WinnipegTransitClient:
    """Thin async wrapper around the v4 endpoints this integration uses."""

    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        self._session = session
        self._api_key = api_key

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        query = {"api-key": self._api_key, "json-camel-case": "true", **(params or {})}
        try:
            response = await self._session.get(
                f"{API_BASE_URL}/{path}", params=query, timeout=REQUEST_TIMEOUT
            )
            body = await response.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            # Deliberately drop the original exception: its text can contain the URL and key.
            raise WinnipegTransitError(
                f"Error talking to Winnipeg Transit ({type(err).__name__})"
            ) from None

        if response.status != 200:
            text = body.strip()
            if text == INVALID_KEY_BODY:
                raise InvalidApiKey("Invalid API key")
            if text in STOP_NOT_FOUND_BODIES:
                raise StopNotFound(text)
            raise WinnipegTransitError(f"Unexpected HTTP status {response.status}")

        try:
            return json.loads(body)
        except ValueError:
            raise WinnipegTransitError("Response was not valid JSON") from None

    async def async_validate_key(self) -> None:
        """Check the key with a cheap call; raises InvalidApiKey if it is rejected."""
        await self._get("statuses/schedule.json")

    async def async_get_stop(self, stop_number: int) -> Stop:
        data = await self._get(f"stops/{stop_number}.json")
        try:
            stop = data["stop"]
            return Stop(number=int(stop["number"]), name=str(stop["name"]))
        except (KeyError, TypeError, ValueError):
            raise WinnipegTransitError("Unexpected stop response") from None

    async def async_get_routes(self, stop_number: int) -> list[Route]:
        data = await self._get("routes.json", {"stop": str(stop_number)})
        try:
            routes = [
                Route(
                    key=str(raw["key"]),
                    number=str(raw.get("number") or raw["key"]),
                    name=str(raw.get("name") or ""),
                )
                for raw in _as_list(data["routes"])
            ]
        except (KeyError, TypeError, ValueError):
            raise WinnipegTransitError("Unexpected routes response") from None
        return sorted(routes, key=lambda route: route.number)

    async def async_get_variants(self, stop_number: int) -> list[Variant]:
        """Variants that serve the stop. The name (destination) can be missing."""
        data = await self._get("variants.json", {"stop": str(stop_number)})
        try:
            return [
                Variant(key=str(raw["key"]), name=_optional_str(raw.get("name")))
                for raw in _as_list(data.get("variants"))
            ]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WinnipegTransitError("Unexpected variants response") from None

    async def async_get_departures(
        self, stop_number: int, route_key: str, start: datetime, end: datetime
    ) -> list[Departure]:
        data = await self._get(
            f"stops/{stop_number}/schedule.json",
            {"route": route_key, "start": format_time(start), "end": format_time(end)},
        )
        try:
            schedule = data["stopSchedule"]
            return [
                _parse_departure(raw)
                for route_schedule in _as_list(schedule.get("routeSchedules"))
                for raw in _as_list(route_schedule.get("scheduledStops"))
            ]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WinnipegTransitError("Unexpected schedule response") from None

    async def async_get_service_status(self) -> ServiceStatus:
        """The 'schedule' item of statuses (the others describe the web service itself)."""
        data = await self._get("statuses.json")
        try:
            raw = next(s for s in _as_list(data.get("statuses")) if s.get("name") == "schedule")
            value = _optional_str(raw.get("value"))
        except (StopIteration, AttributeError):
            raise WinnipegTransitError("Unexpected statuses response") from None
        if value is None:
            raise WinnipegTransitError("Unexpected statuses response")
        return ServiceStatus(value=value, message=_optional_str(raw.get("message")))

    async def async_get_holidays(self) -> list[Holiday]:
        """Holidays the API lists (a few months, some already past), by date."""
        data = await self._get("holidays.json")
        try:
            holidays = [
                Holiday(
                    date=date.fromisoformat(raw["date"]),
                    name=_optional_str(raw.get("description")) or "Holiday",
                    schedule_type=_optional_str(raw.get("scheduleType")),
                )
                for raw in _as_list(data.get("holidays"))
            ]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WinnipegTransitError("Unexpected holidays response") from None
        return sorted(holidays, key=lambda holiday: holiday.date)

    async def async_get_service_advisories(self) -> list[Advisory]:
        data = await self._get("service-advisories.json")
        try:
            return [_parse_service_advisory(raw) for raw in _as_list(data.get("serviceAdvisories"))]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WinnipegTransitError("Unexpected service advisories response") from None

    async def async_get_system_messages(self) -> list[Advisory]:
        data = await self._get("system-messages.json")
        try:
            parsed = (
                _parse_system_message(raw, index)
                for index, raw in enumerate(_as_list(data.get("systemMessages")))
            )
            return [message for message in parsed if message is not None]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WinnipegTransitError("Unexpected system messages response") from None
