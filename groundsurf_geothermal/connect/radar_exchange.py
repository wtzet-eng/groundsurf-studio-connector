"""One reviewed MALÅ RD3 line, native GPR time profile and Studio manual return."""
import base64
import csv
import hashlib
import io
import math
import uuid
import zipfile
from pathlib import Path

from ..core import scientific_manifest as manifest
from ..core.contracts import canonical, read_record

RD3 = "mala-rd3"
RAD = "mala-rad"
REVIEW = "groundsurf-gpr-review-v1"
PROFILE = "groundsurf-profile-csv"
PICKS = "groundsurf-studio-section-picks"
MIB = 1024 * 1024


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def close(a, b):
    return type(a) in (float, int) and math.isfinite(a) and math.isclose(a, b, rel_tol=2e-7, abs_tol=1e-14)


def payload(record):
    return base64.b64decode(record["payload"], validate=True)


def records(data, fmt):
    return [r for r in manifest.current(data.science) if r["format"] == fmt
            and r["objectId"] not in data.science["archived"]]


def add(data, key, kind, fmt, raw, meta, deps=()):
    record = manifest.record(data.id, "QGIS Connector", data.id, key, kind, key, fmt, raw,
                             metadata=meta, dependencies=[dict(sha256=h, role=role) for h, role in deps])
    manifest.add(data.science, record)
    return record


def original(data, name, raw, header_name, header):
    require(Path(name).name == name and len(name) <= 120 and name.lower().endswith(".rd3") and
            Path(header_name).name == header_name and header_name.lower() == name[:-4].lower()+".rad",
            "Choose a matching original RD3 and RAD pair.")
    require(0 < len(raw) <= 8*MIB and 0 < len(header) <= 65536, "Original exceeds the exchange limit.")
    fields = {}
    for line in header.decode("latin1").splitlines():
        key, sep, value = line.partition(":")
        if sep:
            if key in ("SAMPLES", "FREQUENCY"):
                require(key not in fields, "Duplicate acquisition field.")
            fields[key] = value.strip()
    samples = int(fields["SAMPLES"])
    freq = float(fields["FREQUENCY"])
    require(samples >= 3 and math.isfinite(freq) and freq > 0 and len(raw) % (2*samples) == 0,
            "RD3 byte count or RAD acquisition sampling is inconsistent.")
    n = len(raw)//(2*samples)
    require(n >= 3, "At least three complete traces required.")
    h = add(data, header_name, "evidence", RAD, header, {"stage":"original header"})
    return add(data, name, "evidence", RD3, raw,
               dict(stage="original field samples", samples=samples, traces=n, dt_ms=0.001/freq,
                    header=header_name, crs=None, verticalDatum=None),
               [(h["contentSha256"], "acquisition header")])


def accept_profile(data, original_record, review_raw, csv_raw):
    require(len(csv_raw) <= 4*MIB, "Profile exceeds 4 MiB.")
    review = read_record(review_raw, limit=128*1024)
    require(review.get("format") == REVIEW and len(review["lines"]) == 1, "Select a single-line GPR review.")
    line, p = review["lines"][0], review["profile"]
    info = original_record["metadata"]
    require(line["name"] == original_record["name"] and line["source"]["header"] == info["header"]
            and line["source"]["format"] == "RD3" and line["timingReviewed"] is True
            and line["traceCount"] == info["traces"] and close(line["sampleInterval_ms"],info["dt_ms"]),
            "Source name, acquisition sampling, trace count or timing review differs.")
    require(p["domain"] == "twt_ms" and p["method"] == "GPR" and p["unit"] == "relative amplitude"
            and p["constantVelocity_m_per_ns"] is None and p["sha256"] == digest(csv_raw),
            "Only source-matched, checksum-bound time profiles are supported.")
    frame = p["frame"]
    require(frame["crs"] == "LOCAL XYZ (m)" and isinstance(frame["datum"], str) and frame["datum"].strip(),
            "A declared local metric frame and time reference are required.")
    start, end = frame["start"], frame["end"]
    require(all(isinstance(pt,list) and len(pt)==2 and all(type(v) in (float,int) and math.isfinite(v) for v in pt)
                for pt in (start,end)), "Invalid line frame.")
    recipe = line["processingRecipe"]
    require(recipe["format"] == "groundsurf-gpr-processing-recipe-v1"
            and recipe["acquisition"]["samples"] == info["samples"]
            and close(recipe["acquisition"]["sampleInterval_ms"], info["dt_ms"])
            and type(recipe["parameters"]["zero"]) is int
            and recipe["parameters"]["zero"] == info["samples"] - line["sampleCount"]
            and p["sourceSampleRange"] == [0, line["sampleCount"]-1]
            and close(start[0],line["x"]) and close(start[1],line["y"])
            and close(end[1],line["y"]) and close(end[0],line["x"]+(info["traces"]-1)*line["signedTraceSpacing_m"]),
            "Processing recipe, acquisition or local endpoints disagree.")
    cols, rows = p["columns"], p["rows"]
    require(all(type(v) is int and 2 <= v <= 1600 for v in (cols,rows)) and cols*rows <= 100000,
            "Unsupported profile dimensions.")
    length, span = p["length_m"], p["verticalSpan"]
    require(0 < length and close(length, math.dist(start,end)) and
            close(length, abs(line["signedTraceSpacing_m"])*(info["traces"]-1)) and
            2 <= line["sampleCount"] <= info["samples"] and span > 0 and
            close(span, info["dt_ms"]*(line["sampleCount"]-1)), "Line or time extents disagree.")
    reader = csv.reader(io.StringIO(csv_raw.decode("utf-8-sig")), strict=True)
    require(next(reader,None)==["distance_m","twt_ms","value"], "Unexpected numerical profile columns.")
    count = 0
    for i, row in enumerate(reader):
        require(i < cols*rows and len(row)==3, "Unexpected profile cell.")
        x,t,v = map(float,row)
        require(close(x, (i//rows+0.5)*length/cols) and close(t,(i%rows+0.5)*span/rows)
                and math.isfinite(v), "Invalid cell coordinates or amplitude.")
        count += 1
    require(count==cols*rows, "Incomplete numerical profile.")
    sha = original_record["contentSha256"]
    key = original_record["name"]
    # Include original identities in the processing revision even for identical derived amplitudes.
    audit = canonical(dict(investigationId=data.id,originalSha256=sha,headerSha256=original_record["dependencies"][0]["sha256"],
                           association="Source selected and confirmed by operator",reviewSha256=digest(review_raw),review=review))
    rec = add(data,key+" processing","result",REVIEW,audit,dict(stage="processing", domain="twt_ms"),
              [(sha,"field measurements"),(original_record["dependencies"][0]["sha256"],"acquisition header")])
    return add(data,key+" profile","result",PROFILE,csv_raw,
               dict(stage="processed profile",review=rec["contentSha256"],frame=frame,span=span,length=length,
                    columns=cols,rows=rows,unit="relative amplitude",domain="twt_ms",source=key),
               [(rec["contentSha256"],"reviewed processing and acquisition")])


def filename(data, profile):
    return "GS-"+data.id+"-"+profile["metadata"]["review"]+".csv"


def return_picks(data, record, project_raw):
    require(len(project_raw)<=32*MIB,"Studio project exceeds 32 MiB.")
    meta = record["metadata"]
    with zipfile.ZipFile(io.BytesIO(project_raw)) as book:
        names=book.namelist()
        require(len(names)<=512 and len(names)==len(set(names)), "Unexpected ZIP inventory.")
        def member(name, limit):
            item=book.getinfo(name)
            require(item.file_size<=limit and not item.flag_bits & 1, "Invalid project member.")
            return book.read(item)
        doc=read_record(member("groundsurf-project.json",4*MIB),limit=4*MIB)
        require(doc["format"]=="groundsurf-studio-portable-v1","Use Studio Save complete project.")
        sections=[s["meta"] for s in doc.get("imageSections",[]) if
                  s["meta"].get("profile",{}).get("filename")==filename(data,record)]
        require(len(sections)==1,"No unique section matches this investigation and processing revision.")
        section=sections[0]
        sid=str(uuid.UUID(section["id"]))
        require(digest(member("section-profiles/"+sid,4*MIB))==record["contentSha256"]==section["profile"]["sha256"],
                "Studio profile bytes differ from reviewed amplitudes.")
    c=section["calibration"]
    require(c["domain"]=="twt-ms" and c["confirmed"] is True and c["reversed"] is False
            and c["crs"]==meta["frame"]["crs"] and c["datum"]==meta["frame"]["datum"]
            and c["a"]==meta["frame"]["start"] and c["b"]==meta["frame"]["end"]
            and close(c["length"],meta["length"]) and close(c["top"],0) and close(c["bottom"],meta["span"])
            and c["referenceZ"] is None and not section.get("navigation"), "Changed or unsupported Studio calibration.")
    left,top,right,bottom=c["crop"]
    require([left,top,right,bottom]==[0,0,section["width"],section["height"]] and right>0 and bottom>0,
            "Unsupported crop.")
    calibration=[c[k] for k in ("crop","a","b","length","domain","top","bottom","referenceZ","crs","datum","confirmed","reversed")]
    require(0 < len(section["picks"]) <= 40,"Draw and save a manual interpretation in Studio first.")
    points=[]
    for pick in section["picks"]:
        require(read_record(pick["calibrationKey"])==calibration and not pick.get("navigationKey")
                and 2<=len(pick["pixels"])<=500 and pick["interpreter"].strip(),"Stale or incomplete pick.")
        for index,(x,y) in enumerate(pick["pixels"]):
            require(0<=x<=right and 0<=y<=bottom,"Pick outside profile.")
            points.append(dict(pick=str(uuid.UUID(pick["id"])),name=pick["name"],interpreter=pick["interpreter"],
                               vertex=index+1,distance_m=x/right*c["length"],twt_ms=y/bottom*c["bottom"]))
    body=canonical(dict(investigationId=data.id,projectSha256=digest(project_raw),section=section,vertices=points))
    return add(data,meta["source"]+" interpretations","result",PICKS,body,
               dict(stage="human interpretation",domain="twt_ms",crs=None,verticalDatum=None),
               [(meta["review"],"processing revision"),(record["contentSha256"],"profile amplitudes")])
