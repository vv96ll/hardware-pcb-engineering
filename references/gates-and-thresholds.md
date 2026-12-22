# Gates, Thresholds & Verification Reference

## 1. Phase 1: Placement Gate (`check_placement.py`)
- **Decoupling Capacitor Proximity**: `<= 2.54 mm` (`100 mil`) strict / `<= 4.0 mm` baseline from cap power pad to parent IC power pin.
- **Reverse-Polarity Decoupling Cap Guard (`GROUND PAD FACES PIN`)**: Flag if the cap's `GND` pad is measurably closer (`> 0.15 mm`) to the IC power pin than its power pad.
- **Local 2-Pin Passives**: Series resistors, pull-up/down resistors, LED current-limiting resistors, and local inductors/ferrites `<= 10.0 mm` to their parent non-passive pin.
- **2-Pin Crystal / Flying-Cap Symmetry**: Both pads symmetric relative to parent IC pins (`<= 4.0 mm` strict / `<= 6.0 mm` baseline via `--crystal-mm`); zero unrelated tracks inside crystal/inductor keepouts.
- **Zero-Net Scientific-Honesty Guard**: If pads are parsed with zero nets, `check_placement.py` returns `status: "unavailable"`, `passed: false`, and exit `2` rather than a false-positive pass.
- **Legal GND Via Reachability**: Decoupling/TVS GND pads must have a legal through-via site `<= 1.2 mm` (strict) / `<= 3.0 mm` (EMC `DC-003`/`ES-002`).
- **Euclidean MST Bounds**: Alert on any 2–4 pin non-plane net with MST `> 45.0 mm` before routing starts.
- **Ratsnest Congestion Grid**: Rasterize MST edges onto `5.0 × 5.0 mm` cells to flag L1/L2 bottleneck cells before routing.
- **3-State Routability Probe** (adopted from `zhoushoujianwork/easyeda-agent`):
  - `trapped`: `>= 1` pad cannot escape by min-width track or legal via -> lists exact blocking primitives.
  - `not-locally-trapped`: all pads escape locally; channel congestion requires layer/fanout adjustment, never rule relaxation.
  - `unknown`: incomplete geometry/pad capture -> **non-zero exit**, never treated as pass.

## 2. Phase 3: Routing, EMC & DFM Gates
- **Geometry & Angles**:
  - `0` copper segments `< 1.0 mil`
  - `0` acute angles (`< 89.0°`) on both degree-2 bends and degree-3+ T-junctions
  - `0` non-45°/90° oblique segments `> 0.5 mm` (`19.7 mil`)
  - `0` grid stair-step 90° corners (degree-2 90° corners where either segment `< 15 mil`), total 90° corners `<= 1.0%`
- **Power Widths (IPC-2152, 1 oz outer, length-weighted avg with `<= 2.5 mm` pad neckdown)**:
  - High-current trunks (`>= 2–3 A`): `>= 20 mil` avg, `>= 12 mil` min
  - Branch/port power (`0.5–1 A`): `>= 15 mil` avg, `>= 10 mil` min
  - Buck switch nodes (`*_SW`): `100%` L1, `0` vias, `>= 14–20 mil`, hot-loop area `< 25 mm^2` (`SW-002`/`SW-003`)
  - Buck feedback (`*_FB` / `VOUT_SENSE`): `100%` L1, `0` vias, `<= 20 mm`, `0.0 mm` overlap under power inductors
- **EMC & Return Path Thresholds** (ported from `aklofas/kicad-happy` + `easyeda-agent`, MIT):
  - Signal via to nearest `GND` return via: `<= 1.0 mm` (high-speed/diff transitions)
  - `DC-003` decoupling cap via distance (`>= 4` layers): `<= 3.0 mm`
  - `ES-001/002` ESD/TVS: TVS `< 10–15 mm` from connector entry + `>= 1` `GND` via `<= 3.0 mm`
  - `XT-001` 3H / `3W` crosstalk: parallel run `>= 5.0 mm` (`20 mil`) within `15°` requires `>= 3H` / `3W` spacing
  - `CK-003` clock/oscillator trace to external connector: `>= 10.0 mm`
  - `fiducials`: `>= 3` non-collinear fiducials when Top SMD pads `>= 30`
  - `silk-over-pad`: `>= 6.0 mil` clearance from silkscreen text box to exposed copper/mask; Top designators `<= 30 mil`

## 3. Gerber Mask, Paste, Stub & Drill Deduplication Gate
- Every `.GTP`/`.GBP` paste pad and outer-layer `PolygonMacro` copper pad must be covered by `.GTS`/`.GBS` solder-mask opening; `0` `null` `POLYGON` solder expansions in `.epcb2`.
- `0` non-power dangling stubs (degree-1 copper endpoints not on pad/via).
- **Layer+Net Stub Blind-Spot Guard**: Generic Gerber-only `--check-stubs` tools without net/layer awareness can both false-positive on eccentric via landings (`3 mil..R_via` where the opposite layer connects) and **false-negative** on a Bottom-layer dangling trace sitting beneath a Top-layer SMD pad (`LED_TGT4_N` on L2 under `U1_3` Top pad). Always cross-check degree-1 copper endpoints against **same-layer** pads and plated vias + opposite-layer connectivity in the EDA/connectivity model.
- **Fiducial Gerber Check**: When Top SMD pads `>= 30`, verify `>= 3` non-collinear fiducials in Gerber (`~1.0 mm` outer copper pad + `~2.0 mm` `.GTS` mask opening, no `.GTP` paste, excluded from assembly BOM/CPL if bare PCB marks).
- `0` paste-over-via drills.
- **JLCEDA Pro Drill Pitfall**: JLCEDA Pro exports BOTH `Drill_PTH_Through.DRL` (all PTH holes including vias) and `Drill_PTH_Through_Via.DRL` (via subset). Always deduplicate drills by `(round(x, 4), round(y, 4), round(diam, 4))` to avoid 2× via double-counting.
- Hash both normalized (timestamp/UUID-stripped) and raw Gerber archives (`SHA-256`) to detect silent regressions.

## 4. 2D FEM DC Copper IR-Drop Gate
- **Physical Parameters (JLC04161H-3313 4-layer)**: `1 oz` outer (`35 um`, `~0.493 mOhm/sq`), `0.5 oz` inner (`17.5 um`, `~0.985 mOhm/sq`), stackup-weighted via barrel spans (`0.0994 / 1.265 / 0.0994 mm`, never uniform `r_total / 3.0`).
- **Numerical Rigor**:
  - Deduplicate plated `.DRL` drills; exclude non-copper NPTH holes (`Drill_NPTH_Through.DRL`).
  - Derive raster extents from `GKO` board outline (never only pins/drills, which clips edge copper).
  - Render `"O"` (obround) apertures as stadium/rounded rectangles (`draw.rounded_rectangle`), not sharp rectangles (which false-short adjacent inner pours).
  - Repair self-touching `%G36` polygons with `poly.buffer(0)` only after checking parity/validity.
  - Zero BOTH row and column for Dirichlet nodes (`G_sub[r, :] = 0; G_sub[:, r] = 0; G_sub[r, r] = 1`), solve with exact `spsolve`, and assert `relative_residual < 1e-6`.
- **Scientific-Honesty Status Taxonomy** (`biosshot/easyeda-copilot`):
  - Classify every analysis result as `complete`, `conditional`, `partial`, or `unavailable`.
  - Unsupported metrics must return `unavailable` with diagnostics — **never** substitute `0` for an unavailable quantity.
  - Always label FEM outputs as **2D FEM simulation estimates (unmeasured on physical hardware)**.

## 5. CPL Geometry Audit & 3D STEP
- Run `audit_cpl_geometry.py` (`0.10 mm` symmetric pad-centroid match + axis rotation check + Top/Bottom match + SHA-256 provenance) to catch 90°/180° SMT rotation defects before upload.
- Run 3D STEP check: `100%` fitted BOM modelled, `0` intersections, `0` errors.

## 6. Cross-Stage Invalidation Matrix & Blind-Skeptic QA
Adopted from `Keitark/pcba-design-skills` & `Kemerd/claude-hardware-in-the-loop`:
- Any edit to an upstream artifact immediately marks downstream stages **`BLOCKED`** until re-verified:
  - `netlist` / `circuit` -> blocks `circuit..order`
  - `mpn-package` -> blocks `sourcing..order`
  - `footprint` / `placement` -> blocks `placement..order`
  - `routing` -> blocks `routing..order`
  - `bom` -> blocks `sourcing`, `manufacturing_release`, `assembly_placement`, `order`
  - `cpl` or `browser-placement` (JLCPCB web preview tweaks!) -> blocks `manufacturing_release`, `assembly_placement`, `order`
- **Anti-Goodhart & Blind-Skeptic Review**:
  - Never waive, downgrade severity, or delete checks (`OVERRIDE` keyword required for any explicit exception; report *"liberties taken"*).
  - **SI, Reference-Fill Coverage, 2-Layer Ground & Geometry Gate (`check_si_structure.py`)**:
    - Supports optional `--intent <design_intent.json>` (`fast`/`switching`/`sensitive`/`supply`/`diff_pairs`/`reference_layer`/`reference_net`/`budgets`/`exceptions`), reporting `intent_source: "explicit"` vs `"heuristic_fallback"`.
    - **Reference-Fill Polygon Projection Coverage**: Projects critical `L1` segment centerlines onto saved `POURED` outer-minus-hole polygons (`>= 85.0%` baseline, configurable via `--ref-cov-min-pct`); if no saved `POURED` polygons exist for the reference layer/net, marks `reference_fill_coverage` as `not_verified` instead of returning a clean pass.
    - **Separation & Board-Edge Clearance**: Checks same-layer `fast`/`switching` vs `sensitive` edge-to-edge distance (`>= 0.50 mm` baseline) and critical track clearance to `OUTLINE` / cutouts (`>= 0.40 mm` baseline; `not_verified` if outline missing).
    - **Partial Completeness & Non-Hiding Exceptions**: Always emits `completeness: "partial"`, `pcb_sha256`, and `coverage` (`checked`/`not_verified`/`not_applicable`). Exceptions (`--exceptions` or `intent.exceptions`) require `check`, `target`, and `reason`, auto-expire as `stale_invalidated` when `pcb_sha256` changes, and **never** decrement raw `counts`.
    - Auto-detects `2`-layer vs `4+`-layer stackups and matches `_DP`/`_DM`, `_DP`/`_DN`, and `_P`/`_N` differential pairs (`<= 5.0 mm` skew, `<= 4.0 mm` p90 separation — catches pairs split around cutouts).
    - **2-Layer Return-Path Integrity**: Flags critical `L1` signals (`USB*`, `OSC*`, `CLK*`, `ADC*`, `PZT_*`) crossing non-`GND` `L2` slot traces (`l2_gnd_slot_crossings`), and advises on `L2` non-`GND` nets `> 15.0 mm`.
    - **Crystal Body Keepout**: Flags unrelated non-`GND` copper crossing under crystal bodies on `L1`/`L2`.
    - **45° Geometry Discipline**: Enforces `0` `<1 mil` micro-segments, `0` non-45°/90° oblique segments `> 0.5 mm`, `0` `<89°` acute bends, and `0` `<15 mil` stair-step 90° corners on signal/power nets.
    - Never split an unbroken L1 diff-pair trace into a `< 2.0 mm` L2 hop solely to match mate via counts (use Scheme B + explicit `OVERRIDE` when only one trace needs a crossing).
    - Multi-pad same-net connector breakouts (e.g. Type-C `A6/B6`, `A7/B7`) must join `<= 1.5–2.0 mm` at pad roots (no `3+ mm` Y-stubs), and `VBUS` must not wrap outside mechanical shell shield pins.
    - High-speed `L2` traces (`USB*`, `FSMC*`, `CLK*`) must NOT cross `L16` split-plane boundaries (`0` crossings).
    - Keep via center-to-center spacing `>= 0.90 mm` (`0.60 mm` pad) to prevent inner-plane anti-pad merging into `GND` slots/walls.
    - Parallel buses (`FSMC*`): clear bus corridors of non-critical blockers/DNP test-point long branches (`<= 45 mm` max, `<= 2.0x` detour, `<= 20 mm` skew).

## 7. Polarity, Silkscreen, Craftsmanship & Schematic Gate (`check_craftsmanship.py`)
See [schematic-and-aesthetic-craftsmanship.md](./schematic-and-aesthetic-craftsmanship.md) for full methodology:
- **2-Pin LED Polarity**: Cross-checks schematic symbol `A`/`K` and footprint cues; fails if `A` connects to `GND` or `K` connects directly to a power rail.
- **Silkscreen**: `0°`/`90°` world orientation only (`0` `180°`/`270°` upside-down designators), `<= 35 mil` max (`24–30 mil` target), `0` designator overlaps, `0` hidden `U*`/`J*` designators.
- **2-Layer Copper Balance**: Both `L1` and `L2` must have `GND` pours (unless `--allow-single-side-pour`).
- **Layout Aesthetics**: Flags primary edge connectors slightly off-center (`0.5–5.0 mm`), indexed array alignment jitter (`> 0.15 mm`), and mixed indicator LED packages.
- **Schematic Readability**: Flags wire-free sheets (`< 25%` multi-component wired nets or `0` power/GND symbols) and net-label/designator overlaps.
  - Run a critical-net regression diff after every reroute.
  - Run a fresh blind-skeptic review pass seeing only raw artifacts, rendered Gerber PNGs, audit JSONs, and spec.
