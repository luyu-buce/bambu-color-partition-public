"""Probe one bed-space disk and one FEATURE at one Bambu Studio main-layer Z."""

import argparse
from collections import defaultdict
from contextlib import ExitStack
import json
import math
from pathlib import Path
import re
import sys
import zipfile


AXES = re.compile(rb"([XYZE])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))")


def inside_fraction(start, end, center, radius):
    """Fraction of a straight XY segment inside the disk."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return 0.0
    x, y = start[0] - center[0], start[1] - center[1]
    dot = x * dx + y * dy
    discriminant = dot * dot - length_sq * (x * x + y * y - radius * radius)
    if discriminant <= 0:
        return 0.0
    root = math.sqrt(discriminant)
    lo = max(0.0, (-dot - root) / length_sq)
    hi = min(1.0, (-dot + root) / length_sq)
    return max(0.0, hi - lo)


def scan(stream, args):
    positions = dict.fromkeys("XYZE")
    relative_xyz = False
    relative_e = False
    active = False
    feature = b""
    role = args.role.encode("ascii")
    tool = None
    blocks = 0
    totals = defaultdict(lambda: [0, 0.0, 0.0])
    for line in stream:
        line = line.strip()
        if line.startswith(b"; Z_HEIGHT:"):
            height = float(line.split(b":", 1)[1])
            active = abs(height - args.layer_z) < 0.00001
            blocks += int(active)
            feature = b""
            continue
        if line.startswith(b"; FEATURE:"):
            feature = line.split(b":", 1)[1].strip()
            continue
        command = line.partition(b";")[0].strip().split(None, 1)
        if not command:
            continue
        op = command[0]
        if op.startswith(b"T") and op[1:].isdigit():
            tool = int(op[1:])
            continue
        if op in (b"G90", b"G91"):
            relative_xyz = op == b"G91"
            relative_e = relative_xyz
            continue
        if op in (b"M82", b"M83"):
            relative_e = op == b"M83"
            continue
        if op == b"G20":
            raise ValueError("Inch units are unsupported")
        if op == b"G28":
            for axis in "XYZ":
                positions[axis] = None
            continue
        if op not in (b"G0", b"G1", b"G2", b"G3", b"G92") or len(command) < 2:
            continue
        words = {k.decode(): float(v) for k, v in AXES.findall(command[1])}
        if op == b"G92":
            if any(k in words for k in "XYZ"):
                raise ValueError("XYZ origin resets cannot be mapped to bed coordinates")
            positions.update(words)
            continue
        before = positions.copy()
        for axis, value in words.items():
            relative = relative_e if axis == "E" else relative_xyz
            if relative:
                positions[axis] = None if before[axis] is None else before[axis] + value
            else:
                positions[axis] = value
        if not active or feature != role or "E" not in words:
            continue
        if not relative_e and before["E"] is None:
            raise ValueError("Absolute E baseline missing for a probe move")
        feed = words["E"] if relative_e else words["E"] - before["E"]
        if feed <= 0:
            continue
        if op in (b"G2", b"G3"):
            raise ValueError("Arc extrusion in selected layer/role; use an arc-aware reader")
        if not {"X", "Y"}.intersection(words):
            continue
        start = (before["X"], before["Y"])
        end = (positions["X"], positions["Y"])
        if None in (*start, *end):
            raise ValueError("Unknown XY for a selected move")
        fraction = inside_fraction(start, end, args.xy, args.radius)
        if not fraction:
            continue
        if tool is None or positions["Z"] is None or before["Z"] != positions["Z"]:
            raise ValueError("An intersecting extrusion lacks a known tool or constant Z")
        row = totals[tool, round(positions["Z"], 6)]
        row[0] += 1
        row[1] += math.dist(start, end) * fraction
        row[2] += feed * fraction
    return blocks, [
        dict(tool=f"T{tool}", z_mm=z, segments=n, xy_mm=round(length, 6),
             feed_e_mm=round(feed, 8))
        for (tool, z), (n, length, feed) in sorted(totals.items())
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Bambu .gcode or sliced .3mf")
    parser.add_argument("--plate", type=int, default=1, help="One-based 3MF plate")
    parser.add_argument("--layer-z", type=float, required=True, help="Absolute main-layer top Z")
    parser.add_argument("--xy", nargs=2, type=float, required=True, metavar=("X", "Y"))
    parser.add_argument("--radius", type=float, required=True, help="Bed-space radius in mm")
    parser.add_argument("--role", required=True, help="Exact Bambu FEATURE, e.g. Outer wall")
    args = parser.parse_args()
    if args.plate < 1 or args.radius <= 0 or not all(map(math.isfinite, [args.layer_z, args.radius, *args.xy])):
        parser.error("Use finite coordinates, a positive radius and a positive plate number")
    try:
        with ExitStack() as stack:
            if args.file.suffix.lower() == ".3mf":
                archive = stack.enter_context(zipfile.ZipFile(args.file))
                stream = stack.enter_context(archive.open(f"Metadata/plate_{args.plate}.gcode"))
            else:
                stream = stack.enter_context(args.file.open("rb"))
            blocks, rows = scan(stream, args)
    except (KeyError, ValueError, OSError, zipfile.BadZipFile) as exc:
        parser.exit(2, f"Probe failed: {exc}\n")
    print(json.dumps({"matching_layer_blocks": blocks, "role": args.role, "hits": rows}, indent=2))
    return 0 if rows and blocks == 1 else 1


if __name__ == "__main__":
    sys.exit(main())
