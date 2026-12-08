"""Portable non-spatial OGC GeoPackage attributes for reviewed interval tables."""
import base64
import os
import tempfile
from pathlib import Path

from ..core.scientific_manifest import current
from . import table_schema as schema


def write_gpkg(data, record, target):
    from osgeo import ogr
    target = Path(target)
    if target.suffix.casefold() != ".gpkg" or target.exists():
        raise ValueError("Choose a new .gpkg filename.")
    if record["format"] != schema.FORMAT or len(record["dependencies"]) != 1:
        raise ValueError("Select a reviewed interval table.")
    meta = record["metadata"]
    sha = record["dependencies"][0]["sha256"]
    sources = [r for r in current(data.science) if r["contentSha256"] == sha
               and r["format"] == "text/delimited" and r["projectId"] == record["projectId"]
               and r["objectId"] not in data.science["archived"]]
    if len(sources) != 1:
        raise ValueError("Original table unavailable or ambiguous.")
    raw = base64.b64decode(sources[0]["payload"], validate=True)
    headers, rows, _ = schema.read(raw)
    values, _ = schema.validate(headers, rows, meta["mapping"], meta["depthUnit"])
    if schema.canonical(values) != base64.b64decode(record["payload"], validate=True):
        raise ValueError("Reviewed values disagree with the original table.")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        path = Path(temp) / "intervals.gpkg"
        db = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
        layer = db.CreateLayer("intervals", geom_type=ogr.wkbNone, options=["ASPATIAL_VARIANT=GPKG_ATTRIBUTES"])
        for name in (*values[0], "depth_reference", "source_sha256", "investigation_id", "object_id", "revision"):
            kind = {"sourceRecord": ogr.OFTInteger, "top_m": ogr.OFTReal, "base_m": ogr.OFTReal}.get(name, ogr.OFTString)
            if layer.CreateField(ogr.FieldDefn(name, kind)) != 0:
                raise ValueError("Failed to define interval fields.")
        for row in values:
            feature = ogr.Feature(layer.GetLayerDefn())
            for key, value in dict(row, depth_reference=meta["depthReference"], source_sha256=sha,
                                   investigation_id=data.id, object_id=record["objectId"], revision=record["revision"]).items():
                feature.SetField(key, value)
            if layer.CreateFeature(feature) != 0:
                raise ValueError("Failed to write interval.")
        feature = layer = db = None
        os.link(path, target)
