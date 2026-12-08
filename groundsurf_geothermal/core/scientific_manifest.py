"""Passive shared scientific inventory. No execution or approval is deserialised."""
import base64
import copy
import hashlib
import uuid
from .contracts import canonical, digest, exact, identity, read_record, text

SCHEMA = "groundsurf.scientific-investigation.v1"
LIMIT = 32 * 1024**2
MAX_RECORDS = 512
KINDS = {"evidence", "model", "assumption", "result"}
APPLICATIONS = {"QGIS Connector", "GroundSurf Studio", "GroundSurf Thermal",
                "GroundSurf Site Intelligence"}
FIELDS = {"objectId", "revision", "application", "projectId", "nativeId", "kind",
          "name", "format", "contentSha256", "aliases", "dependencies", "payload", "metadata"}


def empty(investigation_id):
    return dict(schema=SCHEMA, investigationId=str(uuid.UUID(investigation_id)),
                records=[], heads={}, archived=[])


def object_id(investigation_id, application, project_id, native_id, kind):
    return str(uuid.uuid5(uuid.UUID(investigation_id),
                         canonical([application, project_id, native_id, kind]).decode("utf8")))


def revision(record):
    return digest({k: v for k, v in record.items() if k != "revision"})


def record(investigation_id, application, project_id, native_id, kind, name,
           format_name, raw=None, content_sha256=None, aliases=(), dependencies=(), metadata=None):
    value = dict(objectId=object_id(investigation_id, application, project_id, native_id, kind),
                 application=application, projectId=project_id, nativeId=native_id, kind=kind,
                 name=name, format=format_name,
                 contentSha256=hashlib.sha256(raw).hexdigest() if raw is not None else content_sha256,
                 payload=base64.b64encode(raw).decode("ascii") if raw is not None else None,
                 aliases=sorted(set(aliases)), dependencies=list(dependencies),
                 metadata=metadata or {})
    value["revision"] = revision(value)
    return value


def validate(value, investigation_id=None):
    # Bounds also apply when callers pass an already parsed object.
    try:
        value = read_record(canonical(value), limit=LIMIT)
    except (RecursionError, TypeError, OverflowError) as exc:
        raise ValueError("Invalid scientific manifest structure.") from exc
    exact(value, ["schema", "investigationId", "records", "heads", "archived"])
    ident = str(uuid.UUID(value["investigationId"]))
    if value["schema"] != SCHEMA or value["investigationId"] != ident:
        raise ValueError("Unsupported scientific investigation manifest.")
    if investigation_id is not None and ident != investigation_id:
        raise ValueError("Scientific manifest belongs to a different investigation.")
    records, heads, archived = value["records"], value["heads"], value["archived"]
    if (not isinstance(records, list) or len(records) > MAX_RECORDS or
            not isinstance(heads, dict) or len(heads) > 256 or
            not isinstance(archived, list) or len(set(archived)) != len(archived)):
        raise ValueError("Scientific inventory limit or structure is invalid.")
    seen, origins = set(), {}
    for r in records:
        exact(r, FIELDS)
        for k in ("projectId", "nativeId", "name", "format"):
            text(r[k], 500)
        if r["application"] not in APPLICATIONS or r["kind"] not in KINDS:
            raise ValueError("Unsupported scientific application or classification.")
        expected = object_id(ident, r["application"], r["projectId"], r["nativeId"], r["kind"])
        identity(r["revision"])
        identity(r["contentSha256"])
        if r["objectId"] != expected or r["revision"] != revision(r):
            raise ValueError("Scientific object identity or revision checksum mismatch.")
        key = (expected, r["revision"])
        if key in seen:
            raise ValueError("Duplicate scientific revision.")
        seen.add(key)
        origins[expected] = True
        if not isinstance(r["aliases"], list) or len(r["aliases"]) > 128:
            raise ValueError("Invalid source aliases.")
        for h in r["aliases"]:
            identity(h)
        if len(set(r["aliases"])) != len(r["aliases"]):
            raise ValueError("Duplicate source alias.")
        deps = r["dependencies"]
        if not isinstance(deps, list) or len(deps) > 128:
            raise ValueError("Invalid dependency inventory.")
        for dep in deps:
            exact(dep, ["sha256", "role"])
            identity(dep["sha256"])
            text(dep["role"], 160)
        if not isinstance(r["metadata"], dict) or len(canonical(r["metadata"])) > 256 * 1024:
            raise ValueError("Oversized scientific metadata.")
        raw = r["payload"]
        if raw is not None:
            if not isinstance(raw, str) or len(raw) > 24 * 1024**2:
                raise ValueError("Oversized scientific source.")
            try:
                decoded = base64.b64decode(raw, validate=True)
            except (ValueError, TypeError) as exc:
                raise ValueError("Invalid scientific source encoding.") from exc
            if (len(decoded) > 16 * 1024**2 or
                    hashlib.sha256(decoded).hexdigest() != r["contentSha256"]):
                raise ValueError("Scientific source checksum mismatch.")
    if set(heads) != set(origins) or any((k, v) not in seen for k, v in heads.items()):
        raise ValueError("Missing or unknown current scientific revision.")
    if any(k not in heads for k in archived):
        raise ValueError("Unknown archived scientific object.")
    return value


def add(manifest, entry):
    """Add an explicitly reviewed revision, without restoring an old known revision."""
    key = (entry["objectId"], entry["revision"])
    if any((r["objectId"], r["revision"]) == key for r in manifest["records"]):
        return False
    candidate = copy.deepcopy(manifest)
    candidate["records"].append(copy.deepcopy(entry))
    candidate["heads"][entry["objectId"]] = entry["revision"]
    if entry["objectId"] in candidate["archived"]:
        candidate["archived"].remove(entry["objectId"])
    validated = validate(candidate)
    manifest.clear()
    manifest.update(validated)
    return True


def merge(local, incoming):
    incoming = validate(incoming, local["investigationId"])
    candidate = copy.deepcopy(local)
    existing = {(r["objectId"], r["revision"]) for r in candidate["records"]}
    new_heads = set()
    for r in incoming["records"]:
        key = (r["objectId"], r["revision"])
        if key not in existing:
            candidate["records"].append(copy.deepcopy(r))
            existing.add(key)
            if incoming["heads"][r["objectId"]] == r["revision"]:
                new_heads.add(r["objectId"])
    for ident in new_heads:
        candidate["heads"][ident] = incoming["heads"][ident]
        if ident in candidate["archived"]:
            candidate["archived"].remove(ident)
    # A returned archive cannot silently delete or roll back local work.
    return validate(candidate), len(existing) - len(local["records"])


def current(manifest):
    return [r for r in manifest["records"]
            if manifest["heads"][r["objectId"]] == r["revision"]]


def dependency_report(manifest):
    """Derive conservative currency from immutable hashes, without executing anything.

    Multiple matching objects are ambiguous, not interchangeable scientific sources.
    Propagate every blocked upstream link; never choose a convenient current alias.
    """
    rows = {r["objectId"]: r for r in current(manifest)}
    archived = set(manifest["archived"])
    active, historical, removed = {}, {}, {}
    for r in manifest["records"]:
        ident = r["objectId"]
        index = removed if ident in archived else (
            active if rows[ident]["revision"] == r["revision"] else historical)
        for h in {r["contentSha256"], *r["aliases"]}:
            index.setdefault(h, set()).add(ident)
    links = {}
    states = {}
    for ident, row in rows.items():
        details = []
        for dep in row["dependencies"]:
            h = dep["sha256"]
            candidates = sorted(active.get(h, ()))
            if len(candidates) > 1:
                state = "Ambiguous"
            elif candidates == [ident]:
                state = "Cycle"
            elif candidates:
                state = "Linked"
            elif h in historical:
                state = "Changed"
            elif h in removed:
                state = "Archived source"
            else:
                state = "Missing"
            details.append(dict(dep, state=state, candidates=candidates,
                                historical=sorted(historical.get(h, ())),
                                archived=sorted(removed.get(h, ()))))
        links[ident] = details
        problems = {d["state"] for d in details}
        if ident in archived:
            states[ident] = "Archived"
        elif problems & {"Ambiguous", "Cycle"}:
            states[ident] = "Review"
        elif problems & {"Missing", "Archived source"}:
            states[ident] = "Missing"
        elif "Changed" in problems:
            states[ident] = "Rebuild"
        else:
            states[ident] = "Pending"
    # Resolve acyclic chains by fixed point, independent of record order.
    # Unresolved strongly connected components and their dependants need review.
    for _ in range(len(rows)):
        changed = False
        for ident in rows:
            if states[ident] != "Pending":
                continue
            upstream = [states[d["candidates"][0]] for d in links[ident]]
            if "Pending" in upstream:
                continue
            states[ident] = ("Review" if "Review" in upstream else
                             "Missing" if "Missing" in upstream or "Archived" in upstream else
                             "Rebuild" if "Rebuild" in upstream else "Current")
            changed = True
        if not changed:
            break
    for ident in rows:
        if states[ident] == "Pending":
            states[ident] = "Review"
    for details in links.values():
        for d in details:
            if d["state"] == "Linked":
                d["upstreamState"] = states[d["candidates"][0]]
    return {ident: dict(state=states[ident], links=links[ident]) for ident in rows}


def statuses(manifest):
    """Legacy display labels retained for existing consumers."""
    result = {}
    for ident, row in dependency_report(manifest).items():
        state = row["state"]
        direct = {d["state"] for d in row["links"]}
        result[ident] = (
            state if state in ("Current", "Archived") else
            "Review dependencies" if state == "Review" else
            "Missing dependency" if direct & {"Missing", "Archived source"} else
            "Changed dependency" if "Changed" in direct else "Review dependencies")
    return result


def payload(entry):
    if entry["payload"] is None:
        raise ValueError("This object refers to evidence in the investigation archive.")
    return base64.b64decode(entry["payload"], validate=True)
