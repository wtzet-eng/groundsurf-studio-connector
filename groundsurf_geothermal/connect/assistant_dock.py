"""Dockable workflow planner. All QGIS interaction stays on the GUI thread."""

import json
from pathlib import Path

import processing
from qgis.core import (
    QgsApplication,
    QgsFeature,
    QgsGeometry,
    QgsProject,
    QgsTask,
    QgsVectorLayer,
    QgsSettings,
)
from qgis.PyQt.QtCore import Qt, QTimer, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QTextCursor
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .account import Accounts, PERSONAL_BUILD
from .context import snapshot
from .inference import API, local_plan, message, request, cloud_plan
from .cloud_providers import CLOUD_PROVIDERS, SessionKeys, destination as cloud_destination
from .ollama_setup import installed_models, pull_recommended
from .local_server import existing_servers
from .package import validate
from .evidence_discovery import (
    BGR_TERMS,
    TERRAIN,
    classify,
    portals,
    query_bgr,
    supports_bgr,
)
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY
from .raster import open_tif
from .berlin_profiles import (
    BERLIN,
    TERMS as BERLIN_TERMS,
    query_berlin,
    save_document,
    supports_berlin,
    profile_url,
)
from . import jupiter, sgu_profiles
from .bro_profiles import BRO, supports_bro, query_bro, write_profiles
from .workflow import TOOLS, check_plan, default_steps, describe_steps
from .guided_intelligence import PROVIDER_PRESENTATION, inspection_steps, enforce_inspection


class Job(QgsTask):
    def __init__(self, name, run, done):
        super().__init__(name, QgsTask.Flag.CanCancel)
        self.work, self.done = run, done
        self.value, self.error = None, ""

    def run(self):
        try:
            self.value = self.work(self.isCanceled)
            return not self.isCanceled()
        except (KeyError, IndexError, TypeError):
            self.error = "The service returned an unexpected response. No workflow was accepted."
        except Exception as exc:
            self.error = str(exc)
        return False

    def finished(self, ok):
        if self.done:
            self.done(
                ok and not self.isCanceled(),
                self.value,
                "Cancelled." if self.isCanceled() else self.error or "Cancelled.",
            )


class AssistantDock(QWidget):
    def __init__(self, connect):
        super().__init__(connect.dock)
        self.setObjectName("GroundSurfAssistant")
        self.connect = connect
        self.job = self.waiting = None
        self.ai_focus = None
        self.ai_request_key = None
        self.ai_search_failed = False
        self.ai_restoring = True
        self.running = self.closed = False
        self.steps, self.history, self.results = [], [], []
        self.key = self.folder = None
        self.accounts = Accounts(
            Path(QgsApplication.qgisSettingsDirPath()) / "groundsurf-assistant"
        )
        widget = self
        widget.setObjectName("GroundSurfAssistant")
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.provider = QComboBox()
        self.provider.addItems([name for name, _ in PROVIDER_PRESENTATION])
        for idx, (_, description) in enumerate(PROVIDER_PRESENTATION):
            self.provider.setItemData(idx, description, Qt.ItemDataRole.ToolTipRole)
        self.topic_context = None
        self.connection = QPushButton("AI settings · Basic")
        self.connection.setCheckable(True)
        self.connection_panel = QWidget()
        connection_layout = QVBoxLayout(self.connection_panel)
        connection_layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        self.other_ai = QPushButton("Advanced scientific settings")
        self.other_ai.setCheckable(True)
        self.provider_panel = QWidget()
        provider_layout = QVBoxLayout(self.provider_panel)
        provider_layout.setContentsMargins(0, 0, 0, 0)
        form.addRow("Connect your AI", self.provider)
        connection_layout.addLayout(form)
        self.connection_recommendation = QLabel(
            "Basic works offline. Local AI · Qwen3 4B recommended. "
            "Cloud AI · use your own API key. ChatGPT sign-in · verification pending."
        )
        self.connection_recommendation.setWordWrap(True)
        connection_layout.addWidget(self.connection_recommendation)
        self.openrouter_notice = QLabel("OpenRouter account connection · planned, not available in this build.")
        self.openrouter_notice.setWordWrap(True)
        connection_layout.addWidget(self.openrouter_notice)
        self.provider_panel.hide()
        self.other_ai.toggled.connect(self.provider_panel.setVisible)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        connection_layout.addWidget(self.hint)
        self.configure = QPushButton("Connection settings…")
        self.configure.clicked.connect(self.settings)
        connection_layout.addWidget(self.configure)
        self.ollama_panel = QWidget()
        ollama_layout = QVBoxLayout(self.ollama_panel)
        ollama_layout.setContentsMargins(0, 0, 0, 0)
        self.ollama_status = QLabel("Detecting local AI…")
        self.ollama_status.setWordWrap(True)
        ollama_layout.addWidget(self.ollama_status)
        self.ollama_models = QComboBox()
        self.ollama_models.currentTextChanged.connect(self.choose_ollama)
        ollama_layout.addWidget(self.ollama_models)
        self.ollama_detect = QPushButton("Check again")
        self.ollama_detect.clicked.connect(self.detect_ollama)
        ollama_layout.addWidget(self.ollama_detect)
        self.ollama_install = QPushButton("Set up local AI…")
        self.ollama_install.clicked.connect(self.launch_ollama_setup)
        ollama_layout.addWidget(self.ollama_install)
        local_guide = QPushButton("Local-only setup guide…")
        local_guide.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://docs.ollama.com/faq"))
        )
        ollama_layout.addWidget(local_guide)
        self.ollama_pull = QPushButton("Download free AI model (2.5 GB)")
        self.ollama_pull.clicked.connect(self.download_ollama)
        ollama_layout.addWidget(self.ollama_pull)
        self.ollama_local = QCheckBox("Local-only setup completed")
        self.ollama_local.toggled.connect(self.invalidate_ai_plan)
        self.ollama_local.toggled.connect(self.local_setup_confirmed)
        ollama_layout.addWidget(self.ollama_local)
        connection_layout.addWidget(self.ollama_panel)
        self.ollama_pull.hide()
        self.ollama_models.hide()
        self.account_row = QWidget()
        ar = QVBoxLayout(self.account_row)
        ar.setContentsMargins(0, 0, 0, 0)
        self.account = QComboBox()
        ar.addWidget(self.account)
        self.login = QPushButton("Continue with ChatGPT")
        self.login.clicked.connect(self.sign_in)
        ar.addWidget(self.login)
        self.logout = QPushButton("Sign out")
        self.logout.clicked.connect(self.sign_out)
        ar.addWidget(self.logout)
        usage = QPushButton("Manage usage in ChatGPT…")
        usage.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://chatgpt.com/settings/usage"))
        )
        ar.addWidget(usage)
        connection_layout.addWidget(self.account_row)
        self.share = QCheckBox("Include project summary")
        provider_layout.addWidget(self.share)
        self.connection_panel.hide()
        self.connection.toggled.connect(self.connection_panel.setVisible)
        self.connection.toggled.connect(self.open_ai_settings)
        self.connection.toggled.connect(lambda _: self.controls())
        self.setup_poll = QTimer(self)
        self.setup_poll.setInterval(6000)
        self.setup_poll.timeout.connect(self.poll_setup)
        self.setup_checks = 0
        self.mode_notice = QLabel("Manual workflow · no AI or account required.")
        self.mode_notice.setWordWrap(True)
        connection_layout.addWidget(self.mode_notice)
        self.existing_ai = QPushButton("Use AI already running on this computer…")
        self.existing_ai.clicked.connect(self.connect_existing_ai)
        connection_layout.addWidget(self.existing_ai)
        self.quick_ai = QPushButton("Use free local AI")
        self.quick_ai.clicked.connect(self.quick_local_ai)
        connection_layout.addWidget(self.quick_ai)
        self.manual_return = QPushButton("Continue without AI")
        self.manual_return.clicked.connect(self.disable_ai)
        connection_layout.addWidget(self.manual_return)
        area = QPushButton("Inspect area and sources")
        area.clicked.connect(self.context_review)
        provider_layout.addWidget(area)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(180)
        from .appearance import wrap_results

        wrap_results(self.log)
        full_results = QPushButton("View full results…")
        full_results.clicked.connect(self.connect.show_full_results)
        # Full activity is exposed once by the outer guided workspace.
        full_results.hide()
        self.log.setPlaceholderText("Available data and results will appear here.")
        layout.addWidget(self.log, 1)
        self.research_button = QPushButton("Find additional sources…")
        self.research_button.clicked.connect(self.guided_more)
        self.research_button.hide()
        layout.addWidget(self.research_button)
        advanced_research = QPushButton("Scientific sources and saved connections…")
        advanced_research.clicked.connect(self.research_resources)
        provider_layout.addWidget(advanced_research)
        self.research_button.setToolTip(
            "Search public catalogues with or without AI; reuse reviewed resources."
        )
        self.prompt = connect.request
        self.boreholes = None
        self.borehole_key = None
        self.save_boreholes = QPushButton("Save boreholes to map")
        self.save_boreholes.clicked.connect(self.export_boreholes)
        layout.addWidget(self.save_boreholes)
        self.save_boreholes.hide()
        self.send_boreholes = QPushButton("Save and open in Studio")
        self.send_boreholes.clicked.connect(self.transfer_boreholes)
        layout.addWidget(self.send_boreholes)
        self.send_boreholes.hide()
        self.open_profile = QPushButton("View original borehole profile…")
        self.open_profile.clicked.connect(self.view_profile)
        layout.addWidget(self.open_profile)
        self.open_profile.hide()
        self.landscape_ready = False
        self.plan_button = QPushButton("Prepare landscape for Studio")
        self.plan_button.clicked.connect(lambda: self.plan(force_manual=True))
        layout.addWidget(self.plan_button)
        row = QHBoxLayout()
        self.edit = QPushButton("Edit steps…")
        self.edit.clicked.connect(self.edit_plan)
        self.execute = QPushButton("Approve and prepare")
        self.execute.clicked.connect(self.execute_plan)
        self.cancel = QPushButton("Stop")
        self.cancel.clicked.connect(self.stop)
        for b in (self.edit, self.execute, self.cancel):
            row.addWidget(b)
        layout.addLayout(row)
        layout.addWidget(self.connection)
        layout.addWidget(self.connection_panel)
        self.ai_plan = QPushButton("Ask AI")
        self.ai_plan.setToolTip("Ask the assistant to propose a reviewed scientific workflow.")
        self.ai_plan.clicked.connect(self.ask_ai)

        connection_layout.addWidget(self.other_ai)
        connection_layout.addWidget(self.provider_panel)
        self.models = {name: "" for name in ("Ollama", "llama.cpp", *CLOUD_PROVIDERS, "ChatGPT")}
        self.ports = {"Ollama": 11434, "llama.cpp": 8080}
        self._session_keys = SessionKeys()
        from .ai_preferences import read

        prefs = read(QgsSettings())
        self.models.update(prefs["models"])
        self.ports["llama.cpp"] = prefs["port"]
        self.ollama_local.blockSignals(True)
        self.ollama_local.setChecked(prefs["local_only"])
        self.ollama_local.blockSignals(False)
        self.provider.setCurrentText(prefs["provider"])
        self.provider.currentTextChanged.connect(self.changed)
        self.prompt.textChanged.connect(self.invalidate_plan)
        self.share.toggled.connect(self.invalidate_ai_plan)
        self.account.currentIndexChanged.connect(self.account_changed)
        self.changed()
        self.ai_restoring = False
        self.project = QgsProject.instance()
        self.project.cleared.connect(self.clear_project)

    def eventFilter(self, obj, event):
        from qgis.PyQt.QtCore import QEvent

        if event.type() == QEvent.Type.Resize and hasattr(self.connect, "page_scroll"):
            if obj is self.connect.page_scroll.viewport():
                self.connect.reflow_categories(event.size().width())
        return super().eventFilter(obj, event)

    def say(self, text):
        # insertPlainText prevents markup in provider or dataset text becoming actionable.
        cursor = self.log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(("\n\n" if self.log.toPlainText() else "") + str(text))
        self.log.setTextCursor(cursor)
        self.log.ensureCursorVisible()

    def clear_project(self):
        self.stop()
        self.ai_focus = None
        self.ai_request_key = None
        self.log.clear()
        self.history.clear()
        self.results.clear()
        self.steps.clear()
        self.prompt.clear()
        self.folder = self.key = None
        self.landscape_ready = False
        self.boreholes = None
        self.save_boreholes.hide()
        self.send_boreholes.hide()
        self.open_profile.hide()
        self.controls()

    @property
    def api_key(self):
        return self._session_keys.get(self.provider.currentText())

    @api_key.setter
    def api_key(self, value):
        self._session_keys.set(self.provider.currentText(), value)

    def ai_ready(self):
        from .ai_preferences import ready

        return ready(
            self.provider.currentText(),
            self.models,
            self.ports,
            self.ollama_local.isChecked(),
            self.api_key,
        )

    def remember_ai(self):
        if self.ai_restoring:
            return
        from .ai_preferences import save

        save(
            QgsSettings(),
            self.provider.currentText(),
            self.models,
            self.ports["llama.cpp"],
            self.ollama_local.isChecked(),
        )

    def controls(self, *_):
        busy = self.running or self.job is not None or self.waiting is not None
        for w in (self.provider, self.configure, self.account_row, self.prompt, self.share):
            w.setEnabled(not busy)
        kind = self.provider.currentText()
        ready = (bool(PERSONAL_BUILD and self.account.currentData())
                 if kind == "ChatGPT" else self.ai_ready())
        if hasattr(self.connect, "ai_status"):
            enabled = self.connect.ai_assisted.isChecked()
            self.connect.ai_status.setText(
                f"AI on · {kind}"
                if enabled and self.ai_ready()
                else (
                    "AI off · standard search"
                    if not enabled
                    else "AI setup optional · standard search"
                )
            )
        if hasattr(self.connect, "ai_setup"):
            self.connect.ai_setup.setVisible(
                self.connect.ai_assisted.isChecked() and not self.ai_ready()
            )
            self.connect.ai_setup.setEnabled(not busy)
        self.research_button.setEnabled(not busy)
        self.plan_button.setEnabled(not busy and self.landscape_ready)
        self.plan_button.setVisible(self.landscape_ready and not busy and not self.steps)
        self.ai_plan.setEnabled(not busy)
        self.ai_plan.setVisible(True)
        self.existing_ai.setEnabled(not busy)
        self.ai_plan.setText(
            "Ask AI"
            if self.provider.currentText() != "Manual" and ready
            else "Ask AI · optional setup"
        )
        kind = self.provider.currentText()
        label = "Basic" if kind == "Manual" else ("Local AI" if kind in self.ports else "Cloud AI")
        self.connection.setText("AI settings · " + label)
        self.save_boreholes.setEnabled(not busy)
        self.send_boreholes.setEnabled(not busy)
        self.open_profile.setEnabled(not busy)
        self.quick_ai.setEnabled(not busy)
        self.manual_return.setEnabled(not busy)
        self.connection.setEnabled(not busy)
        self.ollama_panel.setEnabled(not busy)
        self.edit.setVisible(bool(self.steps) and not busy and self.connection.isChecked())
        self.execute.setVisible(bool(self.steps) and not busy)
        self.cancel.setVisible(busy)
        self.connect.set_workflow_busy(busy)
        self.edit.setEnabled(not busy and bool(self.steps))
        self.execute.setEnabled(not busy and bool(self.steps))
        self.cancel.setEnabled(busy)
        if hasattr(self.connect, "refresh_route_size") and hasattr(self.connect, "review_scroll"):
            self.connect.refresh_route_size()

    def invalidate_plan(self, *_):
        if not self.running and self.job is None and self.waiting is None:
            self.ai_focus = None
            self.ai_request_key = None
            self.steps.clear()
            self.landscape_ready = False
            self.boreholes = None
            self.save_boreholes.hide()
            self.send_boreholes.hide()
            self.open_profile.hide()
            self.research_button.hide()
            self.controls()

    def invalidate_ai_plan(self, *_):
        if not self.running and self.job is None and self.waiting is None:
            self.steps.clear()
            self.controls()

    def local_setup_confirmed(self, checked):
        self.remember_ai()
        if checked and self.models["Ollama"]:
            self.share.setChecked(False)
            self.connection.setChecked(False)
            self.say(
                "Local AI model selected. Requests use the local service; scientific workflows still require review."
            )

    def open_ai_settings(self, opened):
        if opened and self.provider.currentText() == "Ollama":
            QTimer.singleShot(0, self.detect_ollama)

    def poll_setup(self):
        self.setup_checks += 1
        if self.closed or self.setup_checks > 100 or self.provider.currentText() != "Ollama":
            self.setup_poll.stop()
        elif not self.job and not self.running and not self.waiting and self.connection.isChecked():
            self.detect_ollama()

    def changed(self, *_):
        self.ai_focus = None
        self.ai_request_key = None
        kind = self.provider.currentText()
        self.steps.clear()
        self.history.clear()
        self.share.setChecked(False)
        self.share.setVisible(kind != "Manual")
        self.quick_ai.setVisible(kind == "Manual")
        self.existing_ai.setVisible(kind in ("Manual", "Ollama", "llama.cpp"))
        self.manual_return.setVisible(kind != "Manual")
        self.prompt.setVisible(True)
        self.connection.setText("AI settings · " + ("Basic" if kind == "Manual" else kind))
        self.mode_notice.setText(
            "Prepare terrain and imagery without an account."
            if kind == "Manual"
            else ("Local AI · " + kind if kind in self.ports else "Cloud AI · " + kind)
        )
        self.plan_button.setText("Prepare landscape for Studio")
        self.configure.setVisible(kind in ("llama.cpp", *CLOUD_PROVIDERS))
        self.ollama_panel.setVisible(kind == "Ollama")
        if kind == "Ollama":
            self.ports[kind] = 11434
            if not self.ai_restoring and self.connection.isChecked():
                QTimer.singleShot(0, self.detect_ollama)
        self.account_row.setVisible(kind == "ChatGPT" and PERSONAL_BUILD)
        self.hint.setText(
            {
                "Manual": "Review a terrain workflow locally. All Processing tools are available.",
                "Ollama": "Free local AI. Set up once, use in Connector and Studio.",
                "llama.cpp": "Use a trusted local llama-server with tool calling enabled.",
                **{name: "Optional online API. Separate billing and provider data terms apply."
                   for name in CLOUD_PROVIDERS},
                "ChatGPT": (
                    "Eligible requests consume your ChatGPT plan allowance or available credits."
                    if PERSONAL_BUILD
                    else "Plan access for this private distribution awaits eligibility confirmation."
                ),
            }[kind]
        )
        if kind == "ChatGPT" and PERSONAL_BUILD:
            self.load_accounts()
        self.remember_ai()
        self.controls()

    def load_accounts(self, active=None):
        self.account.blockSignals(True)
        self.account.clear()
        self.account.addItem("Add an account or workspace", None)
        for cid, label in self.accounts.labels():
            self.account.addItem(label + " · " + cid[-8:], cid)
        self.account.setCurrentIndex(max(0, self.account.findData(active)))
        self.account.blockSignals(False)
        self.account_changed()

    def account_changed(self, *_):
        self.steps.clear()
        self.history.clear()
        self.models["ChatGPT"] = ""
        self.logout.setEnabled(bool(self.account.currentData()))
        self.controls()

    def start_job(self, name, work, completed, failed=None):
        def done(ok, value, error):
            self.job = None
            self.controls()
            if ok:
                try:
                    completed(value)
                except Exception as exc:
                    self.say(str(exc))
            else:
                self.say(error)
                if failed:
                    try:
                        failed(error)
                    except Exception as exc:
                        self.say(str(exc))

        self.job = Job(name, work, done)
        self.controls()
        QgsApplication.taskManager().addTask(self.job)

    def sign_in(self):
        cid = self.account.currentData()
        if not self.ask(
            "Use your ChatGPT plan?",
            "Open the system browser to authorise GroundSurf Studio Connector. "
            "Eligible requests use your ChatGPT allowance or available credits.",
        ):
            return
        self.start_job(
            "ChatGPT authorisation",
            lambda cancel: self.accounts.sign_in(cid, cancel),
            self.load_accounts,
        )

    def sign_out(self):
        cid = self.account.currentData()
        if cid:

            def ended(detail):
                self.load_accounts()
                self.say(detail)

            self.start_job("Disconnect ChatGPT", lambda _: self.accounts.sign_out(cid), ended)

    def connect_existing_ai(self):
        if self.job or self.running or self.waiting:
            return
        self.say("Checking for an already running local AI. No prompts are sent.")

        def found(servers):
            if not servers:
                self.say(
                    "No existing llama.cpp service found. Set up free local AI or continue without it."
                )
                return
            # Prefer the first detected endpoint for duplicate model names.
            choices = {}
            for port, name in servers:
                choices.setdefault(name, port)
            labels = list(choices)
            choice = labels[0]
            if len(labels) > 1:
                choice, ok = QInputDialog.getItem(
                    self, "Use existing local AI", "Choose a trusted local model", labels, 0, False
                )
                if not ok:
                    return
            name, port = choice, choices[choice]
            if not self.ask(
                "Trust this local AI?",
                f"Use {name} at 127.0.0.1:{port} only if you know it runs locally without forwarding "
                "requests to the cloud. Each scientific request still requires review.",
            ):
                return
            self.provider.setCurrentText("llama.cpp")
            self.ports["llama.cpp"] = port
            self.models["llama.cpp"] = name
            self.remember_ai()
            self.connect.ai_assisted.setChecked(True)
            self.connection.setChecked(False)
            self.say("Existing local AI selected. Ask AI to propose a workflow.")
            self.controls()

        self.start_job("Detect existing local AI", existing_servers, found)

    def topic_opinion(self, prompt):
        """One reviewed question only. No project, memory or tool arguments go out."""
        from . import basic_review as basic
        case = self.connect.investigation.data
        kind = self.provider.currentText()
        plan = basic.review(prompt)
        if plan["primary"] != "clarify" and plan["secondary"] == "-":
            self.say(basic.describe(plan, case) + "\nBasic recognised the question. No AI call needed.")
            return
        local = kind in self.ports
        if not (self.connect.ai_assisted.isChecked() and (local or kind in CLOUD_PROVIDERS)
                and self.ai_ready()):
            self.connection.setChecked(True)
            self.say("Choose a local model or configure your own API. Basic review remains available.")
            return
        model, port = self.models[kind], self.ports.get(kind)
        endpoint = "127.0.0.1:" + str(port) if local else cloud_destination(kind)
        token = None if local else self.api_key
        content = json.dumps({"question": prompt}, ensure_ascii=False)
        if not self.ask("Request a topic suggestion?", "Send only this question to " +
                        endpoint + " · " + model + "?\n" + content +
                        ("\nLocal model only." if local else "\nCloud API charges may apply.") +
                        "\nThis can only suggest topics. No tools will run."):
            return

        def work(cancel):
            if cancel():
                raise InterruptedError("Cancelled.")
            if local:
                return local_plan(kind, port, model, content, research="topics")
            return cloud_plan(kind, model, token, content, research="topics")

        def received(value):
            if (self.connect.investigation.data is not case or self.prompt.text().strip() != prompt
                    or self.topic_context != (case.id, prompt)):
                self.say("The question or investigation changed. Discarded the suggestion.")
                return
            self.say(basic.describe(value, case, "Unverified suggestion · " + kind))

        self.start_job("Review possible topics", work, received)

    def ask_ai(self):
        if self.job or self.running or self.waiting:
            return
        if inspection_steps(self.prompt.text()):
            self.plan()
            return
        from . import basic_review as basic
        prompt = self.prompt.text().strip()
        if basic.guarded(prompt):
            self.say("Please restate one positive scientific question. No action was taken.")
            return
        if self.topic_context == (self.connect.investigation.data.id, prompt):
            try:
                self.topic_opinion(prompt)
            except (OSError, ValueError) as exc:
                self.say(str(exc))
            return
        from ..core.registry import propose
        from ..core.contracts import CAPABILITY
        if self.prompt.text().strip() and propose(self.prompt.text())["capability"] == CAPABILITY:
            from .scientific_ui import ask
            ask(self)
            return
        self.connect.tabs.setCurrentIndex(0)
        if not self.connect.ai_assisted.isChecked():
            self.say("AI is off. Enable AI-assisted discovery to use this action.")
            return
        roles = classify(self.prompt.text())
        if roles - TERRAIN:
            self.find_data()
            self.say(
                "Geological discovery uses verified source tools directly. "
                "Use Find additional sources for additional sources and AI-assisted discovery."
            )
            return
        kind = self.provider.currentText()
        if kind == "Manual" or (
            kind == "Ollama" and (not self.models["Ollama"] or not self.ollama_local.isChecked())
        ):
            self.connection.setChecked(True)
            self.say("Choose your preferred AI in connection settings, or continue with standard tools.")
            return
        if kind == "llama.cpp" and not self.models[kind]:
            self.connection.setChecked(True)
            self.say("Choose an existing local AI service or enter its connection settings.")
            return
        if kind in CLOUD_PROVIDERS and not (self.models[kind] and self.api_key):
            self.connection.setChecked(True)
            self.other_ai.setChecked(True)
            self.say("Enter your own API key and model in connection settings.")
            return
        self.plan()

    def disable_ai(self):
        self.connect.ai_assisted.setChecked(False)
        self.connection.setChecked(False)
        self.setup_poll.stop()

    def quick_local_ai(self):
        self.connection.setChecked(True)
        self.provider.setCurrentText("Ollama")

    def choose_ollama(self, name):
        if hasattr(self, "models"):
            self.models["Ollama"] = name
            self.remember_ai()
            self.invalidate_ai_plan()

    def show_ollama_models(self, names):
        preferred = self.models["Ollama"]
        self.ollama_models.blockSignals(True)
        self.ollama_models.clear()
        self.ollama_models.addItems(names)
        if preferred in names:
            self.ollama_models.setCurrentText(preferred)
        self.ollama_models.blockSignals(False)
        self.ollama_models.setVisible(bool(names))
        self.ollama_install.setVisible(not names)
        if names:
            self.setup_poll.stop()
        self.ollama_pull.setVisible(not names)
        self.ollama_status.setText(
            "Local model found. Confirm local-only setup to use it."
            if names
            else "No suitable local model. Download the recommended model once."
        )
        self.choose_ollama(self.ollama_models.currentText())
        if names and self.ollama_local.isChecked():
            self.local_setup_confirmed(True)

    def launch_ollama_setup(self):
        # The official installer is a separate, user-controlled operation.
        # QGIS never downloads or runs an installer or changes system services.
        if not QDesktopServices.openUrl(QUrl("https://ollama.com/download")):
            self.ollama_status.setText(
                "Open ollama.com/download in your browser to install Ollama."
            )
            return
        self.ollama_status.setText(
            "Install Ollama from its official website. Follow the local-only setup guide, "
            "disable cloud features (OLLAMA_NO_CLOUD=1), keep the server on 127.0.0.1 "
            "and restart Ollama. Return here; GroundSurf will check automatically."
        )
        self.setup_checks = 0
        self.setup_poll.start()

    def detect_ollama(self):
        if self.closed or self.provider.currentText() != "Ollama" or self.job or self.running:
            return
        self.ollama_models.blockSignals(True)
        self.ollama_models.clear()
        self.ollama_models.blockSignals(False)
        self.ollama_models.hide()
        self.ollama_pull.hide()
        self.ollama_status.setText("Checking local Ollama…")

        def work(cancel):
            try:
                return installed_models(cancel)
            except Exception:
                return None

        def done(names):
            if names is None:
                self.ollama_status.setText(
                    "Local AI is not running. Choose Set up local AI to begin."
                )
                self.ollama_install.show()
            else:
                self.show_ollama_models(names)

        self.start_job("Detect local AI", work, done)

    def download_ollama(self):
        if self.job or self.running or not self.ollama_local.isChecked():
            self.ollama_status.setText("Confirm local-only Ollama configuration first.")
            return
        if not self.ask(
            "Download local AI model?",
            "Download Qwen3 4B from Ollama (about 2.5 GB). Internet is required once. "
            "Both GroundSurf applications can reuse this model. No project data is sent.",
        ):
            return
        self.ollama_status.setText("Downloading model… See QGIS tasks to cancel.")
        self.start_job(
            "Download Qwen3 4B",
            pull_recommended,
            self.show_ollama_models,
            lambda _: self.ollama_status.setText(
                "Download stopped or failed. Detect models again."
            ),
        )

    def settings(self):
        kind = self.provider.currentText()
        if kind not in (*self.ports, *CLOUD_PROVIDERS):
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(kind)
        dlg.setMinimumWidth(360)
        form = QFormLayout(dlg)
        model = QLineEdit(self.models[kind])
        model.setPlaceholderText(
            "Installed model name" if kind in self.ports else "Model available to your API key"
        )
        form.addRow("Model", model)
        port = QSpinBox()
        key = QLineEdit()
        if kind in self.ports:
            port.setRange(1, 65535)
            port.setValue(self.ports[kind])
            form.addRow("127.0.0.1 port", port)
            trust = QLabel(
                "Use only a trusted local service that does not forward requests to the cloud."
            )
            trust.setWordWrap(True)
            form.addRow(trust)
        else:
            key.setEchoMode(QLineEdit.EchoMode.Password)
            key.setText(self.api_key)
            form.addRow("Session API key", key)
            notice = QLabel("Destination: " + cloud_destination(kind) + "\nKey is held only for this session. Every cloud operation requires review.")
            notice.setWordWrap(True)
            form.addRow(notice)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec():
            from .ai_preferences import MODEL
            import re
            chosen = model.text().strip()
            if chosen and not re.fullmatch(MODEL, chosen):
                self.say("Enter a valid provider model identifier.")
                return
            if kind in CLOUD_PROVIDERS:
                try:
                    self._session_keys.set(kind, key.text().strip())
                except ValueError as exc:
                    self.say(str(exc))
                    return
            self.models[kind] = chosen
            if kind in self.ports:
                self.ports[kind] = port.value()
            self.remember_ai()
            self.connect.ai_assisted.setChecked(True)
            self.steps.clear()
            self.controls()

    def ask(self, title, body):
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(body)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def review_inference(self, kind, destination, prompt, content):
        box = QMessageBox(self)
        box.setWindowTitle("Ask AI to plan your workflow?")
        box.setTextFormat(Qt.TextFormat.PlainText)
        local = kind in self.ports
        box.setText(
            (
                "Use your local AI service"
                if local
                else "Send a request to the selected online AI service"
            )
            + "?\n\n"
            + prompt
        )
        context = (
            "The selected map area and a short layer summary are included."
            if self.share.isChecked()
            else "No current project summary is included."
        )
        box.setInformativeText(
            context
            + "\nPrior reviewed requests may also be included. "
            + (
                "Destination: local computer (" + destination + ")."
                if local
                else "Destination: " + destination + ". Online usage may incur charges."
            )
            + "\nThe assistant will propose a plan. Nothing is executed until you approve it."
        )
        box.setDetailedText(content)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def research_resources(self):
        from .research_ui import Research

        Research(self).start()

    def guided_more(self):
        from .research_ui import Research

        self.ai_search_failed = False

        roles = self.connect.selected_roles()
        if roles:
            extra = (
                self.ai_focus
                if self.connect.ai_assisted.isChecked()
                and self.ai_request_key == snapshot(self.connect)[2]
                else None
            )
            Research(self).guided(roles, preplanned=bool(extra), extra=extra)

    def submit_request(self, roles=None):
        if self.job or self.running or self.waiting:
            return
        if len(self.prompt.text()) > 4000:
            self.say("Please shorten additional requirements to 4,000 characters.")
            return
        if inspection_steps(self.prompt.text()):
            self.plan()
            return
        roles = set(roles) if roles is not None else classify(self.prompt.text())
        if not roles:
            self.say("Select at least one data type.")
            return
        try:
            from .guided_discovery import needs_discovery, label, ordered_roles

            summary, _, request_key = snapshot(self.connect)
            bounds = summary["extentWgs84"]
            known_boreholes = (
                supports_bro(bounds)
                or jupiter.supports(bounds)
                or sgu_profiles.supports(bounds)
                or supports_bgr(bounds)
            )
            missing = needs_discovery(roles, bounds, summary["automaticPair"], known_boreholes)
            self.ai_focus = None
            self.ai_request_key = request_key
            self.ai_search_failed = False

            # The map and requested evidence determine the first route.
            # AI is supplementary research, never a prerequisite for known sources.
            if "boreholes" in roles and (bounds[2]-bounds[0] > 1 or bounds[3]-bounds[1] > 1):
                self.say("Zoom to a local study area (up to 1° across) before acquiring boreholes.")
                return
            self.find_data(roles)
            if missing == roles and not self.job:
                self.say("No established automatic route for these selections. Choose Find additional sources to review candidates.")
            elif missing:
                self.say("Additional sources may be needed: " +
                         ", ".join(label(r) for r in ordered_roles(missing)) +
                         ". Use Find additional sources when ready.")
            if self.connect.ai_assisted.isChecked() and not self.ai_ready():
                self.say("Standard search works without AI. AI is optional in Settings & tools.")
        except Exception as exc:
            self.say(str(exc))

    def find_data(self, roles=None):
        if self.job or self.running or self.waiting:
            return
        if inspection_steps(self.prompt.text()):
            self.plan()
            return
        self.research_button.show()
        self.steps.clear()
        self.landscape_ready = False
        self.boreholes = None
        self.save_boreholes.hide()
        self.send_boreholes.hide()
        self.open_profile.hide()
        self.log.clear()
        self.controls()
        try:
            roles = set(roles) if roles is not None else classify(self.prompt.text())
            if not roles:
                self.say(
                    "Describe the data you need: boreholes, terrain, aerial imagery, geological maps, "
                    "groundwater, CPT or geophysics."
                )
                return
            if self.prompt.text().strip():
                self.say(
                    "Additional requirements are advisory; verified adapters retain original records "
                    "and do not automatically apply depth or other scientific filters."
                )
            summary, _, self.key = snapshot(self.connect)
            geom, crs, records = self.connect.area()
            wgs = QgsCoordinateReferenceSystem("EPSG:4326")
            rect = QgsCoordinateTransform(crs, wgs, self.project).transformBoundingBox(
                geom.boundingBox()
            )
            bounds = [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()]
            from . import dhmv_terrain, mixed_investigation

            mixed_roles = roles & set(mixed_investigation.ROLES)
            if len(mixed_roles) >= 2 and dhmv_terrain.supports(bounds):
                native = QgsCoordinateTransform(
                    crs, QgsCoordinateReferenceSystem(dhmv_terrain.CRS), self.project
                ).transformBoundingBox(geom.boundingBox())
                native_bounds = [
                    native.xMinimum(),
                    native.yMinimum(),
                    native.xMaximum(),
                    native.yMaximum(),
                ]
                try:
                    box = mixed_investigation.native_extent(native_bounds)
                except ValueError as exc:
                    self.say(str(exc))
                else:
                    query_bounds = mixed_investigation.geographic(box)
                    if not self.ask(
                        "Acquire scientific investigation?",
                        "One local investigation: "
                        + ", ".join(sorted(mixed_roles))
                        + f". Native rectangle {box}; DOV query rectangle {query_bounds}. "
                        "Up to six records per geological category, 1 m DTM and/or "
                        "orthophoto portrayal as selected. Source terms require review. "
                        "No vertical alignment or geological interpretation. Continue?",
                    ):
                        return
                    folder = self.connect.new_transfer_folder("Flanders-investigation")
                    self.say(f"Local investigation and checkpoints: {folder}")
                    if roles - mixed_roles:
                        self.say(
                            "Other selected categories require separate discovery using Find more data."
                        )

                    def acquisition_scope():
                        shape, reference, _ = self.connect.area()
                        return (
                            self.project.fileName(), self.connect.investigation.data.id,
                            bytes(shape.asWkb()), reference.toWkt(),
                        )

                    scope = acquisition_scope()

                    def completed(value):
                        root, manifest = value
                        for role, status in manifest["statuses"].items():
                            self.say(f"{role}: {status['state']} — {status['note']}")
                        self.say(f"Saved {root / 'Investigation.gstransfer'}")
                        if acquisition_scope() == scope:
                            self.connect.open_mixed_investigation(root)
                        else:
                            self.say("Area or investigation changed. Add the saved transfer when ready.")

                    self.start_job(
                        "Acquire scientific investigation",
                        lambda cancel: mixed_investigation.acquire(
                            folder, box, mixed_roles, cancel
                        ),
                        completed,
                    )
                    return

            if "terrain" in roles and dhmv_terrain.supports(bounds):
                native = QgsCoordinateTransform(
                    crs, QgsCoordinateReferenceSystem(dhmv_terrain.CRS), self.project
                ).transformBoundingBox(geom.boundingBox())
                native_bounds = [
                    native.xMinimum(),
                    native.yMinimum(),
                    native.xMaximum(),
                    native.yMaximum(),
                ]
                try:
                    params, _ = dhmv_terrain.request(native_bounds)
                except ValueError as exc:
                    self.say(str(exc))
                else:
                    if self.ask(
                        "Acquire numerical terrain?",
                        "Download Digitaal Vlaanderen DHMV II ground elevation, 2013–2015, "
                        f"native 1 m resolution, {params['width']} × {params['height']} cells, "
                        "Lambert 72 and published TAW heights. "
                        "The approved rectangle is sent to the public source. "
                        "Up to 4 MiB, original GeoTIFF retained. Add it to QGIS? "
                        "Other selected categories remain available through Find more data.",
                    ):
                        folder = self.connect.new_transfer_folder("Flanders-DTM")
                        query_key = self.key

                        def terrain_acquired(value):
                            from qgis.core import QgsRasterLayer

                            path, meta = value
                            self.say(
                                f"Numerical DTM saved at {path}. "
                                f"{meta['validation']['valid_cells']} valid native cells."
                            )
                            if snapshot(self.connect)[2] != query_key:
                                self.say("Selection changed; terrain retained locally.")
                                return
                            layer = QgsRasterLayer(str(path), "DHMV II · DTM 1 m · TAW", "gdal")
                            if layer.isValid():
                                layer.setCustomProperty("groundsurf/source", dhmv_terrain.SOURCE)
                                layer.setCustomProperty("groundsurf/vertical_reference", "TAW")
                                self.project.addMapLayer(layer)
                                self.landscape_ready = True
                                self.controls()
                            self.say(
                                "Use Find additional sources for other selected evidence. "
                                "Terrain-to-Studio landscape preparation requires compatible imagery."
                            )

                        self.start_job(
                            "Acquire native numerical terrain",
                            lambda cancel: dhmv_terrain.acquire(folder, native_bounds, cancel),
                            terrain_acquired,
                        )
                        return

            # Bavaria: independent borehole acquisition first. Terrain and imagery
            # remain a separate reviewed action and cannot block the point data.
            if TERRAIN <= roles and "boreholes" in roles and supports_bro(bounds):
                from .investigation import acquire

                if not self.ask(
                    "Prepare this investigation?",
                    "Send this area to PDOK and BRO for AHN terrain, 2025 aerial imagery "
                    "and up to 12 sampled geological profiles? The display grid uses 2 m cells. "
                    "Geological maps require separate review. Save evidence locally and open Studio?",
                ):
                    return
                area = QgsGeometry(geom)
                area.transform(
                    QgsCoordinateTransform(
                        crs, QgsCoordinateReferenceSystem("EPSG:28992"), self.project
                    )
                )
                polygon = area.asWkt()
                parent = Path(QgsApplication.qgisSettingsDirPath()) / "investigations"
                parent.mkdir(exist_ok=True)

                self.start_job(
                    "Acquire Dutch investigation",
                    lambda cancel: acquire(parent, bounds, polygon, cancel),
                    self.show_investigation,
                )
                return
            if roles & TERRAIN:
                matches = [
                    r
                    for r in records
                    if (r["role"] == "DTM" and "terrain" in roles)
                    or (r["role"] == "imagery" and "imagery" in roles)
                ]
                if matches:
                    self.say(
                        "Terrain and imagery sources:\n"
                        + "\n".join(
                            r["name"] + " · " + r["access"] + "\n" + r["source"] for r in matches
                        )
                    )
                else:
                    self.say(
                        "No verified regional terrain/imagery match. Try local layers or the source portals."
                    )
                if not summary["automaticPair"]:
                    self.landscape_ready = True
                    self.controls()
                if summary["automaticPair"]:
                    self.landscape_ready = True
                    self.controls()
                    self.say(
                        "Automatic landscape preparation available. Use Prepare landscape for Studio."
                    )
            geological = roles - TERRAIN
            if geological:
                matches = portals(bounds, geological)
                self.say(
                    "Geological sources to investigate (coverage and rights not yet verified):"
                )
                if matches:
                    for region, name, url in matches:
                        self.say(f"{region} · {name}\n{url}")
                else:
                    self.say("No regional source recommendation for these data types yet.")
            if "boreholes" not in roles:
                if geological:
                    self.say(
                        "Automatic acquisition for these geological data types is not yet available."
                    )
                return
            dutch = supports_bro(bounds)
            danish = jupiter.supports(bounds)
            swedish = sgu_profiles.supports(bounds) and not danish and not dutch
            if not dutch and not danish and not swedish and not supports_bgr(bounds):
                self.say(
                    "Borehole pilots cover Germany, the Netherlands, Denmark and Sweden. "
                    "Other portals are manual."
                )
                return
            regional = supports_berlin(bounds)
            if dutch:
                source_name = "Dutch BRO"
                review = (
                    "Search the Dutch public BRO database for recorded soil layers? "
                    "The selected area is sent to PDOK. This pilot samples nearby points, "
                    "then retrieves up to 12 profiles. It is not an exhaustive area search."
                )
            elif danish:
                box = QgsCoordinateTransform(
                    crs, QgsCoordinateReferenceSystem("EPSG:25832"), self.project
                ).transformBoundingBox(geom.boundingBox())
                native_bounds = [box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()]
                source_name = "GEUS Jupiter"
                review = (
                    "Send the area bounds to GEUS? Read up to 12 public reports in the "
                    "over-10-m lithology layer. Other boreholes may exist."
                )
            elif swedish:
                source_name = "SGU Jordlagerföljder"
                review = (
                    "Send the selected bounds to SGU? Retrieve up to 24 drilling/sounding "
                    "records and their published soil descriptions. Elevation datum is not verified."
                )
            elif regional:
                native = QgsCoordinateTransform(
                    crs, QgsCoordinateReferenceSystem("EPSG:25833"), self.project
                ).transformBoundingBox(geom.boundingBox())
                native_bounds = [
                    native.xMinimum(),
                    native.yMinimum(),
                    native.xMaximum(),
                    native.yMaximum(),
                ]
                source_name = "Berlin geological survey"
                review = (
                    "Query the regional Berlin geological database? The area bounds are sent "
                    "to Berlin. Up to 500 records, with original profile links where supplied. "
                    "No structured intervals. Regional coverage only. Terms: " + BERLIN_TERMS
                )
            else:
                source_name = "BGR"
                review = (
                    "Query BGR for published locations and reported total lengths? "
                    "The area bounds are sent to BGR. No geological logs. Up to 2,000 records. "
                    "Terms: " + BGR_TERMS
                )
            if not self.ask("Acquire published borehole evidence?", review + "\nSave returned evidence locally and add its locations to the QGIS map?"):
                return
            # Keep full geometry in its original CRS, filter actual points on the GUI thread.
            query_key = self.key
            area = QgsGeometry(geom)
            transform = QgsCoordinateTransform(
                QgsCoordinateReferenceSystem("EPSG:4326"), crs, self.project
            )

            def completed(data):
                if snapshot(self.connect)[2] != query_key:
                    self.say("Area changed during discovery. Search again.")
                    return
                inside = []
                for feature in data["features"]:
                    pt = QgsGeometry.fromPointXY(
                        transform.transform(QgsPointXY(*feature["geometry"]["coordinates"]))
                    )
                    if area.intersects(pt):
                        inside.append(feature)
                data["features"] = inside
                data["groundsurf"]["selected_area_wkt"] = area.asWkt()
                data["groundsurf"]["selected_area_crs"] = crs.authid() or crs.toWkt()
                self.boreholes = data
                self.borehole_key = query_key
                self.save_boreholes.setVisible(bool(inside))
                self.send_boreholes.hide()
                meta = data["groundsurf"]
                profiles = sum(
                    bool(profile_url(f["properties"].get("profile_url"))) for f in inside
                )
                self.open_profile.setVisible(bool(profiles))
                self.say(
                    f"{source_name} returned {len(inside)} published borehole location(s) inside the selected area."
                    + (
                        " Search reached the record limit; choose a smaller area for more complete results."
                        if meta["limit_reached"]
                        else ""
                    )
                    + (
                        f" {meta['invalid_records']} invalid/outside-envelope records excluded."
                        if meta["invalid_records"]
                        else ""
                    )
                    + (
                        f"\n{profiles} original profile link(s). "
                        "Reported collar heights have unverified vertical datum. "
                        "No structured intervals; individual links have not all been checked."
                        if regional
                        else (
                            "\nRecorded soil intervals with RD coordinates and NAP collar elevations. "
                            "Original XML retained; unlogged gaps remain empty. Non-exhaustive search."
                            if dutch
                            else (
                                " GEUS interval tables and published ground references where available."
                                if danish
                                else (
                                    "\nOriginal Swedish interval descriptions; "
                                    "reported heights have no verified datum. "
                                    "Drilling/sounding observations, not surveyed trajectories."
                                    if swedish
                                    else "\nLocations and reported total lengths only. "
                                    "No layer logs or collar elevations."
                                )
                            )
                        )
                    )
                    + "\n"
                    + meta["attribution"]
                )
                if inside:
                    saved = self.export_boreholes()
                    if saved and hasattr(self.connect, "show_evidence_review"):
                        self.connect.show_evidence_review()
                if not inside:
                    self.say(
                        "No published points returned inside the selected area is not proof of no boreholes. "
                        "Use Find additional sources to check other sources."
                    )

            self.start_job(
                "Find official boreholes",
                lambda cancel: (
                    sgu_profiles.query(bounds, cancel)
                    if swedish
                    else (
                        jupiter.query(bounds, native_bounds, cancel)
                        if danish
                        else (
                            query_bro(bounds, cancel)
                            if dutch
                            else (
                                query_berlin(bounds, native_bounds, cancel)
                                if regional
                                else query_bgr(bounds, cancel)
                            )
                        )
                    )
                ),
                completed,
                lambda error: self.say(
                    "Borehole acquisition was not completed. Coverage remains unknown. "
                    "Try again or choose Find additional sources. " + error
                ) if error != "Cancelled." else None,
            )
        except Exception as exc:
            self.say(str(exc))

    def show_investigation(self, result):
        root, folder, notes = result
        self.say("\n".join(notes) + f"\nLocal evidence: {root}")
        if folder:
            self.connect.open_studio_folder(folder)

    def view_profile(self, checked=False, data=None):
        evidence = data if data is not None else self.boreholes
        if not evidence:
            return
        options = [
            (f["properties"].get("borehole_id"), profile_url(f["properties"].get("profile_url")))
            for f in evidence["features"]
        ]
        options = [(key, url) for key, url in options if url and isinstance(key, str) and key]
        if not options:
            self.say("No recognised original profile links in these records. Geological profiles remain unknown.")
            return
        choice, ok = QInputDialog.getItem(
            self,
            "Original geological profile",
            "Choose borehole",
            [key for key, _ in options],
            0,
            False,
        )
        if ok:
            url = dict(options).get(choice)
            if url and self.ask(
                "Inspect original profile?",
                "Download this published Berlin profile into a local evidence folder and open the image? ",
            ):
                folder = self.connect.new_transfer_folder("Original-profile")

                investigation_id = self.connect.investigation.data.id if self.connect.investigation else None

                def opened(path):
                    self.say(f"Saved the original profile and source record in {path.parent}")
                    panel = self.connect.investigation
                    if panel and panel.data.id == investigation_id:
                        from . import document_evidence as doc
                        from .document_ui import add_and_review

                        name, raw = doc.read_original(path)
                        source = json.loads((path.parent / "source.json").read_text())
                        meta = doc.make(name, raw, source, choice, "published link")
                        add_and_review(panel, name, raw, meta, path)
                        return
                    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                        self.say("Open profile.jpg in your local image viewer.")

                self.start_job(
                    "Download original geological profile",
                    lambda cancel: save_document(url, folder, cancel),
                    opened,
                )

    def export_boreholes(self):
        if not self.boreholes or not self.boreholes["features"]:
            return
        try:
            path = self.connect.new_transfer_folder("Boreholes") / "boreholes.geojson"
            payload = json.dumps(
                {k: v for k, v in self.boreholes.items() if k != "original_xml"},
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
            )
            with path.open("x", encoding="utf-8") as handle:
                handle.write(payload)
            meta = self.boreholes["groundsurf"]
            label = (
                "BRO structured profiles"
                if meta["source"] == BRO
                else (
                    "Berlin borehole evidence"
                    if meta["source"] == BERLIN
                    else (
                        "GEUS Jupiter profiles"
                        if meta["source"] == jupiter.WFS
                        else (
                            "SGU drilling/sounding observations"
                            if meta["source"] == sgu_profiles.SOURCE
                            else "BGR borehole locations"
                        )
                    )
                )
            )
            if meta["source"] == BRO:
                write_profiles(self.boreholes, path.parent)
            if self.connect.investigation:
                from .handoff import prepare

                from .persistent import wrap

                self.connect.investigation.capture(
                    wrap("boreholes.geojson", path.read_bytes()), label
                )
                intervals = path.parent / "borehole-intervals.csv"
                if intervals.is_file():
                    self.connect.investigation.capture(
                        prepare(path.parent, True, True), "Original geological intervals"
                    )
            import hashlib
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            existing = next((layer for layer in self.project.mapLayers().values()
                             if layer.customProperty("groundsurf/evidenceContentSha256", "") == digest
                             and layer.customProperty("groundsurf/investigationId", "") ==
                                 (self.connect.investigation.data.id if self.connect.investigation else "")
                             and layer.isValid()), None)
            if existing is None:
                layer = QgsVectorLayer(str(path), label, "ogr")
                if not layer.isValid():
                    raise ValueError("File saved but QGIS could not open it.")
                layer.setCustomProperty("groundsurf/source", meta["source"])
                layer.setCustomProperty("groundsurf/attribution", meta["attribution"])
                layer.setCustomProperty("groundsurf/evidenceContentSha256", digest)
                if self.connect.investigation:
                    layer.setCustomProperty("groundsurf/investigationId", self.connect.investigation.data.id)
                self.project.addMapLayer(layer)
            self.say(
                f"Saved {len(self.boreholes['features'])} locations and added them to the map.\n{path}"
                "\nNext: review the original evidence, acquire missing terrain or profiles, or open the investigation in Studio."
            )
            self.save_boreholes.hide()
            return True
        except Exception as exc:
            self.say("Borehole save/map incomplete: " + str(exc))
            return False

    def transfer_boreholes(self):
        if not self.boreholes or not self.boreholes["features"]:
            return
        try:
            payload = json.dumps(
                {k: v for k, v in self.boreholes.items() if k != "original_xml"},
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
            )
            folder = self.connect.new_transfer_folder("Boreholes")
            (folder / "boreholes.geojson").write_text(payload, encoding="utf-8")
            self.say("Borehole transfer saved: " + str(folder))
            regional = self.boreholes["groundsurf"]["source"] == BERLIN
            if self.boreholes["groundsurf"]["source"] == BRO:
                write_profiles(self.boreholes, folder)
                self.connect.open_studio_folder(str(folder), boreholes=True, intervals=True)
                return
            if regional:
                self.say("Opening regional borehole evidence in compatible Studio.")
            self.connect.open_studio_folder(str(folder), boreholes=True, profile_evidence=regional)
        except Exception as exc:
            self.say(str(exc))

    def context_review(self):
        try:
            summary, sources, _ = snapshot(self.connect)
            self.say(
                f"Selected area: {summary['areaMode']}\n"
                f"Grid spacing: {summary['gridSpacingM']} m\n"
                f"Project layers: {summary['layerCount']}\n"
                + (
                    "Automatic terrain and imagery available."
                    if summary["automaticPair"]
                    else "Automatic acquisition unavailable. Local layers can be prepared."
                )
                + "\n\n"
                + sources
            )
        except Exception as exc:
            self.say(str(exc))

    def plan(self, force_manual=False):
        if self.job or self.running:
            return
        try:
            summary, sources, self.key = snapshot(self.connect)
            kind = "Manual" if force_manual else self.provider.currentText()
            prompt = self.prompt.text().strip()
            if len(prompt) > 4000:
                raise ValueError("Please shorten your request to 4,000 characters.")
            inspection = inspection_steps(prompt)
            if inspection:
                self.steps.clear()
                self.results.clear()
                self.folder = None
                self.install_plan(inspection, sources)
                self.say("Inspection only · no AI request, acquisition or modification.")
                return
            roles = self.connect.selected_roles() if force_manual else classify(prompt)
            if roles - TERRAIN and not (force_manual and roles & TERRAIN):
                self.say(
                    "For geological evidence requests, use Find data. "
                    "Acquisition requires your approval."
                )
                return
            if kind == "Manual" and not roles:
                self.say("Enter a terrain or aerial imagery request, or use Find data.")
                return
            self.steps.clear()
            self.results.clear()
            self.folder = None
            self.controls()
            if kind == "Manual":
                self.install_plan(default_steps(bool(summary["automaticPair"])), sources)
                return
            if kind == "ChatGPT" and not PERSONAL_BUILD:
                raise ValueError(self.hint.text())
            if not prompt:
                raise ValueError("Describe the workflow first.")
            if kind == "Ollama" and not self.ollama_local.isChecked():
                raise ValueError("Confirm Ollama cloud features are disabled in AI settings.")
            if kind in self.ports and not self.models[kind]:
                raise ValueError("Detect an installed local model in AI settings.")
            if kind in CLOUD_PROVIDERS and not (self.models[kind] and self.api_key):
                raise ValueError(
                    "Set an API model and your own session API key in Connection settings."
                )
            cid = self.account.currentData()
            if kind == "ChatGPT" and not cid:
                raise ValueError("Continue with ChatGPT first.")
            content = message(
                prompt, summary if self.share.isChecked() else None, list(self.history)
            )
            destination = (
                f"127.0.0.1:{self.ports[kind]}" if kind in self.ports else cloud_destination(kind)
            )
            if not self.review_inference(kind, destination, prompt, content):
                return
            self.say("You · " + prompt)
            model = self.models[kind]
            if kind == "ChatGPT" and not model:

                def choose(models):
                    slugs = [m["slug"] for m in models["models"] if m.get("visibility") == "list"]
                    if not slugs:
                        raise ValueError("No eligible models for this registration.")
                    choice, ok = QInputDialog.getItem(
                        self, "ChatGPT plan", "Account model", slugs, 0, False
                    )
                    if ok:
                        self.models[kind] = choice
                        self.infer(kind, choice, content, sources, cid)

                self.start_job(
                    "List account models",
                    lambda _: request(API + "/models", token=self.accounts.access(cid)),
                    choose,
                )
            else:
                self.infer(kind, model, content, sources, cid)
        except Exception as exc:
            self.say(str(exc))

    def infer(self, kind, model, content, sources, cid):
        port, api_key = self.ports.get(kind), self._session_keys.get(kind)

        def work(_):
            if port:
                return local_plan(kind, port, model, content)
            token = self.accounts.access(cid) if kind == "ChatGPT" else api_key
            return cloud_plan(kind, model, token, content)

        self.start_job(
            "Plan GroundSurf workflow", work, lambda steps: self.install_plan(steps, sources)
        )

    def install_plan(self, steps, sources):
        self.steps = enforce_inspection(self.prompt.text(), steps)
        self.say(describe_steps(self.steps))
        if any(s in self.steps for s in ("discover_data", "acquire_landscape")):
            self.say(sources)
        self.controls()

    def edit_plan(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Edit workflow steps")
        layout = QVBoxLayout(dlg)
        lst = QListWidget()
        lst.setDragDropMode(lst.InternalMove)
        layout.addWidget(QLabel("Drag to reorder. Select a step to remove it."))
        layout.addWidget(lst)
        for s in self.steps:
            lst.addItem(TOOLS[s]["title"])
            lst.item(lst.count() - 1).setData(Qt.ItemDataRole.UserRole, s)
        choices = QComboBox()
        for s, t in TOOLS.items():
            choices.addItem(t["title"], s)
        layout.addWidget(choices)

        def add():
            lst.addItem(choices.currentText())
            lst.item(lst.count() - 1).setData(Qt.ItemDataRole.UserRole, choices.currentData())

        for label, action in [
            ("Add step", add),
            ("Remove selected", lambda: lst.takeItem(lst.currentRow())),
        ]:
            b = QPushButton(label)
            b.clicked.connect(action)
            layout.addWidget(b)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if dlg.exec():
            try:
                self.install_plan(
                    [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())],
                    snapshot(self.connect)[1],
                )
            except Exception as exc:
                self.say(str(exc))

    def execute_plan(self):
        if self.running or self.job or self.waiting or not self.steps:
            return
        try:
            _, sources, key = snapshot(self.connect)
            if key != self.key:
                raise ValueError("The project or area changed. Review a fresh workflow.")
            enforce_inspection(self.prompt.text(), self.steps)
            details = describe_steps(self.steps)
            if "acquire_landscape" in self.steps:
                details += "\n\n" + sources
            if not self.ask("Execute reviewed steps?", details):
                return
            self.history = (
                self.history + [dict(request=self.prompt.text().strip(), steps=list(self.steps))]
            )[-3:]
            self.running = True
            self.controls()
            self.advance()
        except Exception as exc:
            self.say(str(exc))

    def record(self, step, status, detail):
        self.results.append(dict(version="1.0", tool=step, status=status, detail=detail))
        self.say(f"{TOOLS[step]['title']} · {status}\n{detail}")

    def advance(self):
        if not self.running or not self.steps or self.closed:
            self.running = False
            self.controls()
            return
        step = self.steps[0]
        try:
            summary, sources, key = snapshot(self.connect)
            if key != self.key:
                raise ValueError("Project context changed. Review a fresh workflow.")
            if step == "acquire_landscape":
                if self.connect.task:
                    raise ValueError("Another landscape task is running.")
                if not summary["automaticPair"]:
                    raise ValueError(
                        "No verified automatic pair here. Edit this step to Prepare from local layers."
                    )
                self.connect.download_area(assistant_review=True)
                self.waiting = self.connect.task
                if self.waiting:
                    self.say("Acquisition queued. Progress is available in the QGIS task manager.")
                    return
                raise InterruptedError(
                    self.connect.report.toPlainText() or "Acquisition was not started."
                )
            if step in ("inspect_project", "inspect_layers"):
                detail = json.dumps(
                    summary if step == "inspect_project" else summary["layers"], ensure_ascii=False
                )
            elif step == "define_area":
                detail = f"{summary['areaMode']} · WGS 84 bounds {summary['extentWgs84']}"
            elif step == "discover_data":
                detail = sources
            elif step in ("validate_transfer_package", "open_studio"):
                self.folder = self.folder or self.connect.pick()
                if not self.folder:
                    raise InterruptedError("No transfer selected.")
                manifest = validate(self.folder)
                detail = (
                    f"Validated {manifest['terrainRole']} · {manifest['verticalDatum']} · "
                    f"{manifest['grid']['dimensions']}"
                )
                if step == "open_studio":
                    if not self.connect.studio(folder=self.folder):
                        raise InterruptedError(
                            "Studio was not opened. Check the Connect dock or select a trusted application."
                        )
                    detail = (
                        "Studio opened. Choose Import transfer folder and select " + self.folder
                    )
            else:
                detail = self.processing_step(step)
            self.record(step, "handoff" if step == "open_studio" else "completed", detail)
            self.steps.pop(0)
            QTimer.singleShot(0, self.advance)
        except Exception as exc:
            self.running = False
            self.record(
                step, "cancelled" if isinstance(exc, InterruptedError) else "failed", str(exc)
            )
            self.controls()

    def processing_step(self, step):
        from .provider import AREA

        params = {}
        if step in AREA:
            geom, crs, _ = self.connect.area()
            # Bind the actual polygon, including multipart areas and buffer, to the native dialog.
            geom = QgsGeometry(geom)
            geom.convertToMultiType()
            layer = QgsVectorLayer("MultiPolygon", "Reviewed area", "memory")
            layer.setCrs(crs)
            f = QgsFeature()
            f.setGeometry(geom)
            layer.dataProvider().addFeatures([f])
            layer.updateExtents()
            params["POLYGON"] = layer
            if crs.isValid() and not crs.isGeographic():
                params["CRS"] = crs
            if step != "prepare_vectors":
                params["STEP"] = self.connect.spacing.value()
        result = processing.execAlgorithmDialog("groundsurf:" + step, params)
        if not result or "REPORT" not in result:
            raise InterruptedError("Processing closed without a completed result.")
        report = json.loads(result["REPORT"])
        if step == "create_transfer_package":
            validate(result["OUTPUT"])
            self.folder = result["OUTPUT"]
            return "Transfer created and validated."
        if step in ("prepare_dem", "prepare_imagery", "align_rasters"):
            open_tif(result["OUTPUT"])
        if (
            step == "prepare_vectors"
            and not QgsVectorLayer(result["OUTPUT"], "Evidence", "ogr").isValid()
        ):
            raise ValueError("Prepared vector output could not be opened.")
        return json.dumps(report, ensure_ascii=False)[:2000]

    def acquired(self, ok, folder, error):
        if not self.waiting:
            return
        cancelled = self.waiting.isCanceled()
        self.waiting = None
        if not self.running:
            self.controls()
            return
        try:
            if not ok or cancelled:
                raise ValueError(error or "Acquisition stopped.")
            validate(folder)
            self.folder = folder
            self.record(
                self.steps.pop(0), "completed", "Prepared and validated the terrain and imagery."
            )
            QTimer.singleShot(0, self.advance)
        except Exception as exc:
            self.running = False
            self.record(self.steps[0], "cancelled" if cancelled else "failed", str(exc))
            self.controls()

    def stop(self):
        if hasattr(self, "setup_poll"):
            self.setup_poll.stop()
        if self.job:
            self.job.cancel()
        if self.waiting:
            self.waiting.cancel()
        if self.running and self.steps:
            self.record(
                self.steps[0], "cancelled", "Stopped the workflow. Completed outputs are retained."
            )
        self.running = False
        self.controls()

    def shutdown(self):
        self.closed = True
        self.setup_poll.stop()
        self.project.cleared.disconnect(self.clear_project)
        self.stop()
        if self.job:
            self.job.done = None
        self._session_keys.clear()
