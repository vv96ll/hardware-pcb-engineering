# Physical Bring-Up, Rework & Enclosure Co-Design Lessons

Lessons captured from physical board bring-up, rework triage, and multi-material enclosure assembly. Apply these rules alongside Phases 0, 1, and 4 so PCB reviews catch failure modes invisible to DRC/ERC.

## 1. Mixed-Domain Schematic & Telemetry Rules (Phase 0)

- **Power-Off IO Anti-Backfeed**: On switchable target power rails or isolated debug/UART interfaces, audit parasitic backfeed paths through downstream IC IO clamping diodes (`UART_TX`, GPIO, SWD). Prefer partial-power-down (`I_off`) buffers/switches where feasible, include series damping/current-limiting resistors, and require firmware to tri-state/Hi-Z TX and active IO lines during target power-off until isolation switches or voltage supervisors fully open plus guard margin (`~100 ms`).
- **Bulk-Cap Discharge Tails & Power-Cycle Interlocks**: Account for target bulk-cap discharge tails (`300–600 mV` residual rail voltage) and voltage-supervisor reset-release delays (`t_RP`, e.g., `240–400 ms` on `MAX809S`). For fast cold-start power cycling, budget an active discharge/bleeder path on controlled outputs and calibrate power-conflict thresholds past normal discharge tails.
- **Low-Value Current-Sense Filtering & Hardware Telemetry Buses**: Low-ohm shunts (`10–50 mΩ`) feeding I2C/ADC current monitors (e.g., `INA3221`) alias switching-regulator ripple at light load under single-shot conversions (`1 avg / 1.1 ms`). Reserve differential RC anti-aliasing pads at the monitor inputs and wire periodic telemetry sensors to **hardware I2C/SPI + DMA** rather than software bit-banged I2C (which blocks high-baud UART/USB concurrency).
- **In-System Unified OTA Path**: On dual-controller boards (MCU + FPGA/coprocessor), route a 4-wire JTAG/SWD bus (with `~22 Ω` series damping resistors) from the main MCU to the FPGA/coprocessor so sealed-enclosure units support single-USB in-system firmware + bitstream upgrades without opening the housing.

## 2. Assembly, Rework & Mechanical Co-Design Rules (Phase 1 / Mechanical)

- **Rework Thermal Keepout Around Hand-Soldered / Customer-Supplied Large ICs**: Maintain hot-air thermal clearance between hand-soldered large packages (`LQFP-100/144`, `QFN`) and adjacent heat-sensitive **active crystal oscillators** or plastic connectors; control rework reflow temperature at `300–320 °C`.
  - **Failure Signature**: A heat-shocked active oscillator can measure open-circuit to `GND` unpowered yet actively drive its output static LOW (`~5 mV`) overcoming an internal pull-up when powered. Confirm by lifting the oscillator and verifying the receiver pin returns to rail.
- **Coordinate-Verified Pin-1 Bench Triage**: Never quote Pin 1 orientation from memory during bench probing — compute exact world pad positions from `.epcb2`/CPL `(x, y, angle)` and cross-check the datasheet pinout before applying probes or hot air.
- **Multi-Material Enclosure Over-Constraint Isolation**: When combining a structural housing with a brittle transparent lid (e.g., SLA clear resin or acrylic), step the housing inner support ledge `~0.30 mm` below the metal standoff tops so screw clamping load lands `100%` on metal standoffs. Use flat pan-head screws in flat-bottom counterbores (never `90°` cone countersunk screws on brittle resin), add backside perimeter stiffening ribs, and simulate angled PCB insertion kinematics (`10–12° -> 0°`) against the complete 3D STEP assembly (`0.000 mm³` collision).

## 3. Bring-Up & Post-Silicon Verification Discipline (Phase 4)

- **Positive Liveness Gate (Anti-"False Green")**: Never treat `error_count == 0` (`link_failures == 0`) as proof a bus or link works when handshakes (`READY` / `ENABLE`) never executed. Require positive liveness evidence: enumerated active channels, non-zero applied clock/baud, and bit-exact payload readback.
- **Volatile SRAM-Only FPGA Fault Isolation**: When diagnosing unconfigured or stalled FPGAs, never touch embFlash or OTP bits. Load a temporary volatile SRAM diagnostic bitstream clocked by the FPGA's **internal `OSC`** to expose `{reset_n, abort_n, pll_lock, ext_clk_alive}` in a single pass, and always restore embFlash inside a `finally` block.
- **Internal Loopback vs. Physical I/O Acceptance**: Always report internal FPGA/MCU loopback benchmarks separately from external physical-fixture verification (which actually exercises bus switches, ESD parts, shunts, and connectors).
- **5-Minute Post-Bringup Snowballing**: Update board profiles (`hardware_verified: true` + calibrated thresholds), export `verified_parts.json`, archive reusable `blocks/`, and promote every bring-up defect into Phase 0–3 automated checks.
