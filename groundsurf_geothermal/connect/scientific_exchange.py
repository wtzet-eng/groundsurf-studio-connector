"""Adapters for existing passive exports; source evidence and engines stay unchanged."""
import base64
import copy
import hashlib
import uuid
from pathlib import Path
from ..core import scientific_manifest as manifest
from ..core.contracts import canonical, digest, read_record, validate_request, text
from ..core.contracts import CAPABILITY as PULSE
from ..core.seasonal import CAPABILITY as SEASONAL, validate_input
from ..core.workflow import check_result
from . import scientific_return

IMPORT_LIMIT = 16 * 1024**2
SUFFIXES = {
    "groundsurf.qgis.evidence-table.v1": ".csv",
    "groundsurf-scientific-return/1": ".gsresult",
    "groundsurf.thermal.ensemble.v1": ".gsthermal",
    "groundsurf.studio.grid-archive.v1": ".zip",
    "groundsurf.reservoir-evidence.v1": ".json",
    "groundsurf.thermal.connector-comparison.v1": ".gsseasonal",
}


def read_local(path, limit=IMPORT_LIMIT):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Select an original bounded local scientific file.")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Scientific file exceeds its limit.")
    return raw


def dep(sha, role):
    return dict(sha256=sha, role=role)


def sync_evidence(data):
    state = copy.deepcopy(data.science)
    active = set()
    for item in data.items:
        content = item["transfer"].encode("utf8")
        files = read_record(content, limit=64 * 1024**2)["members"]
        aliases = [hashlib.sha256(base64.b64decode(m["bytes"], validate=True)).hexdigest()
                   for m in files]
        entry = manifest.record(data.id, "QGIS Connector", data.id, item["sha256"],
                                "evidence", item["name"], "groundsurf-evidence/1",
                                content_sha256=item["sha256"], aliases=aliases,
                                metadata=dict(summary=item["summary"], area=item["area"],
                                              acquired=item["acquired"]))
        active.add(entry["objectId"])
        manifest.add(state, entry)
        if entry["objectId"] in state["archived"]:
            state["archived"].remove(entry["objectId"])
    for r in manifest.current(state):
        if r["format"] == "groundsurf-evidence/1" and r["objectId"] not in active:
            if r["objectId"] not in state["archived"]:
                state["archived"].append(r["objectId"])
    data.science = manifest.validate(state, data.id)
    if any(r["format"] == "groundsurf.qgis.review-scope.v1" for r in state["records"]):
        from .workspace import refresh_area
        refresh_area(data)


def _studio(data, raw):
    _, result = scientific_return.decode(raw)
    if result["investigationId"] is not None and result["investigationId"] != data.id:
        raise ValueError("Studio result belongs to another investigation. Open that investigation first.")
    dependencies = [dep(result["sourceSha256"], "Studio source evidence")]
    provenance = result["provenance"]
    if result["kind"] == "body-thickness":
        dependencies.append(dep(provenance["sourceModelSha256"], "Studio source model"))
        dependencies.extend(dep(h["sha256"], "Horizon: " + h["name"])
                            for h in provenance["horizonRevisions"])
    return [manifest.record(data.id, "GroundSurf Studio", result["projectId"], result["objectId"],
                            "model", result["name"], scientific_return.FORMAT, raw,
                            dependencies=dependencies,
                            metadata=dict(classification=result["classification"], crs=result["crs"],
                                          verticalDatum=result["verticalDatum"], method=result["method"],
                                          limitations=result["limitations"],
                                          declaredInvestigationId=result["investigationId"],
                                          association="declared" if result["investigationId"] else "human-linked"))]


def profile_identity(q):
    return digest({k: q[k] for k in ("source", "ensemble", "borehole", "frame", "units", "synthetic")})


def _profiles(data, raw, q=None):
    q = validate_request(read_record(raw)) if q is None else validate_request(q)
    if (q["origin"]["application"] == "QGIS Connector" and
            q["origin"]["workspaceId"] != data.id):
        raise ValueError("Thermal profiles belong to another investigation.")
    if q["origin"]["application"] not in ("GroundSurf Studio", "QGIS Connector"):
        raise ValueError("Unsupported profile origin application.")
    src = q["source"]
    native = src["ensembleId"] + ":" + q["borehole"]["id"]
    model = manifest.record(data.id, "GroundSurf Studio", src["projectId"], native, "model",
                            "Thermal profiles · " + q["borehole"]["id"], q["schema"], raw,
                            aliases=[profile_identity(q)],
                            dependencies=[dep(src[k], role) for k, role in (
                                ("modelSha256", "Geological model"), ("gridSha256", "Numerical grid"),
                                ("conditioningSha256", "Conditioning observations"))],
                            metadata=dict(source=src, frame=q["frame"], units=q["units"],
                                          synthetic=q["synthetic"], members=len(q["ensemble"]["members"])))
    assumptions = canonical(dict(inputs=q["inputs"], evidence=q["evidence"], context=q["context"]))
    parameters = manifest.record(data.id, "GroundSurf Studio", src["projectId"], native, "assumption",
                                 "Screening parameters · " + q["borehole"]["id"],
                                 "groundsurf.thermal.assumptions.v1", assumptions,
                                 dependencies=[dep(model["contentSha256"], "Retained profiles")],
                                 metadata=dict(classification="Parameter origins preserved; review before execution"))
    return [model, parameters]


def _site(data, raw, obj):
    header = obj.get("manifest", {})
    if header.get("name") != "GroundSurf Evidence Manifest" or header.get("version") != "1.2.0":
        raise ValueError("Select a supported Site Intelligence evidence manifest (1.2.0).")
    report, evidence, sources = obj.get("report"), obj.get("evidence"), obj.get("sources")
    if (not isinstance(report, dict) or not isinstance(report.get("site"), dict) or
            not isinstance(evidence, list) or len(evidence) > 2000 or
            not isinstance(sources, list) or len(sources) > 2000 or
            not isinstance(obj.get("semantics"), dict)):
        raise ValueError("Invalid Site Intelligence report inventory.")
    seen = set()
    counts = dict(VERIFIED=0, MODELLED=0, REQUIRES_VERIFICATION=0)
    for row in evidence:
        if not isinstance(row, dict):
            raise ValueError("Invalid reported finding.")
        key = row.get("evidenceId")
        text(key, 500)
        if key in seen:
            raise ValueError("Duplicate Site Intelligence finding identity.")
        seen.add(key)
        for k in ("claim", "source", "spatialContext", "groundSurfAssessment"):
            if not isinstance(row.get(k), dict):
                raise ValueError("Finding source, spatial context and uncertainty must be retained.")
        status = row["groundSurfAssessment"].get("status")
        if status not in counts:
            raise ValueError("Unknown Site Intelligence evidence status.")
        text(row["claim"].get("text"), 16000)
        if not isinstance(row["groundSurfAssessment"].get("limitation"), str):
            raise ValueError("Finding limitation is missing.")
        counts[status] += 1
    ident = report.get("id") or hashlib.sha256(raw).hexdigest()
    text(ident, 500)
    name = report["site"].get("label") or ident
    text(name, 500)
    return [manifest.record(data.id, "GroundSurf Site Intelligence", ident, "report",
                            "evidence", "Site report · " + name[:140],
                            "groundsurf.site-evidence/1.2.0", raw,
                            metadata=dict(report=report, statusCounts=counts,
                                          classification="Reported findings, not new site observations",
                                          association="human-linked",
                                          limitation="Unknown remains unknown. Internal VERIFIED status is not independent certification."))]


def _journal(data, raw, obj):
    document = copy.deepcopy(obj)
    checksum = document.pop("recordSha256", None)
    if digest(document) != checksum or document.get("state") != "completed":
        raise ValueError("Only complete, checksum-verified Thermal journals can be registered as results.")
    if document.get("schema") != "groundsurf.science.result.v1":
        raise ValueError("Unsupported scientific journal.")
    str(uuid.UUID(document["runId"]))
    plan = document["plan"]
    if digest(plan) != document.get("reviewDigest") or plan.get("protocol") != "groundsurf.science.plan.v1":
        raise ValueError("Thermal plan differs from the recorded review.")
    q = plan["request"]
    if (document.get("origin") != q["origin"] or q["origin"] !=
            dict(application="QGIS Connector", workspaceId=data.id)):
        raise ValueError("Thermal result belongs to another investigation.")
    if plan["capability"] == PULSE:
        validate_request(q)
        check_result(document["result"], q)
        assumptions = canonical(dict(inputs=q["inputs"], evidence=q["evidence"], context=q["context"]))
        source = q
    elif plan["capability"] == SEASONAL:
        validate_input(q)
        result = document["result"]
        report = result["report"]
        if (report.get("schema") != "groundsurf.thermal.robust-result.v1" or
                report.get("status") != "complete" or report.get("plan") != plan["calculation"] or
                len(report.get("results", [])) != len(plan["calculation"]["jobs"]) or
                any(r.get("status") != "complete" for r in report["results"])):
            raise ValueError("Incomplete or inconsistent seasonal comparison.")
        assumptions = canonical(q["settings"])
        source = q["ensemble"]
    else:
        raise ValueError("Unsupported Thermal journal capability.")
    # Existing engine validation is reused. Imported execution approval remains passive history.
    parameter_id = plan["capability"] + ":" + digest([source["source"]["projectId"],
                     source["source"]["ensembleId"], source["borehole"]["id"]])
    parameter = manifest.record(data.id, "QGIS Connector", data.id, parameter_id,
                                "assumption", "Reviewed Thermal calculation settings",
                                "groundsurf.thermal.reviewed-settings.v1", assumptions,
                                metadata=dict(capability=plan["capability"]))
    dependencies = [dep(parameter["contentSha256"], "Reviewed settings"),
                    dep(profile_identity(source), "Retained profiles"),
                    dep(source["source"]["modelSha256"], "Geological model"),
                    dep(source["source"]["gridSha256"], "Numerical grid"),
                    dep(source["source"]["conditioningSha256"], "Conditioning observations")]
    result = manifest.record(data.id, "GroundSurf Thermal", data.id, document["runId"],
                             "result", "Thermal result · " + document["runId"][:8],
                             document["schema"], raw, dependencies=dependencies,
                             metadata=dict(capability=plan["capability"], state=document["state"],
                                           reviewDigest=document["reviewDigest"],
                                           limitations=plan["limitations"],
                                           summary=document["summary"],
                                           validation="Existing pulse checks or seasonal envelope consistency; not a new independent solver validation"))
    return [parameter, result]


def entries(data, raw):
    if raw.startswith(b"PK\x03\x04"):
        from .reservoir_exchange import records
        return records(data, raw)
    obj = read_record(raw, limit=IMPORT_LIMIT)
    if not isinstance(obj, dict):
        raise ValueError("Expected a scientific JSON object.")
    if (obj.get("protocol") == "groundsurf.specialist.review.v1" or
            obj.get("schema") == "groundsurf.terminal.job.v1"):
        from .workspace import receive
        return [receive(data, raw)]
    if obj.get("schema") == "groundsurf.thermal.field-return.v1":
        from .thermal_fields import receive
        return receive(data, raw, obj)
    if obj.get("format") == scientific_return.FORMAT:
        return _studio(data, raw)
    if obj.get("schema") == "groundsurf.thermal.open-loop.v1":
        from .reservoir_exchange import returned
        return returned(data, raw, obj)
    if obj.get("schema") == "groundsurf.thermal.ensemble.v1":
        return _profiles(data, raw)
    if isinstance(obj.get("manifest"), dict) and obj["manifest"].get("name") == "GroundSurf Evidence Manifest":
        return _site(data, raw, obj)
    if obj.get("schema") == "groundsurf.science.result.v1":
        return _journal(data, raw, obj)
    if obj.get("schema") == "groundsurf.thermal.connector-comparison.v1":
        from ..core.contracts import exact
        exact(obj, ["schema", "ensemble", "settings"])
        validate_input(dict(ensemble=obj["ensemble"], settings=obj["settings"],
                            origin=dict(application="QGIS Connector", workspaceId=data.id)))
        profiles = _profiles(data, canonical(obj["ensemble"]), obj["ensemble"])
        profile = profiles[0]
        comparison = manifest.record(data.id, "GroundSurf Thermal",
                                     obj["ensemble"]["source"]["projectId"],
                                     obj["ensemble"]["source"]["ensembleId"], "assumption",
                                     "Seasonal borefield comparison", obj["schema"], raw,
                                     dependencies=[dep(profile["contentSha256"], "Retained profiles")],
                                     metadata=dict(approval="Import does not approve execution"))
        return [*profiles, comparison]
    raise ValueError("Unsupported scientific export. Choose a Site Intelligence manifest, Studio result or profiles, or Thermal comparison/result.")


def stage(data, raw):
    from .persistent import Investigation
    staged = Investigation.decode(data.encode())
    added = []
    for r in entries(staged, raw):
        if manifest.add(staged.science, r):
            added.append(r)
    staged.encode()  # Validate total archive size before showing the review.
    return staged, added


def register_completed(panel, journal_path, investigation_id):
    """Called after the existing explicit calculation approval; never re-executes."""
    if not hasattr(panel, "checkpoint") or panel.data.id != investigation_id:
        return False
    from .persistent import Investigation
    staged = Investigation.decode(panel.data.encode())
    added = []
    folder = Path(journal_path).parent
    for name in ("source.gsthermal", "source.gsseasonal"):
        source_path = folder / name
        if source_path.is_file():
            staged, extra = stage(staged, read_local(source_path))
            added.extend(extra)
    staged, extra = stage(staged, read_local(journal_path))
    added.extend(extra)
    if added:
        panel.data = staged
        panel.checkpoint()
    return bool(added)


def suffix(entry):
    return SUFFIXES.get(entry["format"], ".json")
