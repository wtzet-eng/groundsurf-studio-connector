"""Passive numerical return attached to the exact active Studio evidence revision."""
import hashlib
import math
from ..core import scientific_manifest as manifest
from ..core.contracts import canonical, read_record
from .reservoir_exchange import FORMAT,draft_project

def receive(data,raw,obj):
    payload=obj.get("payload")
    if not isinstance(payload,str) or len(payload)>9000000 or hashlib.sha256(payload.encode()).hexdigest()!=obj.get("sha256"):
        raise ValueError("Field return checksum")
    r=read_record(payload.encode(),limit=9000000);q=r.get("request",{});ref=q.get("reference",{});a=ref.get("association")
    if r.get("schema")!="groundsurf.thermal.d31.result.v1" or r.get("status")!="complete" or q.get("approved") is not True or q.get("salinityGkg")!=0 or ref.get("frame",{}).get("crs")!="LOCAL_METRES":
        raise ValueError("Unsupported qualified result")
    if not isinstance(a,dict) or a.get("investigationId")!=data.id:raise ValueError("Investigation mismatch")
    sources=[d for d in q.get("dependencies",[]) if d.get("role")=="Studio evidence"]
    if len(sources)!=1:raise ValueError("Original Studio evidence required")
    source=sources[0];text=source.get("record","")
    if hashlib.sha256(text.encode()).hexdigest()!=source.get("sha256"):raise ValueError("Attached evidence checksum")
    evidence=read_record(text.encode(),limit=500000)
    if a.get("revision")!=evidence.get("revision") or a.get("modelId")!=evidence.get("modelId") or a.get("projectId")!=draft_project(evidence)["id"]:raise ValueError("Model or revision mismatch")
    candidates=[m for m in manifest.current(data.science) if m["objectId"] not in data.science["archived"] and m["format"]==FORMAT and manifest.payload(m)==canonical(evidence)]
    if len(candidates)!=1:raise ValueError("Missing or superseded geological model")
    # Passive import still requires finite, bounded fields on the exact reviewed
    # homogeneous geometry. It is not independent numerical verification.
    grids=[g for g in evidence["objects"] if g["kind"]=="grid"]
    zones=[z for z in evidence["objects"] if z["kind"]=="zone"]
    if len(grids)!=1 or len(zones)!=1 or len(evidence["objects"])!=2:
        raise ValueError("Unsupported geological geometry")
    g=grids[0];z=zones[0]
    if z["gridId"]!=g["id"] or len(set(z["values"]))!=1 or z["values"][0] is None or any(v!="active" for v in g["status"]):
        raise ValueError("Unsupported geological zones")
    p=ref.get("parameters",{});grid=r.get("grid",{});frames=r.get("frames",[])
    finite=lambda v:type(v) in (int,float) and math.isfinite(v)
    for key,expected in zip(("widthM","heightM","thicknessM"),[n*d for n,d in zip(g["cells"],g["spacing"])]):
        if not finite(p.get(key)) or p[key]!=expected:raise ValueError("Geometry extent mismatch")
    nx,ny=grid.get("nx"),grid.get("ny")
    if type(nx) is not int or type(ny) is not int or not 12<=nx<=100 or not 12<=ny<=100 or (nx,ny)!=(p.get("nx"),p.get("ny")):
        raise ValueError("Field grid dimensions")
    if grid.get("dx")!=p["widthM"]/nx or grid.get("dy")!=p["heightM"]/ny or grid.get("thicknessM")!=p["thicknessM"]:
        raise ValueError("Field grid spacing")
    if not finite(p.get("initialPressurePa")) or not finite(p.get("years")) or not 0<p["years"]<=50:
        raise ValueError("Field references")
    if not isinstance(frames,list) or not 2<=len(frames)<=14:raise ValueError("Field history")
    last=-1
    for f in frames:
        if not isinstance(f,dict) or not finite(f.get("timeS")) or f["timeS"]<=last:raise ValueError("Field time")
        last=f["timeS"]
        for key in ("temperatureC","pressureChangeBar"):
            v=f.get(key)
            if not isinstance(v,list) or len(v)!=nx*ny or not all(finite(x) for x in v):raise ValueError("Field values")
        if any(not 20<=v<=105 for v in f["temperatureC"]) or any(not 5e5<=p["initialPressurePa"]+v*1e5<=3e7 for v in f["pressureChangeBar"]):
            raise ValueError("Field domain")
    if frames[0]["timeS"]!=0 or abs(last-p["years"]*31557600)>.1:raise ValueError("Field duration")
    dep=candidates[0]
    return [manifest.record(data.id,"GroundSurf Thermal",a["projectId"],obj["sha256"],"result","Numerical doublet fields",obj["schema"],raw,
            dependencies=[dict(sha256=dep["contentSha256"],role="Reviewed Studio evidence")],
            metadata=dict(modelId=a["modelId"],revision=a["revision"],frame="LOCAL_METRES",qualification="Passive result receipt. No georeferenced overlay or independent solver rerun."))]
