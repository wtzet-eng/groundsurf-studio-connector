"""Passive, portable navigation for a human-directed scientific intention.

The cursor records the selected step, never its completion or authority to run.
No callable, approval token, path or executable argument is accepted here.
"""
import copy
import hashlib
import json
import re

from .intention_route import route
from .guided_discovery import DATA_TYPES

SCHEMA = "groundsurf.intention-progress/1"
MAX_STEPS = 8
ROLES = {row[0] for row in DATA_TYPES}
SEPARATOR = re.compile(r"\b(?:then|after that|followed by)\b", re.IGNORECASE)


def steps(request, manual_roles=()):
    if not isinstance(request, str) or len(request) > 4000:
        raise ValueError("An intention must contain at most 4,000 characters.")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in request):
        raise ValueError("Unsupported control character in intention.")
    parts = [s.strip(" ,;\r\n\t") for s in SEPARATOR.split(request)]
    if len(parts) > MAX_STEPS or (len(parts) > 1 and not all(parts)):
        # Ambiguous chains remain a single clarification, never a partial command.
        return [dict(text=request, kind="clarify", roles=[])]
    result = []
    for text in parts:
        kind, roles = route(text)
        if not text:
            roles = set(manual_roles)
        result.append(dict(text=text, kind=kind, roles=sorted(roles)))
    return result


def validate(value, investigation_id):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {
        "schema", "investigationId", "request", "manualRoles", "active", "context"
    }:
        raise ValueError("Unsupported saved intention fields.")
    roles = value["manualRoles"]
    if (value["schema"] != SCHEMA or value["investigationId"] != investigation_id
            or not isinstance(roles, list) or len(roles) > len(ROLES)
            or any(not isinstance(r, str) or r not in ROLES for r in roles)
            or len(set(roles)) != len(roles)):
        raise ValueError("Invalid saved intention identity or evidence types.")
    plan = steps(value["request"], roles)
    if roles and value["request"].strip():
        raise ValueError("Manual evidence types apply only to an empty request.")
    if (type(value["active"]) is not int or not 0 <= value["active"] < len(plan)
            or not isinstance(value["context"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", value["context"])):
        raise ValueError("Invalid saved intention step or evidence context.")
    return copy.deepcopy(value)


def context(data):
    from .scientific_exchange import sync_evidence
    sync_evidence(data)
    snapshot = dict(
        id=data.id, area=data.study_area,
        evidence=sorted((r["sha256"], r["selected"]) for r in data.items),
        heads=data.science["heads"], archived=sorted(data.science["archived"]),
    )
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def current(data):
    value = validate(data.intention, data.id)
    return steps(value["request"], value["manualRoles"])[value["active"]] if value else None


def begin(data, request, manual_roles=()):
    """Remember a proposal. Reusing the prepared step preserves its sequence."""
    request = request.strip()
    roles = sorted(set(manual_roles)) if not request else []
    previous = current(data)
    if previous and request == previous["text"] and (request or roles == previous["roles"]):
        return previous
    value = dict(schema=SCHEMA, investigationId=data.id, request=request,
                 manualRoles=roles, active=0, context=context(data))
    data.intention = validate(value, data.id)
    data.dirty = True
    return current(data)


def changed(data):
    return data.intention is not None and context(data) != data.intention["context"]


def select(data, index, expected, expected_context):
    """Select a step after UI review, rejecting a changed dialog context."""
    if data.intention != expected or context(data) != expected_context:
        raise ValueError("Investigation changed while the saved request was open. Review again.")
    value = dict(expected, active=index, context=expected_context)
    data.intention = validate(value, data.id)
    data.dirty = True


def summary(data):
    value = validate(data.intention, data.id)
    if value is None:
        return ""
    count = len(steps(value["request"], value["manualRoles"]))
    status = ("Evidence or selection changed; review the available outputs and gaps."
              if changed(data) else "Each action still needs its usual review.")
    return f"Saved request · step {value['active'] + 1} of {count}. {status}"
