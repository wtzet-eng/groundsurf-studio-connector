"""Recognise original supported local QGIS evidence, never arbitrary layer exports."""
import json
from pathlib import Path
from . import handoff, persistent

SOURCES = {
    "https://services.bgr.de/arcgis/rest/services/geologie/gbl/MapServer/2",
    "https://gdi.berlin.de/services/wfs/bohrdaten",
    "https://data.geus.dk/geusmap/ows/25832.jsp",
    "https://api.sgu.se/oppnadata/jordlagerfoljder/ogc/features/v1",
}


def collect(project, data):
    """Stage supported project layers; excluded existing packages stay excluded."""
    staged = persistent.Investigation.decode(data.encode())
    report = []
    roots = set()
    for layer in project.mapLayers().values():
        # Returned scientific products must never be treated as observations.
        digest = layer.customProperty("groundsurf/resultSha256", "") if hasattr(layer, "customProperty") else ""
        if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
            continue
        try:
            if not layer.isValid() or layer.providerType() not in ("gdal", "ogr"):
                raise ValueError("Not a supported local evidence provider")
            path = Path(layer.source())
            if not path.is_absolute() or path.is_symlink() or not path.is_file():
                raise ValueError("Not an original local evidence file")
            if layer.providerType() == "gdal":
                root = path.parent.parent
                if path.relative_to(root).as_posix() not in (
                    "terrain/dem.tif", "imagery/orthophoto.tif"
                ) or not (root / "manifest.json").is_file():
                    raise ValueError("No verified GroundSurf landscape package")
                if root in roots:
                    report.append((layer.name(), "Included with landscape package"))
                    continue
                raw = handoff.prepare(root, False)
                roots.add(root)
                label = "Landscape · " + root.parent.name
            else:
                if path.suffix.lower() != ".geojson" or path.stat().st_size > 8 * 1024**2:
                    raise ValueError("Not a supported original borehole GeoJSON")
                raw_bytes = persistent.bounded(path)
                obj = json.loads(raw_bytes)
                if (obj.get("groundsurf", {}).get("source") not in SOURCES
                        or obj.get("crs") or layer.crs().authid() != "EPSG:4326"
                        or layer.isEditable() or layer.subsetString()):
                    raise ValueError("Source, CRS, edit or filter requires separate review")
                raw = persistent.wrap("boreholes.geojson", raw_bytes)
                label = layer.name()
            added = staged.add(raw, label[:160])
            report.append((layer.name(), "New evidence" if added else "Already in investigation (selection unchanged)"))
        except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
            report.append((layer.name(), "Not added: " + str(exc)))
    return staged, report


def scene_payload(data):
    """Derived horizontal display coordinates, tied to original package identities."""
    import base64
    import math
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject, QgsPointXY
    selected = json.loads(data.encode(selected=True))
    terrain = None
    points = []
    for item in selected["items"]:
        members = {m["path"]: m["bytes"] for m in json.loads(item["transfer"])["members"]}
        if "manifest.json" in members and terrain is None:
            terrain = (item, json.loads(base64.b64decode(members["manifest.json"])))
        if set(members) == {"boreholes.geojson"}:
            points.append((item, json.loads(base64.b64decode(members["boreholes.geojson"]))))
    if terrain and points:
        item, manifest = terrain
        target = QgsCoordinateReferenceSystem.fromWkt(manifest["grid"]["crsWkt"])
        if target.isValid() and not target.isGeographic():
            tx = QgsCoordinateTransform(
                QgsCoordinateReferenceSystem("EPSG:4326"), target, QgsProject.instance()
            )
            west, south, east, north = manifest["frame"]["extent"]
            groups = []
            for package, coll in points:
                if coll.get("crs") or coll.get("groundsurf", {}).get("source") not in SOURCES:
                    continue
                rows = []
                for i, f in enumerate(coll["features"]):
                    try:
                        x, y = f["geometry"]["coordinates"]
                        pt = tx.transform(QgsPointXY(x, y))
                        u, v = (pt.x() - west) / (east - west), (north - pt.y()) / (north - south)
                        if math.isfinite(u) and math.isfinite(v) and 0 <= u <= 1 and 0 <= v <= 1:
                            rows.append([i, u, v])
                    except (ValueError, RuntimeError, TypeError):
                        continue
                groups.append(dict(package=package["sha256"], total=len(coll["features"]), rows=rows))
            selected["scene_layout"] = dict(
                version=1, terrain=item["sha256"], method="QGIS horizontal CRS transform",
                crs=target.authid() or target.toWkt(), groups=groups,
            )
    raw = persistent.compact(selected).encode()
    if len(raw) > persistent.LIMIT:
        raise ValueError("Scene transfer exceeds the local archive limit.")
    return raw
