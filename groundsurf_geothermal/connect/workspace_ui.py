"""Small QGIS review dialogs. Never dispatch a file to an application."""
from pathlib import Path
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                                QFormLayout, QLabel, QLineEdit, QListWidget,
                                QListWidgetItem, QVBoxLayout)
from ..core import scientific_manifest as m
from ..core.exchange import safe
from . import workspace as w
from .persistent import Investigation


def dialog(parent,title):
    d=QDialog(parent)
    d.setWindowTitle(title)
    d.resize(580,360)
    layout=QVBoxLayout(d)
    form=QFormLayout()
    layout.addLayout(form)
    return d,layout,form


def confirm(d,layout,caption):
    buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(caption)
    buttons.accepted.connect(d.accept)
    buttons.rejected.connect(d.reject)
    layout.addWidget(buttons)
    return d.exec()==QDialog.DialogCode.Accepted


def request(panel):
    original=panel.data.encode()
    case=Investigation.decode(original)
    if case.study_area is None:
        try:
            geom,crs,_=panel.c.area()
            case.study_area=dict(wkt=geom.asWkt(),crs=crs.authid() or crs.toWkt())
        except (ValueError,RuntimeError):
            pass
    d,layout,form=dialog(panel.c.dock,"Continue in a specialist application")
    app=QComboBox()
    for key,version in w.sp.VERSIONS.items():
        app.addItem(w.p.APPS[key][1]+" · "+version,key)
    question=QLineEdit()
    question.setMaxLength(500)
    prompt=panel.c.request.text().strip()
    if len(prompt)<=500:
        question.setText(" ".join(prompt.splitlines()))
    assumptions=QLineEdit()
    assumptions.setMaxLength(500)
    assumptions.setPlaceholderText("State assumptions and limitations, including unknowns")
    form.addRow("Development copy",app)
    form.addRow("Question to share",question)
    form.addRow("Local assumptions",assumptions)
    guidance=QLabel()
    guidance.setWordWrap(True)
    guidance.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(guidance)
    def change():
        key=app.currentData()
        previous=next((r for r in m.current(case.science) if r["format"]==w.SCOPE and
                       r["nativeId"]=="scope:"+key),None)
        assumptions.setText(safe.decode(m.payload(previous))["assumptions"] if previous else "")
        guidance.setText(w.sp.GUIDE[key]+" Choose current evidence below. Changing the assumptions "
                         "will mark earlier reviews for this application as outdated.")
    app.currentIndexChanged.connect(lambda _:change())
    change()
    rows=w.eligible(case)
    items=QListWidget()
    for r in rows:
        item=QListWidgetItem(r["name"]+" · "+r["kind"]+" · "+r["contentSha256"][:12])
        item.setCheckState(Qt.CheckState.Unchecked)
        items.addItem(item)
    layout.addWidget(items)
    if not rows:
        layout.addWidget(QLabel("No current input objects. You can still request a standalone review."))
    if not confirm(d,layout,"Review request"):
        return
    selected=[r for i,r in enumerate(rows) if items.item(i).checkState()==Qt.CheckState.Checked]
    return export(panel,case,original,app.currentData(),question.text(),assumptions.text(),selected)


def export(panel,case,original,app,question,notes,selected):
    staged,raw=w.prepare(case,app,question,notes,[r["objectId"] for r in selected])
    area=case.study_area
    details=("Destination · "+w.p.APPS[app][1]+" · development file interface\n"
             "Local study area · "+((area["crs"]+" "+area["wkt"][:300]) if area else "unconfirmed")+
             "\nLocal assumptions · "+notes+"\nReferences · "+", ".join(r["name"] for r in selected)+
             "\n\nOnly this JSON will be written. It includes your question and identifiers. "
             "The receiving application will not import the source files automatically.\n\n"+raw.decode("utf8"))
    if not panel.c.assistant_dock.ask("Save this review request?",details):
        return False
    path,_=QFileDialog.getSaveFileName(panel.c.dock,"Save request",app+"-request.json","JSON (*.json)")
    if not path:
        return False
    dest=safe.local(path)
    if not dest.suffix:
        dest=dest.with_suffix(".json")
    safe.require(dest.suffix.lower()==".json" and not dest.exists(),"Choose a new JSON filename.")
    safe.require(panel.data.encode()==original,"Investigation changed. Review it again.")
    # Retain the pending request for recovery even if the destination disappears.
    staged.save(panel.recovery/(staged.id+".gstransfer"))
    staged.dirty=True
    panel.data=staged
    panel.refresh()
    safe.write(dest,raw)
    panel.c.assistant_dock.say(w.sp.GUIDE[app]+" Save the full investigation. Then choose "
                               "Receive scientific file to review the returned JSON.")
    return True


def attach_table(panel):
    path,_=QFileDialog.getOpenFileName(panel.c.dock,"Select original evidence table","","UTF-8 CSV (*.csv)")
    if not path:
        return
    initial=panel.data.encode()
    raw=safe.read(path,safe.MB)
    d,layout,form=dialog(panel.c.dock,"Retain a source table")
    fields=[QLineEdit() for _ in range(5)]
    fields[0].setText(Path(path).stem)
    for name,value in zip(("Table name","Source and date","CRS and datum","Units","Limitations"),fields):
        value.setMaxLength(240)
        form.addRow(name,value)
    meaning=QComboBox()
    meaning.addItems(["synthetic","observation","interpretation","assumption","simulation"])
    meaning.setCurrentIndex(-1)
    form.addRow("Classification",meaning)
    info=QLabel("Use the same table name to revise a source. The original bytes and previous revisions stay in the investigation.")
    info.setWordWrap(True)
    layout.addWidget(info)
    if not confirm(d,layout,"Review table"):
        return
    stage=Investigation.decode(initial)
    title,origin,frame,units,limits=[x.text().strip() for x in fields]
    row=w.table(stage,raw,title,origin,frame,units,meaning.currentText(),limits)
    m.add(stage.science,row)
    stage.encode()
    from .scientific_exchange_ui import review,describe
    if not review(panel.c.dock,"Keep this table?",describe(stage,[row])+"\n"+raw.decode("utf-8-sig")[:4000]):
        return
    safe.require(panel.data.encode()==initial and safe.read(path,safe.MB)==raw,"Table or investigation changed.")
    panel.data=stage
    panel.checkpoint()


def export_report(dialog,panel,snapshot,row):
    safe.require(panel.data.encode()==snapshot.encode(),"Data changed. Reopen the investigation inspector.")
    safe.require(m.statuses(snapshot.science)[row["objectId"]]=="Current","Review the dependencies first.")
    raw=w.native(row)
    path,_=QFileDialog.getSaveFileName(dialog,"Save original native report","report.json","JSON (*.json)")
    if path:
        dest=safe.local(path)
        if not dest.suffix:
            dest=dest.with_suffix(".json")
        safe.require(dest.suffix.lower()==".json" and panel.data.encode()==snapshot.encode(),
                     "Use a new JSON filename and an unchanged investigation.")
        safe.write(dest,raw)
        panel.c.assistant_dock.say("Native document retained byte for byte.")
