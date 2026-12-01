"""Tests of the plugin files at v2's root and install/machinery.py's parts that need no CLI: the proxies are the skills
of omc/, the three manifests agree, the section's source says what the global layer must. Run from the repository root
through `just test`; the install itself is tested in test_install.py."""
import hashlib
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import machinery  # noqa: E402


def read(rel):
    with open(os.path.join(REPO, rel), encoding='utf-8') as f:
        return f.read()


class Proxies(unittest.TestCase):

    def test_skills_folder_is_exactly_the_generated_proxies(self):
        want = machinery.proxies(REPO)
        have = {}
        for dirpath, _, files in os.walk(os.path.join(REPO, 'skills')):
            for f in files:
                rel = os.path.relpath(os.path.join(dirpath, f), REPO)
                have[rel] = read(rel)
        self.assertEqual(sorted(have), sorted(want), 'run `just plugin-skills` and raise the plugin version')
        for rel in want:
            self.assertEqual(have[rel], want[rel], f'{rel} is stale: run `just plugin-skills`, raise the plugin version')

    def test_the_skill_set_is_the_pipeline_the_gates_and_every_skill(self):
        names = set(machinery.skill_kinds(REPO))
        self.assertTrue({'brainstorm', 'design', 'implement', 'audit', 'check', 'build', 'verify', 'investigate',
                         'oh-my-clanker'} <= names)
        self.assertNotIn('primer', names)  # a subagent prompt, not a skill
        self.assertEqual(names, set(os.listdir(os.path.join(REPO, 'skills'))))

    def test_a_proxy_names_the_projects_copy_and_forwards_the_input(self):
        text = read('skills/verify/SKILL.md')
        self.assertTrue(text.startswith('---\nname: verify\ndescription: '))
        self.assertIn('`omc/terminals/verify/SKILL.md`', text)
        self.assertIn('omc/VERSION', text)
        self.assertIn('\n$ARGUMENTS\n', text)
        # a narrow input never narrows the read: the agent follows the whole skill
        # in whichever harness serves the plugin (Claude Code and Codex): its file-reading tool, the shell only where none
        self.assertIn("1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude "
                      "Code), the whole file, in consecutive parts if your tool truncates, never a search of it, "
                      "whatever the input asks; a shell command only where no such tool exists.", ' '.join(text.split()))

    def test_a_proxy_repeats_the_disable_flag_of_its_skill(self):
        self.assertIn('\ndisable-model-invocation: true\n', read('skills/brainstorm/SKILL.md'))
        self.assertNotIn('disable-model-invocation', read('skills/audit/SKILL.md'))

    def test_the_skills_tree_holds_files_only(self):
        for dirpath, dirs, files in os.walk(os.path.join(REPO, 'skills')):
            for name in dirs + files:
                self.assertFalse(os.path.islink(os.path.join(dirpath, name)), name)  # Codex refuses symlinks

    def test_write_proxies_fixes_a_stale_tree_and_is_then_a_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            for rel in ('omc/pipeline/design/SKILL.md', 'omc/skills/explain/SKILL.md'):
                os.makedirs(os.path.join(tmp, os.path.dirname(rel)))
                with open(os.path.join(tmp, rel), 'w', encoding='utf-8') as f:
                    f.write('---\nname: ' + rel.split('/')[2] + '\ndescription: "d"\n---\nbody\n')
            os.makedirs(os.path.join(tmp, 'skills', 'gone'))
            with open(os.path.join(tmp, 'skills', 'gone', 'SKILL.md'), 'w', encoding='utf-8') as f:
                f.write('stale\n')
            self.assertEqual(sorted(machinery.write_proxies(tmp)),
                             ['skills/design/SKILL.md', 'skills/explain/SKILL.md', 'skills/gone/SKILL.md'])
            self.assertEqual(sorted(os.listdir(os.path.join(tmp, 'skills'))), ['design', 'explain'])
            self.assertEqual(machinery.write_proxies(tmp), [])

    def test_a_skill_without_frontmatter_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, 'omc', 'skills', 'x'))
            with open(os.path.join(tmp, 'omc', 'skills', 'x', 'SKILL.md'), 'w', encoding='utf-8') as f:
                f.write('no frontmatter\n')
            with self.assertRaises(machinery.Failed):
                machinery.proxies(tmp)


def plugin_content_hash():
    """sha256 over the path and bytes of every file of skills/ and hooks/, in path order: what an installed plugin serves."""
    digest = hashlib.sha256()
    for top in ('skills', 'hooks'):
        for dirpath, dirs, files in os.walk(os.path.join(REPO, top)):
            dirs.sort()
            for f in sorted(files):
                path = os.path.join(dirpath, f)
                digest.update(os.path.relpath(path, REPO).encode() + b'\0')
                with open(path, 'rb') as fh:
                    digest.update(fh.read() + b'\0')
    return digest.hexdigest()


# The plugin version and the content hash of skills/ and hooks/ that go with it. An installed plugin is refreshed only
# when the version changes (the installer says `current`), so a change of either folder needs a new version: raise the
# three manifests, then put the new version and the hash this test prints here.
PINNED_PLUGIN = ('2.0.4', '3346f81af617b3bf27f70796fb6fb23e76d896cda4a7f402ce41b9c34c3a58e1')


class Manifests(unittest.TestCase):

    def test_a_change_of_skills_or_hooks_comes_with_a_version_bump(self):
        self.assertEqual((machinery.plugin_version(REPO), plugin_content_hash()), PINNED_PLUGIN,
                         'skills/ or hooks/ changed: raise the plugin version in the three manifests and set '
                         'PINNED_PLUGIN to the new (version, hash) printed here')

    def test_the_three_manifests_agree_on_name_and_version(self):
        version = machinery.plugin_version(REPO)
        self.assertRegex(version, r'^\d+\.\d+\.\d+$')
        market = json.loads(read('.claude-plugin/marketplace.json'))
        self.assertEqual(market['name'], machinery.MARKETPLACE)
        self.assertEqual([p['name'] for p in market['plugins']], [machinery.PLUGIN])
        self.assertEqual(market['plugins'][0]['source'], './')
        self.assertEqual(json.loads(read('.claude-plugin/plugin.json'))['name'], machinery.PLUGIN)
        codex = json.loads(read('.codex-plugin/plugin.json'))
        self.assertEqual((codex['name'], codex['skills']), (machinery.PLUGIN, './skills/'))

    def test_the_hooks_run_only_in_an_omc_project(self):
        entries = json.loads(read('hooks/hooks.json'))['hooks']['SessionStart']
        self.assertEqual(entries[0]['matcher'], 'compact')
        for entry in entries:
            for hook in entry['hooks']:
                self.assertIn('$CLAUDE_PROJECT_DIR/omc/VERSION', hook['command'])
        self.assertIn('just omc enter --resume', entries[0]['hooks'][0]['command'])
        self.assertIn('omc/tools/herdr.py', entries[1]['hooks'][0]['command'])


class Section(unittest.TestCase):

    def test_the_section_source_tells_agents_to_use_omc_agents_md_and_skip_the_root_files(self):
        text = read('instructions/global.md')
        self.assertIn('omc/VERSION', text)
        self.assertIn('`omc/AGENTS.md`', text)
        self.assertIn('root\n`AGENTS.md` and `CLAUDE.md` are disregarded', text)
        self.assertIn('read it first, before you\nanswer or act on the first message, a one-line answer included', text)
        self.assertIn('omc2:<name>', text)
        self.assertNotIn('.claude/skills', text)
        self.assertNotIn(machinery.BEGIN.decode()[:12], text)
        self.assertNotIn('omc2:end', text)

    def test_ensure_section_creates_updates_and_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, 'sub', 'AGENTS.md')
            self.assertEqual(machinery.ensure_section(target), 'created')
            self.assertEqual(machinery.ensure_section(target), 'current')
            with open(target, 'ab') as f:
                f.write(b'\ntail\n')
            self.assertEqual(machinery.ensure_section(target), 'current')
            with open(target, 'rb') as f:
                self.assertTrue(f.read().endswith(b'\ntail\n'))

    def test_a_file_without_a_trailing_newline_gets_a_separator(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, 'CLAUDE.md')
            with open(target, 'wb') as f:
                f.write(b'mine')
            machinery.ensure_section(target)
            with open(target, 'rb') as f:
                self.assertTrue(f.read().startswith(b'mine\n\n' + machinery.BEGIN))

    def test_the_config_folders_follow_the_environment(self):
        env = {'CLAUDE_CONFIG_DIR': '/c', 'CODEX_HOME': '/x'}
        self.assertEqual(machinery.instructions_file('claude', env), '/c/CLAUDE.md')
        self.assertEqual(machinery.instructions_file('codex', env), '/x/AGENTS.md')
        home = os.path.expanduser('~')
        self.assertEqual(machinery.instructions_file('claude', {}), f'{home}/.claude/CLAUDE.md')
        self.assertEqual(machinery.instructions_file('codex', {}), f'{home}/.codex/AGENTS.md')


if __name__ == '__main__':
    unittest.main()
