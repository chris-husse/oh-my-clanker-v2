"""Tests of tests/e2e/harness/container.py against the real e2e image. Tier: t0 (no credentials, no model calls).

Run from the repository root: `python3 -I tests/e2e/test_container.py`. Needs Docker: skips only when the docker CLI
is absent and fails when it is present but broken. The image is resolved by `image.ensure()` (built on the first run,
minutes) unless OMC2E_IMAGE names one. Artifacts go to a temporary root (OMC2E_ARTIFACTS)."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness import container, report  # noqa: E402
from harness.container import Container, ContainerError  # noqa: E402

HAS_DOCKER = shutil.which('docker') is not None


def docker(*args):
    return subprocess.run(['docker', *args], capture_output=True, text=True, timeout=60)


def running(name):
    return docker('ps', '-aq', '--filter', f'name=^{name}$').stdout.strip() != ''


@unittest.skipUnless(HAS_DOCKER, 'the docker CLI is absent')
class ContainerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='omc2e-test-container-')
        cls.env = {k: os.environ.get(k) for k in ('OMC2E_ARTIFACTS', 'OMC2E_RUN_ID')}
        os.environ['OMC2E_ARTIFACTS'] = cls.tmp.name
        os.environ['OMC2E_RUN_ID'] = report.new_run_id()
        cls.run_id = os.environ['OMC2E_RUN_ID']

    @classmethod
    def tearDownClass(cls):
        left = docker('ps', '-aq', '--filter', f'label=omc2e={cls.run_id}').stdout.split()
        if left:
            docker('rm', '-f', *left)
        for k, v in cls.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls.tmp.cleanup()

    def test_lifecycle_setup_and_artifacts(self):
        with Container('vanilla', 'T1') as c:
            name = c.name
            self.assertTrue(name.startswith(f'omc2e-{self.run_id}-'), name)
            self.assertTrue(running(name))
            labels = docker('inspect', '--format', '{{ index .Config.Labels "omc2e" }}', name).stdout.strip()
            self.assertEqual(labels, self.run_id)
            r = c.exec('echo out; echo err >&2; pwd; id -un', check=False)
            self.assertTrue(r.ok)
            self.assertEqual(r.out.split(), ['out', '/work/project', 'tester'])
            self.assertEqual(r.err.strip(), 'err')
            self.assertEqual(c.exec(['git', 'branch', '--show-current']).out.strip(), 'main')
            self.assertEqual(c.exec('git remote get-url origin').out.strip(), '/srv/origin.git')
            self.assertEqual(c.exec('git rev-parse origin/main').out, c.exec('git rev-parse HEAD').out)
            self.assertEqual(c.exec('git status --porcelain').out, '')
            self.assertEqual(c.exec('git config user.email').out.strip(), 'e2e@example.invalid')
            self.assertEqual(c.exec('git branch -a --format="%(refname)"').out.split(),
                             ['refs/heads/main', 'refs/remotes/origin/main'])
            self.assertTrue(c.exists('/v2/omc'))
            self.assertTrue(c.exists('/v2/install/install.py'))
            self.assertFalse(c.exists('/v2/.cache'))
            self.assertEqual(c.exec('git -C /v2 rev-parse HEAD').out.strip(),
                             subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True,
                                            cwd=os.path.dirname(os.path.dirname(HERE))).stdout.strip())
            c.exec('touch /v2/writable && rm /v2/writable')
            self.assertFalse(c.exec('touch /v2-src/x', check=False).ok)
            self.assertFalse(c.exists('/creds'))
            self.assertFalse(c.exists('/home/tester/.claude/.credentials.json'))
            c.put('notes/a.txt', 'line one\n"quoted" $HOME\n')
            self.assertEqual(c.get('notes/a.txt'), 'line one\n"quoted" $HOME\n')
            self.assertTrue(c.exists('/work/project/notes/a.txt'))
            self.assertFalse(c.exists('notes/missing'))
            c.exec('mkdir -p .cache/omc && echo gate log > .cache/omc/check.log')
            c.exec('mkdir -p /home/tester/.claude/projects/-work-project && '
                   'echo \'{"accessToken": "CANARY-TOKEN-99"}\' > /home/tester/.claude/projects/-work-project/s.jsonl')
        self.assertFalse(running(name))
        art = c.artifacts
        self.assertEqual(str(art), os.path.join(self.tmp.name, self.run_id, 'T1'))
        with open(art / 'status.txt') as f:
            self.assertEqual(f.read().strip(), 'OK')
        with open(art / 'project-cache' / 'omc' / 'check.log') as f:
            self.assertEqual(f.read(), 'gate log\n')
        with open(art / 'claude-projects' / '-work-project' / 's.jsonl') as f:
            text = f.read()
        self.assertNotIn('CANARY-TOKEN-99', text)
        self.assertIn('accessToken', text)
        self.assertTrue((art / 'container.log').exists())
        with open(art / 'git-status.txt') as f:
            self.assertIn('notes/', f.read())

    def test_check_raises_with_command_and_output_tail(self):
        with Container('vanilla', 'T2') as c:
            with self.assertRaises(ContainerError) as cm:
                c.exec('for i in $(seq 100); do echo "line $i" >&2; done; exit 3')
            msg = str(cm.exception)
            self.assertIn('exit 3', msg)
            self.assertIn('exited 3', msg)
            self.assertIn('line 100', msg)
            self.assertNotIn('line 60\n', msg)
            self.assertEqual(cm.exception.result.code, 3)
            self.assertEqual(c.exec(['false'], check=False).code, 1)

    def test_exec_timeout_kills_the_process_inside(self):
        with Container('vanilla', 'T3') as c:
            start = time.monotonic()
            with self.assertRaisesRegex(ContainerError, 'timed out after 2 s'):
                c.exec('sleep 300 & echo $! > /tmp/child.pid; wait', timeout=2)
            self.assertLess(time.monotonic() - start, 30)
            pid = c.get('/tmp/child.pid').strip()
            self.assertTrue(pid.isdigit(), pid)
            time.sleep(1)  # the group got TERM at 2 s; the reap is immediate, the second covers a loaded host
            # bash's builtin kill: the image has no /bin/kill (no procps), and a missing binary would pass vacuously
            probe = c.exec(['bash', '-c', 'kill -0 "$1" 2>/dev/null && echo alive || echo gone', '_', pid])
            self.assertEqual(probe.out.strip(), 'gone', f'pid {pid} survived the exec timeout')
            alive = c.exec('for p in /proc/[0-9]*; do tr "\\0" " " < $p/cmdline 2>/dev/null; echo; done '
                           '| grep -c "^sleep 300 " || true').out.strip()
            self.assertEqual(alive, '0')

    def test_exit_removes_the_container_when_the_body_raises(self):
        with self.assertRaises(ZeroDivisionError):
            with Container('vanilla', 'T4') as c:
                name = c.name
                1 / 0
        self.assertFalse(running(name))
        with open(c.artifacts / 'status.txt') as f:
            self.assertEqual(f.read().strip(), 'RAISED ZeroDivisionError')

    def test_wall_clock_timeout_kills_the_container(self):
        start = time.monotonic()
        c = Container('vanilla', 'T5', timeout=20)
        with self.assertRaises(ContainerError):
            with c:
                c.exec('sleep 200', timeout=300)
        self.assertLess(time.monotonic() - start, 120)
        self.assertTrue(c.timed_out)
        self.assertFalse(running(c.name))
        with open(c.artifacts / 'status.txt') as f:
            self.assertEqual(f.read().strip(), 'TIMEOUT')

    def test_second_container_suffix_bytes_and_path_guard(self):
        with Container('vanilla', 'T9') as a, Container('vanilla', 'T9', suffix='peer') as b:
            self.assertEqual(b.name, a.name + '-peer')
            self.assertEqual(b.artifacts, a.artifacts / 'peer')
            self.assertTrue(running(a.name) and running(b.name))
            data = bytes(range(256)) + b'\r\n\xff\xfe'
            b.put_bytes('blob.bin', data)
            self.assertEqual(b.get_bytes('blob.bin'), data)
            with self.assertRaisesRegex(ValueError, 'PATH'):
                a.exec('echo $PATH', env={'PATH': '/opt/shims'})
            self.assertEqual(a.exec(['printenv', 'PATH'], env={'PATH': '/opt/shims:/usr/bin'}).out.strip(),
                             '/opt/shims:/usr/bin')
        for c in (a, b):
            self.assertFalse(running(c.name))
            with open(c.artifacts / 'status.txt') as f:
                self.assertEqual(f.read().strip(), 'OK')
        with self.assertRaises(ValueError):
            Container('vanilla', 'T9', suffix='Bad Name')

    def test_cleanup_failure_never_masks_the_body(self):
        real = subprocess.run

        def broken_rm(argv, *args, **kwargs):
            if argv[:3] == ['docker', 'rm', '-f']:
                raise subprocess.TimeoutExpired(argv, 120)
            return real(argv, *args, **kwargs)

        c = Container('vanilla', 'T10')
        patcher = mock.patch.object(container.subprocess, 'run', broken_rm)  # active through __exit__
        started = False
        try:
            with self.assertRaises(KeyError):
                with c:
                    patcher.start()
                    started = True
                    raise KeyError('the body')
            patcher.stop()
            started = False
            with open(c.artifacts / 'status.txt') as f:
                self.assertEqual(f.read().strip(), 'RAISED KeyError')
            with open(c.artifacts / 'cleanup-error.txt') as f:
                self.assertIn('TimeoutExpired', f.read())
        finally:
            if started:
                patcher.stop()
            docker('rm', '-f', c.name)

    def test_unknown_branch_fails_setup_and_leaves_nothing(self):
        c = Container('no-such-branch', 'T6')
        with self.assertRaisesRegex(ContainerError, 'no-such-branch'):
            with c:
                pass
        self.assertFalse(running(c.name))
        with open(c.artifacts / 'status.txt') as f:
            self.assertEqual(f.read().strip(), 'RAISED ContainerError')

    def test_install_and_overlay_helpers(self):
        with Container('fault/e2e-red', 'T7') as c:
            r = container.install_omc(c)
            self.assertTrue(r.ok)
            c.exec('git add -A && git commit -qm "omc: install"')
            container.apply_overlay(c)
            self.assertEqual(c.exec('git log -1 --format=%s').out.strip(), 'omc: project definition')
            self.assertEqual(c.exec('git status --porcelain').out, '')
            self.assertEqual(c.get('omc/AGENTS.md'), c.get('.omc-project/AGENTS.md'))
            self.assertTrue(c.exec('test -x omc/bin/check && test -x omc/bin/verify', check=False).ok)
        with Container('vanilla', 'T8') as c:
            container.install_omc(c)
            with self.assertRaisesRegex(ContainerError, 'no .omc-project'):
                container.apply_overlay(c)


@unittest.skipUnless(HAS_DOCKER, 'the docker CLI is absent')
class PruneTest(unittest.TestCase):
    def test_prune_removes_a_stray_labelled_container(self):
        tag = container.image_tag()
        run = f'stray-{report.new_run_id()}'
        name = f'omc2e-{run}'
        r = docker('run', '-d', '--rm', '--name', name, '--label', f'omc2e={run}', tag, 'sleep', 'infinity')
        self.assertEqual(r.returncode, 0, r.stderr)
        try:
            # scoped to its own label, so another e2e run's containers on this host are left alone
            p = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'run.py'), '--prune', '--label-run', run],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn(name, p.stdout)
            self.assertFalse(running(name))
            self.assertIn('1 omc2e container(s) removed', p.stdout)
        finally:
            docker('rm', '-f', name)


if __name__ == '__main__':
    unittest.main()
