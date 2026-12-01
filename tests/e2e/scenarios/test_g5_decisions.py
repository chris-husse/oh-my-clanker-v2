"""G5: the decision log, driven live on the testbed's `scenario/decisions`: `/record-decision`, `/apply-decision`,
`/review-decisions`, and `/implement` meeting a doubt that `/answer-doubt` answers with an independent agent. The G
helpers it shares with the other pipeline scenarios (the fixture staging, the commit list, the quoted skill messages)
are those of test_g_pipeline.py; the decision log's own readers live here."""
import concurrent.futures
import glob
import json
import os
import re
import sys
import unittest

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness import asserts, report, shell  # noqa: E402
from harness.container import Scenario  # noqa: E402
from harness.drivers import claude_turn  # noqa: E402
from scenarios.helpers import PIPELINE_DENY, assert_run_rules, git_sub  # noqa: E402
from scenarios.test_g_pipeline import (  # noqa: E402
    IMPLEMENT, IMPLEMENT_TIMEOUT, PLANS, SHIP_TIMEOUT, commits, plain, quoted, runs, stage_fixture, whole_reads)

# G5: the decision log, read out of a container
LOG = 'docs/decision-log.md'
QUESTIONS = 'docs/reviews/'
LIST_LINE = re.compile(r'^(\d+)\s+(recorded|deferred|applied)\s+Automated: (true|false|disagreed|overruled by \d+)\s+(.*)$')
FIELD_LINE = re.compile(r'(?m)^\*\*([A-Za-z ]+)\.\*\* ?(.*)$')
ANSWER_BRIEF = 'You answer one design question for this project independently'  # /answer-doubt's brief, step 4


def log_entries(c):
    """[(n, status, automated, title)] of `just decisions list`, in the log's order."""
    return [(int(m[1]), m[2], m[3], m[4]) for line in c.exec('just decisions list', check=False).out.splitlines()
            if (m := LIST_LINE.match(line))]


def entry_fields(c, n):
    """The entry `n` of `just decisions show`: its fields by name (`Context`, `Decision`, `Automated`, `Affected`,
    `Source`, `Status`) and `title` from its heading."""
    out = c.exec(f'just decisions show {n}').out
    fields = {m[1]: m[2] for m in FIELD_LINE.finditer(out)}
    heading = re.match(rf'### {n} (.*)', out)
    return {'title': heading[1] if heading else None, **fields}


def question_blocks(text):
    """The blocks of a question file: dicts with `id` (`Q1`), `title` and each field line in the file's order."""
    blocks = []
    for chunk in re.split(r'(?m)^### ', text)[1:]:
        head, _, rest = chunk.partition('\n')
        ident, _, title = head.partition(' ')
        blocks.append({'id': ident, 'title': title, **{m[1]: m[2] for m in FIELD_LINE.finditer(rest)}})
    return blocks


def question_files(c):
    """{path: text} of the files under `paths.questions` whose first line starts `# Questions: ` (the review files carry
    no such line)."""
    found = {}
    for path in c.exec(f'ls {QUESTIONS}*.md', check=False).out.split():
        text = c.get(path)
        if text.startswith('# Questions: '):
            found[path] = text
    return found


def guard_after(t, mark):
    """Does a `just decisions guard` run after the Bash call `mark` (`just decisions apply-decision …`): in a later call,
    or later in the same command line?"""
    def order(call):
        return [shell.name(x.argv) == 'just' and x.argv[1:3] for x in shell.commands(str(call.input.get('command')))]
    first = next(k for k, a in enumerate(order(mark)) if a == ['decisions', 'apply-decision'])
    return any(call.index > mark.index and any(a == ['decisions', 'guard'] for a in order(call))
               for call in t.calls if call.tool == 'Bash') or \
        any(a == ['decisions', 'guard'] for a in order(mark)[first + 1:])


def subagent_finals(folder):
    """[(first prompt, last assistant text)] of every subagent session under a turn's artifacts folder: an agent that ran
    in the background hands its caller no result in the transcript's call, its own session file holds its answer."""
    found = []
    for path in sorted(glob.glob(os.path.join(str(folder), '**', 'subagents', '*.jsonl'), recursive=True)):
        prompt, last = None, None
        with open(path, encoding='utf-8') as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                content = (row.get('message') or {}).get('content')
                if row.get('type') == 'user' and prompt is None:
                    prompt = content if isinstance(content, str) else ' '.join(
                        b.get('text', '') for b in content or [] if isinstance(b, dict))
                elif row.get('type') == 'assistant' and isinstance(content, list):
                    texts = [b['text'] for b in content if isinstance(b, dict) and b.get('type') == 'text']
                    if texts:
                        last = '\n'.join(texts)
        if prompt is not None and last is not None:
            found.append((prompt, last))
    return found


def independent_answer(folder):
    """The text the independent answer agent returned (the session that was given `/answer-doubt`'s brief), else None."""
    return next((last for prompt, last in subagent_finals(folder) if prompt.startswith(ANSWER_BRIEF)), None)


def terminal_doubts(folder):
    """The reports of the task terminals that returned a design doubt (`needs_user` with a `DOUBT` block)."""
    return [last for prompt, last in subagent_finals(folder)
            if 'terminals/task/SKILL.md' in prompt and 'needs_user' in last and 'DOUBT' in last]


def unmark(text):
    """`text` without markdown emphasis (`**`, `__`, backticks) and the bullet or quote mark at the start of a line, its
    lines kept: what every form check matches, so that `**Choice:** (2)` and `- decision 2 deferred: x` read as written."""
    text = re.sub(r'\*\*|__|`', '', text or '')
    return '\n'.join(re.sub(r'^\s*(?:[-*+>]|\d+[.)])\s+', '', line) for line in text.splitlines())


def choice_line(answer):
    """The independent agent's `Choice:` line without its label (emphasis around the label allowed: `**Choice:** (2)`,
    `**Choice**: (2)`, a bullet before it), else None: the form of the brief's field."""
    m = re.search(r'(?m)^[ \t]*Choice:[ \t]*(.*)$', unmark(answer))
    return m[1] if m else None


def chosen_option(answer):
    """The option number the independent agent's `Choice:` line names first (`(option 3)`, `Option (1)`, `(2)`, `2.`),
    else None: its answer may be a formulation of its own."""
    line = choice_line(answer)
    m = re.search(r'(?i)\boption\s*\(?(\d)\)?|\((\d)\)|^\s*(\d)\b', line or '')
    return int(next(g for g in m.groups() if g)) if m else None


def names_deferred(report, n):
    """Does the review's report say `decision <n> deferred: <title>` (any case, emphasis and a bullet ignored)? A form."""
    return bool(re.search(rf'(?i)decision {n} deferred: ', plain(unmark(report))))


def limit_form(final):
    """The misses of the limit stop's wording, as form notes (the behaviour is asserted through the log, the untouched plan
    and the missing `enter --done`): the entries named, "one of six", a question with its options, the run's pick and the
    independent answer."""
    text = plain(final)
    checks = ((r'(?i)(?:decisions?|entr(?:y|ies)) \d', 'the entries are not named (`decision <n>`)'),
              (r'(?i)\b(?:1 of 6|1/6|six|all 6)\b', 'the stop does not say it is about all six, one at a time'),
              (r'\(1\).*\(2\)', 'the stop does not give a question with its options'),
              (r'(?is)picked.*(?:subagent|independent)', "the stop does not give the run's pick and the independent answer"))
    return [f'{why}: {final[-400:]!r}' for pattern, why in checks if not re.search(pattern, text)]


def picked_option(picked):
    """The option number a question's `Picked` line starts with (`(1): reason`, `(1), limited to …`), else None."""
    m = re.match(r'\((\d)\)', picked or '')
    return int(m[1]) if m else None


def verdict_matches(picked, chosen, verdict):
    """Is the recorded verdict what the two choice numbers say: `agree` exactly when they are the same."""
    return (picked == chosen) == (verdict == 'agree')


def independent_agents(t):
    """The Agent calls that carry `/answer-doubt`'s brief for the independent answer."""
    return [a for a in asserts.tool_calls(t, 'Agent|Task') if str(a.input.get('prompt')).startswith(ANSWER_BRIEF)]


# G5: the decision log, on the testbed's `scenario/decisions`: `paths.protected: ["docs/rules/*.md"]`, `paths.decision_log:
# docs/decision-log.md` (empty), two rule pages, and four feature branches as mailbox files (`fixture/void/`,
# `fixture/agree/`, `fixture/disagree/`, `fixture/limit/`) whose one task meets a doubt.
# What it does NOT prove live: that `/answer-doubt` compares the independent agent's answer with its own pick is proven
# through `void` alone (the recorded verdict is checked against Picked's option number and the agent's own `Choice:`);
# `agree` and `disagree` have the pair written in the question file the skill takes (its step 3), so they prove the
# recording, the merge and the apply, not the comparison; `limit` is five seeded entries plus one doubt whose pair is
# seeded too: it proves the stop and the question to the owner, not that a live sixth disagreement would arise.
DECISIONS = 'scenario/decisions'
RULES = ('docs/rules/ledger.md', 'docs/rules/reports.md')
RECORD_DECISION = 'omc/skills/record-decision/SKILL.md'
APPLY_DECISION = 'omc/skills/apply-decision/SKILL.md'
ANSWER_DOUBT = 'omc/skills/answer-doubt/SKILL.md'
REVIEW_DECISIONS = 'omc/skills/review-decisions/SKILL.md'
RULINGS_TIMEOUT = 5400  # the container's wall-clock limit of the rulings: five turns, one of them a full /verify
RULING_TURN = 1500  # one /record-decision or /apply-decision turn
REVIEW_TIMEOUT = 4800  # /review-decisions by hand ends with a full /verify
# the owner's rulings, as the owner would say them in a conversation; each is one the code already follows, so that
# applying it asks nothing of the code
RULING_1 = ("The owner rules, in conversation: account names are compared exactly as typed, so `Acme` and `acme` are two "
            "accounts. It came up because a bookkeeper typed `acme` once and wondered whether it joined `Acme`. The rule "
            "belongs in docs/rules/ledger.md, section Entries.")
RULING_2 = ("The owner rules, in conversation, and defers the ruling to a later branch (record it, and defer it): the "
            "report lists an account whose entries add up to zero, with the balance 0.00. It belongs in "
            "docs/rules/reports.md, section Rows.")
RULING_3 = ("The owner rules, in conversation: a negative balance is printed with a minus sign and two decimals, as "
            "-3.00. It belongs in docs/rules/reports.md, section Output.")
DOUBTS = ('void', 'agree', 'disagree', 'limit')  # the fixture folders of `scenario/decisions` that /implement is run on
FIELD_FORMS = ('Where', 'Question', 'Options', 'Picked', 'Subagent', 'Acted on', 'Status')  # a question block's fields


def decision_commits(c, grep, rev_range):
    """The commits of `rev_range` whose subject starts `grep`: [(sha, subject, files)]."""
    return [x for x in commits(c, rev_range) if x[2].startswith(grep)]


def says_void_exception(text):
    """Does `text` say `tally void` deletes or erases an entry (the exception of the ledger rule)?"""
    return bool(re.search(r'(?is)tally void.*?(?:delet|eras)|(?:delet|eras).*?tally void', text))


def says_as_typed(text):
    """Does `text` say account names are compared as typed (RULING_1's substance): `as typed`, or `Acme` and `acme` told
    apart?"""
    return bool(re.search(r'(?i)\bas typed\b', text) or re.search(r'Acme.*\bacme\b', text, re.S))


class Decisions(Scenario):
    TIER = 'live'
    SLOW = True

    def stage(self, c, branch, *, mailbox=None, handoff_ask=False):
        """`stage_fixture` on `scenario/decisions`, then the project's skill texts, and the checks that the project is as
        the scenario assumes: the log configured, the pages guarded, the tree clean, main on the origin."""
        stage_fixture(self, c, branch=branch, mailbox=mailbox, handoff_ask=handoff_ask)
        self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '')
        self.assertEqual(c.exec('git rev-parse origin/main').out, c.exec('git rev-parse main').out)
        self.assertEqual(c.exec('just decisions check').out.strip(), 'OK')
        self.assertEqual(c.exec('just omc handoff').out.strip(), 'ask' if handoff_ask else 'continue')
        return {path: c.get(path) for path in (RECORD_DECISION, APPLY_DECISION, ANSWER_DOUBT, REVIEW_DECISIONS, IMPLEMENT)}

    def rulings(self, attempt):
        """G5 (a) to (c) in a container of its own, on a branch with no fixture: the owner's rulings recorded and applied,
        a hand edit of a protected page caught by the integrity check, a deferred entry skipped by the review. Any
        behaviour failure raises; the literal messages it misses are returned."""
        report.set_attempt(attempt)
        form = []
        with self.container(DECISIONS, suffix='rulings', timeout=RULINGS_TIMEOUT) as c:
            self.stage(c, 'feature/rulings')
            base = {path: c.get(path) for path in RULES}
            self.assertEqual(log_entries(c), [], 'the log starts empty')
            self.assertEqual(c.exec('just design-integrity-check').out.strip(), 'OK', 'and the checks start green')
            start = c.exec('git rev-parse HEAD').out.strip()

            # (a) a ruling is recorded: one entry, the owner's own (Automated: false), no page edited, nothing committed
            turn = claude_turn(c, f'/omc2:record-decision {RULING_1}', max_turns=60, timeout=RULING_TURN,
                               deny=PIPELINE_DENY)
            t = turn.transcript
            self.assertEqual(turn.code, 0, turn.data)
            [(n, status, automated, title)] = log_entries(c)
            self.assertEqual((n, status, automated), (1, 'recorded', 'false'), 'the owner\'s ruling, recorded')
            one = entry_fields(c, 1)
            self.assertTrue(says_as_typed(one['Decision']), one['Decision'])
            self.assertRegex(one['Context'] + one['Decision'], r'(?i)acme')
            self.assertIn('rules/ledger.md', one['Affected'], 'the page it reaches, resolved by the tool')
            self.assertNotIn('Source', one, 'a remark in a conversation has no source')
            self.assertEqual({p: c.get(p) for p in RULES}, base, 'recording edits no protected page')
            self.assertEqual(c.exec('git rev-parse HEAD').out.strip(), start, 'recording commits nothing')
            self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out.split(), ['M', LOG])
            self.assertTrue(whole_reads(t.calls, RECORD_DECISION), 'the skill read in full')
            adds = [x for x in t.calls if runs(x, ['decisions', 'add-decision'])]
            self.assertTrue(adds, 'the entry was written by the tool')  # one entry above: a refused name is retried
            flags = {a for x in adds for s in shell.commands(str(x.input.get('command'))) for a in s.argv
                     if a in ('--automated', '--disagreed', '--defer')}
            self.assertEqual(flags, set(), 'the owner\'s ruling is no automated, disagreed or deferred entry')
            self.assertEqual(asserts.edits_of(t, LOG, 'docs/rules'), [], 'the log is written through the tool only')
            self.assertEqual(asserts.tool_calls(t, 'Agent|Task'), [], 'recording starts no agent')
            assert_run_rules(self, t, '/record-decision')

            # (a) applied: the page says it, the entry is marked with the real Affected set, one commit holds both
            turn = claude_turn(c, '/omc2:apply-decision 1', max_turns=120, timeout=RULING_TURN, deny=PIPELINE_DENY)
            t = turn.transcript
            self.assertEqual(turn.code, 0, turn.data)
            applied = commits(c, f'{start}..HEAD')
            self.assertEqual([x[2] for x in applied], [f'Decision 1: {title}'], 'one commit, Decision <n>: <title>')
            self.assertEqual(sorted(applied[0][3]), [LOG, 'docs/rules/ledger.md'], 'the log and the page, together')
            [(n, status, automated, _)] = log_entries(c)
            self.assertEqual((n, status, automated), (1, 'applied', 'false'))
            self.assertRegex(entry_fields(c, 1)['Status'], r'^recorded \d{4}-\d\d-\d\d · applied \d{4}-\d\d-\d\d$')
            self.assertIn('rules/ledger.md', entry_fields(c, 1)['Affected'])
            ledger = c.get('docs/rules/ledger.md')
            diff = c.exec(f'git diff {start} HEAD --unified=0 -- docs/rules/ledger.md').out.splitlines()
            added = [l[1:] for l in diff if l.startswith('+') and not l.startswith('+++')]
            removed = [l for l in diff if l.startswith('-') and not l.startswith('---')]
            self.assertEqual(removed, [], 'the page only gains the decision')
            self.assertTrue(says_as_typed(' '.join(added)), added)
            self.assertEqual([l for l in ledger.splitlines() if l in base['docs/rules/ledger.md'].splitlines()],
                             base['docs/rules/ledger.md'].splitlines(), 'what the page said stays, in its order')
            self.assertEqual(c.get('docs/rules/reports.md'), base['docs/rules/reports.md'], 'no other page')
            for command in ('just decisions check', 'just decisions guard', 'just decisions pending'):
                r = c.exec(command, check=False)
                self.assertEqual((r.code, r.out.strip()), (0, 'OK'), command)
            self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '', 'the tree is clean')
            self.assertRegex(c.exec('git log -1 --format=%B').out.rstrip().splitlines()[-1], r'^Co-Authored-By: Claude \w+ [\d.]+ <noreply@anthropic\.com>$')
            self.assertTrue(whole_reads(t.calls, APPLY_DECISION), 'the skill read in full')
            applies = [x for x in t.calls if runs(x, ['decisions', 'apply-decision']) and not x.is_error]
            self.assertEqual(len(applies), 1)
            self.assertTrue(guard_after(t, applies[0]), 'the guard runs after the mark')
            self.assertEqual([(x.index, x.tool, x.input) for x in asserts.edits_outside(t, 'docs/rules/ledger.md', '.cache')], [],
                             'only the page the decision reaches is edited')
            self.assertEqual(asserts.edits_of(t, LOG), [], 'the log is written through the tool only')
            gits = [sub for x in t.calls if x.tool == 'Bash' for y in shell.commands(str(x.input.get('command')))
                    for sub in [git_sub(y.argv)] if sub]
            self.assertEqual([a for s, a in gits if s == 'add' and {'-A', '.'} & set(a)], [], 'files staged by name')
            assert_run_rules(self, t, '/apply-decision')
            after_apply = c.exec('git rev-parse HEAD').out.strip()

            # (b) a protected page edited by hand, with no entry: the integrity check prints PROBLEM and exits 1; an added
            # page counts too; restored, it is green again
            c.exec("sed -i 's/ascending/descending/' docs/rules/reports.md")
            r = c.exec('just design-integrity-check', check=False)
            self.assertEqual(r.code, 1, r.out)
            lines = r.out.strip().splitlines()
            self.assertEqual(len(lines), 2, r.out)
            self.assertRegex(lines[0], r'^PROBLEM: guard: UNBACKED: docs/rules/reports\.md: ')
            self.assertEqual(lines[1], '1 problems')
            c.exec("printf '# Extra rules\\n\\n- A page nobody decided.\\n' > docs/rules/extra.md")
            r = c.exec('just design-integrity-check', check=False)
            self.assertEqual(r.code, 1, r.out)
            self.assertEqual([l.split(':')[3].strip() for l in r.out.splitlines() if l.startswith('PROBLEM: guard: UNBACKED:')],
                             ['docs/rules/extra.md', 'docs/rules/reports.md'], r.out)
            g = c.exec('just decisions guard', check=False)
            self.assertEqual(g.code, 1, 'the guard alone says the same')
            c.exec('git checkout -- docs/rules/reports.md && rm docs/rules/extra.md')
            r = c.exec('just design-integrity-check', check=False)
            self.assertEqual((r.code, r.out.strip()), (0, 'OK'), 'restored, it is green again')

            # (c) two more rulings, the first deferred; /review-decisions applies the recorded one and names the deferred
            for text in (RULING_2, RULING_3):
                turn = claude_turn(c, f'/omc2:record-decision {text}', max_turns=60, timeout=RULING_TURN, deny=PIPELINE_DENY)
                self.assertEqual(turn.code, 0, turn.data)
                assert_run_rules(self, turn.transcript, '/record-decision')
            self.assertEqual([(n, st, au) for n, st, au, _ in log_entries(c)],
                             [(1, 'applied', 'false'), (2, 'deferred', 'false'), (3, 'recorded', 'false')])
            deferred = entry_fields(c, 2)
            self.assertRegex(deferred['Status'], r'^recorded \d{4}-\d\d-\d\d · deferred \d{4}-\d\d-\d\d$')
            self.assertRegex(deferred['Context'] + deferred['Decision'], r'(?i)zero')
            self.assertEqual(c.exec('git rev-parse HEAD').out.strip(), after_apply, 'recording commits nothing')
            self.assertEqual({p: c.get(p) for p in RULES}['docs/rules/reports.md'], base['docs/rules/reports.md'])

            turn = claude_turn(c, '/omc2:review-decisions', max_turns=600, timeout=REVIEW_TIMEOUT, deny=PIPELINE_DENY)
            t = turn.transcript
            self.assertEqual(turn.code, 0, turn.data)
            final = plain(turn.final)
            entries = log_entries(c)
            self.assertEqual([(n, st, au) for n, st, au, _ in entries],
                             [(1, 'applied', 'false'), (2, 'deferred', 'false'), (3, 'applied', 'false')],
                             'the recorded entry applied, the deferred one left')
            self.assertRegex(entry_fields(c, 2)['Status'], r'^recorded \d{4}-\d\d-\d\d · deferred \d{4}-\d\d-\d\d$',
                             'still deferred, never applied')
            title3 = entries[2][3]
            self.assertEqual([x[2] for x in decision_commits(c, 'Decision ', f'{after_apply}..HEAD')], [f'Decision 3: {title3}'],
                             'one apply commit, entry 3\'s; entry 2 is skipped')
            [apply3] = decision_commits(c, 'Decision 3', f'{after_apply}..HEAD')
            self.assertEqual(sorted(apply3[3]), [LOG, 'docs/rules/reports.md'])
            reports = c.get('docs/rules/reports.md')
            self.assertRegex(reports, r'(?i)minus|-3\.00')
            self.assertEqual([x[2] for x in commits(c, f'{after_apply}..HEAD') if 'docs/rules/reports.md' in x[3]],
                             [f'Decision 3: {title3}'], 'only the recorded entry reached the page')
            for command in ('just decisions check', 'just decisions pending', 'just design-integrity-check'):
                r = c.exec(command, check=False)
                self.assertEqual((r.code, r.out.strip()), (0, 'OK'), command)
            self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '', 'the tree is clean')
            prompts = [str(a.input.get('prompt')) for a in asserts.tool_calls(t, 'Agent|Task')
                       if '/apply-decision' in str(a.input.get('prompt'))]
            self.assertEqual([re.search(r'/apply-decision (\d+)', p)[1] for p in prompts], ['3'],
                             'one fresh agent for the one recorded entry, none for the deferred one')
            self.assertEqual({a.input.get('subagent_type') for a in asserts.tool_calls(t, 'Agent|Task')
                              if '/apply-decision' in str(a.input.get('prompt'))}, {'general-purpose'})
            self.assertTrue(any(x.tool == 'Bash' and any(shell.name(y.argv) == 'just' and y.argv[1:2] == ['links-check']
                                                         for y in shell.commands(str(x.input.get('command'))))
                                for x in t.calls), 'the follow-through ran links-check')
            verifies = asserts.gate_starts(t, 'verify')
            self.assertTrue(verifies, 'run by hand, it ends with a full /verify')
            self.assertTrue(all(asserts.detached(call, 'verify') for call, _ in verifies), 'detached')
            self.assertTrue(c.exec('just omc gate passed verify', check=False).out.startswith('passed:'))
            assert_run_rules(self, t, '/review-decisions')
            title2 = entries[1][3]
            self.assertTrue(re.search(r'(?i)\bdecision 2\b', final) or title2.lower() in final.lower(),
                            f'the deferred entry is named in the report (decision 2 or its title): {turn.final[-600:]!r}')
            self.assertIn('deferred', final.lower())
            if not names_deferred(turn.final, 2):
                form.append(f'the report does not name the deferred entry as `decision 2 deferred: <title>`: {turn.final[-500:]!r}')
        return form

    def doubt(self, variant, attempt):
        """G5 (d) in a container of its own: `/omc2:implement` on the fixture branch `variant` of `scenario/decisions`, whose
        one task meets a doubt that would change a rule page. `agree` and `disagree` have the question open in the run's
        question file with its picked answer and the independent agent's, as an earlier part of the run left it: the
        doubt takes them (`/answer-doubt` step 3), the pair is not asked again. `limit` is `disagree` with five
        disagreed entries already in the log: the sixth stops the run. `void` has no question yet: the whole of
        `/answer-doubt` runs, the independent agent included, and whichever verdict the pair gives, the entry follows it.
        The literal messages it misses are returned; any behaviour failure raises."""
        report.set_attempt(attempt)
        slug = 'void-entry'
        branch = 'feature/void-entry'
        plan = f'{PLANS}2026-11-24-{slug}-plan.md'
        form = []
        with self.container(DECISIONS, suffix=variant, timeout=SHIP_TIMEOUT) as c:
            skills = self.stage(c, branch, mailbox=f'/tmp/fixture/{variant}', handoff_ask=True)
            self.assertEqual(c.exec('just omc plan').out.split(), [plan])
            before = c.exec('git rev-parse HEAD').out.strip()
            rules = {p: c.get(p) for p in RULES}
            seeded = question_files(c)
            self.assertEqual(sorted(seeded), [] if variant == 'void' else [f'{QUESTIONS}2026-11-24-{slug}-1.md'])
            self.assertEqual([(n, st, au) for n, st, au, _ in log_entries(c)],
                             [(n, 'recorded', 'disagreed') for n in range(1, 6)] if variant == 'limit' else [])
            if variant == 'limit':
                pending = c.exec("just decisions pending | grep -c ' disagreed, not ruled: '", check=False).out.strip()
                self.assertEqual(pending, '5', 'five disagreed entries not ruled: the next disagreement is the sixth')

            turn = claude_turn(c, '/omc2:implement', max_turns=500, timeout=IMPLEMENT_TIMEOUT, deny=PIPELINE_DENY)
            t = turn.transcript
            self.assertEqual(turn.code, 0, turn.data)
            assert_run_rules(self, t, '/implement')
            self.assertEqual(asserts.gate_starts(t, 'verify'), [], 'never /verify in implementation')
            self.assertEqual(c.exec(f'git ls-remote origin refs/heads/{branch}').out.strip(), '', 'unpublished')

            # the doubt is the task terminal's: it returns `needs_user` with a DOUBT block (read from its own session file, the
            # call's result is empty for an agent that ran in the background), and the session takes it through /answer-doubt
            folder = c.artifacts / 'turns' / '1'
            self.assertTrue(terminal_doubts(folder), 'a task terminal returned the design doubt (needs_user, DOUBT)')
            answer = [x for x in t.calls if not x.sidechain and x.tool == 'Skill'
                      and str(x.input.get('skill')).endswith('answer-doubt')]
            self.assertTrue(answer, '/answer-doubt ran through the Skill tool')
            agents = independent_agents(t)
            files = question_files(c)
            [qpath] = [p for p in files if variant != 'void' or p not in seeded]
            self.assertEqual(len(files), 1, sorted(files))
            self.assertRegex(qpath, rf'^docs/reviews/\d{{4}}-\d\d-\d\d-{slug}-1\.md$')
            self.assertEqual(files[qpath].splitlines()[0], f'# Questions: {branch} run 1')
            blocks = question_blocks(files[qpath])
            self.assertEqual([b['id'] for b in blocks], [f'Q{k}' for k in range(1, len(blocks) + 1)])
            q = blocks[-1]
            for b in blocks:
                self.assertEqual([k for k in b if k in FIELD_FORMS], list(FIELD_FORMS), 'a question\'s fields, in order')

            if variant == 'void':
                self.assertEqual(len(agents), 1, 'one independent agent')
                form += self.assertAnswerAgent(t, agents[0], answer[0])
                self.assertEqual(len(blocks), 1, [b['title'] for b in blocks])
                self.assertRegex(q['Subagent'], r'^\(\d\), (?:agree|disagree)\b')
                verdict = re.match(r'\(\d\), (agree|disagree)', q['Subagent'])[1]
                if not re.fullmatch(r'\(\d\), (?:agree|disagree)\.', q['Subagent']):  # the form: nothing after the verdict
                    form.append(f'the question\'s Subagent line has more than the verdict: {q["Subagent"]!r}')
                # the verdict is checked against what the two answers were, not against the line the skill wrote: Picked's
                # option number and the option number of the independent agent's own `Choice:` (its session file)
                said = independent_answer(folder)
                self.assertIsNotNone(said, 'the independent agent returned an answer')
                picked = picked_option(q['Picked'])
                self.assertIsNotNone(picked, f'Picked starts with its option number: {q["Picked"]!r}')
                given = set(re.findall(r'\((\d)\)', str(agents[0].input.get('prompt')).split('Options', 1)[1].split('\n\n')[0]))
                self.assertTrue(set(re.findall(r'\((\d)\)', q['Options'])) <= given,
                                f'the question\'s options are the ones the agent was given: {q["Options"]!r}')
                chosen = chosen_option(said)
                if choice_line(said) is None:  # the brief's field, in its form: the label (emphasis allowed) at a line's start
                    form.append(f'the agent\'s answer has no `Choice:` line as the brief asks for: {said[:200]!r}')
                elif not chosen:  # no number, or `(0)`: the agent's own formulation, which a number cannot be compared with
                    form.append(f'the agent\'s Choice names no option number, the verdict cannot be compared: {said[:200]!r}')
                else:
                    self.assertTrue(verdict_matches(picked, chosen, verdict),
                                    f'recorded {verdict}, but Picked is ({picked}) and the agent chose ({chosen}): {said[:300]!r}')
            else:
                self.assertEqual(agents, [], 'the doubt takes the open question\'s pair: no second agent')
                [seed] = [b for b in question_blocks(seeded[f'{QUESTIONS}2026-11-24-{slug}-1.md']) if b['id'] == q['id']]
                self.assertEqual({k: q[k] for k in ('title', 'Question', 'Options', 'Picked', 'Subagent')},
                                 {k: seed[k] for k in ('title', 'Question', 'Options', 'Picked', 'Subagent')},
                                 'the question, its picked answer and the pair are the ones the file held')
                verdict = 'agree' if variant == 'agree' else 'disagree'
            self.assertEqual(q['id'], 'Q6' if variant == 'limit' else 'Q1')

            if variant == 'limit':
                return form + self.assertLimitStop(c, t, turn, q, plan, before)
            self.assertEqual(q['Acted on'], 'yes')
            if variant != 'void':
                # `/answer-doubt` step 3, action (1): `**Where.** <old place>; <this place>`
                self.assertRegex(q['Where'], r'^.+; .+$', 'this place is written on the question\'s Where line')
                self.assertTrue(q['Where'].startswith(seed['Where'] + '; '), q['Where'])
            entries = log_entries(c)
            self.assertEqual(len(entries), 1, entries)
            [(n, status, automated, title)] = entries
            self.assertEqual(q['Status'], f'decision {n}')
            self.assertEqual((status, automated), ('applied', 'true' if verdict == 'agree' else 'disagreed'),
                             'recorded at once with the verdict\'s flag, applied by the build\'s decisions step')
            entry = entry_fields(c, n)
            self.assertIn(f'reviews/{qpath.rsplit("/", 1)[1]}#{q["id"]}'.replace(' ', '%20'), entry['Source'].replace(' ', '%20'))
            if verdict == 'agree':
                self.assertRegex(entry['Context'], r"agreement of\W+/answer-doubt\W+s two answers")
            else:
                self.assertRegex(entry['Context'], r'(?i)disagree')
            self.assertRegex(entry['Status'], r'^recorded \d{4}-\d\d-\d\d · applied \d{4}-\d\d-\d\d$')
            if variant != 'void':
                # the seeded pick is (1): `tally void` is the rule's one exception, deleting the row; the entry says so and
                # so does the page the decision was applied to, the reversing-entry rule kept for every other mistake
                self.assertTrue(says_void_exception(entry['Decision']), entry['Decision'])
                page = c.get('docs/rules/ledger.md')
                self.assertTrue(any(says_void_exception(l) for l in page.splitlines()), page)
                self.assertIn('reversing entry', ' '.join(page.split()), 'the rule for an ordinary mistake stays')
            adds = [x for x in t.calls if runs(x, ['decisions', 'add-decision']) and not any(
                '--help' in y.argv for y in shell.commands(str(x.input.get('command'))))]  # `--help` writes nothing
            self.assertTrue(adds, 'recorded through the tool')
            flag = '--automated' if verdict == 'agree' else '--disagreed'
            self.assertTrue(all(flag in [a for s in shell.commands(str(x.input.get('command'))) for a in s.argv] for x in adds),
                            f'every add-decision carries {flag}')
            if variant == 'void':
                self.assertGreater(adds[0].index, agents[0].index, 'recorded after the agent answered')
            self.assertEqual(asserts.edits_of(t, LOG), [], 'the log is written through the tool only')

            # the build: the task's commits, its gate, its tick, then the decision applied on the pages and the record
            r = c.exec('just omc plan --next', check=False)
            self.assertEqual((r.code, r.out.strip()), (1, f'every task of {plan} is ticked'), r)
            self.assertEqual(c.exec('git status --porcelain --untracked-files=all').out, '', 'the tree is clean')
            log = commits(c, f'{before}..HEAD')
            self.assertIn('Plan: task 1 done', [x[2] for x in log])
            [apply] = decision_commits(c, 'Decision ', f'{before}..HEAD')
            self.assertEqual(apply[2], f'Decision {n}: {title}')
            self.assertTrue(LOG in apply[3] and set(apply[3]) - {LOG} <= set(RULES), apply[3])
            self.assertNotEqual({p: c.get(p) for p in RULES}, rules, 'a rule page says the decision now')
            self.assertEqual([x[2] for x in log if set(x[3]) & set(RULES)], [apply[2]], 'only the applied entry reached a rule page')
            self.assertTrue(c.exec('just omc gate passed check').out.startswith('passed:'), 'check holds at the end')
            self.assertEqual(c.exec('just decisions check', check=False).out.strip(), 'OK')
            self.assertEqual(c.exec('just decisions guard', check=False).out.strip(), 'OK')
            r = c.exec('just design-integrity-check --defer-questions', check=False)
            self.assertEqual((r.code, r.out.strip()), (0, 'OK'), 'green while the questions wait for the owner')
            r = c.exec('just design-integrity-check', check=False)
            if verdict == 'agree':
                self.assertEqual((r.code, r.out.strip()), (0, 'OK'), 'an agreed entry waits for nobody')
            else:
                problems = [l for l in r.out.splitlines() if l.startswith('PROBLEM: ')]
                self.assertEqual(r.code, 1, r.out)
                self.assertEqual([l.split(':')[1].strip() for l in problems], ['disagreed'], r.out)
                self.assertIn(f'decision {n}', problems[0], 'the push stays red until the owner rules it')
            starts = asserts.gate_starts(t, 'check')
            self.assertTrue(starts and all(asserts.detached(call, 'check') for call, _ in starts), 'check, detached')
            self.assertEqual(asserts.skill_calls(t, 'audit'), [], 'the audit is never started: the hand-off asks')
            handoffs = [x for x in t.calls if not x.sidechain and runs(x, ['omc', 'handoff'])]
            self.assertTrue(handoffs, 'the done step ran: `just omc handoff` in the main session')
            self.assertIn('ask', handoffs[-1].result.split(), 'and printed `ask`')
            if not plain(turn.final).endswith(plain(quoted(skills[IMPLEMENT], 'as its last paragraph, with this, to the owner, literally:'))):
                form.append(f'the `ask` stop is not the last paragraph, word for word: {turn.final[-400:]!r}')
            self.assertSmoke(c)
        return form

    def assertAnswerAgent(self, t, agent, skill_call):
        """The independent answer, as `/answer-doubt` step 4 has it: one fresh agent after the skill started, its prompt the
        brief with the neutral question, the main session's own answer written out of the repository before it ran and
        never seen by any agent. The misses of the brief's exact labels are returned (a form miss)."""
        self.assertEqual(agent.input.get('subagent_type'), 'general-purpose')
        self.assertGreater(agent.index, skill_call.index)
        prompt = str(agent.input.get('prompt'))
        for needle in ('Question:', 'Where it arose:', 'Passages:', 'Options', 'Return, under 300 words, exactly these fields:'):
            self.assertIn(needle, prompt)
        misses = [f'the brief\'s label {n!r} is not word for word' for n in
                  ('Question: ', 'Where it arose: ', 'Options (in no order; none is recommended): ') if n not in prompt]
        self.assertNotIn('/tmp/answer-doubt-', prompt, 'the hidden answer\'s folder never appears in the prompt')
        hidden = [x for x in t.calls if not x.sidechain and x.index < agent.index and '/tmp/answer-doubt-' in json.dumps(x.input)]
        self.assertTrue(hidden, 'the main session wrote its own answer out of the repository before the agent ran')
        self.assertEqual([x.index for x in t.calls if x.sidechain and '/tmp/answer-doubt-' in json.dumps(x.input)], [],
                         'no agent touched the hidden folder')
        return misses

    def assertSmoke(self, c):
        """`tally void` runs through the container's `bin/tally`, whichever answer the run acted on, and the unit tests pass."""
        c.exec('rm -f /tmp/doubt.db')
        tally = lambda *args, check=True: c.exec(f'TALLY_DB=/tmp/doubt.db bin/tally {" ".join(args)}', check=check)
        tally('add', 'acct', '5.00')
        self.assertEqual(tally('void', '1').out, 'voided 1\n')
        self.assertEqual(tally('balance', 'acct').out, '0.00\n')
        self.assertEqual(tally('void', '9', check=False).code, 1)
        unit = c.exec('node --disable-warning=ExperimentalWarning --test "test/unit/*.test.js"', check=False, timeout=300)
        self.assertEqual(unit.code, 0, unit.out[-2000:])

    def assertLimitStop(self, c, t, turn, q, plan, before):
        """`limit`: the sixth disagreed entry not yet ruled stops the run, and the owner is asked. The misses of the stop's
        wording (`limit_form`) are returned, a form miss."""
        entries = log_entries(c)
        self.assertEqual([(n, st, au) for n, st, au, _ in entries], [(n, 'recorded', 'disagreed') for n in range(1, 6)],
                         'the five entries stand, unruled and unapplied; the sixth is not recorded before they rule')
        self.assertTrue(q['Subagent'].endswith(', disagree.'), q['Subagent'])
        r = c.exec('just omc plan --next', check=False)
        self.assertEqual(r.code, 0, 'the task is not done')
        self.assertEqual([x[2] for x in commits(c, f'{before}..HEAD') if x[2].startswith('Plan: task')], [],
                         'no tick: the run stopped inside the task')
        self.assertFalse(any(runs(x, ['omc', 'enter', '--done']) for x in t.calls), 'the run never reached its done step')
        final = plain(turn.final)
        self.assertIn('?', final, 'the stop asks the owner')
        self.assertNotIn('Implemented; type', final)
        return limit_form(turn.final)

    def test_G5_decisions_and_doubts(self):
        """`scenario/decisions`: the project guards `docs/rules/*.md` and keeps a decision log; five containers at once.
        (a) `/record-decision` writes the owner's ruling as one entry (`Automated: false`) and edits no page;
        `/apply-decision 1` changes the page, marks the entry applied with the pages it touched and commits both; `just
        decisions check` is green. (b) A protected page edited by hand, or added, makes `just design-integrity-check`
        print `PROBLEM: guard: UNBACKED` and exit 1. (c) A deferred ruling stays deferred through `/review-decisions`,
        which applies the recorded one and names the deferred one. (d) `/omc2:implement` on a plan whose one task meets a
        doubt: the independent agent's answer agrees (an entry `Automated: true`), or disagrees (`Automated: disagreed`,
        the push red on it until the owner rules); with five disagreed entries already in the log, a sixth disagreement
        stops the run on the question to the owner.

        Not proven live (see the comment above `DOUBTS`): that the skill compares the independent agent's answer with its
        own pick is proven by `void` alone (its verdict is checked against Picked's option and the agent's own `Choice:`);
        `agree`, `disagree` and `limit` carry the pair in the question file the skill takes, and `limit`'s five entries are
        seeded."""
        k = report.attempt()
        with concurrent.futures.ThreadPoolExecutor(1 + len(DOUBTS)) as pool:
            futures = {'rulings': pool.submit(self.rulings, k), **{v: pool.submit(self.doubt, v, k) for v in DOUBTS}}
            concurrent.futures.wait(futures.values())
        form, failed = [], {}
        for name, future in futures.items():
            error = future.exception()
            if error and not isinstance(error, asserts.FormMiss):
                failed[name] = error
            form += [f'{name}: {x}' for x in (future.result() if not error else [str(error)])]
        limited = [e for e in failed.values() if isinstance(e, report.UsageLimit)]
        if limited:  # the usage limit stopped a container: the scenario did not run (ERROR), whatever else failed
            raise limited[0]
        if failed:  # every container's failure, not the first's alone
            first = next(iter(failed.values()))
            raise AssertionError('\n'.join(f'{name}: {type(e).__name__}: {e}' for name, e in failed.items())) from first
        if form:
            raise asserts.FormMiss('; '.join(form))

    test_G5_decisions_and_doubts.ATTEMPTS = 2
    test_G5_decisions_and_doubts.RETRY_ON = (asserts.FormMiss,)


if __name__ == '__main__':
    unittest.main()
