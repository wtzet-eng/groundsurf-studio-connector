"""One host-facing scientific investigation view; native approvals stay intact."""
from qgis.PyQt.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QLabel, QListWidget,
                                QPlainTextEdit, QVBoxLayout, QInputDialog)
from ..core import orchestration
from ..core.navigation_registry import SITE_REPORT, BRANDENBURG, EXPORT
from ..core.contracts import digest, read_record
from . import thermal_location, thermal_location_ui
from .brandenburg_thermal import clean
from .persistent import bounded
from . import scientific_exchange
from .scientific_exchange_ui import review as review_objects, describe

ACTIONS = {
    SITE_REPORT: "Review a Site Intelligence report file",
    BRANDENBURG: "Check official groundwater protection at this point",
    EXPORT: "Export reviewed site evidence to Thermal",
}


def import_site_report(panel, expected_site=None):
    """Use only the original Site Intelligence report for this route."""
    path, _ = QFileDialog.getOpenFileName(panel.c.dock, "Review original Site Intelligence report", "",
                                         "GroundSurf evidence manifest (*.json)")
    if not path:
        return None
    data = panel.data
    original = data.encode()
    raw = bounded(path)
    obj = read_record(raw, limit=16*1024**2)
    if (not isinstance(obj, dict) or not isinstance(obj.get("manifest"), dict)
            or obj["manifest"].get("name") != "GroundSurf Evidence Manifest"):
        raise ValueError("Choose the original Site Intelligence evidence manifest.")
    staged, records = scientific_exchange.stage(data, raw)
    candidates = [(p, ident) for p, ident in orchestration.report_sites(staged.science)
                  if any(r["objectId"] == ident for r in records)]
    if not records:
        raise ValueError("Report already retained. Select its point in the investigation.")
    if len(candidates) != 1:
        raise ValueError("Report must contain one supported German point; other regions use manual exchange.")
    site, ident = candidates[0]
    if expected_site is not None and site["id"] != expected_site["id"]:
        raise ValueError("Report describes a different point. Keep it in a separate investigation.")
    thermal_location_ui.check_area(panel, expected_site or site)
    if not review_objects(panel.c.dock, "Review Site Intelligence report and exact point",
                          describe(staged, records) + "\nLocation: " + str(site["geometry"]["coordinates"])):
        return None
    if panel.data is not data or data.encode() != original or bounded(path) != raw:
        raise ValueError("Investigation or report changed during review.")
    if expected_site is None:
        staged = thermal_location.retain_site(staged, site, True, ident)
    panel.data = staged
    panel.checkpoint()
    return expected_site or site


def choose_site(panel):
    data = panel.data
    original = data.encode()
    selected = thermal_location.selected_site(data)
    if selected is not None:
        thermal_location_ui.check_area(panel, selected)
        return selected
    reports = orchestration.report_sites(data.science)
    locations = [(p, None) for p, _, _ in orchestration.retained_locations(data.science)]
    options = []
    for p, ref in locations + reports:
        if not any(x[0] == p for x in options):
            options.append((p, ref))
    from .thermal_location_ui import map_point
    lon, lat = map_point(panel)
    map_site = orchestration.site_at(data.id, clean(data.name,150) or "Investigation point", lon, lat)
    if not any(p == map_site for p, _ in options):
        options.append((map_site, None))
    labels = []
    for i, (p, ref) in enumerate(options):
        x,y = p["geometry"]["coordinates"]
        origin = "Site Intelligence report" if ref else ("QGIS map centre (I confirm this point is in Germany)" if p == map_site else "Retained location evidence")
        labels.append(f"{i+1}. {origin} · {p['name']} · {y:.7f}, {x:.7f}")
    import_label = "Use point directly from a Site Intelligence evidence manifest…"
    labels.append(import_label)
    choice, ok = QInputDialog.getItem(panel.c.dock, "Review investigation point",
        "Select the exact German site point. This pilot does not establish a state boundary or legal coverage.",
        labels, 0, False)
    if not ok or choice not in labels:
        return None
    if panel.data is not data or data.encode() != original:
        raise ValueError("Investigation changed during site selection.")
    if choice == import_label:
        return import_site_report(panel)
    site, ref = options[labels.index(choice)]
    thermal_location_ui.check_area(panel, site)
    # Explicit selection is only association of an exact point; the WFS query
    # requires a separate outbound consent, and import/result review is native.
    staged = thermal_location.retain_site(data, site, True, ref)
    panel.data = staged
    panel.checkpoint()
    return site


def choose_action(parent, value):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Explore ground-source heat pump suitability")
    dialog.resize(720, 540)
    layout = QVBoxLayout(dialog)
    label = QLabel("One investigation · reviewed point evidence · preliminary screening")
    label.setWordWrap(True)
    layout.addWidget(label)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setPlainText(value["intention"] + "\n\nWhat we know\n• " +
                         "\n• ".join(value["known"] or ["Nothing reviewed yet."]) +
                         "\n\nWhat remains uncertain\n• " + "\n• ".join(value["missing"]) +
                         "\n\nNext steps\n" + "\n".join(
                             s["purpose"] + " · " + s["state"] + "\n  " + s["reason"]
                             for s in value["steps"]) +
                         "\n\nManual alternative: open Site Intelligence for the same point, "
                         "export its evidence manifest and review it here. Open Studio for "
                         "geological interpretation if needed; Thermal remains a separate "
                         "workbench. No suitability, drilling permission or safe design is inferred.")
    layout.addWidget(details)
    choices = [s["capability"] for s in value["steps"]
               if s["state"] == "review-required" and s["capability"] in ACTIONS]
    listing = QListWidget()
    for c in choices:
        listing.addItem(ACTIONS[c])
    if choices:
        listing.setCurrentRow(0)
    layout.addWidget(listing)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                               QDialogButtonBox.StandardButton.Cancel)
    button = buttons.button(QDialogButtonBox.StandardButton.Ok)
    button.setText("Continue with selected step")
    button.setEnabled(bool(choices))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() == QDialog.DialogCode.Accepted and 0 <= listing.currentRow() < len(choices):
        return choices[listing.currentRow()]
    return None


def start(panel, request):
    site = choose_site(panel)
    if site is None:
        return False
    adapters = {
        SITE_REPORT: lambda p: import_site_report(panel, p),
        BRANDENBURG: lambda p: thermal_location_ui.start(panel, p),
        EXPORT: lambda p: thermal_location_ui.export_retained(panel, p),
    }
    ops, authority = orchestration.create_controller(adapters)
    data = panel.data
    data.encode()
    value = ops.propose(request, data.science, site)
    choice = choose_action(panel.c.dock, value)
    if choice is None:
        return False
    if panel.data is not data or thermal_location.selected_site(data) != site:
        raise ValueError("Investigation or selected site changed; review again.")
    thermal_location_ui.check_area(panel, site)
    review = ops.prepare(request, data.science, site, choice)
    if review["digest"] != digest(value):
        authority.decline(review["reviewId"])
        raise ValueError("Scientific evidence changed; review the new plan.")
    # Human selected this action in the trusted UI. Native adapter still
    # requests any consequential approval; a proposal never grants it.
    authority.approve(review["reviewId"], review["digest"])
    return ops.dispatch(review["reviewId"], review["digest"], request, data.science, site)
