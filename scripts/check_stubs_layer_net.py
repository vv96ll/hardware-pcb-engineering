#!/usr/bin/env python3
"""Layer-and-net-aware copper stub & dead-via detector for JLCEDA Pro .epcb2 (MIT License).

Catches both blind spots of Gerber-only stub checkers:
1. False negatives: Bottom-layer dangling trace sitting beneath a Top-layer SMD pad.
2. False positives: Eccentric via landings that genuinely connect on the opposite layer.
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


def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def parse_epcb2_state(pcb_path: Path) -> tuple[dict[Any, Any], dict[str, dict[Any, Any]]]:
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
    return pcb["state"], fps


def load_fp_pads(
    fp_data: dict[str, Any],
    pin_to_epcb_net: dict[str, str],
) -> dict[str, list[tuple[int, float, float, float, float, float]]]:
    fields = fp_data["pins"]["fields"]
    i_pname = fields.index("PIN_NAME")
    i_net = fields.index("NET_NAME")
    i_x = fields.index("PIN_X")
    i_y = fields.index("PIN_Y")
    i_layer = fields.index("LAYER")
    i_sx = fields.index("PAD_SIZEX") if "PAD_SIZEX" in fields else -1
    i_sy = fields.index("PAD_SIZEY") if "PAD_SIZEY" in fields else -1
    i_ang = fields.index("PAD_ANGLE") if "PAD_ANGLE" in fields else -1
    i_hole = fields.index("HOLE_SIZE") if "HOLE_SIZE" in fields else -1
    pads_by_net: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
    for row in fp_data["pins"]["rows"]:
        pname = str(row[i_pname] or "")
        fp_net = str(row[i_net] or "")
        net = pin_to_epcb_net.get(pname) or fp_net
        if not net:
            continue
        lay_s = str(row[i_layer] or "T").upper()
        hole = float(row[i_hole]) if i_hole >= 0 and row[i_hole] is not None else 0.0
        pl = 11 if (hole > 0.0 or lay_s not in ("T", "B")) else (1 if lay_s == "T" else 2)
        sx = float(row[i_sx]) if i_sx >= 0 and row[i_sx] is not None else 24.0
        sy = float(row[i_sy]) if i_sy >= 0 and row[i_sy] is not None else 24.0
        ang = float(row[i_ang]) if i_ang >= 0 and row[i_ang] is not None else 0.0
        pads_by_net[net].append((pl, float(row[i_x]), float(row[i_y]), sx, sy, ang))
    return pads_by_net


def pt_in_rot_pad(x: float, y: float, px: float, py: float, sx: float, sy: float, ang_deg: float, tol: float) -> bool:
    dx, dy = x - px, y - py
    if ang_deg:
        rad = math.radians(-ang_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        lx = dx * ca - dy * sa
        ly = dx * sa + dy * ca
    else:
        lx, ly = dx, dy
    return abs(lx) <= 0.5 * sx + tol and abs(ly) <= 0.5 * sy + tol


def analyze_epcb2_stubs(
    pcb_path: Path,
    snap_tol_mil: float = 1.5,
    fp_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    state, fps = parse_epcb2_state(pcb_path)
    comp_fp: dict[str, str] = {}
    comp_desig: dict[str, str] = {}
    pad_nets: dict[tuple[str, str], str] = {}
    for (t, eid), b in state.items():
        if not isinstance(b, dict):
            continue
        if t == "ATTR":
            pid = str(b.get("parentId") or "")
            k = b.get("key")
            if k == "Footprint":
                comp_fp[pid] = str(b.get("value", ""))
            elif k == "Designator":
                comp_desig[pid] = str(b.get("value", ""))
        elif t == "COMPONENT":
            attrs = b.get("attrs") or {}
            fp_id = str(b.get("footprintId") or attrs.get("Footprint") or "")
            if fp_id and str(eid) not in comp_fp:
                comp_fp[str(eid)] = fp_id
        elif t == "PAD_NET":
            # id is JSON string: '["PAD_NET", "<cid>", "<pnum>", "<padId>"]'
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

    pin_to_epcb_net: dict[str, str] = {}
    for (cid, pnum), net in pad_nets.items():
        desig = comp_desig.get(cid, "")
        if desig:
            pin_to_epcb_net[f"{desig}_{pnum}"] = net

    # Collect pads by (layerId, net): multi-layer pads (layerId == 11/12) cover all copper layers
    if fp_data is not None:
        pads_by_net = load_fp_pads(fp_data, pin_to_epcb_net)
    else:
        pads_by_net: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
        for (t, cid), c in state.items():
            if t != "COMPONENT" or not isinstance(c, dict):
                continue
            fp = fps.get(comp_fp.get(str(cid), ""))
            if not fp:
                continue
            cx, cy = float(c.get("x", 0.0)), float(c.get("y", 0.0))
            ang_c = float(c.get("angle", 0.0))
            ang = math.radians(ang_c)
            ca, sa = math.cos(ang), math.sin(ang)
            c_flip = c.get("layerId") == 2
            for (pt, _), p in fp["state"].items():
                if pt != "PAD" or not isinstance(p, dict):
                    continue
                pnum = str(p.get("num") or p.get("padNumber") or p.get("number") or "")
                net = pad_nets.get((str(cid), pnum), str(p.get("netName", "")))
                if not net:
                    continue
                px, py = float(p.get("centerX", 0.0)), float(p.get("centerY", 0.0))
                wx = cx + px * ca - py * sa
                wy = cy + px * sa + py * ca
                pl = int(p.get("layerId", 1))
                if pl in (1, 2) and c_flip:
                    pl = 2 if pl == 1 else 1
                dp = p.get("defaultPad") or {}
                w_mil = float(dp.get("width") or p.get("width") or 10.0)
                h_mil = float(dp.get("height") or p.get("height") or 10.0)
                p_ang = ang_c + float(p.get("padAngle") or 0.0)
                pads_by_net[net].append((pl, wx, wy, w_mil, h_mil, p_ang))

    vias_by_net: dict[str, list[tuple[str, float, float, float]]] = defaultdict(list)
    segs_by_layer_net: dict[tuple[int, str], list[tuple[str, float, float, float, float, float]]] = defaultdict(list)
    pours_by_layer_net: dict[tuple[int, str], list[tuple[float, float, float, float]]] = defaultdict(list)

    for (t, eid), obj in state.items():
        if not isinstance(obj, dict):
            continue
        if t == "LINE":
            net = str(obj.get("netName", ""))
            lay = int(obj.get("layerId", 0))
            if lay in (1, 2, 15, 16) and net:
                segs_by_layer_net[(lay, net)].append((
                    str(eid), float(obj["startX"]), float(obj["startY"]),
                    float(obj["endX"]), float(obj["endY"]), float(obj.get("width", 6.0)),
                ))
        elif t == "VIA":
            net = str(obj.get("netName", ""))
            if net:
                r = 0.5 * float(obj.get("viaDiameter", 23.622))
                vx = float(obj.get("centerX") if obj.get("centerX") is not None else obj.get("x", 0.0))
                vy = float(obj.get("centerY") if obj.get("centerY") is not None else obj.get("y", 0.0))
                vias_by_net[net].append((str(eid), vx, vy, r))
        elif t == "POUR":
            net = str(obj.get("netName", ""))
            lay = int(obj.get("layerId", 0))
            pts = obj.get("path") or []
            if lay in (1, 2, 15, 16) and net and pts:
                xs: list[float] = []
                ys: list[float] = []
                for sub in pts:
                    if isinstance(sub, (list, tuple)):
                        nums = [float(v) for v in sub if isinstance(v, (int, float))]
                        xs.extend(nums[0::2])
                        ys.extend(nums[1::2])
                if xs and ys:
                    pours_by_layer_net[(lay, net)].append((min(xs), min(ys), max(xs), max(ys)))

    def point_hits_pad_or_via_or_pour(lay: int, net: str, x: float, y: float) -> bool:
        for pl, px, py, sx, sy, pang in pads_by_net.get(net, []):
            if (pl == lay or pl not in (1, 2)) and pt_in_rot_pad(x, y, px, py, sx, sy, pang, snap_tol_mil):
                return True
        for _, vx, vy, vr in vias_by_net.get(net, []):
            if math.hypot(x - vx, y - vy) <= vr + snap_tol_mil:
                return True
        for x0, y0, x1, y1 in pours_by_layer_net.get((lay, net), []):
            if x0 - 2.0 <= x <= x1 + 2.0 and y0 - 2.0 <= y <= y1 + 2.0:
                return True
        return False

    dangling_stubs: list[dict[str, Any]] = []
    for (lay, net), segs in sorted(segs_by_layer_net.items()):
        for idx, (sid, x1, y1, x2, y2, w) in enumerate(segs):
            for end_x, end_y in ((x1, y1), (x2, y2)):
                if point_hits_pad_or_via_or_pour(lay, net, end_x, end_y):
                    continue
                connected = False
                for jdx, (_, ox1, oy1, ox2, oy2, ow) in enumerate(segs):
                    if jdx == idx:
                        continue
                    if pt_seg_dist(end_x, end_y, ox1, oy1, ox2, oy2) <= 0.5 * ow + snap_tol_mil:
                        connected = True
                        break
                if not connected:
                    dangling_stubs.append({
                        "layer": lay, "net": net, "segment_id": sid,
                        "x_mm": round(end_x * MIL_TO_MM, 3), "y_mm": round(end_y * MIL_TO_MM, 3),
                        "length_mm": round(math.hypot(x2 - x1, y2 - y1) * MIL_TO_MM, 3),
                    })

    dead_vias: list[dict[str, Any]] = []
    for net, vlist in sorted(vias_by_net.items()):
        for vid, vx, vy, vr in vlist:
            hit_layers = set()
            for lay in (1, 2, 15, 16):
                for _, x1, y1, x2, y2, ow in segs_by_layer_net.get((lay, net), []):
                    if pt_seg_dist(vx, vy, x1, y1, x2, y2) <= vr + 0.5 * ow + snap_tol_mil:
                        hit_layers.add(lay)
                        break
                if lay not in hit_layers:
                    for x0, y0, x1, y1 in pours_by_layer_net.get((lay, net), []):
                        if x0 <= vx <= x1 and y0 <= vy <= y1:
                            hit_layers.add(lay)
                            break
            if len(hit_layers) <= 1:
                for pl, px, py, sx, sy, pang in pads_by_net.get(net, []):
                    if pl in (1, 2) and pt_in_rot_pad(vx, vy, px, py, sx, sy, pang, vr + snap_tol_mil):
                        hit_layers.add(pl)
                    elif pl not in (1, 2) and pt_in_rot_pad(vx, vy, px, py, sx, sy, pang, vr + snap_tol_mil):
                        hit_layers.update((1, 2))
            if len(hit_layers) <= 1:
                dead_vias.append({
                    "via_id": vid, "net": net, "connected_layers": sorted(hit_layers),
                    "x_mm": round(vx * MIL_TO_MM, 3), "y_mm": round(vy * MIL_TO_MM, 3),
                })

    passed = len(dangling_stubs) == 0 and len(dead_vias) == 0
    return {
        "passed": passed,
        "counts": {"dangling_stubs": len(dangling_stubs), "dead_vias": len(dead_vias)},
        "dangling_stubs": dangling_stubs[:50],
        "dead_vias": dead_vias[:50],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pcb", type=Path, required=True, help="Native JLCEDA Pro .epcb2 file")
    ap.add_argument("--gerber", type=Path, help="Optional Gerber zip with FlyingProbeTesting.json for exact pads")
    ap.add_argument("--fp", type=Path, help="Optional FlyingProbeTesting.json for exact pads")
    ap.add_argument("--snap-tol-mil", type=float, default=1.5)
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()
    fp_data = None
    if args.gerber:
        with ZipFile(args.gerber) as zf:
            fp_name = [n for n in zf.namelist() if n.endswith("FlyingProbeTesting.json")][0]
            fp_data = json.loads(zf.read(fp_name).decode("utf-8"))
    elif args.fp:
        fp_data = json.loads(args.fp.read_text(encoding="utf-8"))
    report = analyze_epcb2_stubs(args.pcb, args.snap_tol_mil, fp_data=fp_data)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["passed"] and not args.report_only:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
