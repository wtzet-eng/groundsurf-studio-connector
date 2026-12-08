"""Passive modelling intention and evidence-dependent next step.

An imported or saved record never grants permission to access a network,
launch an executable, or interpret geology. All operations remain reviewed.
"""
import base64
import hashlib
import json
import re
from ..core.contracts import canonical


def is_model_goal(text):
    return bool(re.search(r"\b(?:build|create|make|develop|construct)\b", text, re.I)
                and re.search(r"\b(?:geological model|subsurface model|3d geological model)\b", text, re.I))


def new(intent, area):
    return validate(dict(version=1, intent=intent.strip(), area=area,
                         reviewed=None, handoff=None))


def validate(plan):
    if (type(plan) is not dict or set(plan) != {"version", "intent", "area", "reviewed", "handoff"}
            or type(plan["version"]) is not int or plan["version"] != 1
            or not isinstance(plan["intent"], str) or not 1 <= len(plan["intent"]) <= 4000
            or not is_model_goal(plan["intent"])):
        raise ValueError("Invalid guided modelling intention.")
    area = plan["area"]
    if (type(area) is not dict or set(area) != {"wkt", "crs"} or
            any(not isinstance(v, str) or not 0 < len(v) <= 65536 for v in area.values())):
        raise ValueError("Invalid guided modelling area.")
    for key in ("reviewed", "handoff"):
        value = plan[key]
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value)):
            raise ValueError("Invalid guided modelling evidence reference.")
    if plan["handoff"] is not None and plan["handoff"] != plan["reviewed"]:
        raise ValueError("Handoff does not refer to reviewed evidence.")
    return json.loads(canonical(plan))


def selection(data):
    return hashlib.sha256(canonical(dict(
        investigation=data.id, area=data.guided["area"],
        packages=sorted(r["sha256"] for r in data.items if r["selected"]),
    ))).hexdigest()


def inventory(data):
    points = profiles = tables = documents = 0
    for item in data.items:
        if not item["selected"]:
            continue
        members = {m["path"]: m["bytes"] for m in json.loads(item["transfer"])["members"]}
        if "boreholes.geojson" in members:
            coll = json.loads(base64.b64decode(members["boreholes.geojson"], validate=True))
            for feature in coll.get("features", []):
                points += 1
                props = feature.get("properties") or {}
                profiles += int(isinstance(props.get("intervals"), list) and bool(props["intervals"]))
        tables += int("borehole-intervals.csv" in members)
        documents += int("document.json" in members or "document.pdf" in members)
    return dict(points=points, profiles=profiles, tables=tables, documents=documents)


def next_step(data):
    if data.guided is None:
        return None
    counts = inventory(data)
    if not (counts["points"] or counts["tables"] or counts["documents"]):
        return "acquire"
    if data.guided["reviewed"] != selection(data):
        return "review"
    if data.guided["handoff"] == selection(data):
        return "handed-off"
    return "studio"


def description(data):
    c = inventory(data)
    info = (f'{c["points"]} borehole location records · {c["profiles"]} with embedded intervals · '
            f'{c["tables"]} interval table(s) · {c["documents"]} document package(s).')
    if not (c["profiles"] or c["tables"]):
        info += "\nNo structured geological intervals identified in selected evidence."
    return info + "\nCounts describe packages, not verified coverage or geological model readiness."
