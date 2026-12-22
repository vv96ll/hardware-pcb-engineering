# Explicit Design Intent, Power-Electronics Layout & Non-Hiding Exceptions

Adapted conceptually from [OpenPE](https://github.com/Open-Power-Electronics/OpenPE) (`Apache-2.0`) and `power-pcb-design` ([AI-PCB-layout](https://github.com/ChengminLi/AI-PCB-layout), `CC-BY-4.0`); see [NOTICE](../NOTICE).

## 1. Explicit Design Intent (`design_intent.json`) & 3-Part Electrical Net Table
Do not rely exclusively on net-name regexes to classify critical circuits. For mixed-signal, high-speed, or power-electronics boards, declare explicit intent in `design_intent.json` (passed to `check_si_structure.py --intent`):

```json
{
  "reference_layer": 2,
  "reference_net": "GND",
  "fast": ["USB_DP", "USB_DN"],
  "switching": ["BUCK_SW"],
  "sensitive": ["BUCK_FB", "CS_P", "CS_N"],
  "supply": ["VBUS", "3V3"],
  "diff_pairs": [["USB_DP", "USB_DN"]],
  "budgets": {
    "separation_mm": 0.5,
    "edge_mm": 0.4,
    "ref_coverage_min_pct": 85.0
  },
  "exceptions": [
    {
      "check": "reference_fill_coverage",
      "target": "BUCK_SW",
      "reason": "Intentional reference cutout beneath inductor / switch node",
      "pcb_sha256": "<exact sha256 of current .epcb2>"
    }
  ]
}
```

For power converters, inverters, and motor drives, back up `design_intent.json` with a **3-part Electrical Net Table** (mark missing values `unresolved` — never invent numbers):
1. **Nodes**: schematic/PCB net, reference node (`PGND`/`SGND`/chassis), working voltage, worst-case peak voltage (including startup/fault/ringing), `dv/dt`, ringing, voltage class, and keep-out constraints.
2. **Branches & Loops**: ordered path (parts & pins), worst-case RMS current, peak/fault current, `di/dt`, parasitic loop-inductance budget, conductor/via sizing basis, and verification method. (One row per branch — never assign a single current to an entire multi-branch net.)
3. **Domain Pairs / EMC Source-Path-Receiver**: aggressor node, receiving conductor/domain (winding, heatsink, enclosure, cables, sensitive sense nets), coupling mechanism (`i = C * dv/dt`), and insulation/spacing class.

## 2. Insulation, Clearance, Creepage & Copper Capability
- **Separate 3 Distinct Quantities**:
  - **Clearance** (through air)
  - **Creepage** (along insulating surface)
  - **Solid insulation** (through PCB dielectric / prepreg)
  Even on a flat board, required clearance and creepage values can differ. Never invent standard table values from memory — cite the applicable standard edition, pollution degree, overvoltage category, altitude, and material group/CTI, or mark the criterion `unresolved`.
- **Solder Mask != Safety Coating**: Do not credit solder mask as functional/safety insulation coating; fabricator minimum spacing does not certify safety compliance.
- **Copper Sizing Honesty**: Size each branch for worst-case RMS current plus stated margin and permitted temperature rise. Treat legacy IPC-2221 formulas (`pcbcalc.py trace-width`) as preliminary estimates; verify thermal necks, thermal spokes, pad entries, and unequal parallel-via sharing on the final poured board.

## 3. Commutation Cells, Gate-Drive & Current-Sense Discipline
- **Commutation Cell First**: Trace current arrows for adjacent switching states to separate the full energy-transfer path from the small high-`di/dt` commutation cell:
  - **Buck**: local input HF cap + high-side switch + low-side switch/diode + return.
  - **Boost**: switch + rectifier + local output HF cap (input inductor is not interchangeable).
  - **Flyback**: primary on-state loop and RCD clamp turn-off loop traced separately from secondary rectifier loop.
  - Use `pcbcalc.py loop-spike` (`V_spike = L_loop * di/dt`) to quantify ringing budget before locking copper.
- **Gate Driver Decoupling & Kelvin Return**: Size driver bypass starting from `C_eff >= Q_pulse / deltaV` derated for MLCC DC bias (`pcbcalc.py gate-decap`). Pair gate trace tightly with its return path; return directly to Kelvin-source when available. Do NOT move a controller's shared signal ground to the source side of a low-side current shunt just to shorten the gate loop.
- **Current-Sense & Filter Integrity**: Route Kelvin sense lines directly from shunt pad terminals with zero power current sharing the sense trace. Keep high-`dv/dt` switch-node copper minimal (`pcbcalc.py displacement-current` for `i_cm = C * dv/dt`). Avoid direct copper bypasses or accidental capacitive bridges across EMI/common-mode choke input and output sides.

## 4. Partial Completeness, Non-Hiding Exceptions & Baseline Locks
- **Explicit Coverage Taxonomy**: Automated geometry checks report `completeness: "partial"` with separate `checked`, `not_verified`, and `not_applicable` lists. Missing saved copper pours, missing Gerber pads, or missing board outlines are **never** treated as clean passes — zero geometric findings do not prove EMC/regulatory compliance.
- **Non-Hiding Revision-Bound Exceptions**:
  - Every exception requires non-empty `check`, `target`, and `reason`.
  - Exceptions are **annotative only**: they never delete findings or decrement raw `counts`.
  - Bind exceptions to `pcb_sha256`: any board edit automatically marks old exceptions `stale_invalidated` until re-reviewed on the new revision.
- **Baseline-Lock Human Gates**: Treat human-approved decisions from earlier stages as locked baselines. If a downstream trade-off requires altering an approved decision, stop, explain the conflict and options, and reopen that gate rather than silently modifying it.
