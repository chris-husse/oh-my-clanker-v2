"""Host-side tests of the e2e runner (run.py) and harness/report.py. Tier: t0 (no docker, no network, no model).

Run from the repository root: `python3 -I tests/e2e/test_harness.py`. The runner cases point OMC2E_SCENARIOS_DIR at
a fixture scenario module in a temporary folder, OMC2E_ARTIFACTS at a temporary artifacts root and OMC2E_IMAGE at a
placeholder tag, so no image is resolved and no container starts. Every runner subprocess gets HOME pointed at an
empty temporary folder and OMC2E_SKIP_AUTH_PREFLIGHT=1, so the host's Claude login is never read."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run  # noqa: E402
from harness import report  # noqa: E402

# The fixture scenarios: A1 passes, A2 fails unless the file named by $FIXTURE_PASS_A2 exists, B3 is live and slow
# and passes, C4 raises a non-assertion error
FIXTURE = textwrap.dedent('''
    import os
    import unittest


    class Install(unittest.TestCase):
        TIER = 't0'

        def test_A1_fresh(self):
            """Fresh install writes omc/.

            More text that --list leaves out."""

        def test_A2_flip(self):
            """Flips with a file."""
            self.assertTrue(os.path.exists(os.environ.get('FIXTURE_PASS_A2', '/nonexistent')), 'A2 told to fail')

        def helper_not_a_scenario(self):
            pass


    class Live(unittest.TestCase):
        TIER = 'live'
        SLOW = True

        def test_B3_held(self):
            """A live slow one."""


    class Broken(unittest.TestCase):
        TIER = 't0'

        def test_C4_error(self):
            raise RuntimeError('boom')
''')

# A live-style fixture whose failure message carries what a failing exec's output could: the creds' literal (made
# known the way Container does), a token key, a Bearer header and an API key; its id lands in result.json
LEAK_CANARIES = ('CANARY-LIT-6b2f90', 'CANARY-ACC-1c7e44', 'CANARYBEAR4d5e6f', 'sk-ant-api03-CANARYKEY88')
LEAK = textwrap.dedent('''
    import unittest
    from harness import report


    class Leak(unittest.TestCase):
        TIER = 'live'

        def test_Z9_leak(self):
            """Fails with secrets in its message."""
            report.add_secrets(['CANARY-LIT-6b2f90'])
            raise AssertionError('leak follows: CANARY-LIT-6b2f90 {"accessToken": "CANARY-ACC-1c7e44"} '
                                 'Authorization: Bearer CANARYBEAR4d5e6f key sk-ant-api03-CANARYKEY88')
''')

ACCESS = 'CANARY-ACCESS-5d1e0b'
REFRESH = 'CANARY-REFRESH-a90c33'
EMAIL = 'canary-person@example.invalid'
NAME = 'Canary Person 8f2e'
ORG = 'Canary Org 77ab'
BEARER = 'CANARYBEARER0c4d9a.x_y-z'
LITERAL = 'CANARY-LITERAL-3e6f19'


# Fixture scenarios of the attempts policy: D5 (ATTEMPTS = 3 on the method) fails its first two attempts and passes the
# third, D6 (ATTEMPTS = 3 on the class) always fails, D7 (the class's 3) passes at once; each attempt counts itself in a
# file of $FIXTURE_COUNTS and writes a file through report.scenario_dir, the folder a Container's artifacts take
RETRY = textwrap.dedent('''
    import os
    import unittest
    from harness import report
    from harness.asserts import FormMiss


    def attempt(name):
        path = os.path.join(os.environ['FIXTURE_COUNTS'], name)
        n = (int(open(path).read()) if os.path.exists(path) else 0) + 1
        with open(path, 'w') as f:
            f.write(str(n))
        (report.scenario_dir(name) / 'artifact.txt').write_text(f'attempt {n}\\n')
        return n


    class Retried(unittest.TestCase):
        TIER = 't0'
        ATTEMPTS = 3

        def test_D5_third_time(self):
            """Fails twice, then passes."""
            self.assertGreaterEqual(attempt('D5'), 3, 'D5 not yet')

        test_D5_third_time.ATTEMPTS = 3

        def test_D6_never(self):
            """Always fails."""
            attempt('D6')
            self.fail('D6 always fails')

        def test_D7_first_time(self):
            """Passes at once."""
            attempt('D7')

        def test_D8_behaviour(self):
            """RETRY_ON FormMiss: a behaviour failure (a plain assertion) on the first attempt, never retried."""
            n = attempt('D8')
            self.assertGreaterEqual(n, 2, 'D8 behaviour')

        test_D8_behaviour.RETRY_ON = (FormMiss,)

        def test_D9_form(self):
            """RETRY_ON FormMiss: a form miss on the first attempt, retried, then a pass."""
            if attempt('D9') < 2:
                raise FormMiss('D9 form')

        test_D9_form.RETRY_ON = (FormMiss,)

        def test_D4_limited(self):
            """The account's usage limit: an ERROR, never retried (a retry is refused the same way)."""
            attempt('D4')
            raise report.UsageLimit('the usage limit was reached')
''')


class Fixture:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='omc2e-test-harness-')
        self.scenarios = os.path.join(self.tmp.name, 'scenarios')
        self.artifacts = os.path.join(self.tmp.name, 'artifacts')
        os.mkdir(self.scenarios)
        with open(os.path.join(self.scenarios, 'test_x_fixture.py'), 'w', encoding='utf-8') as f:
            f.write(FIXTURE)
        with open(os.path.join(self.scenarios, 'helper.py'), 'w', encoding='utf-8') as f:
            f.write('raise SystemExit("helper.py is not a scenario module and must not be loaded")\n')
        self.home = os.path.join(self.tmp.name, 'home')
        os.mkdir(self.home)
        self.env = {**os.environ, 'OMC2E_SCENARIOS_DIR': self.scenarios, 'OMC2E_ARTIFACTS': self.artifacts,
                    'OMC2E_IMAGE': 'omc2-e2e:fixture', 'HOME': self.home, 'OMC2E_SKIP_AUTH_PREFLIGHT': '1'}
        self.env.pop('OMC2E_RUN_ID', None)

    def run(self, *args, extra_env=None):
        return subprocess.run([sys.executable, '-I', os.path.join(HERE, 'run.py'), *args], capture_output=True,
                              text=True, env={**self.env, **(extra_env or {})}, timeout=120)

    def summaries(self):
        found = []
        for name in sorted(os.listdir(self.artifacts)):
            path = os.path.join(self.artifacts, name, 'summary.json')
            if os.path.exists(path):
                with open(path, encoding='utf-8') as f:
                    found.append(json.load(f))
        return sorted(found, key=lambda s: s['started'])

    def close(self):
        self.tmp.cleanup()


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()
        self.addCleanup(self.fx.close)

    def test_discover_reads_ids_tiers_and_slow(self):
        found = {s.id: s for s in run.discover(self.fx.scenarios)}
        self.assertEqual(sorted(found), ['A1', 'A2', 'B3', 'C4'])
        self.assertEqual((found['A1'].tier, found['A1'].slow), ('t0', False))
        self.assertEqual((found['B3'].tier, found['B3'].slow), ('live', True))
        self.assertEqual(found['A1'].doc, 'Fresh install writes omc/.')
        self.assertEqual(found['C4'].doc, '')

    def test_list_prints_id_tier_slow_and_first_doc_line(self):
        r = self.fx.run('--list')
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [line.split(None, 3) for line in r.stdout.splitlines() if line.strip()]
        by_id = {row[0]: row for row in rows}
        self.assertEqual(sorted(by_id), ['A1', 'A2', 'B3', 'C4'])
        self.assertEqual(by_id['A1'], ['A1', 't0', '-', 'Fresh install writes omc/.'])
        self.assertEqual(by_id['B3'], ['B3', 'live', 'slow', 'A live slow one.'])
        self.assertNotIn('More text', r.stdout)

    def test_list_honours_the_selection(self):
        r = self.fx.run('--list', '--tag', 'live')
        self.assertEqual([line.split()[0] for line in r.stdout.splitlines() if line.strip()], ['B3'])

    def test_select_by_id_is_case_insensitive(self):
        scenarios = run.discover(self.fx.scenarios)
        self.assertEqual([s.id for s in run.select(scenarios, ['a1', 'B3'])], ['A1', 'B3'])
        self.assertEqual([s.id for s in run.select(scenarios, ['c4', 'C4'])], ['C4'])

    def test_select_by_tag(self):
        scenarios = run.discover(self.fx.scenarios)
        self.assertEqual([s.id for s in run.select(scenarios, tag='t0')], ['A1', 'A2', 'C4'])
        self.assertEqual([s.id for s in run.select(scenarios, tag='live')], ['B3'])
        self.assertEqual([s.id for s in run.select(scenarios, tag='slow')], ['B3'])
        self.assertEqual([s.id for s in run.select(scenarios)], ['A1', 'A2', 'B3', 'C4'])
        self.assertEqual([s.id for s in run.select(scenarios, ['A1', 'B3'], tag='t0')], ['A1'])

    def test_unknown_id_is_refused(self):
        with self.assertRaisesRegex(run.SelectionError, 'Z9'):
            run.select(run.discover(self.fx.scenarios), ['A1', 'Z9'])
        r = self.fx.run('Z9')
        self.assertEqual(r.returncode, 2)
        self.assertIn('Z9', r.stderr)

    def test_duplicate_ids_are_refused(self):
        with open(os.path.join(self.fx.scenarios, 'test_y_dup.py'), 'w', encoding='utf-8') as f:
            f.write('import unittest\nclass D(unittest.TestCase):\n    TIER = "t0"\n'
                    '    def test_A1_again(self):\n        pass\n')
        with self.assertRaisesRegex(run.SelectionError, 'A1'):
            run.discover(self.fx.scenarios)

    def test_bad_tier_is_refused(self):
        with open(os.path.join(self.fx.scenarios, 'test_y_tier.py'), 'w', encoding='utf-8') as f:
            f.write('import unittest\nclass D(unittest.TestCase):\n    TIER = "fast"\n'
                    '    def test_Q1_x(self):\n        pass\n')
        with self.assertRaisesRegex(run.SelectionError, 'Q1.*fast'):
            run.discover(self.fx.scenarios)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()
        self.addCleanup(self.fx.close)

    def test_run_writes_table_summary_and_exit_code(self):
        r = self.fx.run('-n', '2', 'A1', 'A2', 'C4')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        rows = {line.split()[0]: line.split() for line in r.stdout.splitlines() if line[:2] in ('A1', 'A2', 'C4')}
        self.assertEqual(rows['A1'][1], 'PASS')
        self.assertEqual(rows['A2'][1], 'FAIL')
        self.assertEqual(rows['C4'][1], 'ERROR')
        self.assertEqual(rows['A1'][3], '-')  # no transcript, no tokens
        [summary] = self.fx.summaries()
        self.assertEqual(set(summary), {'run_id', 'image', 'testbed_sha', 'started', 'seconds', 'results'})
        self.assertEqual(summary['image'], 'omc2-e2e:fixture')
        results = {x['id']: x for x in summary['results']}
        self.assertEqual(set(results), {'A1', 'A2', 'C4'})
        self.assertEqual(set(results['A1']), {'id', 'tier', 'slow', 'result', 'seconds', 'tokens', 'flaky', 'allowed',
                                              'attempts'})
        self.assertEqual([results[i]['result'] for i in ('A1', 'A2', 'C4')], ['PASS', 'FAIL', 'ERROR'])
        self.assertIsNone(results['A1']['tokens'])
        self.assertFalse(results['A1']['flaky'])
        folder = os.path.join(self.fx.artifacts, summary['run_id'])
        with open(os.path.join(folder, 'A2', 'unittest.log'), encoding='utf-8') as f:
            self.assertIn('A2 told to fail', f.read())
        with open(os.path.join(folder, 'C4', 'result.json'), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['result'], 'ERROR')

    def test_all_pass_exits_zero(self):
        r = self.fx.run('A1', 'B3')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('auth:', r.stderr)
        self.assertEqual(os.listdir(self.fx.home), [])

    def test_auth_preflight_runs_for_live_unless_skipped(self):
        # HOME is the empty fixture folder: prepare() raises AuthMissing before any claude call
        ran = self.fx.run('B3', extra_env={'OMC2E_SKIP_AUTH_PREFLIGHT': ''})
        self.assertIn('auth: no Claude login', ran.stderr)
        self.assertNotIn('auth:', self.fx.run('A1').stderr)  # no live scenario selected
        self.assertNotIn('auth:', self.fx.run('B3').stderr)  # skipped
        self.assertEqual(os.listdir(self.fx.home), [])

    def test_runner_artifacts_are_redacted(self):
        with open(os.path.join(self.fx.scenarios, 'test_z_leak.py'), 'w', encoding='utf-8') as f:
            f.write(LEAK)
        r = self.fx.run('Z9')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        [summary] = self.fx.summaries()
        folder = os.path.join(self.fx.artifacts, summary['run_id'])
        texts = {}
        for dirpath, _, names in os.walk(folder):
            for name in names:
                with open(os.path.join(dirpath, name), encoding='utf-8') as f:
                    texts[os.path.relpath(os.path.join(dirpath, name), folder)] = f.read()
        self.assertIn(os.path.join('Z9', 'unittest.log'), texts)
        self.assertIn(os.path.join('Z9', 'result.json'), texts)
        self.assertIn('[REDACTED]', texts[os.path.join('Z9', 'unittest.log')])
        self.assertIn('leak follows', texts[os.path.join('Z9', 'unittest.log')])
        for path, text in texts.items():
            for canary in LEAK_CANARIES:
                self.assertNotIn(canary, text, path)

    def retry_fixture(self):
        with open(os.path.join(self.fx.scenarios, 'test_y_retry.py'), 'w', encoding='utf-8') as f:
            f.write(RETRY)
        counts = os.path.join(self.fx.tmp.name, 'counts')
        os.mkdir(counts)
        return {'FIXTURE_COUNTS': counts}, counts

    def test_attempts_rerun_a_failure_and_show_each_attempt(self):
        env, counts = self.retry_fixture()
        r = self.fx.run('A1', 'D5', 'D7', extra_env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rows = {line.split()[0]: line for line in r.stdout.splitlines() if line[:2] in ('A1', 'D5', 'D7')}
        self.assertEqual(rows['D5'].split()[1:4], ['PASS', '(3/3)', 'FLAKY'])  # a pass on a later attempt: flaky
        self.assertEqual(rows['D7'].split()[1:3], ['PASS', '(1/3)'])
        self.assertNotIn('FLAKY', rows['D7'])
        self.assertEqual(rows['A1'].split()[1], 'PASS')
        self.assertFalse(rows['A1'].split()[2].startswith('('), rows['A1'])  # ATTEMPTS = 1: a plain result
        self.assertEqual({n: open(os.path.join(counts, n)).read() for n in sorted(os.listdir(counts))},
                         {'D5': '3', 'D7': '1'})
        [summary] = self.fx.summaries()
        results = {x['id']: x for x in summary['results']}
        self.assertEqual([a['result'] for a in results['D5']['attempts']], ['FAIL', 'FAIL', 'PASS'])
        self.assertEqual([a['attempt'] for a in results['D5']['attempts']], [1, 2, 3])
        self.assertEqual((results['D5']['result'], results['D5']['allowed']), ('PASS', 3))
        self.assertEqual((results['D5']['flaky'], results['D7']['flaky'], results['A1']['flaky']), (True, False, False))
        self.assertEqual([a['result'] for a in results['A1']['attempts']], ['PASS'])
        folder = os.path.join(self.fx.artifacts, summary['run_id'], 'D5')
        for k in (1, 2, 3):
            with open(os.path.join(folder, f'attempt-{k}', 'artifact.txt'), encoding='utf-8') as f:
                self.assertEqual(f.read(), f'attempt {k}\n')
            with open(os.path.join(folder, f'attempt-{k}', 'result.json'), encoding='utf-8') as f:
                self.assertEqual(json.load(f)['result'], 'PASS' if k == 3 else 'FAIL')
        with open(os.path.join(folder, 'attempt-1', 'unittest.log'), encoding='utf-8') as f:
            self.assertIn('D5 not yet', f.read())
        self.assertTrue(os.path.exists(os.path.join(self.fx.artifacts, summary['run_id'], 'A1', 'unittest.log')))

    def test_retry_on_retries_only_the_failures_it_names(self):
        env, counts = self.retry_fixture()
        r = self.fx.run('D8', 'D9', extra_env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        rows = {line.split()[0]: line for line in r.stdout.splitlines() if line[:2] in ('D8', 'D9')}
        self.assertEqual(rows['D8'].split()[1:3], ['FAIL', '(0/3)'])
        self.assertEqual(rows['D9'].split()[1:3], ['PASS', '(2/3)'])
        self.assertEqual({n: open(os.path.join(counts, n)).read() for n in ('D8', 'D9')}, {'D8': '1', 'D9': '2'})
        [summary] = self.fx.summaries()
        results = {x['id']: x for x in summary['results']}
        self.assertEqual([(a['result'], a['error_class']) for a in results['D8']['attempts']],
                         [('FAIL', 'AssertionError')])
        self.assertEqual([(a['result'], a['error_class']) for a in results['D9']['attempts']],
                         [('FAIL', 'FormMiss'), ('PASS', None)])

    def test_a_usage_limit_is_an_error_and_not_retried(self):
        env, counts = self.retry_fixture()
        r = self.fx.run('D4', extra_env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(open(os.path.join(counts, 'D4')).read(), '1')
        [summary] = self.fx.summaries()
        [d4] = summary['results']
        self.assertEqual([(a['result'], a['error_class']) for a in d4['attempts']], [('ERROR', 'UsageLimit')])

    def test_all_attempts_failing_is_a_failure(self):
        env, counts = self.retry_fixture()
        r = self.fx.run('D6', extra_env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        row = next(line for line in r.stdout.splitlines() if line.startswith('D6'))
        self.assertEqual(row.split()[1:3], ['FAIL', '(0/3)'])
        self.assertEqual(open(os.path.join(counts, 'D6')).read(), '3')
        [summary] = self.fx.summaries()
        [d6] = summary['results']
        self.assertEqual([a['result'] for a in d6['attempts']], ['FAIL', 'FAIL', 'FAIL'])

    def test_a_pass_after_failed_attempts_still_compares_for_flaky(self):
        env, counts = self.retry_fixture()
        with open(os.path.join(counts, 'D5'), 'w') as f:
            f.write('-10')  # every attempt of this run stays below 3
        first = self.fx.run('D5', extra_env=env)
        self.assertEqual(first.returncode, 1)
        self.assertEqual(next(x for x in first.stdout.splitlines() if x.startswith('D5')).split()[1:3],
                         ['FAIL', '(0/3)'])
        os.remove(os.path.join(counts, 'D5'))
        second = self.fx.run('D5', extra_env=env)  # PASS (3/3) after FAIL (0/3): flaky, and never a plain PASS
        self.assertEqual(second.returncode, 0)
        self.assertEqual(next(x for x in second.stdout.splitlines() if x.startswith('D5')).split()[1:4],
                         ['PASS', '(3/3)', 'FLAKY'])
        os.remove(os.path.join(counts, 'D5'))
        third = self.fx.run('D5', extra_env=env)  # PASS after PASS, but on its third attempt: still flaky
        self.assertIn('FLAKY', third.stdout)

    def test_flaky_marks_a_change_across_the_last_two_runs(self):
        marker = os.path.join(self.fx.tmp.name, 'pass-a2')
        env = {'FIXTURE_PASS_A2': marker}
        first = self.fx.run('A1', 'A2', extra_env=env)
        self.assertNotIn('FLAKY', first.stdout)
        open(marker, 'w').close()
        second = self.fx.run('A1', 'A2', extra_env=env)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        rows = {line.split()[0]: line for line in second.stdout.splitlines() if line[:2] in ('A1', 'A2')}
        self.assertIn('FLAKY', rows['A2'])
        self.assertNotIn('FLAKY', rows['A1'])
        third = self.fx.run('A2', extra_env=env)  # pass after pass: steady
        self.assertNotIn('FLAKY', third.stdout)
        os.remove(marker)
        fourth = self.fx.run('A2', extra_env=env)  # fail after pass: flaky again, still a failure
        self.assertEqual(fourth.returncode, 1)
        self.assertIn('FLAKY', fourth.stdout)
        flags = [{x['id']: x['flaky'] for x in s['results']} for s in self.fx.summaries()]
        self.assertEqual(flags, [{'A1': False, 'A2': False}, {'A1': False, 'A2': True}, {'A2': False},
                                 {'A2': True}])

    def test_attempts_zero_or_bool_is_refused_not_defaulted(self):
        for value in ('0', 'True', 'False', '-1', '2.0'):
            with self.subTest(attempts=value):
                path = os.path.join(self.fx.scenarios, 'test_y_att.py')
                with open(path, 'w', encoding='utf-8') as f:
                    f.write('import unittest\nclass D(unittest.TestCase):\n    TIER = "t0"\n'
                            f'    def test_Q2_x(self):\n        pass\n    test_Q2_x.ATTEMPTS = {value}\n')
                with self.assertRaisesRegex(run.SelectionError, 'Q2.*ATTEMPTS'):
                    run.discover(self.fx.scenarios)
                os.remove(path)

    def test_attempts_on_the_class_is_still_read(self):
        with open(os.path.join(self.fx.scenarios, 'test_y_att.py'), 'w', encoding='utf-8') as f:
            f.write('import unittest\nclass D(unittest.TestCase):\n    TIER = "t0"\n    ATTEMPTS = 2\n'
                    '    def test_Q2_x(self):\n        pass\n')
        self.assertEqual({e.id: e.attempts for e in run.discover(self.fx.scenarios)}['Q2'], 2)


class PreflightNeedTest(unittest.TestCase):
    def entry(self, sid, tier, slow):
        return run.Entry(sid, tier, slow, '', object, 'test_' + sid)

    def test_need_follows_the_longest_live_scenario(self):
        from harness import auth
        plain, slow = self.entry('A1', 'live', False), self.entry('B1', 'live', True)
        self.assertEqual(run.preflight_need([plain]), auth.need_minutes(900))
        self.assertEqual(run.preflight_need([plain, slow]), auth.need_minutes(2400))
        # a t0 scenario takes no token: a slow t0 one does not raise the need
        self.assertEqual(run.preflight_need([plain, self.entry('C1', 't0', True)]), auth.need_minutes(900))

    def test_need_follows_the_limit_constants_of_the_selected_modules(self):
        from harness import auth
        import types
        module = types.ModuleType('omc2e_scenarios_fake')
        module.FLOW_TIMEOUT, module.HOLD_TIMEOUT, module.TIMEOUT_NOTE = 5400, 75, 99999
        sys.modules['omc2e_scenarios_fake'] = module
        self.addCleanup(sys.modules.pop, 'omc2e_scenarios_fake')
        cls = type('K', (), {'__module__': 'omc2e_scenarios_fake'})
        entry = run.Entry('E1', 'live', False, '', cls, 'test_E1_x')
        self.assertEqual(run.preflight_need([entry]), auth.need_minutes(5400))
        self.assertEqual(run.preflight_need([self.entry('A1', 'live', False)]), auth.need_minutes(900))


class ScenarioLimitsTest(unittest.TestCase):
    """`preflight_need` reads the `*_TIMEOUT` constants of the scenario modules: every container limit a scenario
    passes must be one of them (a bare name), never an expression or a literal that it could not see."""

    def test_every_container_limit_is_a_named_timeout_constant(self):
        import ast
        folder = run.scenarios_dir()
        bad = []
        for name in sorted(os.listdir(folder)):
            if not (name.startswith('test_') and name.endswith('.py')):
                continue
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                tree = ast.parse(f.read())
            constants = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets
                         if isinstance(t, ast.Name) and t.id.endswith('_TIMEOUT')}
            constants |= {a.asname or a.name for n in tree.body if isinstance(n, ast.ImportFrom)
                          for a in n.names if (a.asname or a.name).endswith('_TIMEOUT')}
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and (getattr(node.func, 'attr', None) == 'container'
                                                        or getattr(node.func, 'id', None) == 'Container')):
                    continue
                for kw in node.keywords:
                    if kw.arg == 'timeout' and not (isinstance(kw.value, ast.Name) and kw.value.id in constants):
                        bad.append(f'{name}:{node.lineno} timeout={ast.unparse(kw.value)}')
        self.assertEqual(bad, [], 'a container limit must be a module-level *_TIMEOUT constant (run.preflight_need)')

    def test_the_check_catches_an_inline_limit(self):
        import ast
        tree = ast.parse('X_TIMEOUT = 5\nself.container("m", timeout=X_TIMEOUT + 1)')
        [call] = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        self.assertNotIsInstance(call.keywords[0].value, ast.Name)


class ShownTest(unittest.TestCase):
    def test_skip_shows_no_attempt_count(self):
        skipped = {'result': 'SKIP', 'allowed': 3, 'attempts': [{'attempt': 1, 'result': 'SKIP'}]}
        self.assertEqual(report.shown(skipped), 'SKIP')

    def test_pass_and_fail_keep_their_counts(self):
        self.assertEqual(report.shown({'result': 'PASS', 'allowed': 3, 'attempts': [
            {'attempt': 1, 'result': 'FAIL'}, {'attempt': 2, 'result': 'PASS'}]}), 'PASS (2/3)')
        self.assertEqual(report.shown({'result': 'FAIL', 'allowed': 2, 'attempts': [
            {'attempt': 1, 'result': 'FAIL'}, {'attempt': 2, 'result': 'FAIL'}]}), 'FAIL (0/2)')


class TimeoutFilesTest(unittest.TestCase):
    def test_only_the_containers_own_status_files_count(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'second').mkdir()
            (folder / 'project-cache' / 'x').mkdir(parents=True)
            (folder / 'second' / 'project-cache').mkdir()
            (folder / 'status.txt').write_text('OK\n')
            (folder / 'second' / 'status.txt').write_text('TIMEOUT\n')
            (folder / 'project-cache' / 'x' / 'status.txt').write_text('TIMEOUT\n')
            (folder / 'project-cache' / 'status.txt').write_text('TIMEOUT\n')
            (folder / 'second' / 'project-cache' / 'status.txt').write_text('TIMEOUT\n')
            found = sorted(str(p.relative_to(folder)) for p in run.timeout_files(folder))
            self.assertEqual(found, ['second/status.txt', 'status.txt'])


class UncommittedTest(unittest.TestCase):
    def test_a_dirty_path_outside_the_suite_is_named_and_the_suite_itself_is_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args):
                subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=tmp, check=True,
                               capture_output=True)
            git('init', '-q')
            for rel in ('omc/a.txt', 'install/i.py', 'tests/e2e/t.py'):
                os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
                Path(tmp, rel).write_text('one\n')
            git('add', '-A')
            git('commit', '-qm', 'x')
            self.assertEqual(run.uncommitted(tmp), [])
            Path(tmp, 'tests/e2e/t.py').write_text('two\n')
            Path(tmp, 'tests/e2e/new.py').write_text('new\n')
            self.assertEqual(run.uncommitted(tmp), [])
            Path(tmp, 'install/i.py').write_text('two\n')
            Path(tmp, 'hooks.json').write_text('{}\n')
            self.assertEqual(sorted(l.split()[-1] for l in run.uncommitted(tmp)), ['hooks.json', 'install/i.py'])


class CleanupErrorTest(unittest.TestCase):
    def test_the_cleanup_error_is_redacted(self):
        from harness import container
        report.add_secrets(['CANARY-CLEANUP-91c4'])
        with tempfile.TemporaryDirectory() as tmp:
            c = container.Container.__new__(container.Container)
            c.artifacts, c.name = Path(tmp), 'omc2e-x'
            c._collect = lambda: None

            def refuse():
                raise RuntimeError('docker said CANARY-CLEANUP-91c4')
            c._remove = refuse
            c._cleanup()
            text = (Path(tmp) / 'cleanup-error.txt').read_text(encoding='utf-8')
        self.assertIn('RuntimeError', text)
        self.assertNotIn('CANARY-CLEANUP-91c4', text)


class IdleCommandTest(unittest.TestCase):
    def test_a_container_ends_itself_after_its_limit_and_setup_still_finds_it(self):
        from harness import container
        cmd = container.idle_command(3600)
        self.assertEqual(cmd, ['sleep', str(3600 + container.IDLE_MARGIN)])
        ready = next(l for l in container.SETUP.splitlines() if l.startswith('ready()'))
        sleeper = subprocess.Popen(cmd[:1] + ['1234'])  # three digits or more: what `ready` looks for
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait()))
        r = subprocess.run(['bash', '-c', ready + '\nready'], capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('infinity', container.SETUP.split('ready()')[1].splitlines()[0])


class FlakyTest(unittest.TestCase):
    def test_flaky_compares_pass_against_non_pass(self):
        self.assertFalse(report.is_flaky(None, 'PASS'))
        self.assertFalse(report.is_flaky('PASS', 'PASS'))
        self.assertFalse(report.is_flaky('FAIL', 'TIMEOUT'))
        self.assertTrue(report.is_flaky('FAIL', 'PASS'))
        self.assertTrue(report.is_flaky('PASS', 'TIMEOUT'))

    def test_a_pass_on_a_later_attempt_is_flaky_within_one_run(self):
        late = {'result': 'PASS', 'allowed': 3, 'attempts': [{'attempt': 1, 'result': 'FAIL'},
                                                             {'attempt': 2, 'result': 'FAIL'},
                                                             {'attempt': 3, 'result': 'PASS'}]}
        self.assertTrue(report.passed_late(late))
        self.assertEqual(report.shown({**late, 'flaky': True}), 'PASS (3/3) FLAKY')
        for r in ({'result': 'PASS', 'allowed': 3, 'attempts': [{'attempt': 1, 'result': 'PASS'}]},
                  {'result': 'PASS', 'allowed': 1}, {'result': 'FAIL', 'allowed': 2, 'attempts': [
                      {'attempt': 1, 'result': 'FAIL'}, {'attempt': 2, 'result': 'FAIL'}]},
                  {'result': 'SKIP', 'allowed': 2, 'attempts': [{'attempt': 1, 'result': 'SKIP'}]}):
            self.assertFalse(report.passed_late(r), r)

    def test_previous_results_take_the_latest_earlier_run_per_id(self):
        with tempfile.TemporaryDirectory() as root:
            report.write_summary(root, 'r1', [{'id': 'A1', 'result': 'FAIL'}, {'id': 'B1', 'result': 'PASS'}],
                                 image='i', testbed_sha='s', started=1.0, seconds=1)
            report.write_summary(root, 'r2', [{'id': 'A1', 'result': 'PASS'}], image='i', testbed_sha='s',
                                 started=2.0, seconds=1)
            os.makedirs(os.path.join(root, 'r3'))  # a run that died before its summary
            self.assertEqual(report.previous_results(root, 'r9'), {'A1': 'PASS', 'B1': 'PASS'})
            self.assertEqual(report.previous_results(root, 'r2'), {'A1': 'FAIL', 'B1': 'PASS'})


class RedactTest(unittest.TestCase):
    def test_redacts_keys_tokens_and_identity(self):
        lines = [
            json.dumps({'claudeAiOauth': {'accessToken': ACCESS, 'refreshToken': REFRESH, 'expiresAt': 1}}),
            json.dumps({'oauthAccount': {'emailAddress': EMAIL, 'displayName': NAME, 'organizationName': ORG}}),
            json.dumps({'content': json.dumps({'accessToken': ACCESS, 'emailAddress': EMAIL})}),  # escaped JSON
            f'ANTHROPIC_API_KEY=sk-ant-api03-{ACCESS}',
            f'key sk-{REFRESH}xyz in prose',
            f'Authorization: Bearer {BEARER}',
            f'accessToken: {ACCESS}',
            f'refreshToken={REFRESH}',
            f'plain {LITERAL} literal',
        ]
        out = report.redact('\n'.join(lines), secrets=[LITERAL])
        for canary in (ACCESS, REFRESH, EMAIL, NAME, ORG, BEARER, LITERAL, 'api03'):
            self.assertNotIn(canary, out)
        self.assertEqual(len(out.splitlines()), len(lines))
        self.assertIn('"expiresAt": 1', out)
        self.assertIn('[REDACTED]', out)
        json.loads(out.splitlines()[0])  # still JSON
        json.loads(json.loads(out.splitlines()[2])['content'])

    def test_leaves_ordinary_text_alone(self):
        text = 'task-8-brief.md desk-lamp "name": "omc2" sk-1 the token count is 12 bearer of news'
        self.assertEqual(report.redact(text), text)


class TokensTest(unittest.TestCase):
    def test_sums_assistant_usage_once_per_message(self):
        with tempfile.TemporaryDirectory() as root:
            sub = os.path.join(root, 'claude-projects', '-work-project', 's1', 'subagents')
            os.makedirs(sub)
            usage = {'input_tokens': 10, 'output_tokens': 5, 'cache_read_input_tokens': 1000}
            main = [{'type': 'user', 'message': {'role': 'user', 'content': 'hi'}},
                    {'type': 'assistant', 'message': {'id': 'm1', 'usage': usage}},
                    {'type': 'assistant', 'message': {'id': 'm1', 'usage': usage}},  # same message, second block
                    {'type': 'assistant', 'message': {'id': 'm2', 'usage': {'input_tokens': 1, 'output_tokens': 2}}}]
            with open(os.path.join(root, 'claude-projects', '-work-project', 's1.jsonl'), 'w') as f:
                f.write('\n'.join(json.dumps(x) for x in main) + '\nnot json\n')
            with open(os.path.join(sub, 'agent-1.jsonl'), 'w') as f:
                f.write(json.dumps({'type': 'assistant', 'message': {'id': 'm3', 'usage': usage}}) + '\n')
            self.assertEqual(report.tokens(root), 15 + 3 + 15)

    def test_none_without_transcripts(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(report.tokens(root))
            self.assertIsNone(report.tokens(os.path.join(root, 'missing')))


class ScenarioIdTest(unittest.TestCase):
    def test_id_of_method(self):
        self.assertEqual(run.scenario_id('test_A1_fresh_install'), 'A1')
        self.assertEqual(run.scenario_id('test_e11_x'), 'E11')
        self.assertIsNone(run.scenario_id('test_helper'))
        self.assertIsNone(run.scenario_id('helper_A1_x'))

    def test_a_method_of_a_scenario_has_a_letter_after_its_number(self):
        # E9 has two methods, E9a and E9b: the letter is part of the id, upper-cased as the rest
        self.assertEqual(run.scenario_id('test_E9a_start_limit'), 'E9A')
        self.assertEqual(run.scenario_id('test_e9b_hold_ended'), 'E9B')
        self.assertIsNone(run.scenario_id('test_E9ab_x'))
        self.assertEqual(sorted(['E10', 'E9B', 'E9', 'E9A', 'E8', 'F1'], key=run.sort_key),
                         ['E8', 'E9', 'E9A', 'E9B', 'E10', 'F1'])


if __name__ == '__main__':
    unittest.main()
