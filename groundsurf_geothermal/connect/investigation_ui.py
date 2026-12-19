"""Local working investigation and explicit QGIS project association."""

import json
import os
from pathlib import Path

import csv
from qgis.core import QgsApplication, QgsProject, QgsSettings, QgsVectorLayer
from qgis.PyQt.QtCore import QProcess, QTimer
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import handoff
from .persistent import Investigation, LIMITATION, bounded, migration_packages, title


class InvestigationPanel:
    def __init__(self, connect, layout):
        self.c = connect
        self.data = Investigation()
        self.path = None
        self.project = QgsProject.instance()
        self.recovery = Path(QgsApplication.qgisSettingsDirPath()) / "groundsurf-investigations"
        self.recovery.mkdir(exist_ok=True, parents=True)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        for label, fn in (
            ("Open investigation in Studio", self.advance_model),
        ):
            btn = QPushButton(label)
            btn.setObjectName("GroundSurfPrimary")
            self.studio_button = btn
            btn.clicked.connect(lambda _, f=fn: self.run(f))
            layout.addWidget(btn)
        self.details = QWidget()
        box = QVBoxLayout(self.details)
        self.list = QComboBox()
        box.addWidget(self.list)
        menu = QMenu(self.details)
        for label, fn in (
            ("Save investigation…", self.save),
            ("Open investigation…", self.open),
            ("Choose trusted browser Studio…", self.choose_receiver),
            ("Scientific objects…", self.science_objects),
            ("Retain an evidence table…", self.attach_table),
            ("Continue in a specialist application…", self.request_specialist),
            ("Check groundwater protection — Brandenburg point…", self.thermal_location),
            ("Receive scientific file…", self.receive_science),
            ("Inspect evidence", self.inspect),
            ("End guided modelling route", self.end_model),
            ("Open in Studio manually", self.studio),
            ("Rename evidence", self.rename),
            ("Include or exclude from Studio", self.toggle),
            ("Remove reference", self.remove),
            ("Add point evidence to QGIS", self.map_points),
            ("Add evidence file…", self.add_file),
            ("Prepare local landscape…", self.local_landscape),
            ("Find linked geological profile…", self.find_profile),
            ("Add geological document…", self.add_document),
            ("Review selected document…", self.review_document),
            ("Review Studio scientific result…", self.scientific_result),
            ("Add transfer folder…", self.add_folder),
            ("New working investigation", self.new),
            ("Recover working investigation…", self.recover),
        ):
            menu.addAction(label).triggered.connect(lambda _, f=fn: self.run(f))
        actions = QPushButton("Investigation evidence…")
        actions.setMenu(menu)
        box.addWidget(actions)
        layout.addWidget(self.details)
        self.details.show()
        self.project.readProject.connect(self.schedule_restore)
        self.project.cleared.connect(self.on_clear)
        self.refresh()
        self.schedule_restore()

    def run(self, fn):
        try:
            return fn()
        except (
            OSError,
            ValueError,
            AttributeError,
            KeyError,
            TypeError,
            RuntimeError,
            OverflowError,
            IndexError,
            csv.Error,
        ) as exc:
            self.c.assistant_dock.say(f"Investigation: {exc}")
            return False

    def thermal_location(self):
        from .thermal_location_ui import start
        return start(self)

    def close(self):
        task = getattr(self, "thermal_location_task", None)
        if task is not None:
            task.cancel()
        self.project.readProject.disconnect(self.schedule_restore)
        self.project.cleared.disconnect(self.on_clear)
        self.c = None

    def refresh(self):
        index = self.list.currentIndex()
        self.list.clear()
        for row in self.data.items:
            self.list.addItem(row["name"] + ("" if row["selected"] else " (excluded)"))
        if 0 <= index < self.list.count():
            self.list.setCurrentIndex(index)
        from ..core.scientific_manifest import current
        products = sum(r["format"] != "groundsurf-evidence/1" for r in current(self.data.science))
        self.status.setToolTip("Investigation: " + self.data.id)
        self.status.setText(
            f"{self.data.name} · {len(self.data.items)} evidence packages · {products} scientific objects"
            + (" · unsaved changes" if self.data.dirty else "")
        )

        from . import guided_model as guide
        if self.data.guided:
            step = guide.next_step(self.data)
            self.status.setText(self.status.text() + "\nGuided geological model · " +
                                guide.description(self.data))
            self.studio_button.setText({
                "acquire": "Next: find boreholes",
                "review": "Next: review geological evidence",
                "studio": "Next: open in Studio",
                "handed-off": "Open evidence in Studio again",
            }[step])
        else:
            self.studio_button.setText("Open investigation in Studio")
        if getattr(self.c, "investigation", None) is self:
            self.c.refresh_intention()

    def current_area(self):
        geom, crs, _ = self.c.area()
        return dict(wkt=geom.asWkt(), crs=crs.authid() or crs.toWkt())

    def start_model(self, intent):
        from . import guided_model as guide
        if self.data.guided is None:
            area = self.current_area()
            if self.data.study_area is not None and self.data.study_area != area:
                if not self.c.assistant_dock.ask(
                    "Review study area?",
                    "The saved investigation area differs from the current map. "
                    "Use the current map for this guided route? Existing evidence is retained and needs spatial review."
                ):
                    return False
            if not self.c.assistant_dock.ask(
                "Start guided geological modelling?",
                "Find boreholes, review original geological intervals and other evidence, then transfer to Studio. "
                "All data acquisition and interpretation require your review."
            ):
                return False
            self.data.guided = guide.new(intent, area)
            if self.data.study_area is None:
                self.data.study_area = area
            self.checkpoint()
        self.c.show_evidence_review()
        self.c.assistant_dock.say("Guided modelling route. " + guide.description(self.data))
        return True

    def end_model(self):
        if self.data.guided and self.c.assistant_dock.ask(
            "End guided route?", "Retain all evidence and scientific objects, and clear the guided intention?"
        ):
            self.data.guided = None
            self.checkpoint()

    def advance_model(self):
        from . import guided_model as guide
        a = self.c.assistant_dock
        step = guide.next_step(self.data)
        if step is None:
            return self.studio()
        if step == "acquire":
            if self.current_area() != self.data.guided["area"]:
                raise ValueError("Map area changed. Restore the original selection or end and start a new guided route.")
            self.c.select_route(0)
            self.c.request.setPlainText("Find boreholes in this area")
            for key, check in self.c.data_checks.items():
                check.setChecked(key == "boreholes")
            a.submit_request({"boreholes"})
            return
        if step == "review":
            choices = ["Find additional geological sources", "Add original evidence file",
                       "Inspect selected evidence", "Review selected evidence and continue", "Cancel"]
            choice, ok = QInputDialog.getItem(self.c.dock, "Review geological evidence",
                                              guide.description(self.data), choices, 4, False)
            if not ok or choice == choices[4]:
                return False
            if choice == choices[0]:
                if self.current_area() != self.data.guided["area"]:
                    raise ValueError("Map area changed. Restore the original selection before searching.")
                for key, check in self.c.data_checks.items():
                    check.setChecked(key == "boreholes")
                a.guided_more()
                return
            if choice == choices[1]:
                return self.add_file()
            if choice == choices[2]:
                return self.inspect()
            # This records a human review, never a permission to execute.
            if a.ask("Review selected evidence?",
                     guide.description(self.data) +
                     "\nReview original records, CRS, datum, location, depth and limitations. "
                     "Header-only records cannot define geological horizons. Continue to evidence transfer only?"):
                self.data.guided["reviewed"] = guide.selection(self.data)
                self.data.guided["handoff"] = None
                self.checkpoint()
            return
        if not a.ask("Open reviewed evidence in Studio?",
                     guide.description(self.data) +
                     "\nThis opens evidence for interpretation. It does not create or validate a geological model."):
            return False
        reviewed = guide.selection(self.data)
        if self.studio():
            if guide.selection(self.data) == reviewed:
                self.data.guided["handoff"] = reviewed
                self.checkpoint()
                a.say("Studio handoff requested. Geological interpretation remains a separate task.")
            else:
                a.say("Evidence changed during transfer; review the new selection before the next handoff.")
            return True
        return False

    def checkpoint(self):
        self.data.dirty = True
        self.refresh()
        self.data.save(self.recovery / (self.data.id + ".gstransfer"))

    def remember_area(self):
        if self.data.study_area is None:
            try:
                geom, crs, _ = self.c.area()
                area = {"wkt": geom.asWkt(), "crs": crs.authid() or crs.toWkt()}
                if all(0 < len(value) <= 65536 for value in area.values()):
                    self.data.study_area = area
            except (ValueError, RuntimeError):
                pass  # Imported evidence can be reviewed without a map selection.

    def capture(self, raw, label=None, area=None):
        if self.data.add(raw, label, area):
            self.remember_area()
            self.checkpoint()

    def selected(self):
        i = self.list.currentIndex()
        if i < 0:
            raise ValueError("Add some evidence first.")
        return self.data.items[i]

    def inspect(self):
        row = self.selected()
        self.c.assistant_dock.say(
            f"{row['name']}\nAvailable evidence\n{chr(10).join(self.data.details(row))}\n"
            f"Added {row['acquired']}\nScientific limitations\n"
            f"{chr(10).join(self.data.limitations())}\nNext step: check original metadata and missing observations."
        )

    def rename(self):
        r = self.selected()
        name, ok = QInputDialog.getText(
            self.c.dock, "Rename evidence", "Evidence name", text=r["name"]
        )
        if ok:
            r["name"] = title(name)
            self.data.event("renamed", r["sha256"])
            self.checkpoint()

    def toggle(self):
        r = self.selected()
        r["selected"] = not r["selected"]
        self.data.event("selection", r["sha256"])
        self.checkpoint()

    def remove(self):
        r = self.selected()
        if self.c.assistant_dock.ask(
            "Remove evidence reference?", r["name"] + " will be removed from this investigation."
        ):
            self.data.items.remove(r)
            self.data.event("removed", r["sha256"])
            self.checkpoint()

    def map_points(self):
        import base64

        r = self.selected()
        obj = json.loads(r["transfer"])
        member = next(
            (m for m in obj["members"] if m["path"] in ("boreholes.geojson", "research.geojson")),
            None,
        )
        if not member:
            raise ValueError("This evidence has no directly mappable GeoJSON.")
        # A durable copy allows the QGIS layer to survive application restart.
        path = self.recovery / (r["sha256"] + ".geojson")
        with path.open("wb") as f:
            f.write(base64.b64decode(member["bytes"], validate=True))
        layer = QgsVectorLayer(str(path), r["name"], "ogr")
        if not layer.isValid():
            raise ValueError("QGIS could not read the source geometry.")
        self.project.addMapLayer(layer)

    def find_profile(self):
        import base64

        row = self.selected()
        files = json.loads(row["transfer"])["members"]
        member = next((m for m in files if m["path"] == "boreholes.geojson"), None)
        if not member:
            raise ValueError("Select a borehole location evidence package.")
        data = json.loads(base64.b64decode(member["bytes"], validate=True))
        return self.c.assistant_dock.view_profile(data=data)

    def request_specialist(self):
        from .workspace_ui import request
        return request(self)

    def attach_table(self):
        from .workspace_ui import attach_table
        return attach_table(self)

    def science_objects(self):
        from .scientific_exchange_ui import inspect_objects
        return inspect_objects(self)

    def receive_science(self):
        from .scientific_exchange_ui import receive
        return receive(self)

    def scientific_result(self):
        from .scientific_ui import review_result

        return review_result(self.c.assistant_dock)

    def add_document(self):
        from .document_ui import import_local

        return import_local(self)

    def review_document(self):
        from .document_ui import review_selected

        return review_selected(self)

    def local_landscape(self):
        from .local_landscape import choose

        return choose(self)

    def add_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self.c.dock,
            "Add original evidence",
            "",
            "Evidence and science (*.gsinvestigation *.gstransfer *.geojson *.csv *.pdf *.gsresult *.gsthermal *.gsseasonal *.json)",
        )
        if path:
            self.import_path(path)

    def add_folder(self):
        path = QFileDialog.getExistingDirectory(
            self.c.dock, "Add a transfer folder", str(self.c.transfer_root())
        )
        if path:
            self.import_path(path)

    def import_path(self, path):
        source = Path(path)
        if source.is_file() and source.suffix.lower() not in (".geojson", ".csv", ".pdf"):
            from ..core.contracts import read_record
            obj = read_record(bounded(source), limit=64 * 1024**2)
            if isinstance(obj, dict) and obj.get("version") != 1:
                from .scientific_exchange_ui import receive
                return receive(self, source)
        packages = migration_packages(path)
        candidate = Investigation()
        for raw, label in packages:
            if json.loads(raw).get("version") == 2:
                incoming = Investigation.decode(raw)
                for item in incoming.items:
                    candidate.add(item["transfer"], item["name"])
            else:
                candidate.add(raw, label)
        if not candidate.items:
            raise ValueError("No original evidence in the selected transfer.")
        summaries = "\n".join(item["summary"] for item in candidate.items)
        if self.c.assistant_dock.ask(
            "Add original evidence?", summaries + "\n" + LIMITATION
        ):
            # Validate the whole batch before changing the working investigation.
            staged = Investigation.decode(self.data.encode())
            changed = False
            for item in candidate.items:
                changed = staged.add(item["transfer"], item["name"]) or changed
            if changed:
                self.data = staged
                self.remember_area()
                self.checkpoint()

    def associate(self):
        if self.path:
            ref = str(self.path.absolute())
            if self.project.fileName():
                try:
                    ref = os.path.relpath(self.path, Path(self.project.fileName()).parent)
                except ValueError:
                    pass  # Windows volumes may have different drive letters.
            self.project.writeEntry("GroundSurfInvestigation", "path", ref)
            self.project.writeEntry("GroundSurfInvestigation", "id", self.data.id)
            self.project.setDirty(True)
            self.c.assistant_dock.say("Save the QGIS project to retain the investigation link.")

    def save(self):
        path, _ = QFileDialog.getSaveFileName(
            self.c.dock,
            "Save scientific investigation",
            str(self.path or self.c.transfer_root() / "Investigation.gsinvestigation"),
            "GroundSurf investigation (*.gsinvestigation *.gstransfer)",
        )
        if not path:
            return
        path = Path(path)
        if not path.suffix:
            path = path.with_suffix(".gsinvestigation")
        name, ok = QInputDialog.getText(
            self.c.dock,
            "Investigation name",
            "Name",
            text=path.stem if self.path is None else self.data.name,
        )
        if not ok:
            return
        old = self.data.name
        try:
            self.data.name = title(name)
            self.remember_area()
            self.data.save(path)
        except Exception:
            self.data.name = old
            raise
        self.path = path
        self.data.dirty = False
        self.refresh()
        self.associate()
        (self.recovery / (self.data.id + ".gstransfer")).unlink(missing_ok=True)

    def switch(self, data, path):
        if self.data.dirty:
            self.checkpoint()
        self.data = data
        self.path = path
        self.refresh()
        from .intention_progress_ui import prepare
        prepare(self.c, restored=True)

    def new(self):
        self.switch(Investigation(), None)
        for k in ("id", "path"):
            self.project.removeEntry("GroundSurfInvestigation", k)

    def open(self):
        path, _ = QFileDialog.getOpenFileName(
            self.c.dock,
            "Open scientific investigation",
            str(self.c.transfer_root()),
            "GroundSurf investigations (*.gsinvestigation *.gstransfer)",
        )
        if path:
            raw = bounded(path)
            if json.loads(raw).get("version") == 1:
                self.import_path(path)
                return
            self.switch(Investigation.decode(raw), Path(path))
            self.associate()

    def recover(self):
        path, _ = QFileDialog.getOpenFileName(
            self.c.dock,
            "Recover a local working investigation",
            str(self.recovery),
            "Working investigations (*.gstransfer)",
        )
        if path:
            self.switch(Investigation.decode(bounded(path)), None)
            self.checkpoint()

    def on_clear(self, *_):
        self.switch(Investigation(), None)

    def schedule_restore(self, *_):
        QTimer.singleShot(0, lambda: self.run(self.restore) if self.c else None)

    def restore(self):
        ref, _ = self.project.readEntry("GroundSurfInvestigation", "path", "")
        ident, _ = self.project.readEntry("GroundSurfInvestigation", "id", "")
        if not self.project.fileName() or not ref or not ident:
            return
        if not self.c.assistant_dock.ask(
            "Restore associated investigation?",
            "Open the saved scientific evidence linked to this QGIS project?",
        ):
            return
        path = Path(self.project.fileName()).parent / ref
        relink = not path.is_file()
        if relink:
            chosen, _ = QFileDialog.getOpenFileName(
                self.c.dock, "Relink the missing investigation", "", "Investigation (*.gsinvestigation *.gstransfer)"
            )
            if not chosen:
                return
            path = Path(chosen)
        data = Investigation.decode(bounded(path))
        if data.id != ident:
            raise ValueError("The selected investigation has a different identifier.")
        self.switch(data, path)
        if relink:
            self.associate()

    def choose_receiver(self):
        settings = QgsSettings()
        path, _ = QFileDialog.getOpenFileName(
            self.c.dock, "Choose trusted GroundSurf Studio offline application",
            settings.value(
                "GroundSurfConnect/investigationStudio",
                str(Path.home() / "Downloads"), type=str
            ),
            "Studio offline application (*.html)",
        )
        if not path:
            return False
        _, info = handoff.read_receiver(path)
        if not self.c.assistant_dock.ask(
            "Trust this local Studio application?",
            f"GroundSurf Studio {info['version']} · investigation protocol 2\n{path}\n"
            f"SHA-256: {info['sha256']}\n\n"
            "Only approve an application obtained from a trusted GroundSurf distribution. "
            "Compatibility metadata is not proof of authenticity. This exact file will be "
            "remembered; changed files require approval again.",
        ):
            return False
        settings.setValue("GroundSurfConnect/investigationStudio", path)
        settings.setValue("GroundSurfConnect/investigationStudioHash", info["sha256"])
        self.c.assistant_dock.say(f"Trusted local browser Studio {info['version']} selected.")
        return True

    def studio(self):
        from .project_evidence import collect, scene_payload

        staged, report = collect(self.project, self.data)
        if report:
            details = "\n".join(f"{name}: {status}" for name, status in report)
            needs_review = any(status == "New evidence" or status.startswith("Not added:")
                               for _, status in report)
            if needs_review and not self.c.assistant_dock.ask(
                "Review QGIS evidence transfer?",
                details + "\n\nInclude supported original files and selected investigation evidence? "
                "Unsupported or filtered layers are not converted. Existing exclusions are retained.",
            ):
                return False
            if len(staged.items) != len(self.data.items):
                self.data = staged
                self.remember_area()
                self.checkpoint()
            self.c.assistant_dock.say(details)
        if not any(r["selected"] for r in self.data.items):
            raise ValueError("Select evidence to open in Studio.")
        payload = scene_payload(self.data)
        mode = QgsSettings().value("GroundSurfConnect/studioMode", 0, type=int)
        exe = handoff.desktop(investigation=True) if mode != 1 else None
        if exe:
            parent = self.c.preview_tmp.name
            path = handoff.launch_file(parent, payload)
            program, args = handoff.desktop_launch_arguments(exe, path, parent, investigation=True)
            started, _pid = QProcess.startDetached(program, args, str(Path(program).parent))
            if not started:
                raise ValueError(
                    "Desktop Studio could not start. Your investigation remains available."
                )
            self.c.assistant_dock.say("Compatible desktop Studio launched. Evidence attachment is handled by Studio.")
            return True
        if mode == 2 and not self.c.assistant_dock.ask(
            "Desktop receiver unavailable?", "Open this investigation in local browser Studio?"
        ):
            return False
        html = handoff.investigation_receiver()
        if html is None and self.choose_receiver():
            html = handoff.investigation_receiver()
        if html is None and not QgsSettings().value(
            "GroundSurfConnect/investigationStudio", "", type=str
        ):
            legacy = handoff.investigation_receiver(legacy=True)
            if legacy and self.c.assistant_dock.ask(
                "Use the older verified receiver?",
                "The earlier bundled Studio remains available as a local fallback. "
                "It may require manual attachment. Use it for this transfer?",
            ):
                html = legacy
        if html is None:
            fallback = handoff.launch_file(str(self.c.transfer_root()), payload)
            self.c.assistant_dock.say(
                "No trusted compatible Studio receiver. Open Studio manually and select "
                f"Reopen evidence archive: {fallback}"
            )
            return False
        return self.c.launch_browser(payload, html)
