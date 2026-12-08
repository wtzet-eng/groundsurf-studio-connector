"""Reviewed immutable plans, one-use host approval, bounded execution and journals."""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import statistics
import threading
import tempfile
import uuid
from .contracts import CAPABILITY, canonical, digest, engine_request, exact, number, validate_request
from .registry import LIMITATIONS, catalogue
from .thermal import Cancelled
from . import seasonal


def now():
    return datetime.now(timezone.utc).isoformat()


def clone(value):
    return json.loads(canonical(value))


def check_result(result, request):
    exact(result, ['protocol', 'status', 'method', 'members'])
    if (result['protocol'] != 'groundsurf.thermal.headless.v1' or result['status'] != 'completed'
            or result['method'] != 'isolated-ils-pulse-v1' or type(result['members']) is not list
            or len(result['members']) != len(request['ensemble']['members'])):
        raise ValueError('Incomplete or incompatible engine result.')
    for r, member in zip(result['members'], request['ensemble']['members']):
        exact(r, ['id', 'seed', 'inputs', 'effective', 'result'])
        if r['id'] != member['id'] or r['seed'] != member['seed']:
            raise ValueError('Engine changed realisation identity or order.')
        exact(r['effective'], ['k', 'c', 'harmonicK'])
        for key, bounds in [('k', (.2, 8)), ('harmonicK', (.2, 8)), ('c', (.5, 5))]:
            number(r['effective'][key], *bounds)
        exact(r['inputs'], [*request['inputs'], 'k', 'c'])
        if r['inputs'] != dict(request['inputs'], k=r['effective']['k'], c=r['effective']['c']):
            raise ValueError('Returned parameters differ from the approved parameters.')
        v = r['result']
        exact(v, ['groundKW', 'electricKW', 'q', 'alpha', 'groundResistance', 'fluidMean', 'energyKWh', 'method', 'status'])
        if v['method'] != 'isolated-ils-pulse-v1' or v['status'] != 'screening-only':
            raise ValueError('Unsupported scientific method or design claim.')
        for key, value in v.items():
            if key not in ['method', 'status']:
                number(value, -1e12, 1e12)
        p = request['inputs']
        if v['alpha'] <= 0 or v['groundResistance'] <= 0 or not math.isclose(v['alpha'], r['effective']['k']/(r['effective']['c']*1e6), rel_tol=1e-10) or not math.isclose(v['fluidMean'], p['t0']-v['q']*(v['groundResistance']+p['rb']), rel_tol=1e-10, abs_tol=1e-12):
            raise ValueError('Returned thermal quantities are inconsistent.')
        expected = dict(electricKW=p['power']/p['cop'], groundKW=p['power']*(1-1/p['cop']),
                        q=p['power']*(1-1/p['cop'])*1000/p['depth'],
                        energyKWh=p['power']*(1-1/p['cop'])*p['days']*24)
        if any(not math.isclose(v[k], n, rel_tol=1e-10, abs_tol=1e-12) for k, n in expected.items()):
            raise ValueError('Returned load or energy balance failed validation.')
    return result


def create_session(engine, journal):
    """Return operations and a separate trusted-human authority.

    This is an application boundary, not authentication against hostile local
    Python code. Never register the authority as an AI tool or deserialize it.
    """
    pending, approved = {}, set()
    capability_id = getattr(engine, 'capability', CAPABILITY)
    lock = threading.Lock()
    folder = Path(journal)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)

    def write(name, record):
        raw = canonical(dict(record, recordSha256=digest(record)))
        path = folder / name
        fd, temporary = tempfile.mkstemp(prefix='.pending-', dir=folder)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            # Atomic publication without replacing any previous investigation record.
            os.link(temporary, path)
        finally:
            os.unlink(temporary)
        return str(path)

    class ReviewAuthority:
        def approve(self, review_id, reviewed_digest):
            with lock:
                p = pending.get(review_id)
                if p is None or digest(p) != reviewed_digest:
                    raise ValueError('Unknown or changed reviewed operation.')
                approved.add(review_id)

        def decline(self, review_id):
            with lock:
                pending.pop(review_id, None)
                approved.discard(review_id)

    class Operations:
        def catalogue(self):
            return catalogue(engine)

        def prepare(self, capability, request, cancelled=lambda: False):
            if capability != capability_id:
                raise ValueError('This capability has no registered headless executor.')
            if capability == seasonal.CAPABILITY:
                q, calculation = engine.prepare(request, cancelled)
                limitations = seasonal.LIMITATIONS
            else:
                q = validate_request(request)
                result = engine.call('validate', engine_request(q), cancelled)
                exact(result, ['protocol', 'status', 'members', 'method'])
                if result != dict(protocol='groundsurf.thermal.headless.v1', status='validated',
                                  members=len(q['ensemble']['members']), method='isolated-ils-pulse-v1'):
                    raise ValueError('Unexpected validation response.')
                calculation = None
                limitations = LIMITATIONS
            p = dict(protocol='groundsurf.science.plan.v1', capability=capability, request=q,
                     engine=engine.identity(), limitations=limitations,
                     capabilityDefinition=next(c for c in catalogue(engine)['capabilities'] if c['id']==capability))
            if calculation is not None:
                p['calculation'] = calculation
            review_id = str(uuid.uuid4())
            with lock:
                if len(pending) >= 16:
                    raise ValueError('Close an existing pending review before preparing another.')
                pending[review_id] = clone(p)
            return dict(reviewId=review_id, digest=digest(p), plan=clone(p), state='review-required')

        def execute(self, review_id, reviewed_digest, cancelled=lambda: False):
            with lock:
                p = pending.get(review_id)
                if p is None or review_id not in approved or digest(p) != reviewed_digest:
                    raise ValueError('Exact reviewed operation requires human approval.')
                # All attempts consume approval, including cancellation and failures.
                approved.remove(review_id)
                pending.pop(review_id)
            run_id = str(uuid.uuid4())
            record = dict(schema='groundsurf.science.result.v1', runId=run_id, reviewId=review_id,
                          reviewDigest=reviewed_digest, plan=p, startedAt=now(), state='running',
                          approval='trusted-host-human-review', origin=p['request']['origin'])
            started = write(run_id + '.started.json', record)
            try:
                if cancelled():
                    raise Cancelled('Cancelled before calculation.')
                if engine.identity() != p['engine']:
                    raise ValueError('Engine changed since review; prepare a new plan.')
                if capability_id == seasonal.CAPABILITY:
                    q = seasonal.validate_input(p['request'])
                    result = engine.execute(q, p['calculation'], cancelled)
                    if cancelled():
                        raise Cancelled('Cancelled; result was not accepted.')
                    summary = engine.summary(result, q)
                else:
                    q = validate_request(p['request'])
                    result = check_result(engine.call('execute', engine_request(q), cancelled), q)
                    if cancelled():
                        raise Cancelled('Cancelled; result was not accepted.')
                    values = [m['result']['fluidMean'] for m in result['members']]
                    summary = dict(quantity='mean-fluid-temperature-at-end-of-pulse', unit='degC', count=len(values),
                        minimum=min(values), maximum=max(values), mean=statistics.fmean(values),
                        interpretation='Descriptive variation among supplied members only; no site probability or design claim.',
                        singleMember=len(values) == 1, synthetic=q['synthetic'])
                if len(canonical(dict(record,result=result,summary=summary))) > 4*1048576-4096:
                    raise ValueError('Complete scientific journal would exceed its size limit.')
                record.update(state='completed', result=result, summary=summary)
            except Cancelled as exc:
                record.update(state='cancelled', error=str(exc))
            except Exception as exc:
                record.update(state='failed', error=str(exc)[:1000])
            record['finishedAt'] = now()
            record['startedRecord'] = Path(started).name
            path = write(run_id + '.result.json', record)
            return dict(record, recordPath=path)

    return Operations(), ReviewAuthority()
