"""Websocket API: get, save, conflicts, refusals and subscriptions."""

from pathlib import Path
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.floormap.const import POLL_INTERVAL
from custom_components.floormap.store import LAYERS, content_hash, template
from homeassistant.core import HomeAssistant

DEVICES = '#usda 1.0\n(\n    defaultPrim = "Home"\n)\n\nover "Home" {}\n'


def _hash(text: str) -> str:
    return content_hash(text.encode())


async def test_get(
    hass: HomeAssistant, entry: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "floormap/stage/get"})
    response = await client.receive_json()
    assert response["success"]
    assert response["result"] == {
        "layers": {
            name: {"text": template(name), "hash": _hash(template(name))}
            for name in LAYERS
        }
    }


async def test_save(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    layer_dir: Path,
) -> None:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "floormap/layer/save",
            "name": "devices.usda",
            "text": DEVICES,
            "base_hash": _hash(template("devices.usda")),
        }
    )
    response = await client.receive_json()
    assert response["success"]
    assert response["result"] == {"hash": _hash(DEVICES)}
    assert (
        await hass.async_add_executor_job((layer_dir / "devices.usda").read_text)
        == DEVICES
    )

    await client.send_json_auto_id({"type": "floormap/stage/get"})
    response = await client.receive_json()
    assert response["result"]["layers"]["devices.usda"] == {
        "text": DEVICES,
        "hash": _hash(DEVICES),
    }


async def test_save_conflict(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    layer_dir: Path,
) -> None:
    outside = DEVICES.replace("over", "def")
    await hass.async_add_executor_job((layer_dir / "devices.usda").write_text, outside)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "floormap/layer/save",
            "name": "devices.usda",
            "text": DEVICES,
            "base_hash": _hash(template("devices.usda")),
        }
    )
    response = await client.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == "conflict"
    assert response["error"]["hash"] == _hash(outside)
    assert (
        await hass.async_add_executor_job((layer_dir / "devices.usda").read_text)
        == outside
    )


async def test_save_requires_admin(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id(
        {
            "type": "floormap/layer/save",
            "name": "devices.usda",
            "text": DEVICES,
            "base_hash": _hash(template("devices.usda")),
        }
    )
    response = await client.receive_json()
    assert response["error"]["code"] == "unauthorized"


@pytest.mark.parametrize(
    "name",
    [
        "other.usda",
        "home.usdc",
        "../configuration.yaml",
        "../floormap/home.usda",
        "./home.usda",
        "/config/floormap/home.usda",
        "geometry.usda/../home.usda",
        "",
    ],
)
async def test_save_refuses_unknown_names(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    hass_config_dir: str,
    name: str,
) -> None:
    before = await hass.async_add_executor_job(_tree, hass_config_dir)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "floormap/layer/save",
            "name": name,
            "text": DEVICES,
            "base_hash": None,
        }
    )
    response = await client.receive_json()
    assert response["error"]["code"] == "unknown_layer"
    assert await hass.async_add_executor_job(_tree, hass_config_dir) == before


def _tree(root: str) -> dict[str, bytes]:
    return {
        str(path): path.read_bytes() for path in Path(root).rglob("*") if path.is_file()
    }


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "not_usda"),
        ("hello", "not_usda"),
        ("#usda 2.0\n", "not_usda"),
        ("#usda 1.0 extra\n", "not_usda"),
        ("\n#usda 1.0\n", "not_usda"),
        ("PXR-USDC", "not_usda"),
        ("#usda 1.0\n" + "x" * 2048, "too_large"),
    ],
)
async def test_save_refuses_invalid_text(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    layer_dir: Path,
    text: str,
    code: str,
) -> None:
    client = await hass_ws_client(hass)
    with patch("custom_components.floormap.store.MAX_BYTES", 1024):
        await client.send_json_auto_id(
            {
                "type": "floormap/layer/save",
                "name": "devices.usda",
                "text": text,
                "base_hash": _hash(template("devices.usda")),
            }
        )
        response = await client.receive_json()
    assert response["error"]["code"] == code
    assert await hass.async_add_executor_job(
        (layer_dir / "devices.usda").read_text
    ) == template("devices.usda")


async def test_subscribe(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    layer_dir: Path,
) -> None:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "floormap/subscribe"})
    response = await client.receive_json()
    assert response["success"]
    subscription = response["id"]

    await client.send_json_auto_id(
        {
            "type": "floormap/layer/save",
            "name": "devices.usda",
            "text": DEVICES,
            "base_hash": _hash(template("devices.usda")),
        }
    )
    event = await client.receive_json()
    assert event == {
        "id": subscription,
        "type": "event",
        "event": {"name": "devices.usda", "hash": _hash(DEVICES)},
    }
    response = await client.receive_json()
    assert response["result"] == {"hash": _hash(DEVICES)}

    geometry = '#usda 1.0\n(\n    defaultPrim = "Home"\n)\n\ndef Xform "Home" {}\n'
    await hass.async_add_executor_job(
        (layer_dir / "geometry.usda").write_text, geometry
    )
    freezer.tick(POLL_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    event = await client.receive_json()
    assert event == {
        "id": subscription,
        "type": "event",
        "event": {"name": "geometry.usda", "hash": _hash(geometry)},
    }
