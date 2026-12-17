---
name: hardware-pcb-engineering
description: >-
  End-to-end PCB hardware engineering methodology, placement-before-routing gates,
  deterministic electrical calculators, zero-sample cold-start reference sourcing,
  45-degree routing & autorouter guardrails (fastroute / Freerouting), stop-loss
  circuit breakers, CPL rotation geometry audit, and visual/DFM/PDN verification.
  Use when designing, revising, re-laying out, or auditing schematics and PCBs
  alongside EDA tool skills such as `lceda-pro-cli`.
---

# Hardware PCB Engineering Workflow (`hardware-pcb-engineering`)

Govern **engineering quality, strict phase ordering, transactional safety, and stop-loss discipline** across PCB projects. Delegate EDA-specific commands to the matching tool skill (e.g., `lceda-pro-cli`).

## Core Principle: Separate What Agents Do Well From What They Do Poorly

- **Agents excel at (automate 100%)**: LCSC/MPN round-trip checks, Datasheet/EVM constraint caching, deterministic math (`pcbcalc.py`), netlist/pinout cross-checks, code-enforced placement/routing/EMC/CPL/DFM/3D/2D-FEM gates, and fabrication packaging.
- **Agents are poor at (never brute-force blindly)**: 2D spatial congestion intuition, hand-picking hundreds of trace coordinates in JSON/JS, and offline whack-a-mole routing. Use **constraint-driven placement + deterministic solvers + visual-in-the-loop + two short human checkpoints**.

## Phased Workflow (Strict Order — Never Skip Ahead)

### Phase 0: Cold-Start Constraints, Part Round-Trip & Footprint Intake
Read [cold-start-and-blocks.md](./references/cold-start-and-blocks.md) before schematic freeze or board layout.
1. **Scored Datasheet Cache**: For every regulator, USB/high-speed IC, crystal, TVS, and analog front-end, cache extracted specs + `PCB Layout Guidelines` in `datasheets/extracted/<MPN>.json` with page citations and `datasheet-backed` vs `heuristic` trust tags.
2. **LCSC -> MPN -> Pinout Round-Trip**: Verify every supplier code resolves to the exact ordering suffix, package, and pinout; apply MLCC DC-bias/piezo/C0G derating and verify `POLYGON` mask expansion, segmented QFN paste stencils, and 3D STEP availability.
3. **Reuse Modules by Relative Offset (`blocks/`)**: When revising a board (especially 2-sided -> 1-sided SMT), keep only mechanical anchors + intra-block relative offsets; NEVER stuff relocated passives into random free gaps. Follow the 4-tier maturity ladder (`draft -> topology_ready -> compose_ready -> verified` + `physical_bringup_verified`).

### Phase 0.5: Deterministic Electrical Math Gate (Zero LLM Mental Math)
Run `python "<skill-dir>/scripts/pcbcalc.py" <subcommand>` for trace widths, via currents, microstrip/differential impedance, buck inductor/LDO dissipation, voltage dividers, RC filters, and power budgets. Verify schematic feedback dividers (`Vout`), TVS `V_clamp <` downstream IC `Abs Max`, and part derating before layout.

### Phase 1: Placement Gate & Routability Probe BEFORE Routing (Blocking)
**Layout determines 80% of routing quality.** Never route until placement passes:
1. **Hybrid Critical-First + Multi-Seed Placement**: Anchor mechanicals (`block.fixed`) -> place power/clock/USB/main ICs along signal flow -> place secondary passives within motif-aware affinity bounds (try `>= 2` physical alternatives before displacing critical parts).
2. **Run Zero-Sample Placement Gate**:
   ```powershell
   python "<skill-dir>/scripts/check_placement.py" --pcb "<board.epcb2>"
   ```
   (Or pass `--gerber "<Gerber.zip>"` / `--fp "<FlyingProbeTesting.json>"`.)
   Enforces bidirectional IC<->passive proximity (`<= 2.54 mm` strict / `<= 4.0 mm` baseline decoupling, `<= 10.0 mm` local series/pull/LED resistors), reverse-polarity decoupling cap guard (`GROUND PAD FACES PIN`), MST lower bounds, `5x5 mm` ratsnest congestion hotspots, and pad-escape `routability` checks (`trapped` / `not-locally-trapped` / `unknown` never-pass).
3. **Visual-in-the-Loop + Human Checkpoint #1 (~10 min)**: Render a ratsnest/congestion preview (never skip capacitor polarity checks) and obtain layout sign-off before freezing coordinates.

### Phase 2: Two-Stage 45-Degree Routing (With Stop-Loss Circuit Breakers)
Read [autorouter-and-eda-pitfalls.md](./references/autorouter-and-eda-pitfalls.md) before running any router or batch PCB mutation.
1. **Transactional Safety**: On JLCEDA Pro PCB writes, wrap batches in `beginCommandGroup`/`commitCommandGroup`/`rollbackCommandGroup`, keep pre-run file snapshots, and verify post-commit readback (`saved: true`, primitive counts/poses).
2. **Stage A — Critical 10–15% (Clean 45°, Locked)**: Route and lock power trunks/branches, Buck SW/FB (`100% L1`, `0` vias, `< 25 mm^2` loop), crystals, coupled/matched diff pairs, and high-speed buses. Verify `0` Stage-A DRC and `0` self-keepout collisions BEFORE Stage B.
3. **Stage B — General 85% (45° Push-and-Shove Only)**:
   - **FORBIDDEN**: Never use orthogonal/Manhattan grid-fill scripts to close residual ratlines.
   - **Preferred Headless Specctra Router (`fastroute` Rust CLI) or Headless Freerouting**:
     - Run strictly headless (zero desktop GUI popups), `--router.fanout.enabled=false`, `--router.max_bend_angle=45`, explicit `--router.plane_nets=GND,3V3,...` on mixed-stack boards. (Keep `optimizer.enabled=true` on Rust `fastroute`; disable `optimizer` only on Java Freerouting.)
     - Compute paste `via_keepout` via inward inset (`inset = R_via_pad + clear - R_drill - safety_margin`), emit strictly disjoint inner plane polygons (`0` overlap warnings), and align DSN keepout boxes 1:1 with post-route audit keepouts.
   - **Hard Stop-Loss Circuit Breaker**:
     - NEVER lock 90%+ of Stage-B wires (`protect`) and ping-pong 5–20 nets across repeated autorouter runs.
     - If **2 consecutive runs** fail to reduce unrouted count, OR once routing reaches **95–98% (`<= 5` unrouted nets)**: **STOP immediately**. Close the final `<= 5` nets deterministically in clean 45° geometry or hand off to **Human Checkpoint #2 (~15 min interactive shove in EDA GUI)**.
     - Multi-agent coordinators must actively supervise routing workers (never sleep blind while workers ping-pong `.dsn`/`.ses`).

### Phase 3: Code-Enforced Release Audit, CPL Geometry & Blind-Skeptic QA
Read [gates-and-thresholds.md](./references/gates-and-thresholds.md) for all numeric thresholds and the cross-stage invalidation matrix.
- **Anti-Goodhart Rule**: Never treat `0 DRC` + `0 ERC` + `100% netlist match` as release-ready; never waive, downgrade, or delete checks to pass (`OVERRIDE` required for any explicit exception).
- Require ALL 6 gate families + visual inspection before tapeout:
  1. **Gerber Mask / Paste / Stub Gate**: `0` missing `.GTS`/`.GBS`, `0` null `POLYGON` solder expansions, `0` dangling stubs, `0` paste-over-via drills (always deduplicate JLCEDA Pro's `Drill_PTH_Through.DRL` vs `Drill_PTH_Through_Via.DRL`), plus `python "<skill-dir>/scripts/check_stubs_layer_net.py" --pcb <file.epcb2> --gerber <Gerber.zip>` (`0` layer+net stubs & dead vias).
  2. **Routing & EMC Quality Gate**: `0` `<1 mil` micro-segments, `0` acute angles, `0` `<15 mil` 90° stair-steps, `<= 1%` total 90° corners, power widths, Buck SW/FB/loop area, keepouts, return-via `<= 1.0 mm`, TVS path `<= 10–15 mm` + GND via `<= 3.0 mm`, `3H/3W` crosstalk, fiducials `>= 3`, silk-over-pad `6 mil`, critical-net regression diff.
  3. **Differential & Reference Plane Gate**: width/gap, parallel coupling %, length match, continuous adjacent reference plane. **Anti-Goodhart**: NEVER chop a clean L1 trace with 2 dummy L2 vias (`< 2.0 mm`) solely to match via counts on the mate trace. Run `python "<skill-dir>/scripts/check_si_structure.py" --pcb <file.epcb2> --gerber <Gerber.zip>` (`0` fake-symmetric hops, `<= 2.0 mm` connector Y-stubs, `0` L2 high-speed cross-plane splits, via center-to-center `>= 0.90 mm`, parallel bus detour `<= 2.0x`).
  4. **2D FEM DC IR-Drop Gate**: deduped drills, exact `spsolve`, GKO/Gerber unclipped extents, stackup-weighted via barrel spans, status tagged as **2D FEM estimate (unmeasured on physical hardware)**.
  5. **CPL Origin/Rotation Geometry & 3D STEP Gate**: run `python "<skill-dir>/scripts/audit_cpl_geometry.py" --cpl <CPL.csv> --gerber <Gerber.zip>` (`0.10 mm` pad match) + `100%` STEP modelled, `0` intersections.
  6. **Visual Gerber PNG + Fresh Blind-Skeptic Review**: Inspect rendered Top/Bottom & critical-zone PNGs; run a fresh review pass seeing only raw artifacts + spec; enforce cross-stage invalidation (`BLOCKED` if upstream BOM/CPL/browser-placement changes).

### Phase 4: Post-Bringup Knowledge Snowballing (5 Minutes per Board)
After physical bring-up passes, capture `verified_parts.json`, `blocks/<module>.json`, and new `gates/` assertions. See [smoke_check.md](./evals/smoke_check.md) for skill self-validation.
