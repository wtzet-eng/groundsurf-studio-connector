"""Reviewed scientific files in the original v2 investigation, without a second case store."""
import copy
import csv
import io
import uuid
from datetime import datetime, timezone

from ..core import scientific_manifest as m
from ..core.contracts import canonical, exact, number
from ..core.exchange import protocol as p, specialists as sp
from ..core.exchange.safe import MB, checksum, decode, label, require

HOST = "QGIS Connector"
SCOPE = "groundsurf.qgis.review-scope.v1"
TABLE = "groundsurf.qgis.evidence-table.v1"
LIMIT = 1024 * 1024


def _entry(case, key, kind, title, fmt, raw, links=(), **meta):
    return m.record(case.id, HOST, case.id, key, kind, title, fmt, raw,
                    dependencies=links, metadata=meta)


def table(case, raw, title, origin, frame, units, meaning, limits):
    """Retain the original table without opening a spreadsheet or inferring its columns."""
    require(type(raw) is bytes and 0 < len(raw) <= MB, "Select a UTF-8 CSV up to 1 MiB.")
    for value in (title, origin, frame, units, limits):
        label(value, 240)
    require(meaning in ("observation", "interpretation", "assumption", "simulation", "synthetic"),
            "Classify the table first.")
    text = raw.decode("utf-8-sig")
    require("\0" not in text, "Unexpected binary data.")
    reader = csv.reader(io.StringIO(text), strict=True)
    names = next(reader, [])
    require(0 < len(names) <= 64 and len(set(names)) == len(names), "Use distinct column names.")
    for name in names:
        label(name, 100)
    count = 0
    require(all(not s.lstrip().startswith(("=", "+", "@", "-")) for s in names), "Unsafe column name.")
    for row in reader:
        count += 1
        require(count <= 25000 and len(row) == len(names), "Unexpected table size or column count.")
        for cell in row:
            value = cell.lstrip()
            require(len(cell) <= 4096 and not value.startswith(("=", "+", "@")) and
                    (not value.startswith("-") or value[1:2].isdigit() or value[1:2] == "."),
                    "Use plain CSV values without spreadsheet formulas.")
    require(count, "The table has no data rows.")
    key = "table:" + str(uuid.uuid5(uuid.UUID(case.id), title))
    sha = checksum(raw)
    require(all(r["contentSha256"] != sha for r in case.science["records"]),
            "This table is already recorded. Check its source and revisions.")
    kind = {"assumption":"assumption","simulation":"result","interpretation":"model"}.get(meaning,"evidence")
    return _entry(case, key, kind, title, TABLE, raw, source=origin, crs=frame, units=units,
                  classification=meaning, limitations=limits, columns=names, rows=count)


def _scope(case, app, notes, previous=None):
    doc = dict(app=app, investigationId=case.id, studyArea=case.study_area,
               assumptions=label(notes), previous=previous)
    return _entry(case, "scope:"+app, "assumption", p.APPS[app][1]+" · review assumptions",
                  SCOPE, canonical(doc), assumptions=notes, application=app)


def refresh_area(case):
    """If the saved area changes, even historical dependent returns remain inspectable."""
    for row in m.current(case.science):
        if row["format"] != SCOPE or row["objectId"] in case.science["archived"]:
            continue
        prior = decode(m.payload(row))
        if prior["studyArea"] != case.study_area:
            m.add(case.science, _scope(case, prior["app"], prior["assumptions"], row["contentSha256"]))


def eligible(case):
    states = m.dependency_report(case.science)
    return [r for r in m.current(case.science) if r["format"] not in (p.V2,SCOPE,p.RECEIPT)
            and states[r["objectId"]]["state"]=="Current"]


def prepare(case, app, intention, notes, keys=()):
    """Return a staged copy and exact request bytes. A caller must obtain human approval."""
    from .persistent import Investigation
    require(app in p.APPS, "Choose a supported specialist review.")
    require(type(keys) in (tuple,list) and len(keys)<=63 and len(set(keys))==len(keys),
            "Select up to 63 distinct evidence objects.")
    staged = Investigation.decode(copy.deepcopy(case).encode())
    target = _scope(staged,app,notes)
    old = next((r for r in m.current(staged.science) if r["objectId"]==target["objectId"]),None)
    if old and decode(m.payload(old))["assumptions"] == notes:
        target = old
    else:
        if old:
            target = _scope(staged,app,notes,old["contentSha256"])
        m.add(staged.science,target)
    rows = {r["objectId"]:r for r in eligible(staged)}
    require(all(k in rows for k in keys),"Evidence is missing or outdated. Review the current objects.")
    inputs = [dict(role="scope:"+app,sha256=target["contentSha256"])]
    inputs += [dict(role="object:"+k,sha256=rows[k]["contentSha256"]) for k in keys]
    job = dict(protocol=p.V2,kind="operation",app=app,capability=p.APPS[app][0],
               investigationId=staged.id,operationId=str(uuid.uuid4()),inputs=inputs,
               intention=label(intention),approvalRequired=True,executionAllowed=False)
    p.operation(job)
    raw = canonical(job)
    require(len(raw)<=65536, "Request exceeds 64 KiB.")
    entry = _entry(staged,"request:"+job["operationId"],"evidence",p.APPS[app][1]+" · request",
                   p.V2,raw,inputs,app=app,operationId=job["operationId"],question=intention,
                   recorded=datetime.now(timezone.utc).isoformat(),classification="review request")
    m.add(staged.science,entry)
    staged.encode()
    require(m.statuses(staged.science)[entry["objectId"]]=="Current",
            "A reference is missing, ambiguous or outdated. Review the input set.")
    return staged, raw


def _jobs(case):
    jobs = {}
    for row in m.current(case.science):
        if row["format"] != p.V2:
            continue
        raw = m.payload(row)
        job = decode(raw,65536)
        p.operation(job)
        oid = job["operationId"]
        require(job["investigationId"]==case.id and oid not in jobs and canonical(job)==raw and
                row["application"]==HOST and row["nativeId"]=="request:"+oid and
                row["dependencies"]==job["inputs"] and job["inputs"][0]["role"]=="scope:"+job["app"],
                "Invalid or repeated investigation request.")
        jobs[oid]=(job,row)
    return jobs


def _verified(d,jobs):
    require(type(d.get("operationId")) is str and d["operationId"] in jobs,
            "Open the saved investigation containing the original request.")
    job, row = jobs[d["operationId"]]
    title, summary = sp.validate(d,dict(job,state="pending"))
    deps=[dict(role="request",sha256=row["contentSha256"])]
    return title,summary,deps


def validate(case):
    """Replay the specialist binding on reopen. Never restore execution authority."""
    jobs = _jobs(case)
    completed, documents = set(),set()
    for r in m.current(case.science):
        if r["format"] == TABLE:
            from types import SimpleNamespace
            meta=r["metadata"]
            copy_case=SimpleNamespace(id=case.id,science={"records":[]})
            checked=table(copy_case,m.payload(r),r["name"],meta["source"],meta["crs"],meta["units"],
                          meta["classification"],meta["limitations"])
            require(r==checked, "Evidence table or classification changed.")
        elif r["format"] == sp.PROTOCOL:
            doc = decode(m.payload(r),LIMIT)
            title,summary,deps = _verified(doc,jobs)
            oid=doc["operationId"]
            require(oid not in completed and doc["documentSha256"] not in documents and
                    r["nativeId"]=="result:"+oid and r["kind"]=="result" and
                    r["application"]==HOST and r["dependencies"]==deps and r["name"]==title and
                    r["metadata"]["summary"]==summary, "Inconsistent or duplicate specialist result.")
            completed.add(oid)
            documents.add(doc["documentSha256"])
        elif r["format"] == p.RECEIPT:
            name=_receipt(decode(m.payload(r),LIMIT))
            require(r["nativeId"]=="receipt:"+name and r["kind"]=="result" and
                    r["application"]==HOST,"Invalid receipt association.")
        elif r["format"] == SCOPE:
            d = decode(m.payload(r))
            exact(d,["app","investigationId","studyArea","assumptions","previous"])
            require(d["app"] in p.APPS and d["investigationId"]==case.id and
                    r["nativeId"]=="scope:"+d["app"], "Invalid review context.")
            label(d["assumptions"])
    return completed,documents


def _receipt(doc):
    value=doc.copy()
    if "execution_engine" in value or "timeout_seconds" in value:
        require(value.pop("execution_engine",None)=="shared-v1" and
                type(value.get("timeout_seconds")) is int and 1<=value.pop("timeout_seconds")<=600,
                "Unexpected Terminal execution profile.")
    name=p.terminal(value)
    checks=doc["validation"]
    for field in ("max_head_error_m","max_flow_error_m3_day","budget_discrepancy_percent"):
        number(checks[field],-1e-5 if field=="budget_discrepancy_percent" else 0,1e-5)
    for field in ("flow_in_m3_day","flow_out_m3_day","analytical_flow_m3_day"):
        number(checks[field],20-1e-5,20+1e-5)
    for key in ("executable", "version_output", "scientific_scope"):
        label(doc[key], 1500)
    return name


def receive(case,raw):
    doc=decode(raw,LIMIT)
    if doc.get("schema")==p.RECEIPT:
        name=_receipt(doc)
        require(not any(r["format"]==p.RECEIPT and r["nativeId"]=="receipt:"+name
                        for r in case.science["records"]), "Terminal receipt already retained.")
        return _entry(case,"receipt:"+name,"result","Terminal · MODFLOW 6 steady51",p.RECEIPT,raw,
                      summary="Synthetic teaching benchmark · reported flow 20 m³/day. No site association. "
                              "Receipt only. Source paths are retained privately. Review before sharing.",
                      association="human-linked",jobId=name)
    require(doc.get("protocol")==sp.PROTOCOL,"Unsupported specialist return.")
    jobs=_jobs(case)
    title,summary,deps=_verified(doc,jobs)
    completed,documents=validate(case)
    oid=doc["operationId"]
    require(oid not in completed and doc["documentSha256"] not in documents,
            "This request or native document has already been received.")
    job,row=jobs[oid]
    states=m.dependency_report(case.science)
    require(states[row["objectId"]]["state"]=="Current", "Inputs changed. Request a fresh review.")
    scope=next((r for r in m.current(case.science) if r["format"]==SCOPE and
                r["nativeId"]=="scope:"+job["app"]),None)
    require(scope and scope["contentSha256"]==job["inputs"][0]["sha256"] and
            decode(m.payload(scope))["studyArea"]==case.study_area,
            "The reviewed assumptions or area changed.")
    selected={r["objectId"]:r for r in eligible(case)}
    for link in job["inputs"][1:]:
        key=link["role"][7:]
        require(link["role"].startswith("object:") and key in selected and
                selected[key]["contentSha256"]==link["sha256"],"The reviewed input is no longer available.")
    return _entry(case,"result:"+oid,"result",title,sp.PROTOCOL,raw,deps,
                  app=doc["app"],softwareVersion=doc["softwareVersion"],operationId=oid,
                  documentSha256=doc["documentSha256"],summary=summary,
                  recorded=datetime.now(timezone.utc).isoformat(),
                  limitations="Reviewed report only. Check the original model and its actual inputs.")


def native(row):
    require(row["format"]==sp.PROTOCOL, "Choose a specialist result.")
    d=decode(m.payload(row),LIMIT)
    raw=d["document"].encode("utf-8")
    require(checksum(raw)==d["documentSha256"],"Native report changed.")
    return raw
