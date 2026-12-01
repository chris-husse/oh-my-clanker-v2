"""Tests of omc/tools/lint.py, `just omc lint` (lint checks names, not the flow). Run from
the repository root:
UV_PROJECT_ENVIRONMENT=.cache/venv uv run --frozen python -I -X pycache_prefix=.cache/pycache omc/tools/test_omc_lint.py
Each case writes a temporary root: a justfile with `check` that imports omc/omc.just with `decisions` and `omc`, `omc/skills/record-decision`,
one pipeline skill `design` (steps `fresh` and `done`) and its link, one terminal `rebase`, one gate terminal `check`
and its link; no git is needed. The last case lints the real tree (in v2, a scratch
layout of its working tree's omc/)."""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves the script's directory off the path
import lint  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
DESIGN = 'omc/pipeline/design/SKILL.md'
REBASE = 'omc/terminals/rebase/SKILL.md'
CHECK = 'omc/terminals/check/SKILL.md'


INSTALL_HELPERS = ('skill_links', 'shipped', 'link_skills', 'import_omc_just')


def v2_installer(repo):
    """v2's install/install.py, loaded by its path, when [repo] is v2: no omc/VERSION (every installed project has
    one) and an install/install.py with install's helpers; else None, and a project's own script is never loaded."""
    path = os.path.join(repo, 'install', 'install.py')
    if os.path.exists(os.path.join(repo, 'omc', 'VERSION')) or not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location('omc_v2_install', path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        return None
    return module if all(hasattr(module, name) for name in INSTALL_HELPERS) else None

JUSTFILE = '''# The project's own recipes, and omc's from the file it imports
import 'omc/omc.just'

# The fast gate
check *ARGS:
    omc/bin/check "$@"
'''

OMC_JUST = '''omc_py := "uv run"

[positional-arguments]
decisions *ARGS:
    {{omc_py}} omc/tools/decisions/decisions.py "$@"

[positional-arguments]
omc *ARGS:
    {{omc_py}} omc/tools/omc.py "$@"
'''

DESIGN_SKILL = '''---
name: design
description: "The design phase. /design <step-id> enters at that step."
disable-model-invocation: true
---

# /design

## `fresh` — bring the branch onto main

▣ `rebase` with `squash: no`; ✓ `just omc git rebased-on`, then `just omc enter design` and `just omc models high`.
A ruling is recorded through `/record-decision`; then on to `done`.

```sh
ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && just omc gate passed check)
```

## `done` — the end

`just decisions check` and `just check --detach`; a red one → back to `fresh`. `/design done` enters here.
'''

REBASE_SKILL = '''---
name: rebase
description: Rebase the branch onto main and say what moved.
---

# rebase

Run `just omc rebase --squash`; report the files of a conflict.

`OUTCOME {"outcome": "rebased", "old_base": "<sha>", "new_base": "<sha>"}`
'''

CHECK_SKILL = '''---
name: check
description: "Run the fast gate, `just check`, fix and rerun until green."
---

# check

Run `just check`; fix what is red and run it again.

`OUTCOME {"outcome": "passed"}`
'''

FILES = {'justfile': JUSTFILE, 'omc/omc.just': OMC_JUST, DESIGN: DESIGN_SKILL, REBASE: REBASE_SKILL, CHECK: CHECK_SKILL,
         'omc/skills/record-decision/SKILL.md': '---\nname: record-decision\ndescription: Record a ruling.\n---\n'}


class LintTest(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        for path, text in FILES.items():
            self.write(path, text)

    def path(self, rel):
        return os.path.join(self.root, rel)

    def write(self, rel, text):
        os.makedirs(os.path.dirname(self.path(rel)), exist_ok=True)
        with open(self.path(rel), 'w', encoding='utf-8') as f:
            f.write(text)

    def read(self, rel):
        with open(self.path(rel), encoding='utf-8') as f:
            return f.read()

    def append(self, rel, text):
        """Append [text] to [rel]; the line number of its first line."""
        before = self.read(rel)
        self.write(rel, before + text)
        return before.count('\n') + 1

    def replace(self, rel, old, new):
        text = self.read(rel)
        self.assertIn(old, text)
        self.write(rel, text.replace(old, new, 1))

    def problems(self):
        """(path, line, kind) of each PROBLEM line of lint.lint."""
        found = []
        for p in lint.lint(self.root):
            self.assertTrue(p.startswith('PROBLEM: '), p)
            path, line, kind, _ = p[len('PROBLEM: '):].split(':', 3)
            found.append((path, int(line), kind.strip()))
        return found

    def omc(self, *args):
        return subprocess.run((sys.executable, '-I', os.path.join(HERE, 'omc.py'), *args), capture_output=True,
                              text=True)

    def test_a_sound_tree_is_green(self):
        self.assertEqual(lint.lint(self.root), [])
        r = self.omc('lint', '--root', self.root)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'OK\n', ''))

    def test_the_command_line_lists_the_problems(self):
        at = self.append(DESIGN, '`just frobnicate`\n')
        r = self.omc('lint', '--root', self.root)
        self.assertEqual(r.returncode, 1, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), 2, r.stdout)
        self.assertTrue(lines[0].startswith(f'PROBLEM: {DESIGN}:{at}: recipe: '), lines[0])
        self.assertEqual(lines[1], '1 problems')

    def test_a_root_without_omc_is_refused(self):
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        r = self.omc('lint', '--root', empty.name)
        self.assertEqual((r.returncode, r.stdout), (2, ''))
        self.assertTrue(r.stderr.startswith('error: '), r.stderr)

    def test_a_missing_terminal_is_red(self):
        at = self.append(DESIGN, '▣ harden over the record, then ▣ `rebase` again.\n')
        self.assertEqual(self.problems(), [(DESIGN, at, 'terminal')])

    def test_a_mark_ending_a_sentence_is_read(self):
        self.append(DESIGN, 'Then ▣ rebase. Again ▣ `rebase`: ▣ rebase/again.\n')
        self.assertEqual(self.problems(), [])
        at = self.append(DESIGN, 'Then ▣ harden. And ▣ verify: on it.\n')
        self.assertEqual(self.problems(), [(DESIGN, at, 'terminal'), (DESIGN, at, 'terminal')])

    def test_a_command_ending_a_sentence_is_read(self):
        self.append(DESIGN, '```\nRun just check. Then just omc gate passed: done.\n```\n')
        self.assertEqual(self.problems(), [])
        at = self.append(DESIGN, '```\nRun just frobnicate. Then just omc gate pass.\n```\n')
        self.assertEqual(self.problems(), [(DESIGN, at + 1, 'recipe'), (DESIGN, at + 1, 'verb')])

    def test_an_unknown_verb_is_red(self):
        at = self.append(DESIGN, 'Then `just omc frobnicate --now`.\n')
        self.assertEqual(self.problems(), [(DESIGN, at, 'verb')])

    def test_an_unknown_sub_verb_is_red(self):
        at = self.append(DESIGN, 'Then `just omc gate pass check`; `just omc gate passed <check|verify>`.\n')
        self.assertEqual(self.problems(), [(DESIGN, at, 'verb')])

    def test_an_unknown_recipe_is_red(self):
        at = self.append(DESIGN, '```sh\njust check\njust frobnicate --now\n```\n')
        self.assertEqual(self.problems(), [(DESIGN, at + 2, 'recipe')])

    def test_lint_reads_imported_recipes(self):
        """A recipe counts when the root justfile defines it or a file it imports does, `import` or `import?`, each path
        relative to the importing file, imports of imports too; a missing optional import and a file nobody imports
        add nothing."""
        self.write('justfile', JUSTFILE + "import? 'local.just'\n")
        self.write('omc/omc.just', OMC_JUST + 'import "more/deep.just"\n')
        self.write('omc/more/deep.just', '@deep:\n    true\n')
        self.write('stray.just', 'stray:\n    true\n')
        self.append(DESIGN, '`just decisions check`, `just omc lint` and `just deep`.\n')
        self.assertEqual(self.problems(), [])
        at = self.append(DESIGN, '`just stray` and `just local`.\n')
        self.assertEqual(self.problems(), [(DESIGN, at, 'recipe'), (DESIGN, at, 'recipe')])
        self.write('local.just', 'local:\n    true\n')
        self.assertEqual(self.problems(), [(DESIGN, at, 'recipe')])

    def test_an_unknown_skill_is_red(self):
        at = self.append(DESIGN, 'Carry it through `/frobnicate` and `/record-decision`.\n')
        self.assertEqual(self.problems(), [(DESIGN, at, 'skill')])

    def test_an_unknown_step_is_red(self):
        at = self.append(DESIGN, 'Else back to `nowhere`; or `/design elsewhere`; on to `fresh`.\n')
        self.assertEqual(self.problems(), [(DESIGN, at, 'step'), (DESIGN, at, 'step')])

    def test_a_repeated_step_is_red(self):
        at = self.append(DESIGN, '\n## `fresh` — again\n')
        self.assertEqual(self.problems(), [(DESIGN, at + 1, 'step')])

    def test_a_terminal_asking_the_owner_is_red(self):
        at = self.append(REBASE, 'On a conflict, Ask The Owner which side wins.\n')
        self.assertEqual(self.problems(), [(REBASE, at, 'owner')])

    def test_a_terminal_running_an_orchestrator_is_red(self):
        at = self.append(REBASE, 'Then run `/record-decision` over the ruling.\n')
        self.assertEqual(self.problems(), [(REBASE, at, 'runs')])

    def test_a_terminal_without_its_outcome_is_red(self):
        self.replace(REBASE, '`OUTCOME {"outcome": "rebased", "old_base": "<sha>", "new_base": "<sha>"}`\n', '')
        self.assertEqual(self.problems(), [(REBASE, 1, 'outcome')])

    def test_a_bad_frontmatter_is_red(self):
        self.replace(REBASE, 'name: rebase', 'name: rebasing')
        self.assertEqual(self.problems(), [(REBASE, 2, 'frontmatter')])
        self.write(REBASE, REBASE_SKILL.replace('description: Rebase the branch onto main and say what moved.\n',
                                                'description:\n'))
        self.assertEqual(self.problems(), [(REBASE, 3, 'frontmatter')])
        self.write(REBASE, REBASE_SKILL[len('---\n'):])
        self.assertEqual(self.problems(), [(REBASE, 1, 'frontmatter')])

    def test_paths_namespaced_skills_and_prose_are_not_names(self):
        self.append(DESIGN, 'The marks: ▣ (a terminal) and ✓ (a tool check). Scratch in `/tmp/omc-gates`; '
                            'brainstorm with `superpowers:brainstorming` (`/superpowers:brainstorming`); it just '
                            'works. Seeded as `/design .cache/omc/brief.md`.\n')
        self.assertEqual(self.problems(), [])

    def test_a_project_with_its_own_install_script_lints_its_own_tree(self):
        marker = self.path('imported')
        self.write('omc/VERSION', '0' * 40 + '\n')
        self.write('install/install.py', f'open({marker!r}, "w").close()\n')
        self.assertIsNone(v2_installer(self.root))
        self.assertFalse(os.path.exists(marker))

    def test_an_install_script_without_omcs_helpers_is_not_v2s(self):
        self.write('install/install.py', 'def main():\n    pass\n')
        self.assertIsNone(v2_installer(self.root))

    def test_the_real_tree_is_green(self):
        """A project's own tree; in v2, whose tree holds no skill links and no justfile importing omc/omc.just, the
        working tree's omc/ laid out in a scratch root as install lays it out."""
        install = v2_installer(REPO)
        if install is None:
            self.assertEqual(lint.lint(REPO), [])
            return
        with tempfile.TemporaryDirectory() as root:
            shutil.copytree(os.path.join(REPO, 'omc'), os.path.join(root, 'omc'),
                            ignore=shutil.ignore_patterns('__pycache__'))
            files = [os.path.relpath(os.path.join(d, f), root).replace(os.sep, '/')
                     for d, _, names in os.walk(os.path.join(root, 'omc')) for f in names]
            links = install.skill_links([p for p in files if install.shipped(p)])
            install.link_skills(root, links, {}, links, lambda line: None)
            install.import_omc_just(root)
            self.assertEqual(lint.lint(root), [])


class QuotedMessagesTest(unittest.TestCase):
    """Every message a pipeline skill quotes for the owner (a stop, a hand-off line, a last message) is introduced by
    "literally": the brainstorm's marked last message was word for word in 23 live runs of 23, /design's unmarked
    refusal in 1 of 12 and its `ask` stop in 9 of 11."""

    # `stop, to the owner: "…"`, `one line, "…"`, `the last message tells them, literally: "…"`: the intro, then `: "`
    # or `, "` (a section title in quotes, `("Talking to the owner")`, is no message)
    INTRO = re.compile(r'(?:\bto the owner|\bone line|\btells them)([^"().;]{0,30}?)[:,] "([^"]{10,})"')

    def test_each_quoted_message_to_the_owner_is_literal(self):
        found = []
        for name in sorted(os.listdir(os.path.join(REPO, 'omc', 'pipeline'))):
            path = os.path.join(REPO, 'omc', 'pipeline', name, 'SKILL.md')
            text = ' '.join(open(path, encoding='utf-8').read().split())
            for m in self.INTRO.finditer(text):
                found.append(name)
                self.assertIn('literally', m.group(1), f'{name}: "{m.group(2)[:60]}…" is not introduced as literal')
        self.assertGreaterEqual(len(found), 8, found)


class InlineReadTest(unittest.TestCase):
    """A skill file a pipeline step reads and follows inline is read as the proxies read theirs: in full, with the
    harness's file-reading tool, the shell only where there is none: a live /design read write-plan through Bash in 4
    design phases of 13 (`cat`, `sed -n 1,200p`, two `sed -n` parts)."""

    # harness-neutral, as the proxies say it: the plugin serves Claude Code and Codex
    WORDS = ("now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file, in "
             "consecutive parts if your tool truncates, never a search of it; a shell command only where no such tool "
             "exists")
    PLACES = {'design': '`<root>/omc/terminals/write-plan/SKILL.md`',
              'implement': '`<root>/omc/terminals/write-plan/SKILL.md`',
              'audit': '(`.claude/skills/review-screens/SKILL.md`)'}

    def test_each_inline_skill_read_is_whole_and_by_the_read_tool(self):
        for name, place in self.PLACES.items():
            text = ' '.join(open(os.path.join(REPO, 'omc', 'pipeline', name, 'SKILL.md'), encoding='utf-8').read()
                            .split())
            at = text.index(place)
            self.assertIn(self.WORDS, text[at:at + len(place) + 260], name)

    def test_the_inline_followers_name_no_tool_but_say_in_full(self):
        # a tool name is Claude Code's: the plugin serves Codex too (the proxies name it once, in a parenthesis)
        plan = ' '.join(open(os.path.join(REPO, 'omc', 'terminals', 'write-plan', 'SKILL.md'), encoding='utf-8')
                        .read().split())
        self.assertIn('It is followed inline, read in full, by the design phase', plan)
        implement = ' '.join(open(os.path.join(REPO, 'omc', 'pipeline', 'implement', 'SKILL.md'), encoding='utf-8')
                             .read().split())
        self.assertIn("This session reads the task's section in full and conducts it as the orchestrator", implement)


class ApprovedDocTest(unittest.TestCase):
    """The brainstorm commits the design doc only after the owner approved it: live, 3 brainstorms of 41 committed
    the doc on the owner's answer to the seed or a scope question, no approval asked."""

    SENTENCE = ('The doc is committed only after the owner has approved the design in their own turn, in answer to a '
                'message that asked them for that approval; an answer to the seed or to a scope question approves '
                'nothing.')

    def test_the_brainstorm_step_says_the_doc_waits_for_the_approval(self):
        text = open(os.path.join(REPO, 'omc', 'pipeline', 'brainstorm', 'SKILL.md'), encoding='utf-8').read()
        step = ' '.join(text.split('## `brainstorm`', 1)[1].split('\n## ', 1)[0].split())
        self.assertIn(self.SENTENCE, step)


class ImplementStopTest(unittest.TestCase):
    """/implement's `ask` stop ends the message, as its last paragraph, after the report of what was built: live, with
    the report and the stop both to write, the stop was reworded ("Implemented. … Type `/audit` …") in 3 of 9 runs and
    the report followed it."""

    SENTENCE = ('the message reports what was built (the tasks and their gates, the findings left standing) and ends, '
                'as its last paragraph, with this, to the owner, literally: "Implemented; type `/audit`, in this '
                'session or a fresh one." Nothing follows it.')

    def test_the_ask_stop_is_the_last_paragraph_after_the_report(self):
        text = open(os.path.join(REPO, 'omc', 'pipeline', 'implement', 'SKILL.md'), encoding='utf-8').read()
        done = ' '.join(text.split('## `done`', 1)[1].split('\n## ', 1)[0].split())
        self.assertIn(self.SENTENCE, done)


class ReviewDecisionsGateTest(unittest.TestCase):
    """/review-decisions run by hand ends on a fresh `/verify`: seen live, 2 of 5 runs by hand ended on a green `/check`
    and said "this run was started by hand, so the gate is /check", the by-hand sentence sitting below the `/check`
    paragraph of its step (d); and once more the turn ended on `/check`'s OUTCOME line, taken for the run's end."""

    SENTENCE = ('**The gate that ends this run depends on who ran it.** Run by hand (the owner typed `/review-decisions` or '
                'handed it over on their word; no caller said `deferred` or `after review`): `/verify` after (c), the run\'s '
                'verdict, so a run by hand never ends on a green `/check` alone. Run from `/implement` or `/audit`: the '
                'green `/check` after (c), never `/verify`. A `/check` ends with its `OUTCOME` line: that ends `/check`, never this '
                'run, and run by hand `/verify` still follows it.')

    def test_step_d_opens_with_the_gate_each_caller_ends_on(self):
        text = open(os.path.join(REPO, 'omc', 'skills', 'review-decisions', 'SKILL.md'), encoding='utf-8').read()
        step = ' '.join(text.split('### (d) The gates', 1)[1].split('\n## ', 1)[0].split())
        self.assertTrue(step.startswith(self.SENTENCE), step[:400])


class AnswerDoubtSubagentLineTest(unittest.TestCase):
    """A question's `**Subagent.**` line is the choice and its verdict, nothing after it: seen live, 3 of 5 questions
    written from a live pair carried the agent's reasons after the verdict, `(2), disagree. It keeps the rule …`."""

    SENTENCE = ('`**Subagent.**` is the agent\'s choice and `agree` or `disagree` (`(3), disagree.`) and nothing after '
                'the full stop, its reasons are not written on this line;')

    def test_the_subagent_line_holds_the_verdict_alone(self):
        text = open(os.path.join(REPO, 'omc', 'skills', 'answer-doubt', 'SKILL.md'), encoding='utf-8').read()
        self.assertIn(self.SENTENCE, ' '.join(text.split()))


class AnswerDoubtMergeTest(unittest.TestCase):
    """A doubt that takes an open question of the run writes its place on the question's Where line: seen live, the
    model took the question's picked answer and pair and left the `**Where.**` line as it was in about 1 run of 3 (the
    obligation was a clause of one sentence)."""

    STEP = ('Find the run\'s question file (step 5 says how) and read its open questions. One that asks the same thing (the '
            'same passages, the same choice) takes this doubt, in two actions, in this order: (1) edit that question\'s '
            '`**Where.**` line now: after its places write `; ` and this place in the form of the line, '
            '`**Where.** <old place>; <this place>`, and read the line back; (2) go to step 6 with its `Picked` and '
            '`Subagent` (agree or disagree as written there). No second question, no second agent. Otherwise go on.')

    def test_step_3_makes_the_where_line_a_numbered_action(self):
        text = open(os.path.join(REPO, 'omc', 'skills', 'answer-doubt', 'SKILL.md'), encoding='utf-8').read()
        step = ' '.join(text.split('## 3. (b) Needs a ruling: an open question that asks the same', 1)[1]
                        .split('\n## ', 1)[0].split())
        self.assertEqual(step, self.STEP)


class ImplementOpenQuestionTest(unittest.TestCase):
    """An open question already in the run's question file waits for a doubt of a task: seen live, 1 run of 8 read the
    file at the start, called the question "the open doubt already recorded for task 1" and recorded its entry before
    any terminal had met the doubt."""

    SENTENCE = ('An open question already in the question file is no doubt of this run until a terminal returns a doubt '
                'that asks the same: it is left as it is, and that doubt then takes it (`/answer-doubt` step 3).')

    def test_the_ruling_paragraph_leaves_an_open_question_to_the_doubt_that_asks_the_same(self):
        text = open(os.path.join(REPO, 'omc', 'pipeline', 'implement', 'SKILL.md'), encoding='utf-8').read()
        ruling = ' '.join(text.split('**A ruling.**', 1)[1].split('\n\n', 1)[0].split())
        self.assertIn(self.SENTENCE, ruling)


class AnswerDoubtChoiceNumberTest(unittest.TestCase):
    """The independent agent's `Choice:` names its option by number, so that the two answers can be compared (and a harness
    can read the comparison): seen live, the agent's Choice carried no option number in about 1 answer of 8 and the
    caller's `agree` or `disagree` could not be checked against the choice."""

    LINE = ('Choice: <the option\'s number in parentheses, `(2)`, and its words in one line; `(0)` and your own formulation '
            'when none fits>')

    def test_the_return_form_asks_the_choice_by_number(self):
        text = open(os.path.join(REPO, 'omc', 'skills', 'answer-doubt', 'SKILL.md'), encoding='utf-8').read()
        form = text.split('Return, under 300 words, exactly these fields:', 1)[1].split('```', 1)[0]
        self.assertIn(self.LINE, ' '.join(form.split()))


class ImplementDecisionsContinuesTest(unittest.TestCase):
    """/implement's `decisions` step goes on to `done` after the inline /review-decisions and its /check: seen live, 2 of
    the last 12 runs of the disagreed branch ended the turn on the inline /check's `OUTCOME` line, before `done`."""

    SENTENCE = ('The report of `/review-decisions` and the `OUTCOME` line of its `/check` end those skills, never this '
                'step: `done` follows in this same turn.')

    def test_the_decisions_step_names_the_nested_reports_as_no_end(self):
        text = open(os.path.join(REPO, 'omc', 'pipeline', 'implement', 'SKILL.md'), encoding='utf-8').read()
        step = ' '.join(text.split('## `decisions`', 1)[1].split('\n## ', 1)[0].split())
        self.assertIn(self.SENTENCE, step)


class AnswerDoubtBriefLabelsTest(unittest.TestCase):
    """The independent agent's brief keeps its labels word for word: seen live, 2 of about 12 briefs rewrote the line
    `Options (in no order; none is recommended): `, the line that keeps the question neutral."""

    SENTENCE = ('Its prompt is the brief below with the angle brackets filled from the neutral question and the configured '
                'paths, and nothing else, every label before an angle bracket copied word for word, '
                '`Options (in no order; none is recommended): ` included:')

    def test_the_prompt_copies_every_label(self):
        text = open(os.path.join(REPO, 'omc', 'skills', 'answer-doubt', 'SKILL.md'), encoding='utf-8').read()
        self.assertIn(self.SENTENCE, ' '.join(text.split()))


class OhMyClankerCheckGate(unittest.TestCase):
    """/oh-my-clanker writes `check` over the repository's whole test command (a live run left out the protocol tests)."""

    def test_check_runs_the_whole_test_command(self):
        text = open(os.path.join(REPO, 'omc', 'skills', 'oh-my-clanker', 'SKILL.md'), encoding='utf-8').read()
        self.assertIn("It runs the repository's whole test command", ' '.join(text.split()))
        self.assertIn('never a subset of its test files', ' '.join(text.split()))


class CommitTrailerTest(unittest.TestCase):
    """A skill names no model in the commit trailer: the commit ends with the attribution trailer the harness's
    instructions give (none when they give none), so a session on another model never writes a false one (C1)."""

    RULE = "the attribution trailer the harness's instructions give (none when they give none)"

    def skills(self):
        for d, _, names in os.walk(os.path.join(REPO, 'omc')):
            for n in names:
                if n == 'SKILL.md':
                    yield os.path.join(d, n), ' '.join(open(os.path.join(d, n), encoding='utf-8').read().split())

    def test_no_skill_hard_codes_a_model_in_the_trailer(self):
        for path, text in self.skills():
            self.assertNotRegex(text, r'Co-Authored-By: Claude \w', path)

    def test_every_command_trailer_is_a_placeholder_defined_beside_it(self):
        found = 0
        for path, text in self.skills():
            if '-m "<trailer>"' in text or "-m '<trailer>'" in text:
                found += 1
                self.assertIn('`<trailer>` is ', text, path)
                self.assertIn("the attribution trailer the harness's instructions give", text, path)
        self.assertGreaterEqual(found, 9, found)

    def test_the_prose_sites_say_the_rule(self):
        for rel in ('pipeline/brainstorm', 'pipeline/design', 'pipeline/audit', 'pipeline/implement', 'terminals/check',
                    'terminals/build', 'terminals/verify', 'terminals/task', 'terminals/rebase', 'skills/review-decisions',
                    'skills/oh-my-clanker'):
            path = os.path.join(REPO, 'omc', rel, 'SKILL.md')
            text = ' '.join(open(path, encoding='utf-8').read().split())
            self.assertIn(self.RULE, text, rel)


class NoTestLoosenedTest(unittest.TestCase):
    """/oh-my-clanker never deletes, skips or loosens a project's test to make a gate green (a live install deleted red
    project tests to get `check` green): the `gates` step and the `verify` step both say it."""

    def section(self, name):
        path = os.path.join(REPO, 'omc', 'skills', 'oh-my-clanker', 'SKILL.md')
        text = open(path, encoding='utf-8').read()
        body = text.split(f'## `{name}` ', 1)[1].split('\n## ', 1)[0]
        return ' '.join(body.split())

    def test_the_gates_and_verify_steps_forbid_it(self):
        self.assertIn("never deletes, skips or loosens a project's test to make a gate green: a red project test is "
                      'reported', self.section('gates'))
        self.assertIn("this skill never deletes, skips or loosens a project's test to make a gate green",
                      self.section('verify'))


if __name__ == '__main__':
    unittest.main()
