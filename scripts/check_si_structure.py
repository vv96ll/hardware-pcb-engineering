#!/usr/bin/env python3
"""SI, 2-layer return-path, reference-fill coverage, and 45-degree geometry gate for JLCEDA Pro .epcb2.

Pure Python stdlib, MIT License.
Checks:
1. Fake-symmetric diff-pair short L2 hops (< 2.0 mm L2 on one side of a via-ed pair).
2. Diff-pair skew (> 5.0 mm) & split-path separation (> 4.0 mm, e.g. split around cutouts).
3. Multi-pad connector Y-stub length (> 2.0 mm before joining same-net pads on one ref).
4. High-speed L2 segments crossing L16 split-plane boundaries (4+ layer boards).
5. 2-layer reference-plane integrity: critical L1 signals crossing non-GND L2 slot traces.
6. Reference-fill polygon projection coverage (POURED outer rings minus holes; partial completeness).
7. Same-layer fast/switching vs sensitive track separation & critical-net board-edge/cutout clearance.
8. Via-wall / inner-plane anti-pad merging (via center-to-center < 0.90 mm).
9. Parallel bus (FSMC*) max length, detour ratio, and skew.
10. Crystal body keepout violations (unrelated signal/power traces under crystal body).
11. 45-degree routing geometry discipline (micro-segments, oblique segments, acute bends, stair-step 90s).
12. Explicit design intent (--intent) and non-hiding revision-bound exceptions (--exceptions).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any
from zipfile import ZipFile

MIL_TO_MM = 0.0254
POURED_UNIT_TO_MM = 0.254  # JLCEDA Pro POURED.pourFill stores coordinates in 10 mil (0.254 mm) units
HS_PREFIXES = ("USB", "FSMC_", "CLK", "OSC", "HUB_DP", "HUB_DM", "HUB_X")
CRIT_L1_PREFIXES = ("USB", "OSC", "XTAL", "CLK", "PZT_ADC", "PZT_IN", "ADC", "AIN")
FAST_HINTS = ("USB", "CLK", "OSC", "XTAL", "FSMC_", "HUB_DP", "HUB_DM", "HUB_X")
SWITCHING_HINTS = ("_SW", "SW_", "BUCK_SW", "PH_")
SENSITIVE_HINTS = ("_FB", "VOUT_SENSE", "PZT_ADC", "PZT_IN", "ADC", "AIN", "_SENSE", "_CS")
GND_NETS = {"GND", "PGND", "AGND", "DGND", "VSS"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def pt_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1):
            inside = not inside
    return inside


def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def seg_intersect(ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float) -> bool:
    if max(ax, bx) < min(cx, dx) or max(cx, dx) < min(ax, bx) or max(ay, by) < min(cy, dy) or max(cy, dy) < min(ay, by):
        return False

    def ccw(p1x: float, p1y: float, p2x: float, p2y: float, p3x: float, p3y: float) -> float:
        return (p3y - p1y) * (p2x - p1x) - (p2y - p1y) * (p3x - p1x)

    d1 = ccw(ax, ay, cx, cy, dx, dy)
    d2 = ccw(bx, by, cx, cy, dx, dy)
    d3 = ccw(cx, cy, ax, ay, bx, by)
    d4 = ccw(dx, dy, ax, ay, bx, by)
    return ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0))


def seg_seg_dist(ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float) -> float:
    if seg_intersect(ax, ay, bx, by, cx, cy, dx, dy):
        return 0.0
    return min(
        pt_seg_dist(ax, ay, cx, cy, dx, dy),
        pt_seg_dist(bx, by, cx, cy, dx, dy),
        pt_seg_dist(cx, cy, ax, ay, bx, by),
        pt_seg_dist(dx, dy, ax, ay, bx, by),
    )


def seg_intersects_box(x1: float, y1: float, x2: float, y2: float, bx0: float, by0: float, bx1: float, by1: float) -> bool:
    if max(x1, x2) < bx0 or min(x1, x2) > bx1 or max(y1, y2) < by0 or min(y1, y2) > by1:
        return False
    for k in range(11):
        t = k / 10.0
        px = x1 + t * (x2 - x1)
        py = y1 + t * (y2 - y1)
        if bx0 <= px <= bx1 and by0 <= py <= by1:
            return True
    return False


def sample_arc_points(x0: float, y0: float, sweep_deg: float, x1: float, y1: float) -> list[tuple[float, float]]:
    if abs(sweep_deg) < 1e-3 or abs(sweep_deg) >= 359.9:
        return [(x1, y1)]
    dx, dy = x1 - x0, y1 - y0
    chord = math.hypot(dx, dy)
    if chord < 1e-9:
        return [(x1, y1)]
    rad = math.radians(sweep_deg)
    sin_half = math.sin(rad / 2.0)
    if abs(sin_half) < 1e-9:
        return [(x1, y1)]
    r = abs(chord / (2.0 * sin_half))
    half_chord = chord / 2.0
    h = math.sqrt(max(0.0, r * r - half_chord * half_chord))
    mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    nx, ny = -dy / chord, dx / chord
    # Positive sweep_deg is CCW in EasyEDA Y-up coords; center flips when |sweep| > 180
    sign = 1.0 if ((sweep_deg > 0) == (abs(sweep_deg) <= 180.0)) else -1.0
    cx, cy = mx + sign * h * nx, my + sign * h * ny
    a0 = math.atan2(y0 - cy, x0 - cx)
    steps = max(4, min(24, int(math.ceil(abs(sweep_deg) / 15.0))))
    pts: list[tuple[float, float]] = []
    for k in range(1, steps + 1):
        a = a0 + rad * (k / steps)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def parse_easyeda_ring(tokens: list[Any], scale_mm: float) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    i = 0
    mode = "L"
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if isinstance(tok, str):
            mode = tok.upper()
            i += 1
            if mode == "ARC" and i + 2 < n:
                sweep = float(tokens[i])
                ex = float(tokens[i + 1]) * scale_mm
                ey = float(tokens[i + 2]) * scale_mm
                if pts:
                    pts.extend(sample_arc_points(pts[-1][0], pts[-1][1], sweep, ex, ey))
                else:
                    pts.append((ex, ey))
                i += 3
            continue
        if isinstance(tok, (int, float)) and i + 1 < n and isinstance(tokens[i + 1], (int, float)):
            pts.append((float(tok) * scale_mm, float(tokens[i + 1]) * scale_mm))
            i += 2
        else:
            i += 1
    return pts


def parse_poured_rings(state: dict[Any, Any], pour_meta: dict[str, tuple[int, str]], ref_layer: int, ref_net: str) -> list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]]:
    """Return list of (bbox, poly_mm) rings for saved POURED copper matching (ref_layer, ref_net)."""
    rings: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]] = []
    target_net_u = ref_net.upper()
    for (t, eid), b in state.items():
        if t != "POURED" or not isinstance(b, dict):
            continue
        pid = ""
        if isinstance(eid, str) and eid.startswith("["):
            try:
                parts = json.loads(eid)
                if len(parts) >= 2:
                    pid = str(parts[1])
            except Exception:
                pid = ""
        elif isinstance(eid, (list, tuple)) and len(eid) >= 2:
            pid = str(eid[1])
        meta = pour_meta.get(pid)
        if not meta:
            continue
        lay, net = meta
        if lay != ref_layer or net.upper() != target_net_u:
            continue
        pf = b.get("pourFill")
        if not isinstance(pf, list):
            continue
        for item in pf:
            if not isinstance(item, dict) or not item.get("fill"):
                continue
            subpaths = item.get("path") or []
            for sp in subpaths:
                if not isinstance(sp, list) or len(sp) < 4:
                    continue
                poly = parse_easyeda_ring(sp, POURED_UNIT_TO_MM)
                if len(poly) >= 3:
                    xs = [p[0] for p in poly]
                    ys = [p[1] for p in poly]
                    rings.append(((min(xs), min(ys), max(xs), max(ys)), poly))
    return rings


def pt_in_poured_copper(x: float, y: float, rings: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]]) -> bool:
    # Even-odd parity across outer boundary and interior hole rings
    hits = 0
    for (x0, y0, x1, y1), poly in rings:
        if x0 <= x <= x1 and y0 <= y <= y1 and pt_in_poly(x, y, poly):
            hits += 1
    return (hits % 2) == 1


def parse_epcb2(pcb_path: Path) -> tuple[dict[Any, Any], dict[str, dict[Any, Any]]]:
    dec = json.JSONDecoder()
    pcb_state: dict[Any, Any] = {}
    fps: dict[str, dict[Any, Any]] = {}
    cur_doc: dict[str, Any] | None = None
    with pcb_path.open(encoding="utf-8-sig", errors="ignore") as f:
        for raw in f:
            if "||" not in raw:
                continue
            i = raw.find("||")
            h = json.loads(raw[:i])
            rest = raw[i + 2 :].strip()
            t = h.get("type")
            if t == "DOCHEAD":
                hb, _ = dec.raw_decode(rest)
                cur_doc = {"head": hb, "state": {}}
                if hb.get("docType") == "PCB":
                    pcb_state = cur_doc["state"]
                elif hb.get("docType") == "FOOTPRINT":
                    fps[str(hb.get("uuid") or "")] = cur_doc["state"]
                continue
            if cur_doc is None:
                continue
            key = (t, h.get("id"))
            if not rest or rest == "|":
                cur_doc["state"].pop(key, None)
            else:
                cur_doc["state"][key] = dec.raw_decode(rest)[0]
    return pcb_state, fps


def load_pads(state: dict[Any, Any], gerber_zip: Path | None) -> dict[str, list[tuple[str, float, float]]]:
    if not gerber_zip:
        return {}
    comp_desig: dict[str, str] = {}
    pad_nets: dict[tuple[str, str], str] = {}
    for (t, eid), b in state.items():
        if not isinstance(b, dict):
            continue
        if t == "ATTR" and b.get("key") == "Designator":
            comp_desig[str(b.get("parentId") or "")] = str(b.get("value") or "")
        elif t == "PAD_NET" and isinstance(eid, str) and eid.startswith("["):
            parts = json.loads(eid)
            if len(parts) >= 3 and b.get("padNet"):
                pad_nets[(str(parts[1]), str(parts[2]))] = str(b["padNet"])
    pin_net = {f"{comp_desig[cid]}_{pnum}": net for (cid, pnum), net in pad_nets.items() if cid in comp_desig}
    with ZipFile(gerber_zip) as zf:
        fp_name = [n for n in zf.namelist() if n.endswith("FlyingProbeTesting.json")][0]
        fp = json.loads(zf.read(fp_name).decode("utf-8"))
    flds = fp["pins"]["fields"]
    i_pn, i_net, i_x, i_y = flds.index("PIN_NAME"), flds.index("NET_NAME"), flds.index("PIN_X"), flds.index("PIN_Y")
    out: dict[str, list[tuple[str, float, float]]] = defaultdict(list)
    for row in fp["pins"]["rows"]:
        pn = str(row[i_pn] or "")
        net = pin_net.get(pn) or str(row[i_net] or "")
        if net:
            out[net].append((pn, float(row[i_x]) * MIL_TO_MM, float(row[i_y]) * MIL_TO_MM))
    return out


def find_diff_pairs(all_nets: set[str], explicit_pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for p, n in explicit_pairs:
        if p in all_nets and n in all_nets and (p, n) not in seen:
            seen.add((p, n))
            pairs.append((p, n))
    suffix_pairs = (("_DP", "_DM"), ("_DP", "_DN"), ("_P", "_N"))
    for net in sorted(all_nets):
        for sp, sn in suffix_pairs:
            if net.endswith(sp):
                mate = net[: -len(sp)] + sn
                if mate in all_nets and (net, mate) not in seen and (mate, net) not in seen:
                    seen.add((net, mate))
                    pairs.append((net, mate))
    return pairs


def extract_outline_segments(state: dict[Any, Any]) -> list[tuple[float, float, float, float]]:
    segs: list[tuple[float, float, float, float]] = []
    for (t, _), b in state.items():
        if not isinstance(b, dict) or int(b.get("layerId", -1)) != 11:
            continue
        if t == "LINE":
            segs.append((
                float(b["startX"]) * MIL_TO_MM, float(b["startY"]) * MIL_TO_MM,
                float(b["endX"]) * MIL_TO_MM, float(b["endY"]) * MIL_TO_MM,
            ))
        elif t == "POLY":
            path = b.get("path") or []
            if not isinstance(path, list) or len(path) < 4:
                continue
            pts = parse_easyeda_ring(path, MIL_TO_MM)
            for k in range(len(pts) - 1):
                segs.append((pts[k][0], pts[k][1], pts[k + 1][0], pts[k + 1][1]))
            if len(pts) >= 3 and math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]) > 0.05:
                segs.append((pts[-1][0], pts[-1][1], pts[0][0], pts[0][1]))
    return segs


def evaluate_exceptions(
    raw_exc: list[dict[str, Any]],
    pcb_sha256: str,
) -> tuple[list[dict[str, Any]], set[tuple[str, str]]]:
    annotated: list[dict[str, Any]] = []
    active_keys: set[tuple[str, str]] = set()
    for exc in raw_exc:
        if not isinstance(exc, dict):
            continue
        chk = str(exc.get("check") or "").strip()
        tgt = str(exc.get("target") or "").strip()
        reason = str(exc.get("reason") or "").strip()
        bound_sha = str(exc.get("pcb_sha256") or "").strip().lower()
        if not chk or not tgt or not reason:
            annotated.append({"check": chk, "target": tgt, "reason": reason, "status": "invalid_incomplete"})
            continue
        if bound_sha and bound_sha != pcb_sha256.lower():
            annotated.append({
                "check": chk, "target": tgt, "reason": reason,
                "expected_pcb_sha256": bound_sha, "current_pcb_sha256": pcb_sha256,
                "status": "stale_invalidated",
            })
            continue
        status = "active_hash_bound" if bound_sha else "active_unhashed"
        annotated.append({"check": chk, "target": tgt, "reason": reason, "status": status})
        active_keys.add((chk, tgt))
    return annotated, active_keys


def analyze_si_structure(
    pcb_path: Path,
    gerber_zip: Path | None = None,
    via_wall_mm: float = 0.90,
    bus_max_mm: float = 45.0,
    bus_detour_max: float = 2.0,
    bus_skew_max_mm: float = 20.0,
    y_stub_max_mm: float = 2.0,
    diff_skew_max_mm: float = 5.0,
    diff_max_sep_mm: float = 4.0,
    l2_net_max_mm: float = 15.0,
    check_2layer_gnd: bool = False,
    intent: dict[str, Any] | None = None,
    extra_exceptions: list[dict[str, Any]] | None = None,
    ref_cov_min_pct: float = 85.0,
    sep_min_mm: float = 0.50,
    edge_min_mm: float = 0.40,
    allow_excepted: bool = False,
) -> dict[str, Any]:
    pcb_sha = sha256_file(pcb_path)
    state, fps = parse_epcb2(pcb_path)
    pads_by_net = load_pads(state, gerber_zip)
    outline_segs = extract_outline_segments(state)

    lines_by_net: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
    vias: list[tuple[str, str, float, float]] = []
    vias_by_net: dict[str, list[tuple[float, float]]] = defaultdict(list)
    l16_polys: list[tuple[str, list[tuple[float, float]]]] = []
    pour_meta: dict[str, tuple[int, str]] = {}
    has_l2_gnd_pour = False
    inner_copper_used = False

    comp_desig: dict[str, str] = {}
    comp_fp: dict[str, str] = {}
    pad_nets: dict[tuple[str, str], str] = {}

    for (t, eid), b in state.items():
        if not isinstance(b, dict):
            continue
        if t == "LAYER":
            if int(b.get("layerId", 0)) in (15, 16) and b.get("use"):
                inner_copper_used = True
        elif t == "ATTR":
            pid = str(b.get("parentId") or "")
            k = b.get("key")
            if k == "Designator":
                comp_desig[pid] = str(b.get("value") or "")
            elif k == "Footprint":
                comp_fp[pid] = str(b.get("value") or "")
        elif t == "PAD_NET" and isinstance(eid, str) and eid.startswith("["):
            parts = json.loads(eid)
            if len(parts) >= 3 and b.get("padNet"):
                pad_nets[(str(parts[1]), str(parts[2]))] = str(b["padNet"])
        elif t == "LINE":
            lay = int(b.get("layerId", 0))
            if lay in (15, 16):
                inner_copper_used = True
            net = str(b.get("netName") or "")
            if net and lay in (1, 2, 15, 16):
                lines_by_net[net].append((
                    lay,
                    float(b["startX"]) * MIL_TO_MM, float(b["startY"]) * MIL_TO_MM,
                    float(b["endX"]) * MIL_TO_MM, float(b["endY"]) * MIL_TO_MM,
                    float(b.get("width", 6.0)),
                ))
        elif t == "VIA":
            net = str(b.get("netName") or "")
            vx = float(b.get("centerX") if b.get("centerX") is not None else b.get("x", 0.0)) * MIL_TO_MM
            vy = float(b.get("centerY") if b.get("centerY") is not None else b.get("y", 0.0)) * MIL_TO_MM
            vias.append((str(eid), net, vx, vy))
            if net:
                vias_by_net[net].append((vx, vy))
        elif t == "POUR":
            lay = int(b.get("layerId", 0))
            net = str(b.get("netName") or "")
            pour_meta[str(eid)] = (lay, net)
            if lay == 2 and net.upper() in GND_NETS:
                has_l2_gnd_pour = True
            if lay in (15, 16):
                inner_copper_used = True
            if lay == 16:
                for sub in (b.get("path") or []):
                    if isinstance(sub, list):
                        nums = [float(v) * MIL_TO_MM for v in sub if isinstance(v, (int, float))]
                        if len(nums) >= 6:
                            l16_polys.append((net, list(zip(nums[0::2], nums[1::2]))))
                        break

    detected_layers = 4 if (inner_copper_used or l16_polys) else 2
    run_2layer_gnd = check_2layer_gnd or (detected_layers == 2 and has_l2_gnd_pour)

    # Intent resolution (explicit JSON beats heuristic prefix guessing)
    intent_obj = intent or {}
    intent_source = "explicit" if intent else "heuristic_fallback"
    budgets = intent_obj.get("budgets") or {}
    sep_limit_mm = float(budgets.get("separation_mm", sep_min_mm))
    edge_limit_mm = float(budgets.get("edge_mm", edge_min_mm))
    ref_cov_limit = float(budgets.get("ref_coverage_min_pct", ref_cov_min_pct))
    ref_layer = int(intent_obj.get("reference_layer", 2 if detected_layers == 2 else 15))
    ref_net = str(intent_obj.get("reference_net", "GND"))

    explicit_diff = [
        (str(pair[0]), str(pair[1]))
        for pair in (intent_obj.get("diff_pairs") or [])
        if isinstance(pair, (list, tuple)) and len(pair) == 2
    ]
    all_nets = set(lines_by_net.keys())
    dp_pairs = find_diff_pairs(all_nets, explicit_diff)
    diff_nets = {n for p in dp_pairs for n in p}

    if intent:
        fast_nets = {n for n in (intent_obj.get("fast") or []) if n in all_nets} | diff_nets
        switching_nets = {n for n in (intent_obj.get("switching") or []) if n in all_nets}
        sensitive_nets = {n for n in (intent_obj.get("sensitive") or []) if n in all_nets}
        critical_nets = fast_nets | switching_nets | sensitive_nets
    else:
        fast_nets = {n for n in all_nets if n in diff_nets or any(n.upper().startswith(p) for p in FAST_HINTS)}
        switching_nets = {n for n in all_nets if any(h in n.upper() for h in SWITCHING_HINTS) and n.upper() not in GND_NETS}
        sensitive_nets = {n for n in all_nets if any(h in n.upper() for h in SENSITIVE_HINTS) and n.upper() not in GND_NETS}
        critical_nets = {n for n in all_nets if n in diff_nets or any(n.upper().startswith(p) for p in CRIT_L1_PREFIXES)} | fast_nets | sensitive_nets

    combined_exc = list(intent_obj.get("exceptions") or []) + list(extra_exceptions or [])
    annotated_exceptions, active_exc_keys = evaluate_exceptions(combined_exc, pcb_sha)

    coverage_checked: list[str] = []
    coverage_not_verified: list[dict[str, str]] = []
    coverage_not_applicable: list[str] = []

    def l16_net_at(x: float, y: float) -> str:
        hits = [name for name, poly in l16_polys if pt_in_poly(x, y, poly)]
        if not hits:
            return "NONE"
        non_3v3 = [h for h in hits if h != "3V3"]
        return non_3v3[0] if non_3v3 else "3V3"

    # 1. Fake-symmetric diff-pair short L2 hops & 2. Diff-pair skew / split separation
    fake_sym_hops: list[dict[str, Any]] = []
    diff_pair_skew_or_split: list[dict[str, Any]] = []
    for dp, dn in dp_pairs:
        for net in (dp, dn):
            l2_len = sum(math.hypot(x2 - x1, y2 - y1) for lay, x1, y1, x2, y2, _ in lines_by_net[net] if lay == 2)
            vcnt = len(vias_by_net.get(net, []))
            if vcnt >= 2 and 0.0 < l2_len < 2.0:
                fake_sym_hops.append({"net": net, "vias": vcnt, "l2_mm": round(l2_len, 3)})
        len_p = sum(math.hypot(x2 - x1, y2 - y1) for _, x1, y1, x2, y2, _ in lines_by_net[dp])
        len_n = sum(math.hypot(x2 - x1, y2 - y1) for _, x1, y1, x2, y2, _ in lines_by_net[dn])
        skew = abs(len_p - len_n)
        max_sep = 0.0
        if min(len_p, len_n) >= 10.0:
            dn_segs = lines_by_net[dn]
            pad_pts = [(px, py) for _, px, py in (pads_by_net.get(dp, []) + pads_by_net.get(dn, []))]
            seps: list[float] = []
            for _, x1, y1, x2, y2, _ in lines_by_net[dp]:
                seg_l = math.hypot(x2 - x1, y2 - y1)
                steps = max(1, int(seg_l / 2.0))
                for s in range(steps):
                    t = (s + 0.5) / steps
                    mx, my = x1 + t * (x2 - x1), y1 + t * (y2 - y1)
                    if pad_pts and min(math.hypot(mx - px, my - py) for px, py in pad_pts) < 1.0:
                        continue
                    seps.append(min(pt_seg_dist(mx, my, ax, ay, bx, by) for _, ax, ay, bx, by, _ in dn_segs))
            if seps:
                seps.sort()
                max_sep = seps[int(0.90 * (len(seps) - 1))]
        if skew > diff_skew_max_mm or max_sep > diff_max_sep_mm:
            diff_pair_skew_or_split.append({
                "pair": [dp, dn], "len_p_mm": round(len_p, 2), "len_n_mm": round(len_n, 2),
                "skew_mm": round(skew, 2), "p90_separation_mm": round(max_sep, 2),
            })
    if dp_pairs:
        coverage_checked.append("diff_pair_hops_skew_split")
    else:
        coverage_not_applicable.append("diff_pair_hops_skew_split")

    # 3. Multi-pad connector Y-stub check
    y_stubs: list[dict[str, Any]] = []
    if pads_by_net:
        coverage_checked.append("connector_y_stubs")
        for net, plist in sorted(pads_by_net.items()):
            if not any(net.upper().startswith(p) for p in HS_PREFIXES):
                continue
            by_comp: dict[str, list[tuple[str, float, float]]] = defaultdict(list)
            for pn, px, py in plist:
                if "_" in pn:
                    by_comp[pn.rsplit("_", 1)[0]].append((pn, px, py))
            for ref, rpads in by_comp.items():
                if len(rpads) == 2:
                    (_, x1, y1), (_, x2, y2) = rpads[0], rpads[1]
                    direct = math.hypot(x2 - x1, y2 - y1)
                    segs = lines_by_net.get(net, [])
                    near_segs = [
                        s for s in segs
                        if min(math.hypot(s[1]-x1, s[2]-y1), math.hypot(s[3]-x1, s[4]-y1)) < 1.5
                        or min(math.hypot(s[1]-x2, s[2]-y2), math.hypot(s[3]-x2, s[4]-y2)) < 1.5
                    ]
                    direct_bridge = any(
                        (math.hypot(s[1]-x1, s[2]-y1) < 0.3 and math.hypot(s[3]-x2, s[4]-y2) < 0.3)
                        or (math.hypot(s[3]-x1, s[4]-y1) < 0.3 and math.hypot(s[1]-x2, s[2]-y2) < 0.3)
                        for s in near_segs
                    )
                    if not direct_bridge and direct > 0.4:
                        pts = [(s[1], s[2]) for s in segs] + [(s[3], s[4]) for s in segs]
                        deg: dict[tuple[float, float], int] = defaultdict(int)
                        for px, py in pts:
                            deg[(round(px, 2), round(py, 2))] += 1
                        t_nodes = [pt for pt, c in deg.items() if c >= 3]
                        if t_nodes:
                            j1 = min(t_nodes, key=lambda t: math.hypot(t[0]-x1, t[1]-y1))
                            j2 = min(t_nodes, key=lambda t: math.hypot(t[0]-x2, t[1]-y2))
                            b1, b2 = math.hypot(j1[0]-x1, j1[1]-y1), math.hypot(j2[0]-x2, j2[1]-y2)
                            if max(b1, b2) > y_stub_max_mm:
                                y_stubs.append({"net": net, "ref": ref, "branch_max_mm": round(max(b1, b2), 2), "limit_mm": y_stub_max_mm})
    else:
        coverage_not_verified.append({"check": "connector_y_stubs", "reason": "no_gerber_flyingprobe_pads"})

    # 4. L2 high-speed segments crossing L16 split planes (4-layer)
    l2_split_crossings: list[dict[str, Any]] = []
    if l16_polys:
        coverage_checked.append("l2_split_plane_crossings")
        for net, segs in sorted(lines_by_net.items()):
            if not (net in critical_nets or any(net.upper().startswith(p) for p in HS_PREFIXES)):
                continue
            crossed = set()
            l2_mm = 0.0
            for lay, x1, y1, x2, y2, _ in segs:
                if lay != 2:
                    continue
                l2_mm += math.hypot(x2 - x1, y2 - y1)
                for k in range(11):
                    crossed.add(l16_net_at(x1 + (x2 - x1) * k / 10.0, y1 + (y2 - y1) * k / 10.0))
            if len(crossed) > 1:
                l2_split_crossings.append({"net": net, "l2_mm": round(l2_mm, 2), "l16_planes": sorted(crossed)})
    else:
        coverage_not_applicable.append("l2_split_plane_crossings")

    # 5. 2-layer L2 GND slot crossings & excessive L2 routing
    l2_gnd_slot_crossings: list[dict[str, Any]] = []
    l2_excessive_routing: list[dict[str, Any]] = []
    if run_2layer_gnd:
        coverage_checked.append("l2_gnd_slot_crossings")
        non_gnd_l2_segs: list[tuple[str, float, float, float, float]] = []
        for net, segs in sorted(lines_by_net.items()):
            if net.upper() in GND_NETS:
                continue
            l2_len = 0.0
            for lay, x1, y1, x2, y2, _ in segs:
                if lay == 2:
                    l2_len += math.hypot(x2 - x1, y2 - y1)
                    non_gnd_l2_segs.append((net, x1, y1, x2, y2))
            if l2_len > l2_net_max_mm:
                l2_excessive_routing.append({"net": net, "l2_mm": round(l2_len, 2), "limit_mm": l2_net_max_mm})
        for net in sorted(critical_nets):
            if net.upper() in GND_NETS:
                continue
            crosses: dict[str, int] = defaultdict(int)
            for lay, x1, y1, x2, y2, _ in lines_by_net.get(net, []):
                if lay != 1:
                    continue
                for l2_net, ax, ay, bx, by in non_gnd_l2_segs:
                    if seg_intersect(x1, y1, x2, y2, ax, ay, bx, by):
                        crosses[l2_net] += 1
            if crosses:
                l2_gnd_slot_crossings.append({
                    "l1_critical_net": net, "crossings": sum(crosses.values()), "crossed_l2_nets": dict(sorted(crosses.items())),
                })
        l2_excessive_routing.sort(key=lambda x: -x["l2_mm"])
    else:
        coverage_not_applicable.append("l2_gnd_slot_crossings")

    # 6. Exact Reference-Fill Polygon Projection Coverage (OpenPE-inspired)
    ref_rings = parse_poured_rings(state, pour_meta, ref_layer, ref_net)
    reference_fill_coverage: list[dict[str, Any]] = []
    reference_fill_violations: list[dict[str, Any]] = []
    if ref_rings:
        coverage_checked.append("reference_fill_coverage")
        for net in sorted(critical_nets):
            if net.upper() in GND_NETS:
                continue
            l1_segs = [s for s in lines_by_net.get(net, []) if s[0] == 1]
            if not l1_segs:
                continue
            tot_mm = 0.0
            cov_mm = 0.0
            for _, x1, y1, x2, y2, _ in l1_segs:
                seg_l = math.hypot(x2 - x1, y2 - y1)
                if seg_l < 1e-6:
                    continue
                steps = max(1, int(math.ceil(seg_l / 0.5)))
                step_mm = seg_l / steps
                for s in range(steps):
                    t = (s + 0.5) / steps
                    px, py = x1 + t * (x2 - x1), y1 + t * (y2 - y1)
                    tot_mm += step_mm
                    if pt_in_poured_copper(px, py, ref_rings):
                        cov_mm += step_mm
            if tot_mm >= 1.0:
                pct = 100.0 * cov_mm / tot_mm
                entry = {
                    "net": net, "ref_layer": ref_layer, "ref_net": ref_net,
                    "total_l1_mm": round(tot_mm, 2), "covered_mm": round(cov_mm, 2),
                    "uncovered_mm": round(tot_mm - cov_mm, 2), "coverage_pct": round(pct, 1),
                    "limit_pct": ref_cov_limit,
                }
                reference_fill_coverage.append(entry)
                if pct < ref_cov_limit:
                    reference_fill_violations.append(entry)
        reference_fill_coverage.sort(key=lambda r: r["coverage_pct"])
    else:
        coverage_not_verified.append({
            "check": "reference_fill_coverage",
            "reason": f"no_saved_reference_pour_polygons_on_layer_{ref_layer}_{ref_net}",
        })

    # 7. Same-layer fast/switching vs sensitive separation & critical board-edge clearance
    fast_sensitive_sep: list[dict[str, Any]] = []
    aggressors = fast_nets | switching_nets
    if aggressors and sensitive_nets:
        coverage_checked.append("fast_sensitive_separation")
        for a_net in sorted(aggressors):
            for s_net in sorted(sensitive_nets):
                if a_net == s_net:
                    continue
                min_d = 1e9
                min_lay = 0
                for la, ax1, ay1, ax2, ay2, wa in lines_by_net.get(a_net, []):
                    wa_mm = wa * MIL_TO_MM
                    abx0, abx1 = min(ax1, ax2) - sep_limit_mm - wa_mm, max(ax1, ax2) + sep_limit_mm + wa_mm
                    aby0, aby1 = min(ay1, ay2) - sep_limit_mm - wa_mm, max(ay1, ay2) + sep_limit_mm + wa_mm
                    for ls, sx1, sy1, sx2, sy2, ws in lines_by_net.get(s_net, []):
                        if la != ls:
                            continue
                        if max(sx1, sx2) < abx0 or min(sx1, sx2) > abx1 or max(sy1, sy2) < aby0 or min(sy1, sy2) > aby1:
                            continue
                        d = seg_seg_dist(ax1, ay1, ax2, ay2, sx1, sy1, sx2, sy2) - 0.5 * (wa_mm + ws * MIL_TO_MM)
                        if d < min_d:
                            min_d = d
                            min_lay = la
                if min_d < sep_limit_mm:
                    fast_sensitive_sep.append({
                        "aggressor": a_net, "sensitive": s_net, "layer": min_lay,
                        "min_edge_mm": round(max(0.0, min_d), 3), "limit_mm": sep_limit_mm,
                    })
    else:
        coverage_not_applicable.append("fast_sensitive_separation")

    critical_edge_violations: list[dict[str, Any]] = []
    if outline_segs:
        coverage_checked.append("critical_edge_clearance")
        for net in sorted(aggressors):
            min_edge = 1e9
            min_lay = 0
            for lay, x1, y1, x2, y2, w in lines_by_net.get(net, []):
                half_w = 0.5 * w * MIL_TO_MM
                for ox1, oy1, ox2, oy2 in outline_segs:
                    if max(x1, x2) + edge_limit_mm + half_w < min(ox1, ox2) or min(x1, x2) - edge_limit_mm - half_w > max(ox1, ox2):
                        continue
                    if max(y1, y2) + edge_limit_mm + half_w < min(oy1, oy2) or min(y1, y2) - edge_limit_mm - half_w > max(oy1, oy2):
                        continue
                    d = seg_seg_dist(x1, y1, x2, y2, ox1, oy1, ox2, oy2) - half_w
                    if d < min_edge:
                        min_edge = d
                        min_lay = lay
            if min_edge < edge_limit_mm:
                critical_edge_violations.append({
                    "net": net, "layer": min_lay, "min_edge_mm": round(max(0.0, min_edge), 3), "limit_mm": edge_limit_mm,
                })
    else:
        coverage_not_verified.append({"check": "critical_edge_clearance", "reason": "no_layer_11_outline_geometry"})

    # 8. Via-wall / anti-pad merging (< via_wall_mm center-to-center)
    coverage_checked.append("via_wall_pairs")
    via_walls: list[dict[str, Any]] = []
    cell_hits: dict[tuple[int, int], int] = defaultdict(int)
    for i in range(len(vias)):
        _, n1, x1, y1 = vias[i]
        for j in range(i + 1, len(vias)):
            _, n2, x2, y2 = vias[j]
            d = math.hypot(x1 - x2, y1 - y2)
            if d < via_wall_mm:
                via_walls.append({
                    "dist_mm": round(d, 3), "nets": [n1, n2],
                    "p1_mm": [round(x1, 2), round(y1, 2)], "p2_mm": [round(x2, 2), round(y2, 2)],
                })
                cell_hits[(int(math.floor(x1 / 5.0)), int(math.floor(y1 / 5.0)))] += 1
    via_walls.sort(key=lambda x: x["dist_mm"])
    via_wall_hotspots = [
        {"cell_mm": [cx * 5, cy * 5, (cx + 1) * 5, (cy + 1) * 5], "tight_pairs": cnt}
        for (cx, cy), cnt in sorted(cell_hits.items(), key=lambda kv: -kv[1])[:8]
    ]

    # 9. Parallel bus (FSMC_*) max length, detour ratio, skew
    fsmc_lengths: dict[str, float] = {}
    bus_violations: list[dict[str, Any]] = []
    for net, segs in sorted(lines_by_net.items()):
        if not net.startswith("FSMC_"):
            continue
        tot = sum(math.hypot(x2 - x1, y2 - y1) for _, x1, y1, x2, y2, _ in segs)
        fsmc_lengths[net] = tot
        ps = pads_by_net.get(net, [])
        euclid = math.hypot(ps[0][1] - ps[1][1], ps[0][2] - ps[1][2]) if len(ps) == 2 else 0.0
        detour = tot / euclid if euclid > 0.5 else 0.0
        if tot > bus_max_mm or (detour > bus_detour_max and euclid > 0.5):
            bus_violations.append({
                "net": net, "len_mm": round(tot, 2), "euclid_mm": round(euclid, 2),
                "detour_ratio": round(detour, 2), "vias": len(vias_by_net.get(net, [])),
            })
    fsmc_skew = (max(fsmc_lengths.values()) - min(fsmc_lengths.values())) if len(fsmc_lengths) >= 2 else 0.0
    if fsmc_skew > bus_skew_max_mm:
        bus_violations.append({"net": "FSMC_BUS_SKEW", "skew_mm": round(fsmc_skew, 2), "limit_mm": bus_skew_max_mm})
    if fsmc_lengths:
        coverage_checked.append("parallel_bus_fsmc")
    else:
        coverage_not_applicable.append("parallel_bus_fsmc")

    # 10. Crystal body keepout violations
    coverage_checked.append("crystal_keepout_violations")
    crystal_keepout_violations: list[dict[str, Any]] = []
    for (t, cid), c in state.items():
        if t != "COMPONENT" or not isinstance(c, dict):
            continue
        cid_s = str(cid)
        des = comp_desig.get(cid_s, "")
        fp_st = fps.get(comp_fp.get(cid_s, ""))
        if not fp_st:
            continue
        ftitle = str((fp_st.get(("META", "META")) or {}).get("title") or "")
        is_xtal = bool(re.match(r"^(Y|X)[0-9_]", des.upper())) or any(k in ftitle.upper() for k in ("CRYSTAL", "HC49"))
        if not is_xtal:
            continue
        cx, cy = float(c.get("x", 0.0)) * MIL_TO_MM, float(c.get("y", 0.0)) * MIL_TO_MM
        ang = math.radians(float(c.get("angle", 0.0)))
        ca, sa = math.cos(ang), math.sin(ang)
        xs: list[float] = []
        ys: list[float] = []
        own_nets: set[str] = set()
        for (pt, _), p in fp_st.items():
            if pt == "PAD" and isinstance(p, dict):
                pnum = str(p.get("num") or p.get("padNumber") or "")
                net = pad_nets.get((cid_s, pnum), "")
                if net:
                    own_nets.add(net)
                px, py = float(p.get("centerX", 0.0)) * MIL_TO_MM, float(p.get("centerY", 0.0)) * MIL_TO_MM
                xs.append(cx + px * ca - py * sa)
                ys.append(cy + px * sa + py * ca)
        if not xs:
            continue
        bx0, bx1 = min(xs) - 0.3, max(xs) + 0.3
        by0, by1 = min(ys) - 0.8, max(ys) + 0.8
        for net, segs in sorted(lines_by_net.items()):
            if net in own_nets or net.upper() in GND_NETS:
                continue
            for lay, x1, y1, x2, y2, _ in segs:
                if lay in (1, 2) and seg_intersects_box(x1, y1, x2, y2, bx0, by0, bx1, by1):
                    crystal_keepout_violations.append({
                        "crystal": des, "layer": lay, "intruding_net": net,
                        "seg_mm": [[round(x1, 2), round(y1, 2)], [round(x2, 2), round(y2, 2)]],
                    })
                    break

    # 11. 45-degree routing geometry discipline (signal & power nets)
    coverage_checked.append("routing_geometry_45deg")
    micro_segs: list[dict[str, Any]] = []
    oblique_segs: list[dict[str, Any]] = []
    acute_bends: list[dict[str, Any]] = []
    stair_step_90s: list[dict[str, Any]] = []
    by_lay_net: dict[tuple[int, str], list[tuple[float, float, float, float]]] = defaultdict(list)

    for net, segs in sorted(lines_by_net.items()):
        is_gnd = net.upper() in GND_NETS
        for lay, x1, y1, x2, y2, _ in segs:
            L = math.hypot(x2 - x1, y2 - y1)
            if L < 0.0254:
                micro_segs.append({"layer": lay, "net": net, "len_mm": round(L, 4)})
                continue
            if not is_gnd and L > 0.5:
                deg = abs(math.degrees(math.atan2(y2 - y1, x2 - x1))) % 45.0
                dev = min(deg, 45.0 - deg)
                if dev > 1.5:
                    oblique_segs.append({
                        "layer": lay, "net": net, "len_mm": round(L, 2), "dev_deg": round(dev, 1),
                        "p1_mm": [round(x1, 2), round(y1, 2)],
                    })
            if not is_gnd:
                by_lay_net[(lay, net)].append((x1, y1, x2, y2))

    for (lay, net), segs in by_lay_net.items():
        nodes: dict[tuple[float, float], list[tuple[float, float, float]]] = defaultdict(list)
        for x1, y1, x2, y2 in segs:
            L = math.hypot(x2 - x1, y2 - y1)
            if L < 1e-6:
                continue
            ux, uy = (x2 - x1) / L, (y2 - y1) / L
            nodes[(round(x1, 2), round(y1, 2))].append((ux, uy, L))
            nodes[(round(x2, 2), round(y2, 2))].append((-ux, -uy, L))
        for pt, vecs in nodes.items():
            if len(vecs) < 2:
                continue
            for i in range(len(vecs)):
                for j in range(i + 1, len(vecs)):
                    dot = max(-1.0, min(1.0, vecs[i][0] * vecs[j][0] + vecs[i][1] * vecs[j][1]))
                    ang = math.degrees(math.acos(dot))
                    if ang < 89.0:
                        acute_bends.append({"layer": lay, "net": net, "angle_deg": round(ang, 1), "pt_mm": list(pt)})
                    elif len(vecs) == 2 and 89.0 <= ang <= 91.0 and min(vecs[i][2], vecs[j][2]) < 0.381:
                        stair_step_90s.append({
                            "layer": lay, "net": net, "min_leg_mm": round(min(vecs[i][2], vecs[j][2]), 3), "pt_mm": list(pt),
                        })

    # Non-hiding exception filter (only affects pass/fail when --allow-excepted is passed; raw counts stay intact!)
    def is_exc(check_name: str, target: str) -> bool:
        return allow_excepted and (check_name, target) in active_exc_keys

    unwaived_checks = [
        len([x for x in fake_sym_hops if not is_exc("fake_symmetric_diff_hops", x["net"])]),
        len([x for x in diff_pair_skew_or_split if not is_exc("diff_pair_skew_or_split", "/".join(x["pair"]))]),
        len([x for x in y_stubs if not is_exc("connector_y_stubs", f"{x['ref']}:{x['net']}")]),
        len([x for x in l2_split_crossings if not is_exc("l2_split_plane_crossings", x["net"])]),
        len([x for x in l2_gnd_slot_crossings if not is_exc("l2_gnd_slot_crossings", x["l1_critical_net"])]),
        len([x for x in reference_fill_violations if not is_exc("reference_fill_coverage", x["net"])]),
        len([x for x in fast_sensitive_sep if not is_exc("fast_sensitive_separation", f"{x['aggressor']}:{x['sensitive']}")]),
        len([x for x in critical_edge_violations if not is_exc("critical_edge_clearance", x["net"])]),
        len(via_walls) if not is_exc("via_wall_pairs", "*") else 0,
        len([x for x in bus_violations if not is_exc("bus_length_detour_skew_violations", x["net"])]),
        len([x for x in crystal_keepout_violations if not is_exc("crystal_keepout_violations", f"{x['crystal']}:{x['intruding_net']}")]),
        len(micro_segs),
        len(oblique_segs),
        len(acute_bends),
        len(stair_step_90s),
    ]
    passed = all(c == 0 for c in unwaived_checks)

    return {
        "passed": passed,
        "completeness": "partial",
        "intent_source": intent_source,
        "pcb_sha256": pcb_sha,
        "detected_layers": detected_layers,
        "reference_layer": ref_layer,
        "reference_net": ref_net,
        "has_l2_gnd_pour": has_l2_gnd_pour,
        "coverage": {
            "checked": coverage_checked,
            "not_verified": coverage_not_verified,
            "not_applicable": coverage_not_applicable,
        },
        "counts": {
            "fake_symmetric_diff_hops": len(fake_sym_hops),
            "diff_pair_skew_or_split": len(diff_pair_skew_or_split),
            "connector_y_stubs": len(y_stubs),
            "l2_split_plane_crossings": len(l2_split_crossings),
            "l2_gnd_slot_crossings": len(l2_gnd_slot_crossings),
            "l2_excessive_routing_nets": len(l2_excessive_routing),
            "reference_fill_violations": len(reference_fill_violations),
            "fast_sensitive_separation": len(fast_sensitive_sep),
            "critical_edge_clearance": len(critical_edge_violations),
            "via_wall_pairs": len(via_walls),
            "bus_length_detour_skew_violations": len(bus_violations),
            "crystal_keepout_violations": len(crystal_keepout_violations),
            "micro_segments": len(micro_segs),
            "oblique_segments": len(oblique_segs),
            "acute_bends": len(acute_bends),
            "stair_step_90_corners": len(stair_step_90s),
        },
        "annotated_exceptions": annotated_exceptions,
        "fake_symmetric_diff_hops": fake_sym_hops,
        "diff_pair_skew_or_split": diff_pair_skew_or_split,
        "connector_y_stubs": y_stubs,
        "l2_split_plane_crossings": l2_split_crossings,
        "l2_gnd_slot_crossings": l2_gnd_slot_crossings,
        "l2_excessive_routing_advisory": l2_excessive_routing[:15],
        "reference_fill_coverage": reference_fill_coverage[:20],
        "reference_fill_violations": reference_fill_violations[:20],
        "fast_sensitive_separation": fast_sensitive_sep[:20],
        "critical_edge_clearance": critical_edge_violations[:20],
        "via_wall_hotspots": via_wall_hotspots,
        "via_wall_pairs_top15": via_walls[:15],
        "bus_violations": bus_violations,
        "crystal_keepout_violations": crystal_keepout_violations[:15],
        "geometry_violations_sample": {
            "micro_segments": micro_segs[:10],
            "oblique_segments": oblique_segs[:15],
            "acute_bends": acute_bends[:15],
            "stair_step_90_corners": stair_step_90s[:15],
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pcb", type=Path, required=True)
    ap.add_argument("--gerber", type=Path, help="Gerber zip with FlyingProbeTesting.json")
    ap.add_argument("--intent", type=Path, help="Optional explicit design_intent.json file")
    ap.add_argument("--exceptions", type=Path, help="Optional JSON list of non-hiding exceptions")
    ap.add_argument("--allow-excepted", action="store_true", help="Let valid hash-matched exceptions pass while keeping raw counts")
    ap.add_argument("--via-wall-mm", type=float, default=0.90)
    ap.add_argument("--bus-max-mm", type=float, default=45.0)
    ap.add_argument("--bus-detour-max", type=float, default=2.0)
    ap.add_argument("--bus-skew-max-mm", type=float, default=20.0)
    ap.add_argument("--y-stub-max-mm", type=float, default=2.0)
    ap.add_argument("--diff-skew-max-mm", type=float, default=5.0)
    ap.add_argument("--diff-max-sep-mm", type=float, default=4.0)
    ap.add_argument("--l2-net-max-mm", type=float, default=15.0)
    ap.add_argument("--ref-cov-min-pct", type=float, default=85.0)
    ap.add_argument("--sep-min-mm", type=float, default=0.50)
    ap.add_argument("--edge-min-mm", type=float, default=0.40)
    ap.add_argument("--check-2layer-gnd", action="store_true")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    intent_data = json.loads(args.intent.read_text(encoding="utf-8")) if args.intent else None
    exc_data = json.loads(args.exceptions.read_text(encoding="utf-8")) if args.exceptions else None
    report = analyze_si_structure(
        args.pcb, args.gerber, args.via_wall_mm,
        args.bus_max_mm, args.bus_detour_max, args.bus_skew_max_mm, args.y_stub_max_mm,
        args.diff_skew_max_mm, args.diff_max_sep_mm, args.l2_net_max_mm, args.check_2layer_gnd,
        intent=intent_data, extra_exceptions=exc_data,
        ref_cov_min_pct=args.ref_cov_min_pct, sep_min_mm=args.sep_min_mm,
        edge_min_mm=args.edge_min_mm, allow_excepted=args.allow_excepted,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["passed"] and not args.report_only:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
