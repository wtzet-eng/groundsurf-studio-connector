"""One compact saved-request control; preparing a step never executes it."""
import copy
from qgis.PyQt.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QListWidget,
                                 QPlainTextEdit, QVBoxLayout)
from . import intention_progress as progress


def choose(parent, data):
    value = progress.validate(data.intention, data.id)
    if value is None:
        return None
    plan = progress.steps(value["request"], value["manualRoles"])
    dialog = QDialog(parent)
    dialog.setWindowTitle("Saved scientific request")
    dialog.resize(720, 520)
    layout = QVBoxLayout(dialog)
    detail = QPlainTextEdit()
    detail.setReadOnly(True)
    detail.setPlainText(
        (value["request"] or "Manual evidence selection") + "\n\n" +
        progress.summary(data) + "\n\n" +
        f"{len(data.items)} evidence packages are retained.\n" +
        "This is navigation, not a record of scientific completion. Review original evidence, "
        "coverage, units and dependencies in the investigation. Partial downloads may leave gaps.\n"
        "Preparing a step does not download data, launch Studio, run calculations or grant approval."
    )
    layout.addWidget(detail)
    listing = QListWidget()
    labels = {"acquire": "Find data", "choose-data": "Choose data", "review": "Review and model",
              "science": "Scientific workflow", "geothermal-investigation": "Explore heat pump site", "settings": "Settings", "clarify": "Clarify",
              "folder": "Inspect project folder", "radar": "Review GPR",
              "seismic-processing": "Review seismic processing", "geophysical-method": "Choose measurement type",
              "paraview": "Visualise model", "table": "Review intervals", "interval-export": "Export intervals"}
    for i, step in enumerate(plan):
        listing.addItem(f"{i + 1} · {labels[step['kind']]} · " +
                        (step["text"] or ", ".join(step["roles"])) +
                        (" (selected)" if i == value["active"] else ""))
    listing.setCurrentRow(value["active"])
    layout.addWidget(listing)
    reviewed = QCheckBox("I have reviewed the available outputs and the remaining gaps.")
    layout.addWidget(reviewed)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                               QDialogButtonBox.StandardButton.Cancel)
    button = buttons.button(QDialogButtonBox.StandardButton.Ok)
    button.setText("Prepare selected step")

    def enabled():
        # A fresh acknowledgement is local to this dialog and is never serialised.
        needs_review = listing.currentRow() != value["active"] or progress.changed(data)
        button.setEnabled(listing.currentRow() >= 0 and (not needs_review or reviewed.isChecked()))

    listing.currentRowChanged.connect(lambda _: (reviewed.setChecked(False), enabled()))
    reviewed.toggled.connect(enabled)
    enabled()
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() == QDialog.DialogCode.Accepted and button.isEnabled():
        return listing.currentRow()
    return None


def prepare(connect, *, restored=False):
    """Populate existing controls only. Never invoke an acquisition or solver."""
    data = connect.investigation.data
    step = progress.current(data)
    if step is None:
        connect.request.clear()
        connect.select_route(0)
        connect.refresh_intention()
        return
    connect.request.setPlainText(step["text"])
    if step["kind"] in ("acquire", "choose-data"):
        for role, check in connect.data_checks.items():
            check.setChecked(role in step["roles"])
        if step["kind"] == "choose-data":
            connect.choose_types.setChecked(True)
    review = step["kind"] == "review" or (restored and progress.changed(data))
    connect.select_route(2 if review else 1 if step["kind"] == "settings" else 0)
    connect.refresh_intention()


def resume(connect):
    data = connect.investigation.data
    expected = copy.deepcopy(data.intention)
    expected_context = progress.context(data)
    index = choose(connect.dock, data)
    if index is None:
        return
    if connect.investigation.data is not data:
        raise ValueError("The active investigation changed. Review the saved request again.")
    progress.select(data, index, expected, expected_context)
    connect.investigation.checkpoint()
    prepare(connect)
    connect.assistant_dock.say("Saved step prepared. Review its inputs before continuing.")
