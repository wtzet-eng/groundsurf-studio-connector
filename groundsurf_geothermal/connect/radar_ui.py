"""Contextual local handoffs. Every file and each scientific write are chosen explicitly."""
import json
import os
import tempfile
import zipfile
from pathlib import Path
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import QFileDialog,QInputDialog
from qgis.core import QgsProject,QgsVectorLayer,QgsField,QgsFeature
from qgis.PyQt.QtCore import QVariant
from . import radar_exchange as rx
from .scientific_exchange import read_local
from .persistent import Investigation
from ..core.scientific_manifest import dependency_report

STEPS = ("Register original RD3 and RAD", "Open GroundSurf GPR offline", "Review GPR CSV and processing record",
         "Prepare reviewed profile for Studio", "Open Studio offline", "Return Studio manual interpretation",
         "Show returned vertices in QGIS")
from .scientific_intentions import REGISTRY
APPLICATIONS = {item["id"]: item for item in REGISTRY["interoperability"]}
APPS = {1: "gpr.process", 4: "studio.pick"}


def pick(c,title,pattern):
    path,_=QFileDialog.getOpenFileName(c.dock,title,"",pattern)
    return Path(path) if path else None


def choose(c,data,fmt):
    status=dependency_report(data.science)
    rows=[r for r in rx.records(data,fmt) if status[r["objectId"]]["state"]=="Current"]
    if not rows:
        raise ValueError("No current input. Review the original and its processing dependencies first.")
    if len(rows)==1:
        return rows[0]
    names=[r["name"] for r in rows]
    name,ok=QInputDialog.getItem(c.dock,"Choose scientific source","Current sources",names,0,False)
    return rows[names.index(name)] if ok else None


def layer_for(record, investigation_id):
    values=json.loads(rx.payload(record))["vertices"]
    layer=QgsVectorLayer("None","Studio interpretation · distance and two-way time","memory")
    provider=layer.dataProvider()
    fields={"pick":QVariant.String,"name":QVariant.String,"interpreter":QVariant.String,"vertex":QVariant.Int,
            "distance_m":QVariant.Double,"twt_ms":QVariant.Double,"investigation_id":QVariant.String}
    provider.addAttributes([QgsField(k,t) for k,t in fields.items()])
    layer.updateFields()
    features=[]
    for row in values:
        feature=QgsFeature(layer.fields())
        feature.setAttributes([row[k] for k in list(fields)[:-1]]+[investigation_id])
        features.append(feature)
    if not provider.addFeatures(features)[0]:
        raise ValueError("Could not build the interpretation table.")
    layer.setCustomProperty("groundsurf/resultSha256",record["contentSha256"])
    return layer


def workflow(c):
    panel=c.investigation
    data=panel.data
    states=dependency_report(data.science)
    active=[r for r in (rx.records(data,rx.RD3)+rx.records(data,rx.PROFILE)+rx.records(data,rx.PICKS))]
    status=", ".join(r["name"]+" ("+states[r["objectId"]]["state"]+")" for r in active) or "No registered radar line"
    next_step=0
    for fmt,step in ((rx.RD3,1),(rx.PROFILE,3),(rx.PICKS,6)):
        if any(states[r["objectId"]]["state"]=="Current" for r in rx.records(data,fmt)):
            next_step=step
    action,ok=QInputDialog.getItem(c.dock,"GPR investigation",status[:1200]+"\nChoose the next operation",STEPS,next_step,False)
    if not ok:return
    step=STEPS.index(action)
    if step in APPS:
        capability=APPLICATIONS[APPS[step]]
        label=capability["application"]+" "+capability["version"]
        pins = Path(__file__).with_name(capability["fingerprintFile"]).read_text().splitlines()
        sha = next(line.split()[0] for line in pins if line.split()[1] == capability["id"])
        file=pick(c,"Choose the verified offline HTML for "+label,"Offline application (*.html)")
        if not file:return
        if rx.digest(read_local(file,64*rx.MIB))!=sha:
            raise ValueError("Unrecognised application build. Select the verified offline edition or open your application manually.")
        if c.assistant_dock.ask("Open offline application?",label+" will open. Select the source files in that application."):
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(file))):raise ValueError("No local browser handler.")
        return
    if step in (3,6):
        rec=choose(c,data,rx.PROFILE if step==3 else rx.PICKS)
        if not rec:return
        if step==6:
            if c.assistant_dock.ask("Add interpretation table?","Local distance and two-way time only. No map location or depth."):
                QgsProject.instance().addMapLayer(layer_for(rec,data.id))
            return
        target=QFileDialog.getExistingDirectory(c.dock,"Choose output folder for investigation-bound Studio CSV")
        if not target:return
        name=rx.filename(data,rec)
        with tempfile.TemporaryDirectory(dir=target) as tmp:
            src=Path(tmp)/name
            src.write_bytes(rx.payload(rec))
            os.link(src,Path(target)/name)
        c.assistant_dock.say("Studio → Geophysics → Import numerical profile (CSV). Select "+name+
                             ". GPR · relative amplitude · "+json.dumps(rec["metadata"]["frame"],ensure_ascii=False))
        return
    staged=Investigation.decode(data.encode())
    if step==0:
        file=pick(c,"Choose original field measurements","MALÅ field record (*.rd3 *.RD3)")
        if not file:return
        header=pick(c,"Choose its original acquisition header","MALÅ header (*.rad *.RAD)")
        if not header:return
        rec=rx.original(staged,file.name,read_local(file,8*rx.MIB),header.name,read_local(header,65536))
        area=panel.current_area()
        if staged.study_area is None:staged.study_area=area
        detail="Investigation area is search context only. Source position and vertical datum are unknown."
    else:
        source=choose(c,staged,rx.RD3 if step==2 else rx.PROFILE)
        if not source:return
        if step==2:
            file=pick(c,"Choose exported GPR processing review","Review (*.json)")
            if not file:return
            profile=pick(c,"Choose corresponding Studio profile","Profile (*.csv)")
            if not profile:return
            rec=rx.accept_profile(staged,source,read_local(file,128*1024),read_local(profile,4*rx.MIB))
            detail="Confirm these outputs were processed from this registered original. The GPR review identifies the input by name and sampling. "+str(rec["metadata"]["frame"])
        else:
            file=pick(c,"Choose complete Studio project with saved manual pick","Studio project (*.zip)")
            if not file:return
            try:
                rec=rx.return_picks(staged,source,read_local(file,32*rx.MIB))
            except zipfile.BadZipFile as exc:
                raise ValueError("Invalid Studio project archive.") from exc
            detail="Source-bound human picks in local distance and TWT. No geographical coordinates."
    if c.assistant_dock.ask("Retain scientific object?",rec["name"]+"\n"+detail):
        staged.save(panel.recovery/(data.id+".gstransfer"))
        staged.dirty=True
        panel.data=staged
        panel.refresh()
        c.assistant_dock.say("Retained "+rec["name"]+". Enter ‘Process GPR profiles’ to continue.")
