import json
import tempfile
from pathlib import Path
from shutil import which

import processing
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
    QgsSettings,
    QgsTask,
    QgsWkbTypes,
)
from qgis.gui import QgsExtentWidget
from qgis.PyQt.QtCore import Qt, QUrl, QStandardPaths, QProcess
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QAction,
    QComboBox,
    QCheckBox,
    QGridLayout,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QApplication,
    QLabel,
    QDialog,
    QTextEdit,
    QDialogButtonBox,
    QTabWidget,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import handoff
from .appearance import RequestEdit, scroll_page, stylesheet, text_palette, wrap_results
from .catalogue import acquisition_adapter, discover, source_groups
from .package import create_package, validate, write_view
from .provider import Provider, box, mask_file
from .raster import grid


class BrowserDownload(QgsTask):
    def __init__(self, callback):
        super().__init__("Retrieve compatible browser Studio", QgsTask.Flag.CanCancel)
        self.callback = callback
        self.html = None

    def run(self):
        import hashlib
        from urllib.request import build_opener
        from .catalogue import NoRedirect

        try:
            url = "https://studio.groundsurf.net/connector/081/" + handoff.RECEIVER
            with build_opener(NoRedirect()).open(url, timeout=10) as reply:
                data = reply.read(4 * 1024**2 + 1)
            if self.isCanceled() or hashlib.sha256(data).hexdigest() != handoff.DIGEST:
                return False
            self.html = data
            return True
        except OSError:
            return False

    def finished(self, ok):
        if self.callback:
            self.callback(self, self.html if ok else None)


class LandscapeTask(QgsTask):
    def __init__(self, destination, bounds, step, polygon_json, provider, adapter, done):
        super().__init__("GroundSurf landscape transfer", QgsTask.Flag.CanCancel)
        self.destination, self.bounds, self.step = destination, bounds, step
        self.polygon_json, self.done, self.error = polygon_json, done, ""
        self.source_provider, self.adapter = provider, adapter

    def run(self):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dems, photos = self.adapter.acquire(
                    self.bounds, tmp, self.isCanceled, lambda p: self.setProgress(p * 0.55)
                )
                mask = Path(tmp) / "area.geojson"
                mask.write_text(self.polygon_json, encoding="utf-8")
                create_package(
                    self.destination,
                    dems,
                    photos,
                    self.bounds,
                    self.adapter.crs,
                    self.step,
                    "DTM",
                    self.adapter.datum,
                    self.adapter.rights,
                    dict(
                        provider=self.source_provider,
                        tiles=self.adapter.plan(self.bounds),
                        acquisitionDate=None,
                        licence=self.adapter.licence,
                        cutline=json.loads(self.polygon_json),
                    ),
                    self.isCanceled,
                    lambda p: self.setProgress(55 + p * 0.45),
                    str(mask),
                )
            return True
        except Exception as exc:
            self.error = str(exc)
            return False

    def finished(self, ok):
        if self.done:
            self.done(ok, self.destination, self.error)


class Connect:
    def __init__(self, iface):
        self.iface = iface
        self.dock = self.task = self.assistant_dock = None
        self.provider = Provider()
        self.investigation = None
        self.package = None
        self.preview_tmp = tempfile.TemporaryDirectory()
        self.browser_jobs = []
        self.embedded = False
        self.select_discovery = None
        self.registered = False

    def register(self):
        if QgsApplication.processingRegistry().providerById("groundsurf"):
            return False
        self.registered = QgsApplication.processingRegistry().addProvider(self.provider)
        return self.registered

    def initGui(self):
        if not self.register():
            raise RuntimeError("The Processing provider ID groundsurf is already in use.")
        self.action = QAction("GroundSurf Connect", self.iface.mainWindow())
        self.action.triggered.connect(self.show)
        self.iface.addPluginToMenu("GroundSurf Connect", self.action)

        self.assistant_action = QAction("GroundSurf Assistant", self.iface.mainWindow())
        self.assistant_action.triggered.connect(self.assistant)
        self.iface.addPluginToMenu("GroundSurf Connect", self.assistant_action)

    def unload(self):
        if self.investigation:
            self.investigation.close()
            self.investigation = None
        for job in self.browser_jobs:
            job.callback = None
            job.cancel()
        self.browser_jobs.clear()
        if not self.embedded and hasattr(self, "assistant_action"):
            self.iface.removePluginMenu("GroundSurf Connect", self.assistant_action)
            self.iface.removePluginMenu("GroundSurf Connect", self.action)
        if self.assistant_dock:
            self.assistant_dock.shutdown()
        if self.task:
            self.task.done = None
            self.task.cancel()
        if self.dock:
            QApplication.instance().paletteChanged.disconnect(self.update_appearance)
            if not self.embedded:
                self.iface.removeDockWidget(self.dock)
                self.dock.deleteLater()
        if self.registered:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.registered = False
        self.preview_tmp.cleanup()

    def show(self):
        if self.dock:
            if self.select_discovery:
                self.select_discovery()
            self.dock.show()
            self.dock.raise_()
            return
        self.dock = QDockWidget("GroundSurf Connect", self.iface.mainWindow())
        self.dock.setObjectName("GroundSurfConnectDock")
        self.build_widget()

    def embed(self, dock, select_discovery):
        self.embedded = True
        self.dock = dock
        self.select_discovery = select_discovery
        return self.build_widget()

    def build_widget(self):
        widget = QWidget()
        widget.setObjectName("GroundSurfConnect")
        widget.setStyleSheet(stylesheet())
        self.theme_widget = widget
        QApplication.instance().paletteChanged.connect(self.update_appearance)
        lay = QVBoxLayout(widget)
        lay.setSpacing(6)
        lay.setContentsMargins(8, 6, 8, 6)
        title = QLabel("Your scientific investigation")
        title.setWordWrap(True)
        lay.addWidget(title)
        nav = QHBoxLayout()
        self.find_route = QPushButton("1 · Find data")
        self.review_route = QPushButton("2 · Review")
        self.tools_toggle = QPushButton("Settings")
        for route in (self.find_route, self.review_route, self.tools_toggle):
            route.setCheckable(True)
            nav.addWidget(route)
        lay.addLayout(nav)
        self.stage_hint = QLabel()
        self.stage_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.stage_hint.setWordWrap(True)
        lay.addWidget(self.stage_hint)
        self.saved_intention = QPushButton("Saved request…")
        self.saved_intention.hide()
        self.saved_intention.clicked.connect(self.resume_intention)
        lay.addWidget(self.saved_intention)
        self.search_form = QWidget()
        search_lay = QVBoxLayout(self.search_form)
        search_lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.search_form)
        self.extent = QgsExtentWidget()
        self.extent.setMapCanvas(self.iface.mapCanvas(), True)
        project_crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        self.extent.setOutputCrs(project_crs)
        self.extent.setCurrentExtent(
            self.iface.mapCanvas().extent(), self.iface.mapCanvas().mapSettings().destinationCrs()
        )
        self.extent.setOutputExtentFromCurrent()
        form = QFormLayout()
        search_lay.addLayout(form)
        self.mode = QComboBox()
        self.mode.addItems(
            [
                "Custom extent",
                "Current map extent",
                "Selected polygon or parcel",
                "Active layer extent",
            ]
        )
        self.mode.setCurrentIndex(1)
        form.addRow("Area", self.mode)
        search_lay.addWidget(self.extent)
        self.extent.setVisible(False)
        self.mode.currentIndexChanged.connect(lambda i: self.extent.setVisible(i == 0))
        self.spacing = QDoubleSpinBox()
        self.spacing.setRange(0.4, 1000)
        self.spacing.setValue(2)
        self.spacing.setSuffix(" m")
        self.buffer = QDoubleSpinBox()
        self.buffer.setRange(0, 10000)
        self.buffer.setSuffix(" m")
        self.advanced = QPushButton("Area and source settings")
        self.advanced.setCheckable(True)
        self.advanced_panel = QWidget()
        advanced_form = QFormLayout(self.advanced_panel)
        advanced_form.setContentsMargins(0, 0, 0, 0)
        advanced_form.addRow("Grid spacing", self.spacing)
        advanced_form.addRow("Buffer", self.buffer)
        self.advanced_panel.hide()
        self.advanced.toggled.connect(self.advanced_panel.setVisible)
        from .guided_discovery import DATA_TYPES, DEFAULT_ROLES

        self.choose_types = QPushButton("Choose data types manually")
        self.choose_types.setCheckable(True)
        search_lay.addWidget(self.choose_types)
        self.types_panel = QWidget()
        categories = QGridLayout(self.types_panel)
        categories.setContentsMargins(0, 0, 0, 0)
        categories.setSpacing(4)
        self.data_checks = {}
        for i, (role, name, _) in enumerate(DATA_TYPES):
            check = QCheckBox(name)
            check.setChecked(role in DEFAULT_ROLES)
            categories.addWidget(check, i // 2, i % 2)
            self.data_checks[role] = check
        search_lay.addWidget(self.types_panel)
        self.types_panel.hide()
        self.choose_types.toggled.connect(self.types_panel.setVisible)
        # Reflow categories to one column when the dock is narrow.
        self.category_layout = categories
        self.request = RequestEdit()
        self.request.setMinimumHeight(48)
        self.request.setMaximumHeight(84)
        self.request.setPlaceholderText(
            "What would you like to do?\n e.g. Find boreholes, or build a geological model"
        )
        search_lay.insertWidget(0, self.request)
        self.find_button = QPushButton("Continue")
        self.find_button.setObjectName("GroundSurfPrimary")
        self.request.textChanged.connect(self.update_request_action)
        actions = QHBoxLayout()
        actions.addWidget(self.find_button, 1)
        self.basic_button = QPushButton("Basic review")
        self.basic_button.setToolTip("Review the question and evidence locally. No AI or downloads.")
        self.basic_button.clicked.connect(self.basic_review)
        actions.addWidget(self.basic_button)
        search_lay.addLayout(actions)
        self.science_button = QPushButton("Scientific calculations…")
        self.science_button.clicked.connect(self.ask_scientific_question)
        self.source = QComboBox()
        self.source.addItem("Automatic (recommended)", "auto")
        advanced_form.addRow("Source", self.source)
        self.tabs = QTabWidget()

        manual = QWidget()
        manual.setObjectName("GroundSurfManual")
        manual_lay = QVBoxLayout(manual)
        manual_lay.setContentsMargins(2, 4, 2, 4)

        def button(label, fn):
            btn = QPushButton(label)
            btn.clicked.connect(fn)
            manual_lay.addWidget(btn)
            return btn

        button("Discover terrain and imagery", self.discover)
        self.report = QTextBrowser()
        self.report.setOpenExternalLinks(False)
        wrap_results(self.report)
        manual_lay.addWidget(self.report, 1)
        self.download = button("Prepare from selected source", self.download_area)
        button(
            "Prepare from local layers…",
            lambda: processing.execAlgorithmDialog("groundsurf:create_transfer_package", {}),
        )
        button("Preview terrain…", self.preview)
        button("Send existing terrain to Studio…", self.studio)
        self.studio_mode = QComboBox()
        self.studio_mode.addItems(
            ["Automatic (recommended)", "Always use browser Studio", "Always use desktop Studio"]
        )
        mode = QgsSettings().value("GroundSurfConnect/studioMode", 0, type=int)
        self.studio_mode.setCurrentIndex(mode if mode in (0, 1, 2) else 0)
        self.studio_mode.currentIndexChanged.connect(
            lambda i: QgsSettings().setValue("GroundSurfConnect/studioMode", i)
        )
        manual_lay.addWidget(QLabel("Studio preference"))
        manual_lay.addWidget(self.studio_mode)
        button("Change Studio application…", self.choose_studio)
        import platform

        os_label = {"Linux": "Linux", "Windows": "Windows", "Darwin": "macOS"}.get(
            platform.system(), "desktop"
        )
        button("Desktop downloads · " + os_label, self.desktop_download)
        button("Check my setup", self.check_setup)
        from .assistant_dock import AssistantDock

        self.assistant_dock = AssistantDock(self)
        self.assistant_scroll = scroll_page(self.assistant_dock)
        self.manual_scroll = scroll_page(manual)
        self.tabs.addTab(self.assistant_scroll, "Workflow")
        self.tabs.addTab(self.manual_scroll, "Advanced tools")
        self.tabs.tabBar().hide()
        manual_lay.addWidget(self.assistant_dock.ai_plan)
        manual_lay.insertWidget(0, self.assistant_dock.connection)
        manual_lay.insertWidget(1, self.assistant_dock.connection_panel)
        self.ai_assisted = QCheckBox("AI-assisted discovery")
        from .ai_preferences import read, PREFIX

        self.ai_assisted.setChecked(read(QgsSettings())["enabled"])
        self.ai_assisted.setToolTip(
            "Use a configured AI model for research. Standard discovery works without AI."
        )
        self.ai_status = QLabel("AI not configured · standard search")
        self.ai_status.setWordWrap(True)
        ai_row = QHBoxLayout()
        ai_row.addWidget(self.ai_assisted)
        ai_row.addStretch(1)
        manual_lay.insertLayout(0, ai_row)
        manual_lay.insertWidget(1, self.ai_status)
        for check in self.data_checks.values():
            check.toggled.connect(self.assistant_dock.invalidate_plan)
        self.mode.currentIndexChanged.connect(self.assistant_dock.invalidate_plan)
        self.ai_assisted.toggled.connect(self.assistant_dock.controls)
        self.ai_assisted.toggled.connect(lambda on: QgsSettings().setValue(PREFIX + "enabled", on))
        self.import_local = QPushButton("Add local data…")
        self.import_local.clicked.connect(self.add_local_files)
        manual_lay.addWidget(self.import_local)
        saved = QHBoxLayout()
        self.saved_button = QPushButton("Saved evidence…")
        self.saved_button.setToolTip(
            "Open an existing borehole, landscape or investigation transfer in Studio."
        )
        self.saved_button.clicked.connect(self.open_saved_evidence)
        self.files_button = QPushButton("Show saved files")
        self.files_button.clicked.connect(self.show_saved_files)
        saved.addWidget(self.saved_button, 1)
        saved.addWidget(self.files_button, 1)
        manual_lay.addLayout(saved)
        from .investigation_ui import InvestigationPanel

        review = QWidget()
        review_lay = QVBoxLayout(review)
        review_lay.setContentsMargins(0, 0, 0, 0)
        self.investigation = InvestigationPanel(self, review_lay)
        self.investigation.details.show()
        review_lay.addWidget(self.assistant_dock.open_profile)
        self.receive_button = QPushButton("Receive result from Studio…")
        self.receive_button.clicked.connect(self.receive_scientific_result)
        review_lay.addWidget(self.receive_button)
        review_lay.addWidget(self.science_button)
        review_lay.addStretch(1)
        self.review_scroll = scroll_page(review)
        self.tabs.addTab(self.review_scroll, "Review")
        lay.addWidget(self.tabs)
        # One shared, readable activity pane rather than a second workflow dock.
        self.assistant_dock.log.setMinimumHeight(100)
        self.assistant_dock.log.setMaximumHeight(210)
        lay.addWidget(self.assistant_dock.log)
        self.activity_button = QPushButton("Full activity…")
        self.activity_button.clicked.connect(lambda: self.show_full_results(activity=True))
        lay.addWidget(self.activity_button)
        lay.addStretch(1)
        manual_lay.insertWidget(0, self.advanced)
        manual_lay.insertWidget(1, self.advanced_panel)
        self.advanced.hide()
        self.assistant_dock.connection.toggled.connect(self.reveal_ai_settings)
        self.find_route.clicked.connect(lambda: self.select_route(0))
        self.review_route.clicked.connect(lambda: self.select_route(2))
        self.tools_toggle.clicked.connect(lambda: self.select_route(1))
        self.tabs.currentChanged.connect(self.sync_tools)
        self.sync_tools(0)
        self.find_button.clicked.connect(self.find_data)

        self.page_scroll = scroll_page(widget)
        self.page_scroll.viewport().installEventFilter(self.assistant_dock)
        self.reflow_categories(self.page_scroll.viewport().width())
        if not self.embedded:
            self.dock.setWidget(self.page_scroll)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.set_workflow_busy(False)
        self.assistant_dock.controls()
        self.update_appearance()
        return self.page_scroll

    def reflow_categories(self, width):
        if not hasattr(self, "category_layout"):
            return
        columns = 1 if width < 340 else 2
        if getattr(self, "category_columns", None) == columns:
            return
        self.category_columns = columns
        for i, check in enumerate(self.data_checks.values()):
            self.category_layout.removeWidget(check)
            self.category_layout.addWidget(check, i // columns, i % columns)

    def reveal_ai_settings(self, opened):
        if opened:
            self.tabs.setCurrentIndex(1)
            from qgis.PyQt.QtCore import QTimer

            QTimer.singleShot(
                0,
                lambda: (
                    self.manual_scroll.ensureWidgetVisible(self.assistant_dock.connection, 0, 8)
                    if self.assistant_dock.connection.isChecked()
                    else None
                ),
            )

    def update_appearance(self, *_):
        if self.dock:
            self.theme_widget.setStyleSheet(stylesheet())
            text_palette(self.request)
            text_palette(self.assistant_dock.log)

    def add_local_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self.dock,
            "Add local data to QGIS",
            "",
            "Geographical files (*.tif *.tiff *.gpkg *.geojson *.shp)",
        )
        loaded, errors = [], []
        for path in files:
            file = Path(path)
            if not file.is_file():
                continue
            layer = (
                QgsRasterLayer(str(file), file.stem)
                if file.suffix.lower() in (".tif", ".tiff")
                else QgsVectorLayer(str(file), file.stem, "ogr")
            )
            if layer.isValid():
                QgsProject.instance().addMapLayer(layer)
                loaded.append(file.name)
                if not layer.crs().isValid():
                    errors.append(
                        file.name + ": coordinate reference missing; review before modelling."
                    )
            else:
                errors.append(file.name + ": QGIS could not read this file.")
        text = "\n".join(["Added to QGIS: " + ", ".join(loaded)] + errors)
        self.report.setPlainText(text)
        if self.assistant_dock:
            self.assistant_dock.say(text)

    def sync_tools(self, index):
        for route, selected in ((self.find_route, index == 0),
                                (self.review_route, index == 2),
                                (self.tools_toggle, index == 1)):
            route.blockSignals(True)
            route.setChecked(selected)
            route.blockSignals(False)
        self.search_form.setVisible(index == 0)
        self.stage_hint.setText({
            0: "Describe your task. Use the map to define its area; Connector will propose the next step.",
            2: "Review saved evidence, obtain missing profiles or open the investigation in Studio.",
            1: "Optional AI, source, application and local data settings. Standard discovery works without AI.",
        }.get(index, "") + self.intention_hint())
        self.advanced.setVisible(index == 1)
        self.advanced_panel.setVisible(index == 1 and self.advanced.isChecked())
        self.refresh_route_size()

    def refresh_route_size(self):
        # Keep the active controls and shared activity log together on screen.
        # The uncommon settings/tools page can still scroll independently.
        index = self.tabs.currentIndex()
        if index == 0:
            a = self.assistant_dock
            visible_actions = any(not b.isHidden() for b in
                                  (a.research_button, a.save_boreholes, a.send_boreholes,
                                   a.plan_button, a.edit, a.execute, a.cancel))
            self.tabs.setVisible(visible_actions)
            self.tabs.setFixedHeight(min(240, max(48, a.layout().sizeHint().height() + 8)))
        elif index == 2:
            self.tabs.setVisible(True)
            self.tabs.setFixedHeight(min(340, max(150, self.review_scroll.widget().sizeHint().height() + 12)))
        else:
            self.tabs.setVisible(True)
            self.tabs.setFixedHeight(320)

    def select_route(self, index):
        self.tabs.setCurrentIndex(index)
        self.sync_tools(index)

    def intention_hint(self):
        if self.investigation is None:
            return ""
        from .intention_progress import summary
        text = summary(self.investigation.data)
        return "\n" + text if text else ""

    def refresh_intention(self):
        if not hasattr(self, "saved_intention") or self.investigation is None:
            return
        from .intention_progress import steps
        value = self.investigation.data.intention
        self.saved_intention.setVisible(value is not None)
        if value is not None:
            count = len(steps(value["request"], value["manualRoles"]))
            self.saved_intention.setText(f"Saved request · step {value['active'] + 1} of {count}…")
        self.sync_tools(self.tabs.currentIndex())

    def resume_intention(self):
        from .intention_progress_ui import resume
        self.investigation.run(lambda: resume(self))

    def show_evidence_review(self):
        self.tabs.setCurrentIndex(2)

    def ask_scientific_question(self):
        text, ok = QInputDialog.getMultiLineText(self.dock, "Scientific calculations",
                                                "What would you like to calculate or investigate?")
        if ok and text.strip():
            self.request.setPlainText(text)
            self.scientific_question()

    def scientific_question(self):
        from .scientific_ui import ask
        try:
            ask(self.assistant_dock)
        except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
            self.assistant_dock.say(str(exc))

    def selected_roles(self):
        return {role for role, check in self.data_checks.items() if check.isChecked()}

    def basic_review(self):
        from . import basic_review as basic
        dock = self.assistant_dock
        self.tabs.setCurrentIndex(0)
        prompt = self.request.text().strip()
        case = self.investigation.data
        dock.topic_context = None
        try:
            if basic.guarded(prompt):
                dock.say("Please restate one positive scientific question. No action was taken.")
                return
            plan = basic.review(prompt)
            dock.say(basic.describe(plan, case))
            if prompt and (plan["primary"] == "clarify" or plan["secondary"] != "-"):
                dock.topic_context = (case.id, prompt)
                dock.say("For a second opinion, choose Ask AI. Only your question would be shared.")
            elif plan["primary"] != "clarify":
                dock.topic_context = (case.id, prompt)
                dock.say("Basic recognised this question locally. Continue when ready.")
        except (ValueError, OSError) as exc:
            dock.say(str(exc))

    def update_request_action(self):
        from .intention_progress import steps
        from .guided_intelligence import inspection_steps
        if inspection_steps(self.request.text()):
            self.find_button.setText("Inspect existing layers and project")
            return
        try:
            kind = steps(self.request.text())[0]["kind"]
        except ValueError:
            kind = "clarify"
        self.find_button.setText({
            "geophysical-method": "Choose measurement type…",
            "radar": "Review GPR workflow…",
            "seismic-processing": "Review seismic processing…",
            "paraview": "Choose a 3D model…",
            "table": "Review interval table…",
            "interval-export": "Export reviewed intervals…",
            "folder": "Choose project folder…",
            "science": "Prepare scientific workflow",
            "geothermal-investigation": "Explore site for a heat pump…",
            "acquire": "Find data",
            "review": "Review evidence",
            "settings": "Open settings",
        }.get(kind, "Continue"))

    def find_data(self):
        from . import intention_progress as progress
        prompt = self.request.text().strip()
        from .guided_intelligence import inspection_steps
        if inspection_steps(prompt):
            # Do not create a persistent workflow checkpoint for a read-only request.
            self.tabs.setCurrentIndex(0)
            self.assistant_dock.plan()
            return
        from .basic_review import guarded
        if prompt and guarded(prompt):
            self.assistant_dock.say("Please restate one positive scientific question. No action was taken.")
            return
        manual = self.selected_roles() if not prompt and self.choose_types.isChecked() else set()
        try:
            step = progress.begin(self.investigation.data, prompt, manual)
            self.investigation.checkpoint()
        except (ValueError, OSError) as exc:
            self.assistant_dock.say(str(exc))
            return
        if prompt != step["text"]:
            self.request.setPlainText(step["text"])
        prompt = step["text"]
        kind, roles = step["kind"], set(step["roles"])
        self.tabs.setCurrentIndex(0)
        if kind == "geothermal-investigation":
            from .orchestration_ui import start
            return self.investigation.run(lambda: start(self.investigation, prompt))
        if kind == "geophysical-method":
            method, ok = QInputDialog.getItem(self.dock, "Geophysical evidence", "Which measurements are available?",
                                              ["GPR field profile", "Seismic processing receipt"], 0, False)
            if not ok:
                return
            kind = "radar" if method == "GPR field profile" else "seismic-processing"
        if kind == "radar":
            from .radar_ui import workflow
            return self.investigation.run(lambda: workflow(self))
        if kind == "seismic-processing":
            from .seismic_receipt import workflow
            return self.investigation.run(lambda: workflow(self))
        if kind == "paraview":
            self.assistant_dock.say("In 3D Models, select a prepared model and choose Open in ParaView.")
            if hasattr(self.dock, "open_models"):
                self.dock.open_models()
            return
        if kind in ("table", "interval-export"):
            from . import table_review_ui
            operation = table_review_ui.review if kind == "table" else table_review_ui.export
            return self.investigation.run(lambda: operation(self))
        if kind == "folder":
            from .folder_discovery import describe, scan
            folder = QFileDialog.getExistingDirectory(
                self.dock, "Inspect file names and table headers in this folder and its subfolders")
            if folder:
                self.assistant_dock.start_job(
                    "Find local scientific resources", lambda cancel: scan(folder, cancel),
                    lambda result: self.assistant_dock.say(describe(result)))
            return
        if kind == "science":
            self.scientific_question()
            return
        if kind == "review":
            from .guided_model import is_model_goal
            if is_model_goal(prompt):
                return self.investigation.run(lambda: self.investigation.start_model(prompt))
            self.show_evidence_review()
            self.assistant_dock.say("Review existing evidence before modelling. If observations are missing, return to Find data.")
            return
        if kind == "settings":
            self.select_route(1)
            return
        if kind == "clarify":
            self.basic_review()
            # Never silently interpret an unsupported or negated intention as acquisition.
            self.assistant_dock.say("Choose a supported next step. No data has been requested.")
            choices = ["Find data (choose types)", "Review existing investigation",
                       "Scientific calculations", "Settings", "Cancel"]
            choice, ok = QInputDialog.getItem(self.dock, "What would you like to do?",
                                             "Choose the next step", choices, 4, False)
            if not ok or choice == "Cancel":
                return
            if choice == choices[0]:
                self.request.clear()
                self.choose_types.setChecked(True)
                self.assistant_dock.say("Select the evidence you need, then Continue.")
            elif choice == choices[1]:
                self.show_evidence_review()
            elif choice == choices[2]:
                self.scientific_question()
            elif choice == choices[3]:
                self.select_route(1)
            return
        if kind == "choose-data":
            if not self.choose_types.isChecked():
                self.choose_types.setChecked(True)
                self.assistant_dock.say("Choose the evidence types, then Continue.")
                return
            roles = self.selected_roles()
        else:
            # Explicit intent determines selected types, not stale/default hidden checkboxes.
            for key, check in getattr(self, "data_checks", {}).items():
                check.setChecked(key in roles)
        self.assistant_dock.submit_request(roles)

    def set_workflow_busy(self, busy):
        if not hasattr(self, "tabs"):
            return
        for control in (
            self.mode,
            self.extent,
            self.spacing,
            self.buffer,
            self.source,
            self.advanced,
        ):
            control.setEnabled(not busy)
        # Do not allow manual commands to compete with an approved assistant workflow.
        if self.tabs.count() > 1:
            self.tabs.setTabEnabled(1, not busy)
            if self.tabs.count() > 2:
                self.tabs.setTabEnabled(2, not busy)
                self.find_route.setEnabled(not busy)
                self.review_route.setEnabled(not busy)
                if self.investigation:
                    self.investigation.details.setEnabled(not busy)
                    self.investigation.studio_button.setEnabled(not busy)
            self.choose_types.setEnabled(not busy)
            self.find_button.setEnabled(not busy)
            self.basic_button.setEnabled(not busy)
            self.saved_intention.setEnabled(not busy)
            self.receive_button.setEnabled(not busy)
            self.science_button.setEnabled(not busy)
            self.tools_toggle.setEnabled(not busy)
            self.import_local.setEnabled(not busy)
            self.saved_button.setEnabled(not busy)
            for check in self.data_checks.values():
                check.setEnabled(not busy)
            self.ai_assisted.setEnabled(not busy)

    def area(self):
        canvas = self.iface.mapCanvas()
        wgs = QgsCoordinateReferenceSystem("EPSG:4326")
        mode = self.mode.currentIndex()
        layer = self.iface.activeLayer()
        if mode in (2, 3) and layer is None:
            raise ValueError("Select an active layer.")
        if mode == 2:
            if (
                not hasattr(layer, "geometryType")
                or layer.geometryType() != QgsWkbTypes.GeometryType.PolygonGeometry
                or not 1 <= layer.selectedFeatureCount() <= 2000
            ):
                raise ValueError("Select between one and 2,000 polygon features.")
            g = QgsGeometry.unaryUnion([f.geometry() for f in layer.selectedFeatures()])
            src = layer.crs()
        else:
            if mode == 0:
                rect, src = self.extent.outputExtent(), self.extent.outputCrs()
            elif mode == 1:
                rect, src = canvas.extent(), canvas.mapSettings().destinationCrs()
            else:
                rect, src = layer.extent(), layer.crs()
            if rect.isEmpty():
                raise ValueError("Choose an extent first.")
            g = QgsGeometry.fromRect(rect)
        if not src.isValid() or g.isEmpty() or not g.isGeosValid():
            raise ValueError("Choose a valid area and coordinate reference system.")
        project = QgsProject.instance()
        if self.buffer.value():
            wgs_bounds = QgsCoordinateTransform(src, wgs, project).transformBoundingBox(
                g.boundingBox()
            )
            lon, lat = wgs_bounds.center().x(), wgs_bounds.center().y()
            if wgs_bounds.width() > 12:
                raise ValueError("For a metric buffer, choose a smaller local area.")
            zone = max(1, min(60, int((lon + 180) // 6) + 1))
            epsg = (
                3413
                if lat >= 84
                else 3031 if lat < -80 else ((32600 if lat >= 0 else 32700) + zone)
            )
            target = QgsCoordinateReferenceSystem(f"EPSG:{epsg}")
            g.transform(QgsCoordinateTransform(src, target, project))
            g = g.buffer(self.buffer.value(), 16)
            src = target
        if g.isEmpty() or not g.isGeosValid():
            raise ValueError("Invalid area geometry.")
        bounds = QgsCoordinateTransform(src, wgs, project).transformBoundingBox(g.boundingBox())
        return g, src, discover(box(bounds))

    def refresh_sources(self, sources):
        previous = self.source.currentData()
        self.source.clear()
        self.source.addItem("Automatic (recommended)", "auto")
        for key, records in source_groups(sources).items():
            _, adapter = acquisition_adapter(sources, key)
            suffix = "" if adapter else " — manual download"
            self.source.addItem(records[0]["providerName"] + suffix, key)
        index = self.source.findData(previous)
        if index >= 0:
            self.source.setCurrentIndex(index)
        return previous

    def discover(self):
        try:
            geom, crs, sources = self.area()
            self.refresh_sources(sources)
            all_sources = sources
            request = " ".join(self.selected_roles())
            if request:
                dem = any(
                    word in request
                    for word in ("terrain", "elevation", "dtm", "dem", "topograph", "landscape")
                )
                photo = any(
                    word in request for word in ("imagery", "photo", "image", "aerial", "landscape")
                )
                if not (dem or photo):
                    raise ValueError("Select terrain or aerial imagery first.")
                sources = [
                    s
                    for s in sources
                    if (dem and s["role"] == "DTM") or (photo and s["role"] == "imagery")
                ]
            lines = [s["name"] + " · " + s["reason"] + "\n" + s["source"] for s in sources]
            for key, records in source_groups(sources).items():
                _, adapter = acquisition_adapter(all_sources, key)
                if adapter:
                    try:
                        native = QgsGeometry(geom)
                        native.transform(
                            QgsCoordinateTransform(
                                crs,
                                QgsCoordinateReferenceSystem(adapter.crs),
                                QgsProject.instance(),
                            )
                        )
                        count = len(adapter.plan(box(native.boundingBox())))
                        lines.append(
                            f"{records[0]['providerName']}: {count} tile pair(s). "
                            "Review acquisition before downloading."
                        )
                    except ValueError as exc:
                        lines.append(str(exc))
                else:
                    lines.append(
                        records[0]["providerName"] + ": download manually; prepare local layers."
                    )
            self.report.setPlainText(
                "\n\n".join(lines) or "No regional catalogue match. Prepare local layers."
            )
        except Exception as exc:
            self.report.setPlainText(str(exc))

    def download_area(self, open_studio=False, *, assistant_review=False):
        if self.task or (
            not assistant_review and self.assistant_dock and self.assistant_dock.running
        ):
            return
        try:
            geom, crs, sources = self.area()
            selected = self.source.currentData()
            self.refresh_sources(sources)
            if selected != "auto" and self.source.findData(selected) < 0:
                raise ValueError("Selected source no longer matches this area. Review the sources.")
            provider, adapter = acquisition_adapter(sources, selected)
            if adapter is None:
                records = source_groups(sources).get(
                    selected, sources if selected == "auto" else []
                )
                lines = [
                    "No automatic acquisition adapter for this area/source.",
                    "Use Prepare from local layers with compatible GeoTIFFs.",
                ]
                lines.extend(record["name"] + " — " + record["source"] for record in records)
                self.report.setPlainText("\n\n".join(lines))
                return
            target = QgsCoordinateReferenceSystem(adapter.crs)
            geom.transform(QgsCoordinateTransform(crs, target, QgsProject.instance()))
            bounds = box(geom.boundingBox())
            _, w, h = grid(bounds, self.spacing.value())
            message = adapter.review(bounds, w, h)
            if (
                QMessageBox.question(
                    self.dock,
                    "Review acquisition",
                    message,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
            destination = str(self.new_transfer_folder("Landscape") / "landscape")
            if not destination:
                return
            if Path(destination).exists():
                raise ValueError("Choose an unused directory name.")
            with tempfile.TemporaryDirectory() as tmp:
                mask = Path(mask_file(geom, target, tmp)).read_text()
            request = self.request.text().casefold()
            self.open_after = open_studio or (
                not assistant_review and "open" in request and "studio" in request
            )
            self.acquisition_investigation_id = (
                self.investigation.data.id if self.investigation else None
            )
            self.task = LandscapeTask(
                destination, bounds, self.spacing.value(), mask, provider, adapter, self.finished
            )
            self.download.setEnabled(False)
            self.report.setPlainText("Preparing terrain. Cancel from the QGIS task manager.")
            QgsApplication.taskManager().addTask(self.task)
        except Exception as exc:
            self.report.setPlainText(str(exc))

    def finished(self, ok, folder, error):
        self.task = None
        self.download.setEnabled(True)
        self.package = folder if ok else self.package
        self.report.setPlainText(f"Ready. {folder}" if ok else error or "Cancelled.")

        if (
            ok
            and self.investigation
            and self.investigation.data.id != self.acquisition_investigation_id
        ):
            self.report.setPlainText(
                f"Investigation changed. Prepared evidence retained in {folder}."
            )
            return
        if self.assistant_dock:
            self.assistant_dock.acquired(ok, folder, error)
        if ok and not self.open_after and self.investigation:
            self.investigation.run(
                lambda: self.investigation.capture(handoff.prepare(folder, False))
            )
        if ok and self.open_after:
            self.studio(folder=folder)

    def pick(self):
        return QFileDialog.getExistingDirectory(
            self.dock, "Select a GroundSurf transfer folder", self.package or ""
        )

    def preview(self):
        root = self.pick()
        if root:
            try:
                path = Path(tempfile.mkdtemp(dir=self.preview_tmp.name)) / "terrain.html"
                write_view(root, path)
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            except Exception as exc:
                self.report.setPlainText(str(exc))

    def studio(self, checked=False, folder=None):
        try:
            folder = folder or self.pick()
            if not folder:
                return
            validate(folder)
            return self.open_studio_folder(folder)
        except Exception as exc:
            self.report.setPlainText(str(exc))

    def receive_scientific_result(self):
        from .return_ui import receive

        try:
            return receive(self)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError) as exc:
            self.assistant_dock.say("Scientific return: " + str(exc))
            return False

    def transfer_root(self):
        documents = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        root = Path(documents or Path.home()) / "GroundSurf Transfers"
        root.mkdir(parents=True, exist_ok=True)
        return root

    def new_transfer_folder(self, kind):
        return Path(tempfile.mkdtemp(prefix=kind + "-", dir=self.transfer_root()))

    def show_saved_files(self):
        root = self.transfer_root()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(root))):
            self.assistant_dock.say("Saved evidence is in: " + str(root))

    def open_saved_evidence(self):
        folder = QFileDialog.getExistingDirectory(
            self.dock, "Open saved GroundSurf evidence in Studio", str(self.transfer_root())
        )
        if not folder:
            return
        try:
            return self.reopen_transfer(Path(folder))
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self.assistant_dock.say(str(exc))
            QMessageBox.warning(self.dock, "Saved evidence", str(exc))

    def reopen_transfer(self, folder):
        folder = Path(folder)
        if (folder / "Investigation.gstransfer").is_file():
            return self.open_mixed_investigation(folder)
        if (folder / "research.json").is_file():
            return self.open_studio_folder(folder)
        if (folder / "manifest.json").is_file():
            return self.studio(folder=str(folder))
        if (folder / "landscape" / "manifest.json").is_file():
            return self.studio(folder=str(folder / "landscape"))
        if (folder / "borehole-intervals.csv").is_file():
            return self.open_studio_folder(folder, boreholes=True, intervals=True)
        if (folder / "boreholes.geojson").is_file():
            path = folder / "boreholes.geojson"
            if path.is_symlink() or path.stat().st_size > 8 * 1024**2:
                raise ValueError("Invalid or oversized borehole transfer.")
            data = json.loads(path.read_text(encoding="utf8"))
            from .assistant_dock import BERLIN

            regional = data.get("groundsurf", {}).get("source") == BERLIN
            return self.open_studio_folder(folder, boreholes=True, profile_evidence=regional)
        raise ValueError(
            "Select an individual saved investigation, borehole or landscape folder. "
            "A standalone terrain GeoTIFF needs compatible imagery to prepare a landscape."
        )

    def show_full_results(self, checked=False, *, activity=False):
        dialog = QDialog(self.dock)
        dialog.setWindowTitle("GroundSurf · complete results")
        layout = QVBoxLayout(dialog)
        results = QTextEdit()
        results.setReadOnly(True)
        wrap_results(results)
        source = self.report if self.tabs.currentIndex() == 1 and not activity else self.assistant_dock.log
        results.setPlainText(source.toPlainText())
        layout.addWidget(results)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        screen = self.dock.screen().availableGeometry()
        dialog.resize(min(850, screen.width() - 40), min(620, screen.height() - 60))
        dialog.exec()

    def studio_suggestion(self):
        downloads = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation
        )
        if not downloads:
            return str(Path.home())
        root = Path(downloads)
        matches = []
        for path in root.glob("GroundSurf-Studio-*-Preview-*/GroundSurf-Studio-Connect.html"):
            try:
                if path.is_file() and not path.is_symlink():
                    matches.append((path.stat().st_mtime, str(path)))
            except OSError:
                continue
        return max(matches)[1] if matches else downloads

    def check_setup(self):
        lines = ["QGIS · ready", "GDAL / Processing · available"]
        for name, executable in (
            ("ParaView", "paraview"),
            ("Desktop Studio", "groundsurf-studio"),
            ("Ollama", "ollama"),
        ):
            lines.append(
                name + (" · executable found" if which(executable) else " · not found on PATH")
            )
        app = QgsSettings().value("GroundSurfConnect/studio", "", type=str)
        lines.append("Preferred portable Studio · " + (app or "automatic discovery"))
        lines.append(
            "AI is optional. Open AI setup to check model readiness. No software was installed."
        )
        self.report.setPlainText("\n".join(lines))

    def open_mixed_investigation(self, folder):
        # Mixed archives require the new receiver; never fall back to generation 5.
        downloads = Path(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        )
        settings = QgsSettings()
        html = handoff.mixed_portable(
            [
                settings.value("GroundSurfConnect/studio", "", type=str),
                downloads / "GroundSurf-Connector-0.9.1-Preview-5" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.9" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.8" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.7" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.6" / handoff.RECEIVER,
            ]
        )
        archive = Path(folder) / "Investigation.gstransfer"
        from .mixed_investigation import verified_payload

        payload = verified_payload(archive)
        if self.investigation:
            self.investigation.capture(payload)
            return self.investigation.studio()
        if html is None:
            self.assistant_dock.say(f"Open the 0.8.6 receiver and Reopen evidence: {archive}")
            return False
        return self.launch_browser(payload, html)

    def open_studio_folder(self, folder, boreholes=False, profile_evidence=False, intervals=False):
        settings = QgsSettings()
        mode = settings.value("GroundSurfConnect/studioMode", 0, type=int)
        exe = handoff.desktop() if mode != 1 else None
        if (
            mode == 2
            and not exe
            and QMessageBox.question(
                self.dock,
                "Desktop Studio unavailable",
                "Open this evidence in browser Studio instead?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return False
        payload = handoff.prepare(folder, boreholes, intervals)
        if self.investigation:
            self.investigation.capture(payload)
            return self.investigation.studio()
        if exe:
            path = handoff.launch_file(self.preview_tmp.name, payload)
            program, arguments = handoff.desktop_launch_arguments(exe, path, self.preview_tmp.name)
            # Qt starts the verified program directly with separate arguments, never a shell.
            started, _pid = QProcess.startDetached(program, arguments, str(Path(program).parent))
            if not started:
                raise ValueError(
                    "Desktop Studio could not start. Your evidence remains saved; "
                    "choose browser Studio or retry."
                )
            message = "Opening evidence in a new desktop Studio session."
        else:
            downloads = Path(
                QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
            )
            candidates = [
                settings.value("GroundSurfConnect/studio", "", type=str),
                downloads / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.9.1-Preview-5" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.9" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.8" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.7" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.6" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.5" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.4" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.3" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.2" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.8.1" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.7.0" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.6.3" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.6.2" / handoff.RECEIVER,
                downloads / "GroundSurf-Connector-0.6.1" / handoff.RECEIVER,
                Path.home() / ".groundsurf" / "browser" / handoff.RECEIVER,
            ]
            html = handoff.portable(candidates)
            if html is None:

                def received(job, html):
                    self.browser_jobs.remove(job)
                    if job.isCanceled():
                        return
                    if html is None:
                        msg = (
                            "The public browser trial does not supply this compatible receiver. "
                            "Extract the separate 0.8.5 preview kit in Downloads. Your original transfer is at "
                            + str(folder)
                        )
                        self.assistant_dock.say(msg)
                        self.report.setPlainText(msg)
                        return
                    self.launch_browser(payload, html)

                job = BrowserDownload(received)
                self.browser_jobs.append(job)
                QgsApplication.taskManager().addTask(job)
                self.assistant_dock.say(
                    "Retrieving browser Studio from studio.groundsurf.net. Evidence stays local."
                )
                return True
            return self.launch_browser(payload, html)
        self.report.setPlainText(message)
        self.assistant_dock.say(message)
        return True

    def desktop_download(self):
        import platform
        from urllib.request import build_opener
        from .catalogue import NoRedirect

        def lookup(task):
            with build_opener(NoRedirect()).open(
                "https://studio.groundsurf.net/", timeout=8
            ) as reply:
                return handoff.installer_link(
                    reply.read(512000).decode("utf-8"), platform.system(), platform.machine()
                )

        def finished(error, link=None):
            if link:
                QDesktopServices.openUrl(QUrl(link))
            else:
                QMessageBox.information(
                    None,
                    "Desktop Studio",
                    "A verified installer for this system is unavailable. Continue in browser Studio.",
                )

        QgsApplication.taskManager().addTask(
            QgsTask.fromFunction("Find official Studio installer", lookup, on_finished=finished)
        )

    def launch_browser(self, payload, html):
        try:
            path = handoff.launch_file(str(self.transfer_root()), payload, html)
            url = QUrl.fromLocalFile(str(path))
            url.setFragment("connect")
            if not QDesktopServices.openUrl(url):
                raise ValueError(
                    "Browser launch failed. The prepared evidence is available for conventional import."
                )
            msg = (
                "You're using the browser edition of GroundSurf Studio. Install the desktop edition "
                "for advanced local workflows and larger projects."
            )
            self.report.setPlainText(msg)
            self.assistant_dock.say(msg)
            return True
        except Exception as exc:
            self.assistant_dock.say(str(exc))
            return False

    def choose_studio(self):
        settings = QgsSettings()
        app = QFileDialog.getOpenFileName(
            self.dock,
            "Choose GroundSurf Studio (offline HTML)",
            settings.value("GroundSurfConnect/studio", "") or self.studio_suggestion(),
            "Studio application (*.html)",
        )[0]
        if app:
            # Reconfirm the selected application on next launch.
            settings.setValue("GroundSurfConnect/studio", app)
            settings.remove("GroundSurfConnect/studioHash")
            settings.remove("GroundSurfConnect/studioProfileHash")

    def assistant(self):
        self.show()
        self.tabs.setCurrentIndex(0)
