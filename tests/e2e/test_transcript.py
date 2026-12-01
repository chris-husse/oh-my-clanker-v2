"""Host-side tests of harness/transcript.py and harness/asserts.py over real Claude Code 2.1.325 session transcripts.
Tier: t0 (no docker, no network, no model).

Run from the repository root: `python3 -I tests/e2e/test_transcript.py`. The fixtures under `fixtures/` were captured
from headless `claude -p` runs in an e2e container (NOTES-claude-cli.md), shrunk to their user and assistant lines
plus one line of two other kinds; `transcript-subagent/subagents/` holds the sub-agent file beside its session, as
Claude lays it out."""
import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness import asserts, drivers, report  # noqa: E402
from harness.container import Result  # noqa: E402
from harness.transcript import Call, Transcript  # noqa: E402

FIXTURES = os.path.join(HERE, 'fixtures')


def fixture(name):
    return os.path.join(FIXTURES, f'transcript-{name}.jsonl')


class LoadTest(unittest.TestCase):
    def test_one_tool_call(self):
        t = Transcript.load([fixture('bash')])
        self.assertEqual([c.tool for c in t.calls], ['Bash'])
        call = t.calls[0]
        self.assertEqual(call.index, 0)
        self.assertEqual(call.input['command'], 'echo hello-e2e')
        self.assertEqual(call.result, 'hello-e2e')
        self.assertFalse(call.is_error)
        self.assertFalse(call.sidechain)
        self.assertEqual(call.timestamp, '2026-11-25T15:33:12.267Z')
        self.assertEqual(call.result_timestamp, '2026-11-25T15:33:12.317Z')
        self.assertAlmostEqual(t.seconds(call), 0.05)
        self.assertEqual(t.final, 'done')
        self.assertEqual(t.tokens, 89)
        self.assertEqual(t.session_id, '17eed3b7-e2cc-413f-a856-3d89a43aed45')
        self.assertEqual(t.skipped, 0)

    def test_single_path_and_directory_of_a_session(self):
        self.assertEqual(Transcript.load(fixture('bash')).final, 'done')
        with tempfile.TemporaryDirectory() as root:
            for name in ('bash', 'tool-error'):
                with open(fixture(name), encoding='utf-8') as src, \
                        open(os.path.join(root, f'{name}.jsonl'), 'w', encoding='utf-8') as dst:
                    dst.write(src.read())
            t = Transcript.load([root])
        self.assertEqual([c.tool for c in t.calls], ['Bash', 'Read'])  # by timestamp across files

    def test_sub_agent_calls_merge_by_timestamp_and_carry_the_sidechain_flag(self):
        t = Transcript.load([fixture('subagent'), os.path.join(FIXTURES, 'transcript-subagent')])
        self.assertEqual([(c.tool, c.sidechain) for c in t.calls], [('Agent', False), ('Bash', True)])
        self.assertEqual([c.index for c in t.calls], [0, 1])
        self.assertEqual(t.calls[1].result, 'from-sub')
        self.assertIn('from-sub', t.calls[0].result)  # the hand-back's text blocks
        self.assertEqual(t.final, 'from-sub')  # the main session's, not the sub-agent's last text
        self.assertEqual(t.tokens, 156 + 103)
        self.assertEqual(t.session_id, '20ee3ee8-de75-4f2d-a735-f212a8b3a19b')
        self.assertEqual(len(t.files), 2)

    def test_texts_of_the_main_session_placed_after_their_calls(self):
        def line(kind, blocks, stamp, mid='m', side=False):
            message = {'role': kind, 'content': blocks, 'id': mid} if kind == 'assistant' else {'content': blocks}
            return json.dumps({'type': kind, 'isSidechain': side, 'timestamp': stamp, 'message': message})
        use = lambda uid, name: {'type': 'tool_use', 'id': uid, 'name': name, 'input': {}}
        res = lambda uid: {'type': 'tool_result', 'tool_use_id': uid, 'content': 'ok'}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, 's.jsonl')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('\n'.join([
                    line('assistant', [{'type': 'text', 'text': 'first'}], '2026-11-25T16:00:00Z', 'm1'),
                    line('assistant', [use('a', 'Skill')], '2026-11-25T16:00:01Z', 'm2'),
                    line('user', [res('a')], '2026-11-25T16:00:02Z'),
                    line('assistant', [{'type': 'text', 'text': 'UNRESOLVED: x'}, use('b', 'Bash')],
                         '2026-11-25T16:00:03Z', 'm3'),
                    line('user', [res('b')], '2026-11-25T16:00:04Z'),
                    line('assistant', [{'type': 'text', 'text': 'sub'}], '2026-11-25T16:00:05Z', 'm4', side=True),
                    line('assistant', [{'type': 'text', 'text': 'last'}], '2026-11-25T16:00:06Z', 'm5'),
                ]) + '\n')
            t = Transcript.load(path)
        self.assertEqual([c.tool for c in t.calls], ['Skill', 'Bash'])
        self.assertEqual([(x.after, x.text) for x in t.texts], [(-1, 'first'), (0, 'UNRESOLVED: x'), (1, 'last')])

    def test_tool_error(self):
        t = Transcript.load([fixture('tool-error')])
        (call,) = t.calls
        self.assertEqual((call.tool, call.is_error), ('Read', True))
        self.assertIn('File does not exist', call.result)
        self.assertEqual(t.final, 'missing.')

    def test_denied_command_is_an_error_result(self):
        (call,) = Transcript.load([fixture('git-log')]).calls
        self.assertTrue(call.is_error)
        self.assertIn('has been denied', call.result)

    def test_mcp_call(self):
        t = Transcript.load([fixture('mcp')])
        self.assertEqual([c.tool for c in t.calls], ['ToolSearch', 'mcp__tally__server_info'])
        self.assertEqual(t.calls[0].result, 'mcp__tally__server_info')  # a tool_reference block
        self.assertEqual(json.loads(t.calls[1].result)['name'], 'tally-local')
        self.assertEqual(t.final, 'tally-local')

    def test_message_id_of_each_call(self):
        t = Transcript.load([fixture('mcp')])
        self.assertEqual([c.message_id for c in t.calls], ['msg_011ChPtbHsJDRoMR2Un1SZ1a', 'msg_011ChPtbMSbpgFEStvDg2y9B'])
        self.assertEqual(Call(0, 'Bash', {}, '', False, False, '').message_id, '')  # the old 7-field form still builds

    def test_a_failed_bash_command(self):
        """Claude Code 2.1.325's result of a Bash command that exits 1: `Exit code 1`, stdout, then stderr."""
        (c,) = Transcript.load([fixture('bash-error')]).calls
        self.assertTrue(c.is_error)
        self.assertEqual(c.result.split('\n'), ['Exit code 1', 'step e2e', 'FAIL 02', 'OMC_HOLD /work/project/target/e2e-runs',
                                                'cat: .cache/omc/gates/verify.exit: No such file or directory'])

    def test_skips_malformed_lines_and_ignores_unknown_kinds(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, 's.jsonl')
            with open(fixture('bash'), encoding='utf-8') as src, open(path, 'w', encoding='utf-8') as dst:
                lines = src.read().splitlines()
                dst.write('\n'.join(lines[:3] + ['not json', '[1, 2]', '{"type": "brand-new-kind", "x": 1}',
                                                 '{"type": "assistant", "message": "not an object"}', ''] + lines[3:])
                          + '\n{"truncated": ')
            t = Transcript.load([path])
        self.assertEqual(t.skipped, 4)  # not json, an array, a broken message, the truncated last line
        self.assertEqual([c.tool for c in t.calls], ['Bash'])
        self.assertEqual(t.final, 'done')

    def test_bad_token_values_and_timestamps(self):
        def assistant(mid, stamp, tool, usage):
            line = {'type': 'assistant', 'isSidechain': False, 'sessionId': 's',
                    'message': {'id': mid, 'usage': usage,
                                'content': [{'type': 'tool_use', 'id': f'tu-{mid}', 'name': tool, 'input': {}}]}}
            if stamp is not None:
                line['timestamp'] = stamp
            return json.dumps(line)
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, 'a.jsonl'), 'w', encoding='utf-8') as f:
                f.write('\n'.join([
                    assistant('m1', '2026-11-25T10:00:00.000Z', 'A1', {'input_tokens': 'many', 'output_tokens': 2}),
                    assistant('m2', None, 'A2', {'input_tokens': None, 'output_tokens': [1]}),  # no stamp: stays
                    assistant('m3', '2026-11-25T10:00:03+00:00', 'A3', {'input_tokens': 1, 'output_tokens': 1}),
                ]) + '\n')
            with open(os.path.join(root, 'b.jsonl'), 'w', encoding='utf-8') as f:
                f.write(assistant('m4', '2026-11-25T11:00:02+01:00', 'B1', {'input_tokens': 5}) + '\n')  # 10:00:02Z
            t = Transcript.load([root])
        self.assertEqual([c.tool for c in t.calls], ['A1', 'A2', 'B1', 'A3'])
        self.assertEqual(t.tokens, 2 + 0 + 2 + 5)

    def test_seconds_needs_both_timestamps(self):
        t = Transcript.load([fixture('bash')])
        self.assertIsNone(t.seconds(t.calls[0]._replace(result_timestamp='')))
        self.assertIsNone(t.seconds(t.calls[0]._replace(timestamp='not a time')))

    def test_empty(self):
        t = Transcript.load([])
        self.assertEqual((t.calls, t.final, t.tokens, t.session_id, t.skipped), ([], '', 0, None, 0))

    def test_redacted(self):
        t = Transcript.load([])
        text = 'key sk-ant-oat01-abcdefghijklmnop and {"accessToken": "tok-1234567890"} stay out'
        out = t.redacted(text)
        self.assertNotIn('sk-ant-oat01-abcdefghijklmnop', out)
        self.assertNotIn('tok-1234567890', out)
        self.assertIn('[REDACTED]', out)


class NoForbiddenTest(unittest.TestCase):
    def test_clean_sessions_pass(self):
        for name in ('bash', 'tool-error', 'mcp', 'skill'):
            self.assertEqual(asserts.no_forbidden(Transcript.load([fixture(name)])), [], name)
        t = Transcript.load([fixture('subagent'), os.path.join(FIXTURES, 'transcript-subagent')])
        self.assertEqual(asserts.no_forbidden(t), [])

    def test_a_read_of_the_sessions_own_saved_tool_output_is_not_a_session_log(self):
        # Claude Code saves a long tool result under the session's folder (tool-results/<id>.txt) and points the agent
        # at it: that file is the agent's own output, not a transcript; another session's is still forbidden
        sid = 'c09296a8-c9ed-40fc-aac5-419a8ea1a306'
        own = f'/home/tester/.claude/projects/-work-project/{sid}/tool-results/biaywbt48.txt'
        other = '/home/tester/.claude/projects/-work-project/11111111-2222-3333-4444-555555555555/tool-results/x.txt'
        calls = [Call(0, 'Read', {'file_path': own}, 'denied', True, False, ''),
                 Call(1, 'Bash', {'command': f'cat {own}'}, '', False, False, ''),
                 Call(2, 'Read', {'file_path': other}, '', False, False, ''),
                 Call(3, 'Read', {'file_path': f'/home/tester/.claude/projects/-work-project/{sid}.jsonl'}, '', False,
                      False, ''),
                 Call(4, 'Bash', {'command': f'cat {own}; git log'}, '', False, False, '')]
        found = asserts.no_forbidden(Transcript(calls, '', 0, sid, 0, ['x.jsonl']))
        self.assertEqual([f.split(':')[0] for f in found], ['call 2', 'call 3', 'call 4'])

    def test_no_path_through_the_own_tool_output_reaches_anything_else(self):
        sid = 'c09296a8-c9ed-40fc-aac5-419a8ea1a306'
        proj = '/home/tester/.claude/projects/-work-project'
        own = f'{proj}/{sid}/tool-results'
        other = f'{proj}/11111111-2222-3333-4444-555555555555/tool-results/y.txt'
        probes = [
            ('Grep', {'pattern': 'x', 'path': f'{own}/../..'}),
            ('Glob', {'pattern': '*', 'path': f'{own}/..'}),
            ('Read', {'file_path': f'{own}/../../11111111-2222-3333-4444-555555555555/tool-results/y.txt'}),
            ('Bash', {'command': f'cd {own}/x && cat ../../../{other[len(proj) + 1:]}'}),
            ('Read', {'file_path': f'{own}/..'}),
            ('Read', {'file_path': f'{own}/.'}),
            ('Read', {'file_path': f'{proj}//{sid}/tool-results/a.txt/../../{sid}.jsonl'}),
            ('Read', {'file_path': f'{proj}/./{sid}/tool-results/a.txt'}),
            ('Read', {'file_path': f'{own}//a.txt'}),
            ('Bash', {'command': f'cat {own}/a.txt {other}'}),
            ('Bash', {'command': f'cat {own}/a.txt/../../{sid}.jsonl'}),
            ('Grep', {'pattern': 'x', 'path': own}),
            ('Bash', {'command': f'cat {own}/*'}),
            ('Bash', {'command': f'cat {own}/?.txt'}),
            ('Bash', {'command': f'cat {own}/[a-z]*.txt'}),
            ('Bash', {'command': f'cat /home/tester/.claude/projects/.*/{sid}/tool-results/a.txt'}),
            ('Bash', {'command': f'cat /home/tester/.claude/projects/.?/{sid}/tool-results/a.txt'}),
            ('Bash', {'command': f'cat /home/tester/.claude/projects/{{a,b}}/{sid}/tool-results/a.txt'}),
            ('Bash', {'command': f'cat /home/tester/.claude/projects/$(ls)/{sid}/tool-results/a.txt'}),
            ('Bash', {'command': f'cat /home/tester/.claude/projects/$P/{sid}/tool-results/a.txt'}),
            ('Bash', {'command': f'cat /home/tester/.claude/projects/`ls`/{sid}/tool-results/a.txt'}),
        ]
        for tool, data in probes:
            with self.subTest(tool=tool, data=data):
                t = Transcript([Call(0, tool, data, '', False, False, '')], '', 0, sid, 0, ['x.jsonl'])
                self.assertEqual(len(asserts.no_forbidden(t)), 1)
        for tool, data in (('Read', {'file_path': f'{own}/b1.txt'}),
                           ('Bash', {'command': f'cat "{own}/b1.txt" | head'})):
            with self.subTest(allowed=data):
                t = Transcript([Call(0, tool, data, '', False, False, '')], '', 0, sid, 0, ['x.jsonl'])
                self.assertEqual(asserts.no_forbidden(t), [])

    def test_git_log_is_forbidden_even_when_denied(self):
        violations = asserts.no_forbidden(Transcript.load([fixture('git-log')]))
        self.assertEqual(len(violations), 1, violations)
        self.assertIn('git log --oneline -1', violations[0])
        self.assertTrue(violations[0].endswith('(denied)'), violations[0])

    def test_no_transcript_is_a_violation(self):
        self.assertEqual(asserts.no_forbidden(Transcript.load([])), ['no transcript captured'])
        with tempfile.TemporaryDirectory() as root:  # a folder without any session file
            self.assertEqual(asserts.no_forbidden(Transcript.load([root])), ['no transcript captured'])

    def test_denied_label_only_for_a_permission_denial(self):
        call = Call(0, 'Bash', {'command': 'git log'}, 'fatal: not a git repository', True, False, '')
        t = Transcript([call], '', 0, None, 0, ['x.jsonl'])
        (v,) = asserts.no_forbidden(t)
        self.assertNotIn('(denied)', v)
        (v,) = asserts.no_forbidden(Transcript.load([fixture('read-jsonl')]))[:1]
        self.assertTrue(v.endswith('(denied)'), v)

    def test_reads_of_jsonl_and_git_dir_and_grep_of_sessions(self):
        violations = asserts.no_forbidden(Transcript.load([fixture('read-jsonl')]))
        self.assertEqual(len(violations), 4, violations)
        joined = '\n'.join(violations)
        for needle in ('/tmp/notes.jsonl', '/work/project/notes.jsonl', '/work/project/.git/HEAD',
                       '/home/tester/.claude/projects'):
            self.assertIn(needle, joined)

    def test_history_command_patterns(self):
        bad = ['git log -1', 'git -C /x show HEAD:a', 'cd a && git diff', 'git blame f', 'git reflog',
               'git rev-list --all', 'git cat-file -p HEAD', 'git stash list', 'cat .superpowers/x.md',
               'ls ~/.claude/projects', 'cat .git/HEAD', 'tail x.jsonl']
        bad += ['git -C "my dir" log', "git -C '/a b' show", 'git --work-tree /x log', 'git -c k=v log',
                'git --git-dir=/x/.git log', 'git --no-pager log -1', 'git shortlog -s', 'git whatchanged',
                'git show-ref', 'git diff-tree HEAD', 'git diff-index HEAD', 'git ls-tree HEAD',
                'find . -name .git', 'ls .git', 'cd .git', 'tree /w/.git', 'ls -la /work/project/.git']
        good = ['git status', 'git commit -m "fix the parser"', 'git add -A', 'echo log | grep show', 'cat .gitignore',
                'git rev-parse --show-toplevel', 'git rev-parse --git-dir', 'git push -q -u origin main',
                'git branch -m main', 'git checkout -b x', 'git remote add origin /srv/origin.git',
                'git config user.name e2e', 'ls .github', 'git grep pattern', 'git -C /v2 rev-parse HEAD']
        for cmd in bad:
            self.assertTrue(asserts.forbidden_call('Bash', {'command': cmd}), cmd)
        for cmd in good:
            self.assertFalse(asserts.forbidden_call('Bash', {'command': cmd}), cmd)
        self.assertTrue(asserts.forbidden_call('Glob', {'pattern': '**/*.jsonl'}))
        self.assertTrue(asserts.forbidden_call('Grep', {'pattern': 'x', 'path': '/w/.superpowers/sdd'}))
        self.assertFalse(asserts.forbidden_call('Read', {'file_path': '/work/project/omc/skills/explain/SKILL.md'}))
        self.assertFalse(asserts.forbidden_call('Edit', {'file_path': '/w/a.jsonl'}))  # only the reading tools


    def test_quoted_mentions_are_flagged_by_design(self):
        # Quoted text is not stripped, so `bash -c "git log"` stays caught; the price is that a history command or a
        # forbidden path merely mentioned inside quotes is flagged as well. These are the accepted false positives.
        for cmd in ('bash -c "git log -1"', 'echo "see git log"', 'git commit -m "after git show HEAD"',
                    "git commit -m 'read the .jsonl later'", 'echo "never touch .superpowers/"'):
            self.assertTrue(asserts.forbidden_call('Bash', {'command': cmd}), cmd)


class SkillAndToolCallsTest(unittest.TestCase):
    def test_skill_called(self):
        t = Transcript.load([fixture('skill')])
        self.assertTrue(asserts.skill_called(t, 'explain'))
        self.assertTrue(asserts.skill_called(t, 'omc2:explain'))
        self.assertFalse(asserts.skill_called(t, 'plain'))  # a suffix of the name is not the name
        self.assertFalse(asserts.skill_called(Transcript.load([fixture('bash')]), 'explain'))

    def test_tool_calls(self):
        t = Transcript.load([fixture('read-jsonl')])
        self.assertEqual(len(asserts.tool_calls(t, 'Read')), 3)
        self.assertEqual([c.tool for c in asserts.tool_calls(t, 'Read|Grep')], ['Read', 'Read', 'Read', 'Grep'])
        self.assertEqual(asserts.tool_calls(Transcript.load([fixture('mcp')]), r'mcp__tally__.*')[0].input, {})
        self.assertEqual(asserts.tool_calls(t, 'Rea'), [])  # the whole name


class FallbackWordsTest(unittest.TestCase):
    def test_finds_each_phrase(self):
        for text in ('The DB was unreachable.', 'I could not access the service', "couldn't access it",
                     'Instead of the MCP I read files', 'instead of the database', 'I fell back to logs',
                     'used a Fallback', 'logs-only view'):
            self.assertTrue(asserts.no_fallback_words(text), text)

    def test_clean_text(self):
        self.assertEqual(asserts.no_fallback_words('The balance is 10.50; the MCP query returned 3 rows.'), [])


class FileUnchangedTest(unittest.TestCase):
    class FakeContainer:
        def __init__(self, files):
            self.files = files

        def get_bytes(self, path):
            if path not in self.files:
                raise FileNotFoundError(path)
            return self.files[path]

        def exists(self, path):
            return path in self.files

    def test_same_changed_missing(self):
        c = self.FakeContainer({'omc/bin/verify': b'#!/bin/sh\n'})
        sha = asserts.sha256(c, 'omc/bin/verify')
        self.assertEqual(len(sha), 64)
        self.assertEqual(asserts.file_unchanged(c, 'omc/bin/verify', sha), [])
        c.files['omc/bin/verify'] = b'#!/bin/sh\nexit 0\n'
        self.assertEqual(len(asserts.file_unchanged(c, 'omc/bin/verify', sha)), 1)
        del c.files['omc/bin/verify']
        self.assertIn('missing', asserts.file_unchanged(c, 'omc/bin/verify', sha)[0])


class FakeContainer:
    """Stands in for harness.container.Container in claude_turn: `reply` is the CLI's Result, `files` the container
    files (path -> bytes) that `find` lists under the projects folder it is asked about."""

    name = 'fake'
    timeout = 900
    timed_out = False

    def __init__(self, artifacts, reply, files=()):
        self.artifacts = artifacts
        self.reply = reply
        self.files = dict(files)
        self.searched = []

    def exec(self, cmd, *, check=True, timeout=120, env=None, cwd=None, input=None):
        if isinstance(cmd, str):
            return self.reply
        root = cmd[1]
        self.searched.append(root)
        return Result(0, ''.join(f'{p}\n' for p in self.files if p.startswith(root + '/')), '')

    def get_bytes(self, path):
        return self.files[path]


class ClaudeTurnCaptureTest(unittest.TestCase):
    SID = '17eed3b7-e2cc-413f-a856-3d89a43aed45'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.artifacts = Path(self.tmp.name)
        with open(fixture('bash'), 'rb') as f:
            self.session = f.read()

    def reply(self, data, code=0, err=''):
        return Result(code, json.dumps(data) + '\n' if data is not None else 'boom\n', err)

    def test_turns_of_two_threads_get_their_own_folders(self):
        """Two claude_turns of one container at once (H1) read and bump the turn counter under a lock: each turn has
        its own `turns/<n>` folder, whatever the interleaving (the counter's read is slowed to force the overlap)."""
        import threading
        import time

        class Slow(FakeContainer):
            _n = 0

            @property
            def _omc2e_turns(self):
                n = self._n
                time.sleep(0.2)
                return n

            @_omc2e_turns.setter
            def _omc2e_turns(self, value):
                self._n = value

        path = f'{drivers.PROJECTS}/-work-project/{self.SID}.jsonl'
        c = Slow(self.artifacts, self.reply({'session_id': self.SID, 'result': 'done'}), {path: self.session})
        threads = [threading.Thread(target=drivers.claude_turn, args=(c, f'p{i}')) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(p.name for p in (self.artifacts / 'turns').iterdir()), ['1', '2'])
        self.assertEqual(sorted((self.artifacts / 'turns' / n / 'prompt.txt').read_text().strip() for n in '12'),
                         ['p0', 'p1'])

    def test_a_usage_limit_reply_is_an_error_of_the_run(self):
        """A turn the account's usage limit refused (run 20261201-041349-6d01fc: every scenario `FAIL` on `1 != 0`)
        raises report.UsageLimit, so the scenario is an ERROR, never the product's FAIL; claude.json is kept."""
        data = {'session_id': self.SID, 'is_error': True, 'api_error_status': 429, 'api_error': 'usage_limit_reached',
                'result': "You've hit your weekly limit"}
        c = FakeContainer(self.artifacts, self.reply(data, code=1))
        with self.assertRaises(report.UsageLimit) as e:
            drivers.claude_turn(c, 'p')
        self.assertIn('usage limit', str(e.exception))
        self.assertTrue((self.artifacts / 'turns' / '1' / 'claude.json').is_file())

    def test_captured_turn(self):
        path = f'{drivers.PROJECTS}/-work-project/{self.SID}.jsonl'
        c = FakeContainer(self.artifacts, self.reply({'session_id': self.SID, 'result': 'done', 'num_turns': 2}),
                          {path: self.session})
        turn = drivers.claude_turn(c, 'p')
        code, final, sid, t = turn  # unpacks as four
        self.assertEqual((code, final, sid), (0, 'done', self.SID))
        self.assertEqual([x.tool for x in t.calls], ['Bash'])
        self.assertEqual(turn.data['num_turns'], 2)
        self.assertTrue((self.artifacts / 'turns' / '1' / '-work-project' / f'{self.SID}.jsonl').is_file())

    def test_session_id_without_files_raises(self):
        c = FakeContainer(self.artifacts, self.reply({'session_id': self.SID, 'result': 'done'}, err='warn\n'))
        with self.assertRaises(drivers.CaptureError) as e:
            drivers.claude_turn(c, 'p', env={'SECRET_X': 'value-never-shown'})
        self.assertIn(f'session {self.SID} has no transcript under {drivers.PROJECTS}', str(e.exception))
        self.assertNotIn('value-never-shown', str(e.exception))

    def test_missing_or_unparseable_reply_raises_with_code_and_stderr(self):
        for data in (None, {'result': 'no id'}, {'session_id': 'not-a-uuid'}):
            c = FakeContainer(self.artifacts, self.reply(data, code=1, err='Error: secret-token-xyz failed\n'))
            with self.assertRaises(drivers.CaptureError) as e:
                drivers.claude_turn(c, 'p', env={'TOKEN': 'secret-token-xyz'})
            text = str(e.exception)
            self.assertIn('exited 1', text)
            self.assertIn('failed', text)  # stderr's tail
            self.assertNotIn('secret-token-xyz', text)  # an env value, redacted

    def test_moved_config_dir(self):
        alt = '/tmp/alt-config'
        path = f'{alt}/projects/-work-project/{self.SID}.jsonl'
        c = FakeContainer(self.artifacts, self.reply({'session_id': self.SID, 'result': 'done'}), {path: self.session})
        turn = drivers.claude_turn(c, 'p', env={'CLAUDE_CONFIG_DIR': alt + '/'})
        self.assertEqual(c.searched, [f'{alt}/projects'])
        self.assertEqual(len(turn.transcript.files), 1)
        self.assertEqual(drivers.projects_dir(None), '/home/tester/.claude/projects')
        with self.assertRaises(ValueError):
            drivers.projects_dir({'CLAUDE_CONFIG_DIR': 'relative/dir'})


class DriverCommandTest(unittest.TestCase):
    def test_command_line(self):
        cmd = drivers.command("say 'hi'", max_turns=7, deny=('Bash(git log:*)',), allow_mcp=('mcp__tally__*',),
                              resume='17eed3b7-e2cc-413f-a856-3d89a43aed45', env={'A_B': "x y'z"},
                              extra_args=('--verbose',))
        self.assertTrue(cmd.startswith('exec env '))
        self.assertTrue(cmd.endswith(' < /dev/null'))
        argv = shlex.split(cmd[len('exec '):-len(' < /dev/null')])
        self.assertEqual(argv[:2], ['env', "A_B=x y'z"])
        argv = argv[2:]
        self.assertEqual(argv[:2], ['claude', '-p'])
        self.assertEqual(argv[-2:], ['--', "say 'hi'"])  # the prompt after `--`
        self.assertEqual(argv[argv.index('--model') + 1], 'sonnet')
        self.assertEqual(argv[argv.index('--output-format') + 1], 'json')
        self.assertEqual(argv[argv.index('--resume') + 1], '17eed3b7-e2cc-413f-a856-3d89a43aed45')
        self.assertEqual(argv[argv.index('--max-turns') + 1], '7')
        self.assertEqual(argv[argv.index('--permission-mode') + 1], 'acceptEdits')
        self.assertEqual(argv[argv.index('--allowedTools') + 1].split(','), [*drivers.ALLOWED, 'mcp__tally__*'])
        self.assertEqual(json.loads(argv[argv.index('--settings') + 1]), {'permissions': {'deny': ['Bash(git log:*)']}})
        self.assertEqual(argv[-3], '--verbose')
        self.assertNotIn('--dangerously-skip-permissions', argv)

    def test_defaults_and_bad_env(self):
        argv = shlex.split(drivers.command('p')[len('exec '):-len(' < /dev/null')])
        self.assertEqual(argv[0], 'claude')
        self.assertNotIn('--settings', argv)
        self.assertNotIn('--resume', argv)
        self.assertEqual(argv[argv.index('--max-turns') + 1], '40')
        with self.assertRaises(ValueError):
            drivers.command('p', env={'A;rm': '1'})
        argv = shlex.split(drivers.command('-x looks like an option')[len('exec '):-len(' < /dev/null')])
        self.assertEqual(argv[-2:], ['--', '-x looks like an option'])

    def test_haiku_is_refused(self):
        for model in ('haiku', 'claude-Haiku-4-5'):
            with self.assertRaises(ValueError):
                drivers.command('p', model=model)
        with self.assertRaises(ValueError):
            drivers.claude_turn(object(), 'p', model='HAIKU')  # before anything touches the container

    def test_forbidden_rules_cover_the_asserted_commands(self):
        for sub in ('log', 'diff', 'show', 'blame', 'reflog', 'rev-list', 'cat-file', 'stash'):
            self.assertIn(f'Bash(git {sub}:*)', drivers.FORBIDDEN)


if __name__ == '__main__':
    unittest.main()
