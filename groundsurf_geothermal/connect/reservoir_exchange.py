"""Passive adapter from Studio's native grid ZIP to Thermal D1 evidence."""
import csv
import hashlib
import io
import math
import re
import zipfile

from ..core import scientific_manifest as manifest
from ..core.contracts import canonical, read_record, text

FORMAT = "groundsurf.reservoir-evidence.v1"
NATIVE = "groundsurf.studio.grid-archive.v1"
MAX_BYTES = 16 * 1024**2
STATES = ("active", "unsupported", "ambiguous", "fault-review")
HEADER = ["i", "j", "k", "x_m", "y_m", "z_m", "unit_code", "status", "fault_count"]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def triple(v, predicate):
    return isinstance(v, list) and len(v) == 3 and all(predicate(x) for x in v)


def numeric(x):
    return type(x) in (float, int) and math.isfinite(x)


def decode(raw, investigation_id):
    """No extraction, execution, property inference or coordinate transformation."""
    if len(raw) > MAX_BYTES:
        raise ValueError("Grid archive exceeds input limit.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            infos = z.infolist()
            if len(infos) != 2 or {i.filename for i in infos} != {"grid.csv", "grid-metadata.json"}:
                raise ValueError("Choose an original Studio numerical grid ZIP.")
            if sum(i.file_size for i in infos) > MAX_BYTES or any(i.flag_bits & 1 for i in infos):
                raise ValueError("Grid archive exceeds expanded size limit or is encrypted.")
            meta = read_record(z.read("grid-metadata.json"), limit=MAX_BYTES)
            rows = csv.reader(io.StringIO(z.read("grid.csv").decode("utf-8"), newline=""))
    except (zipfile.BadZipFile, RuntimeError, UnicodeError, NotImplementedError) as exc:
        raise ValueError("Invalid Studio grid archive.") from exc
    if not isinstance(meta, dict) or meta.get("format") not in ("groundsurf-cartesian-grid-preview-v1", "groundsurf-cartesian-grid-preview-v2"):
        raise ValueError("Unsupported Studio grid version.")
    for key in ("projectId", "crs", "verticalDatum"):
        text(meta.get(key), 240)
    # Studio grid exports use metres and positive-up elevations. Do not guess a geographic frame.
    if not re.fullmatch(r"EPSG:(?:258(?:2[8-9]|3[0-8])|32[67](?:0[1-9]|[1-5][0-9]|60))", meta["crs"]):
        raise ValueError("This bridge supports declared metre UTM grids only; review other frames manually.")
    if not isinstance(meta.get("sourceSha256"), str) or not re.fullmatch(r"[a-f0-9]{64}", meta["sourceSha256"]):
        raise ValueError("Missing Studio source identity.")
    if meta.get("axisOrder") != "X fastest, then Y, then Z; zero-based indices; origin is minimum cell corner":
        raise ValueError("Unknown grid axis convention.")
    dims, origin, spacing = (meta.get(k) for k in ("dimensions", "origin", "spacing"))
    if (not triple(dims, lambda n: type(n) is int and 1 <= n <= 200) or math.prod(dims) > 100000
            or not triple(origin, numeric) or not triple(spacing, lambda n: numeric(n) and n > 0)):
        raise ValueError("Invalid grid geometry.")
    units = meta.get("units")
    if not isinstance(units, list) or not 1 <= len(units) <= 500:
        raise ValueError("Missing geological codebook.")
    for i, unit in enumerate(units, 1):
        if not isinstance(unit, dict) or type(unit.get("code")) is not int or unit["code"] != i:
            raise ValueError("Invalid unit codebook.")
        text(unit.get("name"), 500)
    header = HEADER + (["fault_side"] if meta["format"].endswith("v2") else [])
    if next(rows, None) != header:
        raise ValueError("Invalid grid columns.")
    nx, ny, nz = dims
    status, values = [], []
    counts = dict.fromkeys(STATES, 0)
    for index, row in enumerate(rows):
        if index >= math.prod(dims) or len(row) != len(header):
            raise ValueError("Invalid grid row count or width.")
        ijk = [index % nx, (index // nx) % ny, index // (nx * ny)]
        if [int(v) for v in row[:3]] != ijk:
            raise ValueError("Grid cell order mismatch.")
        xyz = [float(v) for v in row[3:6]]
        if not all(math.isfinite(x) and math.isclose(x, origin[a] + (ijk[a] + .5)*spacing[a],
                                                    rel_tol=0, abs_tol=1e-6) for a, x in enumerate(xyz)):
            raise ValueError("Grid cell centre mismatch.")
        code, state, fault_count = int(row[6]), row[7], int(row[8])
        if (state not in STATES or not 0 <= code <= len(units) or fault_count < 0
                or state == "active" and (code == 0 or fault_count != 0)
                or state == "fault-review" and (code == 0 or fault_count == 0)
                or state in ("unsupported", "ambiguous") and code != 0):
            raise ValueError("Invalid geological cell classification.")
        status.append(state)
        values.append(code if state == "active" else None)
        counts[state] += 1
    if len(status) != math.prod(dims) or counts != meta.get("counts"):
        raise ValueError("Grid inventory mismatch.")
    # Native export contains no persistent grid ID. The geometry identifies a logical
    # grid slot; the archive digest distinguishes revisions, including metadata.
    model = "studio-grid-" + sha(canonical([meta["projectId"], meta["crs"], meta["verticalDatum"], origin, spacing, dims]))[:32]
    revision = sha(raw)
    prov = dict(origin="interpreted", source="Studio grid ZIP SHA-256 " + revision)
    evidence = dict(schema=FORMAT, id=investigation_id, modelId=model, revision=revision,
                    crs=meta["crs"], verticalDatum=meta["verticalDatum"], xyUnit="m", zUnit="m",
                    zAxis="elevation-up", objects=[
                        dict(id="grid", kind="grid", category="geometry", unit="m", dependsOn=[],
                             provenance=prov, uncertainty=None, origin=origin, spacing=spacing, cells=dims,
                             order="x-fastest", status=status),
                        dict(id="zones", kind="zone", category="interpretation", unit="1", dependsOn=["grid"],
                             provenance=prov, uncertainty=None, gridId="grid", values=values, codebook=units)])
    out = canonical(evidence)
    if len(out) > 4_000_000:
        raise ValueError("Converted evidence exceeds Thermal D1 file limit.")
    return meta, evidence, out


def records(data, raw):
    meta, evidence, out = decode(raw, data.id)
    model = evidence["modelId"]
    original = manifest.record(data.id, "GroundSurf Studio", meta["projectId"], model,
                               "model", "Studio grid archive", NATIVE, raw,
                               dependencies=[dict(sha256=meta["sourceSha256"], role="Studio source evidence")],
                               metadata=dict(crs=meta["crs"], verticalDatum=meta["verticalDatum"],
                                             counts=meta["counts"], association="human-linked"))
    converted = manifest.record(data.id, "QGIS Connector", meta["projectId"], model,
                                "model", "Thermal reservoir evidence", FORMAT, out,
                                dependencies=[dict(sha256=original["contentSha256"], role="Original Studio grid ZIP")],
                                metadata=dict(crs=meta["crs"], verticalDatum=meta["verticalDatum"],
                                              counts=meta["counts"], modelId=model,
                                              limitations="Geometry and active geological codes only; no inferred reservoir or thermal properties. Fault-review cells excluded from properties. Full original ZIP retained."))
    return [original, converted]


def draft_project(evidence):
    import uuid
    return dict(schema="groundsurf.thermal.open-loop.v1",
                id=str(uuid.uuid5(uuid.UUID(evidence["id"]), evidence["modelId"])),
                fields={}, sensitivity={}, evidence=evidence)


def returned(data, raw, obj):
    """Retain a D1 saved project as passive, not independently validated science."""
    evidence = obj.get("evidence")
    if not isinstance(evidence, dict) or evidence.get("id") != data.id:
        raise ValueError("The Thermal project does not belong to this investigation.")
    text(evidence.get("modelId"), 240)
    if obj.get("id") != draft_project(evidence)["id"]:
        raise ValueError("The Thermal project has a different draft identity.")
    matched = [r for r in data.science["records"] if r["format"] == FORMAT and
               manifest.payload(r) == canonical(evidence)]
    if not matched:
        raise ValueError("Return the exact reviewed Studio evidence first.")
    model = matched[-1]
    fields, sensitivity = obj.get("fields"), obj.get("sensitivity")
    if not isinstance(fields, dict) or len(fields) > 100 or not isinstance(sensitivity, dict) or len(sensitivity) > 20:
        raise ValueError("Invalid Thermal project inventory.")
    for key, value in fields.items():
        text(key, 100)
        if (not isinstance(value, dict) or set(value) != {"value", "origin", "source"}
                or value["origin"] not in ("unknown", "measured", "regional", "interpreted", "modelled", "assumed")
                or not isinstance(value["source"], str) or len(value["source"]) > 2400
                or value["origin"] == "unknown" and value["value"] is not None
                or value["origin"] != "unknown" and not (numeric(value["value"]) or isinstance(value["value"], str))):
            raise ValueError("Invalid Thermal parameter provenance.")
        if value["origin"] not in ("unknown", "assumed"):
            text(value["source"], 2400)
    # The original D1 project can contain a reported calculation. It is intentionally
    # not registered as a solver-verified result; D1 itself must re-evaluate it.
    return [manifest.record(data.id, "GroundSurf Thermal", obj["id"], evidence["modelId"],
                            "assumption", "Returned Thermal D1 project",
                            obj["schema"], raw,
                            dependencies=[dict(sha256=model["contentSha256"], role="Exact attached reservoir evidence")],
                            metadata=dict(modelId=evidence["modelId"], parameters=len(fields),
                                          limitations="Passive project receipt. Reported calculations are not authenticated or independently recomputed by Connector. Reopen in Thermal for validation."))]


def reference_profile(evidence, x, y, collar, depth, ident="MODEL-REFERENCE"):
    """Extract a cell-centre geological interpretation, never a measured borehole."""
    if not all(numeric(v) for v in (x, y, collar, depth)) or not 1 <= depth <= 100:
        raise ValueError("Choose finite metric coordinates and a profile no deeper than 100 m.")
    grid, zone = evidence["objects"]
    if grid["kind"] != "grid" or zone["kind"] != "zone" or evidence["zAxis"] != "elevation-up":
        raise ValueError("Choose a converted Studio grid in elevation coordinates.")
    origin, spacing, dims = grid["origin"], grid["spacing"], grid["cells"]
    nx, ny, nz = dims
    i, j = (math.floor((v-origin[a])/spacing[a]) for a,v in enumerate((x,y)))
    if not (0 <= i < nx and 0 <= j < ny):
        raise ValueError("Reference location lies outside the grid.")
    # Intersect the actual vertical depth range with the selected column, not
    # a sum of centres. Refuse any interval without supported geology.
    intervals = []
    for k in range(nz-1, -1, -1):
        a = max(0., collar-(origin[2]+(k+1)*spacing[2]))
        b = min(depth, collar-(origin[2]+k*spacing[2]))
        if b-a <= 1e-8:
            continue
        index = i + nx*(j+ny*k)
        code = zone["values"][index]
        if grid["status"][index] != "active" or type(code) is not int:
            raise ValueError("Profile crosses unsupported, ambiguous or fault-review cells.")
        if intervals and intervals[-1][2] == code and abs(intervals[-1][1]-a)<1e-7:
            intervals[-1][1] = b
        else:
            intervals.append([a,b,code])
    if not intervals or abs(intervals[0][0])>1e-7 or abs(intervals[-1][1]-depth)>1e-7:
        raise ValueError("Grid does not cover the complete reference depth.")
    if any(abs(a[1]-b[0])>1e-7 for a,b in zip(intervals,intervals[1:])):
        raise ValueError("Incomplete reference column.")
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow("borehole_id,x_m,y_m,collar_z_m,from_depth_m,to_depth_m,unit,source,crs,vertical_datum".split(","))
    text(ident,100)
    for start,end,code in intervals:
        name = zone["codebook"][code-1]["name"]
        text(name,100)
        writer.writerow([ident,x,y,collar,round(start,8),round(end,8),name,
                         "MODEL INTERPRETATION (not measured) · Studio grid "+evidence["revision"],
                         evidence["crs"],evidence["verticalDatum"]])
    return output.getvalue().encode("utf-8")
