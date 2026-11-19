"""Tests of omc/tools/done.py, `just omc gate passed | skip`, `reviewed [--record]` and `settled [--record]`: the
records of the record's "Is it done: four records and one comparison" (D16, D23)
and the comparison that says whether one holds for the tree of now. Run from the repository root:
UV_PROJECT_ENVIRONMENT=.cache/venv uv run --frozen python -I -X pycache_prefix=.cache/pycache omc/tools/test_omc_done.py
Each case gets its own temporary repository from omc_fixtures' `Repo` (a bare origin.git and a work clone on
main, the caller's GIT_ variables removed and a private GIT_CONFIG_GLOBAL); the verbs run through `omc.main` in this
process under that environment, and CliTest runs the entry as a subprocess. A gate run is the gate tool's status
file, written here in its contract's form (docs/tools/gates.md › "The status file")."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves the script's directory off the path
import config  # noqa: E402
import done  # noqa: E402
import omc  # noqa: E402
from omc_fixtures import Repo  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(HERE))
GATES = os.path.join(ROOT, 'src', 'tools', 'gates')
CODE = 'src/a.txt'
SHOT = 'docs/screens/shots/en/x.png'
BASELINE = 'test/e2e/baseline/x.json'


def short(repo, ref='HEAD'):
    return repo.git('rev-parse', '--short=8', ref).strip()


def write_run(root, pid, head, stage='check', verdict='passed', partial=False, dirty=False, worktree_id=None,
              started=None):
    """The gate tool's status file `.cache/gates/runs/<pid>.json` of a finished run at [head] (8 characters);
    [worktree_id] that of [root] when not given."""
    status = {'ok': verdict == 'passed', 'pid': pid, 'stage': stage, 'state': 'done', 'verdict': verdict,
              'partial': partial, 'holds': stage != 'check', 'started': started or time.strftime('%Y-%m-%dT%H:%M:%S'),
              'elapsed': 1.0, 'head': head, 'dirty': dirty, 'current_step': None, 'failures': [], 'steps': [],
              'log': f'/tmp/apuntalo-gates/x/{stage}-{pid}.log',
              'worktree_id': done.worktree_id(root) if worktree_id is None else worktree_id, 'prefix': 'apuntalo'}
    path = os.path.join(root, '.cache', 'gates', 'runs', f'{pid}.json')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(status, f)
    return path


class DoneTest(unittest.TestCase):
    """The verbs through `omc.main`, in this process (a Python start per call would put the file far over its time),
    in the work clone and under the fixture's environment; CliTest runs the entry itself."""

    def setUp(self):
        self.repo = Repo.make_repo()
        self.addCleanup(self.repo.cleanup)
        self.repo.git('checkout', '-q', '-b', 'feature/x')
        self.repo.commit(CODE, 'a\n', 'code')
        env = mock.patch.dict(os.environ, self.repo.env, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def omc(self, *args):
        """`just omc <args>` in the work clone: (exit code, stdout, stderr) as a CompletedProcess."""
        out, err, here = io.StringIO(), io.StringIO(), os.getcwd()
        os.chdir(self.repo.work)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = omc.main(list(args))
        finally:
            os.chdir(here)
        return subprocess.CompletedProcess(args, code, out.getvalue(), err.getvalue())

    def ok(self, *args):
        """`just omc <args>`, which exits 0 and prints nothing."""
        r = self.omc(*args)
        self.assertEqual((r.returncode, r.stdout), (0, ''), r.stderr)

    def answer(self, code, *args):
        """The one line of `just omc <args>`, which exited [code]."""
        r = self.omc(*args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertEqual(r.stdout.count('\n'), 1, r.stdout)
        return r.stdout.strip()

    def assertRefused(self, *args):
        r = self.omc(*args)
        self.assertEqual((r.returncode, r.stdout), (2, ''), r.stderr)
        self.assertTrue(r.stderr.startswith('error: '), r.stderr)
        return r.stderr

    def run_here(self, pid=100, head=None, **kw):
        return write_run(self.repo.work, pid, head or short(self.repo), **kw)

    def passed(self, gate='check'):
        return self.answer(0, 'gate', 'passed', gate)

    def not_passed(self, gate='check'):
        line = self.answer(1, 'gate', 'passed', gate)
        self.assertTrue(line.startswith('not passed: '), line)
        return line

    # ------------------------------------------------------------------------------------------- a gate run holds
    def test_a_full_clean_passed_run_holds(self):
        self.run_here(pid=4242)
        self.assertEqual(self.passed(), f'passed: run 4242 at {short(self.repo)}')

    def test_a_message_only_amend_holds_for_gate_and_review(self):
        self.run_here()
        self.ok('reviewed', '--record')
        self.repo.git('commit', '-q', '--amend', '-m', 'described')
        self.passed()
        self.assertTrue(self.answer(0, 'reviewed').startswith('reviewed at '))

    def test_a_squash_holds(self):
        self.repo.commit('src/b.txt', 'b\n', 'second')
        self.run_here()
        self.repo.git('reset', '-q', '--soft', 'main')
        self.repo.git('commit', '-q', '-m', 'one commit')
        self.passed()

    def test_a_changed_shot_holds_for_a_gate_not_a_review(self):
        self.run_here()
        self.ok('reviewed', '--record')
        self.repo.commit(SHOT, 'png\n', 'judged shot')
        self.passed()
        line = self.answer(1, 'reviewed')
        self.assertTrue(line.startswith('not reviewed: ') and line.endswith(f'does not hold: {SHOT}'), line)

    def test_a_baseline_advance_holds_for_both(self):
        self.run_here()
        self.ok('reviewed', '--record')
        self.repo.commit(BASELINE, '{}\n', 'baseline')
        self.repo.write('tasks/x.md', 'brief\n')
        self.passed()
        self.answer(0, 'reviewed')

    def test_a_code_change_holds_for_nothing(self):
        self.run_here(pid=7)
        self.ok('reviewed', '--record')
        old = short(self.repo)
        self.repo.commit(CODE, 'changed\n', 'fix')
        self.assertEqual(self.not_passed(), f'not passed: run 7 at {old} does not hold: {CODE}')
        self.assertTrue(self.answer(1, 'reviewed').endswith(f'does not hold: {CODE}'))

    def test_an_untracked_code_file_holds_for_nothing(self):
        self.run_here(pid=7)
        self.ok('reviewed', '--record')
        self.repo.write('src/new.txt', 'new\n')
        self.assertTrue(self.not_passed().endswith('does not hold: src/new.txt'))
        self.assertTrue(self.answer(1, 'reviewed').endswith('does not hold: src/new.txt'))

    # ---------------------------------------------------------------------------------------- a gate run does not
    def test_a_partial_run_does_not_hold(self):
        self.run_here(partial=True)
        self.assertEqual(self.not_passed(), 'not passed: no full passed run started on a clean tree')

    def test_a_run_started_dirty_does_not_hold(self):
        self.run_here(dirty=True)
        self.assertEqual(self.not_passed(), 'not passed: no full passed run started on a clean tree')

    def test_a_failed_run_does_not_hold(self):
        self.run_here(verdict='failed')
        self.not_passed()

    def test_a_verify_run_does_not_answer_for_check(self):
        self.run_here(stage='verify')
        self.not_passed('check')
        self.passed('verify')

    def test_a_pruned_run_does_not_hold(self):
        path = self.run_here()
        self.passed()
        os.remove(path)  # the gate tool pruned it after seven days
        self.assertEqual(self.not_passed(), 'not passed: no full passed run started on a clean tree')

    def test_a_commit_git_cannot_find_does_not_hold(self):
        self.run_here(pid=9, head='deadbeef')
        self.assertEqual(self.not_passed(), 'not passed: run 9 at deadbeef does not hold: the commit is gone')

    def test_another_worktrees_run_is_not_read(self):
        self.run_here(worktree_id='ffffffff')
        self.not_passed()

    def test_a_file_that_does_not_parse_is_skipped(self):
        self.run_here(pid=5)
        broken = os.path.join(self.repo.work, '.cache', 'gates', 'runs', '6.json')
        with open(broken, 'w', encoding='utf-8') as f:
            f.write('{"stage": "check", ')
        self.assertTrue(self.passed().startswith('passed: run 5 at '))

    def test_the_newest_run_that_holds_answers(self):
        self.run_here(pid=1, started='2026-11-17T10:00:00')
        self.run_here(pid=2, started='2026-11-17T11:00:00')
        self.assertTrue(self.passed().startswith('passed: run 2 at '))

    # ------------------------------------------------------------------------------------------------------ a skip
    def test_a_skip_answers_true(self):
        self.ok('gate', 'skip', 'verify')
        sha = self.repo.git('rev-parse', 'HEAD').strip()
        with open(os.path.join(self.repo.work, '.cache', 'omc', 'skips', sha), encoding='utf-8') as f:
            self.assertEqual(f.read(), 'verify\n')
        self.assertEqual(self.passed('verify'), f'skipped by the owner at {sha[:8]}')
        self.not_passed('check')
        self.repo.commit(CODE, 'changed\n', 'fix')
        self.assertTrue(self.not_passed('verify').endswith(f'does not hold: {CODE}'))

    def test_a_second_skip_appends_its_gate(self):
        self.ok('gate', 'skip', 'verify')
        self.ok('gate', 'skip', 'check')
        self.ok('gate', 'skip', 'check')
        sha = self.repo.git('rev-parse', 'HEAD').strip()
        with open(os.path.join(self.repo.work, '.cache', 'omc', 'skips', sha), encoding='utf-8') as f:
            self.assertEqual(f.read(), 'verify\ncheck\n')
        self.passed('check')

    def test_a_skip_on_a_dirty_tree_is_refused(self):
        self.repo.write(CODE, 'changed\n')
        self.assertIn(CODE, self.assertRefused('gate', 'skip', 'check'))
        self.assertFalse(os.path.exists(os.path.join(self.repo.work, '.cache', 'omc', 'skips')))

    # ------------------------------------------------------------------------------------------ reviewed, settled
    def test_reviewed_record_then_reviewed(self):
        self.assertEqual(self.answer(1, 'reviewed'), 'not reviewed: no review recorded')
        self.ok('reviewed', '--record')
        sha = self.repo.git('rev-parse', 'HEAD').strip()
        with open(os.path.join(self.repo.work, '.cache', 'omc', 'reviewed', f'{sha}.json'), encoding='utf-8') as f:
            rec = json.load(f)
        self.assertEqual(sorted(rec), ['at', 'head'])
        self.assertEqual(rec['head'], sha)
        self.assertEqual(self.answer(0, 'reviewed'), f'reviewed at {sha[:8]}')

    def test_review_record_refuses_uncovered_changes(self):
        self.repo.write(SHOT, 'png\n')
        self.assertIn(SHOT, self.assertRefused('reviewed', '--record'))
        self.assertFalse(os.path.exists(os.path.join(self.repo.work, '.cache', 'omc', 'reviewed')))
        os.remove(os.path.join(self.repo.work, SHOT))
        self.repo.write(BASELINE, '{}\n')
        self.ok('reviewed', '--record')

    def test_settled_holds_until_anything_but_tasks_and_plans_changes(self):
        self.assertEqual(self.answer(1, 'settled'), 'not settled: nothing settled recorded')
        self.ok('settled', '--record')
        self.repo.commit('tasks/x.md', 'brief\n', 'brief')
        self.assertTrue(self.answer(0, 'settled').startswith('settled at '))
        self.repo.commit('docs/superpowers/plans/x-plan.md', 'plan\n', 'Plan: x')
        self.assertTrue(self.answer(0, 'settled').startswith('settled at '))
        self.repo.write('docs/superpowers/plans/x-plan.md', 'plan, a task ticked\n')
        self.assertTrue(self.answer(0, 'settled').startswith('settled at '))
        self.repo.write(CODE, 'x\n')
        self.assertTrue(self.answer(1, 'settled').endswith(f'does not hold: {CODE}'))
        self.assertIn(CODE, self.assertRefused('settled', '--record'))

    def test_gate_keep_from_config(self):
        self.repo.set_config('screenshots: [docs/screens/shots/**]', 'screenshots: ["shots/**"]')
        self.repo.set_config('plans: docs/superpowers/plans/', 'plans: plans/')
        self.run_here()
        self.repo.commit('shots/en/x.png', 'png\n', 'judged shot')
        self.repo.commit('plans/x-plan.md', 'plan\n', 'Plan: x')
        self.repo.write('omc/bin/check.md', 'the gate note\n')
        self.passed()
        self.repo.write('docs/superpowers/plans/x-plan.md', 'plan\n')  # the default folder, not this project's
        self.assertTrue(self.not_passed().endswith('docs/superpowers/plans/x-plan.md'))
        os.remove(os.path.join(self.repo.work, 'docs/superpowers/plans/x-plan.md'))
        self.passed()
        self.repo.write('src/b.txt', 'b\n')
        self.assertTrue(self.not_passed().endswith('src/b.txt'))


class CliTest(unittest.TestCase):
    """The entry itself, `python3 -I omc/tools/omc.py`, over one repository."""

    def setUp(self):
        self.repo = Repo.make_repo()
        self.addCleanup(self.repo.cleanup)

    def test_the_verbs_through_the_entry(self):
        r = self.repo.omc('gate', 'passed', 'check')
        self.assertEqual((r.returncode, r.stdout), (1, 'not passed: no full passed run started on a clean tree\n'))
        write_run(self.repo.work, 3, short(self.repo))
        r = self.repo.omc('gate', 'passed', 'check')
        self.assertEqual((r.returncode, r.stdout), (0, f'passed: run 3 at {short(self.repo)}\n'))
        self.assertEqual(self.repo.omc('reviewed', '--record').returncode, 0)
        self.assertEqual(self.repo.omc('reviewed').returncode, 0)
        self.repo.write(CODE, 'x\n')
        r = self.repo.omc('settled', '--record')
        self.assertEqual((r.returncode, r.stdout), (2, ''))
        self.assertTrue(r.stderr.startswith('error: '), r.stderr)
        self.assertEqual(self.repo.omc('gate', 'passed', 'build').returncode, 2)


class ComparisonTest(unittest.TestCase):
    """The comparison in-process, over one repository the cases only read."""

    @classmethod
    def setUpClass(cls):
        cls.repo = Repo.make_repo()
        cls.env = mock.patch.dict(os.environ, cls.repo.env, clear=True)
        cls.env.start()
        cls.repo.git('checkout', '-q', '-b', 'feature/x')
        cls.old = cls.repo.commit(CODE, 'a\n', 'code')
        cls.repo.commit(SHOT, 'png\n', 'shot')
        cls.repo.write('tasks/x.md', 'brief\n')

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.repo.cleanup()

    def test_changed_paths_are_the_tree_and_the_untracked_files_against_the_commit(self):
        self.assertEqual(done.changed_paths(self.repo.work, self.old), [SHOT, 'tasks/x.md'])
        self.assertIsNone(done.changed_paths(self.repo.work, 'deadbeef'))

    def test_holds_names_the_paths_its_list_does_not_keep(self):
        paths = config.load(self.repo.work).paths
        self.assertEqual(done.holds(self.repo.work, self.old, done.gate_keep(paths)), (True, []))
        self.assertEqual(done.holds(self.repo.work, self.old, done.review_keep(paths)), (False, [SHOT]))
        self.assertEqual(done.holds(self.repo.work, 'deadbeef', done.gate_keep(paths)),
                         (False, ['the commit is gone']))

    @unittest.skip('Task 3')
    def test_the_worktree_id_is_the_gate_tools(self):
        sys.path.insert(0, GATES)  # instance.py imports runner
        try:
            spec = importlib.util.spec_from_file_location('gates_instance', os.path.join(GATES, 'instance.py'))
            instance = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(instance)
        finally:
            sys.path.remove(GATES)
        self.assertEqual(done.worktree_id(self.repo.work), instance.worktree_id(self.repo.work))
        self.assertEqual(done.worktree_id(ROOT), instance.worktree_id(ROOT))


if __name__ == '__main__':
    unittest.main()
