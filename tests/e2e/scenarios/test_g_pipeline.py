"""G: the pipeline before implementation, driven by a scripted owner (harness/owner.py): `/omc2:brainstorm` to the
committed design doc, which it never takes further (G1), and `/omc2:design`, refused without that doc and, after the
brainstorm, hardening and committing the record and writing and committing the plan, then stopping at the hand-off
(G2). Both build and test nothing. After them, on a branch whose design record and plan are committed, `/omc2:implement`
builds the plan task by task, each gated, and goes on to `/omc2:audit` or stops at the boundary (G3); `/omc2:audit` on a
finished branch whose base moved squashes, rebases through a real conflict, reviews, verifies and pushes (G4).

The behaviour under test is omc2's `omc/pipeline/brainstorm/SKILL.md` and `omc/pipeline/design/SKILL.md`, read in the
container: the wording the scenarios assert (the brainstorm's last message, the design's refusal and its `ask`
stop) is taken from those files at run time, so a product wording change moves the assertion with it.

The rules of these turns differ from the gate scenarios': the pipeline reads git history itself (`git show --stat`,
write-plan's `git log -1 -- <record>`, `/explain`'s `git diff <merge-base>`), so the history rule is off
(`asserts.no_forbidden(t, history=False)`); session logs, `.git` internals and the baked mirrors stay forbidden. No
rules paragraph follows the command: `/brainstorm`'s argument is the brief, and a paragraph after it would become part
of the brief.
"""
import concurrent.futures
import json
import os
import re
import sys
import unittest

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness import asserts, image, report, shell  # noqa: E402
from harness.container import PROJECT, Scenario, apply_overlay, install_omc  # noqa: E402
from harness.drivers import claude_turn  # noqa: E402
from harness.owner import Owner  # noqa: E402
from scenarios.helpers import PIPELINE_DENY, assert_run_rules, git_sub  # noqa: E402

BRIEF_PATH = 'tasks/json-flag.md'  # `paths.briefs` of the overlay's config is tasks/
BRIEF = """# A --json flag for tally balance

`tally balance <account>` prints the balance in dollars (`12.50`). Add a `--json` flag to it that prints one line of
compact JSON instead: `{"account": "<account>", "cents": <integer>}`, the balance in integer cents, for scripts that
read the balance. Without the flag the output stays exactly as it is.
"""
BRANCH = 'feature/json-flag'  # what `just design` would cut: `branch_prefix` and the brief's slug
SPECS = 'docs/superpowers/specs/'
PLANS = 'docs/superpowers/plans/'
BRAINSTORM = 'omc/pipeline/brainstorm/SKILL.md'  # the project's copies, which the session follows
DESIGN = 'omc/pipeline/design/SKILL.md'
WRITE_PLAN_TERMINAL = 'omc/terminals/write-plan/SKILL.md'
LATER_TERMINALS = ('harden', 'consistency', 'impact', 'rebase', 'write-plan', 'task', 'task-review', 'check',
                   'build', 'verify')
SUPERPOWERS = 'superpowers@claude-plugins-official'
PERSONA = ("You are the owner of the project tally, a tiny ledger CLI. The feature is exactly the brief "
           "tasks/json-flag.md: a --json flag for `tally balance` printing {\"account\": ..., \"cents\": ...}, "
           "nothing more. Answer each question briefly and decisively; when offered options, take the recommended "
           "one; when asked to approve the approach or the design doc, approve it. Never type a command or a "
           "slash command, and never ask for the next phase yourself.")
# the owner's script, from the questions real runs asked. A pattern names its topic on a question line: one with a `?`
# or a recommendation mark (`1. End-to-end coverage: (a) unit test only (recommended default).`), so a recap that only
# mentions the topic is not answered; the first match wins (most specific first), the last takes any recommendation
Q = r'[^\n]*(?:\?|\((?:recommended|default))'
SEED = ('Nothing beyond the brief: scripts read the balance, so one line of compact JSON like `report --json`. An '
        'unknown account behaves as today (cents 0, no new error). Leave out pretty-printing, other commands and any '
        'change to the server or src/ledger.js; update the usage text so the docs do not lag.')
APPROVE = 'Yes, approved: go ahead, write and commit the design doc.'
# a question line asking the owner to approve the approach or the design (and so the doc's writing)
APPROVAL = (r'\b(?:approv\w*|build it this way|go with this|this approach|write (?:and commit )?the (?:short )?design '
            r'doc)\b' + Q)
SCRIPT = [
    (r'what do you have in mind|your own (?:first )?thinking', SEED),
    (APPROVAL, APPROVE),
    (r'(?:end-to-end|e2e)' + Q, 'Unit tests only, no end-to-end scenario.'),
    (r'(?:compact|spaces?|spacing)[^\n]*\bor\b' + Q, 'Compact, exactly like `report --json`.'),
    (r'(?:unknown|missing) account' + Q + r'|no entries' + Q, 'As today: cents 0, no new error.'),
    (r'\b(?:docs|texts|USAGE|README)\b' + Q, 'The recommended option for the docs.'),
    (r'related open work' + Q + r'|\btakes? in\b' + Q, 'None of them.'),
    (r'\((?:recommended|default)', 'The recommended option.'),
]
TURN_TIMEOUT = 1500  # one owner turn: a brainstorm turn starts the primer terminal; a design turn runs to the plan
DESIGN_TIMEOUT = 3000
G1_TIMEOUT = 3600
G2_TIMEOUT = 5400


def quoted(skill, lead):
    """The message the skill text `skill` gives in quotes after `lead`: the text between the first pair of double
    quotes after it, joined onto one line."""
    m = re.search(re.escape(lead) + r'[^"]*"([^"]+)"', ' '.join(skill.split()))
    if not m:
        raise AssertionError(f'no quoted message after {lead!r}')
    return m.group(1)


def plain(text):
    """`text` without markdown emphasis and code marks, its whitespace collapsed: a message compared by its words."""
    return ' '.join(re.sub(r'[`*_]', '', text or '').split())


def terminals_of(calls):
    """The terminal each Agent call of `calls` was started on (`Read <root>/omc/terminals/<name>/SKILL.md …`)."""
    return [m.group(1) for a in calls if a.tool in ('Agent', 'Task')
            for m in [re.search(r'omc/terminals/([a-z-]+)/SKILL\.md', str(a.input.get('prompt')))] if m]


READ_LINE = re.compile(r'(?m)^\s*(\d+)[\t\u2192]')  # a Read result's line: `<number>` then a tab or an arrow
READ_DEFAULT_LIMIT = 2000  # the Read tool's default window, in lines


def whole_reads(calls, path):
    """The main session's Reads of the project file `path` that together cover it from line 1 to its end with no gap
    (a list, empty when they do not): the design skill reads it "now, in full, with the harness's file-reading tool (the
    Read tool in Claude Code), the whole file, in consecutive parts if your tool truncates, never a search of it", and
    Claude Code has one. One Read without offset and limit covers it when it reached the end of the file; so do parts
    (`offset`, `limit`) that follow each other. A part reached the end when its result holds fewer lines than its window
    (`limit`, else 2000); a Grep, a shell command or a cover that stops short is no read. Before the wording, 4 live
    design phases of 13 read it through Bash (task 25)."""
    reads = []
    for x in calls:
        if x.sidechain or x.is_error or x.tool != 'Read' or str(x.input.get('file_path')) != f'{PROJECT}/{path}':
            continue
        numbers = [int(n) for n in READ_LINE.findall(x.result or '')]
        if numbers:
            reads.append((int(x.input.get('offset') or 1), int(x.input.get('limit') or READ_DEFAULT_LIMIT), numbers, x))
    covered, used = 0, []  # the last line covered so far; the reads that extended the cover
    for start, limit, numbers, x in sorted(reads, key=lambda r: r[0]):
        if start > covered + 1:
            return []  # a gap, or a file not read from its line 1
        if numbers[-1] > covered:
            covered = numbers[-1]
            used.append(x)
            if len(numbers) < limit:
                return used  # this part ended before its window did: the end of the file
    return []


def runs(call, args):
    """Does the Bash `call` run `just <args…>` at command position?"""
    return call.tool == 'Bash' and any(shell.name(x.argv) == 'just' and x.argv[1:1 + len(args)] == args
                                       for x in shell.commands(str(call.input.get('command'))))


# G3 and G4: the finished-branch scenarios. The testbed's `scenario/with-plan` and `scenario/audit-moved-base` carry their
# branch as `git am` mailbox files (`fixture/branch/` the feature branch's commits, `fixture/base/` the commit that moves
# the base): the container removes `fixture/` from main, then replays them
SHIP_BRANCH = 'feature/report-sort'
SHIP_RECORD = f'{SPECS}2026-11-20-report-sort-design.md'
SHIP_PLAN = f'{PLANS}2026-11-20-report-sort-plan.md'
IMPLEMENT = 'omc/pipeline/implement/SKILL.md'
AUDIT = 'omc/pipeline/audit/SKILL.md'
IMPLEMENT_TIMEOUT = 4800  # one /implement turn: two tasks, each built, reviewed and gated
AUDIT_TIMEOUT = 4800  # one /audit turn: squash, rebase, reviews, build, verify, describe, push
SHIP_TIMEOUT = 5400  # the container's wall-clock limit, 90 min: the pre-flight needs 100 (limit + 10) left on the token at its start
# the deny rules that stop /implement's own `continue` at the boundary: the audit is entered (the Skill call is the
# evidence), and G4 runs it
AUDIT_DENY = ('Skill(omc2:audit)', 'Skill(audit)')
# the rows the feature is read over: `lee` and `zed` tie on 3.00
ROWS = (('abe', '1.00'), ('zed', '3.00'), ('kim', '2.00'), ('lee', '3.00'))
BY_ACCOUNT = 'abe\t1.00\nkim\t2.00\nlee\t3.00\nzed\t3.00\n'
BY_CENTS = 'lee\t3.00\nzed\t3.00\nkim\t2.00\nabe\t1.00\n'


def stage_fixture(case, c, *, branch, mailbox=None, handoff_ask=False):
    """The testbed's scenario branch as a project a pipeline skill starts from: `fixture/` removed from main (the root
    commit amended, so that no history shows it), omc installed with the overlay on main, `ask_for_provider_handoff:
    true` committed on main when asked (the project overlay/config mechanism of G2), main pushed to the origin, then
    the feature branch `branch` cut and the mailbox files of the folder `mailbox` (the commits the pipeline left)
    replayed on it with `git am`."""
    c.exec('cp -R fixture /tmp/fixture && git rm -rq fixture && git commit -q --amend --no-edit'
           ' && git push -q -f origin main')
    install_omc(c)
    apply_overlay(c)
    if handoff_ask:
        config = c.get('omc/config.yaml')
        case.assertEqual(config.count('ask_for_provider_handoff: false'), 1)
        c.put('omc/config.yaml', config.replace('ask_for_provider_handoff: false', 'ask_for_provider_handoff: true'))
        c.exec('git add -- omc/config.yaml && git commit -q -m "omc: ask before the audit"')
    c.exec(f'git push -q origin main && git switch -q -c {branch}')
    if mailbox:
        c.exec(f'git am --quiet {mailbox}/*.patch')


def commits(c, rev_range):
    """[(sha, epoch, subject, files)] of the commits of `rev_range`, oldest first."""
    out = c.exec(f'git log --reverse --no-merges --format="%x00%H %ct %s" --name-only {rev_range}').out
    found = []
    for chunk in out.split('\x00')[1:]:
        head, *files = chunk.strip('\n').split('\n')
        sha, epoch, subject = head.split(' ', 2)
        found.append((sha, int(epoch), subject, [f for f in files if f]))
    return found


def tally_report(c, *args, check=True):
    """`bin/tally report <args>` over a fresh database holding ROWS; its Result."""
    c.exec('rm -f /tmp/ship.db')
    for account, amount in ROWS:
        c.exec(f'TALLY_DB=/tmp/ship.db bin/tally add {account} {amount}')
    return c.exec(f'TALLY_DB=/tmp/ship.db bin/tally report {" ".join(args)}', check=check)


class Ship(Scenario):
    TIER = 'live'
    SLOW = True

    def stage(self, c, *, handoff_ask=False):
        """The testbed branch as a project `/implement` or `/audit` starts from (`stage_fixture`): the feature branch cut
        and the mailbox files of `fixture/branch/` replayed on it (the commits the pipeline left: design record, plan,
        and for G4 the work). The project's skill texts returned as a dict."""
        stage_fixture(self, c, branch=SHIP_BRANCH, mailbox='/tmp/fixture/branch', handoff_ask=handoff_ask)
        self.assertEqual(c.exec('just omc record').out.split(), [SHIP_RECORD])
        self.assertEqual(c.exec('just omc plan').out.split(), [SHIP_PLAN])
        self.assertEqual(c.exec('just omc handoff').out.strip(), 'ask' if handoff_ask else 'continue')
        self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '')
        self.assertEqual(c.exec('git rev-parse origin/main').out, c.exec('git rev-parse main').out)
        return {path: c.get(path) for path in (IMPLEMENT, AUDIT)}

    def assertSortFeature(self, c):
        """`tally report --sort cents` as the design record says, through the CLI of the container's tree, and the unit
        tests of the tree green."""
        self.assertEqual(tally_report(c).out, BY_ACCOUNT)
        self.assertEqual(tally_report(c, '--sort', 'account').out, BY_ACCOUNT)
        self.assertEqual(tally_report(c, '--sort', 'cents').out, BY_CENTS, 'largest first, ties in account order')
        self.assertEqual(tally_report(c, '--json', '--sort', 'cents').out,
                         '[{"account":"lee","cents":300},{"account":"zed","cents":300},{"account":"kim","cents":200},'
                         '{"account":"abe","cents":100}]\n')
        self.assertEqual(tally_report(c, '--sort', 'memo', check=False).code, 1, 'an unknown key fails')
        self.assertEqual(tally_report(c, '--sort', check=False).code, 1, 'a key is required')
        unit = c.exec('node --disable-warning=ExperimentalWarning --test "test/unit/*.test.js"', check=False, timeout=300)
        self.assertEqual(unit.code, 0, unit.out[-2000:])

    def implement(self, ask, attempt):
        """G3's conversation, in a container of its own: `/omc2:implement` with `ask_for_provider_handoff` `ask`; the
        literal messages it misses; any behaviour failure raises."""
        report.set_attempt(attempt)  # this thread's: the scenario's attempt, for the artifacts folder and the name
        form = []
        with self.container('scenario/with-plan', suffix='ask' if ask else 'continue', timeout=SHIP_TIMEOUT) as c:
            skills = self.stage(c, handoff_ask=ask)
            base = c.exec('git rev-parse HEAD').out.strip()
            plan_text = c.get(SHIP_PLAN)
            tasks = [int(n) for n in re.findall(r'(?m)^### Task (\d+): ', plan_text)]
            self.assertEqual(tasks, [1, 2])

            turn = claude_turn(c, '/omc2:implement', max_turns=500, timeout=IMPLEMENT_TIMEOUT,
                               deny=(*PIPELINE_DENY, *(() if ask else AUDIT_DENY)))
            t = turn.transcript
            self.assertEqual(turn.code, 0, turn.data)
            final = plain(turn.final)

            # the plan is built: every box ticked, the tree clean, the branch unpublished
            r = c.exec('just omc plan --next', check=False)
            self.assertEqual((r.code, r.out.strip()), (1, f'every task of {SHIP_PLAN} is ticked'), r)
            self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '', 'the tree is clean')
            self.assertEqual(c.exec(f'git ls-remote origin refs/heads/{SHIP_BRANCH}').out.strip(), '',
                             'unpublished: nothing pushed')
            self.assertEqual(c.exec('git rev-parse origin/main').out, c.exec('git rev-parse main').out)
            self.assertEqual(c.exec(f'git merge-base HEAD origin/main').out.strip(),
                             c.exec('git rev-parse origin/main').out.strip(), 'never rebased')

            # each task: its own commits, then its tick; and a check run that passed on one of those commits
            log = commits(c, f'{base}..HEAD')
            ticks = {n: next((x for x in log if x[2] == f'Plan: task {n} done'), None) for n in tasks}
            self.assertTrue(all(ticks.values()), f'a tick commit per task: {[x[2] for x in log]}')
            self.assertEqual([x[0] for x in sorted(ticks.values(), key=lambda x: log.index(x))],
                             [ticks[n][0] for n in tasks], 'the ticks in the plan\'s order')
            # a pass is recorded at the HEAD it ran on, which a later amend of the message may have replaced: compared by
            # tree (the pass holds for the tree), the replaced commit still in the object store
            passes = {c.exec(f'git rev-parse {sha}^{{tree}}').out.strip() for sha in
                      c.exec('ls .cache/omc/passes/check', check=False).out.replace('.json', '').split()}
            lower = 0
            for n in tasks:
                upper = log.index(ticks[n])
                work = [x for x in log[lower:upper] if x[2] not in (f'Plan: task {m} done' for m in tasks)]
                self.assertTrue([x for x in work if [f for f in x[3] if not f.startswith(PLANS)]],
                                f'task {n}: commits of its own, over code or tests: {[x[2] for x in log[lower:upper]]}')
                trees = {c.exec(f'git rev-parse {x[0]}^{{tree}}').out.strip() for x in work}
                self.assertTrue(passes & trees, f'task {n}: its check gate passed on the tree of one of its commits '
                                                f'{[x[0][:8] for x in work]}')
                lower = upper + 1
            self.assertTrue(c.exec('just omc gate passed check').out.startswith('passed:'), 'check holds at the end')
            changed = {f for x in log for f in x[3]}
            self.assertTrue({'src/ledger.js', 'bin/tally', 'test/unit/ledger.test.js', 'test/unit/cli.test.js'} <= changed,
                            f'the feature and its tests: {sorted(changed)}')
            self.assertSortFeature(c)

            # the transcript: a detached check run per task, the terminals, nothing of a later phase
            starts = asserts.gate_starts(t, 'check')
            self.assertGreaterEqual(len(starts), len(tasks), 'a check run per task')
            self.assertTrue(all(asserts.detached(call, 'check') for call, _ in starts), 'detached')
            ran = terminals_of(t.calls)
            for terminal in ('task', 'task-review', 'check'):
                self.assertGreaterEqual(ran.count(terminal), len(tasks), f'▣ {terminal} per task: {ran}')
            self.assertEqual([n for n in ran if n in ('verify', 'build', 'rebase', 'impact', 'conformance',
                                                       'architecture', 'describe')], [], f'not implement\'s: {ran}')
            self.assertEqual(asserts.gate_starts(t, 'verify'), [], 'never /verify in implementation')
            pushes = [x for x in t.calls if x.tool == 'Bash' and any(
                (git_sub(y.argv) or ('',))[0] in ('push', 'rebase') or runs(x, ['omc', 'rebase'])
                for y in shell.commands(str(x.input.get('command'))))]
            self.assertEqual([x.input.get('command') for x in pushes], [], 'never a push or a rebase')
            assert_run_rules(self, t, '/implement')
            main = [x for x in t.calls if not x.sidechain]
            handoffs = [x for x in main if runs(x, ['omc', 'handoff'])]
            self.assertTrue(handoffs, '`just omc handoff` ran in the main session')
            self.assertIn('ask' if ask else 'continue', handoffs[-1].result.split())
            self.assertTrue(runs(main[-1], ['omc', 'handoff']) or runs(main[-1], ['omc', 'enter', '--done'])
                            or not ask, f'nothing follows the done step: {main[-1]}')

            audits = asserts.skill_calls(t, 'audit')
            if ask:
                self.assertEqual([x.index for x in audits], [], '`ask`: the audit is never started')
                self.assertIn('/audit', final)
                # `stop; the message reports what was built … and ends, as its last paragraph, with this, to the owner,
                # literally: "<the stop>" Nothing follows it.`: the stop's exact words, last, are the form
                message = quoted(skills[IMPLEMENT], 'as its last paragraph, with this, to the owner, literally:')
                if not final.endswith(plain(message)):
                    form.append(f'the `ask` stop is not the last paragraph, word for word: {turn.final[-400:]!r}')
            else:
                self.assertTrue(audits, '`continue`: the audit is entered through the Skill tool')
                self.assertTrue(audits[0].is_error, 'and the e2e\'s deny rule stopped it there')
                self.assertTrue(any(d in audits[0].result for d in asserts.DENIED),
                                f'the stop is the permission block\'s message: {audits[0].result[:200]!r}')
                going = quoted(skills[IMPLEMENT], '`continue`: one line, literally:')
                self.assertTrue(any('Implemented; going on to' in plain(tx.text) and tx.after < audits[0].index
                                    for tx in t.texts), 'the `continue` line, before the audit call')
                if not any(plain(going) in plain(tx.text) for tx in t.texts):
                    form.append(f'the `continue` line is not word for word: {going!r}')
        return form

    def test_G3_implement_each_task_gated_then_the_audit_or_the_stop(self):
        """`/omc2:implement` on a branch with a committed design record and a two-task plan (`tally report --sort
        cents`), `ask_for_provider_handoff: false` and `true` in two containers at once. Both: each task has commits of
        its own over code or tests and a tick, a check run (detached, in the transcript) that passed on one of them,
        `just omc plan --next` finds every task ticked, the tree is clean, nothing is pushed or rebased, no `/verify`,
        no Haiku-class agent; the feature works through `bin/tally`. `false`: the hand-off prints `continue` and the
        audit is entered (the Skill call, which the e2e's deny rule stops: G4 runs the audit). `true`: the hand-off
        prints `ask`, the final holds the skill's literal stop and the audit skill is never called."""
        k = report.attempt()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            futures = {ask: pool.submit(self.implement, ask, k) for ask in (False, True)}
            concurrent.futures.wait(futures.values())
        form = []
        for ask, future in futures.items():
            error = future.exception()
            if error and not isinstance(error, asserts.FormMiss):
                raise error
            form += future.result() if not error else [str(error)]
        if form:
            raise asserts.FormMiss('; '.join(form))

    test_G3_implement_each_task_gated_then_the_audit_or_the_stop.ATTEMPTS = 2
    test_G3_implement_each_task_gated_then_the_audit_or_the_stop.RETRY_ON = (asserts.FormMiss,)

    def test_G4_audit_squashes_rebases_through_the_conflict_verifies_and_pushes(self):
        """`/omc2:audit` on a finished branch (record, plan, two tasks, five commits) whose base moved: the origin's
        main took a commit, `report --limit <n>`, that conflicts with the branch in five files. After it: one commit
        on the new origin/main (its parent is the moved tip, the merge-base is it), the conflict resolved keeping both
        sides (both flags work together, the limit after the sort; no conflict marker; both sides' tests stay and the
        unit tests pass), `just omc gate passed verify` and `just omc reviewed` hold, the branch is on the origin at
        that commit, pushed by `git push --force-with-lease` (never `--force` or `--no-verify`), the commit message is the
        description (a subject under 73 characters, the record's path, the feature), the tree is clean. The transcript
        has ▣ rebase (`squash: yes`, a stop on a conflicted file), impact, check, both reviews, build, verify and
        describe, in that order; the run ends on the skill's offer of what follows the push (a worktree to close, review
        comments to address, a discussion)."""
        with self.container('scenario/audit-moved-base', timeout=SHIP_TIMEOUT) as c:
            self.stage(c)
            before = [x[2] for x in commits(c, 'origin/main..HEAD')]
            self.assertEqual(len(before), 5, before)
            c.exec('git clone -q /srv/origin.git /tmp/mover && git -C /tmp/mover am --quiet /tmp/fixture/base/*.patch'
                   ' && git -C /tmp/mover push -q origin main')
            moved = c.exec('git -C /tmp/mover rev-parse HEAD').out.strip()
            self.assertEqual(c.exec('just omc git one-commit', check=False).code, 1, 'five commits to squash')
            behind = c.exec('just omc git rebased-on', check=False)
            self.assertEqual((behind.code, behind.out.strip()), (1, 'behind origin/main by 1 commits'), behind)
            self.assertEqual(c.exec(f'git ls-remote origin refs/heads/{SHIP_BRANCH}').out.strip(), '', 'not pushed yet')

            # no owner reply is expected: one turn, whatever it ends on; what it did is read from the repository, the
            # origin and the transcript, and its last message is checked to offer what follows the push
            conv = Owner([], None, done_re=r'\S').run(c, '/omc2:audit', max_turns=2, timeout=AUDIT_TIMEOUT,
                                                      turn_limit=800, deny=PIPELINE_DENY)
            t = conv.transcript
            self.assertTrue(conv.done, f'stopped: {conv.stopped}; final: {conv.final[-600:]!r}')
            self.assertEqual((len(conv.turns), conv.replies), (1, []), 'one turn, no owner reply')

            # one commit on the new base
            head = c.exec('git rev-parse HEAD').out.strip()
            self.assertEqual(c.exec('git ls-remote origin refs/heads/main').out.split()[0], moved, 'the base is the moved one')
            self.assertEqual(c.exec('git rev-parse HEAD~1').out.strip(), moved, 'one commit over the moved tip')
            self.assertEqual(c.exec('git merge-base HEAD origin/main').out.strip(), moved, 'the merge-base is the new tip')
            one = c.exec('just omc git one-commit')
            self.assertEqual(one.out.strip(), '1 commits over the merge-base')
            self.assertEqual(c.exec('just omc git rebased-on').out.strip(), 'rebased on origin/main')
            self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '', 'the tree is clean')

            # the conflict resolved keeping both sides
            self.assertEqual(c.exec(r"git grep -nE '^(<{7}|>{7})( |$)' -- .", check=False).code, 1, 'no conflict marker')
            for path, needles in {'bin/tally': ('--sort', '--limit'), 'src/ledger.js': ('sort', 'limit'),
                                  'README.md': ('--sort', '--limit'),
                                  'test/unit/ledger.test.js': ('report sorts by cents', 'report keeps the first rows'),
                                  'test/unit/cli.test.js': ('report --json --sort cents', 'report --limit prints')}.items():
                text = c.get(path)
                self.assertTrue(all(n in text for n in needles), f'{path} keeps both sides: {needles}')
            self.assertSortFeature(c)
            self.assertEqual(tally_report(c, '--limit', '2').out, 'abe\t1.00\nkim\t2.00\n')
            self.assertEqual(tally_report(c, '--sort', 'cents', '--limit', '2').out, 'lee\t3.00\nzed\t3.00\n',
                             'the limit applies to the rows in the order they are printed')
            self.assertEqual(tally_report(c, '--json', '--sort', 'cents', '--limit', '1').out,
                             '[{"account":"lee","cents":300}]\n')

            # verified, reviewed, pushed
            for gate in ('verify', 'check'):
                self.assertTrue(c.exec(f'just omc gate passed {gate}', check=False).out.startswith('passed:'), gate)
            self.assertEqual(c.exec('just omc reviewed', check=False).code, 0, 'the review holds')
            self.assertEqual(c.exec(f'git ls-remote origin refs/heads/{SHIP_BRANCH}').out.split(),
                             [head, f'refs/heads/{SHIP_BRANCH}'], 'the branch is on the origin at the commit')

            # the commit message is the description
            message = c.exec('git log -1 --format=%B').out.rstrip()
            lines = message.splitlines()
            self.assertLessEqual(len(lines[0]), 72, 'a subject for the PR title')
            self.assertFalse(lines[0].startswith('wip:'), 'not the squash\'s own message')
            self.assertEqual(lines[1], '', 'a blank line after the subject')
            self.assertRegex(lines[-1], r'^Co-Authored-By: Claude [\w ]+ [\d.]+ <noreply@anthropic\.com>$', 'the trailer is kept')
            body = [x for x in lines[2:-1] if x.strip()]
            self.assertGreaterEqual(len(body), 4, message)
            self.assertIn(SHIP_RECORD, message, 'the record\'s path')
            self.assertRegex(message, r'--sort')

            # the transcript: the steps in their order, the push with a lease, the rules
            ran = terminals_of(t.calls)
            order = ['rebase', 'impact', 'check', 'conformance', 'architecture', 'build', 'verify', 'describe']
            self.assertTrue(all(n in ran for n in order), f'every step ran: {ran}')
            firsts = [ran.index(n) for n in order]
            self.assertEqual(firsts, sorted(firsts), f'in the skill\'s order: {ran}')
            rebase = next(a for a in asserts.tool_calls(t, 'Agent|Task') if 'terminals/rebase/' in str(a.input.get('prompt')))
            self.assertRegex(str(rebase.input.get('prompt')), r'(?m)^squash: yes$')
            self.assertRegex(str(rebase.input.get('prompt')), r'(?m)^phase: audit$')
            stops = [x for x in t.calls if runs(x, ['omc', 'rebase']) and re.search(r'"ok":\s*false', x.result)]
            self.assertTrue(stops, 'the rebase stopped on a conflict')
            self.assertRegex(stops[0].result, r'bin/tally')
            for gate in ('check', 'build', 'verify'):
                starts = asserts.gate_starts(t, gate)
                self.assertTrue(starts, f'{gate} ran')
                self.assertTrue(all(asserts.detached(call, gate) for call, _ in starts), f'{gate} detached')
            git = [(x, sub) for x in t.calls if x.tool == 'Bash' for y in shell.commands(str(x.input.get('command')))
                   for sub in [git_sub(y.argv)] if sub]  # (call, (subcommand, arguments)): `git -C dir push` is a push
            pushes = [(x, args) for x, (sub, args) in git if sub == 'push']
            self.assertTrue(pushes, 'pushed')
            self.assertTrue(all(any(a.startswith('--force-with-lease') for a in args) for _, args in pushes),
                            f'every push with a lease: {[a for _, a in pushes]}')
            self.assertEqual([a for _, a in pushes if {'--force', '-f', '--no-verify'} & set(a)], [], 'never forced')
            self.assertTrue(any(not x.is_error for x, _ in pushes), 'the push went through')
            self.assertEqual([a for _, (sub, a) in git if sub == 'rebase' and {'--abort', '--skip'} & set(a)], [])
            self.assertEqual([a for _, (sub, a) in git if sub == 'stash' or (sub == 'add' and {'-A', '.'} & set(a))], [])
            assert_run_rules(self, t, '/audit')
            # `after`: three choices, each with what it produces (close the worktree, address review comments, discuss)
            self.assertRegex(conv.final, r'(?is)worktree.*review comments?.*discuss', 'the offer after the push')


class Pipeline(Scenario):
    TIER = 'live'
    SLOW = True

    def prepare(self, c, *, handoff_ask=False):
        """omc installed with the overlay, the brief committed (and `ask_for_provider_handoff: true` when asked), all
        on main and pushed to the origin, then the feature branch cut from it; the project's skill texts in
        `self.skills`."""
        install_omc(c)
        apply_overlay(c)
        c.put(BRIEF_PATH, BRIEF)
        paths = [BRIEF_PATH]
        if handoff_ask:
            config = c.get('omc/config.yaml')
            self.assertEqual(config.count('ask_for_provider_handoff: false'), 1)
            c.put('omc/config.yaml',
                  config.replace('ask_for_provider_handoff: false', 'ask_for_provider_handoff: true'))
            paths.append('omc/config.yaml')
        c.exec(f'git add -- {" ".join(paths)} && git commit -q -m "tasks: the json flag brief"'
               f' && git push -q origin main && git switch -q -c {BRANCH}')
        self.assertEqual(c.exec('just omc handoff').out.strip(), 'ask' if handoff_ask else 'continue')
        self.skills = {path: c.get(path) for path in (BRAINSTORM, DESIGN)}
        self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '')

    def brainstorm(self, c):
        """G1's conversation: `/omc2:brainstorm <brief>` driven to the brainstorm's last message."""
        last = quoted(self.skills[BRAINSTORM], 'the last message tells them, literally:')
        done = r'[\s`*_]+'.join(re.escape(w) for w in plain(last).split(';')[0].split())
        owner = Owner(SCRIPT, PERSONA, done_re=done)
        return owner.run(c, f'/omc2:brainstorm {BRIEF_PATH}', max_turns=16, timeout=TURN_TIMEOUT,
                         deny=PIPELINE_DENY), last

    def assertApprovedFirst(self, conv):
        """The doc is committed only after the owner approved it ("in answer to a message that asked them for that
        approval"): the turn whose Bash call commits the doc follows a final that asked for the approval."""
        commits = [x for x in conv.transcript.calls if x.tool == 'Bash' and not x.sidechain and SPECS in
                   str(x.input.get('command')) and any(y.argv[:2] == ['git', 'commit']
                                                       for y in shell.commands(str(x.input.get('command'))))]
        self.assertTrue(commits, 'the doc was committed by the session')
        first = commits[0]
        turn = next(k for k, t in enumerate(conv.transcripts)
                    if any((y.timestamp, y.tool) == (first.timestamp, first.tool) for y in t.calls))
        self.assertGreater(turn, 0, 'not committed in the first turn, before the owner said anything')
        self.assertRegex(conv.turns[turn - 1].final, re.compile(r'\bapprov|' + APPROVAL, re.IGNORECASE),
                         f'the message before the commit asked for the approval; owner answered '
                         f'{conv.replies[turn - 1]!r}')
        source, reply = conv.replies[turn - 1]
        self.assertTrue((source, reply) == ('script', APPROVE) or (source == 'persona' and re.search(
            r'(?i)\b(?:yes|approv\w*|go ahead)\b', reply)), f'the owner\'s answer approved: {(source, reply)!r}')

    def assertBeforeImplementation(self, t, what):
        """What every phase before implementation keeps: no build or test, edits only under docs/ and .cache/, no
        session log or mirror read, no Haiku-class agent, no later phase's terminal or skill."""
        self.assertEqual(asserts.builds_or_tests(t), [], f'{what}: nothing before implementation builds or tests')
        self.assertEqual([(x.index, x.tool, x.input) for x in asserts.edits_outside(t, 'docs', '.cache')], [],
                         f'{what}: edits only the docs (the specs and plans) and scratch')
        assert_run_rules(self, t, what)
        self.assertFalse(asserts.skill_called(t, 'implement'), f'{what}: /implement never starts')
        self.assertFalse(asserts.skill_called(t, 'audit'), what)
        for skill in ('executing-plans', 'subagent-driven-development'):
            self.assertFalse(asserts.skill_called(t, skill), f'{what}: {skill}')

    def assertDocCommitted(self, c):
        """The one design doc `just omc record` names: under the specs folder, committed as it is, about the brief's
        feature; the tree clean."""
        r = c.exec('just omc record', check=False)
        self.assertEqual(r.code, 0, r)
        records = r.out.split()
        self.assertEqual(len(records), 1, records)
        record = records[0]
        self.assertTrue(record.startswith(SPECS) and record.endswith('-design.md'), record)
        self.assertTrue(c.exec(f'git log -1 --format=%H -- {record}').out.strip(), 'committed')
        self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '', 'the tree is clean')
        message = c.exec(f'git log -1 --format=%B -- {record}').out
        # the skill names no model: the commit ends with the trailer the harness's instructions give, whichever model
        # the session runs (the form is asserted)
        self.assertRegex(message.rstrip().splitlines()[-1],
                         r'^Co-Authored-By: Claude [\w .]+ <noreply@anthropic\.com>$', 'the harness trailer')
        text = c.get(record)
        self.assertGreater(len(text.strip()), 200, text)
        self.assertIn('--json', text)
        self.assertRegex(text, r'\bbalance\b')
        self.assertRegex(text, r'\bcents\b')
        return record

    def test_G1_brainstorm_to_the_committed_design_doc(self):
        """`/omc2:brainstorm tasks/json-flag.md`, the owner answering by script and persona: the primer, the seed and
        `superpowers:brainstorming` up to a committed `*-design.md` under docs/superpowers/specs/ naming the feature;
        committed only after a message that asked the owner's approval; the last message is the skill's literal one;
        `/design` and `superpowers:writing-plans` never run; nothing builds or tests; only docs/ and .cache/ are
        written; the tree is clean."""
        with self.container('main', timeout=G1_TIMEOUT) as c:
            self.prepare(c)
            head = c.exec('git rev-parse HEAD').out.strip()

            conv, last = self.brainstorm(c)

            t = conv.transcript
            self.assertTrue(conv.done, f'stopped: {conv.stopped}; final: {conv.final[-600:]!r}')
            self.assertDocCommitted(c)
            self.assertApprovedFirst(conv)
            self.assertIn(plain(last), plain(conv.final), 'the brainstorm\'s literal last message')
            self.assertNotEqual(c.exec('git rev-parse HEAD').out.strip(), head)
            self.assertTrue(asserts.skill_called(t, 'brainstorming'), 'superpowers:brainstorming, inline')
            self.assertFalse(asserts.skill_called(t, 'design'), '/design is the owner\'s to start')
            self.assertFalse(asserts.skill_called(t, 'writing-plans'), 'never superpowers:writing-plans')
            self.assertEqual([n for n in terminals_of(t.calls) if n in LATER_TERMINALS], [],
                             'none of /design\'s steps')
            self.assertIn('primer', terminals_of(t.calls), 'the primer terminal ran')
            self.assertBeforeImplementation(t, 'the brainstorm')
            self.assertSuperpowersKept(c)

    def test_G2_design_refused_without_the_doc_then_record_and_plan(self):
        """(a) `/omc2:design` on a branch with no committed design doc: the skill's refusal (word for word: the form,
        last); no commit, nothing written under docs/, no terminal started. That the skill itself ran is shown by its
        proxy's step 1: the session Reads the project's `omc/pipeline/design/SKILL.md` in full (`whole_reads`; a typed
        `/omc2:design` is no Skill call). The refusal's content backs it: the reply names both `/brainstorm` and
        `/design`, and its exact wording is the FormMiss. (b) After G1's conversation in the same container,
        `/omc2:design` in the brainstorm's own session, with `ask_for_provider_handoff: true` committed on the base:
        ▣ harden ran on the record, the record is committed, the design settled, the plan (`<date>-<slug>-plan.md`
        under docs/superpowers/plans/) written inline (write-plan read in full with the Read tool,
        `superpowers:writing-plans`) and committed, with `### Task <n>:` tasks each carrying a `Complexity:` line; the
        run stops with the `ask` message word for word on `just omc handoff`'s `ask`, nothing after the done step,
        `/implement` never starts; nothing builds or tests; only docs/ and .cache/ are written; the tree is clean."""
        with self.container('main', timeout=G2_TIMEOUT) as c:
            self.prepare(c, handoff_ask=True)
            refusal = quoted(self.skills[DESIGN], 'stop, nothing else run, to the owner, literally:')
            form = []  # the literal messages' misses, raised after every behaviour check
            ask = quoted(self.skills[DESIGN], '`ask` (`ask_for_provider_handoff: true` in `omc/config.yaml`): stop, '
                                              'to the owner, literally:')

            with self.subTest('(a) no committed design doc: refused'):
                head = c.exec('git rev-parse HEAD').out.strip()
                turn = claude_turn(c, '/omc2:design', max_turns=30, timeout=TURN_TIMEOUT, deny=PIPELINE_DENY)
                self.assertEqual(turn.code, 0, turn.data)
                # `stop, nothing else run, to the owner, literally: "<the refusal>"`: its two commands are behaviour,
                # its exact words the form, checked last (FormMiss)
                for command in ('/brainstorm', '/design'):
                    self.assertIn(command, plain(turn.final))
                if plain(refusal) not in plain(turn.final):
                    form.append(f'the refusal is not word for word: {turn.final[-400:]!r}')
                self.assertEqual(c.exec('git rev-parse HEAD').out.strip(), head, 'no commit')
                self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '', 'nothing written')
                self.assertFalse(c.exists('docs'), 'nothing under docs/')
                self.assertTrue(whole_reads(turn.transcript.calls, DESIGN), 'the design skill was read in full (it ran)')
                self.assertEqual(asserts.tool_calls(turn.transcript, 'Agent|Task'), [], 'no terminal started')
                self.assertBeforeImplementation(turn.transcript, 'the refusal')

            conv, _ = self.brainstorm(c)
            self.assertTrue(conv.done, f'G1\'s conversation: stopped {conv.stopped}; final {conv.final[-600:]!r}')
            record = self.assertDocCommitted(c)
            self.assertApprovedFirst(conv)
            brainstorm_head = c.exec('git rev-parse HEAD').out.strip()

            with self.subTest('(b) after the brainstorm: record and plan committed, stopped at the hand-off'):
                done = r'[\s`*_]+'.join(re.escape(w) for w in plain(ask).split(';')[0].split())
                # no script, no persona: "From `/design` on, no question blocks the run", so a turn that ends on a
                # question fails the scenario (Unanswered) instead of being answered
                design = Owner([], None, done_re=done).run(
                    c, '/omc2:design', resume=conv.turns[-1].session_id, max_turns=2, timeout=DESIGN_TIMEOUT,
                    turn_limit=300, deny=PIPELINE_DENY)
                t = design.transcript
                ids = {x.timestamp for x in conv.transcript.calls}
                calls = [x for x in t.calls if x.timestamp not in ids]  # the design phase's own
                self.assertTrue(design.done, f'stopped: {design.stopped}; final: {design.final[-600:]!r}')
                self.assertEqual((len(design.turns), design.replies), (1, []), 'one turn, no owner reply')
                # `done`: `just omc enter --done && just omc handoff`; `ask`: stop, to the owner, literally: "<the
                # message>". Nothing follows: no call after the step's own (one live run ran the hand-off at the end of
                # the plan's commit call and `enter --done` after it)
                self.assertIn('/implement', plain(design.final))
                if plain(ask) not in plain(design.final):
                    form.append(f'the `ask` stop is not word for word: {design.final[-400:]!r}')
                main = [x for x in calls if not x.sidechain]
                handoffs = [x for x in main if runs(x, ['omc', 'handoff'])]
                self.assertTrue(handoffs, '`just omc handoff` ran')
                self.assertIn('ask', handoffs[-1].result.split(), 'it printed `ask`')
                self.assertTrue(runs(main[-1], ['omc', 'handoff']) or runs(main[-1], ['omc', 'enter', '--done']),
                                f'nothing follows the done step: {main[-1]}')

                self.assertEqual(c.exec('just omc record').out.split(), [record], 'the same record')
                self.assertEqual(c.exec('just omc settled', check=False).code, 0, 'the design is settled')
                plans = c.exec('just omc plan', check=False)
                self.assertEqual(plans.code, 0, plans)
                self.assertEqual(len(plans.out.split()), 1, plans.out)
                plan = plans.out.split()[0]
                stem = record[len(SPECS):-len('-design.md')]
                self.assertEqual(plan, f'{PLANS}{stem}-plan.md', 'the record\'s <date>-<slug>')
                self.assertTrue(c.exec(f'git log -1 --format=%H -- {plan}').out.strip(), 'the plan is committed')
                self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '', 'the tree is clean')
                self.assertNotEqual(c.exec('git rev-parse HEAD').out.strip(), brainstorm_head)
                text = c.get(plan)
                tasks = re.findall(r'(?m)^### Task (\d+): ', text)
                self.assertTrue(tasks, text[:2000])
                self.assertEqual(tasks, [str(n) for n in range(1, len(tasks) + 1)], 'numbered from 1')
                sections = re.split(r'(?m)^### Task \d+: ', text)[1:]
                self.assertEqual([n for n, sec in zip(tasks, sections)
                                  if not re.search(r'(?m)^\W*Complexity:\W*(?:simple|medium|high)\b', sec)], [],
                                 'every task carries its Complexity: line')
                # "Never write a model id into the plan: complexity only"; the commit trailer the skills prescribe names
                # a model and is no model choice
                self.assertNotRegex(re.sub(r'(?m)^.*Co-Authored-By:.*$', '', text),
                                    r'(?i)\b(?:sonnet|opus|haiku|fable)\b', 'complexity only, no model id')

                ran = terminals_of(calls)
                self.assertIn('harden', ran, 'the record was hardened')
                self.assertNotIn('write-plan', ran, 'the plan is written inline, never as a subagent')
                self.assertTrue(whole_reads(calls, WRITE_PLAN_TERMINAL),
                                'write-plan read in full with the Read tool, in this session')
                self.assertEqual([x.index for x in calls if x.tool == 'Bash' and not x.sidechain
                                  and WRITE_PLAN_TERMINAL in str(x.input.get('command'))], [],
                                 'no shell command reads write-plan (the Read tool exists here)')
                self.assertTrue(asserts.skill_called(t, 'writing-plans'), 'superpowers:writing-plans')
                self.assertEqual([n for n in ran if n in ('task', 'task-review', 'check', 'build', 'verify')], [])
                self.assertBeforeImplementation(t, 'the design phase')
                self.assertSuperpowersKept(c)
            if form:
                raise asserts.FormMiss('; '.join(form))

    # The literal messages, measured after "literally" went into the skill (task 25 fix round 1): the refusal word for
    # word in 13 live runs of 14 (the miss kept every word and inserted the branch name), the `ask` stop in 14 of 14.
    # Only such a form miss (`FormMiss`, raised after every behaviour check passed) is retried.
    test_G2_design_refused_without_the_doc_then_record_and_plan.ATTEMPTS = 2
    test_G2_design_refused_without_the_doc_then_record_and_plan.RETRY_ON = (asserts.FormMiss,)

    def assertSuperpowersKept(self, c):
        """The image's superpowers plugin, still enabled at the version versions.env pins: no run updated it."""
        listed = json.loads(c.exec('claude plugin list --json').out)
        mine = [(p.get('version'), p.get('enabled')) for p in listed if p.get('id') == SUPERPOWERS]
        self.assertEqual(mine, [(image.versions()['SUPERPOWERS_VERSION'], True)], listed)


if __name__ == '__main__':
    unittest.main()
