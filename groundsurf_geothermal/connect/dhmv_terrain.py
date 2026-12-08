"""Flemish DHMV II native 1 m DTM WCS. Numerical raster, not map portrayal."""

import datetime
import hashlib
import json
import math
from pathlib import Path
import uuid

import numpy as np
from osgeo import gdal

from .research_http import fetch

SOURCE = "https://geo.api.vlaanderen.be/DHMV/wcs"
COVERAGE = "DHMVII_DTM_1m"
CRS = "EPSG:31370"
MAX_SIDE = 512
MAX_BYTES = 4 * 1024**2
METADATA = (
    "https://www.vlaanderen.be/datavindplaats/catalogus/"
    "digitaal-hoogtemodel-vlaanderen-ii-dtm-raster-1-m"
)
VERTICAL_DOC = "https://www.vlaanderen.be/geopunt/aan-de-slag/de-kaart-gebruiken/hoogteprofiel"


def supports(bounds):
    return (
        len(bounds) == 4
        and 2.45 <= bounds[0] < bounds[2] <= 6.01
        and 50.63 <= bounds[1] < bounds[3] <= 51.56
    )


def request(bounds):
    if len(bounds) != 4 or not all(math.isfinite(v) for v in bounds):
        raise ValueError("Invalid native terrain extent.")
    x, y, X, Y = bounds
    x, y, X, Y = math.floor(x), math.floor(y), math.ceil(X), math.ceil(Y)
    width, height = X - x, Y - y
    if not (
        17000 <= x < X <= 264000
        and 148000 <= y < Y <= 250000
        and 2 <= width <= MAX_SIDE
        and 2 <= height <= MAX_SIDE
    ):
        raise ValueError("Select a smaller local area (2–512 m per side) for the 1 m DTM.")
    return (
        dict(
            service="WCS",
            version="1.0.0",
            request="GetCoverage",
            coverage=COVERAGE,
            format="GeoTIFF",
            crs=CRS,
            bbox=f"{x},{y},{X},{Y}",
            width=width,
            height=height,
            interpolation="nearest neighbor",
        ),
        (x, 1, 0, Y, 0, -1),
    )


def validate(raw, params, affine):
    if len(raw) > MAX_BYTES or not raw.startswith((b"II*\x00", b"MM\x00*")):
        raise ValueError("Expected a bounded numerical GeoTIFF.")
    name = "/vsimem/groundsurf-dhmv-" + uuid.uuid4().hex + ".tif"
    ds = None
    try:
        gdal.FileFromMemBuffer(name, raw)
        ds = gdal.OpenEx(name, allowed_drivers=["GTiff"])
        if (
            ds is None
            or ds.RasterCount != 1
            or (ds.RasterXSize, ds.RasterYSize) != (params["width"], params["height"])
            or ds.GetSpatialRef() is None
            or ds.GetSpatialRef().GetAuthorityCode(None) != "31370"
            or any(abs(a - b) > 1e-7 for a, b in zip(ds.GetGeoTransform(), affine))
        ):
            raise ValueError("Unexpected DHMV dimensions, grid or horizontal reference.")
        band = ds.GetRasterBand(1)
        if (
            band.DataType != gdal.GDT_Float32
            or band.GetColorTable() is not None
            or band.GetNoDataValue() != -9999
            or band.GetUnitType().lower() not in ("", "m", "metre", "meter")
        ):
            raise ValueError("Unexpected DHMV elevation band or NoData definition.")
        values = band.ReadAsArray()
        mask = band.GetMaskBand().ReadAsArray() != 0
        if values is None or not mask.any() or not np.isfinite(values[mask]).all():
            raise ValueError("No valid finite terrain samples.")
        return dict(
            dimensions=[ds.RasterXSize, ds.RasterYSize],
            valid_cells=int(mask.sum()),
            nodata=-9999,
            minimum_m=float(values[mask].min()),
            maximum_m=float(values[mask].max()),
            affine=list(affine),
        )
    finally:
        ds = None
        gdal.Unlink(name)


def acquire(folder, bounds, cancel, download=fetch):
    params, affine = request(bounds)
    raw = download(SOURCE, params, cancel, MAX_BYTES)
    result = validate(raw, params, affine)
    if cancel():
        raise InterruptedError("Terrain acquisition cancelled.")
    folder = Path(folder)
    target = folder / "DHMVII_DTM_1m.tif"
    with target.open("xb") as handle:
        handle.write(raw)
    manifest = dict(
        schema="groundsurf-native-dtm/1",
        publisher="Digitaal Vlaanderen",
        source=SOURCE,
        metadata=METADATA,
        vertical_reference_source=VERTICAL_DOC,
        source_product=COVERAGE,
        role="DTM",
        source_resolution_m=1,
        horizontal_crs=CRS,
        vertical_reference="TAW (published product documentation)",
        elevation_units="m",
        acquisition_period="2013–2015",
        request=params,
        acquired=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        processing="Native-aligned rectangular WCS subset; not polygon clipped.",
        licence="Open Data License Flanders; review source terms.",
        sha256=hashlib.sha256(raw).hexdigest(),
        size=len(raw),
        validation=result,
    )
    (folder / "terrain-source.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    return target, manifest
