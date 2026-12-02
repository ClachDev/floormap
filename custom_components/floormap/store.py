"""The USD layer files in config/floormap/, stored and watched as plain text."""

import asyncio
from collections.abc import Callable
from datetime import datetime
import hashlib
import os
from pathlib import Path

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.util.file import write_utf8_file_atomic

ROOT_LAYER = "home.usda"
# Strongest first: authored layers override the generated geometry.
SUBLAYERS = ("devices.usda", "contents.usda", "thermal.usda", "geometry.usda")
LAYERS = (ROOT_LAYER, *SUBLAYERS)

HEADER = "#usda 1.0"
MAX_BYTES = 16 * 1024 * 1024

_STAGE_METADATA = """\
    defaultPrim = "Home"
    metersPerUnit = 1
    upAxis = "Z"
"""

type Signature = tuple[int, int, int]
type Known = dict[str, tuple[Signature | None, str | None]]
type Listener = Callable[[str, str | None], None]


class LayerError(Exception):
    """A layer request the store refuses."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LayerConflict(Exception):
    """The layer on disk no longer matches the hash a save was based on."""

    def __init__(self, current_hash: str | None) -> None:
        super().__init__("Layer changed since base_hash")
        self.current_hash = current_hash


def template(name: str) -> str:
    """Return the initial text of a layer."""
    if name == ROOT_LAYER:
        sublayers = ",\n".join(f"        @./{layer}@" for layer in SUBLAYERS)
        metadata = f"{_STAGE_METADATA}    subLayers = [\n{sublayers}\n    ]\n"
    else:
        metadata = _STAGE_METADATA
    return f"{HEADER}\n(\n{metadata})\n"


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode_layer(text: str) -> bytes:
    """Return the bytes to store for text, or raise LayerError."""
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as err:
        raise LayerError("not_utf8", "Layer text is not valid UTF-8") from err
    if len(data) > MAX_BYTES:
        raise LayerError(
            "too_large", f"Layer is {len(data)} bytes; the limit is {MAX_BYTES}"
        )
    if text.partition("\n")[0].rstrip() != HEADER:
        raise LayerError("not_usda", f"The first line must be {HEADER!r}")
    return data


def _signature(st: os.stat_result) -> Signature:
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _read(path: Path) -> tuple[Signature | None, bytes | None]:
    try:
        with path.open("rb") as file:
            signature = _signature(os.fstat(file.fileno()))
            return signature, file.read()
    except FileNotFoundError:
        return None, None


def _scan(directory: Path, known: Known) -> tuple[Known, list[tuple[str, str | None]]]:
    """Re-hash layers whose stat signature changed; report those whose hash changed."""
    updated = dict(known)
    changes = []
    for name in LAYERS:
        path = directory / name
        try:
            signature: Signature | None = _signature(path.stat())
        except FileNotFoundError:
            signature = None
        old_signature, old_hash = known.get(name, (None, None))
        if signature == old_signature:
            continue
        signature, data = _read(path)
        new_hash = None if data is None else content_hash(data)
        updated[name] = (signature, new_hash)
        if new_hash != old_hash:
            changes.append((name, new_hash))
    return updated, changes


class LayerStore:
    """Read, save and watch the fixed set of layers."""

    def __init__(self, hass: HomeAssistant, directory: Path) -> None:
        self.hass = hass
        self.directory = directory
        self._lock = asyncio.Lock()
        self._known: Known = {}
        self._listeners: list[Listener] = []

    def path(self, name: str) -> Path:
        if name not in LAYERS:
            raise LayerError("unknown_layer", f"Unknown layer {name!r}")
        return self.directory / name

    async def async_setup(self) -> None:
        """Create the directory and missing layers, then record their state."""
        await self.hass.async_add_executor_job(self._create_missing)
        async with self._lock:
            self._known, _ = await self.hass.async_add_executor_job(
                _scan, self.directory, {}
            )

    def _create_missing(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        for name in LAYERS:
            try:
                with self.path(name).open("x", encoding="utf-8") as file:
                    file.write(template(name))
            except FileExistsError:
                pass

    async def async_get(self) -> dict[str, dict[str, str | None]]:
        """Return each layer's text and hash; a missing layer has both None."""
        return await self.hass.async_add_executor_job(self._get)

    def _get(self) -> dict[str, dict[str, str | None]]:
        layers: dict[str, dict[str, str | None]] = {}
        for name in LAYERS:
            _, data = _read(self.path(name))
            layers[name] = (
                {"text": None, "hash": None}
                if data is None
                else {
                    "text": data.decode("utf-8", errors="replace"),
                    "hash": content_hash(data),
                }
            )
        return layers

    async def async_save(self, name: str, text: str, base_hash: str | None) -> str:
        """Write text to the layer if it still has base_hash; return the new hash.

        Raises LayerError for a refused name or text and LayerConflict when the
        file changed since base_hash.
        """
        path = self.path(name)
        data = encode_layer(text)
        async with self._lock:
            signature, new_hash, changed = await self.hass.async_add_executor_job(
                self._save, path, data, base_hash
            )
            self._known[name] = (signature, new_hash)
        if changed:
            self._notify(name, new_hash)
        return new_hash

    @staticmethod
    def _save(
        path: Path, data: bytes, base_hash: str | None
    ) -> tuple[Signature, str, bool]:
        signature, current = _read(path)
        current_hash = None if current is None else content_hash(current)
        if current_hash != base_hash:
            raise LayerConflict(current_hash)
        new_hash = content_hash(data)
        if current_hash == new_hash and signature is not None:
            return signature, new_hash, False
        write_utf8_file_atomic(str(path), data, mode="wb")
        return _signature(path.stat()), new_hash, True

    async def async_poll(self, _now: datetime | None = None) -> None:
        """Pick up outside edits; skipped while a save or poll holds the lock."""
        if self._lock.locked():
            return
        async with self._lock:
            self._known, changes = await self.hass.async_add_executor_job(
                _scan, self.directory, self._known
            )
        for name, new_hash in changes:
            self._notify(name, new_hash)

    @callback
    def async_add_listener(self, listener: Listener) -> CALLBACK_TYPE:
        """Call listener(name, hash) whenever a layer changes."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    @callback
    def _notify(self, name: str, new_hash: str | None) -> None:
        for listener in list(self._listeners):
            listener(name, new_hash)
