"""One contextual review dialog, opened from the existing intention box."""
from pathlib import Path
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                                QFormLayout, QInputDialog, QLabel, QLineEdit, QPlainTextEdit)
from . import table_schema as schema
from .scientific_exchange import read_local


def review(connect):
    picked, _ = QFileDialog.getOpenFileName(connect.dock, "Review original interval table", "",
                                            "Delimited scientific tables (*.csv *.tsv)")
    if not picked:
        return
    path = Path(picked)
    raw = read_local(path, 1024 * 1024)
    headers, rows, delim = schema.read(raw)
    panel = connect.investigation
    source, ok = QInputDialog.getText(connect.dock, "Table source", "Publisher, collection or local project identifier")
    if not ok or not source.strip():
        return
    source = source.strip()
    prior, status = schema.previous(panel.data, source, schema.signature(headers, delim))
    if prior and not connect.assistant_dock.ask("Reuse reviewed mapping?", status):
        prior = None
    props = schema.propose(headers)
    dialog = QDialog(connect.dock)
    dialog.setWindowTitle("Review logged geological intervals")
    form = QFormLayout(dialog)
    label = QLabel(status)
    label.setTextFormat(Qt.TextFormat.PlainText)
    form.addRow(label)
    preview = QPlainTextEdit()
    preview.setReadOnly(True)
    preview.setPlainText("\n".join([" | ".join(headers)] + [" | ".join(r) for r in rows[:3]] +
                         ["", "Proposed meanings"] + [f"{k} → {v}" for k, v in props.items()]))
    form.addRow(preview)
    fields = {}
    for role, title in zip(schema.REQUIRED, ("Borehole ID", "Interval top", "Interval base", "Original lithology")):
        box = QComboBox()
        box.addItem("Select column", None)
        for h in headers:
            box.addItem(h, h)
        proposals = [h for h in headers if props.get(h) == role]
        choice = proposals[0] if len(proposals) == 1 else None
        if prior:
            choice = prior["mapping"].get(role)
        box.setCurrentIndex(max(0, box.findData(choice)))
        fields[role] = box
        form.addRow(title, box)
    units = QComboBox()
    units.addItems(["Select depth unit", *schema.UNITS])
    reference = QLineEdit()
    if prior:
        units.setCurrentText(prior["depthUnit"])
        reference.setText(prior["depthReference"])
    form.addRow("Source depth unit", units)
    form.addRow("Depth measured down from", reference)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if not dialog.exec():
        return
    mapping = {role: box.currentData() for role, box in fields.items()}
    unit = units.currentText()
    ref = reference.text().strip()
    if not ref:
        raise ValueError("A depth reference is required.")
    values, gaps = schema.validate(headers, rows, mapping, unit)
    question = (f"{len(values)} intervals; {gaps} gap(s). Depths measured down from {ref}. "
                f"Source unit {unit}. Coordinates and vertical datum unverified. "
                "Retain the original table, reviewed mapping and converted depths in this investigation?")
    if connect.assistant_dock.ask("Retain reviewed table?", question):
        before = panel.data.science
        if schema.retain(panel.data, raw, path.name, source, mapping, unit, ref):
            try:
                panel.checkpoint()
            except Exception:
                panel.data.science = before
                panel.refresh()
                raise
            connect.assistant_dock.say(f"Retained {len(values)} reviewed intervals. "
                                       "Save the investigation or type ‘Export intervals to GeoPackage’.")
        else:
            connect.assistant_dock.say("This source and mapping are already in the investigation.")


def export(connect):
    from ..core.scientific_manifest import current
    from .table_exchange import write_gpkg
    data = connect.investigation.data
    rows = [r for r in current(data.science) if r["format"] == schema.FORMAT
            and r["objectId"] not in data.science["archived"]]
    if not rows:
        raise ValueError("Review and retain an interval table first.")
    choices = [f"{r['name']} · {r['metadata'].get('source', '')} · {r['objectId']}" for r in rows]
    selected, ok = QInputDialog.getItem(connect.dock, "Export reviewed intervals", "Source table", choices, 0, False)
    if not ok:
        return
    target, _ = QFileDialog.getSaveFileName(connect.dock, "Create a new GeoPackage", "", "GeoPackage (*.gpkg)")
    if target:
        write_gpkg(data, rows[choices.index(selected)], Path(target))
        connect.assistant_dock.say("GeoPackage saved. Open the intervals attribute table in QGIS.")
