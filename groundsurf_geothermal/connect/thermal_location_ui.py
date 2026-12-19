"""One reviewed, cancellable Brandenburg point investigation in existing Connector menu."""
from pathlib import Path
from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
                       QgsGeometry, QgsPointXY, QgsProject, QgsTask)
from qgis.PyQt.QtWidgets import QFileDialog
from . import brandenburg_thermal as provider
from .exchange_io import atomic_write
from .scientific_exchange_ui import review
from .thermal_location import site_at, stage, retained_export

def map_point(panel):
    canvas=panel.c.iface.mapCanvas()
    wgs=QgsCoordinateReferenceSystem("EPSG:4326")
    transform=QgsCoordinateTransform(canvas.mapSettings().destinationCrs(),wgs,QgsProject.instance())
    xy=transform.transform(canvas.center())
    return xy.x(), xy.y()


def check_area(panel, site):
    wgs=QgsCoordinateReferenceSystem("EPSG:4326")
    if panel.data.study_area:
        area=panel.data.study_area
        geom=QgsGeometry.fromWkt(area["wkt"])
        crs=QgsCoordinateReferenceSystem(area["crs"])
        if not crs.isValid() or geom.isEmpty():
            raise ValueError("Saved study area cannot be verified.")
        geom.transform(QgsCoordinateTransform(crs,wgs,QgsProject.instance()))
        if not geom.intersects(QgsGeometry.fromPointXY(QgsPointXY(*site["geometry"]["coordinates"]))):
            raise ValueError("Selected point is outside the saved investigation area.")


def start(panel, site=None):
    if getattr(panel,"thermal_location_task",None) is not None:
        raise ValueError("A groundwater protection query is already running.")
    if site is None:
        site=site_at(panel.data.id,panel.data.name,*map_point(panel))
    from ..core.orchestration import validate_site
    site=validate_site(panel.data.id,site)
    provider.point(site)
    check_area(panel,site)
    lon,lat=site["geometry"]["coordinates"]
    snapshot=panel.data.encode()
    if not panel.c.assistant_dock.ask("Check groundwater protection at selected point?",
        f"Brandenburg pilot: {lat:.7f}° N, {lon:.7f}° E. This point (not the whole parcel) will be sent to maps.brandenburg.de. "
        "Confirm the location is in Brandenburg and you want to query the official service. No drilling permission is inferred."):
        return False
    if panel.data.encode()!=snapshot:
        raise ValueError("Investigation changed during query consent.")
    ident=panel.data.id
    def lookup(task):
        return provider.acquire(site,ident,cancel=task.isCanceled)
    def finished(exc,result=None):
        panel.thermal_location_task=None
        if panel.c is None:
            return
        def apply():
            if exc:
                raise ValueError("Groundwater evidence unavailable; status remains unknown. "+str(exc))
            if result is None or panel.data.encode()!=snapshot:
                raise ValueError("Investigation changed or query cancelled. No evidence attached.")
            evidence,raw=result
            import json
            if not review(panel.c.dock,"Review groundwater protection evidence",
                          "Point only. Coverage is partial; no legal clearance. Original source will be retained.\n\n"+
                          json.dumps(evidence,ensure_ascii=False,indent=2)):
                return False
            if panel.data.encode()!=snapshot:
                raise ValueError("Investigation changed during review.")
            staged,output=stage(panel.data,evidence,raw,True)
            path,_=QFileDialog.getSaveFileName(panel.c.dock,"Open site and evidence in Thermal — save file",
                                                "GroundSurf-location-evidence.json","JSON (*.json)")
            if not path:
                return False
            if panel.data.encode()!=snapshot:
                raise ValueError("Investigation changed during export.")
            atomic_write(Path(path),output)
            panel.data=staged
            panel.checkpoint()
            panel.c.assistant_dock.say("Groundwater evidence retained. In Thermal, choose Closed-loop → Open site or reviewed evidence; select "+str(path)+". Review before accepting. No drilling permission.")
            return True
        panel.run(apply)
    task=QgsTask.fromFunction("Check Brandenburg groundwater protection",lookup,on_finished=finished)
    panel.thermal_location_task=task
    QgsApplication.taskManager().addTask(task)
    panel.c.assistant_dock.say("Checking official groundwater protection polygons…")
    return True


def export_retained(panel, site):
    check_area(panel,site)
    snapshot=panel.data.encode()
    raw=retained_export(panel.data,site)
    path,_=QFileDialog.getSaveFileName(panel.c.dock,"Export current reviewed evidence to Thermal",
                                     "GroundSurf-location-evidence.json","JSON (*.json)")
    if not path:
        return False
    if panel.data.encode()!=snapshot:
        raise ValueError("Investigation changed; review again.")
    atomic_write(Path(path),raw)
    panel.c.assistant_dock.say("Exact retained location evidence exported; no new query. In Thermal use Closed-loop → Open site or reviewed evidence. Review before accepting; no drilling permission.")
    return True
