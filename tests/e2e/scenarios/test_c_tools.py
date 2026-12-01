"""C: omc2's shell tools: `just design` and `just investigate` (C1, C2, which start a session) on a stub session, and
the gate runner `just omc gate` (C3), the cheap verbs `just omc lint`, `models`, `handoff`, `todos` with the
decisions process dormant (C4), and `just omc rebase` with a log conflict settled by `just decisions resolve` (C5).
C5 builds its fixture in the container (docs/NOTES.md and the log on main, origin/main moved from a second clone).

The `claude` shim (tests/e2e/shims/claude, installed as /opt/shims/claude and put first on PATH inside each command)
answers the slug call `claude -p` and records every other call as one JSON line in /tmp/shim-claude.log, starting
nothing. Both tools end by exec'ing the interactive shell of `$SHELL` (here bash: `bash --rcfile <rc> -i`) whose rc
file runs the session command; the container has no tty and `docker exec` gives the shell no stdin, so bash runs the
rc file (the shim), reads end-of-file and exits with the shim's status. No pty is needed.

GitNexus (installed and refreshed by both tools, never refusing a start) would clone and build its fork from GitHub:
t0 has no network use besides the image build, so its origin is rewritten (`url.<path>.insteadOf`, for these commands
only) to a path that does not exist, and the start goes on past `[failed]` and `GitNexus is stale`, as documented."""
import json
import os
import re
import shlex
import sys
import textwrap
import time
import unittest

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness.container import PROJECT, Scenario, apply_overlay, install_omc  # noqa: E402
from scenarios.helpers import TEARDOWN, eventually, leftovers, processes, runner_of  # noqa: E402

SHIM_SRC = os.path.join(EH, 'shims', 'claude')
SHIM = '/opt/shims/claude'
SHIM_LOG = '/tmp/shim-claude.log'
SLUG = 'add-json-flag-to-report'  # the shim's default answer
GITNEXUS_ORIGIN = 'https://github.com/chris-husse/GitNexus.git'  # the overlay's gitnexus.origin
# Prefix of every stubbed command: the shim first on PATH, bash the launch shell, GitNexus's origin unreachable
STUB = ('export PATH=/opt/shims:$PATH SHELL=/bin/bash GIT_CONFIG_COUNT=1 '
        f'GIT_CONFIG_KEY_0=url./nonexistent/gitnexus.git.insteadOf GIT_CONFIG_VALUE_0={GITNEXUS_ORIGIN}; ')
OTHER = '/tmp/other'  # a second clone of the origin, which moves origin/main behind the primary's back
INVESTIGATIONS = '/work/investigations'
PROD_HOOK = 'omc/hook/investigation/investigation-context.prod.md'


def install_shims(c):
    """The `claude` shim at /opt/shims/claude, mode 0755."""
    with open(SHIM_SRC, 'rb') as f:
        c.put_bytes(SHIM, f.read())
    c.exec(['chmod', '0755', SHIM])


def prepare(c):
    """omc installed with the testbed's project definition, committed, main pushed (the primary in sync with
    origin), and the shim in place."""
    install_omc(c)
    apply_overlay(c)
    c.exec('git push -q origin main')
    install_shims(c)


def stubbed(c, command, *, slug=None, timeout=240):
    """`command` with the shim, its Result (never checked)."""
    prefix = STUB + (f'export SHIM_SLUG={slug}; ' if slug else '')
    return c.exec(prefix + command, check=False, timeout=timeout)


def shim_calls(c):
    """The session calls the shim recorded, oldest first."""
    if not c.exists(SHIM_LOG):
        return []
    return [json.loads(line) for line in c.get(SHIM_LOG).splitlines() if line.strip()]


def worktrees(c):
    """{branch: path} of the primary's worktrees (`git worktree list --porcelain`)."""
    found, path = {}, None
    for line in c.exec('git worktree list --porcelain').out.splitlines():
        if line.startswith('worktree '):
            path = line[len('worktree '):]
        elif line.startswith('branch refs/heads/'):
            found[line[len('branch refs/heads/'):]] = path
    return found


def sha(c, ref, cwd=PROJECT):
    return c.exec(['git', 'rev-parse', '--verify', f'{ref}^{{commit}}'], cwd=cwd).out.strip()


def push_from_other(c, name):
    """A commit `name` pushed to origin/main from the second clone (cloned on first use)."""
    if not c.exists(OTHER):
        c.exec(f'git clone -q /srv/origin.git {OTHER}', cwd='/work')
    c.exec(f'git pull -q --ff-only && echo {name} > {name}.txt && git add {name}.txt && git commit -q -m {name} '
           f'&& git push -q origin main', cwd=OTHER)


GATES = '.cache/omc/gates'
GATE = 'omc/bin/check'  # the fast gate the overlay defines, replaced by the C3 cases
GATE_TIMES = '/tmp/gate-times'
PASSES = '.cache/omc/passes/check'  # `<HEAD sha>.json` per recorded pass of the gate (done.py)
GATE_PROCESSES = ('omc/bin/check', 'omc/tools/omc.py', 'omc gate run', 'sleep 31', 'sleep 120')
def reap(c):
    """Every process of a gate run killed (the `just`, the runner, the gate script and its sleeps, SIGKILL); the
    gate files of the project and the machine's slot registry removed."""
    pids = [str(p[0]) for p in leftovers(c, *GATE_PROCESSES)]
    if pids:
        c.exec(['bash', '-c', 'kill -9 "$@" 2>/dev/null; true', '_', *pids])
        eventually('the gate processes are gone', lambda: not leftovers(c, *GATE_PROCESSES), wait=TEARDOWN)
    c.exec(f'rm -rf {GATES} .cache/omc/passes "$HOME/.cache/omc/gates" {GATE_TIMES}')


def set_gate(c, body):
    """omc/bin/check replaced (working tree) by a bash script `body`."""
    c.put(GATE, '#!/usr/bin/env bash\n' + textwrap.dedent(body))
    c.exec(['chmod', '0755', GATE])


def set_config(c, **gates):
    """`concurrency` and `silence` of omc/config.yaml for the gate `check`: a dict per key, `{'check': n}`. The
    overlay's concurrency block is replaced, a silence block appended (the overlay has it commented out)."""
    for key, limits in gates.items():
        for gate, n in limits.items():
            if key == 'concurrency':
                c.exec(['sed', '-i', '-E', f's/^(  {gate}:) [0-9]+/\\1 {n}/', 'omc/config.yaml'])
            else:
                c.exec(f"printf '{key}:\\n  {gate}: {n}\\n' >> omc/config.yaml")


def exit_file(c, gate='check'):
    path = f'{GATES}/{gate}.exit'
    return c.get(path) if c.exists(path) else None


def times_of(c):
    """{pid: {'start': t, 'end': t}} of the lines `<start|end> <pid> <epoch>` of the slow gate."""
    found = {}
    for line in c.get(GATE_TIMES).splitlines():
        what, pid, at = line.split()
        found.setdefault(pid, {})[what] = float(at)
    return found


def fenced(text, needle):
    """The first fenced bash block of a skill `text` holding `needle`, stripped."""
    return next(b.strip() for b in re.findall(r'```bash\n(.*?)```', text, re.S) if needle in b)


def terminal_start_and_stop(c, skill_text, gate_pattern='sleep 120'):
    """Run a gate terminal's own literal start command (the block with `echo $!`, `<root>` the project) and its
    runner resolver (the block with `pgrep -P`, `<pid>` the printed line, retried for up to ten seconds until it prints
    another pid, as the terminal says); then `kill <runner pid>`. Returns (printed pid, runner (pid, ppid, args) or
    None, exit code or None). The start runs under `setsid` with its output in a file, so the exec neither waits on a
    background child's pipe nor shares its process group; the command itself is the terminal's, verbatim."""
    start = fenced(skill_text, 'echo $!').replace('<root>', PROJECT)
    resolver = fenced(skill_text, 'pgrep -P')
    c.put('/tmp/start.sh', start + '\n')
    printed = int(c.exec('setsid bash /tmp/start.sh >/tmp/start.out 2>/dev/null; cat /tmp/start.out').out)
    eventually('the gate script runs', lambda: leftovers(c, gate_pattern))

    def resolved():
        got = int(c.exec(['bash', '-c', resolver.replace('<pid>', str(printed))]).out)
        return got if got != printed else None
    try:
        pid = eventually('the resolver prints a pid other than the printed one', resolved, wait=10)
    except AssertionError:
        return printed, None, None
    runner = next((p for p in processes(c) if p[0] == pid), None)
    c.exec(f'kill {pid}')
    code = eventually('the exit file', lambda: exit_file(c), wait=10)
    return printed, runner, code


class Tools(Scenario):
    TIER = 't0'

    def assertRefused(self, r, cause):
        self.assertEqual(r.code, 2, r)
        self.assertIn(cause, r.err, r)

    def test_C1_design(self):
        """`just design` cuts feature/<slug> from origin/main in a worktree and seeds /omc2:brainstorm there; refused
        on a dirty primary, one off main and one diverged from origin (a primary only behind is pulled first); two
        starts at once both end in their own worktrees."""
        with self.container('main') as c:
            prepare(c)
            r = stubbed(c, 'just design "add a json flag"')
            self.assertEqual(r.code, 0, r)
            self.assertIn('→ session: starting bash on claude "/omc2:brainstorm .cache/omc/brief.md"', r.err)
            trees = worktrees(c)
            branch = f'feature/{SLUG}'
            self.assertIn(branch, trees, trees)
            path = trees[branch]
            self.assertNotEqual(path, PROJECT)
            origin_main = sha(c, 'origin/main')
            self.assertEqual(c.exec(['git', 'merge-base', branch, 'origin/main']).out.strip(), origin_main)
            self.assertEqual(sha(c, branch), origin_main, 'a fresh branch: cut at origin/main, nothing on it')
            self.assertEqual(c.get(f'{path}/.cache/omc/brief.md'), 'add a json flag\n')
            calls = shim_calls(c)
            self.assertEqual(len(calls), 1, calls)
            self.assertTrue(calls[0]['argv'][-1].startswith('/omc2:brainstorm'), calls[0])
            self.assertEqual(calls[0]['argv'][:3], ['claude', '-n', SLUG], calls[0])
            self.assertEqual(calls[0]['cwd'], path)
            self.assertEqual(calls[0]['env'], {'OMC_PROVIDER': 'claude'})

            def refused(cause, slug):
                before = worktrees(c)
                r = stubbed(c, 'just design "a refused start"', slug=slug)
                self.assertRefused(r, cause)
                self.assertEqual(worktrees(c), before, 'no worktree for a refused start')
                self.assertNotIn(f'feature/{slug}', c.exec('git branch --list').out)
                self.assertEqual(len(shim_calls(c)), 1, 'no session for a refused start')

            # dirty: a tracked change (untracked files do not count, design.py's check_primary)
            c.exec('echo "a stray edit" >> README.md')
            refused('the primary checkout has changes: commit or stash them first', 'dirty-primary-start')
            c.exec('git checkout -q -- README.md')

            c.exec('git switch -q -c side')
            refused('the primary checkout is on side, not main', 'off-base-start')
            c.exec('git switch -q main')

            # diverged: a local commit, and another on origin
            c.exec('git commit -q --allow-empty -m "local only"')
            push_from_other(c, 'upstream-one')
            refused('the primary checkout has diverged from origin/main: 1 commits ahead, 1 behind',
                    'diverged-start')
            c.exec('git fetch -q origin && git reset -q --hard origin/main')

            # behind only: the recipe's shell pulls the primary, and the branch is cut from the new tip
            push_from_other(c, 'upstream-two')
            behind = sha(c, 'main', cwd=OTHER)
            self.assertNotEqual(sha(c, 'HEAD'), behind)
            r = stubbed(c, 'just design "start from behind"', slug='start-from-behind')
            self.assertEqual(r.code, 0, r)
            self.assertEqual(sha(c, 'HEAD'), behind, 'the primary was fast-forwarded')
            self.assertEqual(sha(c, 'feature/start-from-behind'), behind)

            # two starts at once: both wait in line on the primary's lock and end in their own worktrees
            out = c.exec(STUB + '(SHIM_SLUG=first-parallel-start just design "the first of two" >/tmp/d1.log 2>&1; '
                         'echo $? >/tmp/d1.rc) & '
                         '(SHIM_SLUG=second-parallel-start just design "the second of two" >/tmp/d2.log 2>&1; '
                         'echo $? >/tmp/d2.rc) & wait; cat /tmp/d1.rc /tmp/d2.rc', timeout=300)
            logs = c.get('/tmp/d1.log') + c.get('/tmp/d2.log')
            self.assertEqual(out.out.split(), ['0', '0'], logs)
            trees = worktrees(c)
            first, second = trees.get('feature/first-parallel-start'), trees.get('feature/second-parallel-start')
            self.assertTrue(first and second and first != second, (trees, logs))
            self.assertEqual(logs.count('→ lock: released [ok]'), 2, logs)
            self.assertTrue(c.exists(f'{PROJECT}/.cache/omc/design.lock'))
            seeded = {call['cwd']: call['argv'][-1] for call in shim_calls(c)[-2:]}
            self.assertEqual(seeded, {first: '/omc2:brainstorm .cache/omc/brief.md',
                                      second: '/omc2:brainstorm .cache/omc/brief.md'})
            self.assertEqual({c.get(f'{first}/.cache/omc/brief.md'), c.get(f'{second}/.cache/omc/brief.md')},
                             {'the first of two\n', 'the second of two\n'})

    def test_C2_investigate(self):
        """`just investigate` seeds `/omc2:investigate prod <text>` in the primary with deny rules for Edit and Write
        and an empty ../investigations/<slug>-<YYYYMMDD-HHMMSS>/ beside it; refused on a dirty primary."""
        with self.container('main') as c:
            prepare(c)
            c.put(PROD_HOOK, '# Investigation context: prod\n\nThe testbed has no prod; this file only has to exist.\n')
            c.exec(f'git add {PROD_HOOK} && git commit -q -m "test: prod investigation context" '
                   '&& git push -q origin main')
            slug = 'why-balance-is-wrong'

            c.exec('echo "a stray edit" >> README.md')
            r = stubbed(c, 'just investigate "why is balance wrong"', slug=slug)
            self.assertRefused(r, 'the primary checkout has changes: commit or stash them first')
            self.assertFalse(c.exists(INVESTIGATIONS), 'no investigations folder for a refused start')
            self.assertEqual(shim_calls(c), [])
            c.exec('git checkout -q -- README.md')

            r = stubbed(c, 'just investigate "why is balance wrong"', slug=slug)
            self.assertEqual(r.code, 0, r)
            folders = c.exec(['ls', '-A', INVESTIGATIONS]).out.split()
            self.assertEqual(len(folders), 1, folders)
            self.assertRegex(folders[0], rf'^{slug}-\d{{8}}-\d{{6}}$')
            folder = f'{INVESTIGATIONS}/{folders[0]}'
            self.assertEqual(c.exec(['ls', '-A', folder]).out, '', 'created empty')
            calls = shim_calls(c)
            self.assertEqual(len(calls), 1, calls)
            argv = calls[0]['argv']
            self.assertEqual(argv[-1], '/omc2:investigate prod why is balance wrong')
            self.assertEqual(calls[0]['cwd'], PROJECT)
            self.assertEqual(calls[0]['env'], {'OMC_PROVIDER': 'claude'})
            self.assertEqual(argv[argv.index('--add-dir') + 1], folder)
            settings = json.loads(argv[argv.index('--settings') + 1])
            deny = settings['permissions']['deny']
            for tool in ('Edit', 'Write'):
                self.assertIn(f'{tool}(/{PROJECT}/**)', deny)
            self.assertFalse([d for d in deny if not re.match(r'^(Edit|Write|NotebookEdit)\(', d)], deny)
            self.assertEqual(worktrees(c), {'main': PROJECT}, 'no worktree')

    # ---- C3: the gate runner ---------------------------------------------------------------------------------------

    def test_C3_gate_runner(self):
        """`just omc gate run check` leaves its exit code and log under .cache/omc/gates and records a pass only for a
        full run of a clean tree (`gate passed`); `concurrency.check` bounds the runs at once on the machine; a gate
        silent for `silence.check` s ends with 124 and leaves no process; killing the runner ends the gate's group."""
        with self.container('main') as c:
            install_omc(c)
            apply_overlay(c)
            base = c.exec('git rev-parse HEAD').out.strip()

            def fresh():
                """The overlay's state again: tree, config and the gate as committed; no gate process left, no gate
                file (log, exit file, recorded pass) and no slot held."""
                reap(c)
                c.exec(f'git reset -q --hard {base} && git clean -fdq')

            def gate_run(*args, **kw):
                return c.exec('just omc gate run check ' + ' '.join(args), check=False, **kw)

            with self.subTest('files and pass'):
                fresh()
                r = gate_run(timeout=120)
                self.assertEqual(r.code, 0, r)
                self.assertEqual(exit_file(c), '0\n')
                log = c.get(f'{GATES}/check.log')
                self.assertIn('# pass 13', log, 'the overlay check: the unit tests ran')
                self.assertIn('# fail 0', log)
                self.assertIn('# pass 13', r.out, 'the output streamed too')
                p = c.exec('just omc gate passed check', check=False)
                self.assertEqual((p.code, p.out.strip()), (0, f'passed: run at {base[:8]}'), p)
                self.assertTrue(c.exists(f'{PASSES}/{base}.json'), 'a full run of a clean tree records its pass')

                c.exec('echo >> README.md')  # a tracked file changed: the pass no longer holds
                p = c.exec('just omc gate passed check', check=False)
                self.assertEqual(p.code, 1, p)
                self.assertIn('does not hold: README.md', p.out)
                c.exec('git checkout -q -- README.md')
                self.assertEqual(c.exec('just omc gate passed check', check=False).code, 0)

            with self.subTest('a failing gate records no pass'):
                # committed (a clean tree), so that only the failure can keep a pass from being recorded
                fresh()
                set_gate(c, 'echo failing gate\nexit 3\n')
                c.exec('git commit -q -am "test: failing gate"')
                head = c.exec('git rev-parse HEAD').out.strip()
                r = gate_run()
                self.assertEqual(r.code, 3, r)
                self.assertEqual(exit_file(c), '3\n')
                self.assertIn('failing gate', c.get(f'{GATES}/check.log'))
                self.assertFalse(c.exists(f'{PASSES}/{head}.json'), 'no pass record of a failed run')
                p = c.exec('just omc gate passed check', check=False)
                self.assertEqual(p.code, 1, p)
                self.assertIn('not passed', p.out)

            with self.subTest('a green run of a dirty tree records no pass'):
                fresh()
                self.assertFalse(c.exists(f'{PASSES}'), 'no pass recorded yet')
                c.exec('echo >> README.md')  # a tracked file: the tree is dirty during the run
                r = gate_run()
                self.assertEqual((r.code, exit_file(c)), (0, '0\n'), r)
                self.assertIn('# pass 13', c.get(f'{GATES}/check.log'), 'the real gate ran green')
                self.assertEqual(c.exec(f'ls -A {PASSES} 2>/dev/null; true').out, '', 'no pass record of a dirty run')
                self.assertEqual(c.exec('just omc gate passed check', check=False).code, 1, 'still dirty')
                c.exec('git checkout -q -- README.md')  # clean again, at the very commit the run started at
                p = c.exec('just omc gate passed check', check=False)
                self.assertEqual(p.code, 1, p)
                self.assertIn('not passed', p.out)

            def two_runs(limit):
                """Two runs of a 4 s gate started together under `concurrency.check: limit`; their start and end
                times ordered by start, and the two logs."""
                fresh()
                set_gate(c, f'''
                    echo "start $$ $(date +%s.%N)" >> {GATE_TIMES}
                    echo running
                    sleep 4
                    echo "end $$ $(date +%s.%N)" >> {GATE_TIMES}
                ''')
                c.exec('git commit -q -am "test: slow gate"')
                set_config(c, concurrency={'check': limit})
                c.exec('git commit -q --allow-empty -am "test: concurrency"')  # the overlay's own limit is 2: no change
                c.exec('(just omc gate run check >/tmp/g1.log 2>&1 & just omc gate run check >/tmp/g2.log 2>&1 & wait)',
                       timeout=60)
                times = sorted(times_of(c).values(), key=lambda t: t['start'])
                self.assertEqual(len(times), 2, times)
                self.assertTrue(all('end' in t for t in times), times)
                return times, c.get('/tmp/g1.log') + c.get('/tmp/g2.log')

            with self.subTest('concurrency 1 serialises'):
                (first, second), logs = two_runs(1)
                self.assertGreaterEqual(second['start'], first['end'], (first, second))
                self.assertIn('max concurrency of check reached (1 of 1 running', logs)

            with self.subTest('concurrency 2 overlaps'):
                (first, second), logs = two_runs(2)
                self.assertNotIn('max concurrency', logs, 'no run waited for a slot')
                self.assertLess(second['start'], first['end'], (first, second))

            with self.subTest('silence kills'):
                fresh()
                set_gate(c, 'echo about to go quiet\nsleep 31\n')
                set_config(c, silence={'check': 2})
                begun = time.monotonic()
                r = gate_run(timeout=60)
                took = time.monotonic() - begun
                self.assertEqual(r.code, 124, r)
                self.assertEqual(exit_file(c), '124\n')
                self.assertLess(took, 10, f'ended by the silence limit of 2 s, not by the gate: {took:.1f} s')
                log = c.get(f'{GATES}/check.log')
                self.assertIn('about to go quiet', log)
                self.assertTrue(log.endswith('no output for 2 s: killed\n'), log)
                self.assertEqual(leftovers(c, GATE, 'sleep 31'), [], 'no process of the gate remains')

            with self.subTest('cancel'):
                fresh()
                set_gate(c, 'echo gate started\nsleep 120\n')
                try:
                    just_pid = int(c.exec('setsid nohup just omc gate run check >/dev/null 2>&1 & echo $!').out)
                    eventually('the gate script runs', lambda: leftovers(c, 'sleep 120'))
                    runner = eventually('the runner is a descendant of just', lambda: runner_of(c, just_pid))
                    self.assertIn('omc/tools/omc.py', runner[2], runner)
                    self.assertIn('gate run check', runner[2], runner)
                    self.assertIsNone(exit_file(c), 'still running')
                    self.assertIn('gate started', c.get(f'{GATES}/check.log'))
                    self.assertTrue(leftovers(c, GATE), 'the gate script runs')
                    c.exec(f'kill {runner[0]}')
                    eventually('the gate script and its sleep are gone', lambda: not leftovers(c, GATE, 'sleep 120'),
                               wait=TEARDOWN)
                    code = eventually('the exit file', lambda: exit_file(c), wait=TEARDOWN)
                    self.assertEqual(code, '143\n', 'a stop: 128 + SIGTERM, as the check terminal documents')
                    eventually('just and the runner are gone',
                               lambda: not [p for p in processes(c) if p[0] in (just_pid, runner[0])], wait=TEARDOWN)
                finally:
                    reap(c)  # a failure before the kill must not leave `sleep 120` and the runner going

            with self.subTest("the check terminal's own start and resolver find the runner, and its kill stops it"):
                fresh()
                set_gate(c, 'echo gate started\nsleep 120\n')
                try:
                    printed, runner, code = terminal_start_and_stop(c, c.get('omc/terminals/check/SKILL.md'))
                    just = next((p for p in processes(c) if p[0] == printed), None)
                    self.assertIsNotNone(runner, f'the resolver never got past the printed pid {printed} ({just})')
                    self.assertIn('omc/tools/omc.py', runner[2], runner)
                    self.assertIn('gate run check', runner[2], runner)
                    self.assertEqual(code, '143\n', 'the kill of the resolved runner stopped the run')
                    eventually('the gate script and its sleep are gone', lambda: not leftovers(c, GATE, 'sleep 120'),
                               wait=TEARDOWN)
                finally:
                    reap(c)
            fresh()

    # ---- C4: lint, config, handoff, todos, dormant decisions ------------------------------------------------------

    def test_C4_lint_config_todos(self):
        """`just omc lint` is OK on the installed tree and names a broken terminal and verb of a copy; the config read
        through `models` and `handoff` (`continue`, `ask` with ask_for_provider_handoff: true, a refusal for a
        non-boolean); `todos` lists a brief under tasks/; with no decision log and `paths.protected: []` the decisions
        process is dormant: `just decisions check` and `just design-integrity-check` are silent, a writing verb
        refuses."""
        with self.container('main') as c:
            install_omc(c)
            apply_overlay(c)

            r = c.exec('just omc lint', check=False)
            self.assertEqual((r.code, r.out), (0, 'OK\n'), r)
            self.assertNotIn('PROBLEM', r.out + r.err)

            # a copy of the tree (omc/ and the justfile that imports omc/omc.just), its design skill broken twice
            c.exec(f'mkdir -p {LINT_COPY} && cp -a omc justfile {LINT_COPY}/')
            design = f'{LINT_COPY}/omc/pipeline/design/SKILL.md'
            n = len(c.get(design).split('\n'))  # the appended text starts on line n: the file ends with a newline
            c.exec(['bash', '-c', 'printf "%s\\n" "$2" "$3" >> "$1"', '_', design,
                    'Then ▣ `no-such-terminal` takes over.', 'Run `just omc frobnicate` first.'])
            r = c.exec(f'just omc lint --root {LINT_COPY}', check=False)
            self.assertEqual(r.code, 1, r)
            self.assertEqual(r.out.splitlines(), [
                f'PROBLEM: omc/pipeline/design/SKILL.md:{n}: terminal: ▣ no-such-terminal names no '
                'omc/terminals/no-such-terminal/SKILL.md',
                f'PROBLEM: omc/pipeline/design/SKILL.md:{n + 1}: verb: `just omc frobnicate` names no verb of '
                '`just omc`',
                '2 problems'], r)
            self.assertEqual(c.exec('just omc lint', check=False).out, 'OK\n', 'the project itself is untouched')

            r = c.exec('just omc models orchestrator', check=False)
            self.assertEqual((r.code, json.loads(r.out)), (0, {'role': 'orchestrator', 'model': 'opus', 'effort': ''}),
                             r)
            r = c.exec('just omc models simple', check=False)
            self.assertEqual(json.loads(r.out)['model'], 'sonnet', 'simple → the low tier, sonnet in the overlay')

            r = c.exec('just omc handoff', check=False)
            self.assertEqual((r.code, r.out), (0, 'continue\n'), r)
            # the plan says `stop`; omc.py, the unit test and the design/implement skills say `ask` (see the report)
            c.exec(['sed', '-i', 's/^ask_for_provider_handoff: false/ask_for_provider_handoff: true/', CONFIG])
            r = c.exec('just omc handoff', check=False)
            self.assertEqual((r.code, r.out), (0, 'ask\n'), r)
            c.exec(['sed', '-i', 's/^ask_for_provider_handoff: true/ask_for_provider_handoff: maybe/', CONFIG])
            r = c.exec('just omc handoff', check=False)
            self.assertEqual((r.code, r.out), (2, ''), r)
            self.assertIn('error: ', r.err)
            c.exec(f'git checkout -q -- {CONFIG}')

            r = c.exec('just omc todos', check=False)
            self.assertEqual((r.code, r.out), (1, 'no open work found\n'), r)
            c.put(BRIEF, '# Add a JSON flag to the report\n\nThe report prints text only (T9.3).\n')
            r = c.exec('just omc todos', check=False)
            self.assertEqual(r.code, 0, r)
            self.assertEqual(r.out.splitlines(), ['\t'.join(('tasks', 'T9.3', 'Add a JSON flag to the report', BRIEF,
                                                             f'just design {BRIEF}'))], r)
            items = json.loads(c.exec('just omc todos --json').out)
            self.assertEqual([(i['source'], i['path']) for i in items], [('tasks', BRIEF)])
            c.exec(f'rm -f {BRIEF}')

            # dormant: no paths.decision_log, paths.protected: []
            for recipe in ('decisions check', 'decisions guard', 'decisions pending', 'design-integrity-check'):
                r = c.exec(f'just {recipe}', check=False)
                self.assertEqual((r.code, r.out), (0, ''), (recipe, r))
                self.assertNotIn('error', r.err.lower(), (recipe, r))
                self.assertNotIn('PROBLEM', r.err, (recipe, r))
            r = c.exec('just decisions add-decision --title T --context C. --decision D.', check=False)
            self.assertEqual((r.code, r.out), (2, ''), r)
            self.assertIn('error: no decision log configured: set paths.decision_log in omc/config.yaml to enable '
                          'one', r.err)
            self.assertFalse(c.exists('docs/decision-log.md'), 'a refused write creates no log')

    # ---- C5: rebase and the log's conflict ------------------------------------------------------------------------

    def test_C5_rebase_conflicts(self):
        """`just omc rebase` stops (exit 3) at a conflict of docs/NOTES.md with origin/main, naming it and keeping the
        old merge-base in .cache/omc/impact; with a decision log configured, the log's conflict at that stop is settled
        by `just decisions resolve` (both sides' entries) while docs/NOTES.md stays unmerged and named by git; once the
        rebase is done, `just decisions renumber` gives the branch's entry the next id."""
        with self.container('main') as c:
            # the generator's own files (scenario patches, its protocol test) are no part of the project: they hold
            # fixtures that say `decision 3` of a log main never held, which `renumber` reads as main's bad references
            c.exec('git rm -rq scenarios scripts/build-branches.sh test/protocol/branches.test.js'
                   ' && git commit -q -m "remove the generator\'s files"')
            prepare(c)

            def from_other(script, message):
                """[script] run in the second clone, committed as [message] and pushed to origin/main."""
                if not c.exists(OTHER):
                    c.exec(f'git clone -q /srv/origin.git {OTHER}', cwd='/work')
                c.exec(f'git pull -q --ff-only && {script} && git add -A && git commit -q -m "{message}" '
                       '&& git push -q origin main', cwd=OTHER)

            def notes(line):
                c.put(NOTES, f'# Notes\n\n{line}\n\nThe end.\n')

            def unmerged():
                return c.exec('git diff --name-only --diff-filter=U').out.split()

            def rebase():
                r = c.exec('just omc rebase', check=False)
                return r, json.loads(r.out.strip().splitlines()[-1]) if r.out.strip() else None

            # main holds the notes; the branch and origin/main then edit the same line
            notes('The first note.')
            c.exec(f'git add {NOTES} && git commit -q -m "docs: notes" && git push -q origin main')
            fork = sha(c, 'HEAD')

            with self.subTest('a conflict stops the rebase, the file named'):
                c.exec('git switch -q -c feature/x')
                notes('The branch rewrote the first note.')
                c.exec('git commit -q -am "docs: the branch edits the note"')
                from_other(f"sed -i 's/^The first note.$/Main rewrote the first note./' {NOTES}",
                           'docs: main edits the note')
                r, verdict = rebase()
                self.assertEqual(r.code, 3, r)
                self.assertEqual(verdict, {'ok': False, 'conflicts': [NOTES], 'old_base': fork}, r)
                self.assertEqual(unmerged(), [NOTES])
                self.assertEqual(c.get(IMPACT).strip(), fork, 'the old merge-base is kept for the impact reading')
                self.assertTrue(c.exists('.git/rebase-merge'), 'the rebase is left paused, never aborted')
                # the log tool is dormant here (no paths.decision_log): resolve is silent and settles nothing
                d = c.exec('just decisions resolve', check=False)
                self.assertEqual((d.code, d.out), (0, ''), d)
                self.assertEqual(unmerged(), [NOTES])
                again = c.exec('just omc rebase', check=False)
                self.assertEqual(again.code, 2, again)
                self.assertIn('error: a rebase is in progress', again.err)
                c.exec('git rebase --abort && just omc impact --done && git switch -q main && git pull -q --ff-only')

            with self.subTest('the log conflict resolved, the other file still reported'):
                # the log configured and created on main; both sides then record their own decision 2
                c.exec(['sed', '-i', f's|^  # decision_log: {LOG}.*|  decision_log: {LOG}|', CONFIG])
                c.put(LOG, log_text(2, ONE))
                c.exec('git add -A && git commit -q -m "docs: a decision log" && git push -q origin main')
                fork = sha(c, 'HEAD')
                c.exec('git switch -q -c feature/y')
                notes('The branch rewrote the note again.')
                c.put(LOG, log_text(3, ONE, B2))
                c.exec('git commit -q -am "docs: the branch records its decision 2"')
                from_other(f"sed -i 's/^Main rewrote the first note.$/Main rewrote the note again./' {NOTES} && "
                           f"printf '%s' {shlex.quote(log_text(3, ONE, A2))} > {LOG}",
                           'docs: main records its decision 2')
                r, verdict = rebase()
                self.assertEqual(r.code, 3, r)
                self.assertEqual(verdict, {'ok': False, 'conflicts': [NOTES, LOG], 'old_base': fork}, r)

                d = c.exec('just decisions resolve', check=False)
                self.assertEqual(d.code, 0, d)
                self.assertEqual(d.out, "resolved: main's side 2 entries, the commit's own 1 (2); staged. Go on with "
                                        'the rebase (git rebase --continue); once it is done, just decisions renumber\n',
                                 d)
                self.assertEqual(c.get(LOG), log_text(3, ONE, A2, B2), "main's entries, then the branch's")
                self.assertEqual(unmerged(), [NOTES], 'only the log was settled')
                self.assertIn('<<<<<<<', c.get(NOTES))
                cont = c.exec('git -c core.editor=true rebase --continue', check=False)
                self.assertNotEqual(cont.code, 0, cont)
                self.assertIn(NOTES, cont.out + cont.err, 'git still names the unresolved file')

                # the owner settles the notes; the rebase ends; renumber gives the branch's entry the next id
                notes('The branch rewrote the note again.')
                c.exec(f'git add {NOTES} && git -c core.editor=true rebase --continue')
                self.assertEqual(c.exec(['git', 'merge-base', 'HEAD', 'origin/main']).out.strip(),
                                 sha(c, 'origin/main'))
                n = c.exec('just decisions renumber', check=False)
                self.assertEqual((n.code, n.out), (0, 'decision 2 is now 3\n1 entries renumbered\n'), n)
                self.assertEqual(c.get(LOG), log_text(4, ONE, A2, B2.replace('### 2 ', '### 3 ')))
                # omc's own skills and tests cite made-up ids (`decision 42`): never the project's references
                k = c.exec('just decisions check', check=False)
                self.assertEqual((k.code, k.out), (0, 'OK\n'), k)


LINT_COPY = '/tmp/lint-copy'
CONFIG = 'omc/config.yaml'
BRIEF = 'tasks/add-json-flag.md'
NOTES = 'docs/NOTES.md'
LOG = 'docs/decision-log.md'
IMPACT = '.cache/omc/impact'
# The decision log as the tool writes it (omc/tools/decisions/decision_log_fixtures.py: LOG_HEAD, entry, log_text)
LOG_HEAD = ('# Design decision log\n\n*Scratch space: decisions recorded and not yet carried through, trimmed once '
            'applied on main. Written only through `just decisions`. Next: 1*\n')


def entry(n, status, title, context, decision='Every incident carries a photo.'):
    return '\n'.join([f'### {n} {title}', '', f'**Context.** {context}', f'**Decision.** {decision}',
                      '**Automated.** false', f'**Status.** {status}']) + '\n'


def log_text(next_n, *entries):
    return LOG_HEAD.replace('Next: 1*', f'Next: {next_n}*') + ''.join('\n' + e for e in entries)


ONE = entry(1, 'recorded 2026-11-12 · applied 2026-11-12', 'One', 'One.')
A2 = entry(2, 'recorded 2026-11-12', 'Stock is counted twice', 'A.')
B2 = entry(2, 'recorded 2026-11-12', 'Incidents need a photo', 'B.')


if __name__ == '__main__':
    unittest.main()
