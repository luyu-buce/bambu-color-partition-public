"""Match physical print groups in an editable Bambu project to extrusion in its sliced plates."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

START = b"; start printing object, unique label id:"
STOP = b"; stop printing object,"
SURFACES = {b"Outer wall", b"Overhang wall", b"Top surface", b"Bottom surface",
            b"Bridge", b"External bridge"}
ARGUMENTS = re.compile(rb"([XYZEIJ])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))")


def metadata(node):
    return {x.get("key"): x.get("value") for x in node.findall("metadata") if x.get("key")}


def editable_inventory(path):
    with ZipFile(path) as archive:
        model = ET.fromstring(archive.read("3D/3dmodel.model"))
        config = ET.fromstring(archive.read("Metadata/model_settings.config"))
    objects = {obj.get("id"): obj for obj in config.findall("object")}
    groups = []
    for item in model.findall("{*}build/{*}item"):
        if item.get("printable", "1").lower() in {"0", "false"}:
            continue
        obj = objects[item.attrib["objectid"]]
        parts = Counter(p.get("subtype", "normal_part") for p in obj.findall("part"))
        # A mesh can be stored directly in its build object without child parts.
        if not parts:
            parts["normal_part"] = 1
        if parts["normal_part"]:
            groups.append({"name": metadata(obj).get("name", obj.attrib["id"]), "parts": dict(parts)})
    if not groups:
        raise ValueError(f"No printable model objects in {path}")
    return groups


def coordinate(current, argument, relative):
    if argument is None:
        return current
    if relative:
        return None if current is None else current + argument
    return argument


def witnesses(lines, labels):
    """Record one moving, positive model-surface extrusion for each actual Studio object label."""
    result = {}
    x = y = z = e = None
    relative_xyz = relative_e = False
    active = role = layer_z = tool = None
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if line.startswith(START):
            active = line[len(START):].strip().decode("ascii")
            role = None
            continue
        if line.startswith(STOP):
            active = role = None
            continue
        if line.startswith(b"; FEATURE:"):
            role = line.split(b":", 1)[1].strip()
            continue
        if line.startswith(b"; Z_HEIGHT:"):
            layer_z = float(line.split(b":", 1)[1].strip())
            continue
        command = line.split(b";", 1)[0].split(None, 1)
        if not command:
            continue
        op = command[0]
        if op in {b"G90", b"G91"}:
            relative_xyz = relative_e = op == b"G91"
            continue
        if op in {b"M82", b"M83"}:
            relative_e = op == b"M83"
            continue
        if op.startswith(b"T") and op[1:].isdigit():
            tool = int(op[1:])
            continue
        if op == b"G28":
            x = y = z = None
            continue
        if op == b"G20":
            raise ValueError("Inch units are unsupported")
        if op not in {b"G0", b"G1", b"G2", b"G3", b"G92"} or len(command) < 2:
            continue
        axes = {key: float(value) for key, value in ARGUMENTS.findall(command[1])}
        if op == b"G92":
            x = axes.get(b"X", x)
            y = axes.get(b"Y", y)
            z = axes.get(b"Z", z)
            e = axes.get(b"E", e)
            continue
        old_x, old_y, old_e = x, y, e
        x = coordinate(x, axes.get(b"X"), relative_xyz)
        y = coordinate(y, axes.get(b"Y"), relative_xyz)
        z = coordinate(z, axes.get(b"Z"), relative_xyz)
        e = coordinate(e, axes.get(b"E"), relative_e)
        if active not in labels or active in result or role not in SURFACES or b"E" not in axes:
            continue
        if not relative_e and old_e is None:
            continue
        feed = axes[b"E"] if relative_e else e - old_e
        if feed <= 0 or None in (old_x, old_y, x, y, z):
            continue
        moved = math.hypot(x - old_x, y - old_y) > 1e-7
        full_arc = op in {b"G2", b"G3"} and math.hypot(axes.get(b"I", 0), axes.get(b"J", 0)) > 1e-7
        if not moved and not full_arc:
            continue
        result[active] = {
            "line": number,
            "feature": role.decode("ascii"),
            "xy_mm": [x, y],
            "z_mm": z,
            "main_layer_z_mm": layer_z,
            "e_mm": round(feed, 7),
            "tool": tool,
        }
        if len(result) == len(labels):
            break
    return result


def read_slices(path):
    plates = []
    with ZipFile(path) as archive:
        members = set(archive.namelist())
        info = ET.fromstring(archive.read("Metadata/slice_info.config"))
        cfg = ET.fromstring(archive.read("Metadata/model_settings.config"))
        packed = {}
        for node in cfg.findall("plate"):
            fields = metadata(node)
            if fields.get("gcode_file"):
                packed[fields.get("plater_id")] = fields["gcode_file"].lstrip("/")
        for node in info.findall("plate"):
            fields = metadata(node)
            index = fields.get("index", "1")
            member = packed.get(index, f"Metadata/plate_{index}.gcode")
            if member not in members:
                continue
            objects = [obj for obj in node.findall("object")
                       if obj.get("skipped", "false").lower() not in {"true", "1"}]
            labels = {obj.attrib["identify_id"]: obj.attrib["name"] for obj in objects}
            if len(objects) != len(labels):
                raise ValueError(f"Duplicate object labels on plate {index} in {path}")
            if not labels:
                raise ValueError(f"Missing printable object labels on plate {index} in {path}")
            with archive.open(member) as stream:
                hits = witnesses(stream, labels)
            plates.append({
                "archive": str(path),
                "index": index,
                "seconds": fields.get("prediction"),
                "grams": fields.get("weight"),
                "outside": fields.get("outside"),
                "objects": [
                    {"name": name, "label": label, "extrusion": hits.get(label)}
                    for label, name in labels.items()
                ],
            })
    if not plates:
        raise ValueError(f"No indexed G-code plate in {path}")
    return plates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("editable", type=Path)
    parser.add_argument("sliced", nargs="+", type=Path, help="One complete sliced project or its plate files")
    options = parser.parse_args()
    try:
        groups = editable_inventory(options.editable)
        plates = [p for file in options.sliced for p in read_slices(file)]
    except (BadZipFile, ET.ParseError, KeyError, ValueError, OSError) as error:
        parser.exit(2, f"Group audit failed: {error}\n")
    expected = Counter(obj["name"] for obj in groups)
    printed = Counter(obj["name"] for plate in plates for obj in plate["objects"] if obj["extrusion"])
    missing = list((expected - printed).elements())
    extra = list((printed - expected).elements())
    unseen = [obj["name"] for plate in plates for obj in plate["objects"] if not obj["extrusion"]]
    outside = [p["index"] for p in plates if str(p["outside"]).lower() in {"true","1"}]
    report = {
        "editable": str(options.editable),
        "groups": groups,
        "plates": plates,
        "missing": missing,
        "extra": extra,
        "no_extrusion": unseen,
        "outside": outside,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(missing or extra or unseen or outside))


if __name__ == "__main__":
    raise SystemExit(main())
