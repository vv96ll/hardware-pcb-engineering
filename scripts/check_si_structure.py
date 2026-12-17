#!/usr/bin/env python3
"""SI & Structural PCB Gate for JLCEDA Pro .epcb2 (pure Python stdlib, MIT License).

Checks 5 anti-Goodhart structural/SI failure modes missed by generic DRC:
1. Fake-symmetric diff-pair short L2 hops (< 2.0 mm L2 on one side of a via-ed pair).
2. Multi-pad connector Y-stub length (> 2.0 mm before joining same-net pads on one ref).
3. High-speed L2 segments (USB/FSMC/CLK/OSC) crossing L16 split-plane boundaries.
4. Via-wall / inner-plane anti-pad merging (via center-to-center < 0.90 mm).
5. High-speed parallel bus (FSMC*) max length (> 45 mm), detour (> 2.0x), and skew (> 20 mm).
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any
from zipfile import ZipFile

MIL_TO_MM = 0.0254
HS_PREFIXES = ("USB", "FSMC_", "CLK", "OSC", "HUB_DP", "HUB_DM", "HUB_X")


def pt_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1):
            inside = not inside
    return inside


def parse_epcb2(pcb_path: Path) -> dict[Any, Any]:
    dec = json.JSONDecoder()
    state: dict[Any, Any] = {}
    in_pcb = False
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
                in_pcb = hb.get("docType") == "PCB"
                continue
            if not in_pcb:
                continue
            key = (t, h.get("id"))
            if not rest or rest == "|":
                state.pop(key, None)
            else:
                state[key] = dec.raw_decode(rest)[0]
    return state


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


def analyze_si_structure(
    pcb_path: Path,
    gerber_zip: Path | None = None,
    via_wall_mm: float = 0.90,
    bus_max_mm: float = 45.0,
    bus_detour_max: float = 2.0,
    bus_skew_max_mm: float = 20.0,
    y_stub_max_mm: float = 2.0,
) -> dict[str, Any]:
    state = parse_epcb2(pcb_path)
    pads_by_net = load_pads(state, gerber_zip)

    lines_by_net: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
    vias: list[tuple[str, str, float, float]] = []
    vias_by_net: dict[str, list[tuple[float, float]]] = defaultdict(list)
    l16_polys: list[tuple[str, list[tuple[float, float]]]] = []

    for (t, eid), b in state.items():
        if not isinstance(b, dict):
            continue
        if t == "LINE":
            net = str(b.get("netName") or "")
            if net:
                lines_by_net[net].append((
                    int(b.get("layerId", 0)),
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
        elif t == "POUR" and int(b.get("layerId", 0)) == 16:
            net = str(b.get("netName") or "")
            for sub in (b.get("path") or []):
                if isinstance(sub, list):
                    nums = [float(v) * MIL_TO_MM for v in sub if isinstance(v, (int, float))]
                    if len(nums) >= 6:
                        l16_polys.append((net, list(zip(nums[0::2], nums[1::2]))))
                    break

    def l16_net_at(x: float, y: float) -> str:
        hits = [name for name, poly in l16_polys if pt_in_poly(x, y, poly)]
        if not hits:
            return "NONE"
        non_3v3 = [h for h in hits if h != "3V3"]
        return non_3v3[0] if non_3v3 else "3V3"

    # 1. Fake-symmetric diff-pair short L2 hops
    fake_sym_hops: list[dict[str, Any]] = []
    dp_nets = sorted(n for n in lines_by_net if n.endswith("_DP"))
    for dp in dp_nets:
        dm = dp[:-3] + "_DM"
        if dm not in lines_by_net:
            continue
        for net in (dp, dm):
            l2_len = sum(math.hypot(x2 - x1, y2 - y1) for lay, x1, y1, x2, y2, _ in lines_by_net[net] if lay == 2)
            vcnt = len(vias_by_net.get(net, []))
            if vcnt >= 2 and 0.0 < l2_len < 2.0:
                fake_sym_hops.append({"net": net, "vias": vcnt, "l2_mm": round(l2_len, 3)})

    # 2. Multi-pad connector Y-stub check (same ref, >= 2 pads on same net, check distance from each pad to nearest branch/junction)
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
                # Shortest path along L1/L2 segments between the 2 pads gives actual Y-branch length (~2x stub)
                (_, x1, y1), (_, x2, y2) = rpads[0], rpads[1]
                direct = math.hypot(x2 - x1, y2 - y1)
                segs = lines_by_net.get(net, [])
                # Check if a segment directly bridges the two pads within 1.5mm
                near_segs = [s for s in segs if min(math.hypot(s[1]-x1, s[2]-y1), math.hypot(s[3]-x1, s[4]-y1)) < 1.5
                             or min(math.hypot(s[1]-x2, s[2]-y2), math.hypot(s[3]-x2, s[4]-y2)) < 1.5]
                direct_bridge = any(
                    (math.hypot(s[1]-x1, s[2]-y1) < 0.3 and math.hypot(s[3]-x2, s[4]-y2) < 0.3) or
                    (math.hypot(s[3]-x1, s[4]-y1) < 0.3 and math.hypot(s[1]-x2, s[2]-y2) < 0.3)
                    for s in near_segs
                )
                if not direct_bridge and direct > 0.4:
                    # Estimate branch length from pad to nearest common T-junction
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

    # 3. L2 high-speed segments crossing L16 split planes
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

    # 4. Via-wall / anti-pad merging (< via_wall_mm center-to-center)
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

    # 5. Parallel bus (FSMC_*) max length, detour ratio, skew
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

    passed = (
        len(fake_sym_hops) == 0
        and len(y_stubs) == 0
        and len(l2_split_crossings) == 0
        and len(via_walls) == 0
        and len(bus_violations) == 0
    )
    return {
        "passed": passed,
        "counts": {
            "fake_symmetric_diff_hops": len(fake_sym_hops),
            "connector_y_stubs": len(y_stubs),
            "l2_split_plane_crossings": len(l2_split_crossings),
            "via_wall_pairs": len(via_walls),
            "bus_length_detour_skew_violations": len(bus_violations),
        },
        "fake_symmetric_diff_hops": fake_sym_hops,
        "connector_y_stubs": y_stubs,
        "l2_split_plane_crossings": l2_split_crossings,
        "via_wall_hotspots": via_wall_hotspots,
        "via_wall_pairs_top15": via_walls[:15],
        "bus_violations": bus_violations,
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
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()
    report = analyze_si_structure(
        args.pcb, args.gerber, args.via_wall_mm,
        args.bus_max_mm, args.bus_detour_max, args.bus_skew_max_mm, args.y_stub_max_mm,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["passed"] and not args.report_only:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
