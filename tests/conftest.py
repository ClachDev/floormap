"""Fixtures for floormap tests."""

from pathlib import Path

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.floormap.const import DOMAIN
from homeassistant.core import HomeAssistant


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    return hass_tmp_config_dir


@pytest.fixture
def layer_dir(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(DOMAIN))


@pytest.fixture
async def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="floormap")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
