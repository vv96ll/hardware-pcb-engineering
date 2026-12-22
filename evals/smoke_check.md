# Smoke Check & Skill Validation Checklist

Run these quick checks after any edit to `hardware-pcb-engineering` to verify frontmatter, links, and all 5 helper scripts stay healthy:

1. **YAML Frontmatter & Links**:
   - Confirm `SKILL.md` starts with `---`, defines `name: hardware-pcb-engineering` and non-empty `description`.
   - Confirm every relative link (`./references/...`, `./scripts/...`, `./evals/...`) exists on disk.
2. **Placement Gate Smoke Test**:
   ```powershell
   python "<skill-dir>/scripts/check_placement.py" --gerber "<board-dir>/fab/<board>-Gerber.zip" --ignore-prefixes D --report-only
   ```
   Verify exit `0` (`--report-only`), JSON parses cleanly, `bulk_output_caps_skipped` separates bulk/output caps, and known long 2–4 pin nets / orphan passives are flagged (`--ignore-refs` / `--ignore-prefixes` filter mechanically frozen parts such as LEDs).
3. **Deterministic Calculator Smoke Test**:
   ```powershell
   python "<skill-dir>/scripts/pcbcalc.py" trace-width --current 2.5 --temp-rise 10 --oz 1
   python "<skill-dir>/scripts/pcbcalc.py" buck-inductor --vin 12 --vout 5 --iout 3 --fsw-khz 500
   python "<skill-dir>/scripts/pcbcalc.py" voltage-divider --vin 5 --rtop 10000 --rbot 10000
   python "<skill-dir>/scripts/pcbcalc.py" displacement-current --cap-pf 10 --dv-dt-v-per-ns 5
   python "<skill-dir>/scripts/pcbcalc.py" gate-decap --q-pulse-nc 50 --delta-v 0.2 --dc-bias-factor 0.65
   python "<skill-dir>/scripts/pcbcalc.py" loop-spike --l-loop-nh 5 --di-a 4.7 --dt-ns 5
   ```
   Verify all return exit `0` and valid JSON.
4. **CPL Geometry Audit Smoke Test**:
   ```powershell
   python "<skill-dir>/scripts/audit_cpl_geometry.py" --cpl "<board-dir>/fab/<board>-CPL-Assembly.csv" --gerber "<board-dir>/fab/<board>-Gerber.zip" --report-only
   ```
   Verify exit `0` (`--report-only`), SHA-256 provenance fields populated, and all board placements checked.
5. **Layer+Net Stub & Dead-Via Smoke Test**:
   ```powershell
   python "<skill-dir>/scripts/check_stubs_layer_net.py" --pcb "<board-dir>/pcb/<board>-PCB.epcb2" --gerber "<board-dir>/fab/<board>-Gerber.zip" --report-only
   ```
   Verify exit `0` (`--report-only`) and JSON parses cleanly with `dangling_stubs` and `dead_vias` lists.
6. **SI, Reference-Fill Coverage, 2-Layer Ground & Geometry Gate Smoke Test**:
   ```powershell
   python "<skill-dir>/scripts/check_si_structure.py" --pcb "<board-dir>/pcb/<board>-PCB.epcb2" --gerber "<board-dir>/fab/<board>-Gerber.zip" [--intent "<board-dir>/design_intent.json"] --report-only
   ```
   Verify exit `0` (`--report-only`), `completeness: "partial"`, `intent_source`, `detected_layers` (`2` or `4`), `coverage`, `reference_fill_coverage`, and all structural/45° geometry counts parse cleanly.
7. **Craftsmanship, Polarity & Schematic Readability Smoke Test**:
   ```powershell
   python "<skill-dir>/scripts/check_craftsmanship.py" --pcb "<board-dir>/pcb/<board>-PCB.epcb2" --sch-dir "<board-dir>/sch/<project>" --report-only
   ```
   Verify exit `0` (`--report-only`) and JSON parses cleanly with `reversed_leds`, `upside_down_designators`, `designator_overlaps`, `single_side_copper_pour`, and `wire_free_sheets`.
