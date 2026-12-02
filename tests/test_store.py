"""Layer store validation and the file watcher."""

import os
from pathlib import Path

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.floormap.const import POLL_INTERVAL
from custom_components.floormap.store import (
    MAX_BYTES,
    LayerError,
    LayerStore,
    content_hash,
    encode_layer,
)
from homeassistant.core import HomeAssistant

GEOMETRY = b'#usda 1.0\n(\n    defaultPrim = "Home"\n)\n\ndef Xform "Home" {}\n'


def test_encode_layer_limits() -> None:
    header = "#usda 1.0\n"
    at_limit = header + "x" * (MAX_BYTES - len(header))
    assert len(encode_layer(at_limit)) == MAX_BYTES
    with pytest.raises(LayerError) as err:
        encode_layer(at_limit + "x")
    assert err.value.code == "too_large"


def test_encode_layer_refuses_surrogates() -> None:
    with pytest.raises(LayerError) as err:
        encode_layer("#usda 1.0\n\ud800\n")
    assert err.value.code == "not_utf8"


def test_encode_layer_accepts_crlf_and_unicode() -> None:
    assert (
        encode_layer("#usda 1.0\r\n# Küche\r\n") == "#usda 1.0\r\n# Küche\r\n".encode()
    )


@pytest.fixture
def events(entry: MockConfigEntry) -> list[tuple[str, str | None]]:
    store: LayerStore = entry.runtime_data
    received: list[tuple[str, str | None]] = []
    entry.async_on_unload(
        store.async_add_listener(
            lambda name, new_hash: received.append((name, new_hash))
        )
    )
    return received


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(POLL_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_watcher_emits_after_outside_write(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    layer_dir: Path,
    events: list[tuple[str, str | None]],
) -> None:
    await _poll(hass, freezer)
    assert events == []

    await hass.async_add_executor_job(
        (layer_dir / "geometry.usda").write_bytes, GEOMETRY
    )
    await _poll(hass, freezer)
    assert events == [("geometry.usda", content_hash(GEOMETRY))]

    await _poll(hass, freezer)
    assert len(events) == 1


async def test_watcher_picks_up_rename_into_place(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    layer_dir: Path,
    events: list[tuple[str, str | None]],
) -> None:
    def replace() -> None:
        staged = layer_dir / ".geometry.usda.new"
        staged.write_bytes(GEOMETRY)
        os.replace(staged, layer_dir / "geometry.usda")

    await hass.async_add_executor_job(replace)
    await _poll(hass, freezer)
    assert events == [("geometry.usda", content_hash(GEOMETRY))]


async def test_watcher_silent_after_touch(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    layer_dir: Path,
    events: list[tuple[str, str | None]],
) -> None:
    path = layer_dir / "thermal.usda"

    def touch() -> None:
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

    await hass.async_add_executor_job(touch)
    await _poll(hass, freezer)
    assert events == []


async def test_watcher_silent_after_save(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    events: list[tuple[str, str | None]],
) -> None:
    store: LayerStore = entry.runtime_data
    layers = await store.async_get()
    text = GEOMETRY.decode()
    new_hash = await store.async_save(
        "contents.usda", text, layers["contents.usda"]["hash"]
    )
    assert events == [("contents.usda", new_hash)]
    await _poll(hass, freezer)
    assert events == [("contents.usda", new_hash)]


async def test_save_of_unchanged_text_is_silent(
    hass: HomeAssistant, entry: MockConfigEntry, events: list[tuple[str, str | None]]
) -> None:
    store: LayerStore = entry.runtime_data
    layer = (await store.async_get())["contents.usda"]
    assert (
        await store.async_save("contents.usda", layer["text"], layer["hash"])
        == layer["hash"]
    )
    assert events == []


async def test_watcher_reports_deletion_and_save_recreates(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    layer_dir: Path,
    events: list[tuple[str, str | None]],
) -> None:
    await hass.async_add_executor_job((layer_dir / "contents.usda").unlink)
    await _poll(hass, freezer)
    assert events == [("contents.usda", None)]

    store: LayerStore = entry.runtime_data
    assert (await store.async_get())["contents.usda"] == {"text": None, "hash": None}
    new_hash = await store.async_save("contents.usda", GEOMETRY.decode(), None)
    assert new_hash == content_hash(GEOMETRY)
    assert (
        await hass.async_add_executor_job((layer_dir / "contents.usda").read_bytes)
        == GEOMETRY
    )
