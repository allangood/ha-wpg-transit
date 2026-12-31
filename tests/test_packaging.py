"""Packaging checks: brand images and version scheme."""
import json
import re
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.helpers.icon import async_get_icons
from homeassistant.loader import async_get_integration
from PIL import Image

from custom_components.winnipeg_transit.const import DOMAIN

ROOT = Path(__file__).parent.parent
BRAND = ROOT / "custom_components" / "winnipeg_transit" / "brand"
MANIFEST = ROOT / "custom_components" / "winnipeg_transit" / "manifest.json"


async def test_integration_ships_branding(hass: HomeAssistant) -> None:
    integration = await async_get_integration(hass, DOMAIN)
    assert integration.has_branding is True


def test_brand_icons_sizes() -> None:
    for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
        with Image.open(BRAND / name) as image:
            assert image.format == "PNG"
            assert image.size == (size, size)
            assert image.mode == "RGBA"
            # Background is the Winnipeg Transit blue #00669b.
            assert image.getpixel((size // 2, size // 20))[:3] == (0x00, 0x66, 0x9B)


def test_manifest_version_is_semver() -> None:
    version = json.loads(MANIFEST.read_text())["version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)


async def test_entity_icons(hass: HomeAssistant) -> None:
    """Icons chosen by the user: bus-clock, clock, alert sign."""
    icons = (await async_get_icons(hass, "entity", {DOMAIN}))[DOMAIN]["sensor"]
    assert icons["next_bus"]["default"] == "mdi:bus-clock"
    assert icons["status"]["default"] == "mdi:clock-outline"
    assert icons["advisories"]["default"] == "mdi:alert"
    assert icons["service_status"]["default"] == "mdi:bus-alert"
    assert icons["next_holiday"]["default"] == "mdi:calendar-star"
