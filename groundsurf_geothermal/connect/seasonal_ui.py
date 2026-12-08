"""Existing Connector assistant host for reviewed seasonal borefield comparison."""
import json
from pathlib import Path
import shutil
from qgis.core import QgsSettings
from qgis.PyQt.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
                                QLabel, QPlainTextEdit, QVBoxLayout)
from ..core import create_session
from ..core.contracts import read_record
from ..core.seasonal import CAPABILITY, TrustedSeasonal, read_bounded, validate_input
from .scientific_intentions import scope


def review_dialog(parent, review):
    p=review['plan']
    q=p['request']['ensemble']
    plan=p['calculation']
    dialog=QDialog(parent)
    dialog.setWindowTitle('Review seasonal borefield comparison')
    dialog.resize(850,650)
    layout=QVBoxLayout(dialog)
    label=QLabel(f"{'Synthetic example' if q['synthetic'] else 'User-supplied site model'} · "
                 f"{len(plan['designs'])} alternatives × {len(q['ensemble']['members'])} retained members · "
                 f"{len(plan['jobs'])} local simulations.\n"
                 f"Studio profile: {q['borehole']['id']} · {q['frame']['crs']} · {q['frame']['verticalDatum']}\n"
                 f"{plan['jobs'][0]['request']['years']} years · temperature limits "
                 f"{plan['comparison']['low']:g} to {plan['comparison']['high']:g} °C · "
                 f"required empirical frequency {plan['settings']['requiredPercent']}%.\n"
                 "Check the actual monthly demand, borefield geometry, costs, representative-profile assumption "
                 "and source classifications. No site probability, professional design or compliance is established.")
    label.setWordWrap(True)
    layout.addWidget(label)
    details=QPlainTextEdit()
    details.setReadOnly(True)
    details.setPlainText(json.dumps(p,indent=2,ensure_ascii=False))
    layout.addWidget(details)
    check=QCheckBox('I reviewed the exact paired comparison, assumptions and limitations.')
    layout.addWidget(check)
    buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
    approve=buttons.button(QDialogButtonBox.StandardButton.Ok)
    approve.setText('Approve and compare')
    approve.setEnabled(False)
    check.toggled.connect(approve.setEnabled)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog.exec()==QDialog.DialogCode.Accepted and check.isChecked()


def begin(assistant):
    if assistant.job or assistant.running or assistant.waiting:
        return
    c=assistant.connect
    fingerprint=scope(c)
    source,_=QFileDialog.getOpenFileName(c.dock,'Select Thermal comparison package or Studio profiles','',
                                        'GroundSurf comparison or profiles (*.gsseasonal *.gsthermal *.json)')
    if not source: return
    source_path=Path(source)
    raw=read_bounded(source_path,1048576)
    payload=read_record(raw)
    settings_path=None
    settings_raw=None
    if isinstance(payload,dict) and payload.get('schema')=='groundsurf.thermal.connector-comparison.v1':
        from ..core.contracts import exact
        exact(payload,['schema','ensemble','settings'])
        ensemble,parameters=payload['ensemble'],payload['settings']
    else:
        selected,_=QFileDialog.getOpenFileName(c.dock,'Select Thermal seasonal comparison settings','',
                                               'Thermal comparison settings (*.json)')
        if not selected: return
        settings_path=Path(selected)
        settings_raw=read_bounded(settings_path,1048576)
        ensemble,parameters=payload,read_record(settings_raw)
    request=validate_input(dict(ensemble=ensemble,settings=parameters,
                                origin=dict(application='QGIS Connector',workspaceId=c.investigation.data.id)))
    settings=QgsSettings()
    directory=settings.value('GroundSurf/science/seasonalDirectory','',type=str)
    if not directory or not Path(directory).is_dir():
        directory=QFileDialog.getExistingDirectory(c.dock,'Select trusted Thermal 0.5.1 folder with existing .venv')
    if not directory: return
    node=shutil.which('node')
    if not node:
        assistant.say('Existing Node.js and the validated Thermal Python environment are required. No installation was attempted.')
        return
    if not assistant.ask('Use this local Thermal engine?',
                         f'Engine folder: {directory}\nNode runtime: {node}\nConnector will verify the pinned Thermal 0.5.1 source files and dependency versions, then run the '
                         'selected trusted local Python environment and Node.js. This is not a security sandbox. '
                         'No files or prompts will be sent to a service. Continue?'):
        return
    folder=c.new_transfer_folder('Scientific-seasonal-comparison')
    if settings_path is None:
        (folder/'source.gsseasonal').write_bytes(raw)
    else:
        (folder/'source.gsthermal').write_bytes(raw)
        (folder/'seasonal-settings.json').write_bytes(settings_raw)

    def unchanged():
        if (scope(c)!=fingerprint or read_bounded(source_path,1048576)!=raw
                or (settings_path is not None and read_bounded(settings_path,1048576)!=settings_raw)):
            raise ValueError('Selected evidence, settings or investigation changed. Prepare and review again.')

    def prepare(cancel):
        engine=TrustedSeasonal(directory,node)
        ops,authority=create_session(engine,folder)
        return ops,authority,ops.prepare(CAPABILITY,request,cancel)

    def reviewed(value):
        ops,authority,review=value
        unchanged()
        settings.setValue('GroundSurf/science/seasonalDirectory',str(Path(directory).resolve()))
        if not review_dialog(c.dock,review):
            authority.decline(review['reviewId'])
            assistant.say('Seasonal comparison declined. No simulation performed.')
            return
        unchanged()
        authority.approve(review['reviewId'],review['digest'])

        def completed(record):
            if record['state']!='completed':
                assistant.say('Seasonal comparison '+record['state']+': '+record.get('error','')+
                              '\nNo complete ranking accepted. Record: '+record['recordPath'])
                return
            try:
                from .scientific_exchange import register_completed
                linked = register_completed(c.investigation, record['recordPath'],
                                            record['origin']['workspaceId'])
                if linked:
                    assistant.say('Result and assumptions recorded in this scientific investigation.')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                assistant.say('Calculation is saved, but its investigation link needs attention: ' + str(exc))
            s=record['summary']
            csv=folder/'comparison.csv'
            with csv.open('x',encoding='utf8') as stream:
                stream.write(record['result']['csv'])
            lines=[f"{'Synthetic example · ' if s['synthetic'] else ''}Seasonal comparison: {s['jobs']} completed jobs."]
            for row in s['alternatives']:
                lines.append(f"Alternative {row['id']}: {row['boreholes']} boreholes · {row['drilledM']:g} m drilling · "
                             f"{row['withinCount']}/{row['total']} members within reviewed limits · "
                             f"{row['cost']:,.0f} {s['currency']} assumed drilling cost.")
            best=s['lowestCostAmongEligible']
            lines.append('Lowest assumed cost among eligible tested alternatives: '+str(best) if best is not None
                         else 'No tested alternative met the reviewed frequency criterion.')
            lines.append(s['interpretation'])
            if scope(c)!=fingerprint:
                lines.append('The active QGIS investigation changed during calculation. The result remains associated with the original recorded investigation; not attached to the current one.')
            lines.append('Reproducible result: '+record['recordPath']+'\nCSV: '+str(csv))
            assistant.say('\n'.join(lines))

        assistant.start_job('Run reviewed seasonal borefield comparison',
                            lambda cancel:ops.execute(review['reviewId'],review['digest'],cancel),completed,
                            lambda error:assistant.say('Workflow records: '+str(folder)))

    assistant.start_job('Validate seasonal comparison and local engine',prepare,reviewed)
