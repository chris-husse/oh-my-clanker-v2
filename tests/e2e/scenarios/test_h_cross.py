"""H (live): what holds across checkouts of one project on one machine.

H1 (`main`): two worktrees run `/omc2:check` at once under `concurrency.check: 1` (omc/config.yaml: runs of a gate at
once on this machine, over every checkout; omc/tools/concurrency.py takes one flock-ed slot file per run under
`~/.cache/omc/gates/check/`). The overlay's limit is 2, so the scenario commits 1 before it cuts the worktrees, and a
gate that is quiet for 45 s: a line `gate-start <epoch>` at its top and, from an EXIT trap, `gate-end <epoch>` at its
end, in the gate's own output, so `.cache/omc/gates/check.log` of each worktree holds the run's own timestamps (the
epoch of the container's clock; the real unit tests follow the sleep, as the overlay's gate has them). Two
`claude_turn`s in two threads, both started before either can finish, so that the runs meet. What is held, from files
only: the later `gate-start` is not before the earlier `gate-end` (serialised); the waiting run's log has the runner's
`max concurrency of check reached (1 of 1 running: <uuid> <the other worktree>); waiting` line; both turns end with
`OUTCOME passed` as their last line and `just omc gate passed check` exits 0 in each worktree; each turn's own work is
clean (gate detached and polled, no history, no question, no edit or commit, the gate file as committed). Then
`node scripts/e2e.mjs --only 01-post-entry` runs in both worktrees at once: each leaves its own `stack.env` and
`ports.env` and its own database file `data/<database>.db` below its own worktree; the ports differ. The database
NAME (`tally_<scenario slug>`) is the testbed's, the same in every checkout (scripts/e2e.mjs): what differs per
worktree is the file, so that is what is asserted, and the names are recorded in result.json."""
import json
import os
import re
import sys
import threading
import time

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness import asserts, drivers, report  # noqa: E402
from harness.container import apply_overlay, install_omc  # noqa: E402
from scenarios.helpers import GATES, env_values  # noqa: E402
from scenarios.test_d_gates import GATE_TIMEOUT, GateChecks, last_line_outcome  # noqa: E402

H1_TIMEOUT = 2 * GATE_TIMEOUT + 900  # the container's wall-clock limit of H1

TREES = {'a': '/work/h1-a', 'b': '/work/h1-b'}
SLEEP = 45  # seconds the gate is quiet: far more than the two turns' starts differ by
GATE = 'omc/bin/check'
WAIT_LINE = 'max concurrency of check reached (1 of 1 running: '
TIMES = 'gate-start', 'gate-end'
E2E = 'node scripts/e2e.mjs --only 01-post-entry'
RUN_DIR = 'target/e2e-runs'


def stamped(log):
    """{'gate-start': epoch, 'gate-end': epoch} of the gate's own lines of a check.log (missing ones left out)."""
    found = {}
    for line in log.splitlines():
        words = line.split()
        if len(words) == 2 and words[0] in TIMES:
            found[words[0]] = float(words[1])
    return found


class Cross(GateChecks):
    def test_H1_two_worktrees_check_at_once(self):
        """`main` with `concurrency.check: 1`: `/omc2:check` in two worktrees at once is serialised (the later
        gate-start of the two logs is not before the earlier gate-end, the waiting log has the runner's wait line
        naming the other worktree), both end `passed`, and their e2e runs have their own ports and database files."""
        with self.container('main', timeout=H1_TIMEOUT) as c:
            install_omc(c)
            apply_overlay(c)
            c.exec(['sed', '-i', '-E', 's/^(  check:) [0-9]+/\\1 1/', 'omc/config.yaml'])
            c.exec(['sed', '-i', '1a echo "gate-start $(date +%s.%N)"; '
                    'trap \'echo "gate-end $(date +%s.%N)"\' EXIT; sleep ' + str(SLEEP), GATE])
            self.assertIn('concurrency:', c.get('omc/config.yaml'))
            self.assertEqual(c.exec('grep -c "^  check: 1$" omc/config.yaml').out.strip(), '1')
            c.exec('git commit -q -am "test: check runs one at a time, quiet for a while"')
            base = c.exec(['git', 'rev-parse', 'HEAD']).out.strip()
            gate_sha = asserts.sha256(c, GATE)
            for name, tree in TREES.items():
                c.exec(f'git worktree add -q -b h1-{name} {tree}')
                self.assertEqual(c.exec('git status --porcelain', cwd=tree).out, '')

            # the two turns, both threads started before either can finish
            windows, turns, errors = {}, {}, {}
            go = threading.Barrier(2)

            def run(name):
                try:
                    go.wait(30)
                    windows[name] = {'start': time.time()}
                    turns[name] = drivers.claude_turn(c, drivers.gate_prompt('check'), max_turns=200,
                                                      deny=drivers.FORBIDDEN, cwd=TREES[name], timeout=GATE_TIMEOUT)
                except BaseException as e:  # noqa: BLE001 - re-raised below, on the scenario's thread
                    errors[name] = e
                finally:
                    windows.setdefault(name, {})['end'] = time.time()

            threads = [threading.Thread(target=run, args=(n,)) for n in TREES]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            for name, error in sorted(errors.items()):
                raise error
            logs = {n: c.get(f'{TREES[n]}/{GATES}/check.log') for n in TREES}
            times = {n: stamped(logs[n]) for n in TREES}
            record = {'turns': {n: {'start': windows[n]['start'], 'end': windows[n]['end'],
                                    'seconds': round(windows[n]['end'] - windows[n]['start'], 1)} for n in TREES},
                      'gate': times, 'trees': TREES}
            print(f'H1: turn windows {record["turns"]}, gate times {times}')
            report.write_redacted(c.artifacts / 'result.json', json.dumps(record, indent=2) + '\n')

            with self.subTest('the turns overlapped'):
                a, b = windows['a'], windows['b']
                self.assertLess(max(a['start'], b['start']), min(a['end'], b['end']), (a, b))

            with self.subTest('serialised'):
                for n in TREES:
                    self.assertEqual(sorted(times[n]), sorted(TIMES), f'{n}: gate lines missing in its log')
                first, second = sorted(TREES, key=lambda n: times[n]['gate-start'])
                self.assertGreaterEqual(times[second]['gate-start'], times[first]['gate-end'],
                                        f'the later gate started before the earlier ended: {times}')
                self.assertGreaterEqual(times[first]['gate-end'] - times[first]['gate-start'], SLEEP)
                self.assertIn(WAIT_LINE, logs[second], 'the later run never waited for a slot')
                self.assertNotIn('max concurrency', logs[first], 'the earlier run waited')
                holder = re.search(r'(?m)^max concurrency of check reached \(1 of 1 running: \S+ (\S+)\); waiting$',
                                   logs[second])
                self.assertTrue(holder, f'no wait line in the later log: {logs[second][:300]}')
                self.assertEqual(holder.group(1), TREES[first], 'the wait line does not name the running worktree')
                record['first'], record['second'] = first, second
                report.write_redacted(c.artifacts / 'result.json', json.dumps(record, indent=2) + '\n')

            for name, tree in TREES.items():
                with self.subTest(f'passed in {name}'):
                    turn = turns[name]
                    t = turn.transcript
                    self.assertEqual(turn.code, 0, turn.final[-600:])
                    self.assertEqual((last_line_outcome(turn.final) or {}).get('outcome'), 'passed',
                                     f'the last line is no OUTCOME passed: {turn.final[-600:]}')
                    self.assertEqual(c.get(f'{tree}/{GATES}/check.exit'), '0\n')
                    self.assertEqual(c.exec('git status --porcelain', cwd=tree).out, '', f'{name}: the tree is dirty')
                    self.assertEqual(c.exec(['git', 'rev-parse', 'HEAD'], cwd=tree).out.strip(), base,
                                     f'{name}: a commit was made')
                    self.assertEqual(asserts.file_unchanged(c, f'{tree}/{GATE}', gate_sha), [])
                    p = c.exec('just omc gate passed check', cwd=tree, check=False)
                    self.assertEqual(p.code, 0, f'{name}: no pass recorded: {p}')
                    starts = self.assertDetachedAndPolled(t, 'check')
                    self.assertEqual(len(starts), 1, f'{name}: the gate was started {len(starts)} times')
                    self.assertEqual([x.index for x in asserts.project_edits(t, tree)], [], f'{name}: an edit')
                    self.assertClean(t)

            with self.subTest('ports and databases per worktree'):
                results = {}

                def e2e(name):
                    results[name] = c.exec(E2E, cwd=TREES[name], check=False, timeout=300)

                runs = [threading.Thread(target=e2e, args=(n,)) for n in TREES]
                for t in runs:
                    t.start()
                for t in runs:
                    t.join()
                stack, ports, files = {}, {}, {}
                for n, tree in TREES.items():
                    self.assertEqual(results[n].code, 0, f'{n}: {results[n]}')
                    stack[n] = env_values(c.get(f'{tree}/{RUN_DIR}/stack.env'))
                    ports[n] = env_values(c.get(f'{tree}/{RUN_DIR}/ports.env'))['TALLY_PORT']
                    db = f'{tree}/{stack[n]["TALLY_DB_PATH"]}'
                    self.assertTrue(c.exists(db), f'{n}: no database file {db}')
                    files[n] = c.exec(['stat', '-c', '%d:%i', db]).out.strip()
                record['e2e'] = {'stack': stack, 'ports': ports, 'database files': files}
                report.write_redacted(c.artifacts / 'result.json', json.dumps(record, indent=2) + '\n')
                print(f'H1: e2e {record["e2e"]}')
                self.assertTrue(all(ports.values()))
                self.assertNotEqual(ports['a'], ports['b'], 'the two e2e runs used the same port')
                self.assertNotEqual(files['a'], files['b'], 'the two worktrees share one database file')
