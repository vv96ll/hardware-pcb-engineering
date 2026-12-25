# Zero-Sample Cold-Start, Block Reuse & Intake Rules

Even with minimal personal libraries, agents can achieve production-grade hardware design by combining **0-sample physics gates**, **authoritative vendor/OSS extraction**, and **5-minute post-bringup snowballing**.

## 1. Phase 0: Scored Datasheet Extraction Cache
Adopted from `aklofas/kicad-happy` (MIT) & `Kemerd` L19:
- For every switching regulator, USB/high-speed IC, crystal, TVS, LDO, and analog front-end, create `datasheets/extracted/<MPN>.json` containing:
  - Pinout table (pin number, name, direction/type, voltage domain, `Abs Max`)
  - Exact ordering suffix -> package & thermal pad mapping
  - `PCB Layout Guidelines` / EVM constraints (hot-loop order, L1-only SW/FB, inductor/crystal keepouts, trace widths, decoupling cap distances)
  - Source page citations + trust tag (`datasheet-backed` vs `heuristic`)
- **LCSC -> MPN -> Pinout Round-Trip**: Verify every supplier code (`C...`) resolves to the exact manufacturer MPN, ordering suffix, footprint land pattern, and datasheet pin table. Never infer capacitor polarity or pinouts from search snippets alone; human sign-off is required on PDF-extracted IC pin tables when no verified `easyeda2kicad` / library symbol exists.

## 2. Footprint & BOM Intake Checklist
- **POLYGON Pads**: Explicitly set numeric `topSolderExpansion` / `bottomSolderExpansion` (e.g., `2 mil` / `0.05 mm`), never leave `null`.
- **Thermal Pads (QFN/POWERDI/SO-EP)**: Verify segmented paste stencil grid (avoid single giant solder pool / tombstoning).
- **Text-First Land Pattern Check** (`kistack`): Verbalize pad coordinates, pitch, and courtyard before generating or approving custom footprints.
- **BOM & Capacitor Rules**:
  - Account for MLCC DC-bias capacitance derating (`X5R`/`X7R` vs rated voltage), piezoelectric noise on audio/precision analog, and `C0G/NP0` for oscillators/RF/filters (`kistack`).
  - **Visual-Triage Rule** (`easyeda-copilot`): Skip symbol previews for non-polarized 2-pin resistors/inductors/ferrites/fuses, **never exempt capacitors** from polarity/type verification.

## 3. Constraint-Driven Placement DSL & 57-Pattern Motifs
Adopted from `biosshot/easyeda-copilot` / `eda-copilot-backend` (MIT) & `BackplaneWorks/kistack` (MIT):
- **Hierarchy**: `module` -> `block (< 12 parts)` -> `satellite` anchored via `anchor: pin(IC, pinName)` + `localLayout` rigid macros + `block.fixed` for mechanicals + `edgeMount`/`edgePlace` for connectors/LEDs.
- **Schematic-Declared Metadata**: Annotate critical nets/parts directly in schematic attributes (`PCB Block`, `PCB Module`, `PCB Attach`, `PCB Role`) so layout scripts know intent automatically.
- **Key Topology Motifs** (from `eda-copilot-backend`'s 57-pattern recognizer):
  - `buck-loop` / `boost-loop`: input cap (`<= 3 mm`), inductor, catch diode/MOSFET tight hot-loop (`< 25 mm^2`), L1-only SW node, quiet FB divider away from inductor.
  - `crystal`: crystal + load caps symmetric within `<= 4 mm` of MCU/Hub pins, GND guard, L1/L2 keepout under body.
  - `esd-entry`: TVS `< 10–15 mm` from connector pad on signal flow path (no stub T-branch!), GND via `<= 3.0 mm`.
  - `usb-series-pair` / `shunt-kelvin`: matched series R/choke placement, Kelvin sense traces from inner pad edges.
- **5-Tier Placement Order & 9-Item Mechanical Gate**:
  1. Board outline, mounting holes, fiducials (`>= 3`), connectors, light-pipe LEDs (`block.fixed`)
  2. Power stages & high-speed ICs along signal flow
  3. Crystals & timing components
  4. Decoupling caps, TVS, and series passives (`>= 2` physical alternatives before displacing critical parts)
  5. General pull-ups, test points, status LEDs (never let test points drag FSMC/high-speed buses across the board!)

## 4. Three-Artifact Rule Governance & 4-Tier Block Maturity
Adopted from `zhoushoujianwork/easyeda-agent` (MIT):
- **Three-Artifact Rule Governance**:
  1. Dated fab-capability JSON (`fab-rules-jlcpcb.json`, fallback seed)
  2. Runtime board rule authority (live board rules override fallback)
  3. Human engineering manual with explicit `docRule("§...")` backlinks inside every automated check failure
- **4-Tier Block Maturity Ladder**:
  - `draft` -> `topology_ready` -> `compose_ready` -> `verified` + separate `physical_bringup_verified: bool`

## 5. License Hygiene for External Reuse
- **Safe to copy/adapt code**: `MIT`, `Apache-2.0` (keep `NOTICE` if required), `BSD-3-Clause`.
- **Invoke strictly as external CLI tools only**: `GPL-2.0/3.0` (`fastroute`, `WeaveEngine`, `Freerouting`).
- **Conceptual methodology only (zero code copy)**: `AGPL-3.0` (`FYPA`, `KiBot`, `kicad-mcp-pro`), `HIL-ASA-1.0` (`claude-hardware-in-the-loop`), or repos without a `LICENSE` file (`easyeda-api-skill`, `Seeed-Studio/kicad-mcp-server`, `KiCad-DesignRules`).

## 6. Post-Bringup Snowballing (5 Minutes per Board)
See [bringup-and-dfm-lessons.md](./bringup-and-dfm-lessons.md) for bring-up liveness, FPGA volatile-SRAM isolation, rework thermal, and enclosure co-design lessons. Once a board passes physical bring-up, save 3 tiny files:
1. `verified_parts.json` — proven parts with fields `{lcsc, mpn, manufacturer, value, footprint, quantity, designators, sourcing, physical_bringup_verified, caveats}`.
2. `blocks/<module>.json` — intra-module relative coordinates + motif constraints.
3. `gates/` — new automated assertions for every bug discovered during bring-up.
