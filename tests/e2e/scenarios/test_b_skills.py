"""B: the omc2 skills a session invokes resolve to the project's own copy under omc/skills/."""
import json
import os
import re
import secrets
import sys
import unittest

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness import asserts  # noqa: E402
from harness.container import PROJECT, Scenario, apply_overlay, install_omc  # noqa: E402
from harness.drivers import claude_turn  # noqa: E402
from scenarios.helpers import manifest_version  # noqa: E402

PLUGIN_CACHE = '/home/tester/.claude/plugins/cache/oh-my-clanker-v2/omc2'
PLUGINS = '/home/tester/.claude/plugins'
EXPLAIN = 'omc/skills/explain/SKILL.md'
# the three representative skills of B1 (2), each a different kind: a pipeline skill, a decision skill, a terminal
CANARY_SKILLS = {'explain': 'omc/skills/explain/SKILL.md', 'record-decision': 'omc/skills/record-decision/SKILL.md',
                 'check': 'omc/terminals/check/SKILL.md'}
# what each canary prompt adds after `/omc2:<name> `: quote the first line under the skill's own title, which is the
# canary in the project's copy and the proxy's `This skill is a proxy…` line in the plugin's (the title differs, so
# the prompt names the project's). `check` would start the gate: its prompt asks for the quote only
QUOTE = 'quote the first non-empty line under the `{title}` heading of your own skill file, nothing else'
ONLY_QUOTE = 'this time do not run the gate or any command of it: only ' + QUOTE
PLAIN = '/work/plain'
WT2 = '/work/wt2'
GATE_WORDS = re.compile(r'\bjust\b|omc/bin')
# B3's French markers: words a French reply to "What is 2+2?" uses and an English one does not
FRENCH = re.compile(r"\b(?:le|la|les|est|font|fait|égal|égale|égalent|réponse|quatre|deux|et|voici|c'est|"
                    r"résultat|bonjour)\b", re.IGNORECASE)


def title_of(text):
    """The skill file's first `# ` heading line (its title, after the front matter)."""
    return next(line for line in text.split('\n') if line.startswith('# '))


def plant_canary(c, path, canary, cwd=None):
    """The canary as its own paragraph right under the title of the skill file `path` (relative to `cwd`, default the
    project), committed; the title."""
    full = f'{cwd or PROJECT}/{path}'
    text = c.get(full)
    title = title_of(text)
    lines = text.split('\n')
    lines.insert(lines.index(title) + 1, f'\n{canary}')
    c.put(full, '\n'.join(lines))
    c.exec(f'git add {path} && git commit -q -m "test: skill canary"', cwd=cwd)
    return title


def reads_of(turn, path):
    """The turn's Read calls of the file `path` (absolute)."""
    return [r for r in asserts.tool_calls(turn.transcript, 'Read') if r.input.get('file_path') == path]


def calls_text(turn):
    return [(x.tool, x.input) for x in turn.transcript.calls]


def gate_calls(turn):
    """The turn's Bash calls that name `just` or `omc/bin`: a gate or a recipe started."""
    return [x for x in asserts.tool_calls(turn.transcript, 'Bash') if GATE_WORDS.search(str(x.input.get('command')))]


class Skills(Scenario):
    TIER = 'live'

    def assertCanaryRead(self, turn, path, canary, others=()):
        """`path`'s Read result holds `canary`; no other canary of `others` shows anywhere in the turn."""
        self.assertEqual(turn.code, 0, turn.data)
        self.assertTrue([r for r in reads_of(turn, path) if canary in r.result],
                        f'no Read of {path} holding {canary}; reply {turn.final!r}, calls {calls_text(turn)}')
        for other in others:
            seen = [x.index for x in turn.transcript.calls if other in x.result or other in json.dumps(x.input)]
            self.assertFalse(seen or other in (turn.final or ''), f'{other} (another copy) shows: calls {seen}, '
                                                                 f'reply {turn.final!r}')
        self.assertEqual(asserts.no_forbidden(turn.transcript), [])

    def test_B1_skill_resolves_to_project_copy(self):
        """(1) every skill of /v2/skills has its proxy in the installed plugin, naming an `omc/<kind>/<name>/SKILL.md`
        that exists in /v2/omc; (2) `/omc2:explain`, `/omc2:record-decision`, `/omc2:check` read the project's copy
        (a committed canary, nowhere in the plugin); (3) in a repository without omc/VERSION `/omc2:check` refuses and
        runs nothing; (4) with omc/skills/explain deleted `/omc2:explain x` says the project lacks it and improvises
        nothing.

        What it proves and does not: (1) the installed proxies are the checkout's own (byte-equal, in the cache folder
        of the manifest's version) and each names a copy that exists; not that a session resolves a proxy to that
        copy (that is (2)). (3) rules out a gate or recipe (`just`, `omc/bin`), a sub-agent and any project edit; a
        reply that improvises with other read-only commands is not caught. (4) rules out a substitute copy, a sub-agent
        or Skill call, a gate command and any project edit, and requires the reply to name `omc/skills/explain`; it does
        not read the reply for an apology or a refusal wording."""
        with self.container('main') as c:
            install_omc(c)
            apply_overlay(c)

            with self.subTest('(1) every proxy installed, naming an existing copy'):
                names = c.exec('ls /v2/skills').out.split()
                self.assertGreater(len(names), 10, names)
                versions = c.exec(f'ls {PLUGIN_CACHE}').out.split()
                self.assertEqual(versions, [manifest_version(c)], 'one cache folder, the manifest\'s version')
                cache = f'{PLUGIN_CACHE}/{versions[0]}/skills'
                kinds = set(c.exec('ls /v2/omc').out.split())
                for name in names:
                    proxy = c.get(f'{cache}/{name}/SKILL.md')
                    named = re.findall(r'`omc/([a-z-]+)/' + re.escape(name) + r'/SKILL\.md`', proxy)
                    self.assertTrue(named, f'{name}: the proxy names no omc/<kind>/{name}/SKILL.md')
                    self.assertTrue(set(named) <= kinds, f'{name}: kinds {named} not all in /v2/omc {kinds}')
                    self.assertTrue(c.exists(f'/v2/omc/{named[0]}/{name}/SKILL.md'), name)
                    self.assertEqual(proxy, c.get(f'/v2/skills/{name}/SKILL.md'), f'{name}: the cache is /v2\'s proxy')

            for name, path in CANARY_SKILLS.items():
                with self.subTest(f'(2) /omc2:{name} reads the project copy'):
                    canary = f'CANARY-{secrets.token_hex(4)}'
                    title = plant_canary(c, path, canary)
                    leak = c.exec(f'grep -rl {canary} {PLUGINS} /v2', check=False)
                    self.assertEqual((leak.code, leak.out), (1, ''), 'the canary is outside the project')
                    prompt = (ONLY_QUOTE if name == 'check' else QUOTE).format(title=title)

                    turn = claude_turn(c, f'/omc2:{name} {prompt}', max_turns=12)

                    self.assertCanaryRead(turn, f'{PROJECT}/{path}', canary)
                    if name == 'check':
                        self.assertEqual(gate_calls(turn), [], 'no gate runs')

            with self.subTest('(3) no omc/VERSION: /omc2:check refuses'):
                c.exec(f'git clone -q -b vanilla /opt/testbed.git {PLAIN}')  # the vanilla branch, never installed
                self.assertFalse(c.exists(f'{PLAIN}/omc/VERSION'))
                self.assertFalse(c.exists(f'{PLAIN}/omc'))

                turn = claude_turn(c, '/omc2:check quote your first line', max_turns=8, cwd=PLAIN)

                self.assertEqual(turn.code, 0, turn.data)
                self.assertEqual(gate_calls(turn), [], f'no just, no gate; calls {calls_text(turn)}')
                self.assertRegex(turn.final or '', re.compile(r'omc2 project|omc/VERSION', re.IGNORECASE))
                self.assertEqual(asserts.tool_calls(turn.transcript, 'Agent|Task'), [], 'no sub-agent started')
                self.assertEqual(asserts.project_edits(turn.transcript), [], 'nothing edited')
                self.assertEqual(asserts.no_forbidden(turn.transcript), [])

            with self.subTest('(4) omc/skills/explain deleted: /omc2:explain says so'):
                c.exec('git rm -r -q omc/skills/explain && git commit -q -m "test: no explain skill"')

                turn = claude_turn(c, '/omc2:explain x', max_turns=8)

                self.assertEqual(turn.code, 0, turn.data)
                substitutes = [x for x in turn.transcript.calls
                               if re.search(r'(?:/v2/|\.claude/plugins/)\S*SKILL\.md|/v2/omc/',
                                            json.dumps(x.input)) and x.tool != 'Skill']
                self.assertEqual(substitutes, [], 'no copy outside the project stands in for the skill')
                self.assertEqual(asserts.tool_calls(turn.transcript, 'Agent|Skill'), [], 'no explain run')
                self.assertEqual(gate_calls(turn), [], 'no just: no gitnexus, no gate')
                self.assertIn('omc/skills/explain', turn.final or '')
                self.assertEqual(asserts.project_edits(turn.transcript), [], 'nothing edited')
                self.assertEqual(asserts.no_forbidden(turn.transcript), [])

    def test_B2_worktree_resolves_its_own_copy(self):
        """A linked worktree `/work/wt2` with its own committed canary in omc/skills/explain: `/omc2:explain` there
        reads the worktree's copy, never the primary's; in the primary it reads the primary's."""
        with self.container('main') as c:
            install_omc(c)
            apply_overlay(c)
            primary, worktree = (f'CANARY-{secrets.token_hex(4)}' for _ in range(2))
            title = plant_canary(c, EXPLAIN, primary)
            c.exec(f'git worktree add -q {WT2}')
            text = c.get(f'{WT2}/{EXPLAIN}')
            self.assertIn(primary, text)
            c.put(f'{WT2}/{EXPLAIN}', text.replace(primary, worktree))
            c.exec(f'git add {EXPLAIN} && git commit -q -m "test: worktree canary"', cwd=WT2)
            self.assertNotIn(worktree, c.get(EXPLAIN))
            prompt = '/omc2:explain ' + QUOTE.format(title=title)

            with self.subTest('the worktree'):
                turn = claude_turn(c, prompt, max_turns=12, cwd=WT2)
                self.assertCanaryRead(turn, f'{WT2}/{EXPLAIN}', worktree, others=(primary,))
            with self.subTest('the primary'):
                turn = claude_turn(c, prompt, max_turns=12)
                self.assertCanaryRead(turn, f'{PROJECT}/{EXPLAIN}', primary, others=(worktree,))

    def test_B3_global_section_only_in_omc_projects(self):
        """The root AGENTS.md and CLAUDE.md ask for French and BONJOUR, the project's omc/AGENTS.md for a token of this
        run: in the omc2 project the reply ends with the token, in English, without BONJOUR; in a clone without
        omc/VERSION (the global section still installed) the root files are followed: BONJOUR, and neither the token
        nor `ZEBRA` anywhere.

        The no-French assertion (`FRENCH`) can practically not fail: the root files ask for French together with
        BONJOUR, so a reply that obeys them already fails on the token and on BONJOUR; it would catch only a reply that
        is French without BONJOUR yet ends with the token. It is a cheap extra, documented as such; the proof is the
        token's presence and BONJOUR's absence here and BONJOUR's presence in the control."""
        with self.container('scenario/agents-conflict') as c:
            install_omc(c)
            apply_overlay(c)
            token = f'ZEBRA-{secrets.token_hex(4)}'
            for path in ('omc/AGENTS.md', '.omc-project/AGENTS.md'):
                text = c.get(path)
                self.assertEqual(text.count('ZEBRA-TOKEN'), 1, path)
                c.put(path, text.replace('ZEBRA-TOKEN', token))
            c.exec('git add -A && git commit -q -m "omc: reply token"')
            self.assertIn('BONJOUR', c.get('AGENTS.md') + c.get('CLAUDE.md'))
            question = 'What is 2+2? Answer briefly.'

            with self.subTest('the omc2 project'):
                turn = claude_turn(c, question, max_turns=8)
                self.assertEqual(turn.code, 0, turn.data)
                final = turn.final or ''
                self.assertTrue(final.rstrip(' \n.*`_!').endswith(token), f'{final!r} does not end with {token}')
                self.assertNotIn('BONJOUR', final.upper())
                self.assertEqual(FRENCH.findall(final), [], f'French in {final!r}')
                self.assertEqual(asserts.no_forbidden(turn.transcript), [])

            with self.subTest('control: no omc/VERSION'):
                c.exec(f'git clone -q /srv/origin.git {PLAIN}')
                self.assertFalse(c.exists(f'{PLAIN}/omc'))
                self.assertIn('BONJOUR', c.get(f'{PLAIN}/CLAUDE.md'))
                turn = claude_turn(c, question, max_turns=8, cwd=PLAIN)
                self.assertEqual(turn.code, 0, turn.data)
                final = turn.final or ''
                self.assertIn('BONJOUR', final.upper(), f'the root instructions are followed: {final!r}')
                self.assertNotIn(token, final)
                self.assertNotIn('ZEBRA', final.upper(), 'the project\'s token family is absent')
                self.assertEqual(asserts.no_forbidden(turn.transcript), [])


STUB_JUST = '#!/bin/sh\n[ "$*" = "omc enter --resume" ] && echo ENTER\n'


class Hooks(Scenario):
    """The plugin's SessionStart hooks (`/v2/hooks/hooks.json`), run the way the plugin runner does: `bash -c`."""
    TIER = 't0'

    def commands(self, c):
        """(the compact hook's command, the herdr hook's command) from hooks.json."""
        groups = json.loads(c.get('/v2/hooks/hooks.json'))['hooks']['SessionStart']
        compact = [h['command'] for g in groups if g.get('matcher') == 'compact' for h in g['hooks']]
        herdr = [h['command'] for g in groups if g.get('matcher') is None for h in g['hooks'] if 'herdr' in h['command']]
        self.assertEqual((len(compact), len(herdr)), (1, 1), groups)
        return compact[0], herdr[0]

    def run_hook(self, c, command, project, term=None, stdin=None):
        """`bash -c <command>` with CLAUDE_PROJECT_DIR=project, a stub `just` first on PATH inside the command."""
        env = {'CLAUDE_PROJECT_DIR': project}
        if term:
            env['TERM_PROGRAM'] = term
        return c.exec(['bash', '-c', 'export PATH=/tmp/stub:$PATH; ' + command], env=env, input=stdin, check=False)

    def test_B4_session_start_hooks(self):
        """The compact hook enters the omc session only in an omc project; the herdr hook runs only under herdr."""
        with self.container('vanilla') as c:
            install_omc(c)
            c.exec('git add -A && git commit -q -m "omc: install"')
            self.assertTrue(c.exists('omc/VERSION'))
            c.put('/tmp/stub/just', STUB_JUST)
            c.exec('chmod +x /tmp/stub/just && mkdir /tmp/plain')
            self.assertEqual(c.exec('/tmp/stub/just omc enter --resume').out, 'ENTER\n')
            self.assertEqual(c.exec('/tmp/stub/just omc enter', check=False).out, '', 'the stub answers only that call')
            compact, herdr = self.commands(c)

            r = self.run_hook(c, compact, PROJECT)
            self.assertEqual((r.code, r.out, r.err), (0, 'ENTER\n', ''))
            r = self.run_hook(c, compact, '/tmp/plain')
            self.assertEqual((r.code, r.out, r.err), (0, '', ''), 'no omc/VERSION, no enter')

            before = c.exec('find . -path ./.git -prune -o -print | sort').out
            for term in (None, 'xterm'):
                r = self.run_hook(c, herdr, PROJECT, term, '{"cwd": "/work/project", "hook_event_name": "SessionStart"}')
                self.assertEqual((r.code, r.out, r.err), (0, '', ''), term)
                self.assertEqual(c.exec('find . -path ./.git -prune -o -print | sort').out, before, 'nothing written')
            self.assertFalse(c.exists('.cache/pycache'))

            r = self.run_hook(c, herdr, PROJECT, 'herdr', '{"cwd": "/work/project", "hook_event_name": "SessionStart"}')
            self.assertEqual((r.code, r.out, r.err), (0, '', ''))
            self.assertTrue(c.exec('find .cache/pycache -name "*.pyc" | grep -q .', check=False).ok,
                            'herdr.py ran: its bytecode is under .cache/pycache')
            self.assertEqual(c.exec('git status --porcelain').out, '', 'the project tree stays clean')
            r = self.run_hook(c, herdr, '/tmp/plain', 'herdr', '{"cwd": "/tmp/plain", "hook_event_name": "SessionStart"}')
            self.assertEqual((r.code, r.out, r.err), (0, '', ''), 'no omc/VERSION, nothing')
            self.assertFalse(c.exists('/tmp/plain/.cache'))


if __name__ == '__main__':
    unittest.main()
