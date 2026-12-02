# floormap

A Home Assistant integration and card that draws the flat from one measured 3D model, with every
light and sensor at its real position and live data on top. Views show lights, temperature, air
quality and heat loss. The model holds several floors, takes new views as modules, and Claude Code
reads and edits it directly.

## Repositories

| Repo | Owns |
|---|---|
| `~/Projects/floorplan` | the building shell: `measurements.json`, the Rust solver and USD crates (native and WebAssembly), the survey editor, `plan.json`, the USD exporter, `plan.html` |
| `~/Projects/floormap` | the HA integration, the card, the authored USD layers' schema; bundles the survey editor |

Both are local git repositories. floorplan works without Home Assistant. floormap takes its
editor package and the WebAssembly packages as `file:` dependencies.

## Languages

Rust, compiled natively and to WebAssembly, wherever the work is computation. TypeScript or Python
only where the host requires it.

| Component | Language |
|---|---|
| Solver, `check()`, centreline graph | Rust: native CLI `floorplan`, WebAssembly `packages/solver-wasm` |
| USD read and write: exporter and authored layers | Rust, on the `openusd` crate: native and WebAssembly |
| Light visibility polygons and illuminance; steady-state temperature solve | Rust → WebAssembly, called by the card |
| Editor and card UI, snapping, edit commands | TypeScript, Lit |
| HA integration | Python (HA requirement): stores layer files, checks hashes, watches files; parses no USD |
| `render.py`, HA `flat_plan_svg.py`, `lidar_lines.py` | Python, until replaced: `flat_plan_svg.py` goes when the heat-loss view moves to the card |

Python `usd-core` is a dev-only test oracle. Every USD file the Rust crate writes must open in
`Usd.Stage.Open` and pass `ComplianceChecker`.

## Data model

Data is split by how it is produced, not by dimension.

| Data | Produced by | File | Owner |
|---|---|---|---|
| Shell: walls, floors, openings, ceiling | solving redundant tape, lidar and photo measurements | `measurements.json` → `plan.json` → `geometry.usda` | floorplan solver |
| Contents: furniture, cabinets, shelves | authoring, single readings | `contents.usda` | editor, Claude Code |
| Devices: lights, sensors | authoring | `devices.usda` | editor, Claude Code |
| Thermal: U-values, glazing U and g, materials, thermal mass | measurement (FLIR, joiner, construction records), authored | `thermal.usda` | editor, Claude Code |

```
floorplan repo                                   HA config/floormap/
measurements.json ─solver─► plan.json ─export─► geometry.usda ─┐
                                                 contents.usda ─┤ sublayers
                                                 devices.usda  ─┼──► home.usda
                                                 thermal.usda  ─┘
```

- `geometry.usda` is generated and never edited by hand.
- `thermal.usda` holds static properties of building elements as `over`s on the generated wall
  and opening prims: `floormap:u_value`, `floormap:g_value`, material, each with a source.
  Fitted estimates, such as per-room W/K from `heat_loss.py`, stay in HA entities
  (`sensor.<room>_heat_loss`), not in USD.
- Authored items anchor to the shell or to other items through USD relationships, so a re-solve
  carries them with the wall they hang on.
- The 2D map is a horizontal section of the composed stage. Nothing 3D passes through a 2D file.

### `measurements.json` (floorplan repo, `data/`)

The single input to the solver, in CAD sketch vocabulary. It replaces `survey.json` and the hand
copies in `solver.py` and `render.py`. Every value carries a `source`: `tape`, `site`, `assumed`,
`unknown`, or a reference id.

| Key | Holds |
|---|---|
| `parameters` | named values the solver estimates, each with a prior, sigma and source: wall thicknesses (`t_ext`, `t_int`, `t_party`, `t_stair`, `t_hall`), the slant angle `alpha`, `ceiling`, `door_height` |
| `sketch` | initial-guess position per corner; the solver starts from it |
| `rooms` | name, HA `area_id`, corner ids in order |
| `faces` | from/to corner, room, thickness parameter, `kind` (exterior, party, stair, interior) |
| `constraints` | horizontal, vertical, angle (to a parameter), parallel_offset (a thickness parameter apart), collinear; each with `basis` and `source` |
| `dimensions` | taped lengths and face-to-face distances, with sigma |
| `openings` | face, corner measured from, offset, width, height, sill, kind, swing; source per field |
| `references` | evidence images: `plan_image` (e.g. the 2020 home-report plan: corner pixel picks, scale anchors, printed areas) and `occupancy_map` (e.g. a Mote lidar map: wall segments per face), each with its own sigma |
| `outdoor` | outdoor areas with a `kind` |
| `unresolved` | raw survey values whose meaning is not yet known |

- Constraint `basis`:
  - `observed`: applied at the default sigma.
  - `assumed`: applied at its own stated sigma, with a note.
  - `candidate`: stored, not applied.
- Nothing is implicit. The solver applies only listed constraints. "Collinear walls share a
  thickness" is expressed by the walls referencing one thickness parameter.
- A thickness that cannot be taped (no opening through the wall) is an `assumed` parameter with a
  sigma, not a failure.

Taped furniture sizes do not belong here. They go on the item in `contents.usda` with
`source = "tape"`. `measurements.json` holds only what the solver fits jointly.

### Solver (`crates/solver`, Rust)

- One solver. It runs as the native CLI (`floorplan solve`, `floorplan check`), and as
  WebAssembly in the survey editor and in floormap.
- Unknowns: room corners on the inner wall faces (tape and lidar measure faces), the parameters,
  and the occupancy-map transform.
- Weighted least squares (Levenberg–Marquardt). CAD solvers reject noisy, conflicting
  measurements; least squares turns them into residuals.
  - Default sigmas: direction 2 mm, tape 1 cm, wall offsets 5 mm.
  - References carry their own sigma: 12 cm for the 2020 plan, 10 cm for the August lidar map.
- Completeness check (`check()`):
  - It solves with `plan_image` lengths switched off. Plan images are scaffolding, not evidence:
    their errors are systematic. Their relations stay on.
  - It classifies every face length, parameter and opening field as measured, derived, assumed or
    missing.
  - The survey is complete when every one is within `settings.complete_sigma` (5 cm), and no
    assumption pushes an inside face past it.
  - Failures come with suggested readings, chosen greedily by rank-1 covariance updates, with
    alternatives.
  - It also lists unverified relations (sourced only from a plan image) and candidate constraints.
- After the solve, a graph builder computes the wall centrelines:
  1. Offset each face outwards by half its wall thickness.
  2. Intersect neighbouring offset lines to get centreline corners.
  3. Merge corners within 2 cm into shared nodes.
  4. Split a wall at a new node where another room's corner meets it mid-way (T-junction).

  A test checks that every face pair in `walls` yields exactly one shared centreline wall.

### `plan.json` (v0, revised in place)

The solver report. Only the USD exporter and `render.py` read it.

```json
{
  "units": "m",
  "frame": {"x": "plan east", "y": "plan south", "north_deg": null},
  "floors": [{
    "id": "main", "elevation": 0, "height": 2.426,
    "nodes":   {"n07": [-4.186, 0.0]},
    "walls":   {"L_w__O_e": {"a": "n07", "b": "n12", "thickness": 0.10,
                             "kind": "interior", "faces": ["L_w", "O_e"]}},
    "rooms":   {"living_room": {"name": "Living room", "area_id": "living_room",
                                "nodes": ["n03", "n04", "n09", "n07"],
                                "inner": [[-4.137, 0.0]], "area": 18.20}},
    "openings": [{"wall": "L_w__O_e", "from": "n07", "offset": 0.71, "width": 0.722,
                  "height": 1.958, "sill": 0.163, "kind": "door", "swing": "out",
                  "source": {"width": "tape", "offset": "lidar"}}],
    "outdoor": [{"id": "balcony", "kind": "balcony", "points": []}]
  }],
  "faces": {"L_n": {"room": "living_room", "taped": 4.137, "length": 4.1367,
                    "sigma": 0.0098, "source": "tape"}},
  "solve": {"alpha_deg": 18.32, "lidar": {"phi_deg": 0.015, "t": [], "scale": 1.0056},
            "residuals": {}}
}
```

The numbers in the example are illustrative, not solver output.

- `nodes` and `walls` are shared, so neighbouring rooms reference one wall.
- Wall ids join their face ids with `__`, so they are valid USD prim names and survive a re-solve.
- `walls[].kind` is `exterior`, `party`, `stair` or `interior`. It is the boundary type the
  temperature model needs.
- `rooms[].inner` and `area` keep the true floor polygon. Centreline polygons overstate the area
  by up to 21 cm on outside walls.
- `openings[].kind` is `window`, `door`, `double_door`, `panel` or `open`.
- `outdoor[]` replaces `balcony`.

### USD conventions

- Stage: `metersPerUnit = 1`, `upAxis = "Z"`, `defaultPrim = "Home"`. The root layer is
  `home.usda`. USD `x` = plan `x` (east), USD `y` = −plan `y`
  (north), `z` = height above the floor's `elevation`.
- Prim paths: `/Home/<floor>/Rooms/<room>`, `/Home/<floor>/Walls/<wall>`,
  `/Home/<floor>/Openings/<id>`, `/Home/<floor>/Contents/<id>`, `/Home/<floor>/Devices/<id>`.
- Walls are meshes extruded from the centreline at their thickness to the floor height, with
  openings cut out.
- Lights are UsdLux prims:
  - `SphereLight` for bulbs;
  - `RectLight` for strips and panels;
  - `ShapingAPI` cones for spots.

  Lumens convert to UsdLux intensity in the exporter.
- Custom attributes:
  - `ha:entity_id`, `ha:area_id`
  - `floormap:lumens_max`, `floormap:mount` (ceiling, wall, floor, table, under, strip)
  - `floormap:source` (tape, lidar, photo, assumed, placed)
- Anchors: `rel floormap:anchor` targets the wall, floor, ceiling or item the prim sits on.
  - On a wall: `floormap:offset` along the wall from its `a` node, plus `floormap:height`.
  - On a floor or ceiling: the room's frame.
  - On an item: that item's frame. The kitchen shelf strip (`light.tradfri_driver_30w`) anchors
    to the shelf underside.
- `geometry.usda` records the `plan.json` hash it was built from in its layer metadata.
- Contents start as parametric boxes, which are enough for light occlusion and robot collision.
  glTF or USDZ references replace them where appearance matters.

## Survey editor (floorplan repo)

`packages/editor` is a Lit web component, `<floorplan-editor>`. `app/` wraps it as a standalone
Vite page. floormap bundles the same component.

- Underlays: the occupancy map and plan images, each toggleable, placed by the solved transforms.
- Sketching: add rooms by clicking corners, split edges, delete.
  - Corner positions are stored as `sketch` initial guesses in `measurements.json`. The solver
    initialises from them, never from reference pixels.
  - Dragging a corner pins it while held. On release it keeps the dropped `sketch` position: a
    free corner stays, a constrained one springs back. Dragging never creates constraints.
- Grid: off, a plan grid with spacing that adapts to zoom, or a grid aligned to a chosen face
  (the flat's slant walls).
- Snapping, in priority order: corners, midpoints, intersections, perpendicular foot, on a face or
  its extension, angle (0°, 90°, angle parameters), occupancy-map segments, grid. Alt or a touch
  toggle disables it.
- While drawing, snaps create the matching constraints (`basis: observed`, `source: sketch`), with
  their own glyph. `check()` lists them as unverified relations. A toolbar toggle turns this off.
- References: add a plan image, scale it from two points, pick corners on it; draw occupancy-map
  segments and assign them to faces.
- Constraints: select faces and apply a constraint kind with its basis and source. Constraints
  show as glyphs.
- Dimensions: select a face or a face pair and type the taped value. Unmeasured lengths show as
  reference dimensions with their sigma.
- Colour by uncertainty: black at or under `complete_sigma`, blue above, red for a residual over
  3σ.
- Openings: placed on a face, with offset, width, height, sill and swing.
- "Next reading" panel: the `check()` list. Selecting an item highlights the wall and takes the
  value.
- Phone and desktop:
  - The phone layout is the next-reading panel plus a zoomable plan, for taping in the room.
  - The desktop adds sketching and constraint editing.
- Saving: the Vite dev server writes `data/measurements.json`; `--host` serves it to a phone on
  the LAN.

## Home Assistant integration

- `custom_components/floormap`, installed as one HACS integration.
- No USD library. The integration treats layers as files. The card reads and edits them through
  the Rust `openusd` WebAssembly module, and the integration stores the result.
- The stage lives in `config/floormap/` as five fixed layers: `home.usda` (root, sublayers the
  rest), `geometry.usda`, `devices.usda`, `contents.usda`, `thermal.usda`. `.storage/floormap` holds only UI state: the last view per
  dashboard and editor preferences.
- Websocket API:
  - `floormap/stage/get` returns the composed stage and each layer's content hash.
  - `floormap/layer/save` takes a layer and the hash it was based on. It refuses the save if the
    file changed since, and the client reloads and re-applies.
  - `floormap/subscribe` pushes changes.
- Writes are atomic: write a temp file, then rename.
- A file watcher reloads the stage when Claude Code, git or an editor changes a layer.
- The integration serves the card's JS through a static path and `add_extra_js_url`, so there is
  no separate frontend resource to register.

## Card

- TypeScript, Lit, Vite. Computation (USD, visibility polygons, the temperature solve) is in
  Rust WebAssembly modules.
- SVG draws the section: walls, openings, contents footprints, device icons, labels.
- A canvas layer under the SVG draws fields.
- The section cut height defaults to 1.0 m, per floor. Contents below the cut draw as footprints.
- Features:
  - a view switcher;
  - tapping a room zooms to it and lists its live entities;
  - a floor switcher, shown only when there is more than one floor.
- A view module is `{id, label, entities(filter), layers[], legend}`.

### Views

| View | Data | Rendering |
|---|---|---|
| Lights | state, brightness, colour (`rgb`, `xy`, `color_temp`) | floor-plane illuminance |
| Temperature (rooms) | room temperature sensors | flat fill per room |
| Temperature (model) | room sensors, outdoor temperature, `thermal.usda`, `sensor.<room>_heat_loss` | steady-state field |
| Air | CO2, humidity | per-room fill and sensor dots |
| Heat loss | `sensor.<room>_heat_loss` | W/K per m² of outside wall; replaces the ha-floorplan dashboard |

- **Lights:**
  - Lumens are `lumens_max × brightness / 255`, inverse-square with the cosine law from the mount
    height to the floor plane.
  - Strips are lines of sampled point sources.
  - Each light's 2D visibility polygon is computed when walls, openings or its placement change.
    Walls and contents above the floor block light, and open doorways pass it.
  - A frame is an additive blend per lit light, clipped to its polygon, in linear light, then
    tone-mapped. Redraws happen only on state changes.
  - Hue room and zone groups are excluded: any light with an `entity_id` attribute is a group.
  - `lumens_max` comes from a model lookup table. Lights missing from the table default to 800 lm
    and are flagged.
- **Temperature model:**
  - A mesh over the plan, with each room pinned at its sensor reading.
  - Outside walls lose heat to the outdoor temperature: U × area where the wall or opening has a
    `u_value` in `thermal.usda`, otherwise the room's fitted W/K from its heat-loss sensor.
  - The view shows each room's sum of U × A against its fitted W/K. A gap points at a survey
    error or at air leakage.
  - Party walls are adiabatic (heated neighbour). Stair walls lose heat to `floormap:stair_temp`
    in `thermal.usda`, assumed 14 °C until a landing sensor exists. Open doorways couple rooms.
  - The view is labelled as modelled.

### Placement editor

- Drag entities from an "unplaced" list onto the section.
- Wall mounts snap to the nearest wall and store an anchor. Strips are drawn as polylines.
- Height defaults by mount type.
- Saves go to `devices.usda` or `contents.usda` through `floormap/layer/save`.

## Claude Code access

Claude Code edits the USDA layers in `config/floormap/` directly. Alternatively it uses the
websocket API with the long-lived token in `secrets.yaml`. The file watcher and hash-checked saves
keep both routes consistent.

## Build order

1. floorplan (task 764): `measurements.json`, Rust solver (native + WebAssembly) with parity against `solver.py`,
   parameters, the `L_w` split, `check()`.
2. floorplan, in parallel once step 1 lands:
   - the survey editor, component and standalone app (task 765);
   - `plan.json` v0: centreline graph, openings, outdoor; port `render.py` and HA's
     `scripts/flat_plan_svg.py` (task 767).
3. Survey the readings `check()` lists, using the editor (task 766, Michael).
4. USD exporter: `plan.json` → `geometry.usda` (task 768).
5. floormap integration scaffold (task 769): stage in `config/floormap/`, websocket API, file watcher,
   pytest on `pytest-homeassistant-custom-component`.
6. Card shell (task 770): section render, view switcher, room zoom, live entity dots.
7. Placement editor and Hue entertainment-area import (task 771).
8. Lights view: visibility polygons (unit-tested), then the canvas renderer (task 772).
   Michael places the devices and contents with the editor (task 773).
9. Temperature (rooms), Temperature (model), Air, Heat loss; retire ha-floorplan (task 774).
   The dev harness that replays recorded HA states ships with the card shell (task 770).

## Measurements to take

`floorplan check` generates the list. The estimate from the current solver with plan-image lengths off
and thicknesses fixed, at 5 cm:

- 8 wall lengths: `W_w`, `Y_w`, `S_s`, `H_s2`, `Y_n`, `H_s1`, `S_sw`, `S_e`.
- 7 window offsets.
- `door_height`.
- Thickness reveals where an opening allows: living/office, hall wall, kitchen/hall,
  bathroom/hall, front door.
- Bedroom and kitchen depths, re-taped: tape leaves about 11 cm unexplained.
- North bearing, from the OS building footprint.

## Open

- Candidate: export the stage to NeonPlan 3D's building JSON through its websocket
  `neonplan3d/building/save`, for its 3D view.
- Candidate: a 3D view in the card.
- Candidate: `UsdPhysics` collision on walls and contents for Mote simulation in Isaac Sim.
- Candidate: replace `render.py`'s `plan.html` with a read-only view of the survey editor.
