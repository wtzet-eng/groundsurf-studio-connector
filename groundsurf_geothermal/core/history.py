"""Read immutable investigation outcomes. Never restore permissions or rerun jobs."""
from pathlib import Path
from .contracts import digest, read_record


def history(directory):
    folder = Path(directory)
    starts = sorted(folder.glob('*.started.json'))
    if len(starts) > 1000:
        raise ValueError('History exceeds 1,000 runs; select a smaller investigation folder.')
    rows = []
    for path in starts:
        def read(p):
            with p.open('rb') as stream:
                record = read_record(stream.read(4*1048576+1), limit=4*1048576)
            fingerprint = record.pop('recordSha256', None)
            if digest(record) != fingerprint:
                raise ValueError('Scientific journal checksum failed.')
            return record
        initial = read(path)
        final = path.with_name(path.name.replace('.started.json', '.result.json'))
        if final.exists():
            result = read(final)
            if result['runId'] != initial['runId'] or result['reviewDigest'] != initial['reviewDigest']:
                raise ValueError('Scientific journal dependency mismatch.')
            rows.append(result)
        else:
            rows.append(dict(initial, state='interrupted', error='No completed record. Prepare a new reviewed run to retry.'))
    return rows
