"""Reviewed local orchestration of the existing Thermal 0.5.1 solver.

No server, installation, network, shell expansion or model-generated command.
The user selects an existing trusted local engine/runtime; this is not an OS
sandbox. Copy pinned source files into a private workspace before execution.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
# External engine boundary reviewed below; no general-purpose command execution.
import subprocess  # nosec B404
import tempfile
import time
from .contracts import canonical, exact, read_record, validate_request, text
from .thermal import Cancelled
from .engine_pins import SEASONAL_ENGINE

CAPABILITY = 'thermal.borefield.robust.compare.v1'
MAX_JOBS = 24
MAX_YEARS = 5
MAX_HOLES = 16
MAX_OUTPUT = 3 * 1024**2
TOTAL_SECONDS = 240
JOB_SECONDS = 60
LIMITATIONS = [
    'Preliminary monthly/peak finite-line-source screening; no professional sizing or regulatory approval.',
    'Only reviewed alternatives and retained paired conductivity members; empirical frequencies are not calibrated probabilities.',
    'Fixed geological geometry, one representative vertical profile and length-weighted homogeneous effective properties for identical boreholes.',
    'Monthly/peak endpoints, not equipment inlet temperatures or guaranteed extremes.',
    'Repeated annual demand, assumed costs and constant engineering inputs; no groundwater advection or hydraulic design.',
    'Initial Connector budget: at most 24 jobs, 5 years and 16 boreholes per alternative.',
]
# This fixed adapter calls Thermal's existing validated JS operations.
_JS = r"""
const fs=require('node:fs'),path=require('node:path');
const root=process.argv[1],op=process.argv[2],R=require(path.join(root,'robust.js'));
const p=JSON.parse(fs.readFileSync(0,'utf8'));
if(op==='plan'){
 const plan=R.plan(p.settings.base,p.ensemble,p.settings.comparison,p.settings.robust);
 process.stdout.write(JSON.stringify(plan));
}else if(op==='report'){
 const report=R.report(p.plan,p.entries);
 process.stdout.write(JSON.stringify({report,csv:R.csv(report)}));
}else throw Error('Unsupported operation');
"""
_PY = "import runpy,sys; from pathlib import Path; p=Path(sys.argv[1]); sys.path.insert(0,str(p.parent)); sys.argv=sys.argv[1:]; runpy.run_path(str(p),run_name='__main__')"
_VERSIONS = "import importlib.metadata as m,json,sys; print(json.dumps({x:m.version(x) for x in json.loads(sys.argv[1])}))"


def hash_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()


def read_bounded(path, limit):
    with Path(path).open('rb') as f:
        raw = f.read(limit+1)
    if len(raw) > limit:
        raise ValueError('Scientific file exceeds its limit.')
    return raw


def validate_input(value):
    exact(value, ['ensemble', 'settings', 'origin'])
    q = validate_request(value['ensemble'])
    if q['origin']['application'] != 'GroundSurf Studio':
        raise ValueError('Select an original Studio profile export, not an edited pulse request.')
    if q['ensemble']['sampling'] != 'conditional-simulation' or len(q['ensemble']['members']) < 2:
        raise ValueError('Choose at least two retained conditional members.')
    exact(value['origin'], ['application', 'workspaceId'])
    for field in value['origin'].values():
        text(field, 120)
    s = value['settings']
    exact(s, ['base', 'comparison', 'robust'])
    # Imported approval is never an execution permission. Thermal's plan
    # validator uses the flag internally, but the host must approve later.
    base = s['base']
    if not isinstance(base, dict) or set(base) not in (
        {'schema','site','jurisdiction','approved','years','ground','geometry','profile','evidence'},
        {'schema','site','jurisdiction','approved','years','ground','geometry','profile','evidence','peaks'}):
        raise ValueError('Invalid seasonal scenario fields.')
    exact(base['evidence'], ['origin','sharedGroundAssumption','reference'])
    if base['evidence'] != {'origin':'user-entered-unverified','sharedGroundAssumption':True,'reference':None}:
        raise ValueError('Explicit shared-ground assumption required; use manual effective-property input mode.')
    if type(base['years']) is not int or not 1 <= base['years'] <= MAX_YEARS:
        raise ValueError('Connector seasonal preview supports one to five years.')
    if base['profile']['evidence']['origin'] == 'synthetic' and not q['synthetic']:
        raise ValueError('Synthetic demand cannot be presented as a site calculation. Export a clearly synthetic example.')
    candidates = s['comparison'].get('candidates')
    if not isinstance(candidates, list) or not 2 <= len(candidates) <= 4 or len(candidates)*len(q['ensemble']['members']) > MAX_JOBS:
        raise ValueError('Choose 2–4 alternatives and at most 24 paired jobs.')
    for c in candidates:
        if type(c.get('rows')) is not int or type(c.get('cols')) is not int or c['rows']*c['cols'] > MAX_HOLES:
            raise ValueError('At most 16 boreholes per alternative in this preview.')
    clean = read_record(canonical(value))
    clean['ensemble'] = q
    clean['settings']['base']['approved'] = True
    return clean


class TrustedSeasonal:
    capability = CAPABILITY
    def __init__(self, directory, node):
        self.directory = Path(directory).resolve(strict=True)
        self.node = Path(node).resolve(strict=True)
        if self.node.name not in ('node','node.exe') or not self.node.is_file():
            raise ValueError('Select the existing Node.js runtime.')
        env = self.directory/'.venv'
        self.python = env/('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if not self.python.is_file() or not (env/'pyvenv.cfg').is_file():
            raise ValueError('The selected Thermal build needs its existing validated Python environment.')
        self.expected = copy.deepcopy(SEASONAL_ENGINE)
        self._identity = self.identity(check_versions=True)

    def identity(self, check_versions=False):
        actual = {}
        for name, digest in self.expected['files'].items():
            f = self.directory/name
            if f.is_symlink() or not f.is_file() or f.stat().st_size > 65536 or hash_file(f) != digest:
                raise ValueError('Thermal file does not match the pinned 0.5.1 build: '+name)
            actual[name] = digest
        paths = {'node':self.node,'python':self.python,'venv':self.directory/'.venv/pyvenv.cfg'}
        runtime = {}
        for k, p in paths.items():
            stat = p.stat()
            sig = (str(p.resolve()),stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)
            if not hasattr(self,'_runtime'): self._runtime = {}
            if self._runtime.get(k, (None,))[0] != sig:
                self._runtime[k] = (sig, hash_file(p))
            runtime[k] = self._runtime[k][1]
        if check_versions:
            with tempfile.TemporaryDirectory(prefix='gs-thermal-version-') as tmp:
                raw = self._run('versions',Path(tmp),b'',lambda:False,10,65536)
                if read_record(raw) != self.expected['packages']:
                    raise ValueError('Thermal Python dependency versions differ from the validated environment.')
        return dict(engine='GroundSurf Thermal',adapter=CAPABILITY,version=self.expected['version'],
                    commit=self.expected['commit'],files=actual,runtimeSha256=runtime,packages=self.expected['packages'])

    def _stage(self, folder):
        for name,digest in self.expected['files'].items():
            src=self.directory/name
            raw=read_bounded(src,65536)
            if hashlib.sha256(raw).hexdigest()!=digest:
                raise ValueError('Thermal source changed while staging.')
            (folder/name).write_bytes(raw)

    def _run(self, operation, cwd, raw, cancelled, timeout, output_limit, index=None):
        # Only these host-defined operation forms can reach the process boundary.
        # Neither the AI nor imported scientific data supplies executable arguments.
        if operation == 'versions':
            argv = [str(self.python), '-I', '-c', _VERSIONS, json.dumps(list(self.expected['packages']))]
        elif operation in ('plan', 'report'):
            argv = [str(self.node), '--max-old-space-size=128', '-e', _JS, str(cwd), operation]
        elif operation == 'simulate' and type(index) is int and 0 <= index < MAX_JOBS:
            argv = [str(self.python), '-I', '-c', _PY, str(cwd/'simulate.py'),
                    str(cwd/f'request-{index}.json'), str(cwd/f'result-{index}.json')]
        else:
            raise ValueError('Unsupported local engine operation.')
        if not Path(argv[0]).is_absolute():
            raise ValueError('Engine runtime must use an absolute path.')

        env={k:os.environ[k] for k in ('SYSTEMROOT','WINDIR','TEMP','TMP') if k in os.environ}
        env.update(LANG='C.UTF-8',LC_ALL='C.UTF-8',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',
                   PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1')
        if cancelled(): raise Cancelled('Cancelled before child process.')
        with tempfile.TemporaryFile() as inp,tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
            inp.write(raw);inp.seek(0)
            # B603 reviewed: trusted absolute local runtime, fixed operation forms,
            # verified private source staging, restricted environment, no shell.
            proc = subprocess.Popen(  # nosec B603
                argv, cwd=str(cwd), stdin=inp, stdout=out, stderr=err, env=env, shell=False)
            started=time.monotonic()
            try:
                while proc.poll() is None:
                    if cancelled(): raise Cancelled('Cancelled; no complete comparison accepted.')
                    if time.monotonic()-started>timeout: raise TimeoutError('Thermal process exceeded its time budget.')
                    if os.fstat(out.fileno()).st_size>output_limit or os.fstat(err.fileno()).st_size>65536:
                        raise ValueError('Thermal output exceeded its limit.')
                    time.sleep(.025)
            finally:
                if proc.poll() is None: proc.kill()
                proc.wait()
            if cancelled(): raise Cancelled('Cancelled before result acceptance.')
            err.seek(0)
            if proc.returncode: raise ValueError('Thermal rejected the operation: '+err.read(500).decode('utf8',errors='replace'))
            out.seek(0); result=out.read(output_limit+1)
            if len(result)>output_limit: raise ValueError('Thermal output exceeded its limit.')
            return result

    def _js(self, folder, operation, value, cancelled):
        raw=self._run(operation, folder,canonical(value),cancelled,15,MAX_OUTPUT)
        return read_record(raw,limit=MAX_OUTPUT)

    def prepare(self, request, cancelled=lambda:False):
        q=validate_input(request)
        if self.identity(check_versions=True)!=self._identity:
            raise ValueError('Thermal engine changed; select a validated build.')
        with tempfile.TemporaryDirectory(prefix='gs-thermal-plan-') as tmp:
            folder=Path(tmp);self._stage(folder)
            plan=self._js(folder,'plan',q,cancelled)
        if (plan.get('schema')!='groundsurf.thermal.robust-plan.v1' or
                len(plan['jobs'])!=len(q['settings']['comparison']['candidates'])*len(q['ensemble']['ensemble']['members'])):
            raise ValueError('Thermal returned an incompatible plan.')
        if len(canonical(plan))>1048576: raise ValueError('Seasonal plan exceeds 1 MiB.')
        return q,plan

    def execute(self, request, reviewed_plan, cancelled=lambda:False):
        q,plan=self.prepare(request,cancelled)
        if canonical(plan)!=canonical(reviewed_plan):
            raise ValueError('Seasonal plan changed after review.')
        started=time.monotonic()
        entries=[]
        with tempfile.TemporaryDirectory(prefix='gs-thermal-run-') as tmp:
            folder=Path(tmp);self._stage(folder)
            for i,job in enumerate(plan['jobs']):
                if cancelled(): raise Cancelled('Cancelled; no complete comparison accepted.')
                remaining=TOTAL_SECONDS-(time.monotonic()-started)
                if remaining<=0: raise TimeoutError('Seasonal comparison exceeded total time budget.')
                a,b=folder/f'request-{i}.json',folder/f'result-{i}.json'
                raw=canonical(job['request']);a.write_bytes(raw)
                self._run('simulate',folder,b'',cancelled,min(JOB_SECONDS,remaining),65536,index=i)
                result=read_record(read_bounded(b,512*1024),limit=512*1024)
                if result.get('inputFileSHA256')!=hashlib.sha256(raw).hexdigest():
                    raise ValueError('Thermal result does not match the approved job input.')
                entries.append(dict(id=job['id'],status='complete',result=result))
                if len(canonical(entries))>MAX_OUTPUT: raise ValueError('Combined seasonal results exceed budget.')
            output=self._js(folder,'report',dict(plan=plan,entries=entries),cancelled)
        if cancelled(): raise Cancelled('Cancelled before comparison acceptance.')
        if self.identity(check_versions=True)!=self._identity: raise ValueError('Thermal runtime or sources changed during calculation.')
        exact(output,['report','csv'])
        report=output['report']
        if (report.get('schema')!='groundsurf.thermal.robust-result.v1' or report.get('status')!='complete'
                or canonical(report['plan'])!=canonical(plan) or report['results']!=entries):
            raise ValueError('Incomplete or incompatible comparison result.')
        return output

    def summary(self, output, request):
        r=output['report']
        return dict(quantity='seasonal-borefield-paired-ensemble-screening',synthetic=request['ensemble']['synthetic'],
                    jobs=len(r['results']),members=len(request['ensemble']['ensemble']['members']),
                    alternatives=[dict(id=o['id'],boreholes=o['count'],drilledM=o['drilledM'],cost=o['cost'],
                                       withinCount=o['distribution']['withinCount'],total=o['total'],
                                       eligible=o['eligible'],low=o['distribution']['low']) for o in r['outcomes']],
                    currency=r['plan']['comparison']['currency'],lowestCostAmongEligible=r['lowestCostAmongEligible'],
                    requiredPercent=r['plan']['settings']['requiredPercent'],
                    interpretation='Empirical frequencies among supplied members only; not calibrated probabilities or engineering approval.')
