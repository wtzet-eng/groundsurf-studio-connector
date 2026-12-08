"""Read a native GroundSurf Seismic survey receipt without executing its replay history."""
from ..core import scientific_manifest
from ..core.contracts import read_record, identity
from .persistent import Investigation
from .scientific_exchange import read_local


def inspect(raw):
    doc = read_record(raw, limit=1024**2)
    if doc["schema"] != "groundsurf.seismic.survey" or doc["version"] != 1:
        raise ValueError("Unsupported seismic survey format.")
    if not (1 <= len(doc["evidence"]) <= 64 and 1 <= len(doc["conditioning"]) <= 128):
        raise ValueError("Select a bounded survey with a saved processing receipt.")
    sources = {}
    for item in doc["evidence"]:
        key = item["hash"]
        identity(key)
        if key in sources or item["kind"] != "segy" or not 0 < item["bytes"] or not 0 < item["count"]:
            raise ValueError("Invalid SEG-Y source reference.")
        sources[key] = item
    receipts = []
    for group in doc["conditioning"].values():
        r = group["receipt"]
        source = sources[r["evidence"]]
        for field in ("input_sha256", "output_sha256", "original_headers_sha256", "mask_sha256"):
            identity(r[field])
        indices = r["indices"]
        if not (0 < len(indices) == len(set(indices)) == len(r["channels"])
                and all(type(i) is int and 0 <= i < source["count"] for i in indices)
                and r["steps"] == group["steps"] and r["ns"] > 0 and r["dt_us"] > 0):
            raise ValueError("Inconsistent trace selection, processing steps or sampling.")
        receipts.append(dict(record=r["record"], traces=len(indices), dt_us=r["dt_us"], samples=r["ns"]))
    return doc, receipts


def retain(data, name, raw):
    doc, receipts = inspect(raw)
    deps = [dict(sha256=item["hash"], role="referenced original SEG-Y") for item in doc["evidence"]]
    record = scientific_manifest.record(data.id, "QGIS Connector", data.id, "seismic/"+name,
        "result", name, "groundsurf.seismic.survey", raw, dependencies=deps,
        metadata=dict(stage="processing receipt", software=doc["software"], receipts=receipts,
                      domain="acquisition time", sourceVerification="external references only"))
    scientific_manifest.add(data.science, record)
    return record


def workflow(c):
    from qgis.PyQt.QtWidgets import QFileDialog
    from pathlib import Path
    name, _ = QFileDialog.getOpenFileName(c.dock, "Review saved GroundSurf Seismic processing", "", "Seismic survey (*.gsseismic)")
    if not name:
        return
    path = Path(name)
    panel = c.investigation
    data = Investigation.decode(panel.data.encode())
    record = retain(data, path.name, read_local(path, 1024**2))
    if c.assistant_dock.ask("Retain seismic processing history?",
            f"{len(record['metadata']['receipts'])} saved gather receipt(s). Original SEG-Y files are external references. Sampling is in time."):
        data.save(panel.recovery/(data.id+".gstransfer"))
        data.dirty = True
        panel.data = data
        panel.refresh()
        c.assistant_dock.say("Seismic processing history retained. Use GroundSurf Seismic for processing and geometry review.")
