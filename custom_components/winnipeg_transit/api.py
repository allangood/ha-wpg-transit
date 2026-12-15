"""Client for the Winnipeg Transit Open Data API v4.

This is the only module that knows the HTTP API. Error messages never include
the request URL, because the URL carries the API key.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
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
