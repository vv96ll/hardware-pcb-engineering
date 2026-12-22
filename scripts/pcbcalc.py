#!/usr/bin/env python3
"""Deterministic PCB electrical & impedance calculator (pure Python stdlib, MIT License).

Eliminates LLM mental math across 14 subcommands, emitting structured JSON.
"""
from __future__ import annotations

import argparse
import json
import math
import sys

RHO_CU = 1.724e-8  # Ohm*m at ~25 C
MIL_TO_MM = 0.0254


def cmd_trace_width(args: argparse.Namespace) -> dict:
    # IPC-2221: I = k * dT^0.44 * A^0.725 (A in mil^2, k=0.048 outer / 0.024 inner)
    k = 0.024 if args.internal else 0.048
    area_mil2 = (args.current / (k * (args.temp_rise ** 0.44))) ** (1.0 / 0.725)
    thick_mil = args.oz * 1.378  # 1 oz = 35 um = 1.378 mil
    width_mil = area_mil2 / thick_mil
    return {
        "calculator": "ipc2221_trace_width",
        "current_a": args.current,
        "temp_rise_c": args.temp_rise,
        "copper_oz": args.oz,
        "layer": "internal" if args.internal else "outer",
        "required_area_mil2": round(area_mil2, 2),
        "min_width_mil": round(width_mil, 2),
        "min_width_mm": round(width_mil * MIL_TO_MM, 4),
    }


def cmd_via_current(args: argparse.Namespace) -> dict:
    area_m2 = math.pi * (args.drill_mm * 1e-3) * (args.plating_um * 1e-6)
    area_mil2 = area_m2 / ((MIL_TO_MM * 1e-3) ** 2)
    r_ohm = RHO_CU * (args.board_mm * 1e-3) / max(area_m2, 1e-15)
    max_i = 0.048 * (args.temp_rise ** 0.44) * (area_mil2 ** 0.725)
    return {
        "calculator": "via_current",
        "drill_mm": args.drill_mm,
        "plating_um": args.plating_um,
        "board_mm": args.board_mm,
        "temp_rise_c": args.temp_rise,
        "resistance_mohm": round(r_ohm * 1e3, 3),
        "max_current_a": round(max_i, 3),
        "drop_at_1a_mv": round(r_ohm * 1e3, 3),
    }


def cmd_microstrip(args: argparse.Namespace) -> dict:
    # IPC-2141 single-ended microstrip approximation
    w, h, t, er = args.width_mil, args.height_mil, args.thickness_mil, args.er
    weff = w + (t / math.pi) * math.log(1.0 + (4.0 * math.e) / ((t / h) * (1.0 / math.tanh(math.sqrt(6.517 * w / h))) ** 2))
    z0 = (87.0 / math.sqrt(er + 1.41)) * math.log((5.98 * h) / (0.8 * weff + t))
    return {
        "calculator": "ipc2141_microstrip",
        "width_mil": w, "height_mil": h, "thickness_mil": t, "er": er,
        "z0_ohm": round(z0, 2),
    }


def cmd_stripline(args: argparse.Namespace) -> dict:
    # IPC-2141 symmetric stripline (b = total dielectric height between planes)
    w, b, t, er = args.width_mil, args.dielectric_mil, args.thickness_mil, args.er
    z0 = (60.0 / math.sqrt(er)) * math.log((1.9 * (2.0 * b + t)) / (0.8 * w + t))
    return {
        "calculator": "ipc2141_stripline",
        "width_mil": w, "total_dielectric_mil": b, "thickness_mil": t, "er": er,
        "z0_ohm": round(z0, 2),
    }


def cmd_diff_microstrip(args: argparse.Namespace) -> dict:
    single = cmd_microstrip(args)["z0_ohm"]
    zdiff = 2.0 * single * (1.0 - 0.48 * math.exp(-0.96 * (args.gap_mil / args.height_mil)))
    return {
        "calculator": "edge_coupled_diff_microstrip",
        "width_mil": args.width_mil, "gap_mil": args.gap_mil, "height_mil": args.height_mil, "er": args.er,
        "z0_single_ohm": single,
        "zdiff_ohm": round(zdiff, 2),
    }


def cmd_ldo(args: argparse.Namespace) -> dict:
    p_diss = (args.vin - args.vout) * args.iout
    tj = args.tamb + p_diss * args.rtheta_ja
    eff = (args.vout / args.vin) * 100.0 if args.vin > 0 else 0.0
    return {
        "calculator": "ldo_thermal",
        "vin_v": args.vin, "vout_v": args.vout, "iout_a": args.iout,
        "power_dissipated_w": round(p_diss, 4),
        "junction_temp_c": round(tj, 1),
        "efficiency_pct": round(eff, 1),
    }


def cmd_battery_life(args: argparse.Namespace) -> dict:
    duty = args.active_pct / 100.0
    i_avg_ma = args.active_ma * duty + args.sleep_ma * (1.0 - duty)
    eff_cap = args.capacity_mah * (args.derating_pct / 100.0)
    hours = eff_cap / max(i_avg_ma, 1e-9)
    return {
        "calculator": "battery_life",
        "avg_current_ma": round(i_avg_ma, 4),
        "effective_capacity_mah": round(eff_cap, 2),
        "runtime_hours": round(hours, 2),
        "runtime_days": round(hours / 24.0, 2),
    }


def cmd_buck_inductor(args: argparse.Namespace) -> dict:
    fsw_hz = args.fsw_khz * 1e3
    duty = args.vout / args.vin
    delta_i = args.iout * args.ripple_ratio
    l_h = (args.vout * (1.0 - duty)) / (fsw_hz * max(delta_i, 1e-9))
    i_peak = args.iout + delta_i / 2.0
    i_rms = math.sqrt(args.iout ** 2 + (delta_i ** 2) / 12.0)
    return {
        "calculator": "buck_inductor",
        "duty_cycle": round(duty, 4),
        "delta_i_a": round(delta_i, 3),
        "inductance_uh": round(l_h * 1e6, 2),
        "i_peak_a": round(i_peak, 3),
        "i_rms_a": round(i_rms, 3),
    }


def cmd_rc_filter(args: argparse.Namespace) -> dict:
    c_f = args.cap_uf * 1e-6
    tau = args.r_ohm * c_f
    fc = 1.0 / (2.0 * math.pi * max(tau, 1e-18))
    return {
        "calculator": "rc_lowpass",
        "r_ohm": args.r_ohm, "cap_uf": args.cap_uf,
        "tau_ms": round(tau * 1e3, 4),
        "cutoff_hz": round(fc, 2),
    }


def cmd_voltage_divider(args: argparse.Namespace) -> dict:
    if args.target_vout is not None:
        # Solve Rtop given Vfb/Vin = Rbot / (Rtop + Rbot) -> Rtop = Rbot * (Vin / Vout - 1)
        rtop = args.rbot * (args.vin / args.target_vout - 1.0)
        vout = args.target_vout
    else:
        rtop = args.rtop
        vout = args.vin * (args.rbot / (rtop + args.rbot))
    i_div_ma = (args.vin / (rtop + args.rbot)) * 1e3
    return {
        "calculator": "voltage_divider",
        "vin_v": args.vin, "rtop_ohm": round(rtop, 2), "rbot_ohm": args.rbot,
        "vout_v": round(vout, 4),
        "divider_current_ma": round(i_div_ma, 4),
        "power_mw": round(args.vin * i_div_ma, 4),
    }


def cmd_power_budget(args: argparse.Namespace) -> dict:
    rails = []
    tot_mw = 0.0
    for item in args.rails.split(","):
        item = item.strip()
        if not item:
            continue
        name, v_s, i_s = item.split(":")
        v_val, i_ma = float(v_s), float(i_s)
        pw = v_val * i_ma
        tot_mw += pw
        rails.append({"rail": name, "voltage_v": v_val, "current_ma": i_ma, "power_mw": round(pw, 2)})
    return {
        "calculator": "power_budget",
        "rails": rails,
        "total_power_mw": round(tot_mw, 2),
        "total_power_w": round(tot_mw / 1000.0, 4),
    }


def cmd_displacement_current(args: argparse.Namespace) -> dict:
    # i_cm = C * dv/dt
    i_cm_a = (args.cap_pf * 1e-12) * (args.dv_dt_v_per_ns * 1e9)
    return {
        "calculator": "cm_displacement_current",
        "cap_pf": args.cap_pf,
        "dv_dt_v_per_ns": args.dv_dt_v_per_ns,
        "i_cm_ma": round(i_cm_a * 1e3, 3),
        "i_cm_a": round(i_cm_a, 6),
    }


def cmd_gate_decap(args: argparse.Namespace) -> dict:
    # C_eff >= Q_pulse / deltaV, derated by DC-bias factor
    c_eff_nf = args.q_pulse_nc / max(args.delta_v, 1e-6)
    factor = max(args.dc_bias_factor, 0.05)
    c_nom_nf = c_eff_nf / factor
    return {
        "calculator": "gate_driver_decoupling",
        "q_pulse_nc": args.q_pulse_nc,
        "delta_v_v": args.delta_v,
        "dc_bias_factor": args.dc_bias_factor,
        "min_c_eff_nf": round(c_eff_nf, 2),
        "min_c_eff_uf": round(c_eff_nf * 1e-3, 4),
        "recommended_c_nom_uf": round(c_nom_nf * 1e-3, 4),
    }


def cmd_loop_spike(args: argparse.Namespace) -> dict:
    # V_spike = L_loop * (di / dt), E = 0.5 * L * I^2
    di_dt = args.di_a / max(args.dt_ns, 1e-6)
    v_spike = args.l_loop_nh * di_dt
    energy_uj = 0.5 * (args.l_loop_nh * 1e-9) * (args.di_a ** 2) * 1e6
    return {
        "calculator": "commutation_loop_spike",
        "l_loop_nh": args.l_loop_nh,
        "di_a": args.di_a,
        "dt_ns": args.dt_ns,
        "di_dt_a_per_ns": round(di_dt, 4),
        "v_spike_v": round(v_spike, 3),
        "stored_energy_uj": round(energy_uj, 4),
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("trace-width")
    p.add_argument("--current", type=float, required=True)
    p.add_argument("--temp-rise", type=float, default=10.0)
    p.add_argument("--oz", type=float, default=1.0)
    p.add_argument("--internal", action="store_true")
    p.set_defaults(fn=cmd_trace_width)

    p = sub.add_parser("via-current")
    p.add_argument("--drill-mm", type=float, required=True)
    p.add_argument("--plating-um", type=float, default=20.0)
    p.add_argument("--board-mm", type=float, default=1.6)
    p.add_argument("--temp-rise", type=float, default=10.0)
    p.set_defaults(fn=cmd_via_current)

    p = sub.add_parser("microstrip")
    p.add_argument("--width-mil", type=float, required=True)
    p.add_argument("--height-mil", type=float, required=True)
    p.add_argument("--thickness-mil", type=float, default=1.378)
    p.add_argument("--er", type=float, default=4.2)
    p.set_defaults(fn=cmd_microstrip)

    p = sub.add_parser("stripline")
    p.add_argument("--width-mil", type=float, required=True)
    p.add_argument("--dielectric-mil", type=float, required=True)
    p.add_argument("--thickness-mil", type=float, default=0.689)
    p.add_argument("--er", type=float, default=4.2)
    p.set_defaults(fn=cmd_stripline)

    p = sub.add_parser("diff-microstrip")
    p.add_argument("--width-mil", type=float, required=True)
    p.add_argument("--gap-mil", type=float, required=True)
    p.add_argument("--height-mil", type=float, required=True)
    p.add_argument("--thickness-mil", type=float, default=1.378)
    p.add_argument("--er", type=float, default=4.2)
    p.set_defaults(fn=cmd_diff_microstrip)

    p = sub.add_parser("ldo")
    p.add_argument("--vin", type=float, required=True)
    p.add_argument("--vout", type=float, required=True)
    p.add_argument("--iout", type=float, required=True)
    p.add_argument("--rtheta-ja", type=float, default=60.0)
    p.add_argument("--tamb", type=float, default=25.0)
    p.set_defaults(fn=cmd_ldo)

    p = sub.add_parser("battery-life")
    p.add_argument("--capacity-mah", type=float, required=True)
    p.add_argument("--active-ma", type=float, required=True)
    p.add_argument("--sleep-ma", type=float, default=0.05)
    p.add_argument("--active-pct", type=float, default=5.0)
    p.add_argument("--derating-pct", type=float, default=85.0)
    p.set_defaults(fn=cmd_battery_life)

    p = sub.add_parser("buck-inductor")
    p.add_argument("--vin", type=float, required=True)
    p.add_argument("--vout", type=float, required=True)
    p.add_argument("--iout", type=float, required=True)
    p.add_argument("--fsw-khz", type=float, default=500.0)
    p.add_argument("--ripple-ratio", type=float, default=0.3)
    p.set_defaults(fn=cmd_buck_inductor)

    p = sub.add_parser("rc-filter")
    p.add_argument("--r-ohm", type=float, required=True)
    p.add_argument("--cap-uf", type=float, required=True)
    p.set_defaults(fn=cmd_rc_filter)

    p = sub.add_parser("voltage-divider")
    p.add_argument("--vin", type=float, required=True)
    p.add_argument("--rtop", type=float, default=10000.0)
    p.add_argument("--rbot", type=float, required=True)
    p.add_argument("--target-vout", type=float, default=None)
    p.set_defaults(fn=cmd_voltage_divider)

    p = sub.add_parser("power-budget")
    p.add_argument("--rails", type=str, required=True, help='Comma-separated "name:V:I_mA" entries')
    p.set_defaults(fn=cmd_power_budget)

    p = sub.add_parser("displacement-current")
    p.add_argument("--cap-pf", type=float, required=True)
    p.add_argument("--dv-dt-v-per-ns", type=float, required=True)
    p.set_defaults(fn=cmd_displacement_current)

    p = sub.add_parser("gate-decap")
    p.add_argument("--q-pulse-nc", type=float, required=True)
    p.add_argument("--delta-v", type=float, default=0.2)
    p.add_argument("--dc-bias-factor", type=float, default=0.65)
    p.set_defaults(fn=cmd_gate_decap)

    p = sub.add_parser("loop-spike")
    p.add_argument("--l-loop-nh", type=float, required=True)
    p.add_argument("--di-a", type=float, required=True)
    p.add_argument("--dt-ns", type=float, required=True)
    p.set_defaults(fn=cmd_loop_spike)

    return ap


def main() -> int:
    args = build_parser().parse_args()
    print(json.dumps(args.fn(args), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
