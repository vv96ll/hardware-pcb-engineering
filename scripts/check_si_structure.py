#!/usr/bin/env python3
"""SI, 2-layer return-path, and 45-degree geometry gate for JLCEDA Pro .epcb2 (pure Python stdlib, MIT License).

Checks:
1. Fake-symmetric diff-pair short L2 hops (< 2.0 mm L2 on one side of a via-ed pair).
2. Diff-pair skew (> 5.0 mm) & split-path separation (> 4.0 mm, e.g. split around cutouts).
3. Multi-pad connector Y-stub length (> 2.0 mm before joining same-net pads on one ref).
4. High-speed L2 segments crossing L16 split-plane boundaries (4+ layer boards).
5. 2-layer reference-plane integrity: critical L1 signals crossing non-GND L2 slot traces.
6. Via-wall / inner-plane anti-pad merging (via center-to-center < 0.90 mm).
7. Parallel bus (FSMC*) max length, detour ratio, and skew.
8. Crystal body keepout violations (unrelated signal/power traces under crystal body).
9. 45-degree routing geometry discipline (micro-segments, oblique segments, acute bends, stair-step 90s).
"""
from __future__ import annotations

import argparse
import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any
from zipfile import ZipFile

MIL_TO_MM = 0.0254
HS_PREFIXES = ("USB", "FSMC_", "CLK", "OSC", "HUB_DP", "HUB_DM", "HUB_X")
CRIT_L1_PREFIXES = ("USB", "OSC", "XTAL", "CLK", "PZT_ADC", "PZT_IN", "ADC", "AIN")
GND_NETS = {"GND", "PGND", "AGND", "DGND", "VSS"}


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


def find_diff_pairs(all_nets: set[str]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    suffix_pairs = (("_DP", "_DM"), ("_DP", "_DN"), ("_P", "_N"))
    for net in sorted(all_nets):
        for sp, sn in suffix_pairs:
            if net.endswith(sp):
                mate = net[: -len(sp)] + sn
                if mate in all_nets:
                    key = (net, mate)
                    if key not in seen:
                        seen.add(key)
                        pairs.append(key)
    return pairs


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
) -> dict[str, Any]:
    state, fps = parse_epcb2(pcb_path)
    pads_by_net = load_pads(state, gerber_zip)

    lines_by_net: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
    vias: list[tuple[str, str, float, float]] = []
    vias_by_net: dict[str, list[tuple[float, float]]] = defaultdict(list)
    l16_polys: list[tuple[str, list[tuple[float, float]]]] = []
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

    def l16_net_at(x: float, y: float) -> str:
        hits = [name for name, poly in l16_polys if pt_in_poly(x, y, poly)]
        if not hits:
            return "NONE"
        non_3v3 = [h for h in hits if h != "3V3"]
        return non_3v3[0] if non_3v3 else "3V3"

    # 1. Fake-symmetric diff-pair short L2 hops & 2. Diff-pair skew / split separation
    fake_sym_hops: list[dict[str, Any]] = []
    diff_pair_skew_or_split: list[dict[str, Any]] = []
    dp_pairs = find_diff_pairs(set(lines_by_net.keys()))
    diff_nets = {n for p in dp_pairs for n in p}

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
            # Sample midpoints along dp and measure nearest distance to dn (excluding 1mm around pads)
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
                    d_min = min(pt_seg_dist(mx, my, ax, ay, bx, by) for _, ax, ay, bx, by, _ in dn_segs)
                    seps.append(d_min)
            if seps:
                seps.sort()
                max_sep = seps[int(0.90 * (len(seps) - 1))]

        if skew > diff_skew_max_mm or max_sep > diff_max_sep_mm:
            diff_pair_skew_or_split.append({
                "pair": [dp, dn],
                "len_p_mm": round(len_p, 2),
                "len_n_mm": round(len_n, 2),
                "skew_mm": round(skew, 2),
                "p90_separation_mm": round(max_sep, 2),
            })

    # 3. Multi-pad connector Y-stub check
    y_stubs: list[dict[str, Any]] = []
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
                near_segs = [s for s in segs if min(math.hypot(s[1]-x1, s[2]-y1), math.hypot(s[3]-x1, s[4]-y1)) < 1.5
                             or min(math.hypot(s[1]-x2, s[2]-y2), math.hypot(s[3]-x2, s[4]-y2)) < 1.5]
                direct_bridge = any(
                    (math.hypot(s[1]-x1, s[2]-y1) < 0.3 and math.hypot(s[3]-x2, s[4]-y2) < 0.3) or
                    (math.hypot(s[3]-x1, s[4]-y1) < 0.3 and math.hypot(s[1]-x2, s[2]-y2) < 0.3)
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
                        b1 = math.hypot(j1[0]-x1, j1[1]-y1)
                        b2 = math.hypot(j2[0]-x2, j2[1]-y2)
                        if max(b1, b2) > y_stub_max_mm:
                            y_stubs.append({
                                "net": net, "ref": ref,
                                "branch_max_mm": round(max(b1, b2), 2), "limit_mm": y_stub_max_mm,
                            })

    # 4. L2 high-speed segments crossing L16 split planes (4-layer)
    l2_split_crossings: list[dict[str, Any]] = []
    if l16_polys:
        for net, segs in sorted(lines_by_net.items()):
            if not any(net.upper().startswith(p) for p in HS_PREFIXES):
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

    # 5. 2-layer L2 GND slot crossings & excessive L2 routing
    l2_gnd_slot_crossings: list[dict[str, Any]] = []
    l2_excessive_routing: list[dict[str, Any]] = []
    if run_2layer_gnd:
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

        for net, segs in sorted(lines_by_net.items()):
            u = net.upper()
            if u in GND_NETS:
                continue
            if not (net in diff_nets or any(u.startswith(p) for p in CRIT_L1_PREFIXES)):
                continue
            crosses: dict[str, int] = defaultdict(int)
            for lay, x1, y1, x2, y2, _ in segs:
                if lay != 1:
                    continue
                for l2_net, ax, ay, bx, by in non_gnd_l2_segs:
                    if seg_intersect(x1, y1, x2, y2, ax, ay, bx, by):
                        crosses[l2_net] += 1
            if crosses:
                l2_gnd_slot_crossings.append({
                    "l1_critical_net": net,
                    "crossings": sum(crosses.values()),
                    "crossed_l2_nets": dict(sorted(crosses.items())),
                })
        l2_excessive_routing.sort(key=lambda x: -x["l2_mm"])

    # 6. Via-wall / anti-pad merging (< via_wall_mm center-to-center)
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

    # 7. Parallel bus (FSMC_*) max length, detour ratio, skew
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

    # 8. Crystal body keepout violations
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

    # 9. 45-degree routing geometry discipline (signal & power nets; GND pour-ties excluded from oblique/acute)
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

    passed = (
        len(fake_sym_hops) == 0
        and len(diff_pair_skew_or_split) == 0
        and len(y_stubs) == 0
        and len(l2_split_crossings) == 0
        and len(l2_gnd_slot_crossings) == 0
        and len(via_walls) == 0
        and len(bus_violations) == 0
        and len(crystal_keepout_violations) == 0
        and len(micro_segs) == 0
        and len(oblique_segs) == 0
        and len(acute_bends) == 0
        and len(stair_step_90s) == 0
    )
    return {
        "passed": passed,
        "detected_layers": detected_layers,
        "has_l2_gnd_pour": has_l2_gnd_pour,
        "counts": {
            "fake_symmetric_diff_hops": len(fake_sym_hops),
            "diff_pair_skew_or_split": len(diff_pair_skew_or_split),
            "connector_y_stubs": len(y_stubs),
            "l2_split_plane_crossings": len(l2_split_crossings),
            "l2_gnd_slot_crossings": len(l2_gnd_slot_crossings),
            "l2_excessive_routing_nets": len(l2_excessive_routing),
            "via_wall_pairs": len(via_walls),
            "bus_length_detour_skew_violations": len(bus_violations),
            "crystal_keepout_violations": len(crystal_keepout_violations),
            "micro_segments": len(micro_segs),
            "oblique_segments": len(oblique_segs),
            "acute_bends": len(acute_bends),
            "stair_step_90_corners": len(stair_step_90s),
        },
        "fake_symmetric_diff_hops": fake_sym_hops,
        "diff_pair_skew_or_split": diff_pair_skew_or_split,
        "connector_y_stubs": y_stubs,
        "l2_split_plane_crossings": l2_split_crossings,
        "l2_gnd_slot_crossings": l2_gnd_slot_crossings,
        "l2_excessive_routing_advisory": l2_excessive_routing[:15],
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
    ap.add_argument("--via-wall-mm", type=float, default=0.90)
    ap.add_argument("--bus-max-mm", type=float, default=45.0)
    ap.add_argument("--bus-detour-max", type=float, default=2.0)
    ap.add_argument("--bus-skew-max-mm", type=float, default=20.0)
    ap.add_argument("--y-stub-max-mm", type=float, default=2.0)
    ap.add_argument("--diff-skew-max-mm", type=float, default=5.0)
    ap.add_argument("--diff-max-sep-mm", type=float, default=4.0)
    ap.add_argument("--l2-net-max-mm", type=float, default=15.0)
    ap.add_argument("--check-2layer-gnd", action="store_true")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()
    report = analyze_si_structure(
        args.pcb, args.gerber, args.via_wall_mm,
        args.bus_max_mm, args.bus_detour_max, args.bus_skew_max_mm, args.y_stub_max_mm,
        args.diff_skew_max_mm, args.diff_max_sep_mm, args.l2_net_max_mm, args.check_2layer_gnd,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["passed"] and not args.report_only:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
