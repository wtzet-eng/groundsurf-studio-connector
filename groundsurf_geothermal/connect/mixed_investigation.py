"""One bounded Flemish investigation. Preserve independent scientific evidence."""

import base64
import datetime
import hashlib
import json
from pathlib import Path
import math
import uuid

from osgeo import gdal, osr

from . import dhmv_terrain as dtm, dov_profiles as dov, handoff
from .research_http import fetch
from .resource_research import obtain, resource, save_evidence

ORTHO = "https://geo.api.vlaanderen.be/OMWRGBMRVL/wms"
ROLES = {
    "terrain": ("dtm.tif", "terrain-source.json", "terrain-preview.json"),
    "imagery": ("ortho.png", "ortho-source.json"),
    "boreholes": ("boreholes.gstransfer",),
    "cpt": ("cpt.gstransfer",),
}
MAX = 16 * 1024**2


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf8")


def native_extent(bounds):
    params, _ = dtm.request(bounds)
    return [int(v) for v in params["bbox"].split(",")]


def geographic(bounds):
    source, target = osr.SpatialReference(), osr.SpatialReference()
    source.ImportFromEPSG(31370)
    target.ImportFromEPSG(4326)
    for s in (source, target):
        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    tr = osr.CoordinateTransformation(source, target)
    x, y, X, Y = bounds
    points = [tr.TransformPoint(a, b) for a in (x, X) for b in (y, Y)]
    # DOV geographic coordinates may be rounded. Explicitly approve the buffered
    # query rectangle; native XY is used only for the separately labelled locator.
    return [
        min(p[0] for p in points) - 0.0001,
        min(p[1] for p in points) - 0.0001,
        max(p[0] for p in points) + 0.0001,
        max(p[1] for p in points) + 0.0001,
    ]


def acquire_terrain(root, bounds, cancel):
    source = root / "native-terrain"
    source.mkdir()
    path, meta = dtm.acquire(source, bounds, cancel)
    ds = gdal.OpenEx(str(path), allowed_drivers=["GTiff"])
    band = ds.GetRasterBand(1)
    w, h = ds.RasterXSize, ds.RasterYSize
    nx, ny = min(w, 128), min(h, 128)
    values = band.ReadAsArray()
    mask = band.GetMaskBand().ReadAsArray()
    xs = [min(w - 1, math.floor((i + 0.5) * w / nx)) for i in range(nx)]
    ys = [min(h - 1, math.floor((i + 0.5) * h / ny)) for i in range(ny)]
    preview = dict(
        nx=nx,
        ny=ny,
        u=[(i + 0.5) / w for i in xs],
        v=[(i + 0.5) / h for i in ys],
        z=[float(values[j, i]) if mask[j, i] else None for j in ys for i in xs],
        source_sha256=meta["sha256"],
    )
    band = ds = None
    (root / "dtm.tif").write_bytes(path.read_bytes())
    dump(root / "terrain-source.json", meta)
    dump(root / "terrain-preview.json", preview)


def acquire_imagery(root, bounds, cancel):
    x, y, X, Y = bounds
    params = dict(
        service="WMS",
        version="1.1.1",
        request="GetMap",
        layers="Ortho",
        styles="",
        srs=dtm.CRS,
        bbox=",".join(map(str, bounds)),
        width=X - x,
        height=Y - y,
        format="image/png",
    )
    raw = fetch(ORTHO, params, cancel, 4 * 1024**2)
    if (
        not raw.startswith(b"\x89PNG\r\n\x1a\n")
        or raw[12:16] != b"IHDR"
        or [int.from_bytes(raw[i : i + 4], "big") for i in (16, 20)] != [X - x, Y - y]
    ):
        raise ValueError("Unexpected orthophoto portrayal dimensions.")
    name = "/vsimem/gs-ortho-" + uuid.uuid4().hex + ".png"
    ds = None
    try:
        gdal.FileFromMemBuffer(name, raw)
        ds = gdal.OpenEx(name, allowed_drivers=["PNG"])
        if (
            ds is None
            or ds.RasterCount != 3
            or not all(ds.GetRasterBand(i).DataType == gdal.GDT_Byte for i in range(1, 4))
        ):
            raise ValueError("Expected RGB orthophoto portrayal.")
        data = ds.ReadAsArray()
        if data is None or all(b.min() == b.max() for b in data):
            raise ValueError("Uniform imagery; coverage uncertain.")
    finally:
        ds = None
        gdal.Unlink(name)
    (root / "ortho.png").write_bytes(raw)
    dump(
        root / "ortho-source.json",
        dict(
            source=ORTHO,
            publisher="Digitaal Vlaanderen",
            layer="Ortho",
            request=params,
            acquired=now(),
            sha256=hashlib.sha256(raw).hexdigest(),
            licence="Review published source terms before redistribution.",
            note=(
                "Most recent winter orthophoto mosaic, WMS portrayal at 1 m requested pixel spacing; "
                "source resolution and acquisition date not verified."
            ),
        ),
    )


def acquire_dov(root, role, bounds, cancel):
    lith = role == "boreholes"
    r = resource(
        "DOV published lithological descriptions" if lith else "DOV CPT measurements",
        "Databank Ondergrond Vlaanderen",
        dov.LITH if lith else dov.CPT,
        "WFS",
        dov.TERMS,
        dov.LITH_LAYER if lith else dov.CPT_LAYER,
        "BE",
    )
    folder = root / ("source-" + role)
    folder.mkdir()
    raw, assessment = obtain(r, bounds, False, cancel)
    save_evidence(folder, r, bounds, raw, assessment)
    (root / ROLES[role][0]).write_bytes(handoff.prepare(folder, False))
    return assessment


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def archive(root, manifest):
    files = {}
    members = []
    total = 0
    for role, status in manifest["statuses"].items():
        if status["state"] not in ("acquired", "partially acquired"):
            continue
        for name in ROLES[role]:
            p = root / name
            if p.is_symlink() or not p.is_file() or p.stat().st_size > 4 * 1024**2:
                raise ValueError("Missing, linked or oversized investigation member.")
            raw = p.read_bytes()
            total += len(raw)
            if total > MAX:
                raise ValueError("Investigation exceeds local limit.")
            files[name] = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            members.append(dict(path=name, bytes=base64.b64encode(raw).decode("ascii")))
    manifest["files"] = files
    dump(root / "mixed.json", manifest)
    members.insert(
        0,
        dict(
            path="mixed.json",
            bytes=base64.b64encode((root / "mixed.json").read_bytes()).decode("ascii"),
        ),
    )
    temp = root / "investigation.tmp"
    temp.write_text(
        json.dumps(dict(version=1, members=members), separators=(",", ":")), encoding="ascii"
    )
    temp.replace(root / "Investigation.gstransfer")


def acquire(root, bounds, roles, cancel):
    root = Path(root)
    if not roles or not set(roles) <= set(ROLES):
        raise ValueError("Unsupported selected investigation categories.")
    bounds = native_extent(bounds)
    wgs = geographic(bounds)
    manifest = dict(
        schema="groundsurf-mixed/1",
        horizontal_crs=dtm.CRS,
        native_bounds=bounds,
        query_bounds=wgs,
        created=now(),
        statuses={r: dict(state="pending", note="Not yet acquired") for r in ROLES if r in roles},
    )
    archive(root, manifest)
    for role in manifest["statuses"]:
        if cancel():
            break
        try:
            if role == "terrain":
                acquire_terrain(root, bounds, cancel)
                note = "Native DTM; TAW documented by source."
            elif role == "imagery":
                acquire_imagery(root, bounds, cancel)
                note = (
                    "WMS orthophoto portrayal; acquisition date and native resolution unverified."
                )
            else:
                result = acquire_dov(root, role, wgs, cancel)
                count = result["details_acquired"]
                unresolved = result["details_unresolved"]
                note = f"{count} detailed records; {unresolved} headers need review. Bounded, not exhaustive."
                manifest["statuses"][role] = dict(
                    state="partially acquired" if unresolved else "acquired", note=note
                )
                archive(root, manifest)
                continue
            manifest["statuses"][role] = dict(state="acquired", note=note)
        except InterruptedError:
            manifest["statuses"][role] = dict(
                state="cancelled", note="Interrupted; earlier evidence retained."
            )
            archive(root, manifest)
            break
        except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
            manifest["statuses"][role] = dict(state="unavailable", note=str(exc)[:300])
        archive(root, manifest)
    if cancel() or any(v["state"] == "cancelled" for v in manifest["statuses"].values()):
        for status in manifest["statuses"].values():
            if status["state"] == "pending":
                status.update(state="cancelled", note="Not attempted.")
        archive(root, manifest)
    return root, manifest


def verified_payload(path):
    """Read only a bounded, fixed-inventory local mixed archive for browser injection."""
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 24 * 1024**2:
        raise ValueError("Missing or oversized investigation archive.")
    with path.open("rb") as handle:
        raw = handle.read(24 * 1024**2 + 1)
    if len(raw) > 24 * 1024**2:
        raise ValueError("Oversized investigation archive.")
    return validate_payload(raw)


def validate_payload(raw):
    if len(raw) > 24 * 1024**2:
        raise ValueError("Oversized investigation archive.")
    obj = json.loads(raw)
    allowed = {"mixed.json"} | {name for members in ROLES.values() for name in members}
    if (
        not isinstance(obj, dict)
        or set(obj) != {"version", "members"}
        or obj["version"] != 1
        or not isinstance(obj["members"], list)
        or not 1 <= len(obj["members"]) <= len(allowed)
    ):
        raise ValueError("Invalid investigation archive.")
    decoded = {}
    for member in obj["members"]:
        if (
            not isinstance(member, dict)
            or set(member) != {"path", "bytes"}
            or member["path"] not in allowed
            or member["path"] in decoded
            or not isinstance(member["bytes"], str)
            or len(member["bytes"]) > 5592410
        ):
            raise ValueError("Invalid investigation member.")
        data = base64.b64decode(member["bytes"], validate=True)
        if len(data) > 4 * 1024**2:
            raise ValueError("Oversized investigation member.")
        decoded[member["path"]] = data
    manifest_raw = decoded.pop("mixed.json", b"")
    if not 0 < len(manifest_raw) <= 32000 or sum(map(len, decoded.values())) > MAX:
        raise ValueError("Invalid investigation manifest or size.")
    manifest = json.loads(manifest_raw)
    if manifest.get("schema") != "groundsurf-mixed/1":
        raise ValueError("Unsupported investigation schema.")
    statuses = manifest["statuses"]
    if not isinstance(statuses, dict) or not statuses or not set(statuses) <= set(ROLES):
        raise ValueError("Invalid investigation statuses.")
    expected = set()
    for role, status in statuses.items():
        if status["state"] not in (
            "acquired",
            "partially acquired",
            "pending",
            "cancelled",
            "unavailable",
        ):
            raise ValueError("Invalid acquisition status.")
        if status["state"] in ("acquired", "partially acquired"):
            expected.update(ROLES[role])
    if set(decoded) != expected or set(manifest["files"]) != expected:
        raise ValueError("Unexpected investigation inventory.")
    for name, data in decoded.items():
        rec = manifest["files"][name]
        if rec["bytes"] != len(data) or rec["sha256"] != hashlib.sha256(data).hexdigest():
            raise ValueError("Investigation checksum mismatch.")
    # Only fixed names and validated base64 strings enter the embedded script.
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True).encode("ascii")
