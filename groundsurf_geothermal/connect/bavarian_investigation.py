"""Bavarian landscape, published map and borehole headers in one approved search."""

import datetime
import hashlib
import json
from pathlib import Path
import tempfile
from urllib.parse import urlencode
from urllib.request import build_opener

from osgeo import gdal, ogr, osr

from .catalogue import BavarianAdapter, NoRedirect
from .evidence_discovery import query_bgr
from .package import create_package

WMS = "https://www.lfu.bayern.de/gdi/wms/geologie/dgk25"
CREDIT = "Bayerisches Landesamt für Umwelt, www.lfu.bayern.de · CC BY 4.0"


def enrich(dest, bounds_wgs, area, cancel):
    manifest = (dest / "manifest.json").read_bytes()
    terrain = json.loads(manifest)
    extent = terrain["frame"]["extent"]
    width, height = terrain["grid"]["dimensions"]
    factor = max(1, width / 900, height / 900)
    width, height = max(1, round(width / factor)), max(1, round(height / factor))
    header = dict(
        schema="groundsurf-investigation/1",
        selected_area_crs="EPSG:25832",
        selected_area_wkt=area.ExportToWkt(),
        terrain_manifest_sha256=hashlib.sha256(manifest).hexdigest(),
    )
    notes = []
    if cancel():
        raise InterruptedError("Investigation cancelled.")
    params = dict(
        service="WMS",
        request="GetMap",
        version="1.1.1",
        layers="geoleinheit_dgk25",
        styles="",
        srs="EPSG:25832",
        format="image/png",
        transparent="TRUE",
        bbox=",".join(map(str, extent)),
        width=width,
        height=height,
    )
    try:
        with build_opener(NoRedirect()).open(WMS + "?" + urlencode(params), timeout=30) as reply:
            raw = reply.read(4 * 1024**2 + 1)
        if (
            not raw.startswith(b"\x89PNG\r\n\x1a\n")
            or len(raw) > 4 * 1024**2
            or int.from_bytes(raw[16:20], "big") != width
            or int.from_bytes(raw[20:24], "big") != height
        ):
            raise ValueError("Unexpected geological map image.")
        path = dest / "geological-map.png"
        path.write_bytes(raw)
        ds = gdal.OpenEx(str(path), allowed_drivers=["PNG"])
        if not ds or ds.RasterCount < 1:
            raise ValueError("Unreadable geological map.")
        rgba = (
            gdal.Translate("", ds, format="MEM", rgbExpand="rgba")
            if ds.GetRasterBand(1).GetColorTable()
            else ds
        )
        if rgba.RasterCount == 4 and not rgba.GetRasterBand(4).Checksum():
            raise ValueError("Map returned transparent cells throughout.")
        header["geological_map"] = dict(
            path=path.name,
            sha256=hashlib.sha256(raw).hexdigest(),
            extent=extent,
            crs="EPSG:25832",
            source=WMS,
            request=params,
            rights=CREDIT,
            retrieved_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        notes.append("LfU geological units map acquired (1:25,000).")
    except (OSError, RuntimeError, ValueError) as exc:
        notes.append(f"Geological map unavailable: {exc}")
    try:
        coll = query_bgr(bounds_wgs, cancel)
    except (ValueError, OSError, RuntimeError) as exc:
        if cancel():
            raise InterruptedError("Investigation cancelled.") from exc
        coll = dict(
            type="FeatureCollection",
            features=[],
            groundsurf=dict(
                source="https://services.bgr.de/arcgis/rest/services/geologie/gbl/MapServer/2",
                search_error=str(exc),
            ),
        )
        notes.append("BGR search incomplete.")
    src, dst = osr.SpatialReference(), osr.SpatialReference()
    src.ImportFromEPSG(4326)
    src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    dst.ImportFromEPSG(25832)
    tx = osr.CoordinateTransformation(src, dst)
    selected = []
    for f in coll["features"]:
        x, y, _ = tx.TransformPoint(*f["geometry"]["coordinates"])
        point = ogr.Geometry(ogr.wkbPoint)
        point.AddPoint_2D(x, y)
        if area.Intersects(point):
            selected.append(f)
    coll["features"] = selected
    raw = json.dumps(coll, allow_nan=False).encode()
    (dest / "boreholes.geojson").write_bytes(raw)
    header["boreholes_sha256"] = hashlib.sha256(raw).hexdigest()
    notes.append(
        f"{len(selected)} published locations. No verified geological intervals or collar datums."
    )
    header["limitations"] = notes
    (dest / "investigation.json").write_text(json.dumps(header))
    return notes


def acquire(parent, bounds_wgs, polygon_wkt, step, cancel):
    area = ogr.CreateGeometryFromWkt(polygon_wkt)
    x, X, y, Y = area.GetEnvelope()
    box = [x, y, X, Y]
    root = Path(tempfile.mkdtemp(dir=parent, prefix="GroundSurf-Bavaria-"))
    adapter = BavarianAdapter()
    dems, photos = adapter.acquire(box, root, cancel, lambda value: None)
    cut = root / "area.geojson"
    cut.write_text(
        json.dumps(
            dict(
                type="FeatureCollection",
                crs=dict(type="name", properties=dict(name=adapter.crs)),
                features=[
                    dict(type="Feature", properties={}, geometry=json.loads(area.ExportToJson()))
                ],
            )
        )
    )
    dest = root / "scene"
    create_package(
        dest,
        dems,
        photos,
        box,
        adapter.crs,
        step,
        "DTM",
        adapter.datum,
        adapter.rights,
        dict(tiles=adapter.plan(box), licence=adapter.licence),
        cancel=cancel,
        cutline=str(cut),
    )
    return root, dest, enrich(dest, bounds_wgs, area, cancel)
