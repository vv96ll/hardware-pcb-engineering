#!/usr/bin/env python3
"""CPL origin, side, and rotation geometry auditor (pure Python stdlib, MIT License).

Compares JLCPCB / JLCEDA Pro CPL pick-and-place CSV entries against physical
pad geometry in FlyingProbeTesting.json (or Gerber.zip) with SHA-256 provenance.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any
from zipfile import ZipFile

MIL_TO_MM = 0.0254


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_coord(val: str) -> float:
    s = val.strip().lower()
    if s.endswith("mm"):
        s = s[:-2].strip()
    return float(s)


def load_cpl(cpl_path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with cpl_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            des = (r.get("Designator") or "").strip()
            if not des:
                continue
            mx = r.get("Mid X") or r.get("Center-X(mm)") or r.get("X") or "0"
            my = r.get("Mid Y") or r.get("Center-Y(mm)") or r.get("Y") or "0"
            rot = r.get("Rotation") or r.get("Rot") or "0"
            lay = (r.get("Layer") or "").strip()
            rows.append({
                "designator": des,
                "x_mm": parse_coord(mx),
                "y_mm": parse_coord(my),
                "layer": lay,
                "rotation": float(rot),
            })
    return rows


def load_pad_groups(fp_data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    fields = fp_data["pins"]["fields"]
    i_name = fields.index("PIN_NAME")
    i_x = fields.index("PIN_X")
    i_y = fields.index("PIN_Y")
    i_layer = fields.index("LAYER")
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in fp_data["pins"]["rows"]:
        pname = str(row[i_name] or "")
        if "_" not in pname:
            continue
        ref, _ = pname.rsplit("_", 1)
        groups[ref].append({
            "x_mm": float(row[i_x]) * MIL_TO_MM,
            "y_mm": float(row[i_y]) * MIL_TO_MM,
            "layer": str(row[i_layer] or "T").upper(),
        })
    return groups


def audit_cpl(
    cpl_rows: list[dict[str, Any]],
    pad_groups: dict[str, list[dict[str, Any]]],
    tol_mm: float = 0.10,
    ignore_refs: set[str] | None = None,
) -> dict[str, Any]:
    ignore = ignore_refs or set()
    layer_mismatches: list[dict[str, Any]] = []
    missing_in_pads: list[str] = []
    two_pin_offsets: list[dict[str, Any]] = []
    multi_pin_offsets: list[dict[str, Any]] = []
    rotation_axis_warnings: list[dict[str, Any]] = []

    for c in cpl_rows:
        des = c["designator"]
        if des in ignore:
            continue
        pads = pad_groups.get(des)
        if not pads:
            missing_in_pads.append(des)
            continue

        # Check layer consistency (T/Top vs B/Bottom)
        pad_layers = {p["layer"] for p in pads if p["layer"] in ("T", "B")}
        c_lay = "T" if c["layer"].lower().startswith("t") else ("B" if c["layer"].lower().startswith("b") else c["layer"])
        if pad_layers and c_lay not in pad_layers:
            layer_mismatches.append({"designator": des, "cpl_layer": c["layer"], "pad_layers": sorted(pad_layers)})

        # Pad bbox centroid
        xs = [p["x_mm"] for p in pads]
        ys = [p["y_mm"] for p in pads]
        cx = 0.5 * (min(xs) + max(xs))
        cy = 0.5 * (min(ys) + max(ys))
        off = math.hypot(c["x_mm"] - cx, c["y_mm"] - cy)

        if len(pads) == 2:
            if off > tol_mm:
                two_pin_offsets.append({
                    "designator": des, "offset_mm": round(off, 4),
                    "cpl_xy": [round(c["x_mm"], 3), round(c["y_mm"], 3)],
                    "pad_bbox_center": [round(cx, 3), round(cy, 3)],
                })
            # Check 2-pin axis vs CPL rotation modulo 180 (horizontal pads should be 0/180 or vertical 90/270)
            dx = pads[1]["x_mm"] - pads[0]["x_mm"]
            dy = pads[1]["y_mm"] - pads[0]["y_mm"]
            if math.hypot(dx, dy) > 0.2:
                axis_deg = abs(math.degrees(math.atan2(dy, dx))) % 180.0
                rot_mod = abs(c["rotation"]) % 180.0
                # Most 0402/0603/0805 footprints align 0 deg with horizontal axis (or 90 deg with vertical)
                diff = min(abs(axis_deg - rot_mod), 180.0 - abs(axis_deg - rot_mod))
                if 20.0 < diff < 70.0:
                    rotation_axis_warnings.append({
                        "designator": des, "pad_axis_deg": round(axis_deg, 1), "cpl_rotation": c["rotation"],
                    })
        elif off > max(tol_mm, 1.0):
            # Multi-pin connectors/QFNs with asymmetric tabs can legitimately differ slightly, flag >1.0 mm
            multi_pin_offsets.append({
                "designator": des, "pins": len(pads), "offset_mm": round(off, 3),
                "cpl_xy": [round(c["x_mm"], 3), round(c["y_mm"], 3)],
                "pad_bbox_center": [round(cx, 3), round(cy, 3)],
            })

    passed = (len(missing_in_pads) == 0 and len(layer_mismatches) == 0 and len(two_pin_offsets) == 0)
    return {
        "passed": passed,
        "cpl_count": len(cpl_rows),
        "tol_mm": tol_mm,
        "counts": {
            "missing_in_pads": len(missing_in_pads),
            "layer_mismatches": len(layer_mismatches),
            "two_pin_centroid_gt_tol": len(two_pin_offsets),
            "multi_pin_centroid_gt_1mm": len(multi_pin_offsets),
            "rotation_axis_warnings": len(rotation_axis_warnings),
        },
        "missing_in_pads": missing_in_pads,
        "layer_mismatches": layer_mismatches,
        "two_pin_offsets": two_pin_offsets[:20],
        "multi_pin_offsets_advisory": multi_pin_offsets[:20],
        "rotation_axis_warnings": rotation_axis_warnings[:20],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cpl", type=Path, required=True)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--gerber", type=Path)
    src.add_argument("--fp", type=Path)
    ap.add_argument("--tol-mm", type=float, default=0.10)
    ap.add_argument("--ignore", type=str, default="", help="Comma-separated designators to ignore")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    cpl_rows = load_cpl(args.cpl)
    if args.gerber:
        src_sha = sha256_file(args.gerber)
        with ZipFile(args.gerber) as zf:
            fp_name = [n for n in zf.namelist() if n.endswith("FlyingProbeTesting.json")][0]
            pad_groups = load_pad_groups(json.loads(zf.read(fp_name).decode("utf-8")))
    else:
        src_sha = sha256_file(args.fp)
        pad_groups = load_pad_groups(json.loads(args.fp.read_text(encoding="utf-8")))

    ignore_set = {x.strip() for x in args.ignore.split(",") if x.strip()}
    report = audit_cpl(cpl_rows, pad_groups, args.tol_mm, ignore_set)
    report["provenance"] = {"cpl_sha256": sha256_file(args.cpl), "geometry_sha256": src_sha}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["passed"] and not args.report_only:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
