"""Allowlisted optional process adapter. Never execute model-provided commands."""
import hashlib
import copy
import os
from pathlib import Path
# External engine boundary reviewed below; no general-purpose command execution.
import subprocess  # nosec B404
import tempfile
import time
from .contracts import canonical, read_record
from .engine_pins import PULSE_ENGINE


class Cancelled(RuntimeError):
    pass


class TrustedThermal:
    def __init__(self, directory, node):
        self.directory = Path(directory).resolve(strict=True)
        self.node = Path(node).resolve(strict=True)
        if self.node.name not in ['node', 'node.exe'] or not self.node.is_file():
            raise ValueError('Select the existing Node.js runtime.')
        self.expected = copy.deepcopy(PULSE_ENGINE)
        self._identity = self.identity()

    def identity(self):
        files = {}
        for name, expected in self.expected['files'].items():
            path = self.directory / name
            if not path.is_file() or path.is_symlink() or path.stat().st_size > 65536:
                raise ValueError('Missing or unsupported Thermal engine file: ' + name)
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual != expected:
                raise ValueError('Thermal engine changed or is not the validated build: ' + name)
            files[name] = actual
        stat = self.node.stat()
        signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        if getattr(self, '_node_signature', None) != signature:
            h = hashlib.sha256()
            with self.node.open('rb') as stream:
                for block in iter(lambda: stream.read(1024*1024), b''):
                    h.update(block)
            self._node_digest, self._node_signature = h.hexdigest(), signature
        return dict(engine='GroundSurf Thermal', adapter='groundsurf.thermal.headless.v1', files=files,
                    nodeSha256=self._node_digest)

    def _stage(self, folder):
        for name, expected in self.expected['files'].items():
            source = self.directory / name
            if source.is_symlink() or not source.is_file():
                raise ValueError('Untrusted Thermal source: ' + name)
            with source.open('rb') as stream:
                raw = stream.read(65537)
            if len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != expected:
                raise ValueError('Thermal source changed while staging: ' + name)
            (folder / name).write_bytes(raw)

    def call(self, operation, request, cancelled=lambda: False, timeout=15):
        if operation not in ['validate', 'execute']:
            raise ValueError('Unsupported engine operation.')
        if self.identity() != self._identity:
            raise ValueError('Engine changed; review the workflow again.')
        if cancelled():
            raise Cancelled('Cancelled before engine execution.')
        raw = canonical(dict(protocol='groundsurf.thermal.headless.v1', operation=operation, request=request))
        if len(raw) > 1048576:
            raise ValueError('Engine request exceeds 1 MiB.')
        # Empty Node configuration prevents NODE_OPTIONS / NODE_PATH injection.
        env = {k: os.environ[k] for k in ['SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP'] if k in os.environ}
        env.update(LANG='C.UTF-8', LC_ALL='C.UTF-8')
        # Temporary regular files avoid blocked pipes and bound output collection.
        with tempfile.TemporaryDirectory(prefix='gs-pulse-') as staged, tempfile.TemporaryFile() as inp, \
                tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            folder = Path(staged)
            self._stage(folder)
            if self.identity() != self._identity:
                raise ValueError('Engine changed before launch.')
            inp.write(raw)
            inp.seek(0)
            # B603 reviewed: absolute, explicitly trusted Node runtime; fixed argv;
            # only hash-verified staged JS; request data over stdin, never a command.
            proc = subprocess.Popen(  # nosec B603
                [str(self.node), '--max-old-space-size=64', str(folder / 'headless.js')],
                cwd=str(folder), stdin=inp, stdout=out, stderr=err, env=env, shell=False)
            start = time.monotonic()
            try:
                while proc.poll() is None:
                    if cancelled():
                        raise Cancelled('Cancelled; no complete ensemble result.')
                    if time.monotonic() - start > timeout:
                        raise TimeoutError('Thermal calculation exceeded its time limit.')
                    if os.fstat(out.fileno()).st_size > 1048576 or os.fstat(err.fileno()).st_size > 65536:
                        raise ValueError('Engine output exceeded its limit.')
                    time.sleep(.02)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
            out.seek(0)
            err.seek(0)
            if proc.returncode:
                raise ValueError('Thermal rejected the inputs: ' + err.read(200).decode('utf8', errors='replace'))
            result = read_record(out.read(1048577))
        if cancelled():
            raise Cancelled('Cancelled; result was not accepted.')
        if self.identity() != self._identity:
            raise ValueError('Engine files changed during execution; result rejected.')
        return result
