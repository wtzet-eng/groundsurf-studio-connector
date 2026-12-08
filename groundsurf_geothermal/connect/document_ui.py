"""Local, explicit document review. Text is data, not assistant instructions."""

import base64
import json
from pathlib import Path
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QInputDialog, QLabel,
    QPlainTextEdit, QVBoxLayout, QPushButton,
)
from . import document_evidence as doc


def import_local(panel):
    path, _ = QFileDialog.getOpenFileName(
        panel.c.dock, "Add original geological document", "",
        "Documents (*.pdf *.jpg *.jpeg *.png)",
    )
    if not path:
        return
    ident, ok = QInputDialog.getText(panel.c.dock, "Document association", "Borehole ID (optional, unverified)")
    if not ok:
        return
    name, raw = doc.read_original(path)
    meta = doc.make(name, raw, {"original_filename": Path(path).name}, ident.strip() or None)
    original = panel.c.new_transfer_folder("Original-document") / name
    original.write_bytes(raw)
    add_and_review(panel, name, raw, meta, original)


def add_and_review(panel, name, raw, meta, path):
    panel.capture(doc.pack(name, raw, meta), "Original document · " + (meta["borehole"] or "Unassociated")[:100])
    if name == "document.pdf" and not meta["pages"] and panel.c.assistant_dock.ask(
        "Extract local document text?", "Read up to ten pages locally with the optional PDF text extractor?"
    ):
        ident = panel.data.id

        def completed(pages):
            if panel.data.id != ident:
                return
            extracted = doc.propose(meta, pages)
            panel.capture(
                doc.pack(name, raw, extracted), "Extracted document · " + (meta["borehole"] or "Unassociated")[:100]
            )
            review_dialog(panel, name, raw, extracted, path)

        panel.c.assistant_dock.start_job(
            "Read original geological PDF",
            lambda cancel: doc.extract_text(path, cancel, meta["sha256"]), completed
        )
    else:
        review_dialog(panel, name, raw, meta, path)


def review_selected(panel):
    row = panel.selected()
    files = {m["path"]: base64.b64decode(m["bytes"], validate=True)
             for m in json.loads(row["transfer"])["members"]}
    if "document.json" not in files:
        if set(files) != {"document.pdf"}:
            raise ValueError("Choose an original geological document package.")
        name = "document.pdf"
        raw = files[name]
        meta = doc.make(name, raw)
    else:
        meta = json.loads(files["document.json"])
        name = meta["name"]
        raw = files[name]
    folder = panel.c.new_transfer_folder("Document-review")
    path = folder / name
    path.write_bytes(raw)
    add_and_review(panel, name, raw, meta, path)


def review_dialog(panel, name, raw, meta, path):
    dialog = QDialog(panel.c.dock)
    dialog.setWindowTitle("Review original geological observations")
    layout = QVBoxLayout(dialog)
    label = QLabel("Original document · " + (meta["borehole"] or "Unassociated") +
                   "\nAssociation: " + meta["association"] +
                   "\nTranscribe only recorded observations. Collar elevation and depth convention remain unknown.")
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(label)
    open_doc = QPushButton("Open original document in local viewer")
    open_doc.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))
    layout.addWidget(open_doc)
    source = QPlainTextEdit()
    source.setReadOnly(True)
    source.setPlainText("\n\n".join(f"PAGE {i+1}\n{p}" for i, p in enumerate(meta["pages"]))
                        or "No machine-readable text. Inspect the original; no OCR or inferred intervals.")
    layout.addWidget(source, 1)
    hint = QLabel(
        "One row per interval. Tab-separated: page, top (m), base (m), "
        "original description, source passage or graphical region."
    )
    hint.setWordWrap(True)
    layout.addWidget(hint)
    editor = QPlainTextEdit()
    editor.setPlaceholderText("1\t0,0\t1,5\tOriginal description\tSource passage or region")
    editor.setPlainText("\n".join("\t".join(str(r[k]) for k in ("page", "top", "base", "description", "source"))
                                  for r in (meta["reviewed"] or meta["candidates"])))
    layout.addWidget(editor, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Save).setText("Review and accept observations")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.resize(840, 650)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    rows = []
    for line in editor.toPlainText().splitlines():
        if not line.strip():
            continue
        values = line.split("\t")
        if len(values) != 5:
            raise ValueError("Each observation needs five tab-separated fields.")
        page, top, base, description, passage = values
        rows.append(dict(page=int(page), top=top.strip(), base=base.strip(), unit="m",
                         description=description, source=passage))
    warnings = doc.validate_rows(rows)
    reviewer, ok = QInputDialog.getText(panel.c.dock, "Scientific review", "Reviewer")
    if not ok:
        return
    accepted = doc.review(meta, rows, reviewer)
    if panel.c.assistant_dock.ask(
        "Accept recorded observations?",
        f"{len(rows)} manually reviewed intervals. No automatic model geometry.\n" +
        "\n".join(warnings or ["Review original units and borehole identity."]),
    ):
        panel.capture(
            doc.pack(name, raw, accepted), "Reviewed document · " + (meta["borehole"] or "Unassociated")[:100]
        )
        panel.c.assistant_dock.say(
            f"Saved {len(rows)} reviewed intervals with original document. Available for table review in Studio."
        )
