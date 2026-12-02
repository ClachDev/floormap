# floormap

Home Assistant integration and card that draws a home from a measured USD model, with lights and
sensors at their real positions and live data on top.

`DESIGN.md` holds the design and the build order. The building shell is solved in
[ClachDev/floorplan](https://github.com/ClachDev/floorplan).

The integration scaffold is built: it stores the five USD layers in `config/floormap/`, serves
them over the websocket API and watches them for outside edits. The card is a stub that lists the
layers and edits one as text.

## Install

- HACS: add this repository as a custom integration repository and install floormap.
- By hand: copy or symlink `custom_components/floormap` into `config/custom_components/`.

Then restart Home Assistant, add the integration under Settings → Devices & services, and add
`type: custom:floormap-card` to a dashboard. The integration loads the card's JS itself; no
Lovelace resource is needed.

## Websocket API

| Command | Fields | Result |
|---|---|---|
| `floormap/stage/get` | | `{layers: {name: {text, hash}}}` |
| `floormap/layer/save` (admin) | `name`, `text`, `base_hash` | `{hash}`; error `conflict` carries the current `hash` |
| `floormap/subscribe` | | events `{name, hash}` on every change |

- Layers: `home.usda`, `geometry.usda`, `devices.usda`, `contents.usda`, `thermal.usda`.
- Hash: sha256 of the file's bytes, hex. A missing layer has `text` and `hash` null.
- Saves are refused with `unknown_layer`, `not_usda` (first line is not `#usda 1.0`),
  `not_utf8` or `too_large` (over 16 MiB). Home Assistant's websocket also caps one message at
  4 MiB.
- The watcher polls every 2 s.

## Development

```sh
uv sync                       # Python 3.14.2+, pytest-homeassistant 2026.11.3, usd-core
uv run pytest
cd frontend && pnpm install && pnpm build   # writes custom_components/floormap/frontend/floormap-card.js
```

Commit the built card with the source change.

## Licence

Licensed under either of the [Apache License 2.0](LICENSE-APACHE) or the
[MIT licence](LICENSE-MIT), at your option.

Unless you state otherwise, any contribution you submit for inclusion in this work is dual
licensed as above, without additional terms or conditions.
