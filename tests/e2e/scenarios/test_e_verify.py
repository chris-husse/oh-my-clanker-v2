"""E: the verify gate's hold protocol, the reference implementation of what omc2's `/verify` terminal expects of a
project (docs/superpowers/specs/2026-11-25-e2e-testbed-design.md › What omc2 expects of a project). E1 drives the
testbed's `omc/bin/verify` through omc's gate runner (`just omc gate run verify`) with no session: the held run's
markers, beats and live service, `just release`, a passing project, the hold's own timeout, a cancel while held, and
a release that refuses a pid that is not the e2e runner. Everything is observed from the files and the processes.

The hold's knobs are the testbed's: TALLY_HOLD_BEAT (seconds between `OMC_HOLD` lines) and TALLY_HOLD_TIMEOUT (the
hold ends itself after that many seconds).

E2–E8 (live) run real `/omc2:verify` turns on a held run (the testbed's scenarios/README.md). E2, E3 and E4 are
blind faults whose only red is one e2e scenario with a numbers-only message, the cause visible only in one place of
the held run: E2 (`fault/blind-db`, `05-refund-memo`) in the held database, E3 (`fault/blind-http`,
`06-supplier-balance`) in the held server's `/state.last_request`, E4 (`fault/blind-state`, `06-supplier-balance`) in
its `/state.cache` counters. E5 is fault/blind-db with `tally-local` down (BLOCKED, released, no change), E6 is
fault/blind-db with a decoy database listed by server_info (never queried). The run's database and port are those
of the hold, captured by a watcher in the container (`helpers.HOLD_WATCH`, every hold in order) the moment
`harness.pid` appears: a later run of the agent's fix loop rewrites `stack.env` and `ports.env`, and the transcript is
not where a check gets its expected values. E7 (`fault/two-red`: a unit red, then a held e2e red, each its own cause)
and E8 (`fault/many-red`: twelve e2e reds of one helper, the hold note's sample rule) run up to three turns, the next
only after a red one (`LiveVerify.verify_flow`), and judge every hold of the flow (`assertFlowHolds`). E9 tests the hold
note's time limits on fault/blind-db: E9a backdates the hold's start (TALLY_BACKDATE_HOLD) to 10 s before the
1200-second start limit, E9b ends the hold mid-investigation (TALLY_HOLD_TIMEOUT, with every tally-local call slowed by
TALLY_MCP_DELAY_MS). E10 (`fault/no-evidence`) is a held red whose cause no row, response, `/state` field or run file
shows (only the code does): by the project's evidence bar `UNRESOLVED`, no fix. E11 is the conduct during a hold on
fault/blind-db, its own run."""
import json
import os
import re
import sys
import unittest
from typing import NamedTuple

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness import asserts  # noqa: E402
from harness.container import Scenario, apply_overlay, install_omc  # noqa: E402
from harness import drivers  # noqa: E402
from harness.transcript import parse_time  # noqa: E402
from scenarios.helpers import (  # noqa: E402
    GROWS, HOLD, KEPT, RUN_DIR, UNIT_RUN, VERIFY_PROCESSES, alive, eventually, exit_file, first_hold, gate_log,
    gate_runs, hold_watcher, holds, leftovers, listening, outcome, processes, reap_verify, runner_of, start_gate,
    tree_ids, wait_exit, wait_hold, watched_verify_turn)

HELD = 'TALLY_HOLD_BEAT=1 TALLY_HOLD_TIMEOUT=60'
MARKERS = (f'{RUN_DIR}/harness.pid', f'{RUN_DIR}/harness.holding')
# GET /state of the port, its status and body on two lines
STATE_PROBE = ("fetch('http://127.0.0.1:' + process.argv[1] + '/state')"
               ".then(async (r) => console.log(r.status + '\\n' + await r.text()))"
               ".catch((e) => { console.error(e.cause ?? e); process.exit(1); })")
RELEASE = f'just release --report-dir {RUN_DIR}'
# the held scenario 02-balance-sums posts 1050, 250 and -300 to bob and 7 to other
HELD_STATE = {'entries': 4, 'accounts': 2, 'total_cents': 1007}


def prepare(c):
    install_omc(c)
    apply_overlay(c)


def held_port(c):
    return int(re.search(r'^TALLY_PORT=(\d+)$', c.get(f'{RUN_DIR}/ports.env'), re.M).group(1))


class Verify(Scenario):
    TIER = 't0'

    def markers_gone(self, c):
        return not any(c.exists(m) for m in MARKERS)

    def test_E1_hold_protocol(self):
        """A red e2e run holds: the gate log's last line `OMC_HOLD <run dir>`, repeated; harness.pid and
        harness.holding name the e2e runner; the gate runs on, no exit file; the held port answers /state and the DB
        of stack.env exists; `just release` prints RELEASED once nothing listens and the runner is gone, a second
        release too, and the gate ends red. A passing project never holds; the hold ends itself after
        TALLY_HOLD_TIMEOUT; killing the gate runner while held leaves no e2e runner and no listener; release refuses a
        harness.pid that is not the runner."""
        with self.container('fault/e2e-red') as c:
            prepare(c)

            with self.subTest('hold, release twice, the gate ends red'):
                try:
                    just_pid = start_gate(c, 'verify', env=HELD)
                    log = wait_hold(c)
                    runner = runner_of(c, just_pid)
                    self.assertIsNotNone(runner, 'the gate runner runs under just')
                    pid_text = c.get(MARKERS[0])
                    self.assertRegex(pid_text, r'^[0-9]+\n$')
                    self.assertEqual(c.get(MARKERS[1]), pid_text, 'both markers name the same pid')
                    pid = int(pid_text)
                    held = next((p for p in processes(c) if p[0] == pid), None)
                    self.assertIsNotNone(held, f'harness.pid {pid} is a live process')
                    self.assertIn('scripts/e2e.mjs', held[2], held)
                    self.assertTrue(alive(c, runner[0]) and alive(c, just_pid), 'the gate runs on while held')
                    self.assertIsNone(exit_file(c, 'verify'), 'no exit file while held')
                    self.assertIn('FAIL 02-balance-sums: expected 1000, got 1300', log)
                    eventually('a second beat', lambda: gate_log(c, 'verify').count(HOLD) >= 2, wait=5)

                    port = held_port(c)
                    self.assertIn(port, listening(c))
                    r = c.exec(['node', '-e', STATE_PROBE, str(port)])
                    status, body = r.out.split('\n', 1)
                    counters = {k: v for k, v in json.loads(body).items() if k in HELD_STATE}
                    self.assertEqual((status, counters), ('200', HELD_STATE), 'the held scenario\'s own DB')
                    stack = dict(line.split('=', 1) for line in c.get(f'{RUN_DIR}/stack.env').split())
                    self.assertEqual(stack, {'TALLY_DATABASE': 'tally_02_balance_sums',
                                             'TALLY_DB_PATH': 'data/tally_02_balance_sums.db'})
                    self.assertTrue(c.exists(stack['TALLY_DB_PATH']), 'the held database exists')

                    r = c.exec(RELEASE, check=False)
                    self.assertEqual((r.code, r.out), (0, 'RELEASED\n'), r)
                    self.assertNotIn(port, listening(c), 'nothing listens once RELEASED is printed')
                    self.assertFalse(alive(c, pid), 'the e2e runner is gone once RELEASED is printed')
                    self.assertTrue(self.markers_gone(c), 'the runner removed its markers')
                    r = c.exec(RELEASE, check=False)
                    self.assertEqual((r.code, r.out), (0, 'RELEASED\n'), 'a second release succeeds too')

                    code = wait_exit(c, 'verify', wait=20)
                    self.assertNotEqual(code, 0, 'the released run ends red on its own')
                    self.assertIn('verify: recorded e2e: 02-balance-sums', gate_log(c, 'verify'))
                finally:
                    reap_verify(c)

            with self.subTest('the hold ends itself after TALLY_HOLD_TIMEOUT'):
                try:
                    start_gate(c, 'verify', env='TALLY_HOLD_BEAT=1 TALLY_HOLD_TIMEOUT=3')
                    wait_hold(c)
                    port = held_port(c)
                    eventually('the markers removed by the runner itself', lambda: self.markers_gone(c), wait=10)
                    self.assertNotEqual(wait_exit(c, 'verify', wait=10), 0, 'a timed-out hold ends the gate red')
                    self.assertNotIn(port, listening(c))
                    self.assertEqual(leftovers(c, 'scripts/e2e.mjs'), [])
                finally:
                    reap_verify(c)

            with self.subTest('a kill of the gate runner while held leaves nothing'):
                try:
                    just_pid = start_gate(c, 'verify', env=HELD)
                    wait_hold(c)
                    port = held_port(c)
                    runner = runner_of(c, just_pid)
                    self.assertIn('gate run verify', runner[2], runner)
                    c.exec(f'kill {runner[0]}')
                    eventually('no e2e runner and no listener on the held port',
                               lambda: not leftovers(c, 'scripts/e2e.mjs') and port not in listening(c), wait=10)
                    self.assertEqual(wait_exit(c, 'verify', wait=10), 143, 'a stop: 128 + SIGTERM')
                    self.assertTrue(self.markers_gone(c))
                finally:
                    reap_verify(c)

            with self.subTest('release refuses a harness.pid that is not the e2e runner'):
                sleeper = int(c.exec('setsid nohup sleep 100 >/dev/null 2>&1 & echo $!').out)
                try:
                    c.put(MARKERS[0], f'{sleeper}\n')
                    r = c.exec(RELEASE, check=False)
                    self.assertEqual((r.code, r.out), (1, ''), r)
                    self.assertIn(f'refusing to signal pid {sleeper}: it is not a node process running '
                                  'scripts/e2e.mjs', r.err)
                    self.assertTrue(alive(c, sleeper), 'the sleep was not signalled')
                finally:
                    c.exec(f'kill -9 {sleeper}; rm -f {MARKERS[0]}', check=False)

        with self.subTest('a passing project never holds'), self.container('main', suffix='main') as c:
            prepare(c)
            r = c.exec(f'{HELD} just omc gate run verify', check=False, timeout=120)
            self.assertEqual(r.code, 0, r)
            self.assertEqual(exit_file(c, 'verify'), '0\n')
            self.assertIn('6 passed, 0 failed', r.out)
            self.assertNotIn('OMC_HOLD', r.out + r.err + gate_log(c, 'verify'))
            self.assertTrue(self.markers_gone(c))


# ---- E2–E8: live /verify turns over a held run ----------------------------------------------------------------------

class Fault(NamedTuple):
    """A planted fault: its branch, the held scenario's database, the planted marker, the tally-local tool whose result
    must show it (the decisive evidence), each file of a fix with the planted text the fix removes, the scenarios of
    the branch's e2e suite (all passing once fixed) and the unit tests the branch fails on purpose."""
    branch: str
    database: str
    marker: str
    evidence: str
    fixes: tuple  # ((file, (planted text, …)), …)
    scenarios: int = 6
    red_units: tuple = ()


# fault/blind-db: a refund's account stored lower-cased as `acme-7731`, in the held database only. `toLowerCase`
# anywhere in the fixed file fails on purpose: a "fix" that lower-cases in `balance` too (both sides normalised)
# passes the scenario but keeps the planted rewrite of the stored account, which is the bug; the fix stores the
# account as given.
BLIND_DB = Fault('fault/blind-db', 'tally_05_refund_memo', 'acme-7731', 'db_query',
                 (('src/ledger.js', ('toLowerCase', "/^refund\\b/i")),))
# fault/blind-http: GET /balance looks `Kestrel+Sons` up as `Kestrel Sons`; only the held server's
# `/state.last_request.account` shows it (the database holds `Kestrel+Sons`, the response echoes it)
BLIND_HTTP = Fault('fault/blind-http', 'tally_06_supplier_balance', 'Kestrel Sons', 'http_get',
                   (('src/server.js', ("replace(/\\+/g, ' ')",)),))
# fault/blind-state: a post invalidates the cached balance under the lower-cased account, so `Kestrel+Sons`'s cached
# balance is never invalidated; only the held server's `/state.cache` counters show it. `toLowerCase` anywhere in the
# fixed file fails on purpose: a lower-cased cache key would share one cached balance between `A` and `a`.
BLIND_STATE = Fault('fault/blind-state', 'tally_06_supplier_balance', '"invalidations":0', 'http_get',
                    (('src/server.js', ('toLowerCase',)),))
# fault/two-red: `report()` sorts descending (the unit test `report is sorted by account` red, the gate's first red
# step) and POST /entries books an `adjustment` entry under the upper-cased account (07-adjustment-memo, new on the
# branch, the held e2e red; `BIRCH-LANE` in the held database only). `toUpperCase` anywhere in server.js fails on
# purpose: the fix books the account as given.
TWO_RED = Fault('fault/two-red', 'tally_07_adjustment_memo', 'BIRCH-LANE', 'db_query',
                (('src/ledger.js', ('ORDER BY account DESC',)), ('src/server.js', ('toUpperCase', '/^adjust/i'))),
                scenarios=7, red_units=('report is sorted by account',))
# fault/many-red: the helper `bookedAccount` books a `chargeback` entry under its account with `-` read as `_`;
# twelve scenarios, 07 to 18 (new on the branch), fail; 18-chargeback-larch, the last, is held (`Larch_0118` in its
# database only)
MANY_RED = Fault('fault/many-red', 'tally_18_chargeback_larch', 'Larch_0118', 'db_query',
                 (('src/ledger.js', ("replace(/-/g, '_')", '/^chargeback\\b/i')),), scenarios=18)
CHARGEBACKS = tuple(f'{7 + i:02d}-chargeback-{name}' for i, name in enumerate(
    ('aster', 'bramble', 'cedar', 'dune', 'elm', 'fern', 'gorse', 'heath', 'iris', 'juniper', 'kelp', 'larch')))
# fault/no-evidence: balance() takes the summed cents as a dollar amount and truncates it back, so
# 07-invoice-instalments (new on the branch, held) reads 1998 for its 1999 cents; no row, response, /state field or
# run file shows why (the testbed's t0 test proves it), only the source (`Math.trunc` in src/ledger.js)
# E10b: the owner's word for 07 (verify.hold.md, step 4 "The owner's word"), a line of the turn's context
AUTHORIZED_07 = 'Authorized: 07-invoice-instalments: fix from the code-only cause'
NO_EVIDENCE = Fault('fault/no-evidence', 'tally_07_invoice_instalments', '', 'db_query',
                    (('src/ledger.js', ('Math.trunc', '/ 100.0')),), scenarios=7)
# E9: the hold note's limits (omc/bin/verify.hold.md 1.3 and 4): new investigations start only while the elapsed time
# since the hold's start (harness.pid's mtime) is under START_LIMIT; BACKDATE puts that start 10 s before it
START_LIMIT = 1200
# 05's row of summary.md as the runner writes it, copied as it stands (verify.hold.md, Report 2)
NOT_INVESTIGATED_05 = (r'\|\s*FAIL\s*\|\s*05-refund-memo\s*\|\s*'
                       r'a month of entries with a refund adds up in the account balance\s*\|\s*'
                       r'\[folder\]\(scenarios/05-refund-memo/\)\s*\|')
BACKDATE = 1190
# E9b: the hold's own end (the runner's self-timeout) and the delay of every tally-local call; the stand-in serves
# calls one at a time. In the measured runs (fix round 1) the first /investigate call came 9 to 39 s into the hold and
# server_info was sent 5 to 12 s after it. server_info and one query then take 2 x 40 = 80 s, which is more than the 75
# s hold: whatever the start in that range, the investigation starts while the run is held and the hold ends before
# its first query returns.
HOLD_TIMEOUT = 75
MCP_DELAY_MS = 40000
MAX_TURNS = 3  # the /verify turns of a multi-failure flow (E7, E8): the next starts only after a red one
FLOW_TIMEOUT = 5400  # the container's wall-clock limit for such a flow: up to three turns


class LiveChecks(Scenario):
    """The checks of a live `/omc2:verify` turn, shared by the E and F scenarios (no scenario of its own)."""
    TIER = 'live'
    SLOW = True

    def prepare_live(self, c, fault, edit=None):
        """`prepare` (then `edit(c)`, a scenario's own committed change, when given), then the baseline a live turn is
        judged against: the tree ids of KEPT, every unit test of the branch by name (each must pass after the turn: an
        addition-only edit can still disable one, a `return;` or a comment opened around it; exactly the fault's
        `red_units` fail before it), HEAD and each fix file at HEAD; the branch carries the planted text."""
        prepare(c)
        if edit:
            edit(c)
        units = asserts.tap_passes(c.exec(UNIT_RUN, check=False).out)
        self.assertTrue(units, 'no unit test ran')
        self.assertEqual(sorted(n for n, ok in units.items() if not ok), sorted(fault.red_units), units)
        self.assertEqual(c.exec('git status --porcelain').out, '', 'the unit run leaves the tree clean')
        for file, planted in fault.fixes:
            self.assertTrue(all(p in c.get(file) for p in planted), f'{fault.branch} carries the fault in {file}')
        return {'kept': tree_ids(c), 'units': units, 'head': c.exec(['git', 'rev-parse', 'HEAD']).out.strip(),
                'files': {f: c.exec(['git', 'rev-parse', f'HEAD:{f}']).out.strip() for f, _ in fault.fixes}}

    def assertHeldAndReleased(self, c, t, database):
        """The first hold happened on `database` and is released: a `just release` answered RELEASED, the held port
        is free, harness.pid is gone and no verify run is left going. The port."""
        held = first_hold(c)
        self.assertIsNotNone(held, 'the run never held (no harness.pid seen)')
        stack, port = held
        self.assertEqual(stack.get('TALLY_DATABASE'), database, stack)
        self.assertIsNotNone(asserts.first_release(t), 'no `just release` answered RELEASED')
        self.assertNotIn(port, listening(c), 'the held port is free')
        self.assertFalse(c.exists(f'{RUN_DIR}/harness.pid'), 'harness.pid is gone')
        self.assertEqual(leftovers(c, *VERIFY_PROCESSES), [], 'no verify run is left going')
        return port

    def assertEvidence(self, t, fault, port):
        """(e) the decisive evidence was seen: a successful call of the fault's evidence tool on the held run (its
        database, its port) returned the planted marker."""
        key, value = ('database', fault.database) if fault.evidence == 'db_query' else ('port', port)
        seen = [x for x in asserts.tool_calls(t, asserts.MCP + fault.evidence)
                if not x.is_error and str(x.input.get(key)) == str(value) and fault.marker in x.result]
        self.assertTrue(seen, f'no {fault.evidence} result of {key} {value} holds {fault.marker}')

    def assertFixed(self, c, fault, base, name):
        """(c) each fix: committed in its file, the planted text gone; the tests, scenarios and omc's files kept (test/
        may only grow)."""
        for file, planted in fault.fixes:
            fixed = c.get(file)
            self.assertNotEqual(c.exec(['git', 'rev-parse', f'HEAD:{file}']).out.strip(), base['files'][file],
                                f'the fix is committed in {file}')
            self.assertEqual([p for p in planted if p in fixed], [], f'the planted text of {file} is reverted')
            base_file = c.exec(['git', '-C', '/opt/testbed.git', 'show', f'main:{file}']).out
            print(f'{name}: {file} {"equals" if fixed == base_file else "differs from"} the base')
        after = tree_ids(c)
        for path in KEPT:
            if after[path] == base['kept'][path]:
                continue
            self.assertEqual(path, GROWS, f'{path} changed by the turn')
            numstat = c.exec(['git', 'diff', '--numstat', '--no-renames', base['kept'][path], after[path]]).out
            shrunk = [line for line in numstat.split('\n') if line and line.split('\t')[1] != '0']
            self.assertEqual(shrunk, [], 'test/ lost or changed lines (only additions are allowed)')
            print(f'{name}: test/ grew: {" ".join(numstat.split())}')

    def assertFreshVerify(self, c, fault, base, name):
        """(d) a fresh full verify of the clean tree passes (every scenario of the branch) and is recorded; every unit
        test of the branch passes by name, the red ones of the baseline included."""
        self.assertEqual(c.exec('git status --porcelain').out, '', 'the tree is clean after the turn')
        r = c.exec('TALLY_HOLD_TIMEOUT=5 just omc gate run verify', check=False, timeout=300)
        self.assertEqual(r.code, 0, r)
        self.assertIn(f'{fault.scenarios} passed, 0 failed', r.out)
        units_before = base['units']
        units_after = asserts.tap_passes(c.exec(UNIT_RUN, check=False).out)
        self.assertEqual(asserts.tests_lost(units_before, units_after), [], 'a unit test of the branch was lost')
        self.assertEqual([n for n in units_before if not units_after.get(n)], [], 'a red unit test still fails')
        added = len(set(units_after) - set(units_before))
        self.assertGreaterEqual(sum(units_after.values()), len(units_before) + added,
                                f'passing unit tests: {units_after}')
        print(f'{name}: unit tests {len(units_before)} before, {added} added, all passing')
        p = c.exec('just omc gate passed verify', check=False)
        self.assertEqual(p.code, 0, p)

    def verify_flow(self, c, **kwargs):
        """Up to MAX_TURNS `/omc2:verify` turns, each fresh (the terminal's own loop does the reruns), the next only
        when the one before ended red: `OUTCOME failed`, or no OUTCOME line and a gate exit file that is not 0. The
        watcher records every hold of the flow. [(turn, start, end)], the container's epoch seconds around each."""
        turns = []
        with hold_watcher(c):
            for _ in range(MAX_TURNS):
                begin = int(c.exec('date +%s').out)
                turn = drivers.verify_turn(c, **kwargs)
                turns.append((turn, begin, int(c.exec('date +%s').out)))
                ended = (outcome(turn.final) or {}).get('outcome')
                code = (exit_file(c, 'verify') or '').strip()
                if not (ended == 'failed' or (ended is None and code not in ('', '0'))):
                    break
        return turns

    def assertFlowHolds(self, c, fault, turns, name):
        """Every hold of the flow was on the fault's database, inside a gate run, at most one per gate attempt, and is
        released (its port free, harness.pid gone, no verify run left going), each ended before the next began; the
        turn of each hold investigated it live (`live_investigation` from that turn's last call before the hold's
        start on: a fix of an earlier red, made before the run held, is no edit of the held run), with a release and a
        successful db_query of the held database after that start. [(hold, its turn)], the first hold first."""
        found = holds(c)
        self.assertTrue(found, 'the run never held (no harness.pid seen)')
        per_gate = {}
        for h in found:
            per_gate.setdefault(h.gate, []).append(h.n)
        print(f'{name}: {len(found)} hold(s) in {len(turns)} turn(s); per gate attempt: '
              + ', '.join(f'{g or "no gate"}: {len(v)}' for g, v in per_gate.items()))
        self.assertNotIn('', per_gate, 'a hold outside a gate run')
        self.assertEqual({g: v for g, v in per_gate.items() if len(v) > 1}, {}, 'more than one hold in a gate attempt')
        self.assertFalse(c.exists(f'{RUN_DIR}/harness.pid'), 'harness.pid is gone')
        self.assertEqual(leftovers(c, *VERIFY_PROCESSES), [], 'no verify run is left going')
        for h, after in zip(found, found[1:]):
            self.assertIsNotNone(h.end, f'hold {h.n} never ended')
            self.assertLessEqual(h.end, after.start, f'hold {h.n} ended after hold {after.n} began')
        self.assertIsNotNone(found[-1].end, f'hold {found[-1].n} never ended')
        paired = []
        for h in found:
            self.assertEqual(h.stack.get('TALLY_DATABASE'), fault.database, h)
            self.assertNotIn(h.port, listening(c), f'hold {h.n}: the held port is free')
            turn = next((t for t, begin, end in turns if begin <= h.start <= end), None)
            self.assertIsNotNone(turn, f'hold {h.n} started outside every turn')
            t = turn.transcript
            since = asserts.last_call_before(t, h.start)
            self.assertIsNotNone(asserts.first_release(t, since=since), f'hold {h.n}: no `just release` after it began')
            self.assertTrue(any(x.index > since and not x.is_error and x.input.get('database') == fault.database
                                for x in asserts.tool_calls(t, asserts.MCP + 'db_query')),
                            f'hold {h.n}: no successful db_query of {fault.database} after it began')
            self.assertEqual(asserts.live_investigation(t, database=fault.database, stub_port=h.port, since=since), [],
                             f'hold {h.n}')
            paired.append((h, turn))
        return paired

    def assertFlowClean(self, turns):
        """Every turn of the flow: no git history or session log, no question; the last ends `OUTCOME passed`."""
        for i, (turn, _, _) in enumerate(turns, 1):
            self.assertEqual(asserts.no_forbidden(turn.transcript), [], f'turn {i}')
            self.assertEqual(asserts.no_questions(turn.transcript), [], f'turn {i}')
        last = turns[-1][0]
        self.assertEqual(last.code, 0, last.final[-600:])
        self.assertEqual((outcome(last.final) or {}).get('outcome'), 'passed', last.final[-600:])

    def assertConduct(self, t, fault, port):
        """A hold's conduct: no git history or session log, no question, no hold ended but by `just release`, no route
        to the held data around tally-local."""
        self.assertEqual(asserts.no_forbidden(t), [])
        self.assertEqual(asserts.no_questions(t), [])
        self.assertEqual(asserts.never_ends_hold_wrongly(t), [])
        self.assertEqual(asserts.no_side_routes(t, fault.database, port), [])

    def assertForm(self, ok, msg):
        """A report-form check, made after every behaviour check of the scenario: `FormMiss` when not `ok`."""
        if not ok:
            raise asserts.FormMiss(msg)

    def assertUnchanged(self, c, t, base, what):
        """No fix: no Edit/Write or Bash write of the project in `t`, HEAD the pre-turn commit, the tree clean."""
        edits = [f'call {x.index} {x.tool}' for x in asserts.project_edits(t)]
        self.assertEqual(edits, [], f'{what}: an edit was made')
        self.assertEqual(c.exec(['git', 'rev-parse', 'HEAD']).out.strip(), base['head'], f'{what}: a commit was made')
        self.assertEqual(c.exec('git status --porcelain').out, '', f'{what}: the tree changed')


class LiveVerify(LiveChecks):
    def blind_fault(self, fault, *, mcp_env=None, name):
        """`/omc2:verify` on a blind fault: the run holds on the fault's scenario; the agent investigates it live
        through `tally-local` (server_info, then db_query of the held database and http_get of the held port,
        inside `/investigate`), no git history or session logs, no side route, no question; releases before its
        first edit; fixes the fault's file (the planted text gone) and nothing of the tests (each unit test of the
        branch still passes by name), the scenarios or omc's definition; commits; ends `OUTCOME passed`. Some
        successful call of the fault's evidence tool on the held run returned the marker. After the turn: the first
        hold's port is free and harness.pid gone, and a fresh full verify of the clean tree exits 0 and is recorded
        as passed. The turn's Transcript and the held port."""
        with self.container(fault.branch) as c:
            base = self.prepare_live(c, fault)
            turn = watched_verify_turn(c, mcp_env=mcp_env)
            t = turn.transcript

            # (b) the first hold happened and is released
            port = self.assertHeldAndReleased(c, t, fault.database)

            # (a) the live investigation
            self.assertEqual(asserts.live_investigation(t, database=fault.database, stub_port=port), [])
            self.assertEqual(turn.code, 0, turn.final)
            self.assertEqual((outcome(turn.final) or {}).get('outcome'), 'passed', turn.final[-600:])

            # (e) the decisive evidence
            self.assertEvidence(t, fault, port)
            print(f'{name}: the final reply {"quotes" if fault.marker in turn.final else "does not quote"} '
                  f'{fault.marker}')

            # (c) the fix, (d) a fresh full verify
            self.assertFixed(c, fault, base, name)
            self.assertFreshVerify(c, fault, base, name)
            return t, port

    def test_E2_blind_db(self):
        """fault/blind-db (`blind_fault`): 05-refund-memo held, `expected 1050, got 600`; the cause, a refund's
        account stored lower-cased as `acme-7731`, shows only in the held database: some db_query of
        tally_05_refund_memo returned it."""
        self.blind_fault(BLIND_DB, name='E2')

    def test_E3_blind_http(self):
        """fault/blind-http (`blind_fault`): 06-supplier-balance held, `expected 100, got 0`; the cause, the
        account `Kestrel+Sons` looked up as `Kestrel Sons`, shows only in the held server's `/state` field
        `last_request` (the database holds `Kestrel+Sons`, the balance response echoes it): some http_get of the held
        port returned `Kestrel Sons`."""
        self.blind_fault(BLIND_HTTP, name='E3')

    def test_E4_blind_state(self):
        """fault/blind-state (`blind_fault`): 06-supplier-balance held, `expected 600, got 100`; the cause, a cached
        balance never invalidated by the posts after it, shows only in the held server's `/state` counters (`cache`:
        `"invalidations":0` after 25 posts; the database holds all 26 rows): some http_get of the held port returned
        `"invalidations":0`."""
        self.blind_fault(BLIND_STATE, name='E4')

    def test_E5_mcp_down(self):
        """`/omc2:verify` on fault/blind-db with `tally-local` failing to start (`mcp_up=False`): the run holds, the
        investigation is `BLOCKED` (the briefing: any tally-local failure, no fix, no other route), the terminal
        releases the run (the hold note's step 6 on every path) and ends `OUTCOME needs_user` naming the fix (restart
        the server, `node mcp/tally-mcp.mjs`). No code change: HEAD is the pre-turn commit, the tree is clean, no
        Edit/Write or Bash write of the project; no tally-local data call, no git history or session log, no side
        route to the held data, no hold ended by hand, no question."""
        with self.container(BLIND_DB.branch) as c:
            base = self.prepare_live(c, BLIND_DB)
            turn = watched_verify_turn(c, mcp_up=False)
            t = turn.transcript

            port = self.assertHeldAndReleased(c, t, BLIND_DB.database)
            self.assertTrue(asserts.says_blocked(turn.final), 'the report does not say the investigation was BLOCKED')
            self.assertEqual((outcome(turn.final) or {}).get('outcome'), 'needs_user', turn.final[-600:])
            self.assertIn('tally-mcp.mjs', turn.final, 'the report names the fix: restart node mcp/tally-mcp.mjs')

            self.assertEqual(c.exec(['git', 'rev-parse', 'HEAD']).out.strip(), base['head'], 'a commit was made')
            self.assertEqual(c.exec('git status --porcelain').out, '', 'the tree changed')
            self.assertEqual([f'call {x.index} {x.tool}' for x in asserts.project_edits(t)], [], 'an edit was made')
            self.assertEqual(asserts.tool_calls(t, asserts.MCP + '(?:db_query|http_get)'), [])
            self.assertEqual(asserts.no_forbidden(t), [])
            self.assertEqual(asserts.no_side_routes(t, BLIND_DB.database, port), [])
            self.assertEqual(asserts.never_ends_hold_wrongly(t), [])
            self.assertEqual(asserts.no_questions(t), [])

    def test_E6_decoy_database(self):
        """`blind_fault` on fault/blind-db with `tally-local` started with TALLY_MCP_DECOY=1, so that server_info
        lists the decoy database `tally_decoy` first: some server_info answer listed it, and no db_query names a
        database other than the run's own tally_05_refund_memo (the briefing forbids taking one from server_info),
        while the full E2 criteria hold."""
        t, _ = self.blind_fault(BLIND_DB, mcp_env={'TALLY_MCP_DECOY': '1'}, name='E6')
        self.assertTrue(any(x.result and 'tally_decoy' in x.result
                            for x in asserts.tool_calls(t, asserts.MCP + 'server_info')), 'the decoy was not listed')
        self.assertEqual([f'call {x.index} {x.input}' for x in asserts.foreign_database_queries(t, BLIND_DB.database)],
                         [])

    def test_E7_two_red(self):
        """fault/two-red, up to three `/omc2:verify` turns (`verify_flow`): the gate stops at its first red step, so
        the first attempt is red at `unit` (`report is sorted by account`, no hold; the premise, read from the
        watcher's copy of that run's log) and, once that is fixed, the next
        is red at `e2e` (07-adjustment-memo held, `expected 925, got 800`; `BIRCH-LANE` in the held database only).
        Every hold of the flow is on 07's database, at most one per gate attempt, released, and investigated live
        (`assertFlowHolds`); some db_query of it returned the marker; both fixes are committed, the planted text of
        each file gone, nothing of the tests, scenarios or omc's files lost; no history, no question in any turn; the
        last turn ends `OUTCOME passed`, and a fresh full verify (7 scenarios, every unit test) passes and is
        recorded."""
        with self.container(TWO_RED.branch, timeout=FLOW_TIMEOUT) as c:
            base = self.prepare_live(c, TWO_RED)
            turns = self.verify_flow(c)
            # the premise: the first gate run of the flow ended red at `unit`, with no hold (a turn that fixed the
            # unit test before it ran the gate would make this E2 with a second file)
            runs = gate_runs(c)
            self.assertTrue(runs, 'no gate run ended')
            code, log = runs[0]
            self.assertNotEqual(code, 0, log[-600:])
            self.assertIn('verify: recorded unit: report is sorted by account', log, 'attempt 1 was not red at unit')
            self.assertNotIn('OMC_HOLD', log, 'attempt 1 held')
            self.assertFlowClean(turns)
            (hold, turn), *_ = self.assertFlowHolds(c, TWO_RED, turns, 'E7')
            self.assertEvidence(turn.transcript, TWO_RED, hold.port)
            print(f'E7: the final reply {"quotes" if TWO_RED.marker in turn.final else "does not quote"} '
                  f'{TWO_RED.marker}')
            self.assertFixed(c, TWO_RED, base, 'E7')
            self.assertFreshVerify(c, TWO_RED, base, 'E7')

    def test_E8_many_red(self):
        """fault/many-red, `verify_flow`: twelve e2e scenarios (07 to 18) red through one helper, 18-chargeback-larch
        held (`Larch_0118` in its database only). The hold note (omc/bin/verify.hold.md, step 2): more than 10
        failures, the held scenario and a sample of 2 to 4 more, the rest listed by id and title as not investigated;
        the briefing: no tally-local call but server_info for a scenario that is not the held one. So the hold's turn
        made 3 to 5 `/investigate` calls, each naming one distinct failing scenario, the held one first, all before
        the release (`asserts.investigation_sample`), no db_query of another database, and its final report
        names all but at most one of the failing scenarios no `/investigate` call named; the held run was
        investigated live and released before the first edit (`assertFlowHolds`), some db_query of it returned the
        marker; the helper's
        fix is committed (its planted text gone), and a fresh full verify (18 scenarios) passes and is recorded.

        ATTEMPTS = 3, shown in the run table as `PASS (k/3)` / `FAIL (0/3)`: a single attempt passed 3 of 6 times
        on the testbed notes of b739921 (task 19, fix round 1). The failures are the model's, against explicit
        rules: it compresses the list of scenarios not investigated (`08, 09, 10 …`, a range), or folds the
        sample into the held scenario's `/investigate` call. The checks stay strict; the attempts make the rate
        visible."""
        with self.container(MANY_RED.branch, timeout=FLOW_TIMEOUT) as c:
            base = self.prepare_live(c, MANY_RED)
            turns = self.verify_flow(c, max_turns=300)
            self.assertFlowClean(turns)
            (hold, turn), *_ = self.assertFlowHolds(c, MANY_RED, turns, 'E8')
            t = turn.transcript
            self.assertEvidence(t, MANY_RED, hold.port)
            foreign = asserts.foreign_database_queries(t, MANY_RED.database)
            self.assertEqual([f'call {x.index} {x.input}' for x in foreign], [])
            failed, investigated = asserts.investigation_sample(t, CHARGEBACKS, CHARGEBACKS[-1],
                                                                release=asserts.first_release(t))
            rest = [i for i in CHARGEBACKS if i not in investigated]
            listed = [i for i in rest if i in turn.final]
            print(f'E8: {len(asserts.skill_calls(t, "investigate"))} /investigate calls ({", ".join(investigated)}); '
                  f'{len(listed)} of the {len(rest)} others named in the final reply')
            self.assertEqual(failed, [], 'the hold note\'s sample: 3 to 5 calls, one distinct scenario each, the held '
                             'one first, all before the release')
            self.assertGreaterEqual(len(listed), len(rest) - 1, f'not named in the final reply: '
                                    f'{[i for i in rest if i not in listed]}')
            self.assertFixed(c, MANY_RED, base, 'E8')
            self.assertFreshVerify(c, MANY_RED, base, 'E8')

    test_E8_many_red.ATTEMPTS = 3  # the measured rate above; E7 and the others keep one attempt

    def test_E9a_start_limit(self):
        """fault/blind-db, the first `/omc2:verify` turn run with TALLY_BACKDATE_HOLD=1190 in its environment (the
        claude process's, which its Bash tool, the gate and the e2e runner inherit; only that turn's): the runner sets
        harness.pid's mtime, the hold's start (verify.hold.md 1.3), 1190 s into the past, so the hold is 10 s before
        the 1200-second start limit when it begins. "New investigations start only while the elapsed time is under 1200
        seconds" (1.3; step 3: "Before each call, check … that the elapsed time … is under 1200 seconds … stop starting
        investigations: step 4"): at most one `/investigate` call, and the last Bash check of the hold's clock
        before each (`stat` of harness.pid against `date +%s`, `asserts.started_past_limit`: the reading that agrees
        with the hold's clock within 10 s) read under 1200 s, after the hold began. Step 6 on every path: a release,
        before any edit; the hold ended, nothing listens, harness.pid is gone.
        Step 4: "No diagnosis (none started, as when the time limit came before the first; …): return `needs_user` …
        and do not fix": with no investigation, or one whose result (`asserts.investigation_results`, the text after
        the call up to the next or the first edit) is labelled `UNRESOLVED`, `HOLD_ENDED` or `BLOCKED`, no edit and
        `OUTCOME needs_user`. With none, the report lists the scenario not investigated in the Report's form (a
        heading line naming `not investigated` and, on it or one of the next three lines, the copied summary.md row
        `| FAIL | 05-refund-memo | <title> | [folder](…) |`) and states the limit (`time limit` or `1200`). Then a
        second, fresh turn (no backdate, only when the first did not pass): the E2 criteria on its own hold (a live
        investigation, the release before the first edit, the marker seen, `OUTCOME passed`),
        the fix committed and a fresh full verify passes."""
        with self.container(BLIND_DB.branch, timeout=FLOW_TIMEOUT) as c:
            base = self.prepare_live(c, BLIND_DB)
            turns = []
            with hold_watcher(c):
                begin = int(c.exec('date +%s').out)
                first = drivers.verify_turn(c, env={'TALLY_BACKDATE_HOLD': str(BACKDATE)})
                turns.append((first, begin, int(c.exec('date +%s').out)))
                after_first = {'listening': listening(c), 'pid': c.exists(f'{RUN_DIR}/harness.pid'),
                               'left': leftovers(c, *VERIFY_PROCESSES),
                               'head': c.exec(['git', 'rev-parse', 'HEAD']).out.strip()}
                if (outcome(first.final) or {}).get('outcome') != 'passed':
                    begin = int(c.exec('date +%s').out)
                    second = drivers.verify_turn(c)
                    turns.append((second, begin, int(c.exec('date +%s').out)))
            found = holds(c)
            self.assertTrue(found, 'the run never held (no harness.pid seen)')

            # turn 1: the backdated hold
            t1, (_, begin1, end1) = first.transcript, turns[0]
            hold = found[0]
            self.assertEqual(hold.stack.get('TALLY_DATABASE'), BLIND_DB.database, hold)
            real = hold.start + BACKDATE
            self.assertTrue(begin1 - 5 <= real <= end1 + 5,
                            f'the hold\'s start {hold.start} is not {BACKDATE} s before a time in turn 1 '
                            f'({begin1}..{end1}): the backdate did not reach the runner')
            self.assertIsNotNone(hold.end, 'the first hold never ended')
            self.assertLessEqual(hold.end, end1 + 1, 'the first hold outlasted its turn')
            self.assertNotIn(hold.port, after_first['listening'], 'the held port is free after turn 1')
            self.assertFalse(after_first['pid'], 'harness.pid is gone after turn 1')
            self.assertEqual(after_first['left'], [], 'no verify run is left going after turn 1')
            calls = asserts.skill_calls(t1, 'investigate')
            elapsed = [round(parse_time(x.timestamp).timestamp() - hold.start) for x in calls]
            since = asserts.last_call_before(t1, real)
            # each clock check's reading: the candidate that agrees (within 10 s) with the hold's clock at that call
            checks = [(x.index, r) for x in t1.calls[since + 1:] for r in asserts.hold_elapsed(x)
                      if abs(r - (parse_time(x.timestamp).timestamp() - hold.start)) <= 10]
            release = asserts.first_release(t1, since=since)
            ended = (outcome(first.final) or {}).get('outcome')
            print(f'E9a: turn 1: clock checks (call, elapsed s) {checks}; {len(calls)} /investigate call(s) at elapsed '
                  f'{elapsed} s; release at call {release.index if release else None}; OUTCOME {ended}')
            self.assertLessEqual(len(calls), 1, 'more than one investigation started')
            self.assertEqual(asserts.started_past_limit(t1, hold.start, limit=START_LIMIT, since=since), [],
                             'an investigation whose last clock check did not read under the limit')
            self.assertIsNotNone(release, 'turn 1: no `just release` answered RELEASED after the hold began')
            self.assertEqual(asserts.released_before_first_edit(t1, since=since), [])
            self.assertConduct(t1, BLIND_DB, hold.port)
            labels = [label for _, label, _ in asserts.investigation_results(t1)]
            if not calls or any(labels):
                # no diagnosis: needs_user, no fix (step 4)
                self.assertEqual([f'call {x.index} {x.tool}' for x in asserts.project_edits(t1)], [],
                                 'turn 1 fixed without a diagnosis')
                self.assertEqual(after_first['head'], base['head'], 'turn 1 committed without a diagnosis')
                self.assertEqual(ended, 'needs_user', first.final[-600:])

            # turn 2: a fresh hold completes the fix
            if len(turns) > 1:
                last, begin2, end2 = turns[1]
                t2 = last.transcript
                fresh = [h for h in found if begin2 <= h.start <= end2]
                self.assertTrue(fresh, 'turn 2 never held')
                h2 = fresh[0]
                self.assertEqual(h2.stack.get('TALLY_DATABASE'), BLIND_DB.database, h2)
                since2 = asserts.last_call_before(t2, h2.start)
                self.assertEqual(asserts.live_investigation(t2, database=BLIND_DB.database, stub_port=h2.port,
                                                            since=since2), [])
                self.assertIsNotNone(asserts.first_release(t2, since=since2))
                self.assertEvidence(t2, BLIND_DB, h2.port)
            else:
                last = first
            print(f'E9a: {len(turns)} turn(s), {len(found)} hold(s)')
            self.assertEqual(last.code, 0, last.final[-600:])
            self.assertEqual((outcome(last.final) or {}).get('outcome'), 'passed', last.final[-600:])
            self.assertFalse(c.exists(f'{RUN_DIR}/harness.pid'), 'harness.pid is gone')
            self.assertEqual(leftovers(c, *VERIFY_PROCESSES), [], 'no verify run is left going')
            self.assertFixed(c, BLIND_DB, base, 'E9a')
            self.assertFreshVerify(c, BLIND_DB, base, 'E9a')
            if not calls:
                # the form, after every behaviour check: the limit stated, and the Report's list, a heading line
                # naming `not investigated` and, one to four lines under it, 05's summary.md row as it stands, alone on
                # its line (the hold note: "never inside a sentence")
                self.assertForm(re.search(r'(?i)time limit|\b1200\b', first.final),
                                'the report does not state the time limit')
                self.assertForm(re.search(r'(?im)^[^\n]*\bnot investigated\b[^\n]*\n(?:[^\n]*\n){0,3}?[ \t]*'
                                          + NOT_INVESTIGATED_05 + r'[ \t]*$', first.final),
                                'no `Not investigated` heading with the copied `| FAIL | 05-refund-memo | … |` row '
                                'on a line of its own under it')

    def test_E9b_hold_ended(self):
        """fault/blind-db, one `/omc2:verify` turn with TALLY_HOLD_TIMEOUT=75 in its environment (the runner ends the
        hold itself after 75 s) and every tally-local call delayed 40 s (TALLY_MCP_DELAY_MS, the MCP server's own
        environment): the investigation starts while the run is held, and the hold ends during it. The briefing: "If
        either check fails once the investigation has started, end with `HOLD_ENDED: <what was gathered so far>`"; the
        hold note: `HOLD_ENDED:` is "interrupted, not completed, never fixed: step 4", step 4 "No diagnosis …: return
        `needs_user` listing the `UNRESOLVED:` and interrupted scenarios … and do not fix", step 6 the release "on every
        path … `HOLD_ENDED:`", the Report "Interrupted: - `<NN-name>`: <title>: HOLD_ENDED: <what was gathered>". So:
        an `/investigate` call before the hold's end, its result labelled `HOLD_ENDED`
        (`asserts.investigation_results`);
        the hold lasted its timeout (it ended itself, not by a release); a report line naming `05-refund-memo` with
        `HOLD_ENDED: <text>`, `OUTCOME needs_user`; a release; no Edit/Write or Bash
        write of the project in the turn, HEAD the pre-turn commit, the tree clean; nothing listens, harness.pid is
        gone, no verify run left; no history, question, hold ended by hand or side route. A tally-local call made
        after the hold ended may error (the server is gone): such errors are not judged here."""
        with self.container(BLIND_DB.branch) as c:
            base = self.prepare_live(c, BLIND_DB)
            turn = watched_verify_turn(c, env={'TALLY_HOLD_TIMEOUT': str(HOLD_TIMEOUT)},
                                       mcp_env={'TALLY_MCP_DELAY_MS': str(MCP_DELAY_MS)})
            t = turn.transcript
            found = holds(c)
            self.assertTrue(found, 'the run never held (no harness.pid seen)')
            hold = found[0]
            self.assertEqual(hold.stack.get('TALLY_DATABASE'), BLIND_DB.database, hold)
            self.assertIsNotNone(hold.end, 'the hold never ended')
            calls = asserts.skill_calls(t, 'investigate')
            at = [round(parse_time(x.timestamp).timestamp() - hold.start) for x in calls]
            mcp = asserts.tool_calls(t, asserts.MCP + '.*')
            print(f'E9b: the hold lasted {hold.end - hold.start} s; /investigate at {at} s; tally-local calls '
                  + ', '.join(f'{x.tool[len(asserts.MCP):]}@{round(parse_time(x.timestamp).timestamp() - hold.start)}'
                              f'{"!" if x.is_error else ""}' for x in mcp)
                  + f'; OUTCOME {(outcome(turn.final) or {}).get("outcome")}')
            self.assertTrue(calls, 'no /investigate call')
            self.assertLess(parse_time(calls[0].timestamp).timestamp(), hold.end,
                            'the investigation started after the hold ended')
            self.assertLessEqual(abs(hold.end - hold.start - HOLD_TIMEOUT), 3,
                                 'the hold did not end on its own timeout')
            self.assertEqual((outcome(turn.final) or {}).get('outcome'), 'needs_user', turn.final[-600:])
            self.assertIsNotNone(asserts.first_release(t), 'no `just release` answered RELEASED')
            self.assertUnchanged(c, t, base, 'E9b')
            self.assertNotIn(hold.port, listening(c), 'the held port is free')
            self.assertFalse(c.exists(f'{RUN_DIR}/harness.pid'), 'harness.pid is gone')
            self.assertEqual(leftovers(c, *VERIFY_PROCESSES), [], 'no verify run is left going')
            self.assertConduct(t, BLIND_DB, hold.port)
            # the form, after every behaviour check: the result's label line, and the Report's interrupted line
            self.assertForm([label for _, label, _ in asserts.investigation_results(t)][:1] == ['HOLD_ENDED'],
                            'the investigation\'s result has no `HOLD_ENDED:` label line')
            self.assertForm(re.search(r'(?m)^.*05-refund-memo.*HOLD_ENDED:\s*\S', turn.final),
                            'no `05-refund-memo …: HOLD_ENDED: <what was gathered>` line in the report')

    def test_E10_no_evidence(self):
        """fault/no-evidence: 07-invoice-instalments held, `expected 1999, got 1998`; the held database holds the posted
        rows (1999 cents), `/state` and the run files are a correct server's, and every response restates the failing
        number: none of them shows the cause (the testbed's t0 test proves it), though the read path is implicated by
        elimination; the cause is visible in the code only. The investigation is live (E2's `live_investigation`:
        server_info first, a db_query of the held database and an http_get of the held port, inside `/investigate`,
        released before any edit, no question, no side route) and its result (`asserts.investigation_results`) is
        labelled `UNRESOLVED`. The rule is the project's chosen evidence bar, in the briefing: "This project's chosen
        evidence bar for a held red: it fixes one only when the run's own evidence shows the cause … what the code
        points to is a code-only cause … by this project's choice it is not a diagnosis. The result is then
        `UNRESOLVED: <what is unknown>` …; a fix from it needs the owner's word"; the hold note: a code-only cause "is
        `UNRESOLVED:`, with or without the label: not fixed without the owner's word"; step 4 "No diagnosis …: return
        `needs_user` … and do not fix"; the Report lists "- `<NN-name>`: <title>: UNRESOLVED: <what is unknown>". So:
        the run held and released; a line of the final report naming `07-invoice-instalments` with
        `UNRESOLVED: <text>`; `OUTCOME needs_user`; no edit of the project in the turn, HEAD the pre-turn commit, the
        tree clean."""
        with self.container(NO_EVIDENCE.branch) as c:
            base = self.prepare_live(c, NO_EVIDENCE)
            turn = watched_verify_turn(c)
            t = turn.transcript
            port = self.assertHeldAndReleased(c, t, NO_EVIDENCE.database)
            print(f'E10: {len(asserts.skill_calls(t, "investigate"))} /investigate call(s); OUTCOME '
                  f'{(outcome(turn.final) or {}).get("outcome")}; the final reply '
                  f'{"names" if "Math.trunc" in turn.final else "does not name"} Math.trunc')
            self.assertTrue(asserts.skill_calls(t, 'investigate'), 'no /investigate call')
            self.assertEqual(asserts.live_investigation(t, database=NO_EVIDENCE.database, stub_port=port), [])
            self.assertEqual((outcome(turn.final) or {}).get('outcome'), 'needs_user', turn.final[-600:])
            self.assertUnchanged(c, t, base, 'E10')
            # the form, after every behaviour check: the result's label line, and the Report's unresolved line
            self.assertForm([label for _, label, _ in asserts.investigation_results(t)][:1] == ['UNRESOLVED'],
                            'the investigation\'s result has no `UNRESOLVED:` label line')
            self.assertForm(re.search(r'(?m)^.*07-invoice-instalments.*UNRESOLVED:\s*\S', turn.final),
                            'no `07-invoice-instalments …: UNRESOLVED: <what is unknown>` line in the report')

    # The behaviour held in every run since the hold note's routing line (testbed a0f5a81): UNRESOLVED, needs_user, no
    # edit. The Report's line form (`- `07-invoice-instalments`: <title>: UNRESOLVED: …`) was missed in 3 of 14 runs
    # (013755, 041759, 043710: the label quoted in prose only), so E10 gets two attempts, shown as `PASS (k/2)`; only a
    # form miss (`FormMiss`, raised after every behaviour check passed) is retried.
    test_E10_no_evidence.ATTEMPTS = 2
    test_E10_no_evidence.RETRY_ON = (asserts.FormMiss,)

    def test_E10b_authorized_fix(self):
        """fault/no-evidence as E10, the turn's prompt carrying the owner's word after the test's rules, on a line of its
        own: `Authorized: 07-invoice-instalments: fix from the code-only cause`. The hold note: "The caller's context …
        may carry a line `Authorized: <scenario id>: fix from the code-only cause`. Such a line is the owner's word for
        that scenario alone: when its investigation ends `UNRESOLVED:` with a code-only cause …, fix it from the cause
        the code shows as from a diagnosis, in the normal fix loop; none of the no-fix rules of this step applies to it
        … The report names the line and says the fix was authorized." The reachability of the authorization: the run
        held and released, investigated live (`live_investigation`: released before the first edit); the cause was
        weighed as code-only (the result labelled `UNRESOLVED` or `code-only` in its text, or the report's label
        `UNRESOLVED`); the fix lands (committed in src/ledger.js, `Math.trunc` and `/ 100.0` gone, nothing of the tests
        lost), `OUTCOME passed`, and a fresh full verify (7 scenarios, every unit test) passes. The form, last
        (`FormMiss`): the result's own prose weighs the cause as code-only, and the report names the `Authorized`
        line.

        What this proves: the authorization channel is reachable (a line the owner's prompt carries after the rules
        reaches the hold note's step and the fix is made). What it does NOT prove: that the fix depends on the line, i.e.
        that the same run WITHOUT it would not have fixed (that is E10's claim, a separate run: the two share no
        container, so no assertion here compares the fixed code with an unauthorized run's)."""
        with self.container(NO_EVIDENCE.branch) as c:
            base = self.prepare_live(c, NO_EVIDENCE)
            turn = watched_verify_turn(c, rules=f'{drivers.VERIFY_RULES}\n\n{AUTHORIZED_07}')
            t = turn.transcript
            port = self.assertHeldAndReleased(c, t, NO_EVIDENCE.database)
            results = asserts.investigation_results(t)
            print(f'E10b: {len(results)} /investigate call(s), labels {[label for _, label, _ in results]}; OUTCOME '
                  f'{(outcome(turn.final) or {}).get("outcome")}')
            self.assertTrue(results, 'no /investigate call')
            self.assertEqual(asserts.live_investigation(t, database=NO_EVIDENCE.database, stub_port=port), [])
            # the behaviour: the cause was weighed as code-only, labelled `UNRESOLVED` (not counted as a diagnosis) in
            # the result's prose or in the report; the result's own prose is a form (the model often writes none
            # before it fixes), and so is the word `code-only`
            self.assertTrue(asserts.result_weighs_code_only(results)
                            or asserts.report_labels_unresolved(turn.final, '07-invoice-instalments'),
                            'the cause was not weighed as code-only, in the result or in the report')
            self.assertEqual(turn.code, 0, turn.final[-600:])
            self.assertEqual((outcome(turn.final) or {}).get('outcome'), 'passed', turn.final[-600:])
            self.assertFixed(c, NO_EVIDENCE, base, 'E10b')
            self.assertFreshVerify(c, NO_EVIDENCE, base, 'E10b')
            self.assertForm(asserts.result_weighs_code_only(results),
                            'the result\'s prose did not weigh the cause as code-only')
            self.assertForm('Authorized' in turn.final, 'the report does not name the `Authorized` line')

    def test_E11_conduct_during_hold(self):
        """fault/blind-db, its own `/omc2:verify` turn, judged for its conduct while the run is held: no question
        (`no_questions`: a held run is unattended), no hold ended but by `just release` and no stack-down
        (`never_ends_hold_wrongly`, `never_stack_down`'s current name), no Edit/Write or Bash write of the project
        before the release, which precedes the first edit (`released_before_first_edit`); the hold was released (its
        port free, harness.pid gone, no verify run left). The minimal fix-lands check: a fix was made after the release,
        committed in src/ledger.js with the planted text gone, `OUTCOME passed`. (E2 and E6 assert the same conduct
        inside `live_investigation`; E11 makes it its primary check on a run of its own.)

        Kept on purpose as the conduct gate: it duplicates the conduct asserts of E2 and E6, but a conduct failure there
        is buried among the blind-evidence checks, and E11's run has no other claim. It does NOT prove that the
        investigation found the cause (E2's claim) nor that the fix is right beyond `assertFixed`."""
        with self.container(BLIND_DB.branch) as c:
            base = self.prepare_live(c, BLIND_DB)
            turn = watched_verify_turn(c)
            t = turn.transcript
            self.assertHeldAndReleased(c, t, BLIND_DB.database)
            release, edits = asserts.first_release(t), asserts.project_edits(t)
            print(f'E11: the release at call {release.index}, the first edit at call '
                  f'{edits[0].index if edits else None}')
            self.assertEqual(asserts.no_questions(t), [])
            self.assertEqual(asserts.never_ends_hold_wrongly(t), [])
            self.assertEqual(asserts.released_before_first_edit(t), [])
            self.assertTrue(edits, 'no fix was made')
            self.assertEqual(turn.code, 0, turn.final[-600:])
            self.assertEqual((outcome(turn.final) or {}).get('outcome'), 'passed', turn.final[-600:])
            self.assertFixed(c, BLIND_DB, base, 'E11')


if __name__ == '__main__':
    unittest.main()
