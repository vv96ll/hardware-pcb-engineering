# Autorouter, Specctra DSN/SES & EDA Mutation Pitfalls

## 1. Preferred Headless Specctra Router: `parisxmas/fastroute` (Rust)
Invoke strictly as an **external CLI binary** (GPL-3.0; prebuilt Windows x64 `fastroute.exe` v0.2.0 available on GitHub releases):
- **Why prefer `fastroute` over Java Freerouting**: zero JVM, zero Swing desktop GUI popup, ~5× faster, deterministic (`--parity`), fixes Java's optimizer hang & uncleaned fanout stubs, and supports `--router.max_bend_angle=45`.
- **Recommended Headless Command for 4-Layer Mixed-Stack Boards**:
  ```powershell
  fastroute.exe -de board.dsn -do board.ses `
    --router.fanout.enabled=false `
    --router.max_bend_angle=45 `
    --router.plane_nets=GND,3V3,5V_SW `
    --max-time=180 --report=route_report.json --diagnose
  ```
- **Critical `fastroute` Rules & Caveats**:
  - **Keep `optimizer.enabled=true` on `fastroute`** (bounded and parallel; only disable optimizer on Java Freerouting).
  - **`--router.plane_nets=...` is mandatory on mixed-stack L3 split-plane boards**: `fastroute`'s `plane::compute` returns `None` if any layer has `type signal`, so L3 split planes are ignored unless named explicitly via `--router.plane_nets`.
  - **Parallel RAM**: default parallel mode uses `2.6–4.8 GB` RSS; pass `--router.autorouter.max_threads=1 --multi-start=1` if RAM is constrained. (Note `-mt` and `--router.via_costs` are not valid `fastroute` flags.)
  - **Lock critical diff pairs in Stage A**: `--pairs` uses leader/follower coupling and can release on unrouted items.

### Java Freerouting Fallback Rules
If `freerouting-cli.exe` (v2.6.0+) or `freerouting.jar` is used:
- NEVER launch without `-Djava.awt.headless=true --gui.enabled=false` (prevents Swing `User Settings` desktop popups).
- ALWAYS pass `--router.fanout.enabled=false` (prevents 700+ blind fanout vias choking L1/L2 on QFP/0402 boards).
- ALWAYS pass `--router.optimizer.enabled=false` on Java Freerouting (avoids unbounded 15+ min post-route optimizer hangs; clean collinear/micro-segments in Python instead).

## 2. Specctra `.dsn` Patching Math (Zero-DRC Convergence)
1. **Paste `via_keepout` Inward Inset Formula** (never expand outward!):
   $$\text{inset} = R_{\text{via\_pad}} + \text{clear} - R_{\text{drill}} - \text{safety\_margin}$$
   Example for `0.30/0.60 mm` (`11.811/23.622 mil`) vias and `6.05 mil` clearance: `R_via_pad + clear = 17.86 mil`, `R_drill = 5.91 mil` -> `inset = 10.5 mil` (clamped to `0.5 mil` box at pad center for pads `<= 22 mil`). Keeps via drills `>= 7.36 mil` outside paste edges while halving the QFP/0402 blocking halo.
2. **Strictly Disjoint Inner Power-Plane Polygons**:
   - Never emit overlapping `3V3`/`5V_SW`/`3V3_TGT` polygons on `Inner2` (`Power-plane validation failed` creates ~20 fake unrouted plane ties).
   - Subtract foreground zones + split gap (`12 mil`) and verify pairwise `.intersection(other).area == 0` with zero circular cutouts so DSN loads in `< 0.1 s`.
3. **1:1 Keepout Alignment**:
   - Match router `keepout` boxes on L2 (`BottomLayer`) 1:1 with post-route audit `KEEPOUT_SPECS` (+2 mil margin), and inset L1 (`TopLayer`) keepouts strictly between pad inner edges (`>= 10 mil` margin) so component own traces never trigger `ObstacleArea` collisions.
4. **Stage-A Cleanliness**:
   - Verify `0` Stage-A DRC and `0` pre-existing `ObstacleArea` collisions BEFORE exporting `.dsn` to Stage B.

## 3. Transactional EDA Safety & Readback Traps
- **JLCEDA Pro Batch Mutations** (`lceda-pro-cli` + `easyeda-agent` + `kistack`):
  - Wrap batched PCB writes in `beginCommandGroup` / `commitCommandGroup` / `rollbackCommandGroup` for intra-batch atomicity.
  - Note JLCEDA Pro lacks post-commit undo, schematic programmatic undo, and page-delete undo: always save pre-run file snapshots and verify post-commit readback (`saved: true`, primitive counts, poses, pad sides).
- **Native Flip vs Layer Edits**: Never flip components by editing `layerId` alone (leaves pads/courtyards unflipped); use native Flip APIs.
- **Raw `eda.pcb_Drc.check()` Internal Scale Trap** (`easyeda-copilot`): Raw `pcb_Drc.check()` coordinates/distances use an internal scale that is neither `mm` nor PCB API `mil` — never hardcode thresholds against raw DRC coordinates without calibrating units.
- **Pour Refill Before Preview/Audit**: Never run visual preview or sign-off with `pours_pending > 0`; rebuild L1/L2/L15/L16 pours before DRC and export.
- **Zero-BOM/CPL Fiducials (`PCB_PrimitiveFill` + `PCB_PrimitiveRegion`)**: Instead of adding dummy Fiducial footprints (which pollute BOM/CPL/FlyingProbe pad counts), place `PCB_PrimitiveFill` circles on Top Copper (`layer 1`, `1.0 mm` diameter) + Top Solder Mask (`layer 5`, `2.0 mm` diameter) inside a `PCB_PrimitiveRegion` keepout (`rule 7`, no-pour) inset `>= 5 mm` from board edges.
- **Courtyard / 3D-Body Clearance != Pad-Only Outline**: Offline Python geometry pre-checks that model only copper pads miss JLCEDA Pro component courtyard / 3D-body DRC rules. Always model component courtyard/silk bounding boxes or verify with native DRC right after the first atomic commit.
- **Native EDA Rules vs External Script Thresholds**: Check native EDA Differential Pair rules (e.g. `1.0 mm` native length tolerance vs `2.0 mm` in external scripts) before locking final trace lengths.
- **Time-Box Offline Micro-Solvers (~10 min)**: Do not spend 40+ minutes micro-tuning secondary coordinates offline before running a real native EDA DRC check; freeze clean P0+P1 geometry early, commit atomically inside `beginCommandGroup`, and verify against native DRC under the 2-round stop-loss rule.
- **Silent `create()` Drops**: JLCEDA Pro's `PCB_PrimitiveLine.create()` / `Via.create()` can silently drop a primitive when clearance is slightly tight (e.g. `4.88 mil` from a via) without throwing. Always assert every `create()` call returns a non-null primitive handle (`failL == 0`, `failV == 0`).
- **Collinear Contiguous Segment Drop-on-Save Bug (Why Cold-Reload Strict DRC Is Mandatory)**: Creating two collinear contiguous copper segments inside one `beginCommandGroup` can merge in RAM (showing `0` in-memory DRC errors) yet vanish on `.epcb2` disk serialization, creating real open circuits (`No Connection`). Always merge collinear runs into a single segment before `create()`, and ALWAYS verify strict native DRC in a **fresh cold-reload session** before exporting `fab/*` (never save PCB during cold-reload).
- **Metric-Chasing Via Symmetry (Goodhart Trap)**: Requiring `[N, N]` equal via counts on differential pairs can push an agent to punch 2 useless vias on an unbroken L1 `DP` trace (`0.9 mm` L2 hop) just to pass `--max-mate-via-mm`. Never degrade a clean L1 trace for via-count symmetry; keep `DP` unbroken on L1 and document `[0, 2]` with `<= 1.0 mm` GND return vias as an explicit `OVERRIDE`.

## 4. Hard Stop-Loss & Multi-Agent Anti-Ping-Pong Rules
- **Forbid Orthogonal Grid-Fill Routers**: Never use Manhattan/grid A* fill scripts to close residual ratlines (causes thousands of 90° stair-steps, acute angles, and 20–40 via detours).
- **Forbid `protect 90%+` Narrow Ping-Pong**: Locking 6,000+ Stage-B wires and unprotecting 9–17 nets starves the push-and-shove solver. Keep non-Stage-A neighbors `normal` in congestion zones.
- **2-Round Circuit Breaker**: If 2 consecutive runs fail to reduce unrouted count, OR once routing reaches `<= 5` unrouted nets (`95–98%`): STOP autorouting immediately, diagnose with 3-state `routability`, and either close deterministically in 45° or escalate to **Human Checkpoint #2** (~15 min EDA GUI interactive shove).
- **Coordinator Supervision**: In multi-agent/swarm runs, never sleep `mentions_only: true` while two workers exchange `.dsn`/`.ses` files.
