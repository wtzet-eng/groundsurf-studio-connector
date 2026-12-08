"""Local RD/NAP investigation pilot. Retain completed acquisitions on failure."""

import datetime
import hashlib
import json
import math
from pathlib import Path
import tempfile
from urllib.parse import urlencode
from urllib.request import build_opener

from osgeo import gdal, ogr

from .bro_profiles import query_bro, write_profiles
from .inference import NoRedirect
from .package import create_package
from .raster import open_tif

AHN = "https://service.pdok.nl/rws/ahn/wcs/v1_0"
AERIAL = "https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0"
RD = "EPSG:28992"


def raster_request(url, params, path, cancel):
    with build_opener(NoRedirect()).open(url + "?" + urlencode(params), timeout=35) as response:
        data = response.read(8 * 1024**2 + 1)
    if cancel():
        raise InterruptedError("Investigation cancelled.")
    if len(data) > 8 * 1024**2 or not data.startswith((b"II*\x00", b"MM\x00*", b"\xff\xd8\xff")):
        raise ValueError("Unexpected or oversized PDOK raster.")
    path.write_bytes(data)


def acquire(parent, bounds, polygon_wkt, cancel, profiles=query_bro):
    area = ogr.CreateGeometryFromWkt(polygon_wkt)
    x, X, y, Y = area.GetEnvelope()
    width, height = math.ceil((X - x) / 2), math.ceil((Y - y) / 2)
    if not (2 <= width <= 1024 and 2 <= height <= 1024):
        raise ValueError("Choose a local area between 4 m and 2 km across.")
    X, y = x + 2 * width, Y - 2 * height
    root = Path(tempfile.mkdtemp(prefix="GroundSurf-investigation-", dir=parent))
    notes = []
    crs = {"type": "name", "properties": {"name": RD}}
    cut = root / "area.geojson"
    cut.write_text(
        json.dumps(
            dict(
                type="FeatureCollection",
                crs=crs,
                features=[
                    dict(type="Feature", properties={}, geometry=json.loads(area.ExportToJson()))
                ],
            )
        )
    )
    common = dict(BBOX=f"{x},{y},{X},{Y}", WIDTH=width, HEIGHT=height)
    dtm = dict(
        common,
        SERVICE="WCS",
        REQUEST="GetCoverage",
        VERSION="1.0.0",
        COVERAGE="dtm_05m",
        FORMAT="GEOTIFF",
        CRS=RD,
    )
    rgb = dict(
        common,
        SERVICE="WMS",
        REQUEST="GetMap",
        VERSION="1.1.1",
        LAYERS="2025_ortho25",
        FORMAT="image/jpeg",
        SRS=RD,
        STYLES="",
    )
    for url, params, name in [(AHN, dtm, "ahn.tif"), (AERIAL, rgb, "aerial.jpg")]:
        if cancel():
            raise InterruptedError(f"Cancelled. Completed sources remain in {root}")
        try:
            raster_request(url, params, root / name, cancel)
        except (OSError, ValueError) as exc:
            if cancel():
                raise InterruptedError(f"Cancelled. Completed sources remain in {root}") from exc
            notes.append(f"{name}: {exc}")
    dest = root / "scene"
    if (root / "ahn.tif").exists() and (root / "aerial.jpg").exists():
        try:
            dem = open_tif(root / "ahn.tif")
            affine = dem.GetGeoTransform()
            if (
                dem.GetSpatialRef().GetAuthorityCode(None) != "28992"
                or (dem.RasterXSize, dem.RasterYSize) != (width, height)
                or not all(
                    math.isclose(v, target, rel_tol=0, abs_tol=1e-5)
                    for v, target in zip(affine, (x, 2, 0, Y, 0, -2))
                )
            ):
                raise ValueError("AHN returned an unexpected horizontal reference or grid.")
            image = gdal.OpenEx(str(root / "aerial.jpg"), allowed_drivers=["JPEG"])
            if image is None or (image.RasterXSize, image.RasterYSize) != (width, height):
                raise ValueError(f"Unexpected aerial image grid. Sources retained in {root}")
            gdal.Translate(str(root / "ortho.tif"), image, outputSRS=RD, outputBounds=[x, Y, X, y])
            history = dict(
                terrain=AHN,
                imagery=AERIAL,
                requests=[dtm, rgb],
                acquired=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
            create_package(
                dest,
                [root / "ahn.tif"],
                [root / "ortho.tif"],
                [x, y, X, Y],
                RD,
                2,
                "DTM",
                "NAP",
                "PDOK / AHN and Beeldmateriaal Nederland (2025 orthophoto)",
                history,
                cancel=cancel,
                cutline=str(cut),
            )
        except (OSError, RuntimeError, ValueError) as exc:
            if cancel():
                raise InterruptedError(f"Cancelled. Completed sources remain in {root}") from exc
            notes.append(f"Landscape preparation incomplete: {exc}")
    try:
        coll = profiles(bounds, cancel)
        selected = []
        for feature in coll["features"]:
            p = feature["properties"]
            point = ogr.Geometry(ogr.wkbPoint)
            point.AddPoint_2D(p["native_x_m"], p["native_y_m"])
            if area.Intersects(point):
                selected.append(feature)
        coll["features"] = selected
        write_profiles(coll, root)
        coll.pop("original_xml")
        coll["groundsurf"].update(selected_area_wkt=polygon_wkt, selected_area_crs=RD)
        content = json.dumps(coll, allow_nan=False).encode()
        (root / "boreholes.geojson").write_bytes(content)
        if dest.exists():
            (dest / "boreholes.geojson").write_bytes(content)
            (dest / "investigation.json").write_text(
                json.dumps(
                    dict(
                        schema="groundsurf-investigation/1",
                        boreholes_sha256=hashlib.sha256(content).hexdigest(),
                        terrain_manifest_sha256=hashlib.sha256(
                            (dest / "manifest.json").read_bytes()
                        ).hexdigest(),
                        selected_area_wkt=polygon_wkt,
                        selected_area_crs=RD,
                    )
                )
            )
        notes.append(f"{len(selected)} structured profiles. BRO sampling is incomplete.")
    except (ValueError, OSError) as exc:
        if cancel():
            raise InterruptedError(f"Cancelled. Completed sources remain in {root}") from exc
        notes.append(f"BRO search incomplete: {exc}")
    notes.append("Geological map not acquired.")
    return root, dest if dest.exists() else None, notes
