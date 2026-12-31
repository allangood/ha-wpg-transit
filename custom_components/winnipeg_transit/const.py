"""Constants for the Winnipeg Transit integration."""
from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

DOMAIN = "winnipeg_transit"
API_BASE_URL = "https://api.winnipegtransit.com/v4"
ATTRIBUTION = "Data provided by permission of Winnipeg Transit"
WINNIPEG_TZ = ZoneInfo("America/Winnipeg")

CONF_STOP_NUMBER = "stop_number"
CONF_STOP_NAME = "stop_name"
CONF_ROUTE_KEY = "route_key"
CONF_ROUTE_NUMBER = "route_number"
CONF_VARIANT_KEY = "variant_key"
CONF_VARIANT_NAME = "variant_name"

UPDATE_INTERVAL = timedelta(seconds=60)
LOOKAHEAD = timedelta(minutes=60)
LOOKBACK = timedelta(minutes=15)
ADVISORY_UPDATE_INTERVAL = timedelta(minutes=10)
SERVICE_STATUS_UPDATE_INTERVAL = timedelta(minutes=10)
HOLIDAY_UPDATE_INTERVAL = timedelta(hours=12)
HOLIDAY_RETRY_INTERVAL = timedelta(minutes=10)

STATUS_ON_TIME = "on_time"
STATUS_DELAYED = "delayed"
STATUS_EARLY = "early"
STATUS_CANCELLED = "cancelled"
STATUS_NO_SERVICE = "no_service"
STATUS_OPTIONS = [
    STATUS_ON_TIME,
    STATUS_DELAYED,
    STATUS_EARLY,
    STATUS_CANCELLED,
    STATUS_NO_SERVICE,
]

SUBENTRY_TYPE_STOP = "stop"
