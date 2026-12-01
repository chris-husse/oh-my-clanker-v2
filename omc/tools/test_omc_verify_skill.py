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

    def test_every_fixed_failure_is_rerun_before_the_full_run(self):
        # a fresh session handed `args: --failed-only` fixed a recorded failure it never ran in its turn and went
        # straight to the full run (seen live): each fix gets its own rerun first, a failure known
        # only from the project's record included, and the failed-only partial run is repeated after one that stopped
        # at an earlier red step
        text = flat(skill_text())
        self.assertIn('Every failure this terminal fixed gets its rerun before the next full run', text)
        self.assertIn('or only in what the project recorded of an earlier run', text)
        self.assertIn('the full run is never that rerun', text)
        self.assertIn('ran none of the recorded steps after it', text)
        self.assertIn('the project\'s documented failed-only argument (Documented arguments, above) is used here', text)

    def test_the_terminal_reads_no_history(self):
        # a project's notes may forbid reading git history on its runs (a project's hold note may): the terminal's
        # own commands never need it; `git commit` names the commit it made
        commands = '\n'.join(re.findall(r'```bash\n(.*?)```', skill_text(), re.S))
        self.assertIn('git commit', commands)
        self.assertIsNone(re.search(r'\bgit\s+(?:show|log|reflog|blame)\b', commands), commands)

    def test_the_poll_keeps_its_sleep_behind_the_cd(self):
        # Claude Code 2.1.325 refuses a Bash command that starts with `sleep 30` (seen in live runs)
        for name in ('verify', 'build'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = f.read()
                polls = [line for line in text.split('\n') if 'sleep 30' in line and f'gates/{name}.log' in line]
                self.assertTrue(polls, 'the poll command')
                for line in polls:
                    self.assertRegex(line, r'\(cd <root> && sleep 30 && ', 'the poll starts with cd, not sleep')
                self.assertIn('`cd` first', flat(text))
                self.assertIn('starts with a long `sleep`', flat(text))

    def test_the_poll_keeps_its_parentheses(self):
        # seen live: `cd /work/project && sleep 30 && tail …`, the parentheses dropped,
        # was refused (`Blocked: sleep 30 …`) twice and a turn ended `needs_user`; `(cd … && sleep 30 && …)` ran
        for name in ('verify', 'build', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('Keep the parentheses: `cd <root> && sleep …` without them is refused too.', text)

    def test_a_fix_reads_the_other_tests_of_the_code_and_a_contradiction_is_a_ruling(self):
        # seen live: a failing test that contradicts a passing one was "fixed" first, the other test went red, and the
        # fix was reverted after a second full run
        for name in ('verify', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('Before it edits, it reads the other tests that call the code it will change, not only '
                              'the failing one: a change that turns one test green and another red is no fix, and when '
                              'no change satisfies a failing test and a passing one (a test would have to change), that '
                              'is a ruling, below, and nothing is edited.', text)

    def test_the_poll_is_the_only_wait_no_background_watcher(self):
        # a live run waited with a background monitor: its late event came after the report, and the
        # turn's last words were a reply to it, not the OUTCOME line; the three gate terminals say it alike
        for name in ('verify', 'build', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('The poll is the only wait: no background watcher or monitor tool, whose later events '
                              'would come after the report and its `OUTCOME` line', text)

    def test_a_refused_poll_is_sent_again_never_a_waiting_loop(self):
        # live, the poll sent without its `cd` was refused (`Blocked: sleep 30 …`) and the
        # refusal's own advice, an `until` loop on the exit file, waited out the 100 s build in one call
        for name in ('verify', 'build', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('A poll refused (`Blocked: sleep …`: its `cd` or its parentheses left out) is sent again as written, `cd` '
                              'first, never replaced by a loop that waits for the exit file (`until …; do sleep …; '
                              'done`), a monitor or a longer wait, whatever the refusal suggests', text)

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

    def test_the_project_must_beat_at_least_every_two_minutes(self):
        text = flat(skill_text())
        self.assertIn('must print the line again at least every two minutes', text)
        self.assertNotIn('every 30 seconds', text)
        self.assertIn('the log grew within the last two minutes', text)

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

    def test_the_investigation_result_never_ends_the_turn(self):
        # E2 saw a turn end on /investigate's report with the run still held
        text = flat(skill_text())
        self.assertIn('never the end of its turn', text)
        self.assertIn('the release is yours', text)
        self.assertIn("the env briefing's rule that the caller releases the run", text)
        # BLOCKED's own end (release, needs_user, no fix) comes before the rule to go on with the loop
        self.assertLess(text.index('`BLOCKED:` always ends this terminal\'s work on that run'),
                        text.index('never the end of its turn'))
        with open(os.path.join(REPO, 'omc', 'skills', 'investigate', 'SKILL.md'), encoding='utf-8') as f:
            investigate = flat(f.read())
        self.assertIn('a message with no tool call ends the turn', investigate)
        self.assertIn('When an unattended run runs inline, in its caller\'s turn', investigate)
        self.assertIn('A run in a subagent of its own just returns its result', investigate)

    def test_the_outcome_line_is_bare_text(self):
        # E2 saw the line wrapped in backticks; the three gate terminals say it alike
        for name in ('verify', 'build', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('as bare text that starts with `OUTCOME {` (no backticks, quote or fence around it',
                              text)

    def test_a_subset_asked_in_words_uses_the_documented_arguments(self):
        # D7 and its review: `/verify rerun only: <pieces>` is no `args:`; one rule, "Documented arguments", picks
        # its arguments from anywhere in omc/bin/verify.md, and step 5's reruns use the same rule
        text = flat(skill_text())
        self.assertIn('`rerun only: <pieces>`: a part of the gate asked for in words', text)
        self.assertIn('free text counts only when it plainly asks to rerun named parts', text)
        # `args:` beside the words: `args:` wins
        self.assertIn('when the prompt has an `args:` line too, `args:` wins and the words only frame the report', text)
        # nothing documented fits: a full run, named
        self.assertIn('when the project documents none that fit the part, the first run is a full run, and the report '
                      'names it: the part asked for, and that the project documents no arguments for it', text)
        self.assertIn('Never an argument the notes do not document', text)
        # documented anywhere: a bullet without a section, a section at any heading level
        self.assertIn('**Documented arguments.** A part\'s arguments are those `omc/bin/verify.md` documents for '
                      'running it, anywhere in the file', text)
        self.assertIn('a section on running a subset (`Running a subset`, at any heading level, in any case) or an item '
                      'that documents an argument', text)
        self.assertIn('The gate\'s usage line and its source are no documentation', text)
        # stated once: step 5 refers to it, and no second rule restricts the arguments to one section
        self.assertIn('the reruns of fixed failures (step 5)', text)
        self.assertIn('the project\'s documented failed-only argument (Documented arguments, above) is used here', text)
        self.assertNotIn('Arguments found anywhere else', text)
        self.assertNotIn('a section `## Running a subset` that gives', text)
        self.assertNotIn('a project that documents a failed-only argument in `omc/bin/verify.md` uses it here', text)
        self.assertIn('the first run of `args: <ARGS>` or of `rerun only:` included', text)

    def test_a_poll_refused_twice_as_written_is_needs_user(self):
        # review of D6: "sent again as written" must not repeat forever
        for name in ('verify', 'build', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('A poll refused again as written, `cd` first, is `needs_user`, naming the refusal', text)
                self.assertIn('Run it as written, `cd` first: Claude Code refuses a command that starts with a long '
                              '`sleep`', text)

    def test_a_documented_argument_is_one_the_item_names_literally(self):
        # C1 (T23): "an item that documents an argument" left the fit to judgment; the test is the literal name
        text = flat(skill_text())
        self.assertIn('An item documents an argument only when it names that argument literally, spelled as it is '
                      'passed to the gate; a description an argument could be guessed from names none', text)

    def test_step_5_reruns_the_recorded_failures_not_yet_run_and_never_reruns_a_rerun(self):
        # C1 (T21): the sentence presupposed a failed-only argument; and a rerun step still red is fixed, not rerun
        text = flat(skill_text())
        self.assertIn('the partial rerun of the recorded failures it has not yet run is the next rerun again', text)
        self.assertNotIn('the failed-only partial run is the next rerun again', text)
        self.assertIn('(a step already rerun once is fixed again without another rerun)', text)

    def test_a_poll_refused_twice_leaves_the_run_going_and_names_its_pid(self):
        # C1 (T23): needs_user on a refused poll abandons no run silently
        for name in ('verify', 'build', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('is `needs_user`, naming the refusal and the pid of the run, which is left going '
                              '(never stopped)', text)

    def test_the_first_attempt_made_progress_in_every_gate_terminal(self):
        # review: "(the first is compared with nothing)" left open whether the first red attempt counts as
        # no progress; read as progress, a red that never shrinks stops at the third full run: two fix-and-rerun
        # cycles, the owner's bound
        for name in ('verify', 'build', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('(the first, compared with nothing, made progress)', text)
                self.assertNotIn('(the first is compared with nothing)', text)
                self.assertIn('attempt, or at the second', text)

    def test_the_gate_terminals_keep_their_lines_within_120_columns(self):
        for name in ('verify', 'build', 'check'):
            with self.subTest(terminal=name):
                with open(os.path.join(REPO, 'omc', 'terminals', name, 'SKILL.md'), encoding='utf-8') as f:
                    text = f.read()
                body = text.split('\n---\n', 1)[1]  # the front matter's one-line description left out
                prose = re.sub(r'(?ms)^\s*```.*?^\s*```', '', body).split('\n')  # code blocks left out
                self.assertEqual([line[:60] for line in prose if len(line) > 120], [])

    def test_the_hold_notes_selection_and_report_are_followed_in_full(self):
        # E8 saw a turn with many failures make one /investigate call, read the sample's files itself once the held
        # one named a cause, and report the scenarios not investigated as a range
        text = flat(skill_text())
        self.assertIn('every investigation the hold note names is investigated in full, even once a first result '
                      'names a cause that seems to explain the rest', text)
        self.assertIn("each its own new invocation of the skill, with the lead the note gives it, after the result of "
                      "the one before, even with the skill's text already loaded", text)
        self.assertIn('after a held run, also everything the hold note asks its report to state, in the form the note '
                      'gives (a list it asks for item by item stays item by item)', text)

    def test_the_step_after_an_investigation_is_the_next_one_then_the_release(self):
        # E8 (run 224523) released after the first of several investigations the note named: the step after a result
        # is the next investigation the note names, the release only after the last; after BLOCKED: the release
        text = flat(skill_text())
        self.assertIn('the next investigation it names, else the release', text)
        self.assertIn('after `BLOCKED:` the release, never another investigation', text)
        self.assertNotIn('go on with the hold note\'s next step in the same turn (the release;', text)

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
                self.assertIn("The line it prints is `just`'s pid, `<pid>`", text)
                self.assertIn("subshell of the whole list), not the runner's", text)
                self.assertIn(f'{{ nohup just omc gate run {gate} >/dev/null 2>&1 & echo $!; }})', text)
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


def start_snippet(gate):
    """The bash one-liner starting the run: the first fenced bash block of the gate's skill holding `echo $!`."""
    path = os.path.join(REPO, 'omc', 'terminals', gate, 'SKILL.md')
    with open(path, encoding='utf-8') as f:
        blocks = re.findall(r'```bash\n(.*?)```', f.read(), re.S)
    return next(b.strip() for b in blocks if 'echo $!' in b)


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

    def test_the_start_prints_justs_pid_and_the_runner_resolves_from_it(self):
        # `( … && nohup just … & echo $! )` backgrounds the whole list: `$!` is a forked subshell, whose child `just`
        # names no omc/tools/omc.py, so the resolver never got past it
        bindir = os.path.join(self.dir, 'fakebin')
        os.makedirs(bindir)
        just = os.path.join(bindir, 'just')
        with open(just, 'w') as f:
            f.write(f'#!/usr/bin/env bash\nsh {shlex.quote(self.runner)} 2 &\nwait\n')  # not #!/bin/bash: NixOS has no /bin/bash
        os.chmod(just, 0o755)
        for gate in ('check', 'build', 'verify'):
            with self.subTest(gate=gate):
                for name in ('gate.started', 'runner.pid'):
                    if os.path.exists(os.path.join(self.dir, name)):
                        os.remove(os.path.join(self.dir, name))
                start = start_snippet(gate).replace('<root>', shlex.quote(self.dir))
                env = dict(os.environ, D=self.dir, PATH=f'{bindir}:{os.environ["PATH"]}')
                printed = os.path.join(self.dir, f'{gate}.printed')
                with open(printed, 'w') as f:  # a file, not a pipe: a background child may hold the pipe open
                    subprocess.run(['bash', '-c', start], env=env, stdout=f, stderr=subprocess.DEVNULL, timeout=30,
                                   start_new_session=True)
                with open(printed) as f:
                    pid = f.read().strip()
                self.assertRegex(pid, r'^[0-9]+$')
                group = os.getpgid(int(pid))  # the start's own session (start_new_session): everything it began
                self.addCleanup(subprocess.run, ['pkill', '-9', '-g', str(group)])
                for _ in range(100):
                    if os.path.exists(os.path.join(self.dir, 'gate.started')):
                        break
                    time.sleep(0.05)
                args = subprocess.run(['ps', '-o', 'args=', '-p', pid], capture_output=True, text=True).stdout
                self.assertIn(just, args, f'the printed pid {pid} is just: {args!r}')
                with open(os.path.join(self.dir, 'runner.pid')) as f:
                    self.assertEqual(self.resolve(gate, pid), f.read().strip())
                subprocess.run(['pkill', '-9', '-g', str(group)])

    def test_without_a_descendant_it_prints_the_given_pid(self):
        sleeper = subprocess.Popen(['sleep', '60'])
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait()))
        self.assertEqual(self.resolve('verify', sleeper.pid), str(sleeper.pid))


class WritePlanSkillTest(unittest.TestCase):
    def test_the_write_plan_read_is_a_read_call_of_its_own(self):
        # G2 (three runs of 20261130): the session appended `cat .../write-plan/SKILL.md` to the Bash call that ran
        # `settled --record; just omc plan`, which the scenario does not count as a whole Read
        for path, before in (('design', '(`just omc settled --record`, `just omc plan`) have returned'),
                             ('implement', '(`just omc plan`) has returned')):
            with self.subTest(skill=path):
                with open(os.path.join(REPO, 'omc', 'pipeline', path, 'SKILL.md'), encoding='utf-8') as f:
                    text = flat(f.read())
                self.assertIn('That read is a Read call of its own, made after the shell command', text)
                self.assertIn(before + ', never added to that or any other shell command', text)

    def test_the_plan_is_written_by_calling_the_superpowers_skill(self):
        # live, the session read write-plan, wrote the plan
        # from the file alone and never called `superpowers:writing-plans`
        with open(os.path.join(REPO, 'omc', 'terminals', 'write-plan', 'SKILL.md'), encoding='utf-8') as f:
            text = flat(f.read())
        self.assertIn('`superpowers:writing-plans`, invoked through the Skill tool (a plan written from this file '
                      'alone, the skill never called, is not it)', text)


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
