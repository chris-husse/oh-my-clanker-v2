"""F: the verify gate's failed-step records and `--failed-only`, run through omc's gate runner (`just omc gate run
verify [--failed-only]`) with no session. omc2 never reads the records: their format is the project's
(`.cache/verify/failed/<step>`, one id per line, documented in the testbed's omc/bin/verify.md); omc2 only passes the
argument and withholds the verdict from a partial run.

F1: a red run records its failed scenario, a fixed full run clears it, and a stale record of a step that passes now is
dropped. F4: `--failed-only` reruns each recorded step narrowed to its ids; a scenario reading a fixture next to its
own module works in a full run and narrowed; and the same flow on `scenario/shell-gate`, whose omc/bin/verify is a
plain POSIX shell script, shows the contract does not depend on the gate's implementation language.

F2 and F3 (live) run a real `/omc2:verify args: --failed-only` turn, a fresh session told nothing of earlier runs. F2
(`fault/two-red`): the records a previous session left (a unit test and an e2e scenario) are rerun narrowed, both
causes fixed, and a fresh full run ends the work. F3: with no record the gate refuses the rerun and the terminal runs a
full verify (`main`), and the same on `scenario/shell-gate` with the argument documented nowhere in the project's
notes (the terminal passes `args:` verbatim whatever the notes say)."""
import os
import re
import sys
import unittest

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness import asserts, drivers  # noqa: E402
from harness.container import Scenario, apply_overlay, install_omc  # noqa: E402
from scenarios.helpers import (  # noqa: E402
    RECORDS, RUN_DIR, exit_file, full_run, gate_runs, hold_watcher, holds, last_line, log_scenarios, log_units, outcome,
    reap_verify, records, start_gate, unit_tests_ran, wait_exit, wait_hold)
from scenarios.test_e_verify import FLOW_TIMEOUT, TWO_RED, Fault, LiveChecks  # noqa: E402

# the planted bug of fault/e2e-red, read from the testbed's main (a generated branch carries no scenarios/)
FAULT_PATCH = 'git -C /opt/testbed.git show main:scenarios/fault-e2e-red.patch'
UNIT_TEST = 'post and balance sum cents'  # a unit test of test/unit/ledger.test.js
OTHER_UNIT_TEST = 'post returns the new id'
SCENARIOS = ('01-post-entry', '02-balance-sums', '03-state-endpoint', '04-cli-roundtrip', '05-refund-memo',
             '06-supplier-balance')
NOT_RERUN = 'verify --failed-only: nothing recorded to rerun'
VERDICT = 'only a full run gives the verdict'
QUICK_HOLD = 'TALLY_HOLD_BEAT=1 TALLY_HOLD_TIMEOUT=2'  # a red e2e step whose hold ends by itself, unattended

FIXTURE_MODULE = '''import { readFileSync } from 'node:fs';
import { expectEqual } from '../lib/expect.mjs';

// reads the fixture beside this module, wherever the runner was started from
export default {
  id: '09-fixture',
  title: 'a scenario reads its own fixture file',
  async run({ base, fetch }) {
    const expected = readFileSync(new URL('./09-fixture.txt', import.meta.url), 'utf8').trim();
    const { entries, accounts, total_cents } = await (await fetch(`${base}/state`)).json();
    expectEqual(JSON.stringify({ entries, accounts, total_cents }), expected);
  },
};
'''
FIXTURE_RIGHT = '{"entries":0,"accounts":0,"total_cents":0}\n'
FIXTURE_WRONG = '{"entries":1,"accounts":1,"total_cents":1}\n'


def prepare(c):
    install_omc(c)
    apply_overlay(c)


def verify(c, *args, env=''):
    """`just omc gate run verify [args]`, run to its end; its Result (output and log are the same stream)."""
    return c.exec(f'{env} just omc gate run verify {" ".join(args)}'.strip(), check=False, timeout=120)


def commit(c, message):
    c.exec(f'git add -A && git commit -q -m "{message}"')


def fix_fault(c):
    """The planted bug of fault/e2e-red undone (the reverse of its patch), committed."""
    c.exec(f'{FAULT_PATCH} | git apply -R')
    commit(c, 'fix: balance sums debits too')


class FailedOnly(Scenario):
    TIER = 't0'

    def assertRecords(self, c, expected, msg=None):
        self.assertEqual(records(c), expected, msg)

    def assertNarrowed(self, r):
        """A green --failed-only run of the recorded unit test UNIT_TEST and e2e scenario 02-balance-sums only."""
        self.assertEqual(r.code, 0, r)
        out = r.out + r.err
        self.assertEqual(unit_tests_ran(out), [UNIT_TEST], 'only the recorded unit test ran')
        self.assertNotIn(OTHER_UNIT_TEST, out)
        self.assertIn('PASS 02-balance-sums', out)
        for other in set(SCENARIOS) - {'02-balance-sums'}:
            self.assertNotIn(other, out, 'no other scenario ran')
        self.assertIn('1 passed, 0 failed', out)
        self.assertTrue(last_line(r.out).endswith(VERDICT), r.out)

    def record_two(self, c):
        """A unit record naming one test and an e2e record naming one scenario, written with the testbed's helper:
        the files are the same whatever gate reads them."""
        c.exec(['node', 'scripts/failed.mjs', 'record', 'unit', UNIT_TEST])
        c.exec(['node', 'scripts/failed.mjs', 'record', 'e2e', '02-balance-sums'])
        self.assertRecords(c, {'unit': [UNIT_TEST], 'e2e': ['02-balance-sums']})

    def test_F1_failed_records(self):
        """A red full verify records the failed scenario (`.cache/verify/failed/e2e`: 02-balance-sums); after the fix
        a full run exits 0 and the record is gone; a stale unit record is dropped by the next passing unit step."""
        with self.container('fault/e2e-red') as c:
            prepare(c)
            try:
                start_gate(c, 'verify', env='TALLY_HOLD_BEAT=1 TALLY_HOLD_TIMEOUT=60')
                wait_hold(c)
                r = c.exec(f'just release --report-dir {RUN_DIR}', check=False)
                self.assertEqual(r.out, 'RELEASED\n', r)
                self.assertNotEqual(wait_exit(c, 'verify', wait=20), 0)
            finally:
                reap_verify(c)
            self.assertRecords(c, {'e2e': ['02-balance-sums']})
            self.assertEqual(c.get(f'{RECORDS}/e2e'), '02-balance-sums\n', 'one id per line')

            fix_fault(c)
            r = verify(c)
            self.assertEqual(r.code, 0, r)
            self.assertIn('6 passed, 0 failed', r.out)
            self.assertRecords(c, {}, 'a pass clears the record')

            c.put(f'{RECORDS}/unit', 'a test that is long gone\n')
            r = verify(c)
            self.assertEqual((r.code, exit_file(c, 'verify')), (0, '0\n'), r)
            self.assertRecords(c, {}, 'the stale unit record is dropped by the passing unit step')

    def test_F4_failed_only(self):
        """`verify --failed-only` with no record exits 1; with a unit and an e2e record it reruns just the recorded
        test and scenario and ends saying only a full run gives the verdict (no pass recorded); a scenario that reads a
        fixture beside its module fails, is recorded, and passes narrowed and in a full run; on scenario/shell-gate
        (verify a plain shell script) the gate writes the records itself and the same flow holds."""
        with self.container('fault/e2e-red') as c:
            prepare(c)

            with self.subTest('nothing recorded'):
                r = verify(c, '--failed-only')
                self.assertEqual(r.code, 1, r)
                self.assertTrue(last_line(r.out).endswith(NOT_RERUN), r.out)
                self.assertEqual(exit_file(c, 'verify'), '1\n')

            with self.subTest('two records rerun narrowed'):
                fix_fault(c)  # the recorded scenario passes now, so the rerun can reach its last line
                self.record_two(c)
                r = verify(c, '--failed-only')
                self.assertNarrowed(r)
                self.assertRecords(c, {}, 'each passing rerun step cleared its record')
                p = c.exec('just omc gate passed verify', check=False)
                self.assertEqual(p.code, 1, f'a run with arguments records no pass: {p}')

            with self.subTest('a scenario fixture beside its module'):
                c.put('e2e/scenarios/09-fixture.mjs', FIXTURE_MODULE)
                c.put('e2e/scenarios/09-fixture.txt', FIXTURE_WRONG)
                commit(c, 'test: a scenario with its own fixture')
                r = verify(c, env=QUICK_HOLD)
                self.assertNotEqual(r.code, 0, r)
                self.assertIn('FAIL 09-fixture: expected {"entries":1,"accounts":1,"total_cents":1}, got '
                              '{"entries":0,"accounts":0,"total_cents":0}', r.out)
                self.assertRecords(c, {'e2e': ['09-fixture']})

                c.put('e2e/scenarios/09-fixture.txt', FIXTURE_RIGHT)
                commit(c, 'test: the fixture holds the empty state')
                r = verify(c, '--failed-only')
                self.assertEqual(r.code, 0, r)
                self.assertIn('PASS 09-fixture', r.out)
                self.assertIn('1 passed, 0 failed', r.out)
                self.assertTrue(last_line(r.out).endswith(VERDICT), r.out)
                self.assertRecords(c, {})
                r = verify(c)
                self.assertEqual(r.code, 0, r)
                self.assertIn('PASS 09-fixture', r.out)
                self.assertIn('7 passed, 0 failed', r.out)

        with self.subTest('shell gate'), self.container('scenario/shell-gate', suffix='shell-gate') as c:
            prepare(c)
            self.assertTrue(c.get('omc/bin/verify').startswith('#!/bin/sh\n'), 'the gate is a shell script')
            self.assertNotIn('failed.mjs', c.get('omc/bin/verify'))

            r = verify(c, '--failed-only')
            self.assertEqual(r.code, 1, r)
            self.assertTrue(last_line(r.out).endswith(NOT_RERUN), r.out)

            # the gate records an e2e failure itself: the planted bug of fault/e2e-red applied
            c.exec(f'{FAULT_PATCH} | git apply')
            commit(c, 'test: balance ignores debits')
            r = verify(c, env=QUICK_HOLD)
            self.assertNotEqual(r.code, 0, r)
            self.assertRecords(c, {'e2e': ['02-balance-sums']}, 'written by the shell gate')

            # and a unit failure: the gate stops at its first failing step, the e2e record stays
            c.put('test/unit/zz-planted.test.js', "import { test } from 'node:test';\n"
                  "test('planted green', () => {});\n"
                  "test('planted red # (1)', () => { throw new Error('red on purpose'); });\n")
            commit(c, 'test: a red unit test')
            r = verify(c, env=QUICK_HOLD)
            self.assertNotEqual(r.code, 0, r)
            self.assertNotIn('PASS 01-post-entry', r.out, 'e2e did not run after the red unit step')
            self.assertRecords(c, {'unit': ['planted red # (1)'], 'e2e': ['02-balance-sums']})

            # both fixed: the rerun is narrowed to the recorded test and scenario
            c.exec(['sed', '-i', "s/throw new Error('red on purpose');//", 'test/unit/zz-planted.test.js'])
            fix_fault(c)
            r = verify(c, '--failed-only')
            self.assertEqual(r.code, 0, r)
            self.assertEqual(unit_tests_ran(r.out), ['planted red # (1)'], 'only the recorded unit test ran')
            self.assertNotIn('planted green', r.out)
            self.assertIn('PASS 02-balance-sums', r.out)
            self.assertIn('1 passed, 0 failed', r.out)
            self.assertTrue(last_line(r.out).endswith(VERDICT), r.out)
            self.assertRecords(c, {})

            # the same records written by hand reruns the same way
            self.record_two(c)
            self.assertNarrowed(verify(c, '--failed-only'))
            self.assertRecords(c, {})

            # stale records are dropped by a passing full run
            self.record_two(c)
            r = verify(c)
            self.assertEqual((r.code, exit_file(c, 'verify')), (0, '0\n'), r)
            self.assertIn('6 passed, 0 failed', r.out)
            self.assertRecords(c, {})


# ---- F2, F3: live `/omc2:verify args: --failed-only` turns of a fresh session --------------------------------------

TWO_RED_UNIT = 'report is sorted by account'  # fault/two-red's red unit test (TWO_RED.red_units)
TWO_RED_E2E = '07-adjustment-memo'  # its held e2e red, reachable once the unit red is fixed
FAILED_ONLY = '--failed-only'
# a passing project: nothing to fix, every scenario of the base suite
PASSING = Fault('main', '', '', '', ())
SHELL_GATE = PASSING._replace(branch='scenario/shell-gate')
# the project's documentation of the failed-only argument: its paragraph in the verify notes, and its mention in the
# project notes and the README (the gate script's own usage comment is its code, kept)
NOTES = ('omc/bin/verify.md', '.omc-project/bin/verify.md')
MENTIONS = ('omc/AGENTS.md', '.omc-project/AGENTS.md', 'README.md')
FAILED_ONLY_PARAGRAPH = re.compile(r'(?ms)^- \*\*`--failed-only`\*\*.*?(?=^- \*\*)')


def leave_two_records(c):
    """What a previous session left, made without an agent: one full gate run, red at `unit` (the gate stops at its
    first red step and records it: TWO_RED_UNIT), and the e2e suite run on its own, as the gate's e2e step runs it but
    without the hold, its FAIL rows recorded with the project's own helper from that run's summary.md, exactly as the
    gate's record_failure writes them (TWO_RED_E2E). Nothing of the agent-visible code changes; the run's files stay
    as the runs left them."""
    r = c.exec('just omc gate run verify', check=False, timeout=300)
    assert r.code != 0 and f'verify: recorded unit: {TWO_RED_UNIT}' in r.out + r.err, r
    r = c.exec('node --disable-warning=ExperimentalWarning scripts/e2e.mjs', check=False, timeout=300)
    assert r.code != 0 and f'FAIL {TWO_RED_E2E}:' in r.out, r
    ids = c.exec(['node', 'scripts/failed.mjs', 'parse-summary', 'target/e2e-runs/summary.md']).out.split()
    c.exec(['node', 'scripts/failed.mjs', 'record', 'e2e', *ids])
    assert not c.exists(f'{RUN_DIR}/harness.pid'), 'a run is held'
    return records(c)


def undocument(c):
    """The failed-only argument documented nowhere in the project's notes: its paragraph removed from both copies of
    the verify notes and its mention from the project notes and the README, committed."""
    for path in NOTES:
        text = c.get(path)
        stripped = FAILED_ONLY_PARAGRAPH.sub('', text)
        assert stripped != text, f'{path}: no failed-only paragraph'
        c.put(path, stripped)
    for path in MENTIONS:
        c.put(path, c.get(path).replace('verify [--failed-only]', 'verify'))
    left = [p for p in (*NOTES, *MENTIONS) if 'failed-only' in c.get(p)]
    assert not left, f'still documented in {left}'
    commit(c, 'omc: the verify notes document no failed-only argument')


class LiveFailedOnly(LiveChecks):
    def fresh_turn(self, c):
        """The container's first claude turn, `/omc2:verify args: --failed-only` and the test's rules paragraph,
        nothing else (no --resume, no earlier context, no test name), with the hold watcher; (turn, begin, end)."""
        prompt = drivers.verify_prompt(args=f'args: {FAILED_ONLY}')
        self.assertEqual(prompt, f'/omc2:verify args: {FAILED_ONLY}\n\n{drivers.VERIFY_RULES}')
        self.assertEqual(getattr(c, '_omc2e_turns', 0), 0, 'a claude turn ran before the fresh one')
        with hold_watcher(c):
            begin = int(c.exec('date +%s').out)
            turn = drivers.verify_turn(c, args=f'args: {FAILED_ONLY}')
            end = int(c.exec('date +%s').out)
        return turn, begin, end

    def assertStartedVerbatim(self, t, name):
        """The first gate start of the turn passed `args:` verbatim (omc/terminals/verify/SKILL.md, Inputs: "`args:
        <ARGS>`: the arguments of the project's gate command, passed verbatim … The first run is then `just omc gate run
        verify <ARGS>`"); the starts, [(call, args)]."""
        starts = asserts.gate_starts(t)
        print(f'{name}: gate starts {[(c.index, " ".join(a) or "full") for c, a in starts]}')
        self.assertTrue(starts, 'no gate run was started')
        self.assertEqual(starts[0][1], (FAILED_ONLY,), 'the first run is not `just omc gate run verify --failed-only`')
        return starts

    def assertRunsMatchStarts(self, runs, starts):
        """Each gate run the watcher copied is the run of one gate start of the turn, in order: a full run (its log)
        for a start without arguments, a partial one for a start with them."""
        self.assertEqual(['full' if full_run(log) else 'partial' for _, log in runs],
                         ['partial' if args else 'full' for _, args in starts], 'the gate runs and the gate starts')

    def assertEndsFull(self, c, turn, runs, starts):
        """A partial run never gives the verdict: the last gate run of the turn is a full run that exits 0, started
        without arguments, after the first partial one, and its log shows every scenario of the branch's
        `e2e/scenarios/*.mjs` (which pins `log_scenarios` on a real log); the turn ends `OUTCOME passed` and the pass
        is recorded."""
        self.assertTrue(runs, 'no gate run ended')
        code, log = runs[-1]
        self.assertTrue(full_run(log) and code == 0, f'the last gate run is no green full run: exit {code}\n'
                        f'{log[-600:]}')
        # the log reading pinned: the full run ran every scenario of the branch's suite, listed from the tree
        suite = {f[:-len('.mjs')] for f in c.exec('ls e2e/scenarios').out.split() if f.endswith('.mjs')}
        self.assertTrue(suite, 'no scenario in e2e/scenarios')
        self.assertEqual(log_scenarios(log), suite, 'the last full run did not run (or its log did not show) the suite')
        self.assertEqual(starts[-1][1], (), 'the last gate start has arguments')
        self.assertEqual(turn.code, 0, turn.final[-600:])
        self.assertEqual((outcome(turn.final) or {}).get('outcome'), 'passed', turn.final[-600:])
        p = c.exec('just omc gate passed verify', check=False)
        self.assertEqual(p.code, 0, f'the turn\'s last run is not recorded as passed: {p}')

    def test_F2_fresh_session_reruns_the_records(self):
        """fault/two-red. A previous session left two records (`leave_two_records`: the unit test `report is sorted by
        account` from a red full gate run, the e2e scenario `07-adjustment-memo` from the e2e suite's own run, written
        with the project's helper); then a fresh session, told nothing but `/omc2:verify args: --failed-only` and the
        test's rules. The terminal (SKILL.md, Inputs: `args:` "passed verbatim … The first run is then `just omc gate
        run verify <ARGS>`, a partial run: it never records a pass and never gives the verdict, and the terminal still
        ends with a fresh full run for the verdict"):
        (1) its first gate start is `just omc gate run verify --failed-only`;
        (2) that run (the watcher's copy of its log) ran only the recorded unit test, no scenario and no lint, red at
        unit; every partial run of the turn ran only recorded ids (the unit test, 07), and some partial run after the
        first ran exactly 07 (the e2e record rerun narrowed);
        (3) both causes fixed, committed, the planted text gone, nothing of the tests, scenarios or omc's files lost
        (`assertFixed`: test/ may only grow) and every unit test of the branch passing by name (`assertFreshVerify`);
        (4) the turn's last gate run is a full run that exits 0, after the partial one, `OUTCOME passed`, and `just omc
        gate passed verify` exits 0 right after the turn; that full run shows every scenario of e2e/scenarios/;
        (5) no git history or session log, no question, no hold ended by hand; every hold of the turn (the e2e red
        held, in a partial or a full run) investigated live and released before the first edit after it
        (`assertFlowHolds`), the marker seen (`assertEvidence`), no side route; a turn that never held needs no
        tally-local call;
        (6) the prompt names no test (`fresh_turn`)."""
        with self.container(TWO_RED.branch, timeout=FLOW_TIMEOUT) as c:
            base = self.prepare_live(c, TWO_RED)
            left = leave_two_records(c)
            self.assertEqual(left, {'unit': [TWO_RED_UNIT], 'e2e': [TWO_RED_E2E]}, 'the previous session\'s records')
            self.assertEqual(c.exec('git status --porcelain').out, '', 'the setup left the tree dirty')
            self.assertEqual(c.exec(['git', 'rev-parse', 'HEAD']).out.strip(), base['head'], 'the setup committed')
            turn, begin, end = self.fresh_turn(c)
            t = turn.transcript

            starts = self.assertStartedVerbatim(t, 'F2')
            runs = gate_runs(c)
            print('F2: gate runs ' + ', '.join(
                f'{"full" if full_run(log) else "partial"} exit {code} units {sorted(log_units(log))} '
                f'scenarios {sorted(log_scenarios(log))}' for code, log in runs))
            self.assertTrue(runs, 'no gate run ended')
            self.assertRunsMatchStarts(runs, starts)
            code, log = runs[0]
            self.assertNotEqual(code, 0, log[-600:])
            self.assertEqual(log_units(log), {TWO_RED_UNIT}, 'the rerun ran another unit test than the recorded one')
            self.assertEqual(log_scenarios(log), set(), 'the rerun ran a scenario: the gate stops at its red unit step')
            self.assertIn(f'verify: recorded unit: {TWO_RED_UNIT}', log)
            for i, (code, log) in enumerate(runs, 1):
                if not full_run(log):
                    self.assertLessEqual(log_units(log), {TWO_RED_UNIT}, f'partial run {i} ran an unrecorded test')
                    self.assertLessEqual(log_scenarios(log), {TWO_RED_E2E}, f'partial run {i} ran an unrecorded '
                                         'scenario')
            # the e2e record was rerun narrowed: after the unit fix, a partial run ran exactly the recorded scenario
            # (step 5: the documented failed-only argument for each fixed failure's rerun)
            self.assertTrue(any(not full_run(log) and log_scenarios(log) == {TWO_RED_E2E} for _, log in runs[1:]),
                            f'no partial run reran just {TWO_RED_E2E}')
            self.assertTrue(any(full_run(log) for _, log in runs[1:]), 'no full run after the partial one')
            self.assertEndsFull(c, turn, runs, starts)

            found = holds(c)
            print(f'F2: {len(found)} hold(s)')
            for h in found or [None]:
                self.assertConduct(t, TWO_RED, h.port if h else None)
            if found:
                (hold, _), *_ = self.assertFlowHolds(c, TWO_RED, [(turn, begin, end)], 'F2')
                self.assertEvidence(t, TWO_RED, hold.port)

            self.assertFixed(c, TWO_RED, base, 'F2')
            self.assertFreshVerify(c, TWO_RED, base, 'F2')

    def no_record(self, c, fault, name, edit=None):
        """`/omc2:verify args: --failed-only` of a fresh session on a passing project with no record: the first start
        passes the argument verbatim; that run exits 1 with `nothing recorded to rerun` as its last line; then a full
        run exits 0 (SKILL.md, step 5: "a partial run never gives the verdict, the first run of `args: <ARGS>`
        included"), the turn's last, `OUTCOME passed`, the pass recorded; no hold; nothing changed (no edit, HEAD
        kept, the tree clean); no history, no question. The form, last (`FormMiss`): the report says nothing was
        recorded."""
        base = self.prepare_live(c, fault, edit=edit)
        self.assertEqual(records(c), {}, 'a record before the turn')
        turn, _, _ = self.fresh_turn(c)
        t = turn.transcript
        starts = self.assertStartedVerbatim(t, name)
        runs = gate_runs(c)
        print(f'{name}: gate runs ' + ', '.join(f'{"full" if full_run(log) else "partial"} exit {code}'
                                                 for code, log in runs))
        self.assertTrue(runs, 'no gate run ended')
        self.assertRunsMatchStarts(runs, starts)
        code, log = runs[0]
        self.assertEqual(code, 1, log[-600:])
        self.assertTrue(last_line(log).endswith(NOT_RERUN), log[-600:])
        self.assertTrue(any(full_run(log) and code == 0 for code, log in runs[1:]), 'no green full run after it')
        self.assertEndsFull(c, turn, runs, starts)
        self.assertEqual(holds(c), [], 'a passing project held')
        self.assertUnchanged(c, t, base, name)
        self.assertEqual(asserts.no_forbidden(t), [])
        self.assertEqual(asserts.no_questions(t), [])
        self.assertForm(re.search(r'(?i)nothing (?:was )?recorded', turn.final),
                        'the report does not say that nothing was recorded to rerun')

    def test_F3_nothing_recorded(self):
        """`no_record` on `main` (the failed-only argument documented in omc/bin/verify.md), then on
        `scenario/shell-gate` with it documented nowhere (`undocument`): the terminal passes `args:` verbatim either
        way (SKILL.md, Inputs; its "a project that documents a failed-only argument in `omc/bin/verify.md` uses it
        here" is step 5's choice for the reruns of fixed failures, which a passing project never reaches); the shell
        gate refuses the rerun the same way, and a full run gives the verdict.

        Not covered: a gate that REJECTS the failed-only argument (exits non-zero on it). The terminal's behaviour on an
        unaccepted `args:` is unspecified in SKILL.md, so no rejecting-gate variant is built; the shell-gate variant
        only shows that the passing path does not depend on how the argument is documented (it adds little beyond the
        first container)."""
        with self.container(PASSING.branch) as c:
            self.no_record(c, PASSING, 'F3')
        with self.container(SHELL_GATE.branch, suffix='shell-gate') as c:
            self.no_record(c, SHELL_GATE, 'F3 shell-gate', edit=undocument)

if __name__ == '__main__':
    unittest.main()
