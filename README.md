# hardware-pcb-engineering

Agent skill governing end-to-end PCB hardware engineering quality, strict phase ordering, transactional safety, and stop-loss discipline. Designed to complement EDA tool skills such as `lceda-pro-cli`.

## Core Workflow Phases

- **Phase 0 — Cold-Start Constraints & Block Reuse**: Cache datasheet layout guidelines, verify `LCSC -> MPN -> Pinout` round-trip and MLCC derating, and reuse proven modules by relative offset (`blocks/`).
- **Phase 0.5 — Deterministic Electrical Math Gate**: Zero mental math — calculate trace widths, via currents, microstrip/differential impedance, buck inductor/LDO dissipation, and voltage dividers with `scripts/pcbcalc.py`.
- **Phase 1 — Placement Gate & Routability Probe (Blocking)**: Enforce IC-to-passive proximity, capacitor polarity, MST lower bounds, congestion hotspots, and pad-escape checks with `scripts/check_placement.py` before routing.
- **Phase 2 — Two-Stage 45° Routing with Stop-Loss Breakers**: Lock critical 10–15% Stage-A routes first, run headless 45° push-and-shove (`fastroute` / Freerouting) for Stage B, and stop automatically when unrouted nets stall or drop to `<= 5`.
- **Phase 3 — Release Audit, SI/Stub/CPL Geometry & Blind-Skeptic QA**: Enforce Gerber mask/paste/stub checks (`scripts/check_stubs_layer_net.py`), SI structure anti-Goodhart gates (`scripts/check_si_structure.py`), CPL origin/rotation geometry (`scripts/audit_cpl_geometry.py`), 2D FEM IR-drop estimates, and visual inspection.
- **Phase 4 — Post-Bringup Knowledge Snowballing**: Capture verified parts, blocks, and gate assertions after physical bring-up.

## Repository Structure

| Path | Purpose |
| :--- | :--- |
| `SKILL.md` | Main skill instructions and phased engineering workflow |
| `references/cold-start-and-blocks.md` | Datasheet caching, LCSC/MPN verification, and module reuse rules |
| `references/autorouter-and-eda-pitfalls.md` | Transactional EDA safety, Specctra/Freerouting guardrails, and stop-loss rules |
| `references/gates-and-thresholds.md` | Numeric DRC/EMC/SI/DFM thresholds and cross-stage invalidation matrix |
| `references/power-electronics-and-intent.md` | Explicit design intent, 3-part Electrical Net Table, commutation/insulation rules, and non-hiding exceptions |
| `references/schematic-and-aesthetic-craftsmanship.md` | Schematic readability, polarity, 2-layer ground, silkscreen, and 6-view visual QA standards |
| `references/bringup-and-dfm-lessons.md` | Anti-backfeed, shunt filtering, rework thermal keepout, enclosure isolation, and bring-up liveness rules |
| `scripts/pcbcalc.py` | Deterministic electrical, impedance & power-electronics calculator (14 subcommands) |
| `NOTICE` | Upstream open-source conceptual attributions (`OpenPE`, `AI-PCB-layout`) |
| `scripts/check_placement.py` | Zero-sample placement, proximity, crystal distance, congestion, and escape gate |
| `scripts/check_stubs_layer_net.py` | Layer+net dangling stub and dead-via detector |
| `scripts/check_si_structure.py` | Structural SI, 2-layer return-path, crystal keepout, and 45° geometry gate |
| `scripts/check_craftsmanship.py` | LED polarity, silkscreen, dual-side pour, layout alignment, and schematic readability gate |
| `scripts/audit_cpl_geometry.py` | CPL origin/rotation vs Gerber pad geometry audit |
| `evals/smoke_check.md` | Self-validation checklist and script smoke tests |

## Installation

Clone into your agent's skills directory (for example, global `~/.gemini/config/skills/` or project-local `.agents/skills/`):

```bash
git clone https://github.com/vv96ll/hardware-pcb-engineering.git
```

## Quick Script Smoke Check

```bash
python scripts/pcbcalc.py trace-width --current 2.5 --temp-rise 10 --oz 1
```

See [evals/smoke_check.md](./evals/smoke_check.md) for the full validation checklist.
