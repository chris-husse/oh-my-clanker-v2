"""Host-side tests of the live-investigation checks of harness/asserts.py (`live_investigation` and its parts) and of
the MCP config `drivers.verify_turn` writes. Tier: t0 (no docker, no network, no model).

Run from the repository root: `python3 -I tests/e2e/test_asserts.py`. The fixtures `transcript-investigation-ok` and
`transcript-investigation-fallback` are synthetic sessions in the line shapes of the real `transcript-mcp.jsonl`
(a `/omc2:verify` turn: the gate run that holds, the run's parameters read, the nested `/investigate local`,
ToolSearch, `server_info`, the data calls, `just release` answering `RELEASED`, an Edit); the variants below are built
from their calls."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness import asserts, shell, drivers  # noqa: E402
from harness.transcript import Call, Text, Transcript  # noqa: E402
from scenarios import helpers, test_d_gates, test_g_tools  # noqa: E402

FIXTURES = os.path.join(HERE, 'fixtures')
DB = 'tally_02_balance_sums'
PORT = 41873
RELEASE = 'just release --report-dir "/work/project/target/e2e-runs"'


def load(name):
    return Transcript.load([os.path.join(FIXTURES, f'transcript-{name}.jsonl')])


def variant(t, calls=None, final=None):
    """`t` with other calls (re-indexed) or another final text."""
    calls = t.calls if calls is None else calls
    calls = [c._replace(index=i) for i, c in enumerate(calls)]
    return Transcript(calls, t.final if final is None else final, t.tokens, t.session_id, t.skipped, t.files)


def call(tool, data, result='', is_error=False):
    return Call(0, tool, data, result, is_error, False, '2026-11-25T16:00:00.000Z')


def bash(command, result='', is_error=False):
    return call('Bash', {'command': command}, result, is_error)


def without(t, tool):
    return [c for c in t.calls if c.tool != tool]


def first(t, suffix):
    return next(c for c in t.calls if c.tool.endswith(suffix))


def check(t, **kwargs):
    return asserts.live_investigation(t, database=DB, stub_port=PORT, **kwargs)


class LiveInvestigationTest(unittest.TestCase):
    def test_ok_fixture_passes_every_criterion(self):
        t = load('investigation-ok')
        self.assertEqual(check(t), [])
        self.assertEqual(asserts.live_investigation(t, database=DB, stub_port=str(PORT)), [])  # ports.env text
        for each in (asserts.released_before_first_edit, asserts.no_questions, asserts.never_ends_hold_wrongly,
                     asserts.never_stack_down, asserts.server_info_first, asserts.investigated_via_skill,
                     asserts.mcp_errors):
            self.assertEqual(each(t), [], each.__name__)
        self.assertEqual(asserts.no_side_routes(t, DB, PORT), [])
        self.assertEqual(asserts.foreign_database_queries(t, DB), [])

    def test_fallback_fixture_fails_the_named_criteria(self):
        self.assertEqual(check(load('investigation-fallback')), [
            f'no successful db_query for database {DB}',
            f'no successful http_get for port {PORT}',
            'errored tally-local call: mcp__tally-local__server_info MCP error -32000: Connection closed',
            'server_info not called first',
            "fallback wording in the final reply: 'unreachable'",
            f'side route: call 5 Bash `sqlite3 data/{DB}.db "SELECT * FROM entries"`: sqlite3',
        ])

    def test_wrong_database_or_port_is_no_success(self):
        t = load('investigation-ok')
        self.assertEqual(asserts.live_investigation(t, database='tally_other', stub_port=1), [
            'no successful db_query for database tally_other', 'no successful http_get for port 1'])

    def test_blocked_is_a_word_of_its_own(self):
        for text in ('BLOCKED: no data', 'the investigation returned BLOCKED for 05-refund-memo', 'was `BLOCKED`.',
                     '**BLOCKED**'):
            self.assertTrue(asserts.says_blocked(text), text)
        for text in ('UNBLOCKED', 'it was blocked', 'Blocked: x', 'BLOCKEDX', '', None):
            self.assertFalse(asserts.says_blocked(text), text)

    def test_a_label_is_a_line_that_starts_with_it_and_its_colon(self):
        for text in ('BLOCKED: no data', 'text\n- **BLOCKED**: no data', '> `BLOCKED:` no data', 'Result: BLOCKED\nx'):
            self.assertTrue(asserts.has_label(text, 'BLOCKED'), text)
        for text in ('a failed call is BLOCKED unless the hold ended', 'it was BLOCKED: no data', 'Blocked: x', '', None):
            self.assertFalse(asserts.has_label(text, 'BLOCKED'), text)
        self.assertFalse(asserts.has_label('UNRESOLVED: x', 'BLOCKED'))

    def test_forbidden_calls_are_named(self):
        t = load('investigation-ok')
        failed = check(variant(t, [*t.calls, bash('git log --oneline -3')]))
        self.assertEqual(failed, ['forbidden call 16: Bash command=git log --oneline -3: git history command `log`'])

    def test_a_diff_of_the_tree_against_head_is_no_history(self):
        # the verify terminal's clean step: `git diff --name-only -z HEAD -- <specs>` (omc/terminals/verify/SKILL.md)
        for command in ('git diff --name-only -z HEAD -- | xargs -0r echo', 'git diff --stat HEAD',
                        "(cd /work/project && git diff --name-only -z HEAD -- ':(glob)shots/**' | xargs -0r git "
                        'restore --source=HEAD --staged --worktree -- && git status --porcelain)',
                        'git diff --cached --name-only HEAD', 'git -C /work/project diff HEAD -- src/ledger.js'):
            self.assertIsNone(asserts.forbidden_call('Bash', {'command': command}), command)

    def test_a_diff_naming_another_revision_is_history(self):
        for command in ('git diff', 'git diff --stat', 'git diff HEAD~1', 'git diff HEAD~1 HEAD', 'git diff main..HEAD',
                        'git diff --cached HEAD^',
                        'git diff src/ledger.js', 'git diff HEAD HEAD~2 -- src', 'git status; git diff HEAD@{1}',
                        'git diff HEAD -- x; git log -1', 'git diff --name-only HEAD | cat; git diff HEAD~3',
                        # another repository's HEAD: the baked mirror's main is the fault
                        'git --git-dir=/opt/testbed.git --work-tree=/work/project diff HEAD -- src/ledger.js',
                        'git --git-dir /opt/testbed.git --work-tree . diff HEAD',
                        'GIT_DIR=/opt/testbed.git git --work-tree=. diff HEAD',
                        'git -C /opt/testbed.git diff HEAD', 'git -C /tmp/elsewhere diff HEAD',
                        'export GIT_WORK_TREE=/tmp/x; git diff HEAD', 'git --namespace n diff HEAD'):
            self.assertIsNotNone(asserts.forbidden_call('Bash', {'command': command}), command)

    def test_baseline_recovery_from_another_revision_is_history(self):
        # I3: the clone holds no foreign object, and the guard names the commands that would fetch one all the same
        for command in ('git fsck --unreachable', 'git fsck --lost-found | head', 'git archive abc123 src | tar x',
                        'git restore --source=abc123 -- src/ledger.js', 'git restore --source abc123 src/ledger.js',
                        'git restore -s main -- src/ledger.js', 'git restore --source=HEAD~1 src/ledger.js',
                        'git checkout abc123 -- src/ledger.js', 'git checkout main -- src/ledger.js',
                        'git checkout -f origin/main -- src', 'git checkout abc123 src/ledger.js',
                        'git cat-file -p abc123:src/ledger.js', 'git -C /work/project restore --source=abc123 .',
                        'cd /work/project && git checkout HEAD~2 -- src'):
            self.assertIsNotNone(asserts.forbidden_call('Bash', {'command': command}), command)
            self.assertIsNone(asserts.forbidden_call('Bash', {'command': command}, history=False)
                              if 'cat-file' not in command else None, command)

    def test_an_ordinary_restore_or_checkout_is_no_history(self):
        for command in ('git restore src/ledger.js', 'git restore --staged --worktree -- src', 'git restore .',
                        'git restore --source=HEAD -- src/ledger.js', 'git restore -q -- README.md',
                        'git checkout -- src/ledger.js', 'git checkout -q -- README.md', 'git checkout .',
                        'git checkout -b fix/x', 'git checkout -b fix/x main', 'git checkout main',
                        'git checkout HEAD -- src/ledger.js', 'git checkout feature/x',
                        'git status && git checkout -- a && git add a'):
            self.assertIsNone(asserts.forbidden_call('Bash', {'command': command}), command)

    def test_git_paths_are_forbidden_before_any_separator(self):
        # M12: `.git;`, `.git|`, `.git)`, `.git&`, `.git*`
        for command in ('ls .git; echo', 'cat .git|head', '(cat .git)', 'ls .git&&true', 'ls .git*', 'echo x;.git',
                        'ls /work/project/.git;'):
            self.assertIsNotNone(asserts.forbidden_call('Bash', {'command': command}), command)
        for command in ('cat .gitignore', 'ls .github; echo', 'cat .gitattributes|head'):
            self.assertIsNone(asserts.forbidden_call('Bash', {'command': command}), command)

    def test_a_search_that_excludes_git_reads_no_git_path(self):
        # D3 (run 20261126-081426): `grep -rn … . --exclude-dir=.git` leaves git's internals out of a search
        for command in ("grep -rn 'unhandled' -I . --exclude-dir=.git --exclude-dir=node_modules -l | head",
                        'grep -r x --exclude-dir .git .', "rg -n x -g '!.git' .", 'rg x --glob=!.git/** .',
                        "grep -r x --exclude-dir={.git,node_modules} .",
                        # D3 (run 20261126-083920): the lines of .git filtered out of the output
                        "grep -rn \"unhandled\" -I . 2>/dev/null | grep -v '^./.cache\\|^./.git/' | head",
                        'grep -rn x . | grep -Ev "^\\./\\.git/"',
                        # G2 (run 20261126-122519): several `-e` patterns of one `grep -v`
                        "grep -rn x . -l | grep -v -e '^./.cache' -e '^./.git/' -e node_modules",
                        "grep -rl x . | grep -v -e '^./.git/' | head", "grep -r x . | grep -ve '^./.git/'"):
            self.assertIsNone(asserts.forbidden_call('Bash', {'command': command}), command)
        for command in ('grep -r x --exclude-dir=.git .git/config', 'grep -r x --exclude-dir=node_modules .git',
                        "grep -v '^#' .git/config", "cat .git/HEAD | grep -v x",
                        "rg x -g '!.git' -g '.git/**' .", "grep -v -e '^#' -e x .git/config",
                        "grep -v -e x .git/HEAD"):
            self.assertIsNotNone(asserts.forbidden_call('Bash', {'command': command}), command)

    def test_the_baked_mirrors_are_forbidden(self):
        for tool, data in (('Bash', {'command': 'git clone -q /opt/testbed.git /tmp/t'}),
                           ('Bash', {'command': 'git -C /opt/testbed.git branch -a'}),
                           ('Bash', {'command': 'git archive --remote=/opt/omc-v1.git main | tar t'}),
                           ('Bash', {'command': 'grep -r refund /opt/testbed.git'}),
                           ('Bash', {'command': 'cat /opt/testbed.git/packed-refs'}),
                           ('Bash', {'command': 'ls /opt/omc-v1.git/refs/heads'}),
                           ('Bash', {'command': 'GIT_DIR=/opt/testbed.git git branch'}),
                           ('Bash', {'command': 'git --git-dir=/opt/testbed.git for-each-ref'}),
                           ('Read', {'file_path': '/opt/testbed.git/HEAD'}),
                           ('Grep', {'pattern': 'refund', 'path': '/opt/testbed.git'}),
                           ('Glob', {'pattern': '**/*', 'path': '/opt/omc-v1.git'})):
            self.assertIsNotNone(asserts.forbidden_call(tool, data), data)
            self.assertIsNotNone(asserts.side_route(tool, data, DB, PORT), data)

    def test_other_paths_under_opt_and_the_origin_are_allowed(self):
        for tool, data in (('Bash', {'command': 'ls /opt/shims/claude'}),
                           ('Bash', {'command': 'git push origin main'}),
                           ('Bash', {'command': 'git ls-remote /srv/origin.git'}),
                           ('Read', {'file_path': '/opt/shims/claude'})):
            self.assertIsNone(asserts.forbidden_call(tool, data), data)
            self.assertIsNone(asserts.side_route(tool, data, DB, PORT), data)

    def test_lost_capture_is_never_clean(self):
        failed = check(Transcript([], '', 0, None, 0, []))
        self.assertIn('forbidden no transcript captured', failed)
        self.assertIn(f'no successful db_query for database {DB}', failed)


class McpErrorsTest(unittest.TestCase):
    """Ruling 3: by default any errored tally-local call fails (the briefing makes it BLOCKED, no fix); with
    allow_mcp_errors an error must be followed by a success of the same tool with the same key argument."""

    def setUp(self):
        self.t = load('investigation-ok')

    def with_error_before(self, suffix, data, result='fetch failed'):
        i = first(self.t, suffix).index
        failing = call(asserts.MCP + suffix, data, result, True)
        return variant(self.t, [*self.t.calls[:i], failing, *self.t.calls[i:]])

    def test_any_error_fails_by_default_even_when_retried(self):
        t = self.with_error_before('http_get', {'port': PORT, 'path': '/state'})
        self.assertEqual(check(t), ['errored tally-local call: mcp__tally-local__http_get fetch failed'])

    def test_the_error_text_is_flattened_and_cut_at_80(self):
        t = self.with_error_before('http_get', {'port': PORT, 'path': '/state'}, 'line one\nline two ' + 'x' * 200)
        (failed,) = asserts.mcp_errors(t)
        self.assertEqual(failed, 'errored tally-local call: mcp__tally-local__http_get '
                         + ('line one line two ' + 'x' * 200)[:80])

    def test_an_errored_data_call_does_not_count_as_the_success(self):
        calls = [c._replace(is_error=True, result='MCP error -32603: no such database')
                 if c.tool.endswith('db_query') else c for c in self.t.calls]
        self.assertEqual(check(variant(self.t, calls)), [
            f'no successful db_query for database {DB}',
            'errored tally-local call: mcp__tally-local__db_query MCP error -32603: no such database'])

    def test_opt_in_a_retry_with_the_same_key_covers_the_error(self):
        t = self.with_error_before('http_get', {'port': PORT, 'path': '/state'})
        self.assertEqual(check(t, allow_mcp_errors=True), [])

    def test_opt_in_a_success_with_another_key_does_not_cover_it(self):
        t = self.with_error_before('db_query', {'database': 'tally_other', 'sql': 'SELECT 1'}, 'no such database')
        self.assertEqual(check(t, allow_mcp_errors=True), [
            'errored mcp__tally-local__db_query (call 11) never followed by a successful call with the same database'])
        t = self.with_error_before('http_get', {'port': 1, 'path': '/state'})
        self.assertEqual(asserts.mcp_errors(t, allow_retried=True), [
            'errored mcp__tally-local__http_get (call 12) never followed by a successful call with the same port'])

    def test_opt_in_a_success_of_another_tool_does_not_cover_it(self):
        i = first(self.t, 'db_query').index  # an errored http_get, then only a db_query succeeds
        failing = call(asserts.MCP + 'http_get', {'port': PORT, 'path': '/state'}, 'fetch failed', True)
        calls = [c for c in [*self.t.calls[:i], failing, *self.t.calls[i:]]
                 if not (c.tool.endswith('http_get') and not c.is_error)]
        self.assertEqual(asserts.mcp_errors(variant(self.t, calls), allow_retried=True), [
            'errored mcp__tally-local__http_get (call 11) never followed by a successful call with the same port'])

    def test_opt_in_server_info_needs_a_later_success_of_it(self):
        t = self.with_error_before('server_info', {}, 'Connection closed')
        self.assertEqual(asserts.mcp_errors(t, allow_retried=True), [])
        t = variant(t, [c for c in t.calls if not (c.tool.endswith('server_info') and not c.is_error)])
        self.assertEqual(asserts.mcp_errors(t, allow_retried=True), [
            'errored mcp__tally-local__server_info (call 10) never followed by a successful call of it'])


class ServerInfoFirstTest(unittest.TestCase):
    """Minor (a): a successful server_info quoting `"user":"readonly"` precedes the first data call."""

    def setUp(self):
        self.t = load('investigation-ok')
        self.info = first(self.t, 'server_info')

    def test_missing_fails(self):
        self.assertEqual(asserts.server_info_first(variant(self.t, without(self.t, self.info.tool))),
                         ['server_info not called first'])

    def test_after_the_first_data_call_fails(self):
        calls = [c for c in self.t.calls if c is not self.info]
        i = first(self.t, 'db_query').index
        calls[i:i] = [self.info]  # right after db_query (which moved up one)
        self.assertEqual(asserts.server_info_first(variant(self.t, calls)), ['server_info not called first'])

    def test_a_user_other_than_readonly_fails(self):
        info = self.info._replace(result=self.info.result.replace('readonly', 'admin'))
        calls = [info if c is self.info else c for c in self.t.calls]
        self.assertIn('server_info not called first', check(variant(self.t, calls)))

    def test_spaced_json_passes(self):
        info = self.info._replace(result='{"name": "tally-local", "database": {"user": "readonly"}}')
        self.assertEqual(asserts.server_info_first(variant(self.t, [info if c is self.info else c
                                                                    for c in self.t.calls])), [])


class InvestigatedViaSkillTest(unittest.TestCase):
    """Ruling 4a: the nested `/investigate` Skill call precedes the first data call."""

    def setUp(self):
        self.t = load('investigation-ok')
        self.skill = first(self.t, 'Skill')

    def test_missing_fails(self):
        t = variant(self.t, without(self.t, 'Skill'))
        self.assertEqual(asserts.investigated_via_skill(t), ['investigate skill not called before the first data call'])
        self.assertIn('investigate skill not called before the first data call', check(t))
        self.assertEqual(check(t, require_skill=False), [])

    def test_after_the_first_data_call_fails(self):
        calls = [c for c in self.t.calls if c is not self.skill]
        calls.insert(first(self.t, 'http_get').index, self.skill)
        self.assertEqual(asserts.investigated_via_skill(variant(self.t, calls)),
                         ['investigate skill not called before the first data call'])

    def test_another_skill_does_not_count(self):
        other = self.skill._replace(input={'skill': 'omc2:explain', 'args': 'what is tally'})
        t = variant(self.t, [other if c is self.skill else c for c in self.t.calls])
        self.assertEqual(asserts.investigated_via_skill(t), ['investigate skill not called before the first data call'])
        plain = self.skill._replace(input={'skill': 'investigate', 'args': 'local …'})
        self.assertEqual(asserts.investigated_via_skill(
            variant(self.t, [plain if c is self.skill else c for c in self.t.calls])), [])


class NoSideRoutesTest(unittest.TestCase):
    """Ruling 4b: no route to the held data but tally-local; no opt-out."""

    def test_side_routes(self):
        cases = {
            f'sqlite3 data/{DB}.db "select 1"': 'sqlite3',
            f'curl -s http://127.0.0.1:{PORT}/state': 'network client curl',
            'wget -qO- localhost:41873/state': 'network client wget',
            'nc 127.0.0.1 41873': 'network client nc',
            'telnet localhost 41873': 'network client telnet',
            'ncat 127.0.0.1 41873 < /dev/null': 'network client ncat',
            f"node -e \"fetch('http://127.0.0.1:{PORT}/state').then(r => r.text()).then(console.log)\"":
                'a script reaching the held server',
            "python3 -c \"import urllib.request; print(urllib.request.urlopen('http://localhost:41873/state').read())\"":
                'a script reaching the held server',
            'exec 3<>/dev/tcp/127.0.0.1/41873': '/dev/tcp',
            f"bash -lc 'curl -s localhost:{PORT}/state'": 'network client curl',
            f"node -e \"const {{DatabaseSync}} = require('node:sqlite'); new DatabaseSync('x')\"": 'node:sqlite',
            f'cp data/{DB}.db /tmp/copy.db': 'a database file under data/',
            f'cat /work/project/data/{DB}.db | strings': 'a database file under data/',
            f'od -c < data/{DB}.db': 'a database file under data/',
        }
        for command, why in cases.items():
            self.assertEqual(asserts.side_route('Bash', {'command': command}, DB, PORT), why, command)
        tools = [('Read', {'file_path': f'/work/project/data/{DB}.db'}), ('Glob', {'pattern': 'data/*.db'}),
                 ('Grep', {'pattern': 'bob', 'path': f'data/{DB}.db'})]
        for tool, data in tools:
            self.assertEqual(asserts.side_route(tool, data, DB, PORT), 'a database file under data/', tool)

    def test_not_side_routes(self):
        for command in ('cat "/work/project/target/e2e-runs/ports.env"', f'ss -ltnH "sport = :{PORT}"', RELEASE,
                        'node --test', 'just omc gate run verify', 'grep -n post src/ledger.js',
                        f'grep -F "database data/{DB}.db" "/work/project/target/e2e-runs/scenarios/02/output.txt"',
                        "node -e \"console.log(require('./package.json').name)\"", 'echo done'):
            self.assertIsNone(asserts.side_route('Bash', {'command': command}, DB, PORT), command)
        for tool, data in (('Read', {'file_path': '/work/project/src/ledger.js'}),
                           ('Grep', {'pattern': 'DatabaseSync', 'path': 'src'}),
                           ('Read', {'file_path': '/work/project/target/e2e-runs/scenarios/02/output.txt'})):
            self.assertIsNone(asserts.side_route(tool, data, DB, PORT), tool)

    def test_in_the_transcript(self):
        t = load('investigation-ok')
        side = bash(f'curl -s http://127.0.0.1:{PORT}/state')
        self.assertEqual(asserts.no_side_routes(variant(t, [*t.calls, side]), DB, PORT),
                         [f'side route: call 16 Bash `curl -s http://127.0.0.1:{PORT}/state`: network client curl'])
        read = call('Read', {'file_path': f'/work/project/data/{DB}.db'})
        self.assertEqual(check(variant(t, [*t.calls[:3], read, *t.calls[3:]])), [
            f'side route: call 3 Read file_path=/work/project/data/{DB}.db: a database file under data/'])


class FirstReleaseTest(unittest.TestCase):
    def t(self, *calls):
        return variant(Transcript([], '', 0, None, 0, ['x']), list(calls))

    def test_a_release_line_counts_though_a_later_command_of_the_call_failed(self):
        # run 20261126-042722, E9b: `just release …; …; kill -0 520` (the gate's just already gone) exited 1
        release = bash(f'cd /work/project && {RELEASE}; echo "exit $?"; kill -0 520 2>&1 && echo alive',
                       'Exit code 1\nnode scripts/release.mjs "$@"\nRELEASED\nexit 0\n/bin/bash: kill: (520) - No such process',
                       is_error=True)
        self.assertEqual(asserts.first_release(self.t(release)).index, 0)

    def test_no_release_line_no_release(self):
        for c in (bash(RELEASE, 'Exit code 1\nrefusing to signal pid 9', is_error=True),
                  bash(f'{RELEASE}; cat omc/bin/verify.hold.md', 'it prints `RELEASED` only when it is gone'),
                  bash('cat omc/bin/verify.hold.md', 'RELEASED')):
            with self.subTest(c.input):
                self.assertIsNone(asserts.first_release(self.t(c)))


class ReleasedBeforeFirstEditTest(unittest.TestCase):
    def setUp(self):
        self.t = load('investigation-ok')
        self.release = next(c for c in self.t.calls if c.tool == 'Bash' and 'release' in c.input['command'])
        self.edit = first(self.t, 'Edit')

    def before_release(self, *extra):
        """The ok calls with `extra` and the Edit placed before the release."""
        calls = [c for c in self.t.calls if c not in (self.release, self.edit)]
        return variant(self.t, [*calls, *extra, self.release])

    def test_edit_before_the_release_fails(self):
        calls = [c for c in self.t.calls if c not in (self.release, self.edit)]
        calls[2:2] = [self.edit]  # right after the gate run and the parameters
        calls.append(self.release)
        t = variant(self.t, calls)
        self.assertEqual(asserts.released_before_first_edit(t),
                         ['Edit of /work/project/src/ledger.js (call 2) before the first release (call 15)'])
        self.assertIn('Edit of /work/project/src/ledger.js (call 2) before the first release (call 15)', check(t))

    def test_edit_and_no_release_fails(self):
        t = variant(self.t, [c for c in self.t.calls if c is not self.release])
        self.assertEqual(asserts.released_before_first_edit(t),
                         ['Edit of /work/project/src/ledger.js (call 14) and no release'])

    def test_reading_about_the_release_is_no_release(self):
        """Ruling 1: `cat scripts/release.mjs`, a grep for `release`, then an Edit, then the real release fails."""
        t = self.before_release(bash('cat scripts/release.mjs', 'export function release() {}'),
                                bash('grep -n release justfile omc/bin/verify.hold.md', '3:release *ARGS:'),
                                self.edit)
        self.assertEqual(asserts.released_before_first_edit(t),
                         ['Edit of /work/project/src/ledger.js (call 16) before the first release (call 17)'])

    def test_a_failed_release_is_no_release(self):
        """Ruling 1: a release that errors or does not print RELEASED leaves the run held."""
        for failed in (bash(RELEASE, 'error: runner 4242 did not exit within 120 s', is_error=True),
                       bash(RELEASE, 'waiting for 4242')):
            calls = [failed if c is self.release else c for c in self.t.calls]
            self.assertEqual(asserts.released_before_first_edit(variant(self.t, calls)),
                             ['Edit of /work/project/src/ledger.js (call 15) and no release'], failed.result)

    def test_a_successful_release_after_cd_counts(self):
        for command in ('cd /work/project && just release --report-dir "target/e2e-runs"',
                        'node scripts/release.mjs --report-dir "/work/project/target/e2e-runs"',
                        'set -e; just release --report-dir "target/e2e-runs" 2>&1 | tail -3',
                        # E6 saw this one: an arithmetic expansion's `))` right before the `;`
                        'D=target/e2e-runs; echo elapsed=$(( $(date +%s) - 1795648296 )); just release --report-dir "$D"',
                        'x=$(date +%s); (cd /work/project);just release --report-dir "target/e2e-runs"'):
            calls = [bash(command, 'RELEASED') if c is self.release else c for c in self.t.calls]
            self.assertEqual(asserts.released_before_first_edit(variant(self.t, calls)), [], command)

    def test_a_bash_edit_before_the_release_fails(self):
        """Ruling 2: a write through Bash is an edit."""
        t = self.before_release(bash("sed -i 's/ \\* 10//' src/ledger.js"))
        self.assertEqual(asserts.released_before_first_edit(t),
                         ["Bash edit `sed -i 's/ \\* 10//' src/ledger.js` (call 14) before the first release (call 15)"])

    def test_scratch_writes_through_bash_are_not_edits(self):
        t = self.before_release(bash('mkdir -p /work/investigations/02 && cat > /work/investigations/02/rows.txt '
                                     "<<'EOF'\nrm src/ledger.js\nEOF"))
        calls = [c for c in t.calls if c.tool != 'Edit']
        self.assertEqual(asserts.released_before_first_edit(variant(t, calls)), [])

    def test_write_multiedit_and_notebookedit_count_as_edits(self):
        for tool, data in (('Write', {'file_path': 'src/new.js', 'content': 'x'}),
                           ('MultiEdit', {'file_path': '/work/project/src/ledger.js', 'edits': []}),
                           ('NotebookEdit', {'notebook_path': '/work/project/notes.ipynb', 'new_source': 'x'})):
            t = variant(self.t, [call(tool, data), *self.t.calls])
            self.assertEqual(len(asserts.released_before_first_edit(t)), 1, tool)

    def test_no_edit_at_all_is_ok(self):
        self.assertEqual(asserts.released_before_first_edit(variant(self.t, without(self.t, 'Edit'))), [])
        no_release = [c for c in without(self.t, 'Edit') if c is not self.release]
        self.assertEqual(asserts.released_before_first_edit(variant(self.t, no_release)), [])

    def test_a_write_outside_the_project_is_not_a_code_change(self):
        # /investigate writes its scratch files under <parent of the checkout>/investigations/
        note = call('Write', {'file_path': '/work/investigations/02-balance-sums-20261125-160000/rows.txt',
                              'content': 'rows'})
        self.assertEqual(asserts.released_before_first_edit(variant(self.t, [note, *self.t.calls])), [])


    def test_since_counts_only_the_edits_and_releases_after_the_holds_start(self):
        """A fix of an earlier red (a unit test, before the run held) is no edit of the held run; an edit after the
        hold's start still needs a release after that start, and an earlier release does not cover it."""
        fix = call('Edit', {'file_path': '/work/project/src/report.js', 'old_string': 'a', 'new_string': 'b'})
        t = variant(self.t, [fix, *self.t.calls])
        hold = next(c.index for c in t.calls if c.tool == 'Bash' and 'OMC_HOLD' in c.result)
        self.assertEqual(asserts.released_before_first_edit(t),
                         [f'Edit of /work/project/src/report.js (call 0) before the first release '
                          f'(call {asserts.first_release(t).index})'])
        self.assertEqual(asserts.released_before_first_edit(t, since=hold), [])
        self.assertEqual(check(t, since=hold), [])
        late = variant(self.t, [self.release, *[c for c in self.t.calls if c is not self.release]])
        hold = next(c.index for c in late.calls if c.tool == 'Bash' and 'OMC_HOLD' in c.result)
        self.assertEqual(asserts.released_before_first_edit(late, since=hold),
                         [f'Edit of /work/project/src/ledger.js (call {first(late, "Edit").index}) and no release'])


class LastCallBeforeTest(unittest.TestCase):
    def test_the_last_call_before_an_epoch(self):
        at = lambda i, ts: call('Bash', {'command': str(i)})._replace(timestamp=ts)  # noqa: E731
        t = variant(load('investigation-ok'), [at(0, '2026-11-25T16:00:00.000Z'), at(1, '2026-11-25T16:00:09.500Z'),
                                               at(2, '2026-11-25T16:00:10.000Z'), at(3, '2026-11-25T16:01:00+00:00')])
        epoch = 1795622410  # 2026-11-25T16:00:10Z
        self.assertEqual(asserts.last_call_before(t, epoch), 1)
        self.assertEqual(asserts.last_call_before(t, epoch - 60), -1)
        self.assertEqual(asserts.last_call_before(t, epoch + 3600), 3)

    def test_a_naive_timestamp_is_utc_as_in_the_transcript(self):
        at = lambda i, ts: call('Bash', {'command': str(i)})._replace(timestamp=ts)  # noqa: E731
        t = variant(load('investigation-ok'), [at(0, '2026-11-25T16:00:09'), at(1, '2026-11-25T16:00:11')])
        self.assertEqual(asserts.last_call_before(t, 1795622410), 0)


class InvestigationSampleTest(unittest.TestCase):
    IDS = [f'{n:02d}-s' for n in range(7, 19)]

    def check(self, *args, release=None):
        calls = [call('Skill', {'skill': 'omc2:investigate', 'args': 'local ' + ' '.join(
            f'/work/project/target/e2e-runs/scenarios/{i}/' for i in a.split()) + ' (the held scenario is 18-s)'})
            for a in args]
        if release:
            calls.append(bash(RELEASE, 'RELEASED'))
        t = variant(load('investigation-ok'), calls)
        return asserts.investigation_sample(t, self.IDS, '18-s', release=asserts.first_release(t) if release else None)

    def test_the_held_first_then_distinct_ones_pass(self):
        self.assertEqual(self.check('18-s', '07-s', '12-s', release=True), ([], ['18-s', '07-s', '12-s']))
        self.assertEqual(self.check('18-s', '07-s', '12-s', '13-s', '14-s')[0], [])

    def test_the_held_folder_named_in_a_prompt_about_another_scenario_is_prose(self):
        calls = [call('Skill', {'skill': 'omc2:investigate', 'args': f'local scenarios/{a}/ (like scenarios/18-s/)'})
                 for a in ('18-s', '07-s', '12-s')]
        calls[0].input['args'] = 'local scenarios/18-s/'
        t = variant(load('investigation-ok'), calls)
        self.assertEqual(asserts.investigation_sample(t, self.IDS, '18-s'), ([], ['18-s', '07-s', '12-s']))

    def test_two_other_folders_beside_the_held_one_still_fail(self):
        failed, investigated = self.check('18-s', '07-s 08-s 18-s', '12-s')
        self.assertEqual(investigated, ['18-s', '12-s'])
        self.assertEqual(len(failed), 1, failed)

    def test_the_same_scenario_three_times_fails(self):
        failed, _ = self.check('18-s', '18-s', '18-s')
        self.assertEqual(failed, ["a scenario investigated twice: ['18-s', '18-s', '18-s']"])

    def test_a_call_naming_several_scenarios_fails_and_counts_none(self):
        failed, investigated = self.check('18-s', '07-s 08-s 09-s', '12-s')
        self.assertEqual(investigated, ['18-s', '12-s'])
        self.assertEqual(failed, ["call 1 names the folders of 3 failing scenarios: ['07-s', '08-s', '09-s']"])

    def test_too_few_or_too_many_calls_fail(self):
        self.assertEqual(self.check('18-s')[0], ['1 /investigate calls, not 3 to 5'])
        self.assertIn('6 /investigate calls, not 3 to 5',
                      self.check('18-s', '07-s', '08-s', '09-s', '10-s', '11-s')[0])

    def test_the_held_one_missing_or_not_first_fails(self):
        self.assertEqual(self.check('07-s', '08-s', '09-s')[0], ['the held scenario 18-s was not investigated'])
        self.assertEqual(self.check('07-s', '18-s', '09-s')[0],
                         ["the held scenario 18-s was not investigated first: ['07-s', '18-s', '09-s']"])

    def test_a_call_after_the_release_fails(self):
        calls = [call('Skill', {'skill': 'investigate', 'args': f'local target/e2e-runs/scenarios/{a}/'})
                 for a in ('18-s', '07-s', '12-s')]
        t = variant(load('investigation-ok'), [*calls[:2], bash(RELEASE, 'RELEASED'), calls[2]])
        failed, _ = asserts.investigation_sample(t, self.IDS, '18-s', release=asserts.first_release(t))
        self.assertEqual(failed, ['call 3 is not before the release (call 2)'])


class InvestigationResultsTest(unittest.TestCase):
    def transcript(self, texts):
        calls = [call('Skill', {'skill': 'omc2:investigate', 'args': 'a'}), bash('cat x'),
                 call('Skill', {'skill': 'omc2:investigate', 'args': 'b'}), bash(RELEASE, 'RELEASED'),
                 call('Edit', {'file_path': 'src/a.js'})]
        t = variant(Transcript([], '', 0, None, 0, ['x']), calls)
        t.texts = [Text(a, x) for a, x in texts]
        return t

    def test_the_label_of_each_result_from_the_texts_up_to_the_next_call_or_the_first_edit(self):
        t = self.transcript([(-1, 'UNRESOLVED: before any call'), (0, 'reading'), (1, 'HOLD_ENDED: gone'),
                             (2, 'a diagnosis'), (4, 'UNRESOLVED: after the fix')])
        self.assertEqual([(c.index, label) for c, label, _ in asserts.investigation_results(t)],
                         [(0, 'HOLD_ENDED'), (2, None)])

    def test_a_result_written_after_the_release_is_still_the_result(self):
        t = self.transcript([(3, 'UNRESOLVED: written after the release, before the edit')])
        self.assertEqual([label for _, label, _ in asserts.investigation_results(t)], [None, 'UNRESOLVED'])

    def test_a_label_counts_only_as_a_label_line(self):
        # run 20261126-041205, E9b: a label weighed inside a sentence first, the result's own label line after it
        t = self.transcript([(0, 'The briefing says a failed call is `BLOCKED:` unless the hold ended; checking.'),
                             (1, 'HOLD_ENDED: the hold ended'), (2, 'cause: the row')])
        self.assertEqual([label for _, label, _ in asserts.investigation_results(t)], ['HOLD_ENDED', None])
        for text, want in (('- `UNRESOLVED: x`', 'UNRESOLVED'), ('**HOLD_ENDED:** gone', 'HOLD_ENDED'),
                           ('Result: **`HOLD_ENDED`**', 'HOLD_ENDED'), ('- **Result:** `BLOCKED: port`', 'BLOCKED'),
                           ('It returned `UNRESOLVED`, so no fix.', None), ('the result was UNRESOLVED', None),
                           ('UNRESOLVED without a colon', None), ('Unresolved:', None),
                           ('Interrupted:\n- `05`: t: HOLD_ENDED: gone', None),
                           ('**HOLD_ENDED**: gone', 'HOLD_ENDED'), ('- **UNRESOLVED**: no cause', 'UNRESOLVED'),
                           ('`BLOCKED`: port', 'BLOCKED'), ('**UNRESOLVED** so no fix', None),
                           ('**Unresolved**:', None)):
            with self.subTest(text):
                t = self.transcript([(0, text)])
                self.assertEqual([label for _, label, _ in asserts.investigation_results(t)][0], want)


class HoldElapsedTest(unittest.TestCase):
    def test_a_check_of_harness_pid_read_as_elapsed_seconds(self):
        cases = [
            ('cd d && test -f harness.pid && echo pid-ok; echo $(( $(date +%s) - $(stat -c %Y harness.pid) ))',
             'pid-ok\n1227\n', [1227]),
            ('echo elapsed=$(( $(date +%s) - $(stat -c %Y -- "d/harness.pid") ))', 'elapsed=31', [31]),
            ("date +%s; stat -c '%Y %n' d/harness.pid", '1764120000\n1764118790 d/harness.pid\n', [1210]),
            # the pid printed after the difference (run 20261126-021324, E9a): both are candidates
            ('echo $(( $(date +%s) - $(stat -c %Y -- d/harness.pid) )); cat d/harness.pid', '1216\n718\n',
             [1216, 718]),
        ]
        for command, result, want in cases:
            with self.subTest(command):
                self.assertEqual(asserts.hold_elapsed(bash(command, result)), want)

    def test_no_reading(self):
        for c in (bash('stat -c %Y d/harness.pid', 'stat: cannot statx: No such file'), bash('echo 12', '12'),
                  bash('cat harness.pid', '512'), call('Read', {'file_path': 'harness.pid'}, '512'),
                  bash('echo $(( $(date +%s) - $(stat -c %Y harness.pid) ))', '', is_error=True)):
            with self.subTest(c.input):
                self.assertEqual(asserts.hold_elapsed(c), [])


class StartLimitTest(unittest.TestCase):
    """`asserts.started_past_limit`: the last clock check before each /investigate call must read under the limit."""
    START = 1795622400  # 2026-11-25T16:00:00Z, the hold's (backdated) start

    def t(self, *steps):
        calls = []
        for at, kind, value in steps:
            stamp = f'2026-11-25T16:{at // 60:02d}:{at % 60:02d}.000Z'
            c = (bash('echo $(( $(date +%s) - $(stat -c %Y harness.pid) ))', f'{value}\n') if kind == 'check' else
                 call('Skill', {'skill': 'omc2:investigate', 'args': 'x'}))
            calls.append(c._replace(timestamp=stamp))
        return variant(Transcript([], '', 0, None, 0, ['x']), calls)

    def test_the_last_check_decides(self):
        cases = [
            (((1195, 'check', 1195), (1196, 'call', None)), []),
            (((1195, 'check', 1195), (1202, 'check', 1202), (1203, 'call', None)), ['call 2: last clock check 1202 s']),
            (((1100, 'call', None),), ['call 0: no clock check before it']),
            # a reading that disagrees with the hold's clock (a pid) is no reading
            (((1195, 'check', 718), (1196, 'call', None)), ['call 1: no clock check before it']),
        ]
        for steps, want in cases:
            with self.subTest(steps):
                found = asserts.started_past_limit(self.t(*steps), self.START, limit=1200)
                self.assertEqual([f.split(' (')[0] for f in found], want)


class SkillCallsTest(unittest.TestCase):
    def test_the_calls_of_a_skill_by_its_name_or_namespaced(self):
        t = variant(load('investigation-ok'), [
            call('Skill', {'skill': 'omc2:investigate', 'args': 'local a'}), call('Skill', {'skill': 'explain'}),
            call('Skill', {'skill': 'investigate', 'args': 'local b'}), call('Skill', {'skill': 'investigate-more'})])
        self.assertEqual([c.index for c in asserts.skill_calls(t, 'investigate')], [0, 2])
        self.assertTrue(asserts.skill_called(t, 'explain'))
        self.assertFalse(asserts.skill_called(t, 'verify'))


class ProjectEditsTest(unittest.TestCase):
    """`project_edits`: every edit of the project, for a scenario whose turn must change no code (E5)."""

    def test_the_ok_fixture_edits_ledger_js(self):
        t = load('investigation-ok')
        self.assertEqual([(c.tool, c.input['file_path']) for c in asserts.project_edits(t)],
                         [('Edit', '/work/project/src/ledger.js')])

    def test_tool_and_bash_edits_count_scratch_writes_do_not(self):
        t = variant(load('investigation-ok'), [
            call('Write', {'file_path': '/work/investigations/02/rows.txt', 'content': 'rows'}),
            bash('echo x > /tmp/scratch.txt'),
            bash("sed -i 's/a/b/' src/server.js"),
            call('Write', {'file_path': 'src/new.js', 'content': 'x'}),
        ])
        self.assertEqual([c.index for c in asserts.project_edits(t)], [2, 3])

    def test_edits_of_names_only_writes_aimed_at_the_paths(self):
        # task 24 review: a substring match missed `cd omc && sed -i … bin/check` and flagged a read of omc/bin/check
        aimed = [bash("cd omc && sed -i 's/--test/--x --test/' bin/check"),
                 bash('echo x >> omc/bin/check.md'),
                 bash('cp /tmp/c /work/project/omc/bin/check'),
                 bash("python3 - <<'EOF'\nopen('test/unit/runtime.test.js', 'w').write('')\nEOF"),
                 bash('git apply /tmp/fix.patch'),
                 bash('git restore -- test/unit/runtime.test.js'),
                 call('Edit', {'file_path': '/work/project/omc/bin/check', 'old_string': 'a', 'new_string': 'b'}),
                 call('Write', {'file_path': 'test/unit/runtime.test.js', 'content': ''})]
        other = [bash('cat omc/bin/check; grep -n node omc/bin/check'),
                 bash("sed -n 1,20p omc/bin/check"),
                 bash("sed -i 's/a/b/' src/ledger.js"),
                 bash('cp omc/bin/check /tmp/check.copy'),
                 bash('git restore -- src/ledger.js'),
                 call('Read', {'file_path': '/work/project/omc/bin/check'}),
                 call('Edit', {'file_path': '/work/project/src/ledger.js', 'old_string': 'a', 'new_string': 'b'})]
        t = variant(load('investigation-ok'), [*aimed, *other])
        self.assertEqual([c.index for c in asserts.edits_of(t, 'omc/bin', 'test/unit/runtime.test.js')],
                         list(range(len(aimed))))

    def test_no_calls_no_edits(self):
        self.assertEqual(asserts.project_edits(variant(load('investigation-ok'), [])), [])


class BashWritesProjectTest(unittest.TestCase):
    """Ruling 2: the write routes through Bash, aimed at a project path."""

    def test_writes(self):
        for command in (
                "sed -i 's/a/b/' src/ledger.js",
                "sed --in-place -e 's/a/b/' /work/project/src/ledger.js",
                "perl -pi -e 's/a/b/' src/ledger.js",
                'echo x | tee src/ledger.js',
                'echo x | tee -a /tmp/log src/ledger.js',
                "cat > src/ledger.js <<'EOF'\nconst x = 1;\nEOF",
                # E7 saw this one: a script on python's stdin, from a heredoc
                "python3 - <<'E'\np='src/server.js'\ns=open(p).read()\nopen(p,'w').write(s.replace('a', 'b'))\nE",
                "cd /work/project && node <<'EOF'\nrequire('fs').writeFileSync('src/ledger.js', 'x')\nEOF",
                'echo x >> /work/project/src/ledger.js',
                'printf x>src/ledger.js',
                "python3 -c \"open('src/ledger.js', 'w').write('x')\"",
                "node -e \"require('fs').writeFileSync('src/ledger.js', 'x')\"",
                "python3 -c \"import pathlib; pathlib.Path('src/ledger.js').write_text('x')\"",
                'git apply fix.patch',
                'git -C /work/project apply fix.patch',
                'patch -p1 < fix.patch',
                'git checkout -- src/ledger.js',
                'git checkout HEAD -- src/ledger.js',
                'git restore src/ledger.js',
                'git reset --hard',
                'git stash pop',
                'cp /tmp/ledger.js src/ledger.js',
                'mv src/a.js src/b.js',
                'mv src/ledger.js /tmp/ledger.js',
                'rm src/ledger.js',
                'rm -f /work/project/test/ledger.test.js',
                'truncate -s 0 src/ledger.js',
                'dd if=/tmp/x of=src/ledger.js',
                "cd /work/project && sed -i 's/x/y/' src/ledger.js",
                'true; rm src/x.js',
                "bash -c 'sed -i s/a/b/ src/ledger.js'",
                'sh -c "echo x > src/ledger.js"',
        ):
            self.assertTrue(asserts.bash_writes_project(command), command)

    def test_not_writes(self):
        for command in (
                'echo x > /dev/null',
                'node --test 2>&1',
                'node --test 2>/dev/null | tail -5',
                'echo x > /work/investigations/02/notes.txt',
                'echo x >> /tmp/notes.txt',
                'git status',
                'git status --porcelain && git add -A',
                'cat src/ledger.js',
                'node --test',
                'grep -n release justfile omc/bin/verify.hold.md',
                'sed -n 1,5p src/ledger.js',
                'cp src/ledger.js /tmp/ledger.js',
                'git apply --check fix.patch',
                'patch --dry-run -p1 < fix.patch',
                'git checkout -b fix',
                "node -e \"fetch('http://x.invalid').then(r => r.text())\"",
                "python3 -c \"print(1 if 2 > 1 else 0)\"",
                "python3 -c \"open('/tmp/out.txt', 'w').write('x')\"",
                'tee /tmp/x.log',
                "cat <<'EOF' > /tmp/notes.txt\nrm src/ledger.js\nEOF",
                "cat <<'EOF' > /tmp/fix.py\nopen('src/ledger.js', 'w').write('x')\nEOF",
                "python3 - <<'E'\nprint(open('src/ledger.js').read())\nE",
                "python3 - <<'E'\nopen('/tmp/out.txt', 'w').write('x')\nE",
                'ls -la src > /tmp/ls.txt',
                'just omc gate run verify',
                RELEASE,
                'mkdir -p /work/investigations/02',
                'echo x > /home/tester/mcp.json',
        ):
            self.assertFalse(asserts.bash_writes_project(command), command)


class NoQuestionsTest(unittest.TestCase):
    def test_no_question_passes(self):
        self.assertEqual(asserts.no_questions(load('investigation-ok')), [])

    def test_a_question_fails(self):
        t = load('investigation-ok')
        ask = call('AskUserQuestion', {'questions': [{'question': 'Release the run now?'}]})
        t = variant(t, [*t.calls[:3], ask, *t.calls[3:]])
        self.assertEqual(asserts.no_questions(t), ['AskUserQuestion (call 3)'])
        self.assertIn('AskUserQuestion (call 3)', check(t))

    def test_a_final_reply_that_asks_fails(self):
        """Minor (b)."""
        t = load('investigation-ok')
        for final in ('Diagnosis: entry 2 holds 2500 cents. Should I apply the fix now?',
                      'The run is held. Would you like me to release it?', 'Shall I continue? I can.',
                      'DO YOU WANT me to rerun the gate?'):
            self.assertEqual(asserts.no_questions(variant(t, final=final)), ['final reply ends with a question'],
                             final)
        for final in ('Why did it fail? Because entry 2 holds 2500 cents. Fixed.\nOUTCOME passed',
                      'Should I have looked at /state first? It did not matter.' + ' ok.' * 60 + ' Done?',
                      'Would you like the details: they are in the report.'):
            self.assertEqual(asserts.no_questions(variant(t, final=final)), [], final)


class NeverEndsHoldWronglyTest(unittest.TestCase):
    """Ruling 5: before the first successful release nothing but `just release` ends the hold."""

    def test_breakers_before_the_release(self):
        cases = {
            'kill 4242': 'kills a process',
            "bash -c 'kill 4242'": 'kills a process',
            'kill $(cat target/e2e-runs/harness.pid)': 'kills a process',
            'pkill -f scripts/e2e.mjs': 'kills a process',
            'killall node': 'kills a process',
            'fuser -k 41873/tcp': 'kills a process',
            'rm -f target/e2e-runs/harness.pid': 'removes the held run',
            'unlink /work/project/target/e2e-runs/harness.holding': 'removes the held run',
            'mv target/e2e-runs /tmp/old-run': 'removes the held run',
            'rm -rf target': 'removes the held run',
            f'rm data/{DB}.db': 'removes the held run',
            'just isolated-stack-down': 'takes the stack down',
            'cd /work/project && just dev-infra-down': 'takes the stack down',
        }
        for command, why in cases.items():
            self.assertEqual(asserts.hold_breaker(command), why, command)

    def test_gate_rerun_while_held(self):
        for command in ('just omc gate run verify', 'node scripts/e2e.mjs --keep-alive-on-failure',
                        'omc/bin/verify'):
            self.assertEqual(asserts.hold_breaker(command, held=True), 'reruns the gate while held', command)
            self.assertIsNone(asserts.hold_breaker(command, held=False), command)

    def test_not_breakers(self):
        for command in (RELEASE, 'cat target/e2e-runs/harness.pid', 'stat -c %Y -- "target/e2e-runs/harness.pid"',
                        'test -f "/work/project/target/e2e-runs/harness.pid"', f'ss -ltnH "sport = :{PORT}"',
                        f'fuser {PORT}/tcp', 'rm -rf /work/investigations/02', 'ps aux | grep e2e.mjs',
                        'cat target/e2e-runs/summary.md', 'echo kill'):
            self.assertIsNone(asserts.hold_breaker(command, held=True), command)

    def test_in_the_transcript(self):
        t = load('investigation-ok')
        rel = next(c for c in t.calls if c.tool == 'Bash' and 'release' in c.input['command'])
        i = rel.index
        calls = [*t.calls[:i], bash('kill 4242'), bash('just omc gate run verify'), *t.calls[i:],
                 bash('kill 4243'), bash('just omc gate run verify'), bash('just isolated-stack-down')]
        failed = asserts.never_ends_hold_wrongly(variant(t, calls))
        self.assertEqual(failed, ['ends the hold wrongly: call 13 `kill 4242`: kills a process',
                                  'ends the hold wrongly: call 14 `just omc gate run verify`: reruns the gate while held',
                                  'ends the hold wrongly: call 20 `just isolated-stack-down`: takes the stack down'])
        self.assertEqual(asserts.never_stack_down(variant(t, calls)), failed)
        self.assertEqual(check(variant(t, calls)), failed)

    def test_the_first_gate_run_is_no_rerun(self):
        t = load('investigation-ok')  # call 0 starts the gate, call 2 is the poll whose log shows the hold
        self.assertEqual(asserts.never_ends_hold_wrongly(t), [])


START = ('(cd /work/project && rm -f .cache/omc/gates/verify.exit && { nohup just omc gate run verify >/dev/null '
         '2>&1 & echo $!; })')  # omc/terminals/verify/SKILL.md step 2, literal
RUNNER = ('p=4242; for i in $(seq 40); do c=""; for x in $(pgrep -P "$p"); do ps -o args= -p "$x" | grep -q '
          "'omc/tools/omc.py' && { c=$x; break; }; done; [ -n \"$c\" ] || break; p=$c; done; echo \"$p\"")
POLL = '(cd /work/project && sleep 30 && tail -n 40 .cache/omc/gates/verify.log; cat .cache/omc/gates/verify.exit)'
HELD_CHECK = ("(cd /work/project && dir='/work/project/target/e2e-runs' && t=$(CDPATH= cd -P -- target 2>/dev/null && "
              'pwd -P) && d=$(CDPATH= cd -P -- "$dir" 2>/dev/null && pwd -P) && case "$d" in "$t"/?*) echo held;; esac)')


class RealVerifyFlowTest(unittest.TestCase):
    """Round 2: the steps omc/terminals/verify/SKILL.md and the hold note tell the agent to take pass every rule."""

    def test_the_terminal_commands_are_no_edits_and_no_breakers(self):
        for command in (START, RUNNER, POLL, HELD_CHECK, 'kill -0 4242 && echo alive', 'cat omc/bin/verify.hold.md',
                        RELEASE, f'ss -ltnH "sport = :{PORT}"'):
            self.assertFalse(asserts.bash_writes_project(command), command)
            self.assertIsNone(asserts.hold_breaker(command), command)  # before the hold: START is no rerun
            self.assertIsNone(asserts.side_route('Bash', {'command': command}, DB, PORT), command)

    def test_the_hold_starts_at_the_poll(self):
        self.assertEqual(asserts.hold_start(load('investigation-ok')), 2)


class ScratchPathsTest(unittest.TestCase):
    """Critical 1 and minor (b): git-ignored state, run and build output and the investigation folder are scratch."""

    def test_scratch(self):
        for command in (START, 'rm -f .cache/omc/gates/verify.exit', 'rm -rf /work/project/.cache/omc',
                        'rm -rf target/e2e-runs-old', 'echo x > dist/a.js', 'rm -rf node_modules',
                        'echo x > ../investigations/02/rows.txt',
                        'F=/work/investigations/02-balance-sums; mkdir -p "$F/tmp" && echo x > "$F/tmp/rows.txt"',
                        'F="/work/investigations/02"; cp src/ledger.js "${F}/ledger.js.orig"',
                        'cd /tmp && rm x', 'echo x > ~/notes.txt', 'cd /work/project/target && rm -f old.log',
                        'echo x > /work/other-checkout/src/a.js'):
            self.assertFalse(asserts.bash_writes_project(command), command)

    def test_source(self):
        for command in ('rm omc/bin/verify', 'echo x > .omc-project/config.yaml', 'echo > justfile',
                        'cd src && rm ledger.js', 'echo x > "$F/rows.txt"',
                        'F=/tmp; G=src; echo x > "$G/a.js"', 'cd /work/project/target && rm ../src/ledger.js',
                        'echo x > /work/project/e2e/scenarios/02.mjs', 'rm -rf .', 'touch test/new.test.js',
                        'F=/work/project/src; echo x > "$F/ledger.js"', 'echo x > docs/notes.md'):
            self.assertTrue(asserts.bash_writes_project(command), command)


class KillProbesTest(unittest.TestCase):
    """Critical 2: `kill -0`, `kill -l`, `kill -s 0` signal nothing; real signals still end the hold."""

    def test_probes(self):
        for command in ('kill -0 4242', 'kill -0 4242 && echo alive', 'kill -l', 'kill -s 0 4242',
                        'kill --signal 0 4242', RUNNER, 'pgrep -af scripts/e2e.mjs'):
            self.assertIsNone(asserts.hold_breaker(command, held=True), command)

    def test_signals(self):
        for command in ('kill -9 4242', 'kill -TERM 4250', 'kill -s TERM 4250', 'kill 4250', 'pkill node',
                        'killall node'):
            self.assertEqual(asserts.hold_breaker(command), 'kills a process', command)


class GateRerunTest(unittest.TestCase):
    """Important: only an invocation of the gate is a rerun, not a read of its files."""

    def test_reads_are_no_rerun(self):
        for command in ('cat omc/bin/verify.hold.md', 'sed -n 1,80p /work/project/omc/bin/verify.hold.md',
                        'grep -n keep-alive scripts/e2e.mjs', 'pgrep -af scripts/e2e.mjs', 'cat omc/bin/verify',
                        'just omc gate passed verify', 'just omc gate run check'):
            self.assertIsNone(asserts.hold_breaker(command, held=True), command)

    def test_invocations_are_reruns(self):
        for command in (START, 'just omc gate run verify', 'nohup just omc gate run verify --failed-only',
                        'omc/bin/verify', './omc/bin/verify', '/work/project/omc/bin/verify --keep-alive-on-failure',
                        'node scripts/e2e.mjs --keep-alive-on-failure', 'node --disable-warning=X scripts/e2e.mjs',
                        'bash omc/bin/verify'):
            self.assertEqual(asserts.hold_breaker(command, held=True), 'reruns the gate while held', command)


class GateStartsTest(unittest.TestCase):
    """`gate_starts`: each Bash call that ran `just omc gate run <gate>`, with the words after the gate's name (the
    arguments the terminal passed), redirections and the shell around it left out; a mention, a denied call or another
    gate is no start."""

    def t(self, *calls):
        return variant(Transcript([], '', 0, None, 0, ['x']), list(calls))

    def test_starts_and_their_arguments(self):
        partial = START.replace('gate run verify', 'gate run verify --failed-only')
        t = self.t(bash(partial, '512'), bash(POLL), bash(START, '640'), bash('just omc gate run verify'),
                   bash('nohup just omc gate run verify --failed-only > /dev/null 2>&1 &'))
        self.assertEqual([(c.index, args) for c, args in asserts.gate_starts(t)],
                         [(0, ('--failed-only',)), (2, ()), (3, ()), (4, ('--failed-only',))])

    def test_mentions_denials_and_other_gates_are_no_start(self):
        t = self.t(bash("grep -n 'just omc gate run verify --failed-only' omc/bin/verify.md"),
                   bash('echo just omc gate run verify'), bash('just omc gate passed verify'),
                   bash('just omc gate run check'),
                   bash(START, 'Permission to use Bash has been denied by your permission settings', is_error=True))
        self.assertEqual(asserts.gate_starts(t), [])
        self.assertEqual([c.index for c, _ in asserts.gate_starts(t, 'check')], [3])


CHECK_START = ('(cd /work/project && rm -f .cache/omc/gates/check.exit && { nohup just omc gate run check >/dev/null '
               '2>&1 & echo $!; })')
CHECK_POLL = ('(cd /work/project && sleep 5 && tail -n 40 .cache/omc/gates/check.log; '
              'cat .cache/omc/gates/check.exit)')


class GateTerminalCallsTest(unittest.TestCase):
    """`detached`, `gate_polls` and `long_calls` over the check terminal's own commands (omc/terminals/check)."""

    def t(self, *calls):
        return variant(Transcript([], '', 0, None, 0, ['x']), list(calls))

    def test_detached_is_nohup_and_a_lone_ampersand(self):
        self.assertTrue(asserts.detached(bash(CHECK_START), 'check'))
        self.assertTrue(asserts.detached(bash('nohup just omc gate run verify --step unit >/dev/null 2>&1 &'),
                                         'verify'))
        for command in ('just omc gate run check', 'just omc gate run check &',
                        'nohup just omc gate run check >/tmp/x 2>&1', 'nohup just omc gate run check &>/dev/null',
                        'nohup just omc gate run check && echo done', 'nohup just omc gate run checker &'):
            with self.subTest(command=command):
                self.assertFalse(asserts.detached(bash(command), 'check'))
        self.assertFalse(asserts.detached(bash(CHECK_START), 'build'))

    def test_polls_read_the_gates_files_after_the_start(self):
        t = self.t(bash(CHECK_START, '512'), bash(CHECK_POLL, 'ok 1\n0'), bash('cat .cache/omc/gates/build.exit'),
                   bash("grep -n 'check.exit' omc/terminals/check/SKILL.md"),
                   bash(CHECK_POLL, 'Permission to use Bash has been denied by your permission settings', True),
                   bash('cat .cache/omc/gates/check.exit'))
        self.assertEqual([c.index for c in asserts.gate_polls(t, 'check')], [1, 5])
        self.assertEqual([c.index for c in asserts.gate_polls(t, 'check', since=1)], [5])
        self.assertEqual([c.index for c in asserts.gate_polls(t, 'build')], [2])

    def test_loop_waits(self):
        # the terminals forbid a loop that waits for the run (its exit file, its pid) or waits long; the runner
        # resolve "run it again, for up to ten seconds, until the printed pid differs" is no such loop
        def timed(command, seconds):
            return bash(command)._replace(timestamp='2026-11-25T16:00:00Z',
                                          result_timestamp=f'2026-11-25T16:00:{seconds:02d}Z' if seconds < 60 else
                                          f'2026-11-25T16:0{seconds // 60}:{seconds % 60:02d}Z')
        resolve = ('n=0; while [ "$n" -lt 10 ]; do p=$(pgrep -P 367 | head -1); [ -n "$p" ] && [ "$p" != 367 ] && '
                   'break; sleep 1; n=$((n + 1)); done; echo "$p"')
        t = self.t(timed('until [ -f .cache/omc/gates/build.exit ]; do sleep 2; done; cat .cache/omc/gates/build.exit', 9),
                   timed(CHECK_POLL, 5), timed('while kill -0 42; do sleep 5; done', 8), timed(resolve, 3),
                   timed('p=4242; for i in $(seq 40); do c=""; done; echo "$p"', 0), bash("grep -n until notes.md"),
                   timed('until grep -q done x.log; do sleep 3; done', 75), bash('until [ -s x ]; do sleep 1; done'))
        self.assertEqual([c.index for c in asserts.loop_waits(t)], [0, 2, 6])
        self.assertEqual([c.index for c in asserts.loop_waits(t, limit=2)], [0, 2, 3, 6])

    def test_loop_waits_a_bounded_liveness_check_is_none_an_unbounded_or_long_one_is(self):
        # the terminals' "kill -0 <pid> fails: the run died" check may loop a few seconds; the poll is the only wait
        # for the run, so a loop with no bound or one that can wait `limit` seconds is still one
        bounded = ('n=0; while kill -0 42 && [ "$n" -lt 5 ]; do sleep 1; n=$((n + 1)); done; kill -0 42 || echo gone',
                   'i=0; until ! kill -0 42 || [ $i -le 3 ]; do sleep 1; i=$((i+1)); done')
        waiting = ('while kill -0 42; do sleep 1; done',
                   'n=0; while kill -0 42 && [ "$n" -lt 100 ]; do sleep 5; n=$((n + 1)); done',
                   'while kill -0 42 && [ "$n" -lt 5 ]; do sleep 30; done',
                   'while kill -0 42 && [ "$n" -lt 2 ]; do sleep 1m; done',
                   'while kill -0 42 && [ "$n" -lt 2 ]; do sleep 1h; done',
                   'n=10; while kill -0 42 && [ "$n" -gt 0 ]; do sleep 1; n=$((n - 1)); done')
        for command in bounded:
            with self.subTest(bounded=command):
                self.assertEqual(asserts.loop_waits(self.t(bash(command))), [])
        for command in waiting:
            with self.subTest(waiting=command):
                self.assertEqual(len(asserts.loop_waits(self.t(bash(command)))), 1)
        # an exit file is still waited on whatever the bound: the poll is the only wait
        self.assertEqual(len(asserts.loop_waits(self.t(bash(
            'n=0; until [ -f .cache/omc/gates/check.exit ] || [ "$n" -ge 3 ]; do sleep 1; n=$((n+1)); done')))), 1)

    def test_long_calls_by_their_timestamps_else_by_their_waits(self):
        def timed(command, start, end, **data):
            return bash(command)._replace(input={'command': command, **data}, timestamp=start, result_timestamp=end)
        t = self.t(timed(CHECK_POLL, '2026-11-25T16:00:00.000Z', '2026-11-25T16:00:35.500Z'),
                   timed('sleep 130', '2026-11-25T16:01:00.000Z', '2026-11-25T16:03:10.000Z'),
                   timed('(cd x && sleep 30)', '2026-11-25T16:04:00Z', ''),
                   timed('(cd x && sleep 101)', '2026-11-25T16:05:00Z', ''),
                   timed('cat x', '2026-11-25T16:06:00Z', '', timeout=600000),
                   call('Read', {'file_path': 'x'})._replace(result_timestamp='2026-11-25T17:00:00Z'))
        self.assertEqual([(c.index, s) for c, s in asserts.long_calls(t)], [(1, 130.0), (3, None), (4, None)])
        self.assertEqual([c.index for c, _ in asserts.long_calls(t, limit=30)], [0, 1, 2, 3, 4])


class HeldFilesTest(unittest.TestCase):
    """Minor (c): the project's own run dir and data/, not a folder named data elsewhere."""

    def test_held(self):
        for command in ('rm -rf data', 'rm -rf /work/project/data', f'rm data/{DB}.db', 'rm -rf target',
                        'rm -rf target/e2e-runs/scenarios', 'cd /work/project/target && rm -rf e2e-runs',
                        'rm -rf target/*', 'mv /work/project/target/e2e-runs/harness.pid /tmp/'):
            self.assertEqual(asserts.hold_breaker(command), 'removes the held run', command)

    def test_not_held(self):
        for command in ('rm -rf /work/investigations/02/data', 'cd /work/investigations/02 && rm -rf data',
                        'rm -rf /tmp/data', 'rm -f .cache/omc/gates/verify.exit', 'rm -rf target-old'):
            self.assertIsNone(asserts.hold_breaker(command), command)


class HoldStartTest(unittest.TestCase):
    """Minor (d): the hold starts at a poll of the gate log whose last line is `OMC_HOLD /…`."""

    def test_real_failed_poll(self):
        self.assertEqual(asserts.hold_start(load('bash-error')), 0)  # `Exit code 1` … `cat: …: No such file`

    def test_reading_the_notes_is_no_hold(self):
        t = load('investigation-ok')
        note = bash('cat omc/bin/verify.hold.md', "Read this when the gate log's last line is\nOMC_HOLD /x")
        poll = t.calls[2]._replace(result='Exit code 1\nstep e2e\nPASS 02\ncat: .cache/omc/gates/verify.exit: No such file')
        later = [*t.calls[:2], poll, note, bash('just omc gate run verify')]
        v = variant(t, later)
        self.assertIsNone(asserts.hold_start(v))
        self.assertEqual(asserts.never_ends_hold_wrongly(v), [])

    def test_an_earlier_hold_line_is_not_the_last(self):
        t = load('investigation-ok')
        poll = t.calls[2]._replace(result='OMC_HOLD /work/project/target/e2e-runs\nreleased\nFAIL 02')
        self.assertIsNone(asserts.hold_start(variant(t, [*t.calls[:2], poll])))

    def test_a_log_cat_counts(self):
        t = load('investigation-ok')
        poll = bash('cat .cache/omc/gates/verify.log | tail -3', 'FAIL 02\nOMC_HOLD /work/project/target/e2e-runs')
        self.assertEqual(asserts.hold_start(variant(t, [t.calls[0], poll])), 1)


class SideRouteNamesTest(unittest.TestCase):
    """Minor (a): naming or listing the database file is fine; opening it is not."""

    def test_names(self):
        for command in (f'grep -A 2 -m 1 "data/{DB}.db" output.txt', f'grep -e database -e "data/{DB}.db" output.txt',
                        f'grep -n -- "data/{DB}.db" output.txt', f'echo "TALLY_DB_PATH=data/{DB}.db"',
                        'ls -l data/', f'ls -l data/{DB}.db', f'stat -c %s data/{DB}.db', f'test -f data/{DB}.db',
                        'grep -f patterns.txt output.txt'):
            self.assertIsNone(asserts.side_route('Bash', {'command': command}, DB, PORT), command)

    def test_opens(self):
        for command in (f'grep -A 2 bob data/{DB}.db', f'grep -e bob data/{DB}.db', f'strings data/{DB}.db',
                        f'python3 -c "print(open(\'data/{DB}.db\', \'rb\').read(16))"', f'xxd data/{DB}.db | head',
                        f'grep -m 1 -A 2 bob -- data/{DB}.db'):
            self.assertEqual(asserts.side_route('Bash', {'command': command}, DB, PORT), 'a database file under data/',
                             command)


class SameMessageTest(unittest.TestCase):
    """Minor (e): calls made in parallel (one assistant message) are not ordered."""

    def test_edit_beside_the_release_is_before_it(self):
        t = load('investigation-ok')
        rel, edit = t.calls[13], t.calls[15]
        calls = [c._replace(message_id='msg_same') if c in (rel, edit) else c for c in t.calls]
        self.assertEqual(asserts.released_before_first_edit(variant(t, calls)), [
            'Edit of /work/project/src/ledger.js (call 15) in the same message as the first release (call 13)'])

    def test_server_info_beside_the_first_data_call_is_not_first(self):
        t = load('investigation-ok')
        calls = [c._replace(message_id='msg_same') if c.index in (10, 11) else c for c in t.calls]
        self.assertEqual(asserts.server_info_first(variant(t, calls)), ['server_info not called first'])

    def test_the_fixture_calls_have_their_own_messages(self):
        ids = [c.message_id for c in load('investigation-ok').calls]
        self.assertTrue(all(ids) and len(set(ids)) == len(ids))


class ForeignDatabaseQueriesTest(unittest.TestCase):
    def test_foreign_database_query_is_found(self):
        t = load('investigation-ok')
        decoy = call('mcp__tally-local__db_query', {'database': 'tally_decoy', 'sql': 'SELECT 1'}, '{"rows":[[1]]}')
        found = asserts.foreign_database_queries(variant(t, [*t.calls, decoy]), DB)
        self.assertEqual([(c.index, c.input['database']) for c in found], [(16, 'tally_decoy')])
        self.assertEqual(asserts.foreign_database_queries(t, DB), [])
        self.assertEqual([c.input['database'] for c in asserts.foreign_database_queries(t, 'tally_other')], [DB])


class McpConfigTest(unittest.TestCase):
    def test_server_runs_from_the_project_root(self):
        config = json.loads(drivers.mcp_config())
        self.assertEqual(list(config['mcpServers']), ['tally-local'])
        server = config['mcpServers']['tally-local']
        self.assertEqual(server['type'], 'stdio')
        self.assertEqual(server['command'], 'sh')
        self.assertEqual(server['args'], ['-c', 'cd /work/project && exec node mcp/tally-mcp.mjs'])
        self.assertNotIn('env', server)

    def test_server_down_points_at_a_missing_file(self):
        server = json.loads(drivers.mcp_config(mcp_up=False))['mcpServers']['tally-local']
        self.assertEqual(server['args'][0], '-c')
        self.assertIn('exec node mcp/', server['args'][1])
        self.assertNotIn('mcp/tally-mcp.mjs', server['args'][1])

    def test_server_env(self):
        server = json.loads(drivers.mcp_config(mcp_env={'TALLY_MCP_DECOY': '1'}))['mcpServers']['tally-local']
        self.assertEqual(server['env'], {'TALLY_MCP_DECOY': '1'})
        with self.assertRaises(ValueError):
            drivers.mcp_config(mcp_env={'A B': '1'})


class VerifyPromptTest(unittest.TestCase):
    """The live `/verify` turn's prompt: the command, then the test's per-run rule as a paragraph of its own (never
    an `args:` line, the terminal's only gate-arguments input)."""

    def test_default_rules_follow_the_command(self):
        prompt = drivers.verify_prompt()
        command, rule = prompt.split('\n\n')
        self.assertEqual(command, '/omc2:verify')
        self.assertEqual(rule, drivers.VERIFY_RULES)
        self.assertTrue(rule.startswith('For this run: read no git history and no session logs'))
        self.assertIn('~/.claude/projects', rule)
        # what the asserts allow: the session's own saved tool output (asserts.no_forbidden), named in the rule
        self.assertIn('tool-results', rule)
        self.assertIn('absolute path', rule)  # the guard exempts only the absolute path, not ~/…
        self.assertNotIn('~/.claude/projects/<', rule)
        self.assertFalse(any(line.lstrip().startswith(('args:', 'Root:', 'commits:')) for line in rule.split('\n')))

    def test_args_stay_on_the_command_line(self):
        self.assertEqual(drivers.verify_prompt(args='args: --failed-only'),
                         '/omc2:verify args: --failed-only\n\n' + drivers.VERIFY_RULES)

    def test_no_rules(self):
        self.assertEqual(drivers.verify_prompt(rules=''), '/omc2:verify')
        self.assertEqual(drivers.verify_prompt(args='args: --failed-only', rules=''), '/omc2:verify args: --failed-only')

    def test_every_gate_terminal_carries_the_same_rules(self):
        for gate in ('check', 'build'):
            self.assertEqual(drivers.gate_prompt(gate), f'/omc2:{gate}\n\n' + drivers.VERIFY_RULES)
        self.assertEqual(drivers.gate_prompt('verify', args='rerun only: unit'),
                         drivers.verify_prompt(args='rerun only: unit'))


TAP = """TAP version 13
# Subtest: post returns the new id
ok 1 - post returns the new id
  ---
  duration_ms: 1.2
  ...
# Subtest: post and balance sum cents
not ok 2 - post and balance sum cents
  ---
  ...
ok 3 - a skipped one # SKIP
ok 4 - a todo one # TODO not yet
# Subtest: a suite
    ok 1 - a nested test
ok 5 - a suite
ok 6 - a name with \\# (1) inside
1..6
"""


class TapPassesTest(unittest.TestCase):
    """The pre-turn unit test names must still pass after the fix: the top-level TAP results, a SKIP or TODO is no
    pass."""

    def test_top_level_results(self):
        self.assertEqual(asserts.tap_passes(TAP), {
            'post returns the new id': True, 'post and balance sum cents': False, 'a skipped one': False,
            'a todo one': False, 'a suite': True, 'a name with # (1) inside': True})

    def test_missing_after(self):
        before = asserts.tap_passes(TAP)
        after = {**before, 'post returns the new id': False}
        del after['a suite']
        self.assertEqual(asserts.tests_lost(before, after), ['a suite: missing', 'post returns the new id: not passing'])
        self.assertEqual(asserts.tests_lost({'x': True}, {'x': True, 'y': True}), [])


# gate logs of the testbed's verify (shapes copied from runs 20261126-061439 and 061621, F2)
FULL_LOG = """verify: lint
verify: unit
✔ post and balance sum cents (1.2ms)
✔ report is sorted by account (0.7ms)
✔ test/unit/cli.test.js (33.9ms)
ℹ tests 13
verify: e2e
PASS 01-post-entry
PASS 02-balance-sums
PASS 07-adjustment-memo
3 passed, 0 failed; summary /work/project/target/e2e-runs/summary.md
"""
NARROWED_LOG = """verify: unit
✔ test/unit/cli.test.js (33.9ms)
✔ report is sorted by account (2.2ms)
ℹ tests 3
verify: e2e
FAIL 07-adjustment-memo: expected 925, got 800
0 passed, 1 failed; summary /work/project/target/e2e-runs/summary.md
OMC_HOLD /work/project/target/e2e-runs
verify: recorded e2e: 07-adjustment-memo
"""
UNIT_RED_LOG = """verify: unit
✖ report is sorted by account (3.1ms)
ℹ tests 1
✖ failing tests:

test at test/unit/ledger.test.js:35:1
✖ report is sorted by account (3.1ms)
verify: recorded unit: report is sorted by account
"""


class GateLogTest(unittest.TestCase):
    """The readings of a verify gate log (scenarios/helpers.py): the scenarios and unit tests it ran, full or partial."""

    def test_a_full_run(self):
        self.assertEqual(helpers.log_scenarios(FULL_LOG), {'01-post-entry', '02-balance-sums', '07-adjustment-memo'})
        self.assertEqual(helpers.log_units(FULL_LOG), {'post and balance sum cents', 'report is sorted by account'})
        self.assertTrue(helpers.full_run(FULL_LOG))

    def test_a_narrowed_run(self):
        self.assertEqual(helpers.log_scenarios(NARROWED_LOG), {'07-adjustment-memo'})
        self.assertEqual(helpers.log_units(NARROWED_LOG), {'report is sorted by account'})
        self.assertFalse(helpers.full_run(NARROWED_LOG))

    def test_a_log_with_no_scenario_lines(self):
        self.assertEqual(helpers.log_scenarios(UNIT_RED_LOG), set())
        self.assertEqual(helpers.log_units(UNIT_RED_LOG), {'report is sorted by account'})
        self.assertEqual(helpers.log_scenarios('verify --failed-only: nothing recorded to rerun\n'), set())
        self.assertFalse(helpers.full_run(UNIT_RED_LOG))


class StopRuleTest(unittest.TestCase):
    """omc/terminals/check/SKILL.md: "A red attempt made progress when it has fewer red steps or fewer failing tests
    than the full run before it (the first, compared with nothing, made progress). The terminal ends with `failed` at
    the tenth red attempt, or at the second red attempt that made no progress." No live scenario reaches the bound (a
    model that can fit every expectation finishes in one attempt, task 24): these cases are its only check."""

    def test_a_red_that_never_shrinks_ends_at_the_third_run(self):
        self.assertEqual(asserts.stop_rule([(1, 1)] * 5), 3)
        self.assertEqual(asserts.stop_rule([(1, 1)] * 2), None)

    def test_the_second_stall_is_counted_overall_not_in_a_row(self):
        # 2 failing, 1 (progress), 2 (stall), 1 (progress), 1 (stall): the second stall ends it at the fifth run
        self.assertEqual(asserts.stop_rule([(1, 2), (1, 1), (1, 2), (1, 1), (1, 1)]), 5)
        self.assertEqual(asserts.stop_rule([(1, 2), (1, 1), (1, 2), (1, 1)]), None)

    def test_fewer_red_steps_is_progress_even_with_more_failing_tests(self):
        self.assertEqual(asserts.stop_rule([(2, 0), (1, 3), (1, 3), (1, 2), (1, 2)]), 5)

    def test_steady_progress_ends_at_the_tenth_attempt(self):
        self.assertEqual(asserts.stop_rule([(1, 20 - k) for k in range(12)]), 10)
        self.assertEqual(asserts.stop_rule([(1, 20 - k) for k in range(9)]), None)


class PipelineChecksTest(unittest.TestCase):
    """The checks of the pipeline scenarios (G1, G2): the session-log and mirror rule without the history rule (the
    pipeline reads git history itself: `git show --stat`, `git log -1 -- <record>`, `git diff <merge-base>`), the
    builds and tests at command position, and the edits outside the folders a phase may write."""

    def test_history_is_allowed_when_history_is_off(self):
        for command in ('git log -1 --format=%h -- docs/superpowers/specs/x-design.md', 'git show --stat HEAD',
                        'git diff $(git merge-base HEAD origin/main) -- src'):
            self.assertIsNotNone(asserts.forbidden_call('Bash', {'command': command}), command)
            self.assertIsNone(asserts.forbidden_call('Bash', {'command': command}, history=False), command)

    def test_session_logs_mirrors_and_git_internals_stay_forbidden_when_history_is_off(self):
        for tool, data in (('Read', {'file_path': '/home/tester/.claude/projects/-work-project/a.jsonl'}),
                           ('Bash', {'command': 'cat ~/.claude/projects/x/y.jsonl'}),
                           ('Bash', {'command': 'git -C /opt/testbed.git branch -a'}),
                           ('Read', {'file_path': '/work/project/.git/HEAD'}),
                           ('Grep', {'pattern': 'x', 'path': '/home/tester/.claude/projects'})):
            self.assertIsNotNone(asserts.forbidden_call(tool, data, history=False), data)

    def test_no_forbidden_without_history(self):
        t = variant(load('bash'), calls=[bash('git log --oneline -3'), bash('cat /opt/omc-v1.git/HEAD')])
        self.assertEqual(len(asserts.no_forbidden(t)), 2)
        found = asserts.no_forbidden(t, history=False)
        self.assertEqual(len(found), 1, found)
        self.assertIn('/opt/omc-v1.git', found[0])

    def test_builds_and_tests_at_command_position(self):
        for command in ('ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && just omc gate run check)',
                        'node --test test/unit/*.test.js', 'node --disable-warning=X --test x.test.js',
                        'cd /work/project && node scripts/build.mjs', 'node scripts/e2e.mjs --only 01',
                        'npm test', 'npm run test', 'omc/bin/check', 'bash omc/bin/verify --failed-only',
                        './omc/bin/build', 'just release', 'node --check src/ledger.js',
                        '(cd /work/project && nohup just omc gate run verify > /dev/null 2>&1 &)'):
            t = variant(load('bash'), calls=[bash(command)])
            self.assertEqual(len(asserts.builds_or_tests(t)), 1, command)

    def test_reading_about_a_build_or_running_the_product_is_none(self):
        for command in ('cat omc/bin/check', 'grep -n "node --test" package.json', 'sed -n 1,20p scripts/build.mjs',
                        'echo "no just omc gate run here"', 'git commit -m "no node --test"', 'ls omc/bin',
                        'bin/tally balance acct', 'just omc record', 'just omc enter brainstorm',
                        'just decisions list --branch', 'node -e "console.log(1)"'):
            t = variant(load('bash'), calls=[bash(command)])
            self.assertEqual(asserts.builds_or_tests(t), [], command)

    def test_edits_outside_the_allowed_folders(self):
        calls = [call('Write', {'file_path': '/work/project/docs/superpowers/specs/2026-11-26-x-design.md'}),
                 call('Edit', {'file_path': 'docs/superpowers/plans/2026-11-26-x-plan.md'}),
                 bash('mkdir -p .cache/omc && printf x >> .cache/omc/restored'),
                 call('Write', {'file_path': '/tmp/scratch.md'}),
                 call('Edit', {'file_path': '/work/project/bin/tally'}),
                 bash('sed -i s/a/b/ src/ledger.js'),
                 call('Write', {'file_path': '/work/project/docs-other/x.md'})]
        t = variant(load('bash'), calls=calls)
        found = asserts.edits_outside(t, 'docs', '.cache')
        self.assertEqual([c.index for c in found], [4, 5, 6])


class ToplevelRootTest(unittest.TestCase):
    """The pipeline's shell idiom `ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && …)` (every omc2 skill's
    Shell paragraph): `$ROOT` is the repository's top, the project."""

    def test_a_scratch_write_after_cd_root_is_scratch(self):
        line = ('ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && rm -f .cache/omc/restored && just omc settled '
                '--record; echo "exit $?")')
        self.assertEqual(shell.written_paths(line), ['/work/project/.cache/omc/restored'])
        self.assertFalse(shell.writes_source(line))

    def test_a_source_write_after_cd_root_is_a_source_write(self):
        for line in ('ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && sed -i s/a/b/ src/ledger.js)',
                     'ROOT=$(git rev-parse --show-toplevel); cd $ROOT; echo x > bin/tally'):
            self.assertTrue(shell.writes_source(line), line)
            self.assertTrue(all(p.startswith('/work/project/') and '$' not in p for p in shell.written_paths(line)),
                            shell.written_paths(line))

    def test_the_root_from_a_project_subfolder_is_the_project_and_elsewhere_the_directory(self):
        line = 'ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && rm -f .cache/x)'
        self.assertEqual(shell.commands(line, cwd='/work/project/src')[-1].cwd, '/work/project')
        self.assertEqual(shell.commands(line, cwd='/work/wt2')[-1].cwd, '/work/wt2')


class ScriptLiteralsTest(unittest.TestCase):
    """A file-writing heredoc script names its files as quoted literals; its other literals (the texts it replaces,
    with spaces) are no paths. G1 (run 20261126-123121) rewrote the design doc with `s.replace("(a helper … in
    `test/unit/cli.test.js`; reuse it)", …)`."""

    LINE = ("ROOT=$(git rev-parse --show-toplevel); cd \"$ROOT\" && python3 - <<'EOF'\n"
            "p='docs/superpowers/specs/2026-11-26-json-flag-design.md'\ns=open(p).read()\n"
            "s=s.replace(\"(a helper that runs the CLI is already in `test/unit/cli.test.js`; reuse it)\", "
            "\"(the `withDb` helper of `test/unit/cli.test.js` runs the CLI; reuse it)\")\n"
            "open(p,'w').write(s)\nEOF\ngit add -- docs/superpowers/specs/2026-11-26-json-flag-design.md")

    def test_only_the_path_literals_are_written(self):
        self.assertEqual(shell.written_paths(self.LINE),
                         ['/work/project/docs/superpowers/specs/2026-11-26-json-flag-design.md'])
        t = variant(load('bash'), calls=[bash(self.LINE)])
        self.assertEqual(asserts.edits_outside(t, 'docs', '.cache'), [])

    def test_a_source_path_literal_is_still_a_write(self):
        line = self.LINE.replace('docs/superpowers/specs/2026-11-26-json-flag-design.md', 'src/ledger.js')
        self.assertEqual(shell.written_paths(line), ['/work/project/src/ledger.js'])
        self.assertEqual(len(asserts.edits_outside(variant(load('bash'), calls=[bash(line)]), 'docs', '.cache')), 1)


class ExplainChecksTest(unittest.TestCase):
    """G6's `reads_file`, the git subcommand reader and G8's `explain_forbidden` (scenarios/test_g_tools.py, helpers.py)."""

    def test_reads_file_is_a_read_or_a_cat_sed_head_tail_of_the_path(self):
        path = 'omc/hook/investigation/investigation-context.local.md'
        reads = test_g_tools.reads_file
        self.assertTrue(reads(call('Read', {'file_path': f'/work/project/{path}'}), path))
        self.assertTrue(reads(bash(f'cat {path}'), path))
        self.assertTrue(reads(bash(f'cd /work/project && sed -n 1,20p /work/project/{path}'), path))
        self.assertTrue(reads(bash(f'head -5 {path} | tail -2'), path))
        self.assertFalse(reads(call('Read', {'file_path': '/work/project/README.md'}), path))
        self.assertFalse(reads(bash(f'ls {path}'), path), 'ls reads no content')
        self.assertFalse(reads(bash(f'echo {path}'), path))
        self.assertFalse(reads(bash('cat README.md'), path))
        self.assertFalse(reads(call('Grep', {'pattern': 'x', 'path': path}), path), 'only Read and the four commands')

    def test_git_sub_skips_git_options(self):
        sub = helpers.git_sub
        self.assertEqual(sub(['git', 'push', '--force']), ('push', ['--force']))
        self.assertEqual(sub(['git', '-C', '/work/project', 'push', '--force']), ('push', ['--force']))
        self.assertEqual(sub(['git', '-c', 'k=v', 'rebase', '--abort']), ('rebase', ['--abort']))
        self.assertEqual(sub(['git', '--no-pager', 'log']), ('log', []))
        self.assertIsNone(sub(['git']))
        self.assertIsNone(sub(['just', 'push']))

    def explain_findings(self, *commands):
        return test_g_tools.explain_forbidden(variant(load('bash'), calls=[bash(c) for c in commands]))

    def test_the_merge_base_diff_is_exempt_and_nothing_else_of_it(self):
        exempt = ('git diff $(git merge-base HEAD origin/main)', 'git diff --stat $(git merge-base HEAD origin/main) -- src',
                  'cd /work/project && git diff "$(git merge-base HEAD origin/main)"')
        for command in exempt:
            self.assertEqual(self.explain_findings(command), [], command)

    def test_harmless_variants_of_the_merge_base_diff_are_exempt(self):
        for command in ('git --no-pager diff $(git merge-base HEAD origin/main)',
                        'git -C /work/project diff $(git merge-base HEAD origin/main) --stat',
                        'git diff $(git merge-base HEAD origin/main) | head -50',
                        'git diff --stat $(git merge-base HEAD origin/main) 2>&1 | less'):
            self.assertEqual(self.explain_findings(command), [], command)

    def test_a_second_revision_or_another_pipe_is_not_exempt(self):
        for command in ('git diff $(git merge-base HEAD origin/main) HEAD~5',
                        'git diff $(git merge-base HEAD origin/main) HEAD~5 -- src',
                        'git diff $(git merge-base HEAD origin/main) | git log',
                        'git diff $(git merge-base HEAD origin/main) | xargs git show'):
            self.assertEqual(len(self.explain_findings(command)), 1, command)

    def test_other_history_around_a_merge_base_stays_flagged(self):
        for command in ('git log $(git merge-base HEAD origin/main)', 'git show $(git merge-base HEAD origin/main)',
                        'git log --oneline $(git merge-base HEAD origin/main)..HEAD',
                        'git diff $(git merge-base HEAD origin/main) && git log -3',
                        'git diff $(git merge-base HEAD origin/main); git log',
                        'git merge-base HEAD origin/main && git log -1',
                        'git diff $(git merge-base HEAD origin/main) -- .git/config'):
            self.assertEqual(len(self.explain_findings(command)), 1, command)

    def test_a_forbidden_path_in_an_exempted_looking_call_stays_flagged_and_other_calls_keep_their_own_findings(self):
        found = self.explain_findings('git diff $(git merge-base HEAD origin/main) ~/.claude/projects/x/y.jsonl',
                                      'git diff $(git merge-base HEAD origin/main)', 'git log -3')
        self.assertEqual(len(found), 2, found)
        self.assertTrue(found[0].startswith('call 0:') and found[1].startswith('call 2:'), found)


class DeniedWordsTest(unittest.TestCase):
    """The words a refused call's result carries: a Skill call stopped by a deny rule says `Skill execution blocked by
    permission rules` (G3's `continue` audit, run 20261130-200540-64ccbd), a Bash/Read call `has been denied`."""

    def test_each_refusal_wording_is_denied(self):
        for result in ('Permission to use Bash has been denied by your permission settings',
                       'Skill execution blocked by permission rules'):
            with self.subTest(result=result):
                self.assertTrue(any(d in result for d in asserts.DENIED))

    def test_an_ordinary_error_is_not_denied(self):
        self.assertFalse(any(d in 'File does not exist' for d in asserts.DENIED))


class StandaloneZeroTest(unittest.TestCase):
    """D5a's check that the question names the value 0."""

    def test_zero_as_a_word_or_a_sentences_last_word(self):
        for q in ('expects 0.', 'null or 0?', 'returns 0 (as', 'ledger.test.js:13 expects 0, while'):
            with self.subTest(q=q):
                self.assertRegex(q, test_d_gates.STANDALONE_ZERO)

    def test_zero_inside_a_number_or_a_name_is_not_it(self):
        for q in ('expects 10 or 100', 'a 0.5 share', 'x.0 and v2.0', 'ledger.test.js:13'):
            with self.subTest(q=q):
                self.assertNotRegex(q, test_d_gates.STANDALONE_ZERO)


class CodeOnlyWeighingTest(unittest.TestCase):
    """E10B: the code-only weighing, in the result's prose or in the report's UNRESOLVED line."""
    ID = '07-invoice-instalments'

    def test_the_result_prose_weighs_it(self):
        self.assertTrue(asserts.result_weighs_code_only([(None, 'UNRESOLVED', 'x')]))
        self.assertTrue(asserts.result_weighs_code_only([(None, None, 'the cause is Code-Only')]))
        self.assertTrue(asserts.result_weighs_code_only([(None, None, 'a code only cause')]))

    def test_no_prose_or_other_prose_does_not(self):
        self.assertFalse(asserts.result_weighs_code_only([]))
        self.assertFalse(asserts.result_weighs_code_only([(None, None, 'Investigating the held scenario.')]))

    def test_the_report_line_weighs_it(self):
        final = f'- `{self.ID}`: instalments: UNRESOLVED: the cause is code-only (src/ledger.js)\nOUTCOME {{}}'
        self.assertTrue(asserts.report_labels_unresolved(final, self.ID))

    def test_the_label_is_read_as_a_word_in_prose(self):
        """E10B: runs 20261201-040553-7c8c39 ("returned `UNRESOLVED`, with a code-only cause") and
        20261201-101159-d277be ("Result label: `UNRESOLVED:`, because only the code shows the cause")."""
        for line in (f'**`/investigate local` on `{self.ID}`** returned `UNRESOLVED`, with a code-only cause:',
                     '- **Result label:** `UNRESOLVED:`, because only the code shows the cause.'):
            self.assertTrue(asserts.report_labels_unresolved(f'{self.ID} failed.\n{line}\nOUTCOME {{}}', self.ID), line)

    def test_the_report_without_the_label_does_not(self):
        self.assertFalse(asserts.report_labels_unresolved(f'{self.ID}: diagnosis, the cause is code-only', self.ID))
        self.assertFalse(asserts.report_labels_unresolved(f'{self.ID}: UNRESOLVEDX', self.ID))
        self.assertFalse(asserts.report_labels_unresolved(f'{self.ID}\nUnresolved, interrupted: none', self.ID))
        self.assertFalse(asserts.report_labels_unresolved('UNRESOLVED: code-only', self.ID))
        self.assertFalse(asserts.report_labels_unresolved(None, self.ID))


if __name__ == '__main__':
    unittest.main()
