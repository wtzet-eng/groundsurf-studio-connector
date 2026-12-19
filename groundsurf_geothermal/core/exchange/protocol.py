"""C2.1 operation profile. Reuse the bundled Basic registry for capability IDs."""
from ..contracts import exact, identity
from .safe import ident, label, require
from . import specialists
from ...connect.basic_review import catalogue

V2 = 'groundsurf.exchange.v2'
RECEIPT = 'groundsurf.terminal.job.v1'
APPS = {a: (c['id'], c['application']) for a, c in catalogue()[0].items() if a in specialists.VERSIONS}


def operation(d):
    require(d.get('protocol') == V2 and d.get('kind') == 'operation', 'Expected a review request.')
    app = d['app']
    common = ['protocol', 'kind', 'app', 'capability']
    require(app in APPS and APPS[app][0] == d['capability'], 'Check application and capability.')
    ident(d['investigationId'])
    common += ['investigationId']
    common += ['operationId', 'inputs']
    ident(d['operationId'])
    items = d['inputs']
    require(type(items) is list and len(items) <= 64, 'Invalid operation input list.')
    for item in items:
        exact(item, ['sha256','role'])
        identity(item['sha256'])
        label(item['role'], 120)
    require(len({x['sha256'] for x in items}) == len(items), 'Duplicate operation inputs.')
    require(len({i["role"] for i in items})==len(items) and items, "Missing or duplicate role.")
    exact(d, common + ['intention','approvalRequired','executionAllowed'])
    label(d['intention'])
    require(d['approvalRequired'] is True and d['executionAllowed'] is False, 'Native approval required.')


def terminal(d):
    # Legacy receipt fields (including paths and arguments) are inert, never forwarded.
    exact(d, ['arguments','benchmark','executable','executable_sha256','exit_code','finished_utc',
              'input_sha256','job_id','output_sha256','schema','scientific_scope','started_utc',
              'state','tool_id','validation','version_output'])
    require(d['schema'] == RECEIPT and d['state'] == 'passed' and type(d['exit_code']) is int
            and d['exit_code'] == 0 and d['tool_id'] == 'modflow6' and d['benchmark'] == 'steady51'
            and d['arguments'] == [] and d['validation']['passed'] is True and
            d['validation']['case'] == 'steady51', 'Expected a passive Terminal steady51 receipt.')
    identity(d['executable_sha256'])
    label(d['job_id'], 120)
    for bucket in ['input_sha256','output_sha256']:
        require(type(d[bucket]) is dict and 0 < len(d[bucket]) <= 64, 'Invalid job file inventory.')
        for h in d[bucket].values():
            identity(h)
    return d['job_id']
