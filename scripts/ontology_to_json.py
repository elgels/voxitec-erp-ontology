"""
ontology_to_json.py - Convert the ontology spreadsheet (.xlsx) into JSON.

Reads the workbook downloaded from the "Voxitec Business Ontology" Sheet and writes:
  ontology_vN.json  - the full ontology (one section per tab), for the engine and the AI agent
  graph.json        - nodes and edges for React Flow

Before writing, it runs the ontology (model) rules VR-O01 to VR-O05, and VR-O07/VR-O08
when --data points at the CSV folder. Errors stop the conversion.

Usage (from the repository's main folder):
    python scripts/ontology_to_json.py --xlsx ontology/voxitec_ontology_v1.xlsx --data data/raw --out ontology
    python scripts/ontology_to_json.py --xlsx ontology/voxitec_ontology_v1.xlsx --out ontology --allow-errors

Node positions for the graph come from ontology/layout.json when it exists; objects missing
from it (for example a newly added one) are placed automatically in a row underneath.

Requires: pip install pandas openpyxl
(openpyxl lets pandas read .xlsx files)
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

TABS = {  # tab name -> JSON section
    "Datasets": "datasets",
    "Object Types": "object_types",
    "Properties": "properties",
    "Relationships": "relationships",
    "Validation Rules": "validation_rules",
    "Actions": "actions",
    "Functions": "functions",
    "Versions": "versions",
}
LIST_COLUMNS = {  # cells holding comma-separated lists -> JSON arrays
    "validation_rules": ["properties"],
    "actions": ["parameters", "related_rules"],
    "functions": ["inputs", "used_by"],
}
EVIDENCE_COLUMNS = ["key_uniqueness_pct", "match_rate_pct", "name_match", "type_match", "min_children",
                    "avg_children", "max_children", "parents_with_children_pct", "confidence", "evidence"]
INT_COLUMNS = {"row_count", "column_count", "version_added", "version", "min_children", "max_children"}


# ---------------------------------------------------------------- reading


def split_list(text):
    """Split 'a, b (c, d), e' at top-level commas only."""
    if text is None:
        return []
    items, depth, cur = [], 0, ""
    for ch in str(text):
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            items.append(cur.strip()); cur = ""
        else:
            cur += ch
    items.append(cur.strip())
    return [i for i in items if i]


def clean(value, column):
    """Spreadsheet cell -> JSON value."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None
        if value.upper() in ("TRUE", "FALSE"):
            return value.upper() == "TRUE"
    if hasattr(value, "item"):          # numpy number -> python number
        value = value.item()
    if isinstance(value, float) and column in INT_COLUMNS and value.is_integer():
        return int(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.strftime("%Y-%m-%d")
    return value


def read_workbook(path):
    sections = {}
    for tab, section in TABS.items():
        df = pd.read_excel(path, sheet_name=tab, dtype=object)
        df = df.dropna(how="all")
        rows = []
        for record in df.to_dict("records"):
            item = {col: clean(val, col) for col, val in record.items() if not str(col).startswith("Unnamed")}
            for col in LIST_COLUMNS.get(section, []):
                if col in item:
                    item[col] = split_list(item[col])
            rows.append(item)
        sections[section] = rows
    return sections


# ---------------------------------------------------------------- shaping


def shape(sections):
    datasets = {d["dataset_id"]: d for d in sections["datasets"]}
    # relationships: keep the definition at the top, move observations under "evidence"
    rels = []
    for r in sections["relationships"]:
        ev = {c: r.pop(c) for c in EVIDENCE_COLUMNS if c in r}
        obj = {o["object_id"]: o for o in sections["object_types"]}
        used = [obj.get(r["from_object_id"], {}).get("source_dataset_id"), obj.get(r["to_object_id"], {}).get("source_dataset_id")]
        used = [u for u in used if u]
        observed = {"datasets": used}
        periods = [datasets[u].get("period") for u in used if datasets[u].get("period")]
        if periods:
            observed["period"] = periods[0] if len(set(periods)) == 1 else periods
        ev = {"observed_on": observed, **ev}
        r["evidence"] = ev
        rels.append(r)
    sections["relationships"] = rels
    latest = max(sections["versions"], key=lambda v: v["version"])
    header = {"name": "Voxitec Business Ontology", "version": latest["version"], "status": latest["status"],
              "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return {"ontology": header, **sections}


# ---------------------------------------------------------------- model rules


def check_model(o, data_dir=None):
    errors, warnings = [], []
    objs = {x["object_id"]: x for x in o["object_types"]}
    props = {p["property_id"]: p for p in o["properties"]}
    for tab, key in [("datasets", "dataset_id"), ("object_types", "object_id"), ("properties", "property_id"),
                     ("relationships", "relationship_id"), ("validation_rules", "rule_id"), ("actions", "action_id"),
                     ("functions", "function_id")]:
        ids = [x[key] for x in o[tab]]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            errors.append(f"Duplicate {key} in {tab}: {sorted(dupes)}")
    # VR-O01 one primary key per object
    for oid in objs:
        n = sum(1 for p in o["properties"] if p["object_id"] == oid and p.get("key_type") == "PK")
        if n != 1:
            errors.append(f"VR-O01 {oid} has {n} primary keys")
    # VR-O02 unique display names
    names = [x["display_name"].lower() for x in o["object_types"]]
    if len(names) != len(set(names)):
        errors.append("VR-O02 two object types share a display name")
    # property ids and objects
    for p in o["properties"]:
        if p["object_id"] not in objs:
            errors.append(f"{p['property_id']}: unknown object {p['object_id']}")
        if p["property_id"] != f"{p['object_id']}.{p['property_name']}":
            errors.append(f"{p['property_id']}: id must be object_id.property_name")
    # VR-O03 / VR-O04 relationship ends and keys
    for r in o["relationships"]:
        for end in ("from_object_id", "to_object_id", "via_object_id"):
            if r.get(end) and r[end] not in objs:
                errors.append(f"VR-O03 {r['relationship_id']}: {end} '{r[end]}' is not an object type")
        for key, end in (("from_key", "from_object_id"), ("to_key", "to_object_id")):
            if r.get(key) not in props or not str(r.get(key)).startswith(f"{r[end]}."):
                errors.append(f"VR-O04 {r['relationship_id']}: {key} '{r.get(key)}' is not a property of {r[end]}")
        if r.get("cardinality") not in ("1:1", "1:N", "N:M"):
            errors.append(f"{r['relationship_id']}: cardinality must be 1:1, 1:N or N:M")
    # VR-O05 foreign keys reference primary keys of the same type
    for p in o["properties"]:
        if p.get("key_type") == "FK":
            ref = props.get(p.get("references"))
            if not ref or ref.get("key_type") != "PK":
                errors.append(f"VR-O05 {p['property_id']}: references '{p.get('references')}', which is not a primary key")
            elif ref["data_type"] != p["data_type"]:
                errors.append(f"VR-O05 {p['property_id']}: type {p['data_type']} differs from {ref['property_id']} ({ref['data_type']})")
    # references from actions and functions to rules/functions/actions
    known = {x["rule_id"] for x in o["validation_rules"]} | {x["function_id"] for x in o["functions"]} | {x["action_id"] for x in o["actions"]}
    for tab, col in (("actions", "related_rules"), ("functions", "used_by")):
        for x in o[tab]:
            for ref in x.get(col) or []:
                if ref[:3] in ("VR-", "FN-", "ACT") and ref not in known:
                    warnings.append(f"{tab} {list(x.values())[0]}: refers to unknown {ref}")
    # VR-O07 / VR-O08 need the CSV files
    if data_dir:
        ds = {d["dataset_id"]: d for d in o["datasets"]}
        for d in o["datasets"]:
            f = Path(data_dir) / d["file_name"]
            if not f.exists():
                errors.append(f"VR-O07 {d['dataset_id']}: file {f} not found"); continue
            cols = list(pd.read_csv(f, nrows=0).columns)
            mapped = [p["source_column"] for p in o["properties"] if p.get("source_dataset_id") == d["dataset_id"]]
            for c in mapped:
                if c not in cols:
                    errors.append(f"VR-O07 {d['file_name']}: mapped column '{c}' does not exist")
            for c in cols:
                if c not in mapped:
                    warnings.append(f"VR-O08 {d['file_name']}: column '{c}' is not in Properties")
        for p in o["properties"]:
            if p.get("status") != "planned" and not (p.get("source_dataset_id") in ds and p.get("source_column")):
                errors.append(f"VR-O07 {p['property_id']}: no source mapping")
    return errors, warnings


# ---------------------------------------------------------------- React Flow graph


def layout(o):
    """Simple left-to-right layered layout. The frontend can re-layout with dagre."""
    direct = [r for r in o["relationships"] if r["cardinality"] != "N:M"]
    rank = {x["object_id"]: 0 for x in o["object_types"]}
    for _ in range(len(rank)):
        for r in direct:
            rank[r["to_object_id"]] = max(rank[r["to_object_id"]], rank[r["from_object_id"]] + 1)
    cols = {}
    for oid in rank:
        cols.setdefault(rank[oid], []).append(oid)
    pos = {}
    for c, ids in cols.items():
        for i, oid in enumerate(ids):
            pos[oid] = {"x": c * 340, "y": i * 200}
    return pos


def to_graph(o, fixed=None):
    pos = layout(o)
    if fixed:
        auto_y = max([v["y"] for k, v in fixed.items() if not k.startswith("_")] + [0]) + 220
        for i, oid in enumerate(k for k in pos if k not in fixed):
            pos[oid] = {"x": i * 340, "y": auto_y}
        pos.update({k: v for k, v in fixed.items() if not k.startswith("_") and k in pos})
    nodes, edges = [], []
    for x in o["object_types"]:
        props = [p for p in o["properties"] if p["object_id"] == x["object_id"]]
        nodes.append({
            "id": x["object_id"],
            "type": "objectType",
            "position": pos[x["object_id"]],
            "data": {
                "label": x["display_name"],
                "status": x["status"],
                "source": next((d["file_name"] for d in o["datasets"] if d["dataset_id"] == x.get("source_dataset_id")), None),
                "primary_key": x["primary_key"].split(".", 1)[1],
                "property_count": len(props),
                "properties": [{"name": p["property_name"], "type": p["data_type"], "key": p.get("key_type")} for p in props],
                "description": x["description"],
            },
        })
    def sides(src, tgt, w=240, h=90):
        """Attach each line to the facing sides of the two boxes (rows -> top/bottom, same row -> left/right)."""
        dx = (pos[tgt]["x"] - pos[src]["x"]); dy = (pos[tgt]["y"] - pos[src]["y"])
        if abs(dy) >= 100:
            return ("s-bottom", "t-top") if dy > 0 else ("s-top", "t-bottom")
        return ("s-right", "t-left") if dx > 0 else ("s-left", "t-right")

    for r in o["relationships"]:
        ev = r["evidence"]; conf = ev.get("confidence") or 0
        source_handle, target_handle = sides(r["from_object_id"], r["to_object_id"])
        if r["status"] == "planned":
            band = "planned"
        else:
            band = "suggested" if conf >= 0.80 else ("review" if conf >= 0.50 else "hidden")
        label = f"{r['relationship_name']} · {r['cardinality']}"
        if r.get("via_object_id"):
            label += f" (via {next(x['display_name'] for x in o['object_types'] if x['object_id'] == r['via_object_id'])})"
        edges.append({
            "id": r["relationship_id"],
            "source": r["from_object_id"],
            "target": r["to_object_id"],
            "sourceHandle": source_handle,
            "targetHandle": target_handle,
            "label": label,
            "animated": False,
            "hidden": band == "hidden",
            "style": {"strokeDasharray": "6 4"} if band in ("review", "planned") or r["cardinality"] == "N:M" else {},
            "data": {
                "cardinality": r["cardinality"],
                "kind": r["relationship_kind"],
                "reverse_label": r["reverse_name"],
                "from_key": r["from_key"],
                "to_key": r["to_key"],
                "confidence": conf,
                "band": band,
                "status": r["status"],
                "evidence": ev.get("evidence"),
            },
        })
    return {"version": o["ontology"]["version"], "nodes": nodes, "edges": edges}


# ---------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description="Convert the ontology spreadsheet to JSON.")
    ap.add_argument("--xlsx", default="ontology/voxitec_ontology_v1.xlsx")
    ap.add_argument("--data", default=None, help="folder with the CSV files, to check source mappings")
    ap.add_argument("--out", default="ontology", help="folder for the JSON files")
    ap.add_argument("--layout", default="ontology/layout.json", help="optional node positions for React Flow")
    ap.add_argument("--allow-errors", action="store_true", help="write the files even if model rules fail")
    args = ap.parse_args()

    ontology = shape(read_workbook(args.xlsx))
    errors, warnings = check_model(ontology, args.data)
    for w in warnings:
        print("WARNING", w)
    for e in errors:
        print("ERROR  ", e)
    if errors and not args.allow_errors:
        sys.exit(f"\n{len(errors)} error(s): nothing written. Fix the spreadsheet or use --allow-errors.")

    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    v = ontology["ontology"]["version"]
    (out / f"ontology_v{v}.json").write_text(json.dumps(ontology, indent=2, ensure_ascii=False), encoding="utf-8")
    fixed = json.loads(Path(args.layout).read_text()) if args.layout and Path(args.layout).exists() else None
    graph = to_graph(ontology, fixed)
    (out / "graph.json").write_text(json.dumps(graph, indent=2, ensure_ascii=False), encoding="utf-8")
    counts = ", ".join(f"{len(ontology[k])} {k}" for k in TABS.values())
    print(f"\nModel checks passed ({len(warnings)} warning(s)).")
    print(f"Wrote {out / f'ontology_v{v}.json'}: {counts}")
    print(f"Wrote {out / 'graph.json'}: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges")


if __name__ == "__main__":
    main()
