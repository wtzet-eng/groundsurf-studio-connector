"""Bounded passive records. Imported source text never becomes instructions."""
import hashlib
import json
import math
import re

CAPABILITY = 'thermal.profile-ensemble.screen.v1'
SCHEMA = 'groundsurf.thermal.ensemble.v1'
MAX_BYTES = 1024 * 1024
INPUTS = ('depth', 'drilledDepth', 'radius', 'rb', 't0', 'power', 'cop', 'days')
UNITS = dict(xy='m', z='m', depth='m', drilledDepth='m', radius='m',
             k='W/(m K)', c='MJ/(m3 K)', rb='m K/W', t0='degC',
             power='kW', cop='1', days='d')


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), allow_nan=False).encode('utf8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def exact(value, keys):
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError('Unexpected or missing scientific fields.')


def text(value, limit=500):
    if (type(value) is not str or not value.strip() or len(value) > limit
            or any(ord(c) < 32 for c in value)):
        raise ValueError('Missing or invalid scientific reference.')


def number(value, lower, upper):
    if type(value) not in (int, float) or not math.isfinite(value) or not lower <= value <= upper:
        raise ValueError('A numeric value is missing, non-finite or outside the supported range.')


def identity(value):
    if type(value) is not str or not re.fullmatch('[a-f0-9]{64}', value):
        raise ValueError('Missing SHA-256 scientific identity.')


def read_record(raw, limit=MAX_BYTES):
    if not isinstance(raw, (bytes, str)) or len(raw.encode('utf8') if isinstance(raw, str) else raw) > limit:
        raise ValueError('Scientific record exceeds its size limit.')

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON field.')
            result[key] = value
        return result

    try:
        return json.loads(raw, object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON.')))
    except (RecursionError, UnicodeError) as exc:
        raise ValueError('Invalid scientific JSON.') from exc


def validate_request(value):
    # Canonical roundtrip bounds size and isolates the caller's mutable data.
    raw = canonical(value)
    q = read_record(raw)
    exact(q, ['schema', 'origin', 'context', 'frame', 'units', 'borehole',
              'inputs', 'evidence', 'source', 'ensemble', 'synthetic'])
    if q['schema'] != SCHEMA or type(q['synthetic']) is not bool or q['units'] != UNITS:
        raise ValueError('Unsupported schema or units; no implicit unit conversion.')
    exact(q['origin'], ['application', 'workspaceId'])
    for v in q['origin'].values():
        text(v, 120)
    exact(q['context'], ['interfaceLanguage', 'reportLanguage', 'sourceLanguage', 'jurisdiction'])
    for v in q['context'].values():
        text(v, 120)
    exact(q['frame'], ['crs', 'verticalDatum', 'zPositive', 'depthPositive'])
    text(q['frame']['verticalDatum'], 240)
    # Bounded initial support: known metre UTM references; no axis guessing.
    crs = q['frame']['crs']
    if type(crs) is not str or not re.fullmatch(r'EPSG:(258(?:2[8-9]|3[0-8])|32[67](?:0[1-9]|[1-5][0-9]|60))', crs):
        raise ValueError('This preview supports ETRS89/WGS84 UTM metre coordinates only.')
    if q['frame']['zPositive'] != 'up' or q['frame']['depthPositive'] != 'down':
        raise ValueError('Declare positive-up elevation and positive-down depth.')
    exact(q['borehole'], ['id', 'x', 'y', 'collarZ'])
    text(q['borehole']['id'], 120)
    for k in ['x', 'y', 'collarZ']:
        number(q['borehole'][k], -1e8, 1e8)
    exact(q['inputs'], INPUTS)
    bounds = [(30, 200), (30, 250), (.04, .2), (.02, .5), (-5, 35), (.1, 100), (1.01, 10), (1, 180)]
    for k, (lo, hi) in zip(INPUTS, bounds):
        number(q['inputs'][k], lo, hi)
    if q['inputs']['drilledDepth'] < q['inputs']['depth']:
        raise ValueError('Drilled depth is shorter than active length.')
    exact(q['evidence'], INPUTS)
    for e in q['evidence'].values():
        exact(e, ['origin', 'source'])
        if e['origin'] not in ['measured', 'interpreted', 'assumed']:
            raise ValueError('Invalid parameter evidence classification.')
        text(e['source'])
    exact(q['source'], ['applicationVersion', 'projectId', 'modelSha256', 'gridSha256',
                        'conditioningSha256', 'ensembleId', 'method', 'methodReference'])
    for k, v in q['source'].items():
        identity(v) if k.endswith('Sha256') else text(v)
    e = q['ensemble']
    exact(e, ['kind', 'sampling', 'members'])
    if e['kind'] != 'fixed-geometry-property' or e['sampling'] not in ['conditional-simulation', 'scenarios']:
        raise ValueError('Unsupported ensemble; structural uncertainty is not yet represented.')
    if type(e['members']) is not list or not 1 <= len(e['members']) <= 32:
        raise ValueError('Use 1–32 retained members.')
    ids, seeds = set(), set()
    for m in e['members']:
        exact(m, ['id', 'seed', 'intervals'])
        text(m['id'], 120)
        if m['id'] in ids:
            raise ValueError('Duplicate realisation identity.')
        ids.add(m['id'])
        seed = m['seed']
        if seed is not None and (type(seed) is not int or not 0 <= seed <= 2147483647):
            raise ValueError('Invalid simulation seed.')
        if e['sampling'] == 'conditional-simulation' and (seed is None or seed in seeds):
            raise ValueError('Conditional members need distinct retained seeds.')
        seeds.add(seed)
        if type(m['intervals']) is not list or not 1 <= len(m['intervals']) <= 100:
            raise ValueError('Use 1–100 complete profile intervals per member.')
        cursor = 0
        for row in m['intervals']:
            exact(row, ['from', 'to', 'unit', 'k', 'c', 'kOrigin', 'cOrigin', 'kSource', 'cSource'])
            number(row['from'], 0, 200)
            number(row['to'], 0, 200)
            if row['from'] != cursor or row['to'] <= cursor:
                raise ValueError('Profile gap, overlap or reversed depth; nothing was inferred.')
            cursor = row['to']
            number(row['k'], .2, 8)
            number(row['c'], .5, 5)
            text(row['unit'], 120)
            text(row['kSource'])
            text(row['cSource'])
            if any(row[k] not in ['measured', 'interpreted', 'assumed', 'simulated'] for k in ['kOrigin', 'cOrigin']):
                raise ValueError('Invalid property evidence classification.')
        if cursor != q['inputs']['depth']:
            raise ValueError('Profile must cover exactly the reviewed active length.')
    return q


def engine_request(q):
    return dict(inputs=q['inputs'], members=q['ensemble']['members'])
