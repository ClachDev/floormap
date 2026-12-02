"""floormap: stores the home's USD layers and serves them to the card."""

import hashlib
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType

from . import websocket
from .const import CARD_URL, DOMAIN, POLL_INTERVAL
from .store import LayerStore

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

CARD_PATH = Path(__file__).parent / "frontend" / "floormap-card.js"

type FloormapConfigEntry = ConfigEntry[LayerStore]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    websocket.async_register(hass)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_PATH), cache_headers=True)]
    )
    if "frontend" in hass.config.components:
        version = await hass.async_add_executor_job(_file_version, CARD_PATH)
        add_extra_js_url(hass, f"{CARD_URL}?v={version}")
    return True


def _file_version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


async def async_setup_entry(hass: HomeAssistant, entry: FloormapConfigEntry) -> bool:
    store = LayerStore(hass, Path(hass.config.path(DOMAIN)))
    await store.async_setup()
    entry.runtime_data = store
    entry.async_on_unload(
        async_track_time_interval(
            hass,
            store.async_poll,
            POLL_INTERVAL,
            name="floormap layer watcher",
            cancel_on_shutdown=True,
        )
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FloormapConfigEntry) -> bool:
    return True
