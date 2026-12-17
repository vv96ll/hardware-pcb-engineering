#!/usr/bin/env python3
"""Human-craftsmanship, polarity, silkscreen, and schematic readability gate (pure Python stdlib, MIT License).

Catches design & visual defects missed by electrical DRC:
1. 2-pin LED polarity reversal (anode on GND or cathode on power rail), cross-checked via .esch2 / .epcb2.
2. Silkscreen craftsmanship: upside-down (180/270 deg) designators, oversized text, overlaps, hidden IC/conn refs.
3. 2-layer copper pour balance (single-sided pour warpage/shielding risk).
4. Layout aesthetics: off-center primary edge connectors, array alignment jitter, mixed LED packages.
5. Schematic readability: wire-free exploded net-label dumps and text-over-pin/designator collisions.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

MIL_TO_MM = 0.0254
GND_NETS = {"GND", "PGND", "AGND", "DGND", "VSS"}
PWR_RAILS = {"3V3", "3V3_A", "3V3_TGT", "5V", "5V_SW", "VBUS", "VCC", "VDD", "VDDA", "1V8", "1V2", "2V5", "12V"}


def parse_docs(path: Path) -> list[dict[str, Any]]:
    dec = json.JSONDecoder()
    docs: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    with path.open(encoding="utf-8-sig", errors="ignore") as f:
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
            else:
                cur["state"][key] = dec.raw_decode(rest)[0]
    return docs


def parse_sch_led_pin_roles(sch_paths: list[Path]) -> dict[str, dict[str, str]]:
    """Return {designator: {'A': pin_num, 'K': pin_num}} from schematic SYMBOL Pin Name attrs."""
    roles: dict[str, dict[str, str]] = {}
    for sp in sch_paths:
        docs = parse_docs(sp)
        syms = {str(d["head"].get("uuid") or ""): d["state"] for d in docs if d["head"].get("docType") == "SYMBOL"}
        for d in docs:
            if d["head"].get("docType") != "SCH_PAGE":
                continue
            st = d["state"]
            attrs: dict[str, dict[str, Any]] = defaultdict(dict)
            for (t, _), b in st.items():
                if t == "ATTR" and isinstance(b, dict):
                    attrs[str(b.get("parentId") or "")][str(b.get("key") or "")] = b.get("value")
            for (t, cid), c in st.items():
                if t != "COMPONENT" or not isinstance(c, dict):
                    continue
                ca = attrs[str(cid)]
                des = str(ca.get("Designator") or "")
                sym_id = str(ca.get("Symbol") or "")
                sym_st = syms.get(sym_id)
                if not des or not sym_st:
                    continue
                stitle = str((sym_st.get(("META", "META")) or {}).get("title") or "")
                if not (des.upper().startswith("LED") or "LED" in stitle.upper() or "KT-" in stitle.upper()):
                    continue
                pattrs: dict[str, dict[str, str]] = defaultdict(dict)
                for (pt, _), pb in sym_st.items():
                    if pt == "ATTR" and isinstance(pb, dict):
                        pattrs[str(pb.get("parentId") or "")][str(pb.get("key") or "")] = str(pb.get("value") or "")
                ak: dict[str, str] = {}
                for (pt, peid), pb in sym_st.items():
                    if pt != "PIN":
                        continue
                    pa = pattrs[str(peid)]
                    pname = pa.get("Pin Name", "").strip().upper()
                    pnum = pa.get("Pin Number", "").strip()
                    if not pnum:
                        continue
                    if pname in ("A", "+", "ANODE"):
                        ak["A"] = pnum
                    elif pname in ("K", "-", "CATHODE"):
                        ak["K"] = pnum
                if "A" in ak and "K" in ak:
                    roles[des] = ak
    return roles


def infer_fp_led_polarity(fp_st: dict[Any, Any], ftitle: str) -> dict[str, str] | None:
    """Infer {'A': pnum, 'K': pnum} from PCB footprint silkscreen/doc polarity cues."""
    pads: list[tuple[str, float, float]] = []
    for (pt, _), p in fp_st.items():
        if pt == "PAD" and isinstance(p, dict):
            pnum = str(p.get("num") or p.get("padNumber") or p.get("number") or "")
            if pnum:
                pads.append((pnum, float(p.get("centerX", 0.0)), float(p.get("centerY", 0.0))))
    if len(pads) != 2:
        return None
    u = ftitle.upper()
    # EasyEDA LCSC convention:
    # - *-R-RD (reversed cathode-left / anode-right, Pin 1 at +X, Pin 2 at -X): Pin 1 = A, Pin 2 = K
    # - *-RD (standard cathode-left Pin 1 at -X, anode-right Pin 2 at +X): Pin 1 = K, Pin 2 = A
    p_pos = max(pads, key=lambda x: x[1])
    p_neg = min(pads, key=lambda x: x[1])
    if "-R-RD" in u:
        return {"A": p_pos[0], "K": p_neg[0]}
    if "-RD" in u:
        return {"K": p_neg[0], "A": p_pos[0]}
    # Check silkscreen chamfered corner or diode bar on layer 3
    polys_l3 = [b.get("path") for (pt, _), b in fp_st.items() if pt == "POLY" and isinstance(b, dict) and b.get("layerId") == 3]
    if polys_l3:
        # Chamfered silkscreen points or diode arrow: Pin 1 is usually K unless reversed
        return {"K": pads[0][0], "A": pads[1][0]} if pads[0][0] == "1" else None
    return None


def led_package_code(ftitle: str) -> str:
    m = re.search(r"(0402|0603|0805|1206|L1\.6-W0\.8|L2\.0-W1\.2|L1\.0-W0\.5)", ftitle.upper())
    if not m:
        return ftitle
    tok = m.group(1)
    return {"L1.6-W0.8": "0603", "L2.0-W1.2": "0805", "L1.0-W0.5": "0402"}.get(tok, tok)


def oriented_bbox(cx: float, cy: float, w: float, h: float, ang_deg: float) -> tuple[float, float, float, float]:
    rad = math.radians(ang_deg)
    ca, sa = abs(math.cos(rad)), abs(math.sin(rad))
    bw = w * ca + h * sa
    bh = w * sa + h * ca
    return (cx - 0.5 * bw, cy - 0.5 * bh, cx + 0.5 * bw, cy + 0.5 * bh)


def analyze_pcb_craftsmanship(
    pcb_path: Path,
    sch_paths: list[Path],
    max_desig_mil: float = 35.0,
    allow_single_side_pour: bool = False,
) -> dict[str, Any]:
    docs = parse_docs(pcb_path)
    pcb = [d for d in docs if d["head"].get("docType") == "PCB"][0]["state"]
    fps = {str(d["head"].get("uuid") or ""): d["state"] for d in docs if d["head"].get("docType") == "FOOTPRINT"}
    sch_led_roles = parse_sch_led_pin_roles(sch_paths) if sch_paths else {}

    comp_desig: dict[str, str] = {}
    comp_fp: dict[str, str] = {}
    desig_attrs: list[dict[str, Any]] = []
    pad_nets: dict[tuple[str, str], str] = {}
    outline_xs: list[float] = []
    outline_ys: list[float] = []
    pour_layers: set[int] = set()
    inner_copper = False

    for (t, eid), b in pcb.items():
        if not isinstance(b, dict):
            continue
        if t == "LAYER" and int(b.get("layerId", 0)) in (15, 16) and b.get("use"):
            inner_copper = True
        elif t == "ATTR":
            pid = str(b.get("parentId") or "")
            k = b.get("key")
            if k == "Designator":
                comp_desig[pid] = str(b.get("value") or "")
                desig_attrs.append(b)
            elif k == "Footprint":
                comp_fp[pid] = str(b.get("value") or "")
        elif t == "PAD_NET" and isinstance(eid, str) and eid.startswith("["):
            parts = json.loads(eid)
            if len(parts) >= 3 and b.get("padNet"):
                pad_nets[(str(parts[1]), str(parts[2]))] = str(b["padNet"])
        elif t == "POUR":
            lay = int(b.get("layerId", 0))
            if lay in (1, 2, 15, 16):
                pour_layers.add(lay)
            if lay in (15, 16):
                inner_copper = True
        elif t == "LINE":
            lay = int(b.get("layerId", 0))
            if lay in (15, 16):
                inner_copper = True
            elif lay == 11:
                outline_xs.extend([float(b["startX"]) * MIL_TO_MM, float(b["endX"]) * MIL_TO_MM])
                outline_ys.extend([float(b["startY"]) * MIL_TO_MM, float(b["endY"]) * MIL_TO_MM])
        elif t == "POLY" and int(b.get("layerId", 0)) == 11:
            nums = [float(v) * MIL_TO_MM for v in (b.get("path") or []) if isinstance(v, (int, float))]
            outline_xs.extend(nums[0::2])
            outline_ys.extend(nums[1::2])

    detected_layers = 4 if inner_copper else 2
    x_center = 0.5 * (min(outline_xs) + max(outline_xs)) if outline_xs else None

    # Build component map
    comps: dict[str, dict[str, Any]] = {}
    for (t, cid), c in pcb.items():
        if t != "COMPONENT" or not isinstance(c, dict):
            continue
        cid_s = str(cid)
        des = comp_desig.get(cid_s, "")
        fp_id = comp_fp.get(cid_s, "")
        fp_st = fps.get(fp_id, {})
        ftitle = str((fp_st.get(("META", "META")) or {}).get("title") or "")
        comps[cid_s] = {
            "cid": cid_s, "des": des, "ftitle": ftitle, "fp_st": fp_st,
            "x_mm": float(c.get("x", 0.0)) * MIL_TO_MM,
            "y_mm": float(c.get("y", 0.0)) * MIL_TO_MM,
            "angle": float(c.get("angle", 0.0)),
            "layer": int(c.get("layerId", 1)),
        }

    # 1. 2-Pin LED Polarity Gate
    reversed_leds: list[dict[str, Any]] = []
    led_pkgs: dict[str, str] = {}
    for cid_s, comp in sorted(comps.items(), key=lambda kv: kv[1]["des"]):
        des = comp["des"]
        ftitle = comp["ftitle"]
        is_led = bool(re.match(r"^LED", des.upper())) or "LED" in ftitle.upper() or "KT-" in ftitle.upper()
        if not is_led:
            continue
        led_pkgs[des] = led_package_code(ftitle)
        roles = sch_led_roles.get(des) or infer_fp_led_polarity(comp["fp_st"], ftitle)
        if not roles:
            continue
        a_net = pad_nets.get((cid_s, roles["A"]), "")
        k_net = pad_nets.get((cid_s, roles["K"]), "")
        if not a_net and not k_net:
            continue
        a_up, k_up = a_net.upper(), k_net.upper()
        if (a_up in GND_NETS and k_up not in GND_NETS) or (k_up in PWR_RAILS and a_up not in PWR_RAILS):
            reversed_leds.append({
                "designator": des, "footprint": ftitle,
                "anode_pin": roles["A"], "anode_net": a_net,
                "cathode_pin": roles["K"], "cathode_net": k_net,
                "reason": "anode_on_gnd_or_cathode_on_power",
            })

    # 2. Silkscreen Craftsmanship Gate
    upside_down_designators: list[dict[str, Any]] = []
    oversized_designators: list[dict[str, Any]] = []
    hidden_ic_or_conn: list[str] = []
    vis_boxes: list[tuple[str, int, tuple[float, float, float, float]]] = []

    for b in desig_attrs:
        val = str(b.get("value") or "")
        pid = str(b.get("parentId") or "")
        comp = comps.get(pid)
        vis = bool(b.get("valueVisible", True))
        if not vis:
            if re.match(r"^(U|J)[0-9_]", val.upper()):
                hidden_ic_or_conn.append(val)
            continue
        lay = int(b.get("layerId", 3))
        if lay not in (3, 4):
            continue
        comp_ang = comp["angle"] if comp else 0.0
        attr_ang = float(b.get("angle") if b.get("angle") is not None else (b.get("rotation") or 0.0))
        eff_ang = (comp_ang + attr_ang) % 360.0
        if 135.0 <= eff_ang < 315.0:
            upside_down_designators.append({"designator": val, "effective_angle_deg": round(eff_ang, 1)})
        f_mil = float(b.get("fontSize") or 0.0)
        if f_mil > max_desig_mil:
            oversized_designators.append({"designator": val, "font_mil": round(f_mil, 1), "limit_mil": max_desig_mil})
        h_mm = max(0.4, f_mil * MIL_TO_MM)
        w_mm = max(0.6, len(val) * h_mm * 0.62)
        ax = float(b.get("x") or 0.0) * MIL_TO_MM
        ay = float(b.get("y") or 0.0) * MIL_TO_MM
        vis_boxes.append((val, lay, oriented_bbox(ax, ay, w_mm, h_mm, eff_ang)))

    designator_overlaps: list[dict[str, Any]] = []
    for i in range(len(vis_boxes)):
        v1, l1, b1 = vis_boxes[i]
        for j in range(i + 1, len(vis_boxes)):
            v2, l2, b2 = vis_boxes[j]
            if l1 != l2:
                continue
            if b1[0] < b2[2] and b1[2] > b2[0] and b1[1] < b2[3] and b1[3] > b2[1]:
                designator_overlaps.append({"a": v1, "b": v2, "layer": l1})

    # 3. 2-Layer Copper Balance Gate
    single_side_copper_pour = (
        detected_layers == 2
        and not allow_single_side_pour
        and ((1 in pour_layers) != (2 in pour_layers))
    )

    # 4. Layout Aesthetics: off-center primary USB, array jitter, mixed LED packages
    near_center_offset_connectors: list[dict[str, Any]] = []
    if x_center is not None:
        for comp in comps.values():
            des = comp["des"]
            ft = comp["ftitle"].upper()
            if ("TYPE-C" in ft or des.upper() == "J_USB") and not des.upper().endswith("_INT"):
                dx = comp["x_mm"] - x_center
                if 0.5 < abs(dx) < 5.0:
                    near_center_offset_connectors.append({
                        "designator": des, "x_mm": round(comp["x_mm"], 2),
                        "board_center_x_mm": round(x_center, 2), "offset_mm": round(dx, 2),
                    })

    families: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for comp in comps.values():
        m = re.match(r"^([A-Za-z_]+?)(\d+)$", comp["des"])
        if m:
            families[m.group(1)].append(comp)

    array_alignment_jitter: list[dict[str, Any]] = []
    for fam, members in sorted(families.items()):
        if len(members) < 3:
            continue
        xs = [m["x_mm"] for m in members]
        ys = [m["y_mm"] for m in members]
        if max(xs) - min(xs) < 2.5 and max(ys) - min(ys) > 2.5:
            med_x = statistics.median(xs)
            for m in members:
                if abs(m["x_mm"] - med_x) > 0.15:
                    array_alignment_jitter.append({
                        "family": fam, "designator": m["des"], "axis": "X",
                        "coord_mm": round(m["x_mm"], 2), "median_mm": round(med_x, 2),
                    })
        elif max(ys) - min(ys) < 2.5 and max(xs) - min(xs) > 2.5:
            med_y = statistics.median(ys)
            for m in members:
                if abs(m["y_mm"] - med_y) > 0.15:
                    array_alignment_jitter.append({
                        "family": fam, "designator": m["des"], "axis": "Y",
                        "coord_mm": round(m["y_mm"], 2), "median_mm": round(med_y, 2),
                    })

    mixed_led_packages = len(set(led_pkgs.values())) > 1

    return {
        "detected_layers": detected_layers,
        "pour_layers": sorted(pour_layers),
        "reversed_leds": reversed_leds,
        "upside_down_designators": upside_down_designators,
        "oversized_designators": oversized_designators,
        "designator_overlaps": designator_overlaps,
        "hidden_ic_or_conn_designators": hidden_ic_or_conn,
        "single_side_copper_pour": single_side_copper_pour,
        "near_center_offset_connectors": near_center_offset_connectors,
        "array_alignment_jitter": array_alignment_jitter,
        "mixed_led_packages": {"mixed": mixed_led_packages, "packages": led_pkgs},
    }


def analyze_schematic_readability(sch_paths: list[Path]) -> dict[str, Any]:
    wire_free_sheets: list[dict[str, Any]] = []
    schematic_text_overlaps: list[dict[str, Any]] = []

    for sp in sch_paths:
        docs = parse_docs(sp)
        syms = {str(d["head"].get("uuid") or ""): d["state"] for d in docs if d["head"].get("docType") == "SYMBOL"}
        for d in docs:
            if d["head"].get("docType") != "SCH_PAGE":
                continue
            st = d["state"]
            attrs_by_parent: dict[str, dict[str, Any]] = defaultdict(dict)
            for (t, _), b in st.items():
                if t == "ATTR" and isinstance(b, dict):
                    attrs_by_parent[str(b.get("parentId") or "")][str(b.get("key") or "")] = b

            # Map line groups & endpoints to see if LINEs actually connect >=2 distinct components
            non_power_comps = 0
            power_gnd_symbols = 0
            pin_world_pts: list[tuple[str, float, float]] = []
            desig_boxes: list[tuple[str, float, float, float, float]] = []
            netlabel_boxes: list[tuple[str, float, float, float, float]] = []

            for (t, eid), b in st.items():
                if t == "COMPONENT" and isinstance(b, dict):
                    cid = str(eid)
                    ca = attrs_by_parent[cid]
                    des = str((ca.get("Designator") or {}).get("value") or "")
                    sym_id = str((ca.get("Symbol") or {}).get("value") or "")
                    sym_st = syms.get(sym_id, {})
                    stitle = str((sym_st.get(("META", "META")) or {}).get("title") or "")
                    cx, cy = float(b.get("x", 0.0)), float(b.get("y", 0.0))
                    rot = float(b.get("rotation", 0.0))
                    ang = math.radians(rot)
                    ca_r, sa_r = math.cos(ang), math.sin(ang)
                    is_pwr = ("GND" in stitle.upper() or "VCC" in stitle.upper() or "POWER" in stitle.upper()
                              or des.upper().startswith(("GND", "PWR", "VCC")))
                    if is_pwr:
                        power_gnd_symbols += 1
                    else:
                        non_power_comps += 1
                    for (pt, _), pb in sym_st.items():
                        if pt == "PIN" and isinstance(pb, dict):
                            px, py = float(pb.get("x", 0.0)), float(pb.get("y", 0.0))
                            wx = cx + px * ca_r - py * sa_r
                            wy = cy + px * sa_r + py * ca_r
                            pin_world_pts.append((cid, wx, wy))
                    da = ca.get("Designator")
                    if da and da.get("valueVisible", True) and da.get("x") is not None and da.get("y") is not None:
                        dx, dy = float(da["x"]), float(da["y"])
                        w = max(12.0, len(des) * 7.0)
                        desig_boxes.append((des, dx - w / 2, dy - 5.0, dx + w / 2, dy + 5.0))
                elif t == "ATTR" and isinstance(b, dict) and b.get("key") == "Net" and b.get("valueVisible", True):
                    if b.get("x") is not None and b.get("y") is not None:
                        val = str(b.get("value") or "")
                        nx, ny = float(b["x"]), float(b["y"])
                        w = max(12.0, len(val) * 6.5)
                        netlabel_boxes.append((val, nx - w / 2, ny - 5.0, nx + w / 2, ny + 5.0))

            # Build connected components of LINE segments by lineGroup & endpoint proximity
            adj: dict[tuple[int, int], set[tuple[int, int]]] = defaultdict(set)
            line_segs: list[tuple[tuple[int, int], tuple[int, int]]] = []
            for (t, _), b in st.items():
                if t == "LINE" and isinstance(b, dict):
                    p1 = (int(round(float(b["startX"]))), int(round(float(b["startY"]))))
                    p2 = (int(round(float(b["endX"]))), int(round(float(b["endY"]))))
                    line_segs.append((p1, p2))
                    adj[p1].add(p2)
                    adj[p2].add(p1)

            comp_id_map: dict[tuple[int, int], int] = {}
            cur_id = 0
            for pt in adj:
                if pt in comp_id_map:
                    continue
                stack = [pt]
                comp_id_map[pt] = cur_id
                while stack:
                    u = stack.pop()
                    for v in adj[u]:
                        if v not in comp_id_map:
                            comp_id_map[v] = cur_id
                            stack.append(v)
                cur_id += 1

            pins_per_net_graph: dict[int, set[str]] = defaultdict(set)
            for cid, px, py in pin_world_pts:
                pt = (int(round(px)), int(round(py)))
                if pt in comp_id_map:
                    pins_per_net_graph[comp_id_map[pt]].add(cid)
            multi_comp_wires = sum(1 for cids in pins_per_net_graph.values() if len(cids) >= 2)
            total_wire_groups = len(pins_per_net_graph)
            wired_ratio = (multi_comp_wires / total_wire_groups) if total_wire_groups > 0 else 0.0

            if non_power_comps >= 8 and (wired_ratio < 0.25 or power_gnd_symbols == 0):
                wire_free_sheets.append({
                    "sheet": sp.name,
                    "non_power_components": non_power_comps,
                    "power_gnd_symbols": power_gnd_symbols,
                    "wire_groups_connecting_2plus_parts": multi_comp_wires,
                    "total_wire_groups": total_wire_groups,
                    "direct_wired_ratio": round(wired_ratio, 3),
                })

            for nval, nx0, ny0, nx1, ny1 in netlabel_boxes:
                for des, dx0, dy0, dx1, dy1 in desig_boxes:
                    if nx0 < dx1 and nx1 > dx0 and ny0 < dy1 and ny1 > dy0:
                        schematic_text_overlaps.append({"sheet": sp.name, "net_label": nval, "designator": des})

    return {
        "wire_free_sheets": wire_free_sheets,
        "schematic_text_overlaps": schematic_text_overlaps,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pcb", type=Path, required=True)
    ap.add_argument("--sch-dir", type=Path, help="Directory containing .esch2 schematic sheets")
    ap.add_argument("--sch", type=Path, nargs="*", default=[], help="Explicit .esch2 paths")
    ap.add_argument("--max-desig-mil", type=float, default=35.0)
    ap.add_argument("--allow-single-side-pour", action="store_true")
    ap.add_argument("--strict-aesthetics", action="store_true", help="Fail on advisory layout/mixed-package checks too")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    sch_paths = list(args.sch)
    if args.sch_dir and args.sch_dir.is_dir():
        sch_paths.extend(sorted(args.sch_dir.glob("*.esch2")))

    pcb_rep = analyze_pcb_craftsmanship(args.pcb, sch_paths, args.max_desig_mil, args.allow_single_side_pour)
    sch_rep = analyze_schematic_readability(sch_paths) if sch_paths else {"wire_free_sheets": [], "schematic_text_overlaps": []}

    blocking_fails = (
        len(pcb_rep["reversed_leds"]) > 0
        or len(pcb_rep["upside_down_designators"]) > 0
        or len(pcb_rep["oversized_designators"]) > 0
        or len(pcb_rep["designator_overlaps"]) > 0
        or len(pcb_rep["hidden_ic_or_conn_designators"]) > 0
        or pcb_rep["single_side_copper_pour"]
        or len(sch_rep["wire_free_sheets"]) > 0
    )
    advisory_fails = (
        len(pcb_rep["near_center_offset_connectors"]) > 0
        or len(pcb_rep["array_alignment_jitter"]) > 0
        or pcb_rep["mixed_led_packages"]["mixed"]
        or len(sch_rep["schematic_text_overlaps"]) > 0
    )
    passed = not blocking_fails and (not args.strict_aesthetics or not advisory_fails)

    out = {
        "passed": passed,
        "counts": {
            "reversed_leds": len(pcb_rep["reversed_leds"]),
            "upside_down_designators": len(pcb_rep["upside_down_designators"]),
            "oversized_designators": len(pcb_rep["oversized_designators"]),
            "designator_overlaps": len(pcb_rep["designator_overlaps"]),
            "hidden_ic_or_conn_designators": len(pcb_rep["hidden_ic_or_conn_designators"]),
            "single_side_copper_pour": 1 if pcb_rep["single_side_copper_pour"] else 0,
            "near_center_offset_connectors": len(pcb_rep["near_center_offset_connectors"]),
            "array_alignment_jitter": len(pcb_rep["array_alignment_jitter"]),
            "mixed_led_packages": 1 if pcb_rep["mixed_led_packages"]["mixed"] else 0,
            "wire_free_sheets": len(sch_rep["wire_free_sheets"]),
            "schematic_text_overlaps": len(sch_rep["schematic_text_overlaps"]),
        },
        **pcb_rep,
        **sch_rep,
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))
    if not passed and not args.report_only:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
