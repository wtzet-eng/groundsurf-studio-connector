"""Read native specialist snapshots. Numerical interpretation belongs to the originating host."""
from ..contracts import canonical, exact, identity, number
from .safe import checksum, decode, ident, label, MB, require

PROTOCOL = 'groundsurf.specialist.review.v1'
VERSIONS = {'hydro':'0.1.92', 'slope':'S0.5.6', 'gpr':'1.0.0-beta.2', 'seismic':'2.9.2-public-preview.1'}
GUIDE = {
    'hydro':'In Hydro, open a model reference. Select a layer and date, then choose Connector.',
    'slope':'In Slope Stability, select a Limit equilibrium trial and method, then choose Connector.',
    'gpr':'In GPR Processing, review the current line timing and local geometry, then choose Connector.',
    'seismic':'In Seismic, link all files, select all evidence and choose Connector for survey quality checks.'
}
TUTORIAL = '4b7728dcf480c2e3d35902e5ac6e6a37e539f682de096d375bc84162b8cb0311'  # pragma: allowlist secret
METHODS = {'ordinary':'Fellenius','bishop':'Simplified Bishop','janbu':'Simplified Janbu',
           'corrected':'Corrected Janbu','spencer':'Spencer','mp':'Morgenstern–Price'}


def whole(value, lo=0, hi=50000):
    require(type(value) is int and lo<=value<=hi, 'Unexpected count or index.')
    return value


def hydro(d):
    exact(d, 'schema title crs datum units layer dateLabel layerIndex timeIndex elapsedDays activeCells '
             'minimumHeadM maximumHeadM provenance assumptions sourceStatus manifestSha256 arraysSha256'.split())
    require(d['schema']=='groundsurf.hydro.head-range.v1' and
            d['units']==dict(length='m',time='day',conductivity='m/day',head='m'), 'Unknown Hydro units or version.')
    for k in ['title','crs','datum','layer','dateLabel','provenance','sourceStatus']:
        label(d[k],1500)
    require(type(d['assumptions']) is list and len(d['assumptions'])<=32, 'Missing model assumptions.')
    for a in d['assumptions']:
        label(a)
    for k in ('manifestSha256','arraysSha256'):
        identity(d[k])
    whole(d['activeCells'],1)
    whole(d['layerIndex'],0,99)
    whole(d['timeIndex'],0,999)
    number(d['elapsedDays'],0,1e15)
    lo,hi=d['minimumHeadM'],d['maximumHeadM']
    number(lo,-1e20,1e20)
    number(hi,lo,1e20)
    return ('Hydro · modelled hydraulic head',
            f"{d['layer']} · {d['dateLabel']} · {d['activeCells']} active cells. "
            f"{lo:.7g} to {hi:.7g} m · {d['datum']} · {d['crs']}. "
            f"{d['provenance']} A model output cannot establish a measured water depth.")


def slope(d):
    exact(d,['schema','section','settings','results','limitations'])
    s=d['section']
    exact(s,'schema frame application purpose pressureModel stabilityResult evidence strengthUnits id '
            'baseline current saved geometry vsBaseline'.split())
    ident(s['id'])
    require(d['schema']=='groundsurf.slope.unified.preview.v1' and s['schema']=='groundsurf.slope.section.v1'
            and s['frame']==dict(length='m',area='m²',vertical='local zero, positive up',line='A to B',crs=None)
            and s['strengthUnits']==dict(c='kPa',phi='deg',gamma='kN/m³'), 'Unexpected section units or version.')
    label(d['limitations'])
    settings=d['settings']
    exact(settings,'kind entry exit sag divisions bed seamEntry start end seamExit shape pressure selected'.split())
    require(settings['kind'] in ('circle','seam') and settings['pressure'] in ('zero','water') and
            settings['selected'] in METHODS and settings['shape'] in ('constant','half-sine'), 'Unknown trial settings.')
    whole(settings['divisions'],8,160)
    whole(settings['bed'],1,7)
    for k in ('entry','exit','sag','seamEntry','start','end','seamExit'):
        number(settings[k],-1e6,1e6)
    require([x['pressure'] for x in d['results']]==['zero','water'], 'Both pressure cases are required.')
    selected=settings['selected']
    parts=[]
    for group in d['results']:
        exact(group,['pressure','slices','methods'])
        if group['slices'] is not None:
            whole(group['slices'],1,4096)
        require([r['id'] for r in group['methods']]==list(METHODS),'Incomplete slice comparison.')
        for r in group['methods']:
            exact(r,['id','factor','status','note'])
            require(r['status'] in ('calculated','flagged','excluded','not applicable') and
                    type(r['note']) is str, 'Unknown trial status.')
            if r['status'] in ('calculated','flagged'):
                number(r['factor'],0,1e8)
            else:
                require(r['factor'] is None, 'Excluded method cannot carry a trial factor.')
            if r['note'] or r['status']=='flagged':
                label(r['note'])
            if r['id']==selected:
                require(group['pressure']!=settings['pressure'] or r['factor'] is not None,
                        'The selected method has no result.')
                f='' if r['factor'] is None else f" {r['factor']:.5g}"
                name='Zero pressure' if group['pressure']=='zero' else 'Assumed water line'
                parts.append((f"{name}{f} ({r['status']}) "+r['note']).strip())
    return ('Slope Stability · '+METHODS[selected],
            ' · '.join(parts)+'. Dimensionless trial factors on a local section. No site safety or design conclusion.')


def gpr(d):
    exact(d,['format','geometry','lines','surveyVelocity','segySha256'])
    require(d['format']=='groundsurf-gpr-review-v1' and d['geometry']=='Local metre grid; not a geographical CRS'
            and type(d['lines']) is list and len(d['lines'])==1,'Expected a single local GPR line.')
    identity(d['segySha256'])
    line=d['lines'][0]
    exact(line,'name x y signedTraceSpacing_m traceCount sampleCount sampleInterval_ms timingReviewed '
               'timingBasis reviewNote geometryBasis processing processingRecipe source velocityFit'.split())
    for k in ('name','timingBasis','geometryBasis','processing','reviewNote'):
        label(line[k],1500)
    synthetic=line['source'].get('synthetic',False)
    require(type(synthetic) is bool and line['timingReviewed'] is True and
            (synthetic or 'synthetic' not in (line['timingBasis'],line['geometryBasis'])),
            'Review timing, source type and geometry.')
    for k in ('x','y','signedTraceSpacing_m'):
        number(line[k],-1e8,1e8)
    require(line['signedTraceSpacing_m']!=0,'Missing trace spacing.')
    whole(line['traceCount'],1,1000000)
    whole(line['sampleCount'],1,65535)
    number(line['sampleInterval_ms'],1e-15,1e6)
    speed=''
    if line['velocityFit'] is not None:
        fit=line['velocityFit']
        number(fit['v'],1e-12,.299792458)
        require(type(fit['picks']) is list and len(fit['picks'])>=3 and
                fit['title']==line['name'] and fit['recipe']==line['processing'],'Review the fit and its input line.')
        speed=f" Trial fit {fit['v']:.6g} m/ns."
    if d['surveyVelocity'] is not None:
        number(d['surveyVelocity']['value_m_per_ns'],1e-12,.299792458)
    return ('GPR · '+('synthetic example' if synthetic else 'reviewed line'),
            f"{line['name']} · {line['traceCount']} traces × {line['sampleCount']} samples · "
            f"{line['sampleInterval_ms']:.7g} ms per sample. {line['processing']}.{speed} "
            'Local coordinates. No verified depth or location. Raw amplitudes stay in GPR.')


def seismic(d):
    exact(d,['schema','assumptions','reviewedGeometry','tutorial','quality'])
    require(d['schema']=='groundsurf.seismic.qc.v1' and type(d['assumptions']) is str
            and type(d['reviewedGeometry']) is bool,'Expected a Seismic QC report.')
    q=d['quality']
    exact(q,'scope traceCount records headerDead zeroAmplitudeTraces unassignedCmpHeaders zeroOffsetHeaders '
            'unknownCoordinateUnits zeroFieldRecordHeaders derivedRoles conflictingStationCoordinates '
            'missingInteriorChannels duplicateChannelIds channelCoverage headerOffsetCounts reviewedFold '
            'reviewedOffsetBands100m amplitudes evidence'.split())
    require(q['scope']=='All linked evidence' and 1<=len(q['evidence'])<=32 and
            len(q['amplitudes'])==len(q['evidence']), 'Full survey evidence is required.')
    hashes=set()
    for e in q['evidence']:
        exact(e,['sha256','name','linked'])
        identity(e['sha256'])
        label(e['name'])
        require(e['linked'] is True and e['sha256'] not in hashes,'Missing or repeated source.')
        hashes.add(e['sha256'])
    require(d['tutorial'] is (TUTORIAL in hashes), 'Tutorial source type mismatch.')
    count=whole(q['traceCount'],1)
    for key in ('headerDead','zeroAmplitudeTraces','unassignedCmpHeaders','zeroOffsetHeaders',
                'unknownCoordinateUnits','zeroFieldRecordHeaders'):
        whole(q[key],0,count)
    names={e['name'] for e in q['evidence']}
    require(all(row['file'] in names for row in q['records']) and
            sum(whole(row['count'],1,count) for row in q['records'])==count,'Survey inventory mismatch.')
    label(q['channelCoverage'],2000)
    return ('Seismic · survey quality checks',
            ('Includes synthetic tutorial data. ' if d['tutorial'] else 'User-supplied evidence. ')+
            f"{len(hashes)} source file{'s' if len(hashes)!=1 else ''} · {count} traces · {len(q['records'])} records. "
            f"{q['headerDead']} dead headers, {q['zeroAmplitudeTraces']} all-zero traces. "
            'Geometry and depth remain unverified. No new processing was run.')


READERS={'hydro':hydro,'slope':slope,'gpr':gpr,'seismic':seismic}


def validate(d, job):
    exact(d,'protocol kind app capability investigationId operationId inputs requestSha256 '
            'softwareVersion document documentSha256'.split())
    app=d['app']
    require(d['protocol']==PROTOCOL and d['kind']=='result' and app in VERSIONS and
            d['softwareVersion']==VERSIONS[app],'Incompatible specialist or version.')
    require(job and job['state']=='pending' and all(d[k]==job[k] for k in
            ('app','capability','investigationId','operationId','inputs')),'Missing, closed or mismatched review.')
    request={k:v for k,v in job.items() if k not in ('state','percent','message')}
    require(checksum(canonical(request))==d['requestSha256'],'The original request differs.')
    raw=d['document'].encode('utf-8')
    require(checksum(raw)==d['documentSha256'],'Native document checksum mismatch.')
    doc=decode(raw,384*1024)
    return READERS[app](doc)
