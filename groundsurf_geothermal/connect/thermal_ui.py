"""Optional controls inside the existing assistant; all calculation is local."""
import json
from pathlib import Path
import shutil
from qgis.core import QgsSettings
from qgis.PyQt.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                                QFileDialog, QFormLayout, QLabel, QPlainTextEdit, QVBoxLayout)
from ..core import create_session
from ..core.contracts import CAPABILITY, INPUTS, read_record, validate_request
from ..core.thermal import TrustedThermal
from .scientific_intentions import scope


def edit_parameters(parent, request):
    dialog = QDialog(parent)
    dialog.setWindowTitle('Thermal screening assumptions')
    layout = QVBoxLayout(dialog)
    note = QLabel('Review the imported assumptions. Changes are recorded as user-entered assumptions.\n'
                  'Active length and geological profiles stay bound to the reviewed Studio export.')
    note.setWordWrap(True); layout.addWidget(note)
    form = QFormLayout(); layout.addLayout(form)
    fields = {}
    specs = {'drilledDepth': ('Drilled depth (m)', request['inputs']['depth'], 250),
             'radius': ('Borehole radius (m)', .04, .2), 'rb': ('Borehole resistance (m K/W)', .02, .5),
             't0': ('Undisturbed temperature (°C)', -5, 35), 'power': ('Delivered heating load (kW)', .1, 100),
             'cop': ('Assumed constant COP', 1.01, 10), 'days': ('Constant pulse duration (days)', 1, 180)}
    form.addRow('Active length (m)', QLabel(str(request['inputs']['depth'])))
    for k, (label, low, high) in specs.items():
        field = QDoubleSpinBox(); field.setRange(low, high); field.setDecimals(6)
        field.setValue(request['inputs'][k]); fields[k] = field; form.addRow(label, field)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    result = json.loads(json.dumps(request))
    for k, field in fields.items():
        if field.value() != request['inputs'][k]:
            result['inputs'][k] = field.value()
            result['evidence'][k] = dict(origin='assumed', source='User-entered assumption in Connector thermal screening review')
    return result


def review_dialog(parent, review):
    p = review['plan']; q = p['request']
    dialog = QDialog(parent); dialog.setWindowTitle('Review thermal screening')
    dialog.resize(820, 620); layout = QVBoxLayout(dialog)
    n = len(q['ensemble']['members'])
    message = (f"{'Synthetic example' if q['synthetic'] else 'User-supplied evidence'} · {n} retained members · "
               f"{q['inputs']['depth']:g} m active length · {q['inputs']['power']:g} kW heating load · "
               f"{q['inputs']['days']:g} day pulse.\n"
               'Thermal calculates each profile locally. Results describe the supplied property ensemble.\n'
               'No annual performance, site probability, professional design or regulatory compliance is established.')
    label = QLabel(message); label.setWordWrap(True); layout.addWidget(label)
    detail = QPlainTextEdit(); detail.setReadOnly(True)
    detail.setPlainText(json.dumps(p, indent=2, ensure_ascii=False)); layout.addWidget(detail)
    check = QCheckBox('I reviewed these inputs, evidence, methods and screening limitations.')
    layout.addWidget(check)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    approve = buttons.button(QDialogButtonBox.StandardButton.Ok)
    approve.setText('Approve and calculate'); approve.setEnabled(False)
    check.toggled.connect(approve.setEnabled)
    buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted and check.isChecked()


def begin(assistant):
    if assistant.job or assistant.running or assistant.waiting:
        return
    c = assistant.connect
    fingerprint = scope(c)
    selected, _ = QFileDialog.getOpenFileName(c.dock, 'Select reviewed Studio thermal profiles (Studio > Uncertainty > Project simulation ensembles > Export thermal profiles)', '',
                                             'Thermal profiles (*.gsthermal *.json)')
    if not selected:
        return
    path = Path(selected)
    with path.open('rb') as stream:
        raw = stream.read(1048577)
    q = edit_parameters(c.dock, validate_request(read_record(raw)))
    if q is None:
        return
    settings = QgsSettings()
    directory = settings.value('GroundSurf/science/thermalDirectory', '', type=str)
    if not directory or not Path(directory).is_dir():
        directory = QFileDialog.getExistingDirectory(c.dock, 'Select pinned Thermal 0.2.0 headless screening folder (thermal-connector093-science)')
    if not directory:
        return
    node = shutil.which('node')
    if not node:
        assistant.say('This optional workflow needs the existing Node.js runtime. No software was installed.')
        return
    if not assistant.ask('Use this trusted local Thermal engine?',
                         f"Engine folder: {directory}\nNode runtime: {node}\n"
                         "Connector verifies and stages the pinned sources. Only select a trusted "
                         "local executable environment. This is not a security sandbox. Continue?"):
        return
    engine = TrustedThermal(directory, node)
    settings.setValue('GroundSurf/science/thermalDirectory', str(engine.directory))
    folder = c.new_transfer_folder('Scientific-thermal-screening')
    (folder / "source.gsthermal").write_bytes(raw)
    q["origin"] = dict(application="QGIS Connector", workspaceId=c.investigation.data.id)
    ops, authority = create_session(engine, folder)

    def unchanged():
        with path.open('rb') as stream:
            current = stream.read(1048577)
        if current != raw or scope(c) != fingerprint:
            raise ValueError('Selected evidence or project changed. Prepare and review again.')

    def reviewed(review):
        unchanged()
        if not review_dialog(c.dock, review):
            authority.decline(review['reviewId'])
            assistant.say('Thermal review declined. No calculation performed.')
            return
        unchanged()
        authority.approve(review['reviewId'], review['digest'])

        def completed(record):
            if record['state'] != 'completed':
                assistant.say('Thermal screening ' + record['state'] + ': ' + record.get('error', '') +
                              '\nWorkflow record: ' + record['recordPath'])
                return
            try:
                from .scientific_exchange import register_completed
                linked = register_completed(c.investigation, record['recordPath'],
                                            record['origin']['workspaceId'])
                if linked:
                    assistant.say('Result and assumptions recorded in this scientific investigation.')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                assistant.say('Calculation is saved, but its investigation link needs attention: ' + str(exc))
            s = record['summary']
            assistant.say(f"Thermal screening · {s['count']} retained members.\n"
                          f"End-of-pulse mean fluid temperature across members: {s['minimum']:.2f} to {s['maximum']:.2f} °C; "
                          f"member average {s['mean']:.2f} °C.\n"
                          + ('One member cannot establish uncertainty.\n' if s['singleMember'] else '')
                          + ('Synthetic example. ' if s['synthetic'] else '') + s['interpretation']
                          + '\nReproducible result: ' + record['recordPath'])
        assistant.start_job('Calculate reviewed thermal screening',
                            lambda cancel: ops.execute(review['reviewId'], review['digest'], cancel), completed,
                            lambda error: assistant.say('Workflow records, including incomplete status, are in: ' + str(folder)))

    assistant.start_job('Validate thermal evidence and parameters',
                        lambda cancel: ops.prepare(CAPABILITY, q, cancel), reviewed)
