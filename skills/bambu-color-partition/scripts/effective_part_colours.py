"""List the effective Bambu logical filament and its base recipe for each normal part."""
import argparse
import csv
import json
from pathlib import Path
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def fields(node):
    return {m.get("key"):m.get("value") for m in node.findall("metadata") if m.get("key")}


def row_for(recipe, index):
    colours = recipe["filament_colour"]
    if index < 1 or index > len(colours):
        return "", "", "", f"unresolved filament {index}"
    row = index-1
    mixed = recipe.get("filament_is_mixed",[])
    if row >= len(mixed) or str(mixed[row]).lower() not in {"1","true"}:
        return colours[row], str(index), "1", ""
    bases = recipe["filament_mixed_components"][row]
    ratios = recipe["filament_mixed_sublayer_ratios"][row]
    try:
        slots = [int(n) for n in bases.split(",")]
        shares = [float(n) for n in ratios.split(",")]
        valid = (len(slots)==len(shares) and all(1<=n<=len(colours) for n in slots)
                 and all(n>0 for n in shares) and abs(sum(shares)-1)<0.002)
    except (TypeError,ValueError):
        valid = False
    return colours[row], bases, ratios, "" if valid else "unresolved mix"


def inventory(path):
    with ZipFile(path) as archive:
        config = ET.fromstring(archive.read("Metadata/model_settings.config"))
        recipe = json.loads(archive.read("Metadata/project_settings.config"))
    for obj in config.findall("object"):
        group = fields(obj)
        for part in obj.findall("part"):
            if part.get("subtype","normal_part")!="normal_part":
                continue
            item = fields(part)
            setting = item.get("extruder")
            source = "part"
            if not setting or setting=="0":
                setting = group.get("extruder") or "0"
                source = "object"
            index = int(setting)
            preview, components, shares, error = row_for(recipe, index)
            yield {"group":group.get("name",obj.get("id")), "part":item.get("name",part.get("id")),
                   "logical":index,"assigned_on":source,"preview":preview,
                   "base_ids":components,"fractions":shares,"issue":error}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--csv",type=Path)
    args = parser.parse_args()
    rows = list(inventory(args.archive))
    if not rows:
        parser.error("Could not find any normal part in the project.")
    out = args.csv.open("w",encoding="utf-8-sig",newline="") if args.csv else sys.stdout
    try:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    finally:
        if args.csv:
            out.close()
    return int(any(r["issue"] for r in rows))


if __name__=="__main__":
    raise SystemExit(main())
