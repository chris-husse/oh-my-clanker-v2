"""Host-side tests of harness/owner.py, the scripted owner of a multi-turn conversation. Tier: t0 (no docker, no
network, no model).

Run from the repository root: `python3 -I tests/e2e/test_owner.py`. `owner.claude_turn` is replaced by a fake that
answers canned finals (each turn's transcript a real session file in a temporary folder, a resumed turn's file holding
the earlier turns too, as Claude Code 2.1.325 writes it); the persona's `claude -p` call goes to a fake container's
`exec`, which records the command and answers a canned JSON reply."""
import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness import owner  # noqa: E402
from harness.container import Result  # noqa: E402
from harness.drivers import Turn  # noqa: E402
from harness.transcript import Transcript  # noqa: E402

SID = '11111111-2222-3333-4444-555555555555'
OTHER = '99999999-8888-7777-6666-555555555555'


def tool_line(sid, uid, command, stamp):
    return json.dumps({'type': 'assistant', 'sessionId': sid, 'timestamp': stamp,
                       'message': {'id': f'msg-{uid}', 'content': [
                           {'type': 'tool_use', 'id': uid, 'name': 'Bash', 'input': {'command': command}}]}})


def text_line(sid, uid, text, stamp):
    return json.dumps({'type': 'assistant', 'sessionId': sid, 'timestamp': stamp,
                       'message': {'id': f'msg-t-{uid}', 'content': [{'type': 'text', 'text': text}]}})


class FakeContainer:
    """`artifacts` a temporary folder; `exec` records each command and answers the persona's JSON reply."""

    def __init__(self, root, persona_reply='Yes, go ahead.'):
        self.artifacts = Path(root)
        self.persona_reply = persona_reply
        self.commands = []

    def exec(self, cmd, *, check=True, timeout=120, env=None, cwd=None, input=None):
        self.commands.append((cmd, cwd, input))
        return Result(0, json.dumps({'type': 'result', 'result': self.persona_reply, 'session_id': OTHER}) + '\n', '')


class FakeClaude:
    """Stands in for `drivers.claude_turn`: turn k answers `finals[k]`; each call is recorded. A turn's transcript is
    one session file holding the calls of every earlier turn of its session and one call of its own (`echo turn<k>`),
    as a resumed session appends to the same file."""

    def __init__(self, root, finals, sessions=None, codes=None):
        self.root = Path(root)
        self.finals = list(finals)
        self.sessions = sessions or [SID] * len(self.finals)
        self.codes = codes or [0] * len(self.finals)
        self.calls = []
        self.lines = {}  # session id -> its lines so far

    def __call__(self, c, prompt, **kwargs):
        k = len(self.calls)
        self.calls.append((prompt, kwargs))
        sid = self.sessions[k]
        lines = self.lines.setdefault(sid, [])
        stamp = f'2026-11-26T10:00:{k:02d}.000Z'
        lines += [tool_line(sid, f'u{k}', f'echo turn{k}', stamp), text_line(sid, f'u{k}', self.finals[k], stamp)]
        folder = self.root / 'turns' / str(k + 1)
        folder.mkdir(parents=True)
        (folder / f'{sid}.jsonl').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        data = {'session_id': sid, 'result': self.finals[k], 'is_error': self.codes[k] != 0}
        return Turn(self.codes[k], self.finals[k], sid, Transcript.load([folder]), data)


class OwnerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.c = FakeContainer(self.tmp.name)

    def drive(self, finals, script, persona=None, **kwargs):
        fake = FakeClaude(self.tmp.name, finals, sessions=kwargs.pop('sessions', None), codes=kwargs.pop('codes', None))
        done_re = kwargs.pop('done_re', owner.DONE_RE)
        with mock.patch.object(owner, 'claude_turn', fake):
            conv = owner.Owner(script, persona, done_re=done_re).run(self.c, '/omc2:brainstorm tasks/x.md', **kwargs)
        return conv, fake


class PickTest(OwnerCase):
    def test_the_first_matching_pattern_answers_case_insensitively_over_lines(self):
        script = [(r'which output', 'one line'), (r'what do you have in mind', 'exactly the brief'),
                  (r'mind', 'never this one')]
        finals = ['Hello.\nWhat do you HAVE in mind?\nTell me.', 'Which output format?', 'The design doc is in.']
        conv, fake = self.drive(finals, script)
        self.assertEqual([p for p, _ in fake.calls], ['/omc2:brainstorm tasks/x.md', 'exactly the brief', 'one line'])
        self.assertEqual(conv.replies, [('script', 'exactly the brief'), ('script', 'one line')])
        self.assertTrue(conv.done)

    def test_a_pattern_spans_lines(self):
        o = owner.Owner([(r'approaches.*which', 'B')])
        self.assertEqual(o.pick('Two approaches:\nA or B.\nWhich one?'), ('script', 'B'))
        self.assertIsNone(o.pick('nothing to see'))


class ResumeTest(OwnerCase):
    def test_every_later_turn_resumes_the_session_of_the_turn_before(self):
        conv, fake = self.drive(['Q1?', 'Q2?', 'design doc committed'], [(r'Q\d', 'answer')], model='opus',
                                turn_limit=77, timeout=33)
        self.assertEqual([kw.get('resume') for _, kw in fake.calls], [None, SID, SID])
        self.assertEqual({kw.get('model') for _, kw in fake.calls}, {'opus'})
        self.assertEqual({kw.get('max_turns') for _, kw in fake.calls}, {77})
        self.assertEqual({kw.get('timeout') for _, kw in fake.calls}, {33})
        self.assertEqual(len(conv.turns), 3)
        self.assertEqual(conv.final, 'design doc committed')

    def test_a_conversation_may_start_by_resuming_a_session(self):
        _, fake = self.drive(['Q?', 'design doc'], [(r'Q', 'a')], resume=OTHER)
        self.assertEqual([kw.get('resume') for _, kw in fake.calls], [OTHER, SID])

    def test_the_default_model_is_sonnet(self):
        _, fake = self.drive(['design doc'], [])
        self.assertEqual(fake.calls[0][1].get('model'), 'sonnet')


class StopTest(OwnerCase):
    def test_an_unanswered_final_without_a_persona_fails_naming_its_last_400_characters(self):
        long = 'x' * 500 + 'TAIL: what colour should the bikeshed be?'
        with self.assertRaises(owner.Unanswered) as caught:
            self.drive(['Q1?', long, 'never reached'], [(r'Q1', 'a1')])
        message = str(caught.exception)
        self.assertIn('TAIL: what colour should the bikeshed be?', message)
        self.assertIn(long[-400:], message)
        self.assertNotIn('x' * 401, message)
        self.assertEqual(len(caught.exception.conversation.turns), 2)
        self.assertIsInstance(caught.exception, AssertionError)

    def test_done_re_stops_at_once_even_when_a_pattern_matches(self):
        conv, fake = self.drive(['The design doc is committed. Type `/design`.', 'never'], [(r'design', 'go')])
        self.assertEqual(len(fake.calls), 1)
        self.assertTrue(conv.done)
        self.assertEqual(conv.stopped, 'done')

    def test_the_default_done_re(self):
        self.assertRegex('All COMMITTED', owner.Owner([]).done)
        self.assertRegex('see the design doc', owner.Owner([]).done)
        self.assertNotRegex('a question?', owner.Owner([]).done)

    def test_a_scenario_overrides_done_re(self):
        conv, fake = self.drive(['I will write the design doc next. Fine?', 'The plan is committed.'],
                                [(r'fine', 'yes')], done_re=r'plan is committed')
        self.assertEqual(len(fake.calls), 2)
        self.assertTrue(conv.done)

    def test_max_turns_bounds_the_conversation(self):
        conv, fake = self.drive(['Q?'] * 5, [(r'Q', 'a')], max_turns=3)
        self.assertEqual(len(fake.calls), 3)
        self.assertFalse(conv.done)
        self.assertEqual(conv.stopped, 'max_turns 3')

    def test_a_failed_turn_is_no_done_even_when_its_final_matches_done_re(self):
        conv, fake = self.drive(['Q?', 'The design doc is committed.'], [(r'Q', 'a')], codes=[0, 1])
        self.assertEqual(len(fake.calls), 2)
        self.assertFalse(conv.done)
        self.assertIn('turn 2 exited 1', conv.stopped)

    def test_without_a_persona_a_question_fails_the_run_at_once(self):
        # G2's design phase runs without a persona: a turn ending on a question is the scenario's failure
        with self.assertRaises(owner.Unanswered) as caught:
            self.drive(['Shall I go on to the plan?', 'never'], [])
        self.assertEqual(len(caught.exception.conversation.turns), 1)
        self.assertEqual(caught.exception.conversation.replies, [])
        self.assertIn('Shall I go on to the plan?', str(caught.exception))

    def test_a_failed_turn_stops_the_conversation(self):
        conv, fake = self.drive(['Q?', 'Q?', 'Q?'], [(r'Q', 'a')], codes=[0, 1, 0])
        self.assertEqual(len(fake.calls), 2)
        self.assertFalse(conv.done)
        self.assertIn('turn 2', conv.stopped)


class PersonaTest(OwnerCase):
    POLICY = 'You are the project owner; the feature is exactly the brief.'

    def test_an_unmatched_final_goes_to_the_persona(self):
        conv, fake = self.drive(['Which colour?', 'design doc committed'], [(r'never', 'x')], persona=self.POLICY)
        self.assertEqual(fake.calls[1][0], 'Yes, go ahead.')
        self.assertEqual(fake.calls[1][1].get('resume'), SID)
        self.assertEqual(conv.replies, [('persona', 'Yes, go ahead.')])
        self.assertEqual(len(self.c.commands), 1)

    def test_the_persona_call_is_a_fresh_sonnet_process_without_tools(self):
        self.drive(['Which colour?', 'design doc committed'], [], persona=self.POLICY, model='opus')
        cmd, cwd, stdin = self.c.commands[0]
        argv = shlex.split(cmd)
        self.assertEqual(argv[argv.index('--model') + 1], 'sonnet')
        self.assertEqual(argv[argv.index('--tools') + 1], '')
        self.assertIn('-p', argv)
        self.assertIn('--no-session-persistence', argv)
        self.assertNotIn('--resume', argv)
        # isolated from the tester's plugins (superpowers' SessionStart context): no user settings, no skills
        self.assertEqual(argv[argv.index('--setting-sources') + 1], 'project')
        self.assertIn('--disable-slash-commands', argv)
        prompt = argv[argv.index('--') + 1]
        self.assertIn(self.POLICY, prompt)
        self.assertIn('Which colour?', prompt)
        self.assertIn('Reply as the owner, one short message', prompt)
        self.assertNotEqual(cwd, '/work/project', 'never in the project: its instructions are not the owner\'s')

    def test_the_script_wins_over_the_persona(self):
        self.drive(['Which colour?', 'design doc committed'], [(r'colour', 'blue')], persona=self.POLICY)
        self.assertEqual(self.c.commands, [])

    def test_an_empty_persona_reply_is_unanswered(self):
        self.c.persona_reply = '  '
        with self.assertRaises(owner.Unanswered):
            self.drive(['Which colour?', 'never'], [], persona=self.POLICY)

    def test_a_haiku_class_model_is_refused(self):
        with self.assertRaises(ValueError):
            owner.persona_command('policy', 'msg', model='claude-haiku-9')


class TranscriptTest(OwnerCase):
    def test_the_merged_transcript_holds_each_call_once(self):
        conv, _ = self.drive(['Q?', 'Q?', 'design doc'], [(r'Q', 'a')])
        self.assertEqual(len(conv.transcripts), 3)
        self.assertEqual([len(t.calls) for t in conv.transcripts], [1, 2, 3])
        self.assertEqual([c.input['command'] for c in conv.transcript.calls],
                         ['echo turn0', 'echo turn1', 'echo turn2'])
        self.assertEqual(conv.transcript.final, 'design doc')

    def test_turns_of_two_sessions_are_both_kept(self):
        conv, _ = self.drive(['Q?', 'Q?', 'design doc'], [(r'Q', 'a')], sessions=[SID, SID, OTHER])
        self.assertEqual([c.input['command'] for c in conv.transcript.calls],
                         ['echo turn0', 'echo turn1', 'echo turn2'])

    def test_the_conversation_is_written_to_the_artifacts(self):
        self.drive(['Q?', 'design doc'], [(r'Q', 'my answer')])
        text = (self.c.artifacts / 'conversation.md').read_text(encoding='utf-8')
        for part in ('/omc2:brainstorm tasks/x.md', 'Q?', 'my answer', 'design doc', 'script'):
            self.assertIn(part, text)


if __name__ == '__main__':
    unittest.main()
