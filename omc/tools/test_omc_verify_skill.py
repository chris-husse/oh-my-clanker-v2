"""Tests of omc/terminals/verify/SKILL.md, the /verify terminal: its `args:` input and the held-run protocol (a gate log
whose last line is `OMC_HOLD <dir>` is a run held on purpose, never stuck, never killed). Run from the repository root:
UV_PROJECT_ENVIRONMENT=.cache/venv uv run --frozen python -I -X pycache_prefix=.cache/pycache omc/tools/test_omc_verify_skill.py"""
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SKILL = os.path.join(REPO, 'omc', 'terminals', 'verify', 'SKILL.md')


def skill_text():
    with open(SKILL, encoding='utf-8') as f:
        return f.read()


def flat(text):
    """The text with every run of whitespace one space, so a sentence wrapped over lines is found as one."""
    return re.sub(r'\s+', ' ', text)


class VerifySkillTest(unittest.TestCase):
    def test_args_input_is_documented(self):
        text = skill_text()
        self.assertRegex(text, r'`args: <ARGS>`')
        self.assertIn('just omc gate run verify <ARGS>', flat(text))

    def test_held_run_marker_and_briefing_are_named(self):
        text = skill_text()
        self.assertIn('OMC_HOLD <dir>', text)
        self.assertIn('omc/bin/verify.hold.md', text)

    def test_held_run_is_confined_to_the_targets_directory(self):
        text = flat(skill_text())
        self.assertIn('<root>/target/', text)
        self.assertIn('`needs_user`', text)

    def test_stuck_detection_excludes_a_held_run(self):
        text = flat(skill_text())
        self.assertIn('the stuck-detection is suspended while that holds', text)
        self.assertIn('never killed', text)

    def test_held_target_path_is_resolved_not_prefix_matched(self):
        text = flat(skill_text())
        self.assertIn('everything after `OMC_HOLD ` to the end of the line', text)
        self.assertIn('taken from `<root>`', text)
        self.assertIn('t=$(CDPATH= cd -P -- target 2>/dev/null && pwd -P)', text)
        self.assertIn('d=$(CDPATH= cd -P -- "$dir" 2>/dev/null && pwd -P)', text)
        self.assertIn('case "$d" in "$t"/?*) echo held;; esac', text)
        self.assertNotIn('realpath', text)

    def test_held_dir_text_is_vetted_and_the_tool_named(self):
        text = flat(skill_text())
        self.assertIn('a single or double quote, a backtick, a `$`, a backslash or a newline is `needs_user` at once, '
                      'before it is put', text)
        self.assertIn("dir='<dir>'", text)
        self.assertNotIn('GNU', text)
        self.assertNotIn('grealpath', text)
        self.assertIn('which fails closed', text)

    def test_held_rule_needs_a_live_run(self):
        text = flat(skill_text())
        self.assertIn('only while `kill -0 <pid>` succeeds and no exit file exists', text)
        self.assertIn('otherwise step 6 applies (step 5, when the exit file is there) and the stale marker is not followed', text)

    def test_suspension_needs_a_repeating_marker(self):
        text = flat(skill_text())
        self.assertIn('the log grew within the last two minutes', text)
        self.assertIn('naming the pid', text)

    def test_never_end_a_turn_held_is_after_the_release(self):
        self.assertIn('once the project\'s release has run, never end a turn with the run still held', flat(skill_text()))

    def test_a_held_run_keeps_one_verify_slot(self):
        self.assertIn('keeps its `verify` slot', flat(skill_text()))

    def test_a_held_run_may_run_investigate_and_nothing_else(self):
        text = flat(skill_text())
        self.assertIn('`/investigate <env>`', text)
        self.assertIn('and the inline, agent-free `/explain` that `/investigate` itself runs: only those, only on a held run, '
                      'only as the hold note and its env briefing say', text)
        self.assertIn('passes the skill the lead the note names', text)
        self.assertIn('No other skill and no other agent is started on a held run', text)

    def test_the_held_investigation_is_unattended(self):
        text = flat(skill_text())
        self.assertIn('On a held run the investigation is unattended: it never asks', text)
        self.assertIn("it returns `BLOCKED: <cause>` or one of the results the project's env briefing names, and the hold "
                      'note routes each of those', text)
        self.assertNotIn('decides whether it dispatches workers or asks', text)

    def test_blocked_ends_the_work_on_the_run_without_a_fix(self):
        text = flat(skill_text())
        self.assertIn("`BLOCKED:` always ends this terminal's work on that run: release the run and end `needs_user` with "
                      'the error, and no fix', text)
        self.assertIn('The terminal never relays a question to the owner', text)

    def test_a_refusal_missing_skill_or_usage_line_counts_as_blocked(self):
        text = flat(skill_text())
        self.assertIn('A refusal, a missing skill or a usage line from `/investigate` counts as `BLOCKED:`, never a reason '
                      'to investigate or fix another way', text)

    def test_never_list_forbids_other_agents_and_skills_but_names_the_exception(self):
        never = flat(skill_text().split('## Never', 1)[1])
        self.assertIn('Never start an agent or a skill that starts one or that talks to the owner', never)
        self.assertIn('the one exception is `/investigate <env>` of a held run', never)
        self.assertIn('the inline `/explain` it runs, only as the project\'s hold note and env briefing say', never)
        self.assertIn('no other skill or agent', never)
        self.assertIn('a question of that investigation is never relayed to the owner (it is a `BLOCKED:` result); its '
                      "`BLOCKED:` ends the terminal's work on the run with release and `needs_user` carrying its error, and "
                      'is never fixed around', never)
        self.assertNotIn('`BLOCKED:` of that investigation is never relayed', never)

    def test_the_terminal_does_not_investigate_itself(self):
        text = flat(skill_text())
        self.assertNotRegex(text, r'it investigates[^.]*\bitself\b')
        self.assertNotIn('investigates and releases', text)
        self.assertIn('the hold note may have it run is `/investigate <env>`', text)


class GateTerminalsStopTheRunnerTest(unittest.TestCase):
    """A stop is `kill <runner pid>`: SIGTERM to `just`'s pid ends `just` and leaves the gate runner (python) running."""
    GATES = ('check', 'build', 'verify')

    def text(self, gate):
        path = os.path.join(REPO, 'omc', 'terminals', gate, 'SKILL.md')
        with open(path, encoding='utf-8') as f:
            return flat(f.read())

    def test_no_terminal_stops_a_run_through_the_printed_pid(self):
        for gate in self.GATES:
            with self.subTest(gate=gate):
                self.assertNotIn('`kill <pid>`', self.text(gate))

    def test_each_terminal_resolves_and_kills_the_runner_pid(self):
        for gate in self.GATES:
            with self.subTest(gate=gate):
                text = self.text(gate)
                self.assertIn("The line it prints is `just`'s pid, `<pid>`, not the runner's", text)
                self.assertIn(f'the python process `omc/tools/omc.py gate run {gate}`', text)
                self.assertIn('pgrep -P', text)
                self.assertIn('`kill <runner pid>`', text)
                self.assertIn('the exit file is waited for', text)
                self.assertIn('the run already ended', text)
                self.assertIn("ps -o args= -p \"$x\" | grep -q 'omc/tools/omc.py'", text)
                self.assertIn('for x in $(pgrep -P "$p")', text)
                self.assertIn('p=$c; done; echo "$p"', text)
                self.assertIn('It prints the deepest descendant whose command names `omc/tools/omc.py`', text)
                self.assertNotIn('run it again on that child', text)
                self.assertNotIn('is a shell', text)

    def test_the_stuck_rule_stops_the_runner(self):
        for gate in ('check', 'verify'):
            with self.subTest(gate=gate):
                self.assertIn('stop the run (`kill <runner pid>`, then wait for the exit file)', self.text(gate))


def runner_snippet(gate):
    """The bash one-liner resolving the runner pid: the first fenced bash block of the gate's skill holding `pgrep -P`."""
    path = os.path.join(REPO, 'omc', 'terminals', gate, 'SKILL.md')
    with open(path, encoding='utf-8') as f:
        blocks = re.findall(r'```bash\n(.*?)```', f.read(), re.S)
    return next(b.strip() for b in blocks if 'pgrep -P' in b)


FAKE_RUNNER = """\
# a stand-in for `just` -> sh -> uv -> the python runner -> the gate command: this file is run as `sh <path> <depth>`
depth=$1
if [ "$depth" -gt 0 ]; then
    sh "$0" $((depth - 1)) &
    wait
else
    echo $$ > "$D/runner.pid"
    sh "$D/bin/gate" &
    wait
fi
"""


@unittest.skipUnless(shutil.which('pgrep') and shutil.which('ps') and shutil.which('bash'), 'needs pgrep, ps and bash')
class RunnerSnippetTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        os.makedirs(os.path.join(self.dir, 'omc', 'tools'))
        os.makedirs(os.path.join(self.dir, 'bin'))
        self.runner = os.path.join(self.dir, 'omc', 'tools', 'omc.py')
        with open(self.runner, 'w') as f:
            f.write(FAKE_RUNNER)
        with open(os.path.join(self.dir, 'bin', 'gate'), 'w') as f:
            f.write(f'touch {shlex.quote(self.dir)}/gate.started\nsleep 60 &\nwait\n')

    def start(self, depth):
        """The root, `just`'s stand-in (its args hold no omc/tools/omc.py), the fake runner `depth` levels under it."""
        env = dict(os.environ, D=self.dir)
        proc = subprocess.Popen(['bash', '-c', f'sh {shlex.quote(self.runner)} {depth} & wait', 'just'], env=env,
                                start_new_session=True)
        self.addCleanup(self.stop, proc)
        for _ in range(100):
            if os.path.exists(os.path.join(self.dir, 'gate.started')):
                return proc
            time.sleep(0.05)
        self.fail('the fake gate did not start')

    @staticmethod
    def stop(proc):
        try:
            os.killpg(proc.pid, 9)
        except ProcessLookupError:
            pass
        proc.wait()

    def resolve(self, gate, pid):
        out = subprocess.run(['bash', '-c', runner_snippet(gate).replace('<pid>', str(pid))], capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_the_deepest_process_naming_omc_py_is_the_runner_not_a_shell_hop(self):
        for gate in ('check', 'build', 'verify'):
            with self.subTest(gate=gate):
                for name in ('gate.started', 'runner.pid'):
                    if os.path.exists(os.path.join(self.dir, name)):
                        os.remove(os.path.join(self.dir, name))
                proc = self.start(2)
                with open(os.path.join(self.dir, 'runner.pid')) as f:
                    runner = f.read().strip()
                got = self.resolve(gate, proc.pid)
                self.assertEqual(got, runner)
                self.assertNotEqual(got, str(proc.pid))
                self.stop(proc)

    def test_without_a_descendant_it_prints_the_given_pid(self):
        sleeper = subprocess.Popen(['sleep', '60'])
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait()))
        self.assertEqual(self.resolve('verify', sleeper.pid), str(sleeper.pid))


def held_snippet():
    """The bash one-liner of the held-run check: the first fenced bash block holding `pwd -P`."""
    for block in re.findall(r'```bash\n(.*?)```', skill_text(), re.S):
        if 'pwd -P' in block:
            return block.strip()
    raise AssertionError('no held-run snippet in the skill')


class HeldSnippetTest(unittest.TestCase):
    """The snippet extracted from the skill, run in a scratch root, for what it prints as `<dir>` varies."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)

    def mkdir(self, rel):
        os.makedirs(os.path.join(self.root, rel), exist_ok=True)
        return os.path.join(self.root, rel)

    def run_snippet(self, d):
        cmd = held_snippet().replace('<root>', shlex.quote(self.root)).replace('<dir>', d)
        r = subprocess.run(['bash', '-c', cmd], capture_output=True, text=True)
        return r.stdout.strip()

    def test_a_directory_under_target_is_held(self):
        self.mkdir('target/a')
        self.assertEqual(self.run_snippet(os.path.join(self.root, 'target', 'a')), 'held')

    def test_a_relative_dir_is_taken_from_the_root(self):
        self.mkdir('target/a')
        self.assertEqual(self.run_snippet('target/a'), 'held')

    def test_a_path_with_a_space_is_held(self):
        self.mkdir('target/a b')
        self.assertEqual(self.run_snippet(os.path.join(self.root, 'target', 'a b')), 'held')

    def test_no_target_directory_holds_nothing(self):
        self.assertEqual(self.run_snippet('/etc'), '')
        self.assertEqual(self.run_snippet('/'), '')

    def test_a_directory_outside_target_is_not_held(self):
        self.mkdir('target')
        self.assertEqual(self.run_snippet('/etc'), '')

    def test_dotdot_out_of_target_is_not_held(self):
        self.mkdir('target/a')
        self.mkdir('x')
        self.assertEqual(self.run_snippet(os.path.join(self.root, 'target', '..', 'x')), '')
        self.assertEqual(self.run_snippet('target/a/../../x'), '')

    def test_a_symlink_out_of_target_is_not_held(self):
        self.mkdir('target')
        outside = self.mkdir('outside')
        os.symlink(outside, os.path.join(self.root, 'target', 'link'))
        self.assertEqual(self.run_snippet(os.path.join(self.root, 'target', 'link')), '')

    def test_a_sibling_with_the_same_prefix_is_not_held(self):
        self.mkdir('target')
        self.mkdir('target-evil/x')
        self.assertEqual(self.run_snippet(os.path.join(self.root, 'target-evil', 'x')), '')

    def test_target_itself_and_a_missing_dir_are_not_held(self):
        self.mkdir('target')
        self.assertEqual(self.run_snippet(os.path.join(self.root, 'target')), '')
        self.assertEqual(self.run_snippet(os.path.join(self.root, 'target', 'missing')), '')
        self.assertEqual(self.run_snippet(''), '')

    def test_a_cdpath_does_not_redirect_a_relative_dir(self):
        self.mkdir('target/a')
        other = self.mkdir('other/target/a')
        cmd = held_snippet().replace('<root>', shlex.quote(self.root)).replace('<dir>', 'target/a')
        r = subprocess.run(['bash', '-c', cmd], capture_output=True, text=True, env=dict(os.environ, CDPATH=other))
        self.assertEqual(r.stdout.strip(), 'held')


if __name__ == '__main__':
    unittest.main()
