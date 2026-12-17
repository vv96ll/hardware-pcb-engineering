#!/usr/bin/env python3
"""Zero-sample PCB placement gate (pure Python stdlib, MIT License).

Checks 2-pin passive proximity, reverse-polarity decoupling caps, Euclidean MST
lower bounds, and ratsnest congestion hotspots BEFORE routing starts.
Supports JLCEDA Pro Gerber.zip, FlyingProbeTesting.json, or native .epcb2.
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
PLANE_NETS = {"GND", "PGND", "AGND", "DGND", "3V3", "5V_SW", "3V3_TGT", "VCC", "VDD", "VSS"}
POWER_NET_HINTS = ("3V3", "5V", "1V8", "1V2", "2V5", "12V", "24V", "VBUS", "VCC", "VDD", "VIN", "VOUT", "BUCK", "AVDD", "DVDD", "VDDA", "VTREF")
GND_NETS = {"GND", "PGND", "AGND", "DGND", "VSS"}
PASSIVE_PREFIXES = ("R", "C", "L", "D", "FB")
BULK_CAP_HINTS = ("BULK", "OUT", "TANK")


def is_passive_ref(ref: str) -> bool:
    return bool(re.match(r"^(FB|R|C|L|D)[0-9_]", ref.upper()))


def is_bulk_or_output_cap(ref: str) -> bool:
    u = ref.upper()
    return u.startswith("C") and any(h in u for h in BULK_CAP_HINTS)


def parse_fp_json(data: dict[str, Any]) -> list[dict[str, Any]]:
    fields = data["pins"]["fields"]
    i_name = fields.index("PIN_NAME")
    i_net = fields.index("NET_NAME")
    i_x = fields.index("PIN_X")
    i_y = fields.index("PIN_Y")
    i_layer = fields.index("LAYER")
    pads: list[dict[str, Any]] = []
    for row in data["pins"]["rows"]:
        pname = str(row[i_name] or "")
        if "_" not in pname:
            continue
        ref, pin = pname.rsplit("_", 1)
        pads.append({
            "ref": ref,
            "pin": pin,
            "pin_name": pname,
            "net": str(row[i_net] or ""),
            "x_mm": float(row[i_x]) * MIL_TO_MM,
            "y_mm": float(row[i_y]) * MIL_TO_MM,
            "layer": str(row[i_layer] or "T"),
        })
    return pads


def parse_epcb2(pcb_path: Path) -> list[dict[str, Any]]:
    dec = json.JSONDecoder()
    docs: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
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
                cur = {"head": hb, "state": {}}
                docs.append(cur)
                continue
            if cur is None:
                continue
            key = (t, h.get("id"))
            if not rest or rest == "|":
                cur["state"].pop(key, None)
                continue
            b, _ = dec.raw_decode(rest)
            cur["state"][key] = b

    pcb = [d for d in docs if d["head"].get("docType") == "PCB"][0]
    fps = {d["head"]["uuid"]: d for d in docs if d["head"].get("docType") == "FOOTPRINT"}

    comp_desig: dict[str, str] = {}
    comp_fp: dict[str, str] = {}
    pad_nets: dict[tuple[str, str], str] = {}
    for (t, eid), b in pcb["state"].items():
        if not isinstance(b, dict):
            continue
        if t == "ATTR":
            pid = str(b.get("parentId") or "")
            k = b.get("key")
            if k == "Designator":
                comp_desig[pid] = str(b.get("value", ""))
            elif k == "Footprint":
                comp_fp[pid] = str(b.get("value", ""))
        elif t == "COMPONENT":
            attrs = b.get("attrs") or {}
            fp_id = str(b.get("footprintId") or attrs.get("Footprint") or "")
            if fp_id and str(eid) not in comp_fp:
                comp_fp[str(eid)] = fp_id
        elif t == "PAD_NET":
            cid, pnum = "", ""
            if isinstance(eid, str) and eid.startswith("["):
                try:
                    parts = json.loads(eid)
                    if len(parts) >= 3:
                        cid, pnum = str(parts[1]), str(parts[2])
                except Exception:
                    pass
            if not cid:
                cid = str(b.get("componentId") or b.get("parentId") or "")
                pnum = str(b.get("padNumber") or b.get("pinName") or "")
            net = str(b.get("padNet") or b.get("netName") or "")
            if cid and pnum and net:
                pad_nets[(cid, pnum)] = net

    pads: list[dict[str, Any]] = []
    for (t, cid), c in pcb["state"].items():
        if t != "COMPONENT" or not isinstance(c, dict):
            continue
        cid_s = str(cid)
        des = comp_desig.get(cid_s, "")
        fp = fps.get(comp_fp.get(cid_s, ""))
        if not des or not fp:
            continue
        cx, cy = float(c.get("x", 0.0)), float(c.get("y", 0.0))
        ang = math.radians(float(c.get("angle", 0.0)))
        ca, sa = math.cos(ang), math.sin(ang)
        c_flip = c.get("layerId") == 2
        for (pt, _), p in fp["state"].items():
            if pt != "PAD" or not isinstance(p, dict):
                continue
            pnum = str(p.get("num") or p.get("padNumber") or p.get("number") or "")
            px, py = float(p.get("centerX", 0.0)), float(p.get("centerY", 0.0))
            wx = (cx + px * ca - py * sa) * MIL_TO_MM
            wy = (cy + px * sa + py * ca) * MIL_TO_MM
            net = pad_nets.get((cid_s, pnum), str(p.get("netName", "")))
            pl = int(p.get("layerId", 1))
            if pl in (1, 2) and c_flip:
                pl = 2 if pl == 1 else 1
            p_lay = "B" if pl == 2 else ("T" if pl == 1 else "M")
            pads.append({
                "ref": des,
                "pin": pnum,
                "pin_name": f"{des}_{pnum}",
                "net": net,
                "x_mm": wx,
                "y_mm": wy,
                "layer": p_lay,
            })
    return pads


def prim_mst(pts: list[tuple[float, float]]) -> tuple[float, list[tuple[int, int, float]]]:
    n = len(pts)
    if n <= 1:
        return 0.0, []
    in_tree = [False] * n
    in_tree[0] = True
    best_dist = [math.hypot(pts[i][0] - pts[0][0], pts[i][1] - pts[0][1]) for i in range(n)]
    best_src = [0] * n
    total = 0.0
    edges: list[tuple[int, int, float]] = []
    for _ in range(n - 1):
        u = -1
        d_min = 1e18
        for i in range(n):
            if not in_tree[i] and best_dist[i] < d_min:
                d_min = best_dist[i]
                u = i
        if u < 0:
            break
        in_tree[u] = True
        total += d_min
        edges.append((best_src[u], u, d_min))
        for v in range(n):
            if not in_tree[v]:
                d = math.hypot(pts[v][0] - pts[u][0], pts[v][1] - pts[u][1])
                if d < best_dist[v]:
                    best_dist[v] = d
                    best_src[v] = u
    return total, edges


def analyze_placement(
    pads: list[dict[str, Any]],
    decap_mm: float = 4.0,
    passive_mm: float = 10.0,
    mst_warn_mm: float = 45.0,
    cell_mm: float = 5.0,
    crystal_mm: float = 6.0,
    ignore_refs: set[str] | None = None,
    ignore_prefixes: tuple[str, ...] = (),
) -> dict[str, Any]:
    ignore_refs_u = {r.upper() for r in (ignore_refs or set())}
    ignore_prefixes_u = tuple(p.upper() for p in ignore_prefixes if p)

    def is_ignored(ref: str) -> bool:
        u = ref.upper()
        return u in ignore_refs_u or any(u.startswith(p) for p in ignore_prefixes_u)

    by_ref: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pads:
        by_ref[p["ref"]].append(p)
        if p["net"]:
            by_net[p["net"]].append(p)

    if len(pads) > 0 and len(by_net) == 0:
        return {
            "status": "unavailable",
            "passed": False,
            "error": "zero_nets_parsed_from_input",
            "pad_count": len(pads),
            "component_count": len(by_ref),
            "non_plane_mst_sum_mm": 0.0,
            "counts": {},
        }

    decap_violations: list[dict[str, Any]] = []
    reverse_polarity_caps: list[dict[str, Any]] = []
    passive_violations: list[dict[str, Any]] = []
    bulk_caps_skipped: list[str] = []

    for ref, rpads in sorted(by_ref.items()):
        if len(rpads) != 2 or not is_passive_ref(ref) or is_ignored(ref):
            continue
        nets = [p["net"] for p in rpads]
        is_gnd = [n.upper() in GND_NETS for n in nets]
        is_pwr = [any(k in n.upper() for k in POWER_NET_HINTS) and n.upper() not in GND_NETS for n in nets]

        # 1) Decoupling capacitor: 1 GND pin + 1 power pin
        if ref.upper().startswith("C") and sum(is_gnd) == 1 and sum(is_pwr) == 1:
            if is_bulk_or_output_cap(ref):
                bulk_caps_skipped.append(ref)
                continue
            g_idx = is_gnd.index(True)
            p_idx = is_pwr.index(True)
            p_pad, g_pad = rpads[p_idx], rpads[g_idx]
            p_net = p_pad["net"]
            ic_peers = [q for q in by_net[p_net] if not is_passive_ref(q["ref"])]
            if ic_peers:
                nearest_ic = min(ic_peers, key=lambda q: math.hypot(q["x_mm"] - p_pad["x_mm"], q["y_mm"] - p_pad["y_mm"]))
                d_pwr = math.hypot(nearest_ic["x_mm"] - p_pad["x_mm"], nearest_ic["y_mm"] - p_pad["y_mm"])
                d_gnd = math.hypot(nearest_ic["x_mm"] - g_pad["x_mm"], nearest_ic["y_mm"] - g_pad["y_mm"])
                if d_pwr > decap_mm:
                    decap_violations.append({
                        "ref": ref, "net": p_net, "parent_pin": nearest_ic["pin_name"],
                        "dist_mm": round(d_pwr, 2), "limit_mm": decap_mm,
                    })
                if d_pwr <= 8.0 and (d_pwr - d_gnd) > 0.15:
                    reverse_polarity_caps.append({
                        "ref": ref, "net": p_net, "parent_pin": nearest_ic["pin_name"],
                        "pwr_dist_mm": round(d_pwr, 2), "gnd_dist_mm": round(d_gnd, 2),
                        "verdict": "GROUND PAD FACES PIN",
                    })
            continue

        # 2) Other 2-pin local passives (R/L/FB/D/signal C): check non-GND/non-global-power signal pin
        for pad in rpads:
            net = pad["net"]
            if not net or net.upper() in GND_NETS or net.upper() in PLANE_NETS:
                continue
            peers = [q for q in by_net[net] if q["ref"] != ref]
            non_passives = [q for q in peers if not is_passive_ref(q["ref"])]
            if not non_passives:
                continue
            # Focus on 2-4 pin local nets where passive should sit close to its active/LED/connector pin
            if len(by_net[net]) <= 4:
                nearest = min(non_passives, key=lambda q: math.hypot(q["x_mm"] - pad["x_mm"], q["y_mm"] - pad["y_mm"]))
                d = math.hypot(nearest["x_mm"] - pad["x_mm"], nearest["y_mm"] - pad["y_mm"])
                if d > passive_mm:
                    passive_violations.append({
                        "ref": ref, "pin": pad["pin_name"], "net": net,
                        "nearest_active_pin": nearest["pin_name"],
                        "dist_mm": round(d, 2), "limit_mm": passive_mm,
                    })

    # 2b) Crystal-to-IC proximity check
    crystal_violations: list[dict[str, Any]] = []
    for ref, rpads in sorted(by_ref.items()):
        if is_ignored(ref) or not re.match(r"^(Y|X)[0-9_]", ref.upper()):
            continue
        for pad in rpads:
            net = pad["net"]
            if not net or net.upper() in GND_NETS or net.upper() in PLANE_NETS:
                continue
            ic_peers = [
                q for q in by_net[net]
                if q["ref"] != ref and re.match(r"^U[0-9_]", q["ref"].upper())
            ]
            if ic_peers:
                nearest = min(ic_peers, key=lambda q: math.hypot(q["x_mm"] - pad["x_mm"], q["y_mm"] - pad["y_mm"]))
                d = math.hypot(nearest["x_mm"] - pad["x_mm"], nearest["y_mm"] - pad["y_mm"])
                if d > crystal_mm:
                    crystal_violations.append({
                        "ref": ref, "pin": pad["pin_name"], "net": net,
                        "parent_pin": nearest["pin_name"],
                        "dist_mm": round(d, 2), "limit_mm": crystal_mm,
                    })

    # 3) Euclidean MST lower bounds & 4) Congestion grid
    total_mst_mm = 0.0
    long_small_nets: list[dict[str, Any]] = []
    cell_crossings: dict[tuple[int, int], int] = defaultdict(int)

    for net, npads in sorted(by_net.items()):
        if net.upper() in PLANE_NETS or len(npads) < 2:
            continue
        pts = [(p["x_mm"], p["y_mm"]) for p in npads]
        mst_mm, edges = prim_mst(pts)
        total_mst_mm += mst_mm
        if 2 <= len(npads) <= 4 and mst_mm > mst_warn_mm:
            long_small_nets.append({
                "net": net, "pins": len(npads), "mst_mm": round(mst_mm, 1),
                "endpoints": [(p["pin_name"], round(p["x_mm"], 1), round(p["y_mm"], 1)) for p in npads],
            })
        for u, v, d in edges:
            steps = max(1, int(math.ceil(d / (cell_mm * 0.5))))
            seen_cells = set()
            for s in range(steps + 1):
                t = s / steps
                xm = pts[u][0] + t * (pts[v][0] - pts[u][0])
                ym = pts[u][1] + t * (pts[v][1] - pts[u][1])
                seen_cells.add((int(math.floor(xm / cell_mm)), int(math.floor(ym / cell_mm))))
            for c in seen_cells:
                cell_crossings[c] += 1

    long_small_nets.sort(key=lambda x: -x["mst_mm"])
    decap_violations.sort(key=lambda x: -x["dist_mm"])
    passive_violations.sort(key=lambda x: -x["dist_mm"])
    hotspots = [
        {"cell_mm": [cx * cell_mm, cy * cell_mm, (cx + 1) * cell_mm, (cy + 1) * cell_mm], "mst_edges": cnt}
        for (cx, cy), cnt in sorted(cell_crossings.items(), key=lambda kv: -kv[1])[:10]
    ]

    passed = (
        len(decap_violations) == 0
        and len(reverse_polarity_caps) == 0
        and len(passive_violations) == 0
        and len(crystal_violations) == 0
        and len(long_small_nets) == 0
    )
    return {
        "status": "complete",
        "passed": passed,
        "pad_count": len(pads),
        "component_count": len(by_ref),
        "non_plane_mst_sum_mm": round(total_mst_mm, 1),
        "counts": {
            "decap_too_far": len(decap_violations),
            "reverse_polarity_caps": len(reverse_polarity_caps),
            "orphan_local_passives": len(passive_violations),
            "crystal_too_far": len(crystal_violations),
            "long_2_4pin_nets_mst_gt_limit": len(long_small_nets),
            "bulk_output_caps_skipped": len(bulk_caps_skipped),
        },
        "bulk_output_caps_skipped": bulk_caps_skipped,
        "decap_violations_top15": decap_violations[:15],
        "reverse_polarity_caps": reverse_polarity_caps,
        "orphan_local_passives_top20": passive_violations[:20],
        "crystal_violations": crystal_violations[:15],
        "long_2_4pin_nets_top20": long_small_nets[:20],
        "congestion_hotspots_top10": hotspots,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--gerber", type=Path, help="Gerber zip containing FlyingProbeTesting.json")
    src.add_argument("--fp", type=Path, help="FlyingProbeTesting.json path")
    src.add_argument("--pcb", type=Path, help="Native JLCEDA Pro .epcb2 file")
    ap.add_argument("--decap-mm", type=float, default=4.0)
    ap.add_argument("--passive-mm", type=float, default=10.0)
    ap.add_argument("--mst-warn-mm", type=float, default=45.0)
    ap.add_argument("--cell-mm", type=float, default=5.0)
    ap.add_argument("--crystal-mm", type=float, default=6.0)
    ap.add_argument("--ignore-refs", default="", help="Comma-separated designators to skip (e.g. LED1,R_EXT)")
    ap.add_argument("--ignore-prefixes", default="", help="Comma-separated ref prefixes to skip (e.g. LED,D)")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    if args.gerber:
        with ZipFile(args.gerber) as zf:
            fp_name = [n for n in zf.namelist() if n.endswith("FlyingProbeTesting.json")][0]
            pads = parse_fp_json(json.loads(zf.read(fp_name).decode("utf-8")))
    elif args.fp:
        pads = parse_fp_json(json.loads(args.fp.read_text(encoding="utf-8")))
    else:
        pads = parse_epcb2(args.pcb)

    ignore_refs = {x.strip() for x in args.ignore_refs.split(",") if x.strip()}
    ignore_prefixes = tuple(x.strip() for x in args.ignore_prefixes.split(",") if x.strip())
    report = analyze_placement(
        pads, args.decap_mm, args.passive_mm, args.mst_warn_mm, args.cell_mm,
        crystal_mm=args.crystal_mm, ignore_refs=ignore_refs, ignore_prefixes=ignore_prefixes,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if report.get("status") == "unavailable" and not args.report_only:
        return 2
    if not report["passed"] and not args.report_only:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
