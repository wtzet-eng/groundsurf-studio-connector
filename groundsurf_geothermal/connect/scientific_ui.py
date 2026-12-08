"""Conversation entry point with explicit plan selection and local result records."""
import json
from pathlib import Path
from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import QInputDialog, QFileDialog
from . import scientific_intentions as sci

LABELS = {
    "inventory": "Inspect project and scientific evidence",
    "profiles": "Find linked profiles and review original documents",
    "grid_audit": "Audit an existing Studio numerical grid",
    "thermal_uncertainty": "Compare Studio thermal profiles with GroundSurf Thermal",
    "thermal_seasonal": "Compare seasonal borefield alternatives across geological realisations",
    "unsupported": "Not supported / cancel",
}


def ask(assistant):
    if assistant.job or assistant.running or assistant.waiting:
        return
    c = assistant.connect
    prompt = assistant.prompt.text().strip()
    if not prompt or len(prompt) > 4000:
        assistant.say("Enter a scientific question (up to 4,000 characters).")
        return
    fingerprint = sci.scope(c)

    def choose(proposed=None):
        if sci.scope(c) != fingerprint:
            assistant.say("Project or investigation changed; propose again.")
            return
        names = list(LABELS)
        choice, ok = QInputDialog.getItem(
            c.dock, "Review scientific intention",
            "AI proposal" if proposed else "Choose a supported workflow (without AI)",
            list(LABELS.values()), names.index(proposed) if proposed in names else names.index("unsupported"), False,
        )
        if ok:
            workflow = names[list(LABELS.values()).index(choice)]
            if workflow == "unsupported":
                assistant.say("No supported operation selected. No scientific calculation performed.")
                return
            if workflow == "thermal_uncertainty":
                from .thermal_ui import begin
                begin(assistant)
                return
            if workflow == "thermal_seasonal":
                from .seasonal_ui import begin
                begin(assistant)
                return
            plan = sci.make_plan(workflow, prompt, fingerprint)
            explanation = "\n".join(
                sci.CAPABILITIES[k]["purpose"] + " · " + sci.CAPABILITIES[k]["limitations"] for k in plan["steps"]
            )
            if assistant.ask("Approve scientific workflow?", explanation):
                execute(assistant, plan, proposed)

    from ..core.registry import propose
    from ..core.contracts import CAPABILITY
    from ..core.seasonal import CAPABILITY as SEASONAL
    proposed = propose(prompt)["capability"]
    if proposed in (CAPABILITY, SEASONAL):
        choose("thermal_seasonal" if proposed == SEASONAL else "thermal_uncertainty")
        return

    kind = assistant.provider.currentText()
    if c.ai_assisted.isChecked() and assistant.ai_ready():
        from .inference import local_plan, cloud_plan
        from .cloud_providers import destination
        port, model = assistant.ports.get(kind), assistant.models[kind]
        content = json.dumps(dict(question=prompt, availableWorkflows=list(LABELS.values()),
                                  selectedPackages=sum(r["selected"] for r in c.investigation.data.items)))
        approved = (assistant.ask(
            "Use local AI to propose a workflow?",
            "The question, supported workflows and selected package count are sent locally.",
        ) if port else assistant.review_inference(kind, destination(kind), prompt, content))
        if approved:
            token = assistant.api_key if not port else ""
            assistant.start_job(
                "Translate scientific intention",
                lambda cancel: local_plan(kind, port, model, content, research="science")
                if port else cloud_plan(kind, model, token, content, research="science"),
                choose, lambda error: choose() if error != "Cancelled." else None,
            )
            return
    choose()


def review_result(assistant):
    c = assistant.connect
    request, _ = QFileDialog.getOpenFileName(c.dock, "Select original scientific request", "",
                                             "Scientific request (*.gsworkflow)")
    if not request:
        return
    result, _ = QFileDialog.getOpenFileName(c.dock, "Select Studio scientific result", "",
                                            "Scientific result (*.gsresult)")
    if not result:
        return

    def read(path, limit):
        with Path(path).open("rb") as f:
            raw = f.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Scientific record exceeds local limit.")
        return raw
    record = sci.read_result(read(result, 65536), json.loads(read(request, 16384)))
    counts = record["counts"]
    assistant.say(
        f"Returned grid audit · {counts['active']} active cells of {sum(counts.values())}. "
        f"Active-cell volume estimate: {record['activeCellVolumeM3']:,.6g} m³. "
        f"Unsupported {counts['unsupported']}; ambiguous {counts['ambiguous']}; fault review {counts['fault-review']}. "
        "Request ID and arithmetic checked locally. Imported report is not independently authenticated. "
        "This is a discretisation estimate, not exact reservoir volume, reserves or flow simulation."
    )


def execute(assistant, plan, proposed=None):
    c = assistant.connect
    if (plan.get("protocol") != sci.VERSION or sci.scope(c) != plan["scope"]
            or plan["steps"] != sci.WORKFLOWS.get(plan["workflow"])):
        raise ValueError("Workflow context or capability inventory changed.")
    results = []
    panel = c.investigation
    for step in plan["steps"]:
        if step == "qgis.inspect":
            layers = list(QgsProject.instance().mapLayers().values())
            from qgis.core import Qgis
            result = dict(layers=len(layers), raster=sum(layer.type() == Qgis.LayerType.Raster for layer in layers),
                          vector=sum(layer.type() == Qgis.LayerType.Vector for layer in layers),
                          missingCrs=sum(not layer.crs().isValid() for layer in layers))
        elif step == "investigation.inspect":
            result = sci.inventory(panel.data)
        elif step == "document.links":
            result = sci.inventory(panel.data)["pointPackages"]
        elif step == "document.review":
            result = {"status": "human action required", "next": "Select original document or borehole package."}
        elif step == "studio.grid.audit":
            destination, _ = QFileDialog.getSaveFileName(
                c.dock, "Save Studio scientific request", str(c.transfer_root() / "Grid-audit.gsworkflow"),
                "Scientific request (*.gsworkflow)")
            if destination:
                path = Path(destination)
                if not path.suffix:
                    path = path.with_suffix(".gsworkflow")
                path.write_text(json.dumps(sci.studio_request(plan), indent=2), encoding="utf8")
                result = {"status": "awaiting Studio execution", "file": str(path),
                          "next": "Open the saved Studio project, then Connect > Scientific workflow."}
            else:
                result = {"status": "cancelled"}
        else:
            raise ValueError("Unknown capability.")
        results.append(dict(capability=step, version=1, result=result))
    record = dict(plan=plan, proposal=proposed, results=results)
    folder = c.new_transfer_folder("Scientific-workflow")
    (folder / "workflow.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf8")
    lines = ["Scientific workflow · " + LABELS[plan["workflow"]]]
    for entry in results:
        r = entry["result"]
        step = entry["capability"]
        if step == "qgis.inspect":
            lines.append(
                f"QGIS: {r['layers']} layers ({r['vector']} vector, {r['raster']} raster); "
                f"{r['missingCrs']} missing coordinate references."
            )
        elif step == "investigation.inspect":
            lines.append(
                f"Investigation: {r['selected']} selected evidence packages of {r['packages']}; "
                f"{r['uniqueDocuments']} unique original documents; "
                f"{r['documentsWithReviewedRows']} documents with reviewed rows."
            )
            lines.append("Package counts do not measure scientific completeness.")
        elif step == "document.links":
            lines.append(
                f"{sum(x['recognisedLinks'] for x in r)} recognised profile links "
                "across selected location packages; availability and geological content not verified."
            )
        elif step == "document.review":
            lines.append("Choose a document or linked borehole for scientific review.")
        elif step == "studio.grid.audit":
            lines.append("Studio: " + r["status"] + ".")
            if "next" in r:
                lines.append(r["next"])
                lines.append("Request saved: " + r["file"])
    lines.append("Local workflow record: " + str(folder))
    assistant.say("\n\n".join(lines))
    if plan["workflow"] == "profiles":
        candidates = [i for i, r in enumerate(panel.data.items) if r["selected"] and
                      (sci.is_document(r) or any(
                          p["package"] == r["sha256"] and p["recognisedLinks"]
                          for p in sci.inventory(panel.data)["pointPackages"]))]
        if not candidates:
            assistant.say("No recognised profile links or original document packages. No profiles inferred.")
            return
        labels = [str(i + 1) + " · " + panel.data.items[i]["name"] for i in candidates]
        selected, ok = QInputDialog.getItem(c.dock, "Review evidence", "Choose evidence package", labels, 0, False)
        if ok:
            panel.list.setCurrentIndex(candidates[labels.index(selected)])
            if sci.is_document(panel.selected()):
                panel.run(panel.review_document)
            else:
                panel.run(panel.find_profile)
