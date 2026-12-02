"""Setup, config flow and card serving."""

from pathlib import Path
from unittest.mock import patch

from pxr import Sdf, Usd, UsdGeom
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.floormap import CARD_PATH
from custom_components.floormap.const import CARD_URL, DOMAIN
from custom_components.floormap.store import LAYERS, SUBLAYERS, template
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType


def _read_layers(layer_dir: Path) -> dict[str, str]:
    return {path.name: path.read_text() for path in layer_dir.iterdir()}


async def test_setup_creates_layers(
    hass: HomeAssistant, entry: MockConfigEntry, layer_dir: Path
) -> None:
    assert entry.state is ConfigEntryState.LOADED
    layers = await hass.async_add_executor_job(_read_layers, layer_dir)
    assert layers == {name: template(name) for name in LAYERS}


async def test_setup_keeps_existing_layers(
    hass: HomeAssistant, layer_dir: Path
) -> None:
    geometry = '#usda 1.0\n(\n    defaultPrim = "Home"\n)\n\ndef Xform "Home" {}\n'

    def prepare() -> None:
        layer_dir.mkdir()
        (layer_dir / "geometry.usda").write_text(geometry)

    await hass.async_add_executor_job(prepare)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)

    layers = await hass.async_add_executor_job(_read_layers, layer_dir)
    assert layers["geometry.usda"] == geometry
    assert {name: text for name, text in layers.items() if name != "geometry.usda"} == {
        name: template(name) for name in LAYERS if name != "geometry.usda"
    }


async def test_templates_compose_in_usd(
    hass: HomeAssistant, entry: MockConfigEntry, layer_dir: Path
) -> None:
    def open_stage() -> None:
        stage = Usd.Stage.Open(str(layer_dir / "home.usda"))
        assert stage.GetRootLayer().subLayerPaths == [f"./{name}" for name in SUBLAYERS]
        layer_stack = stage.GetLayerStack(includeSessionLayers=False)
        assert [layer.identifier for layer in layer_stack][1:] == [
            str(layer_dir / name) for name in SUBLAYERS
        ]
        for name in LAYERS:
            layer = Sdf.Layer.FindOrOpen(str(layer_dir / name))
            assert layer.defaultPrim == "Home"
            assert layer.pseudoRoot.GetInfo("metersPerUnit") == 1
            assert layer.pseudoRoot.GetInfo("upAxis") == "Z"
        assert UsdGeom.GetStageMetersPerUnit(stage) == 1
        assert UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.z

    await hass.async_add_executor_job(open_stage)


async def test_unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_config_flow_single_instance(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_card_served(
    hass: HomeAssistant, entry: MockConfigEntry, hass_client: ClientSessionGenerator
) -> None:
    client = await hass_client()
    response = await client.get(CARD_URL)
    assert response.status == 200
    body = await response.read()
    assert body == await hass.async_add_executor_job(CARD_PATH.read_bytes)
    assert b"floormap-card" in body


async def test_card_added_to_frontend(hass: HomeAssistant) -> None:
    hass.config.components.add("frontend")
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    with patch("custom_components.floormap.add_extra_js_url") as add_extra_js_url:
        assert await hass.config_entries.async_setup(entry.entry_id)
    add_extra_js_url.assert_called_once()
    assert add_extra_js_url.call_args.args[1].startswith(f"{CARD_URL}?v=")
