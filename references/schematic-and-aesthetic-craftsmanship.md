# Schematic Readability & Human-Grade PCB Craftsmanship Standards

Passing electrical DRC (`0` clearance errors) does not make a board manufacturable, debuggable, or worthy of human sign-off. Enforce these craftsmanship standards alongside `check_craftsmanship.py`.

## 1. Schematic Craftsmanship & Polarity Standards
- **Real Wires Within Functional Blocks**: Connect passives, crystals + load caps, reset RC networks, LDOs + bypass caps, ESD arrays, and multi-stage analog front-ends with **actual orthogonal wires**. Reserve net labels for cross-block buses, global power rails, and cross-sheet links — **never** dump floating parts on a grid joined solely by pin-stub net labels.
- **Sheet Frame, Title Block & Power Symbols**: Every schematic page must have a proper drawing border/title block (part, revision, page, date) and standard `GND` / `VCC` power port symbols rather than raw text net labels.
- **Signal & Power Flow**: Draw signals left-to-right (input -> protection -> filter -> MCU/IC -> output) and power top-to-bottom (`VBUS/VIN` -> `LDO/Buck` -> `3V3` -> `GND` pointing down).
- **Zero Text Collisions**: Keep net labels, designators, values, and pin numbers separated with clear whitespace; never overlap net labels onto IC/connector pin numbers.
- **Mandatory LED / Diode Polarity Verification**:
  - Cross-check both schematic symbol `Pin Name` (`A` vs `K`) and PCB footprint silkscreen/document markings (`+`, `-`, diode arrow, chamfer).
  - **JLCEDA / LCSC Trap**: `KT-0603R` / `KT-0805G` (`*-R-RD`) symbols default to Pin 1 = `A` (right) / Pin 2 = `K` (left), whereas `*-RD` footprints use Pin 1 = `K` / Pin 2 = `A`. Always verify `anode_net` is higher potential than `cathode_net` (`check_craftsmanship.py` fails automatically if `A` connects to `GND` or `K` connects directly to a power rail).

## 2. PCB Floorplan, Pin-Swap & Visual Symmetry Standards
- **Centerline & Datum Discipline**: Align primary edge connectors (e.g., main USB-C) and central mechanical features to exact board centerlines (`0.00 mm` unintentional offset) unless constrained by an enclosure CAD drawing.
- **Pin-Swap Before Routing**: When an MCU/FPGA connects to an external header or ribbon bus (buttons, GPIO banks, LEDs), assign/swap MCU GPIOs to match the **physical arrival order** on the PCB BEFORE routing. Never route a neat parallel bus only to drop a 4-via crossover patch mid-flight.
- **True Multi-Channel Symmetry & Analog/Digital Isolation**:
  - Keep identical channels (`CH1..CH4`) intact end-to-end (protection -> divider -> RC filter) with identical relative offsets (`<= 0.15 mm` array jitter) — never rip final RC filters from right-side channels across the board to stack behind left-side channels.
  - Place bias decoupling caps (`C_BIAS_*`) at the **physical bias nodes** they decouple, not clustered at the MCU top edge.
  - Keep digital supply trunks (`3V3`, `5V`) out of high-impedance analog sensor/AFE zones (`22 kOhm+`).
- **UI & Package Consistency**: Match indicator LED packages (`0603` vs `0805`) and align UI elements symmetrically with clear breathing room (`35–45%` balanced whitespace, avoiding cramped knots next to empty deserts).

## 3. 2-Layer Reference-Plane & Routing Craftsmanship Standards
- **Layer 2 (`Bottom`) Is Sacred Ground**: Keep `>= 90%` of signal routing on `Top` (`L1`). Only use short orthogonal `L2` jumpers (`<= 15 mm` per net) where `L1` crossings are unavoidable, and NEVER carve `L2` slots directly beneath `USB*`, `OSC*`, `CLK*`, or high-Z analog traces.
- **Cutout & Diff-Pair Integrity**: Never split a differential pair around opposite sides of a board cutout or mounting hole. Keep `D+`/`D-` tightly coupled on `L1` (`<= 5.0 mm` skew, `<= 4.0 mm` separation), flowing straight through `D_ESD` without long unshielded stubs to secondary headers.
- **Local GND Vias Over Surface Daisy-Chains**: Drop dedicated `GND` vias directly at connector shield pads, ESD ground pins, and decoupling caps. Never snake long perimeter `GND` traces from connector to connector.
- **Dual-Side Copper Balance**: On 2-layer boards, pour stitched `GND` copper on **both** Top and Bottom layers to prevent reflow warpage and shield high-impedance analog front-ends.
- **Clean 45° Geometry**: Zero oblique (`non-45°/90°`) segments, zero `< 89°` acute bends, zero `< 15 mil` stair-step 90° corners, and clean orthogonal/centerline pad entries.

## 4. Silkscreen Craftsmanship Standards
- **Orientation**: Top/Bottom component designators must read strictly **`0°` or `90°`** in board space — **zero `180°` upside-down or `270°` reversed text**.
- **Size & Clearance**: Keep component designators at **`0.60–0.76 mm` (`24–30 mil`, hard max `35 mil`)** with `>= 6 mil` clearance to exposed solder-mask openings (`0` silk over pads, `0` overlapping designators).
- **Mandatory Markings**: Never hide `U*` or `J*` designators; mark Pin 1 clearly on all multi-pin headers/FPCs/ICs; center functional user labels (`USB-C`, `SWD`, `RST`) cleanly adjacent to their connectors.

## 5. Mandatory 6-View Visual QA Protocol
Before any tapeout, render and inspect **6 clean views** (delegate bulk PNG inspection to a read-only visual subagent to protect main-session context):
1. `sch_p*.png` — Schematic PDF pages rendered at `>= 200 DPI` (verify real wires, zero text collisions, LED arrow polarity).
2. `pcb_top.png` — Top copper + pads + vias + Top silkscreen + outline.
3. `pcb_bot.png` — Bottom copper + GND pour (with true `G02`/`G03` arc handling) + vias + Bottom silkscreen + outline.
4. `pcb_traces_only.png` — L1 (red) + L2 (blue) traces + pads + vias **without pours**, overlaid on a `10 mm` grid + board centerlines (exposes spaghetti routing, detours, and off-center placement).
5. `pcb_silk_and_outline.png` — Pads + Top silkscreen + centerlines + outline (exposes upside-down, oversized, or colliding designators).
6. **3D STEP / Mechanical Envelope** — Verify connector overhang/recess, shield tabs, and enclosure clearances.
