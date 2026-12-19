"""One existing-menu entry for reviewed scientific exchange and object inspection."""
from pathlib import Path
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
                                QLabel, QListWidget, QPlainTextEdit, QPushButton, QVBoxLayout, QInputDialog)
from ..core import scientific_manifest as manifest
from ..core.contracts import read_record
from . import scientific_exchange as exchange
from .persistent import Investigation, LIMIT


def review(parent, title, summary):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(780, 560)
    layout = QVBoxLayout(dialog)
    detail = QPlainTextEdit()
    detail.setReadOnly(True)
    detail.setPlainText(summary)
    layout.addWidget(detail)
    check = QCheckBox("I reviewed these objects, their sources and investigation association.")
    layout.addWidget(check)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                               QDialogButtonBox.StandardButton.Cancel)
    button = buttons.button(QDialogButtonBox.StandardButton.Ok)
    button.setText("Accept into investigation")
    button.setEnabled(False)
    check.toggled.connect(button.setEnabled)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted and check.isChecked()


def describe(data, records):
    reports = manifest.dependency_report(data.science)
    lines = [data.name, "Investigation: " + data.id, ""]
    for r in records:
        lines.extend([r["name"] + " · " + r["kind"], r["application"],
                      "Dependency status: " + reports[r["objectId"]]["state"],
                      "Original object: " + r["nativeId"],
                      "SHA-256: " + r["contentSha256"]])
        if r["format"] in ("groundsurf.specialist.review.v1", "groundsurf.terminal.job.v1",
                           "groundsurf.qgis.evidence-table.v1","groundsurf.exchange.v2"):
            import json
            lines.append(json.dumps(r["metadata"], ensure_ascii=False, indent=2))
        for link in reports[r["objectId"]]["links"]:
            lines.append("  " + link["role"] + ": " + link["state"] +
                         (" / " + link["upstreamState"] if "upstreamState" in link else "") +
                         " · " + link["sha256"])
        lines.append("")
    lines.extend(["Prior revisions remain available. No source evidence is overwritten.",
                  "Dependency status describes recorded links, not geological validation. Rebuild means review and recompute in the originating application; nothing runs automatically.",
                  "No imported file grants permission to calculate. No data will be uploaded."])
    return "\n".join(lines)


def merge_archive(data, incoming):
    staged = Investigation.decode(data.encode())
    if incoming.id != data.id:
        raise ValueError("Open the other investigation separately; identities are not merged.")
    added = 0
    removed = {r["contentSha256"] for r in manifest.current(staged.science)
               if r["objectId"] in staged.science["archived"] and r["format"] == "groundsurf-evidence/1"}
    for item in incoming.items:
        if item["sha256"] in removed:
            continue
        if staged.add(item["transfer"], item["name"]):
            staged.items[-1]["selected"] = item["selected"]
            added += 1
    staged.science, revisions = manifest.merge(staged.science, incoming.science)
    if staged.study_area is None:
        staged.study_area = incoming.study_area
    staged.encode()
    return staged, added + revisions


def receive(panel, path=None):
    if path is None:
        path, _ = QFileDialog.getOpenFileName(
            panel.c.dock, "Receive scientific evidence or results", "",
            "GroundSurf scientific files (*.gsinvestigation *.gstransfer *.gsresult *.gsthermal *.gsseasonal *.zip *.json)")
    if not path:
        return False
    from ..core.exchange.safe import read
    raw = read(path,LIMIT)
    obj = None if raw.startswith(b"PK\x03\x04") else read_record(raw, limit=LIMIT)
    original = panel.data.encode()
    other = False
    if isinstance(obj, dict) and obj.get("version") == 2:
        incoming = Investigation.decode(raw)
        incoming.encode()
        if incoming.id != panel.data.id:
            staged, other = incoming, True
            records = manifest.current(staged.science)
            note = "Open a separate investigation. The current working investigation will be retained.\n\n"
        else:
            staged, count = merge_archive(panel.data, incoming)
            if not count:
                panel.c.assistant_dock.say("These scientific objects are already recorded; no duplicates added.")
                return False
            records = manifest.current(staged.science)
            note = "Merge reviewed additions into this investigation; local removals and revisions are not rolled back.\n\n"
    else:
        staged, records = exchange.stage(panel.data, raw)
        if not records:
            panel.c.assistant_dock.say("This exact scientific object is already recorded; no duplicate added.")
            return False
        note = "Link the original export to the active investigation.\n\n"
    if not review(panel.c.dock, "Review scientific exchange", note + describe(staged, records)):
        return False
    if panel.data.encode() != original or read(path,LIMIT) != raw:
        raise ValueError("Investigation or source file changed during review. Review again.")
    if other:
        panel.switch(staged, Path(path))
        panel.associate()
    else:
        panel.data = staged
        panel.checkpoint()
    panel.c.assistant_dock.say("Scientific objects retained with their original identities and provenance.")
    return True


def inspect_objects(panel):
    panel.data.encode()
    snapshot = Investigation.decode(panel.data.encode())
    rows = manifest.current(snapshot.science)
    states = {k: v["state"] for k, v in manifest.dependency_report(snapshot.science).items()}
    dialog = QDialog(panel.c.dock)
    dialog.setWindowTitle("Scientific investigation")
    dialog.resize(850, 680)
    layout = QVBoxLayout(dialog)
    label = QLabel("Investigation: " + snapshot.id)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    layout.addWidget(label)
    listing = QListWidget()
    for r in rows:
        listing.addItem(r["name"] + " · " + r["kind"] + " · dependencies: " + states[r["objectId"]])
    layout.addWidget(listing)
    detail = QPlainTextEdit()
    detail.setReadOnly(True)
    layout.addWidget(detail)
    export = QPushButton("Export selected original…")
    layout.addWidget(export)
    native = QPushButton("Save native specialist report…")
    layout.addWidget(native)
    from .workspace_ui import export_report
    native.clicked.connect(lambda: panel.run(lambda: export_report(
        dialog,panel,snapshot,rows[listing.currentRow()])))
    mapped = QPushButton("Review selected Studio result in QGIS…")
    layout.addWidget(mapped)
    thermal = QPushButton("Prepare selected grid for Thermal D1…")
    layout.addWidget(thermal)
    shallow = QPushButton("Export interpreted closed-loop reference profile…")
    layout.addWidget(shallow)

    def update():
        index = listing.currentRow()
        entry = rows[index] if 0 <= index < len(rows) else None
        native.setVisible(entry is not None and entry["format"] == "groundsurf.specialist.review.v1")
        native.setEnabled(entry is not None and states[entry["objectId"]] == "Current")
        export.setEnabled(entry is not None and states[entry["objectId"]] != "Archived" and
                          (entry["format"] != "groundsurf.exchange.v2" or states[entry["objectId"]] == "Current"))
        mapped.setEnabled(entry is not None and states[entry["objectId"]] == "Current" and entry["format"] == "groundsurf-scientific-return/1")
        thermal.setEnabled(entry is not None and states[entry["objectId"]] != "Archived" and entry["format"] == "groundsurf.reservoir-evidence.v1")
        shallow.setEnabled(thermal.isEnabled())
        if entry:
            import json
            revisions = sum(r["objectId"] == entry["objectId"] for r in snapshot.science["records"])
            detail.setPlainText(describe(snapshot, [entry]) + "\nRetained revisions: " + str(revisions) +
                                "\n\n" + json.dumps(entry["metadata"], indent=2, ensure_ascii=False))
        else:
            detail.setPlainText("No scientific objects yet. Add evidence or receive a scientific file.")

    def selected_raw():
        entry = rows[listing.currentRow()]
        if entry["payload"] is None:
            item = next(i for i in snapshot.items if i["sha256"] == entry["contentSha256"])
            return entry, item["transfer"].encode("utf8"), ".gstransfer"
        return entry, manifest.payload(entry), exchange.suffix(entry)

    def write_source():
        entry, raw, suffix = selected_raw()
        path, _ = QFileDialog.getSaveFileName(dialog, "Export original scientific object",
                                              entry["objectId"] + suffix, "Scientific file (*" + suffix + ")")
        if path:
            destination = Path(path)
            if not destination.suffix:
                destination = destination.with_suffix(suffix)
            # QFileDialog handles explicit replacement confirmation; bytes are original passive data.
            if entry["format"] in ("groundsurf.qgis.evidence-table.v1","groundsurf.exchange.v2","groundsurf.specialist.review.v1",
                                   "groundsurf.terminal.job.v1","groundsurf.qgis.review-scope.v1"):
                from ..core.exchange.safe import write, require
                require(destination.suffix.lower()==suffix, "Use a new filename with the original extension.")
                write(destination,raw)
            else:
                from .exchange_io import atomic_write
                atomic_write(destination, raw)
            panel.c.assistant_dock.say("Original scientific export saved: " + str(destination))

    def map_result():
        from .return_ui import receive_bytes
        _, raw, _ = selected_raw()
        receive_bytes(panel.c, raw)

    def prepare_thermal():
        entry, raw, _ = selected_raw()
        if entry["format"] != "groundsurf.reservoir-evidence.v1":
            raise ValueError("Select converted reservoir evidence.")
        if panel.data.encode() != snapshot.encode():
            raise ValueError("Investigation changed. Reopen inspector.")
        if not review(dialog, "Prepare local Thermal project",
                      describe(snapshot, [entry]) + "\nGeometry only; physical properties remain unknown. "
                      "Review the source dependency status before using this evidence. "
                      "No simulation is approved or run."):
            return
        from ..core.contracts import canonical, read_record
        from .reservoir_exchange import draft_project
        project = draft_project(read_record(raw, limit=4_000_000))
        path, _ = QFileDialog.getSaveFileName(dialog, "Save draft Thermal project",
                                              "GroundSurf-reservoir-draft.json", "JSON (*.json)")
        if not path:
            return
        if panel.data.encode() != snapshot.encode():
            raise ValueError("Investigation changed. Reopen inspector.")
        from .exchange_io import atomic_write
        atomic_write(Path(path), canonical(project))
        panel.c.assistant_dock.say("Thermal → Open-loop → Load project. Select " + str(path) +
                                  ". All physical parameters require review.")

    def prepare_shallow():
        entry, raw, _ = selected_raw()
        if entry["format"] != "groundsurf.reservoir-evidence.v1":
            raise ValueError("Select converted reservoir evidence.")
        from .reservoir_exchange import reference_profile
        from ..core.contracts import read_record
        evidence = read_record(raw, limit=4_000_000)
        grid = evidence["objects"][0]
        defaults = [grid["origin"][0]+grid["spacing"][0]*grid["cells"][0]/2,
                    grid["origin"][1]+grid["spacing"][1]*grid["cells"][1]/2,
                    grid["origin"][2]+grid["spacing"][2]*grid["cells"][2], 100.]
        values = []
        for label,default in zip(("Easting (m)", "Northing (m)", "Reference collar elevation (m)", "Profile depth (m; max 100)"),defaults):
            v,ok=QInputDialog.getDouble(dialog,"Interpreted profile · "+evidence["crs"],label,
                                        default,-1e8,1e8,3)
            if not ok:return
            values.append(v)
        result = reference_profile(evidence,*values)
        if not review(dialog,"Review interpreted closed-loop profile",
                      describe(snapshot,[entry])+"\nModel-derived virtual profile, not a measured borehole. "
                      "Assign independently reviewed thermal properties in Thermal. No calculation or approval.\n"+result.decode()):
            return
        if panel.data.encode() != snapshot.encode():
            raise ValueError("Investigation changed. Reopen inspector.")
        path,_=QFileDialog.getSaveFileName(dialog,"Save interpreted profile","GroundSurf-model-reference.csv","CSV (*.csv)")
        if path:
            from .exchange_io import atomic_write
            atomic_write(Path(path),result)
            panel.c.assistant_dock.say("Thermal → Closed-loop → Import CSV. Review model-derived intervals and assign properties: "+str(path))

    shallow.clicked.connect(lambda: panel.run(prepare_shallow))
    thermal.clicked.connect(lambda: panel.run(prepare_thermal))
    export.clicked.connect(lambda: panel.run(write_source))
    mapped.clicked.connect(lambda: panel.run(map_result))
    listing.currentRowChanged.connect(lambda _: update())
    listing.setCurrentRow(0)
    update()
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.exec()
