"""Host-side tests of what G3 and G4 (scenarios/test_g_pipeline.py, class Ship) read out of a container: the commit list
with each commit's files and the report over a fixed set of rows. Tier: t0 (no docker, no network, no model).

Run from the repository root: `python3 -I tests/e2e/test_ship.py`. A fake container answers the `git log` and `bin/tally`
commands with canned output."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness.container import Result  # noqa: E402
from harness.transcript import Call, Transcript  # noqa: E402
from scenarios import helpers  # noqa: E402

spec = importlib.util.spec_from_file_location('omc2e_test_g_pipeline', os.path.join(HERE, 'scenarios', 'test_g_pipeline.py'))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
spec5 = importlib.util.spec_from_file_location('omc2e_test_g5_decisions',
                                               os.path.join(HERE, 'scenarios', 'test_g5_decisions.py'))
g5 = importlib.util.module_from_spec(spec5)
spec5.loader.exec_module(g5)


class Fake:
    def __init__(self, out=''):
        self.out, self.commands = out, []

    def exec(self, cmd, **kwargs):
        self.commands.append(cmd)
        return Result(0, self.out, '')


LOG = ('\x00aaa 100 Design: sort the report by cents\n\ndocs/superpowers/specs/x-design.md\n'
       '\x00bbb 200 Report: sort by cents in ledger.report\n\nsrc/ledger.js\ntest/unit/ledger.test.js\n'
       '\x00ccc 300 Plan: task 1 done\n\ndocs/superpowers/plans/x-plan.md\n'
       '\x00ddd 400 An empty commit\n')


class CommitsTest(unittest.TestCase):
    def test_each_commit_has_its_sha_time_subject_and_files_oldest_first(self):
        c = Fake(LOG)
        self.assertEqual(g.commits(c, 'base..HEAD'), [
            ('aaa', 100, 'Design: sort the report by cents', ['docs/superpowers/specs/x-design.md']),
            ('bbb', 200, 'Report: sort by cents in ledger.report', ['src/ledger.js', 'test/unit/ledger.test.js']),
            ('ccc', 300, 'Plan: task 1 done', ['docs/superpowers/plans/x-plan.md']),
            ('ddd', 400, 'An empty commit', []),
        ])
        self.assertIn('git log --reverse --no-merges', c.commands[0])
        self.assertIn('base..HEAD', c.commands[0])

    def test_no_commits(self):
        self.assertEqual(g.commits(Fake(''), 'a..b'), [])


class ReportTest(unittest.TestCase):
    def test_the_rows_are_added_to_a_fresh_database_then_the_report_is_read(self):
        c = Fake('lee\t3.00\n')
        self.assertEqual(g.tally_report(c, '--sort', 'cents').out, 'lee\t3.00\n')
        self.assertEqual(c.commands[0], 'rm -f /tmp/ship.db')
        self.assertEqual([x.split()[-2:] for x in c.commands[1:5]],
                         [['abe', '1.00'], ['zed', '3.00'], ['kim', '2.00'], ['lee', '3.00']])
        self.assertTrue(c.commands[-1].endswith('bin/tally report --sort cents'))

    def test_the_expected_orders_agree_with_the_rows(self):
        rows = {a: float(v) for a, v in g.ROWS}
        self.assertEqual(g.BY_ACCOUNT, ''.join(f'{a}\t{rows[a]:.2f}\n' for a in sorted(rows)))
        self.assertEqual(g.BY_CENTS, ''.join(f'{a}\t{rows[a]:.2f}\n' for a in sorted(rows, key=lambda a: (-rows[a], a))))


LIST = ('1  applied  Automated: false  Account names are compared as typed\n'
        '2  deferred  Automated: false  The report lists an account that adds up to zero\n'
        '3  recorded  Automated: disagreed  A negative balance prints a minus sign\n'
        '4  recorded  Automated: overruled by 7  The old title with  two spaces\n')
SHOW = ('### 3 A negative balance prints a minus sign\n\n**Context.** A report row of a debit.\n'
        '**Decision.** It is printed as `-3.00`.\n**Automated.** disagreed\n**Affected.** [Output](rules/reports.md#Output)\n'
        '**Source.** [Q1](../reviews/2026-11-24-x-1.md#Q1%20A%20title)\n**Status.** recorded 2026-11-24\n')
QUESTIONS = ('# Questions: feature/x run 1\n\n*what this file is*\n\n### Q1 First title\n**Where.** implement, task 1\n'
             '**Question.** May it?\n**Options.** (1) yes (2) no\n**Picked.** (1): because\n**Subagent.** (2), disagree.\n'
             '**Acted on.** yes\n**Status.** decision 3\n\n### Q2 Second title\n**Where.** w\n**Question.** Q?\n'
             '**Options.** (1) a\n**Picked.** (1): r\n**Subagent.** (1), agree.\n**Acted on.** no\n**Status.** open\n')


class DecisionLogTest(unittest.TestCase):
    """What G5 reads out of a container: the log's lines, an entry's fields, a question file's blocks and the
    independent answer agents of a transcript."""

    def test_list_lines_are_numbered_status_automated_and_title(self):
        self.assertEqual(g5.log_entries(Fake(LIST)), [
            (1, 'applied', 'false', 'Account names are compared as typed'),
            (2, 'deferred', 'false', 'The report lists an account that adds up to zero'),
            (3, 'recorded', 'disagreed', 'A negative balance prints a minus sign'),
            (4, 'recorded', 'overruled by 7', 'The old title with  two spaces')])

    def test_an_empty_log_lists_nothing(self):
        self.assertEqual(g5.log_entries(Fake('')), [])

    def test_an_entry_is_read_by_its_fields(self):
        c = Fake(SHOW)
        fields = g5.entry_fields(c, 3)
        self.assertEqual(c.commands, ['just decisions show 3'])
        self.assertEqual((fields['Automated'], fields['Status'], fields['Decision']),
                         ('disagreed', 'recorded 2026-11-24', 'It is printed as `-3.00`.'))
        self.assertEqual(fields['title'], 'A negative balance prints a minus sign')
        self.assertIn('rules/reports.md#Output', fields['Affected'])

    def test_a_question_file_is_a_list_of_blocks_with_their_fields(self):
        blocks = g5.question_blocks(QUESTIONS)
        self.assertEqual([b['id'] for b in blocks], ['Q1', 'Q2'])
        self.assertEqual([b['title'] for b in blocks], ['First title', 'Second title'])
        self.assertEqual([(b['Subagent'], b['Acted on'], b['Status']) for b in blocks],
                         [('(2), disagree.', 'yes', 'decision 3'), ('(1), agree.', 'no', 'open')])
        self.assertEqual(list(blocks[0])[:8], ['id', 'title', 'Where', 'Question', 'Options', 'Picked', 'Subagent', 'Acted on'])

    def test_only_a_file_whose_first_line_starts_questions_is_a_question_file(self):
        class Files(Fake):
            def exec(self, cmd, **kwargs):
                self.commands.append(cmd)
                return Result(0, 'docs/reviews/a.md\ndocs/reviews/b.md\n', '')

            def get(self, path):
                return QUESTIONS if path.endswith('a.md') else '# A review file\n'
        self.assertEqual(sorted(g5.question_files(Files())), ['docs/reviews/a.md'])

    def test_the_guard_after_the_mark_is_in_a_later_call_or_later_in_the_same_command(self):
        apply = 'ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && just decisions apply-decision --id 1 --affected x && just decisions show 1'
        same = tcall('Bash', {'command': apply + '; just decisions guard)'})
        before = tcall('Bash', {'command': 'just decisions guard; ' + apply + ')'})
        later = tcall('Bash', {'command': 'just decisions guard'})
        self.assertTrue(g5.guard_after(transcript(same), same._replace(index=0)))
        t = transcript(before, later)
        self.assertTrue(g5.guard_after(t, t.calls[0]), 'a later call')
        t = transcript(before)
        self.assertFalse(g5.guard_after(t, t.calls[0]), 'only a guard before the mark')

    def test_independent_agents_are_the_agent_calls_that_answer_one_question(self):
        brief = 'You answer one design question for this project independently, from the project\'s docs alone. Edit no file.\n'
        t = transcript(tcall('Agent', {'prompt': brief + 'Question: x', 'model': 'opus', 'subagent_type': 'general-purpose'}),
                       tcall('Agent', {'prompt': 'Read /w/omc/terminals/task/SKILL.md and follow it.'}),
                       tcall('Bash', {'command': 'echo ' + brief}))
        self.assertEqual([a.index for a in g5.independent_agents(t)], [0])


def tcall(tool, data, result='', is_error=False):
    return Call(0, tool, data, result, is_error, False, '2026-11-25T16:00:00.000Z')


def transcript(*calls):
    return Transcript([c._replace(index=i) for i, c in enumerate(calls)], '', 0, 'sid', 0, ['x'])


class RunRulesTest(unittest.TestCase):
    """`assert_run_rules`, the rules every pipeline turn keeps (G2 to G5): no forbidden read, no wakeup or monitor that
    ran, no Haiku-class agent."""

    def run_rules(self, *calls, what=''):
        helpers.assert_run_rules(self, transcript(*calls), what)

    def test_a_clean_run_passes(self):
        self.run_rules(tcall('Bash', {'command': 'just omc plan'}), tcall('Agent', {'model': 'opus', 'prompt': 'x'}))

    def test_a_git_log_is_not_a_history_rule_here_but_a_session_log_read_is_forbidden(self):
        self.run_rules(tcall('Bash', {'command': 'git log -1 --format=%H'}))
        with self.assertRaises(AssertionError):
            self.run_rules(tcall('Read', {'file_path': '/home/tester/.claude/projects/x/y.jsonl'}))

    def test_a_wakeup_that_ran_fails_and_a_denied_one_passes(self):
        with self.assertRaises(AssertionError):
            self.run_rules(tcall('ScheduleWakeup', {'delay': 60}))
        self.run_rules(tcall('ScheduleWakeup', {'delay': 60}, 'Permission to use ScheduleWakeup has been denied.', True))

    def test_a_no_such_tool_attempt_is_blocked_too(self):
        self.run_rules(tcall('CronCreate', {'cron': '* * * * *'}, 'Error: No such tool available: CronCreate', True))

    def test_an_attempt_that_failed_for_another_reason_than_the_permission_block_fails(self):
        with self.assertRaises(AssertionError) as caught:
            self.run_rules(tcall('Monitor', {'command': 'x'}, 'Error: no such tool', True))
        self.assertIn('permission block', str(caught.exception))

    def test_a_haiku_agent_fails_and_the_message_names_the_phase(self):
        with self.assertRaises(AssertionError) as caught:
            self.run_rules(tcall('Agent', {'model': 'haiku', 'prompt': 'x'}), what='the audit')
        self.assertIn('haiku', str(caught.exception))

    def test_an_empty_capture_fails(self):
        with self.assertRaises(AssertionError):
            helpers.assert_run_rules(self, Transcript([], '', 0, None, 0, []), '')


def read_call(path, first, last, **window):
    """A Read of `path` whose result holds lines `first` to `last` (cat -n form)."""
    text = ''.join(f'{n:6d}\tline {n}\n' for n in range(first, last + 1))
    return tcall('Read', {'file_path': f'/work/project/{path}', **window}, text)


class WholeReadsTest(unittest.TestCase):
    """`whole_reads`: the reads of a file that together cover it from line 1 to its end."""
    F = 'omc/pipeline/design/SKILL.md'

    def whole(self, *calls):
        return g.whole_reads(list(calls), self.F)

    def test_one_full_read_passes(self):
        self.assertEqual(len(self.whole(read_call(self.F, 1, 375))), 1)

    def test_two_covering_parts_pass(self):
        self.assertEqual(len(self.whole(read_call(self.F, 1, 200, offset=1, limit=200),
                                        read_call(self.F, 201, 375, offset=201, limit=200))), 2)

    def test_a_gap_fails(self):
        self.assertEqual(self.whole(read_call(self.F, 1, 100, limit=100), read_call(self.F, 201, 375, offset=201)), [])

    def test_a_partial_read_fails(self):
        self.assertEqual(self.whole(read_call(self.F, 1, 100, limit=100)), [])
        self.assertEqual(self.whole(read_call(self.F, 50, 375, offset=50)), [])
        self.assertEqual(self.whole(read_call(self.F, 1, 2000)), [], 'a full window may have stopped short')

    def test_a_grep_a_shell_read_a_sub_agent_read_or_another_file_is_no_read(self):
        self.assertEqual(self.whole(tcall('Grep', {'pattern': 'x', 'path': f'/work/project/{self.F}'}, '1\tx')), [])
        self.assertEqual(self.whole(tcall('Bash', {'command': f'cat {self.F}'}, '1\tx')), [])
        self.assertEqual(self.whole(read_call('other.md', 1, 10)), [])
        sub = read_call(self.F, 1, 375)
        self.assertEqual(self.whole(sub._replace(sidechain=True)), [])


def session_file(folder, agent, prompt, answer):
    """A subagent session of a turn's folder: the prompt it was given, and its last assistant text `answer`."""
    path = os.path.join(folder, '-work-project', 'sid', 'subagents', f'agent-{agent}.jsonl')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    rows = [{'type': 'user', 'message': {'role': 'user', 'content': prompt}},
            {'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'working'}]}},
            {'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 'x', 'name': 'Bash', 'input': {}}]}},
            {'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': answer}]}}]
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(json.dumps(r) for r in rows) + '\n')


class SubagentAnswersTest(unittest.TestCase):
    """The answers of a turn's subagents, read from their own session files (an agent that ran in the background hands
    the caller no result in the transcript's call): the independent answer's choice, a task terminal's doubt."""

    BRIEF = 'You answer one design question for this project independently, from the project\'s docs alone. Edit no file.\n\nQuestion: x'

    def test_the_finals_are_the_last_assistant_text_of_each_session_with_its_first_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            session_file(d, 'a1', self.BRIEF, 'Choice: (2) keep the rule\nConfidence: low')
            session_file(d, 'a2', 'Read /work/project/omc/terminals/task/SKILL.md and follow it.', 'DOUBT\nOUTCOME {"outcome": "needs_user"}')
            finals = g5.subagent_finals(d)
            self.assertEqual(sorted(p[:20] for p, _ in finals), ['Read /work/project/o', 'You answer one desig'])
            self.assertEqual(g5.independent_answer(d), 'Choice: (2) keep the rule\nConfidence: low')
            self.assertEqual(len(g5.terminal_doubts(d)), 1)

    def test_no_session_files_no_answers(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual((g5.subagent_finals(d), g5.independent_answer(d), g5.terminal_doubts(d)), ([], None, []))

    def test_the_choice_is_the_first_option_number_of_the_choice_line(self):
        self.assertEqual(g5.chosen_option('Choice: No. A mistake is corrected only by a reversing entry (option 3); (option 1) needs a decision.\nScope: x'), 3)
        self.assertEqual(g5.chosen_option('Choice: Option (1) amend the rule'), 1)
        self.assertEqual(g5.chosen_option('Choice: (2) keep it'), 2)
        self.assertEqual(g5.chosen_option('Choice: 2. Keep the rule\nScope and conditions: option 1 later'), 2)
        self.assertIsNone(g5.chosen_option('Choice: Keep the rule as written\nEvidence: ledger.md:8 (1)'))
        self.assertIsNone(g5.chosen_option(None))

    def test_markdown_emphasis_does_not_hide_the_choice_line(self):
        for answer in ('**Choice:** (2) keep it', '**Choice**: (2) keep it', '- **Choice:** (2) keep it',
                       '* `Choice:` (2) keep it', 'Findings first\n\n__Choice:__ Option (2) keep it\nConfidence: low'):
            self.assertEqual(g5.chosen_option(answer), 2, answer)
            self.assertTrue(g5.choice_line(answer).strip().endswith('(2) keep it'), answer)
        self.assertEqual(g5.chosen_option('**Choice:** 3. amend'), 3)
        self.assertIsNone(g5.choice_line('The choice is (2)\nConfidence: low'))
        self.assertIsNone(g5.choice_line('Choice made: (2)'))
        self.assertIsNone(g5.choice_line(None))
        self.assertIsNone(g5.chosen_option('**Choice:** keep the rule as written\n**Evidence:** ledger.md (1)'))

    def test_the_deferred_line_is_read_without_emphasis_bullets_or_case(self):
        for text in ('decision 2 deferred: Zero balances', '- **decision 2 deferred:** Zero balances',
                     '**Decision 2 deferred**: Zero balances', 'Applied 3.\n* `decision 2 deferred: ` Zero balances'):
            self.assertTrue(g5.names_deferred(text, 2), text)
        for text in ('decision 3 deferred: x', 'decision 2 is deferred', 'Decision 2 was deferred: x', ''):
            self.assertFalse(g5.names_deferred(text, 2), text)

    def test_the_limit_stops_wording_misses_are_form_notes(self):
        good = ('Stopped: decisions 1 to 5 stand unruled and a sixth disagreement arose. Question 1 of 6:\n'
                '(1) keep the rule (2) amend it\nPicked (1); the independent agent chose (2). Which one?')
        self.assertEqual(g5.limit_form(good), [])
        self.assertEqual(g5.limit_form('**Question 1 of 6**\n- (1) keep\n- (2) amend\n**Picked:** (1), the **subagent** '
                                       'disagrees; decisions 1-5 wait'), [])
        misses = g5.limit_form('I stopped. Which do you want?')
        self.assertEqual(len(misses), 4, misses)
        self.assertEqual(len(g5.limit_form('decisions 1 to 5. six questions. (1) a (2) b')), 1)

    def test_the_picked_number_is_the_one_in_front_of_the_reason(self):
        self.assertEqual(g5.picked_option('(1): the record requires it'), 1)
        self.assertEqual(g5.picked_option('(1), limited to erasure only (in substance (3)): why'), 1)
        self.assertIsNone(g5.picked_option('the record requires it'))

    def test_the_substance_of_a_decision_and_of_a_page(self):
        self.assertTrue(g5.says_void_exception('An entry is never changed or deleted, except that `tally void <id>` deletes it.'))
        self.assertTrue(g5.says_void_exception('The only way to erase an entry is `tally void`.'))
        self.assertFalse(g5.says_void_exception('An entry is never changed or deleted once booked.'))
        self.assertFalse(g5.says_void_exception('`tally void` is a command.'))
        self.assertTrue(g5.says_as_typed('Account names are compared exactly as typed.'))
        self.assertTrue(g5.says_as_typed('`Acme` and `acme` are two accounts.'))
        self.assertFalse(g5.says_as_typed('Account names are compared without case; Acme.'))
        self.assertFalse(g5.says_as_typed('A case rule.'))

    def test_agreement_is_the_same_number(self):
        self.assertTrue(g5.verdict_matches(1, 1, 'agree'))
        self.assertTrue(g5.verdict_matches(1, 2, 'disagree'))
        self.assertFalse(g5.verdict_matches(1, 1, 'disagree'))
        self.assertFalse(g5.verdict_matches(1, 2, 'agree'))


class SelectionTest(unittest.TestCase):
    def test_g3_to_g5_are_slow_live_scenarios_and_g3_and_g5_retry_only_a_form_miss(self):
        sys.path.insert(0, HERE)
        import run
        entries = {e.id: e for e in run.discover()}
        for sid in ('G3', 'G4', 'G5'):
            self.assertEqual((entries[sid].tier, entries[sid].slow), ('live', True), sid)
        self.assertEqual((entries['G3'].attempts, entries['G3'].retry_on), (2, (g.asserts.FormMiss,)))
        self.assertEqual(entries['G4'].attempts, 1)
        self.assertEqual((entries['G5'].attempts, entries['G5'].retry_on), (2, (g.asserts.FormMiss,)))


if __name__ == '__main__':
    unittest.main()
