"""Reviewed scientific return import into persistent GeoPackage result layers."""
from pathlib import Path
import tempfile

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsFeature, QgsField, QgsGeometry, QgsPointXY,
    QgsProject, QgsVectorFileWriter, QgsVectorLayer, QgsSingleSymbolRenderer,
    QgsFillSymbol, QgsLineSymbol, QgsRendererRange, QgsGraduatedSymbolRenderer,
)
from qgis.PyQt.QtCore import QVariant, QStandardPaths
from qgis.PyQt.QtWidgets import QFileDialog

from . import scientific_return as protocol


def prepare_layer(result):
    crs = QgsCoordinateReferenceSystem(result["crs"])
    if (not crs.isValid() or crs.isGeographic() or crs.mapUnits() != Qgis.DistanceUnit.Meters
            or crs.authid() != result["crs"] or result["crs"] == "EPSG:3857"
            or not crs.toWkt().startswith(("PROJCS[", "PROJCRS["))):
        raise ValueError("QGIS could not verify the declared projected metre EPSG CRS.")
    section = result["kind"] == "section-line"
    shape = "LineString" if section else "Polygon"
    fields = protocol.SECTION_FIELDS if section else protocol.BODY_FIELDS
    layer = QgsVectorLayer(shape + "?crs=" + result["crs"], "Scientific result", "memory")
    if not layer.isValid() or layer.crs() != crs:
        raise ValueError("Could not initialise the verified spatial layer.")
    provider = layer.dataProvider()
    if not provider.addAttributes([QgsField(name, QVariant.Int if name == "patch"
                                            else QVariant.Double) for name in fields]):
        raise ValueError("Could not initialise scientific attributes.")
    layer.updateFields()
    rows = []
    for row in result["features"]:
        coords = row["geometry"]["coordinates"]
        if section:
            geom = QgsGeometry.fromPolylineXY([QgsPointXY(*p) for p in coords])
        else:
            geom = QgsGeometry.fromPolygonXY([[QgsPointXY(*p) for p in coords[0]]])
        if geom.isEmpty() or not geom.isGeosValid():
            raise ValueError("QGIS rejected the original result geometry.")
        measure = geom.length() if section else geom.area()
        if not protocol._near(measure, row["properties"]["length_m" if section else "area_m2"]):
            raise ValueError("QGIS geometric measurement disagrees with scientific result.")
        feature = QgsFeature(layer.fields())
        feature.setGeometry(geom)
        feature.setAttributes([row["properties"][name] for name in fields])
        rows.append(feature)
    ok, _ = provider.addFeatures(rows)
    if not ok or layer.featureCount() != len(rows):
        raise ValueError("Could not prepare all validated features.")
    layer.updateExtents()
    return layer


def duplicate(project, digest):
    for layer in project.mapLayers().values():
        if layer.customProperty("groundsurf/resultSha256", "") == digest and layer.isValid():
            return layer
    return None


def persist_result(project, raw, digest, result, root, prepared=None):
    # Revalidate the exact approved archive before making persistent changes.
    verified_digest, verified = protocol.decode(raw)
    if digest != verified_digest or result != verified:
        raise ValueError("Scientific result changed after review.")
    existing = duplicate(project, digest)
    if existing is not None:
        return existing, False
    layer = prepared if prepared is not None else prepare_layer(result)
    folder = Path(tempfile.mkdtemp(prefix="Studio-result-", dir=root))
    try:
        archive = folder / "result.gsresult"
        with archive.open("xb") as stream:
            stream.write(raw)
        destination = folder / "result.gpkg"
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = "scientific_result"
        outcome = QgsVectorFileWriter.writeAsVectorFormatV3(
            layer, str(destination), project.transformContext(), options
        )
        if outcome[0] != QgsVectorFileWriter.WriterError.NoError:
            raise ValueError("GeoPackage creation failed: " + str(outcome[1]))
        category = "Interpretations" if result["kind"] == "section-line" else "Geological models"
        label = ("Section · " if result["kind"] == "section-line" else "Vertical thickness · ")
        name = label + result["name"] + " [" + digest[:8] + "]"
        output = QgsVectorLayer(str(destination) + "|layername=scientific_result", name, "ogr")
        if (not output.isValid() or output.crs() != layer.crs()
                or output.featureCount() != layer.featureCount()):
            raise ValueError("Persisted GeoPackage failed validation.")
        for key, value in (("resultSha256", digest), ("studioProjectId", result["projectId"]),
                           ("objectId", result["objectId"]), ("sourceSha256", result["sourceSha256"]),
                           ("investigationId", result["investigationId"] or ""),
                           ("classification", result["classification"]),
                           ("method", result["method"]), ("archivePath", str(archive))):
            output.setCustomProperty("groundsurf/" + key, value)
        metadata = output.metadata()
        metadata.setTitle(name)
        metadata.setAbstract(protocol.summary(result) + "\n\nOriginal scientific package: result.gsresult (beside GeoPackage). "
                             + "Result SHA-256: " + digest)
        output.setMetadata(metadata)
        if result["kind"] == "section-line":
            symbol = QgsLineSymbol.createSimple({"line_color": "186,126,60,255", "line_width": "0.75"})
        else:
            symbol = QgsFillSymbol.createSimple({"color": "200,161,100,110", "outline_color": "120,91,47,255",
                                                 "outline_width": "0.25"})
        output.setRenderer(QgsSingleSymbolRenderer(symbol))
        if result["kind"] == "body-thickness":
            values = [row["properties"]["thick_mean"] for row in result["features"]]
            low, high = min(values), max(values)
            if high > low + 1e-8:
                colours = ("220,207,178,180", "185,150,99,180", "124,93,61,180")
                ranges = []
                for i, colour in enumerate(colours):
                    a, b = low+(high-low)*i/3, low+(high-low)*(i+1)/3
                    fill = QgsFillSymbol.createSimple({"color": colour,
                                                      "outline_color": "104,87,68,255",
                                                      "outline_width": "0.25"})
                    ranges.append(QgsRendererRange(a, b, fill, f"{a:.3f}–{b:.3f} m"))
                output.setRenderer(QgsGraduatedSymbolRenderer("thick_mean", ranges))
        output.setReadOnly(True)
        # Existing layers and versions are not edited. Grouping is organisational only.
        tree = project.layerTreeRoot()
        group = tree.findGroup("GroundSurf Studio")
        if group is None:
            group = tree.addGroup("GroundSurf Studio")
        ident = result["projectId"]
        child = next((g for g in group.children() if hasattr(g, "addGroup")
                      and g.customProperty("groundsurf/studioProjectId", "") == ident), None)
        if child is None:
            child = group.addGroup(result["projectName"] + " [" + ident[:8] + "]")
            child.setCustomProperty("groundsurf/studioProjectId", ident)
        target = next((g for g in child.children() if hasattr(g, "addGroup") and g.name() == category), None)
        if target is None:
            target = child.addGroup(category)
        project.addMapLayer(output, False)
        target.addLayer(output)
        project.setDirty(True)
        return output, True
    except Exception:
        # Keep a complete original archive available for manual recovery.
        # Do not delete arbitrary paths or existing project data.
        raise


def receive(connect):
    downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    path, _ = QFileDialog.getOpenFileName(connect.dock, "Receive scientific result from Studio",
                                          downloads, "GroundSurf scientific result (*.gsresult)")
    if not path:
        return False
    raw, _, _ = protocol.read(path)
    return receive_bytes(connect, raw)


def receive_bytes(connect, raw):
    from .scientific_exchange import stage
    digest, result = protocol.decode(raw)
    original = connect.investigation.data.encode()
    staged = None
    if result["investigationId"] in (None, connect.investigation.data.id):
        staged, _ = stage(connect.investigation.data, raw)
    project = QgsProject.instance()
    if duplicate(project, digest) is not None and (staged is None or staged.encode() == original):
        connect.assistant_dock.say("This exact scientific result is already in the QGIS project and investigation.")
        return True
    prepared = prepare_layer(result)
    warning = ""
    if result["investigationId"] is None:
        warning = "\n\nNo investigation identity was supplied. Approval links this result to the active investigation; original bytes remain unchanged."
    elif result["investigationId"] != connect.investigation.data.id:
        warning = "\n\nThis result is not linked to the active investigation. It will be kept as a separate Studio result; no source evidence changes."
    if not connect.assistant_dock.ask("Review scientific result", protocol.summary(result) + warning
                                    + "\n\nImport as a new local GeoPackage layer?"):
        return False
    if connect.investigation.data.encode() != original:
        raise ValueError("Investigation changed during review. Review again.")
    layer, added = persist_result(project, raw, digest, result, connect.transfer_root(), prepared)
    if staged is not None:
        layer.setCustomProperty("groundsurf/declaredInvestigationId", result["investigationId"] or "")
        layer.setCustomProperty("groundsurf/investigationId", staged.id)
        connect.investigation.data = staged
        connect.investigation.checkpoint()
    connect.assistant_dock.say("Scientific result imported. Save the QGIS project to retain its layer and provenance."
                              if added else "This exact result is already present.")
    return True
