"""Websocket commands for reading, saving and following the layers."""

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .store import LayerConflict, LayerError, LayerStore


@callback
def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_stage_get)
    websocket_api.async_register_command(hass, ws_layer_save)
    websocket_api.async_register_command(hass, ws_subscribe)


def _store(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg_id: int
) -> LayerStore | None:
    if entries := hass.config_entries.async_loaded_entries(DOMAIN):
        return entries[0].runtime_data
    connection.send_error(msg_id, "not_loaded", "floormap is not set up")
    return None


@websocket_api.websocket_command({vol.Required("type"): "floormap/stage/get"})
@websocket_api.async_response
async def ws_stage_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (store := _store(hass, connection, msg["id"])) is None:
        return
    connection.send_result(msg["id"], {"layers": await store.async_get()})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "floormap/layer/save",
        vol.Required("name"): str,
        vol.Required("text"): str,
        vol.Required("base_hash"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_layer_save(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (store := _store(hass, connection, msg["id"])) is None:
        return
    try:
        new_hash = await store.async_save(msg["name"], msg["text"], msg["base_hash"])
    except LayerError as err:
        connection.send_error(msg["id"], err.code, str(err))
        return
    except LayerConflict as err:
        message = websocket_api.error_message(msg["id"], "conflict", str(err))
        message["error"]["hash"] = err.current_hash
        connection.send_message(message)
        return
    connection.send_result(msg["id"], {"hash": new_hash})


@websocket_api.websocket_command({vol.Required("type"): "floormap/subscribe"})
@callback
def ws_subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (store := _store(hass, connection, msg["id"])) is None:
        return

    @callback
    def forward(name: str, new_hash: str | None) -> None:
        connection.send_message(
            websocket_api.event_message(msg["id"], {"name": name, "hash": new_hash})
        )

    connection.subscriptions[msg["id"]] = store.async_add_listener(forward)
    connection.send_result(msg["id"])
