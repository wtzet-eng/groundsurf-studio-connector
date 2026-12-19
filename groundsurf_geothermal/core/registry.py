"""One passive catalogue, with explicit execution boundaries per host."""
import json
import re
from pathlib import Path
from .contracts import CAPABILITY, SCHEMA, UNITS
from . import seasonal

LIMITATIONS = [
    'Preliminary screening only; not professional design, sizing or regulatory compliance.',
    'Fixed geological geometry; only the supplied thermal-property variation is compared.',
    'Thickness-weighted homogeneous properties are a screening approximation, not a layered BHE solution.',
    'One isolated vertical borehole and one constant heating pulse; no borefield interference or annual forecast.',
    'The retained ensemble is not proof of site probabilities or adequate uncertainty sampling.',
    'Source and measured-status declarations are retained, not independently authenticated.',
]


def catalogue(thermal=None):
    legacy = json.loads((Path(__file__).parents[1] / 'connect/scientific_capabilities.json').read_text())
    thermal_state = 'unavailable'
    if thermal and getattr(thermal,"capability",CAPABILITY)==CAPABILITY:
        try:
            thermal_state = 'experimental' if thermal.identity() == thermal._identity else 'awaiting-validation'
        except (ValueError, OSError):
            thermal_state = 'awaiting-validation'
    entries = []
    for c in legacy['capabilities']:
        entries.append(dict(id=c['id'], purpose=c['purpose'], application=c['application'],
                            state='available', installed=None, headless=False,
                            inputSchema=c['inputs'], outputSchema=c['outputs'],
                            requiredEvidence=c['preconditions'], units=c['units'],
                            crs='Existing host validator', assumptions=c['assumptions'], limitations=[c['limitations']],
                            softwareVersion=str(c['version']), methodReferences=['Existing Connector groundsurf-science/1'],
                            validation=c['validation'], computationalRequirements=c['cost'],
                            licence='Host application terms; no engine redistributed',
                            approvalRequired=True, execution='Existing reviewed host UI', cancellation='Host control'))
    entries.append(dict(
        id=CAPABILITY, purpose='Compare retained Studio thermal-property profiles with the existing Thermal pulse engine',
        application='GroundSurf Thermal', state=thermal_state, installed=bool(thermal and getattr(thermal,'capability',CAPABILITY)==CAPABILITY),
        headless=True, inputSchema=SCHEMA, outputSchema='groundsurf.science.result.v1',
        requiredEvidence=['Retained identified members', 'Complete depth profiles', 'Sourced properties and load assumptions'],
        units=UNITS, crs='ETRS89/WGS84 UTM metres, declared vertical datum; no transformation',
        assumptions=['Arithmetic thickness-weighted k and volumetric heat capacity', 'Constant load and COP'],
        limitations=LIMITATIONS, softwareVersion='Thermal 0.2.0 plus pinned headless adapter 1',
        methodReferences=['Thermal README: isolated-ils-pulse-v1', 'https://doi.org/10.3390/en13164273'],
        validation='Strict schema, per-member engine domain checks, pinned source files, exact reviewed digest',
        computationalRequirements=dict(runtime='Existing Node.js; no added Python dependency',
                                       maxMembers=32, maxIntervalsPerMember=100, maxInputBytes=1048576, timeoutSeconds=15),
        licence='Separate GroundSurf Thermal research preview; redistribution licence not established here',
        approvalRequired=True, execution='TrustedThermal.call: fixed headless JSON protocol',
        cancellation='Cancel active child process; preserve incomplete status; approval consumed',
    ))
    entries.append(dict(
        id='studio.thermal-profile.export.v1', purpose='Extract retained property profiles along a vertical borehole',
        application='GroundSurf Studio', state='experimental', installed=None, headless=True,
        inputSchema='Typed GeologicalGrid, retained Ensemble, capacity property and declared reference frame',
        outputSchema=SCHEMA, requiredEvidence=['Current grid and complete informed member coverage'],
        units=UNITS, crs='Original projected metre grid and declared datum',
        assumptions=['Cell-constant properties; vertical borehole; fixed geometry'],
        limitations=['Studio interactive export and typed adapter; a reviewed logged collar and explicit assumed homogeneous heat capacity; no automatic assistant execution or thermal calculation in Studio'],
        softwareVersion='Studio 0.12.0-preview.2.7 plus adapter 1', methodReferences=['cartesian-cell-centre-v1', 'propertyEnsemble.ts'],
        validation='Grid identity, member digest and seed, mask and interval coverage checks',
        computationalRequirements='Existing Studio runtime; max 32 members, 100 vertical cells',
        licence='Separate proprietary Studio; no code bundled in Connector', approvalRequired=True,
        execution='Studio interactive export via exportThermalEnsemble; not a Connector executor', cancellation='Between retained members',
    ))
    seasonal_state='unavailable'
    if getattr(thermal,'capability',None)==seasonal.CAPABILITY:
        try:
            seasonal_state='experimental' if thermal.identity()==thermal._identity else 'awaiting-validation'
        except (ValueError,OSError):
            seasonal_state='awaiting-validation'
    entries.append(dict(id=seasonal.CAPABILITY,
        purpose='Compare alternative seasonal borefields across the same retained geological members',
        application='GroundSurf Thermal',state=seasonal_state,
        installed=getattr(thermal,'capability',None)==seasonal.CAPABILITY,headless=True,
        inputSchema='Studio groundsurf.thermal.ensemble.v1 plus Thermal robust settings and host context',
        outputSchema='groundsurf.thermal.robust-result.v1 inside groundsurf.science.result.v1',
        requiredEvidence=['Retained conductivity ensemble','Reviewed seasonal demand and borefield alternatives','Explicit temperature and cost criteria'],
        units=UNITS,crs='Original Studio UTM frame; identical representative profiles, no new coordinates',
        assumptions=['Shared homogeneous effective properties','Repeated annual demand'],limitations=seasonal.LIMITATIONS,
        softwareVersion='Thermal 0.5.1 pinned source; pygfunction 2.3.1',
        methodReferences=['Existing Thermal robust.js, ensemble.js, fls.js, simulate.py'],
        validation='Existing Thermal plan and result validators; source checksums, runtime version checks, one-use host review',
        computationalRequirements=dict(maxJobs=seasonal.MAX_JOBS,maxYears=seasonal.MAX_YEARS,maxBoreholes=seasonal.MAX_HOLES,
                                       totalSeconds=seasonal.TOTAL_SECONDS),
        licence='Separate local Thermal engine; no engine code redistributed',
        approvalRequired=True,execution='TrustedSeasonal.prepare/execute through reviewed session',
        cancellation='Terminate active child process; no partial ranking; record incomplete status'))
    from .navigation_registry import extend
    return dict(protocol='groundsurf.capabilities.v1', capabilities=extend(entries))


PROPOSAL_TOOL = dict(name='propose_scientific_capability', parameters=dict(
    type='object', additionalProperties=False,
    properties=dict(capability=dict(type='string', enum=[CAPABILITY, seasonal.CAPABILITY, 'unsupported'])), required=['capability']))


def parse_proposal(value):
    if type(value) is not dict or set(value) != {'capability'} or value['capability'] not in [CAPABILITY, seasonal.CAPABILITY, 'unsupported']:
        raise ValueError('Providers may select a capability only; approval, paths and commands are forbidden.')
    return value['capability']


def propose(intention):
    if type(intention) is not str or not intention.strip() or len(intention) > 4000:
        raise ValueError('Enter a scientific question of 1–4,000 characters.')
    q = intention.strip().lower()
    patterns = [
        r'(compare|screen|evaluate|assess) (the )?(geological |geology |thermal.property )?(uncertainty|ensemble|realisations|realizations)(.*)(geothermal|heat pump|thermal)(.*)',
        r'how (does|do|would|will) (.*)(uncertainty|uncertain)(.*)(geolog|ground)(.*)(geothermal|heat pump)(.*)',
    ]
    if not re.search(r"\b(don't|do not|never|cancel)\b",q) and (
            re.search(r'\b(compare|assess|evaluate)\b',q) and
            re.search(r'\b(borefield|borefields|borehole field|borehole fields)\b',q) and
            re.search(r'\b(alternative|alternatives|design|designs|uncertainty|robustness|seasonal)\b',q)):
        return dict(capability=seasonal.CAPABILITY,
                    required=['Original Studio profiles','Reviewed Thermal seasonal settings','Validated local Thermal runtime'],
                    state='proposal-only',explanation='Select and review the exact paired comparison before any calculation.')
    supported = not re.search(r"\b(don't|do not|never|cancel)\b", q) and any(re.fullmatch(p, q) for p in patterns)
    return dict(capability=CAPABILITY if supported else 'unsupported',
                required=['Reviewed Studio thermal-profile ensemble', 'Thermal engine connection'] if supported else [],
                state='proposal-only', explanation='Select and review inputs before any calculation.' if supported else
                'No supported executable workflow matched. Manual capability selection remains available.')
