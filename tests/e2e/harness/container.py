"""One scenario's container: a fresh `omc2-e2e` container with the checkout under test copied to /v2 and a testbed
branch cloned to /work/project, driven through `docker exec`, and removed on exit with its artifacts collected.

    class Install(Scenario):
        TIER = 't0'

        def test_A1_fresh_install(self):
            with self.container('vanilla') as c:
                install_omc(c)
                self.assertEqual(c.get('omc/VERSION').strip(), c.exec('git -C /v2 rev-parse HEAD').out.strip())

Setup inside the container (as tester): the checkout's files (without `.git` and `.cache`) copied from the read-only
/v2-src to /v2, and /v2 made a git repository whose HEAD is the checkout's HEAD (same branch name), its objects read
through `objects/info/alternates` from the checkout's git directory mounted read-only at /v2-git (a worktree's
`.git` is a file naming a host path, and the host `.cache` holds a host venv and earlier e2e artifacts); then
`git clone /opt/testbed.git /work/project -b <branch>`, the branch renamed `main`, the clone's origin replaced by
the bare /srv/origin.git with `main` pushed to it, and the global git identity `e2e tester <e2e@example.invalid>`.

Timeouts: each `exec` runs its command under the container's `timeout -k 5 <s>`, which signals the command's whole
process group (so a child the command started dies with it); the host `docker exec` client has a backstop of
`<s> + 30`. The container's wall-clock limit (`timeout`, default 900 s, 2400 s for a `SLOW` scenario) collects the
artifacts and then removes the container with `docker rm -f`; the scenario's next `exec` fails and the status is
TIMEOUT.

Artifacts (`report.scenario_dir`): `status.txt` (`OK`, `RAISED <exception>` or `TIMEOUT`), `container.log`,
`git-status.txt`, `project-cache/` (the project's `.cache`, without venvs and bytecode) and `claude-projects/`
(`/home/tester/.claude/projects`: the session transcripts), every file passed through `report.redact`. A second
container of one scenario takes `suffix=`: its name ends `-<suffix>`, its artifacts go to `<id>/<suffix>/`.
"""
import atexit
import io
import os
import re
import shlex
import subprocess
import tarfile
import threading
import time
import unittest
from pathlib import PurePosixPath
from typing import NamedTuple

from harness import auth, image, report

PROJECT = '/work/project'
TIMEOUT = 900
SLOW_TIMEOUT = 2400
TAIL = 40
COLLECT_TIMEOUT = 120

_tag_lock = threading.Lock()
_tag = None
_v2_lock = threading.Lock()
_v2 = None
IDLE_MARGIN = 900  # seconds past the wall-clock limit (three digits at least: SETUP's `ready` matches them)
_live = set()
_live_lock = threading.Lock()

SETUP = r'''
set -euo pipefail
# the entrypoint (credentials) is done once it has exec'd `sleep <seconds>` (a child of docker's init, PID 1; the
# seconds have three digits or more, so this loop's own `sleep 0.1` never matches)
ready() { for p in /proc/[0-9]*; do tr '\0' ' ' < "$p/cmdline" 2>/dev/null | grep -Eq '^sleep [0-9]{3,} $' && return 0; done; return 1; }
for _ in $(seq 300); do ready && break; sleep 0.1; done
ready || { echo "setup: the entrypoint did not finish within 30 s" >&2; exit 1; }
tar -C /v2-src --exclude=./.git --exclude=./.cache -cf - . | tar -C /v2 -xf -
git init -q /v2
echo /v2-git/objects > /v2/.git/objects/info/alternates
if [ -n "$V2_REF" ]; then
    git -C /v2 update-ref "$V2_REF" "$V2_SHA"
    git -C /v2 symbolic-ref HEAD "$V2_REF"
else
    git -C /v2 update-ref --no-deref HEAD "$V2_SHA"
fi
if [ -f /v2-git/shallow ]; then cp /v2-git/shallow /v2/.git/shallow; fi  # a shallow host checkout
git -C /v2 read-tree HEAD
git -C /v2 update-index -q --refresh >/dev/null || true
git config --global user.name 'e2e tester'
git config --global user.email e2e@example.invalid
git config --global init.defaultBranch main
git clone -q --no-local --single-branch -b "$BRANCH" file:///opt/testbed.git /work/project
cd /work/project
git branch -m main
git remote remove origin
git init -q --bare /srv/origin.git
git remote add origin /srv/origin.git
git push -q -u origin main
'''


class Result(NamedTuple):
    code: int
    out: str
    err: str

    @property
    def ok(self):
        return self.code == 0


class ContainerError(RuntimeError):
    """A container that would not start or set up, or an `exec` that failed (`check=True`) or timed out; `.result`
    holds the failed command's Result when there is one."""

    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result


def idle_command(timeout):
    """What a container runs while the scenario execs into it: a sleep that ends a little after the wall-clock limit,
    so a container whose runner was killed ends itself instead of holding its access token until `--prune`."""
    return ['sleep', str(int(timeout) + IDLE_MARGIN)]


def image_tag():
    """The image the containers run: $OMC2E_IMAGE (run.py sets it once per run), else `image.ensure()`."""
    global _tag
    env = os.environ.get('OMC2E_IMAGE')
    if env:
        return env
    with _tag_lock:
        if _tag is None:
            _tag = image.ensure()
        return _tag


def v2_source():
    """(git dir with the objects, HEAD's ref or '', HEAD's sha) of the checkout under test."""
    global _v2
    with _v2_lock:
        if _v2 is None:
            def git(*args):
                return subprocess.run(['git', *args], cwd=report.REPO, capture_output=True, text=True, check=True,
                                      timeout=60).stdout.strip()
            common = git('rev-parse', '--path-format=absolute', '--git-common-dir')
            ref = subprocess.run(['git', 'symbolic-ref', '-q', 'HEAD'], cwd=report.REPO, capture_output=True,
                                 text=True, timeout=60).stdout.strip()
            _v2 = (common, ref, git('rev-parse', '--verify', 'HEAD^{commit}'))
        return _v2


def tail(text, n=TAIL):
    lines = text.rstrip('\n').splitlines()
    return '\n'.join(lines[-n:])


def show(cmd):
    text = cmd if isinstance(cmd, str) else shlex.join(cmd)
    return text if len(text) <= 2000 else text[:2000] + ' …'


class Container:
    """A scenario's container (a context manager). `exec`, `put`, `get` and `exists` act inside it; relative paths
    and the default working directory are the project, `/work/project`. `artifacts` is the host folder of the
    scenario's artifacts; `timed_out` is set once the wall-clock limit removed the container."""

    project = PROJECT

    def __init__(self, branch, scenario_id, *, live=False, env=None, cpus=2, memory='4g', timeout=TIMEOUT, suffix=''):
        self.branch = branch
        self.scenario_id = scenario_id
        self.live = live
        self.env = dict(env or {})
        self.cpus = cpus
        self.memory = memory
        self.timeout = timeout
        self.run = report.run_id()
        if suffix and not re.fullmatch(r'[a-z0-9][a-z0-9_.-]*', suffix):
            raise ValueError(f'Container suffix {suffix!r}: lower-case letters, digits, _ . - only')
        self.suffix = suffix
        self.name = f'omc2e-{self.run}-' + re.sub(r'[^a-z0-9_.-]', '-', scenario_id.lower()) + \
            (f'-a{report.attempt()}' if report.attempt() is not None else '') + (f'-{suffix}' if suffix else '')
        self.artifacts = report.scenario_dir(scenario_id, self.run)
        if suffix:
            self.artifacts = self.artifacts / suffix
            self.artifacts.mkdir(parents=True, exist_ok=True)
        self.timed_out = False
        self._lock = threading.Lock()
        self._collected = False
        self._removed = False
        self._timer = None

    # ---- lifecycle ------------------------------------------------------------------------------------------------

    def __enter__(self):
        try:
            tag = image_tag()
            common, ref, sha = v2_source()
            creds = auth.prepare(need_minutes=auth.need_minutes(self.timeout)) if self.live else None
            try:
                if creds:
                    report.add_secrets(secrets_of(creds.path))
                self._start(tag, common, creds)
                self._setup(ref, sha)
            finally:
                if creds:
                    creds.close()
        except BaseException as e:
            self._finish(type(e))
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        self._finish(exc_type)
        return False

    def _start(self, tag, common, creds):
        # --init: PID 1 reaps orphans, so a process killed by an exec timeout does not stay a zombie
        cmd = ['docker', 'run', '-d', '--rm', '--init', '--name', self.name, '--label', f'omc2e={self.run}',
               '--label', f'omc2e.scenario={self.scenario_id}', '--cpus', str(self.cpus), '--memory', self.memory,
               '--network', 'bridge', '-v', f'{report.REPO}:/v2-src:ro', '-v', f'{common}:/v2-git:ro']
        if creds:
            cmd += ['-v', f'{creds.path}:/creds:ro']
        for key, value in self.env.items():
            cmd += ['-e', f'{key}={value}']
        cmd += [tag, *idle_command(self.timeout)]
        with _live_lock:
            _live.add(self.name)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise ContainerError(f'docker run of {self.name} ({tag}) exited {r.returncode}:\n{tail(r.stderr)}')
        self._timer = threading.Timer(self.timeout, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _setup(self, ref, sha):
        r = self.exec(['bash', '-c', SETUP], check=False, timeout=300, cwd='/work',
                      env={'BRANCH': self.branch, 'V2_REF': ref, 'V2_SHA': sha})
        if not r.ok:
            raise ContainerError(f'setup of {self.name} on branch {self.branch} exited {r.code}:\n{tail(r.err)}', r)

    def _expire(self):
        with self._lock:
            if self._removed:
                return
            self.timed_out = True
            self._cleanup()

    def _cleanup(self):
        """Collect the artifacts and remove the container; never raises (a failure goes to cleanup-error.txt)."""
        try:
            self._collect()
        finally:
            try:
                self._remove()
            except Exception as e:  # noqa: BLE001 - cleanup must not mask the scenario's own exception
                try:
                    with open(self.artifacts / 'cleanup-error.txt', 'a', encoding='utf-8') as f:
                        f.write(report.redact(f'docker rm -f {self.name}: {type(e).__name__}: {e}\n'))
                except OSError:
                    pass

    def _finish(self, exc_type):
        if self._timer:
            self._timer.cancel()
        with self._lock:
            if not self._removed:
                self._cleanup()
            if self.timed_out:
                status = 'TIMEOUT'
            elif exc_type is not None:
                status = f'RAISED {exc_type.__name__}'
            else:
                status = 'OK'
            try:
                (self.artifacts / 'status.txt').write_text(status + '\n', encoding='utf-8')
            except OSError:
                pass

    def _remove(self):
        self._removed = True
        with _live_lock:
            _live.discard(self.name)
        subprocess.run(['docker', 'rm', '-f', self.name], capture_output=True, timeout=120)

    def _collect(self):
        """Copy the artifacts out (once), tolerating a container that has died."""
        if self._collected:
            return
        self._collected = True
        try:
            logs = subprocess.run(['docker', 'logs', self.name], capture_output=True, timeout=COLLECT_TIMEOUT)
            if logs.returncode == 0:
                self._write('container.log', logs.stdout + logs.stderr)
            status = self._raw(['git', 'status', '--short', '--branch', '--untracked-files=all'])
            if status.returncode == 0:
                self._write('git-status.txt', status.stdout)
            self._copy_tree(PROJECT, '.cache', 'project-cache')
            self._copy_tree('/home/tester/.claude', 'projects', 'claude-projects')
        except Exception as e:  # noqa: BLE001 - a dead or wedged container leaves fewer artifacts, nothing more
            try:
                self._write('collect-error.txt', f'{type(e).__name__}: {e}\n')
            except OSError:
                pass

    def _copy_tree(self, parent, name, dest):
        tarred = self._raw(['bash', '-c', 'test -d "$1/$2" || exit 0; tar -C "$1" -cf - '
                            '--exclude=venv --exclude=pycache --exclude=__pycache__ "$2"', '_', parent, name])
        if tarred.returncode or not tarred.stdout:
            return
        with tarfile.open(fileobj=io.BytesIO(tarred.stdout)) as tar:
            for member in tar:
                if not member.isfile():
                    continue
                rel = PurePosixPath(member.name)
                if rel.is_absolute() or '..' in rel.parts or rel.parts[:1] != (name,) or len(rel.parts) < 2:
                    continue
                data = tar.extractfile(member).read()
                self._write(str(PurePosixPath(dest, *rel.parts[1:])), data)

    def _write(self, rel, data):
        path = self.artifacts / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        text = data.decode('utf-8', 'surrogateescape') if isinstance(data, bytes) else data
        path.write_bytes(report.redact(text).encode('utf-8', 'surrogateescape'))

    def _raw(self, argv, timeout=COLLECT_TIMEOUT):
        return subprocess.run(['docker', 'exec', '-u', 'tester', '-w', PROJECT, self.name, *argv],
                              capture_output=True, timeout=timeout)

    # ---- acting inside --------------------------------------------------------------------------------------------

    def exec(self, cmd, *, check=True, timeout=120, env=None, cwd=None, input=None):
        """Run `cmd` (a str for `bash -lc`, or an argv list run as is) as tester in `cwd` (default the project);
        `env` adds variables for this call, `input` (str or bytes) is its stdin. Returns Result(code, out, err).
        Raises ContainerError when it runs over `timeout` seconds (its processes are killed), and with `check` when it
        exits non-zero; the message names the command and the last 40 lines of its stderr and stdout, never `env`.
        A str `cmd` runs in a login shell, whose /etc/profile resets PATH: put shims on PATH inside the command
        (`export PATH=/opt/shims:$PATH; …`); `env={'PATH': …}` with a str `cmd` raises ValueError."""
        if isinstance(cmd, str) and env and 'PATH' in env:
            raise ValueError('exec: a str cmd runs in a login shell that resets PATH, so env PATH would be ignored; '
                             'write `export PATH=<dir>:$PATH; <cmd>` in the command, or pass cmd as an argv list')
        argv = ['docker', 'exec']
        if input is not None:
            argv.append('-i')
        argv += ['-u', 'tester', '-w', cwd or PROJECT]
        for key, value in (env or {}).items():
            argv += ['-e', f'{key}={value}']
        inner = ['bash', '-lc', cmd] if isinstance(cmd, str) else [str(a) for a in cmd]
        argv += [self.name, 'timeout', '-k', '5', str(timeout), *inner]
        start = time.monotonic()
        try:
            data = input.encode() if isinstance(input, str) else input
            p = subprocess.run(argv, input=data, capture_output=True,
                               timeout=timeout + 30)
        except subprocess.TimeoutExpired as e:
            r = Result(124, (e.stdout or b'').decode(errors='replace'), (e.stderr or b'').decode(errors='replace'))
            raise ContainerError(self._message(cmd, r, f'timed out after {timeout} s'), r) from None
        r = Result(p.returncode, p.stdout.decode(errors='replace'), p.stderr.decode(errors='replace'))
        if r.code in (124, 137) and time.monotonic() - start >= timeout - 0.5:
            raise ContainerError(self._message(cmd, r, f'timed out after {timeout} s'), r)
        if check and not r.ok:
            raise ContainerError(self._message(cmd, r, f'exited {r.code}'), r)
        return r

    def _message(self, cmd, r, what):
        why = f' (the container was removed at its {self.timeout} s wall-clock limit)' if self.timed_out else ''
        return (f'{show(cmd)} {what} in {self.name}{why}\n--- stderr (last {TAIL} lines)\n{tail(r.err)}'
                f'\n--- stdout (last {TAIL} lines)\n{tail(r.out)}')

    def put(self, path, text):
        """Write `text` to `path` (parent folders created)."""
        self.put_bytes(path, text.encode())

    def put_bytes(self, path, data):
        """Write the bytes `data` to `path` unchanged (parent folders created)."""
        self.exec(['bash', '-c', 'mkdir -p -- "$(dirname -- "$1")" && cat > "$1"', '_', path], input=data)

    def get(self, path):
        """The text of the file `path`."""
        return self.exec(['cat', '--', path]).out

    def get_bytes(self, path, *, timeout=120):
        """The bytes of the file `path`, undecoded."""
        p = subprocess.run(['docker', 'exec', '-u', 'tester', '-w', PROJECT, self.name, 'timeout', '-k', '5',
                            str(timeout), 'cat', '--', path], capture_output=True, timeout=timeout + 30)
        if p.returncode:
            r = Result(p.returncode, '', p.stderr.decode(errors='replace'))
            raise ContainerError(self._message(['cat', '--', path], r, f'exited {r.code}'), r)
        return p.stdout

    def exists(self, path):
        return self.exec(['bash', '-c', 'test -e "$1" || test -L "$1"', '_', path], check=False).ok


class Scenario(unittest.TestCase):
    """Base of the scenario classes: `TIER` ('t0' or 'live'), `SLOW`, and `container(branch)` for the scenario whose
    id the running `test_<ID>_<slug>` method names (live when the tier is, the slow wall-clock limit when SLOW)."""

    TIER = 't0'
    SLOW = False

    @property
    def scenario_id(self):
        return report.scenario_id(self._testMethodName)

    def container(self, branch, **kwargs):
        kwargs.setdefault('live', self.TIER == 'live')
        kwargs.setdefault('timeout', SLOW_TIMEOUT if self.SLOW else TIMEOUT)  # suffix= for a second container
        return Container(branch, self.scenario_id, **kwargs)


def install_omc(c, *, extra='', check=True):
    """`cd /v2 && just install /work/project --no-launch [extra]`, the real recipe; its Result."""
    return c.exec(f'cd /v2 && just install {PROJECT} --no-launch {extra}'.rstrip(), check=check, timeout=300)


def apply_overlay(c):
    """Copy the branch's project definition `.omc-project/*` (bin/, hook/, config.yaml, AGENTS.md) over the installed
    `omc/` and commit it as `omc: project definition`."""
    if not c.exists(f'{PROJECT}/.omc-project'):
        raise ContainerError(f'branch {c.branch} has no .omc-project: apply_overlay needs a branch that carries the '
                             f'project overlay (main or a scenario branch)')
    if not c.exists(f'{PROJECT}/omc/VERSION'):
        raise ContainerError('apply_overlay: omc/ is not installed in the project; call install_omc(c) first')
    return c.exec('cp -a .omc-project/. omc/ && git add -A && git commit -q -m "omc: project definition"')


def secrets_of(creds_path):
    """The access token and the account's identity strings of the mounted credential files: redacted literally,
    whatever form they turn up in."""
    oauth = auth.read_json(os.path.join(creds_path, auth.CREDENTIALS)).get('claudeAiOauth') or {}
    account = auth.read_json(os.path.join(creds_path, auth.CONFIG)).get('oauthAccount') or {}
    values = [oauth.get('accessToken')] + (list(account.values()) if isinstance(account, dict) else [])
    return [v for v in values if isinstance(v, str) and len(v) >= 8]


def remove_all(run=None):
    """`docker rm -f` every container this process started and still holds (or, with `run`, every container of
    that run's label); the names removed."""
    with _live_lock:
        names = set(_live)
    if run:
        listed = subprocess.run(['docker', 'ps', '-a', '--filter', f'label=omc2e={run}', '--format', '{{.Names}}'],
                                capture_output=True, text=True, timeout=60).stdout.split()
        names.update(listed)
    if names:
        subprocess.run(['docker', 'rm', '-f', *sorted(names)], capture_output=True, timeout=120)
    return sorted(names)


atexit.register(remove_all)
