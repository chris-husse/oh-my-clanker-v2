"""Tests of install/install.py, `just install <project-folder>`. Run from the repository root through `just test`.
Each case builds a temporary v2 (a git repository holding a small omc/ with the real omc/omc.just, and a copy of
install/install.py and machinery.py with the plugin manifests and instructions/global.md, so the script's v2 is that
repository) and a temporary project repository, with the caller's GIT_
variables removed and a private GIT_CONFIG_GLOBAL; the script runs with `--no-launch`, and with the `claude` and
`codex` of install/fakecli.py first on PATH and private CLAUDE_CONFIG_DIR and CODEX_HOME, so no test touches the
machine's own. Two cases read the real v2."""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machinery  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCRIPT = os.path.join(HERE, 'install.py')
FAKE = os.path.join(HERE, 'fakecli.py')

with open(os.path.join(REPO, 'omc', 'omc.just'), encoding='utf-8') as f:
    OMC_JUST = f.read()

# The omc/ of the temporary v2's first commit; omc/tools/tool.py is executable
V2_FILES = {
    'omc/omc.just': OMC_JUST,
    'omc/config.yaml': 'base: main\nbranch_prefix: feature/\n',
    'omc/pipeline/brainstorm/SKILL.md': 'brainstorm\n',
    'omc/pipeline/design/SKILL.md': 'design\n',
    'omc/pipeline/implement/SKILL.md': 'implement\n',
    'omc/pipeline/audit/SKILL.md': 'audit\n',
    'omc/terminals/check/SKILL.md': 'check\n',
    'omc/terminals/build/SKILL.md': 'build\n',
    'omc/terminals/verify/SKILL.md': 'verify\n',
    'omc/terminals/impact/SKILL.md': 'impact\n',
    'omc/skills/explain/SKILL.md': 'explain\n',
    'omc/tools/tool.py': '#!/usr/bin/env python3\nprint("tool")\n',
    'omc/tools/notes.txt': 'one\ntwo\nthree\nfour\nfive\n',
    'omc/tools/a.txt': 'a\n',
    'omc/tools/b.txt': 'b\n',
    'omc/tools/c.txt': 'c\n',
    'omc/tools/d.txt': 'd\n',
}
# What the machinery reads from v2 beside omc/: the section's source and the plugin manifests
MACHINERY_FILES = ['instructions/global.md', '.claude-plugin/marketplace.json', '.claude-plugin/plugin.json',
                   '.codex-plugin/plugin.json', 'install/machinery.py']



class Case(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = os.path.realpath(self.tmp.name)
        gitconfig = os.path.join(root, 'gitconfig')
        with open(gitconfig, 'w', encoding='utf-8') as f:
            f.write('[user]\n\temail = t@t\n\tname = t\n[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=gitconfig, GIT_CONFIG_NOSYSTEM='1', XDG_CONFIG_HOME=os.path.join(root, 'xdg'))
        self.v2 = os.path.join(root, 'v2')
        self.project = os.path.join(root, 'project')
        self.fake_bin = os.path.join(root, 'bin')
        self.claude_home = os.path.join(root, 'claude-home')
        self.codex_home = os.path.join(root, 'codex-home')
        self.state = os.path.join(root, 'fake-cli-state.json')
        os.makedirs(self.fake_bin)
        os.makedirs(self.claude_home)
        os.makedirs(self.codex_home)
        for tool in ('claude', 'codex'):
            with open(os.path.join(self.fake_bin, tool), 'w', encoding='utf-8') as f:
                f.write(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(FAKE)} {tool} "$@"\n')
            os.chmod(os.path.join(self.fake_bin, tool), 0o755)
        self.env.update(PATH=self.fake_bin + os.pathsep + self.env['PATH'], CLAUDE_CONFIG_DIR=self.claude_home,
                        CODEX_HOME=self.codex_home, FAKE_CLI_STATE=self.state)
        self.env.pop('FAKE_CLI_FAIL', None)
        self.git(self.v2, 'init', '-q', self.v2, cwd=root)
        with open(SCRIPT, encoding='utf-8') as f:
            self.write(self.v2, 'install/install.py', f.read())
        for rel in MACHINERY_FILES:
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                self.write(self.v2, rel, f.read())
        for path, text in V2_FILES.items():
            self.write(self.v2, path, text)
        os.chmod(os.path.join(self.v2, 'omc/tools/tool.py'), 0o755)
        self.sha1 = self.commit(self.v2, 'v2 one')
        self.git(self.project, 'init', '-q', self.project, cwd=root)
        self.write(self.project, 'README', 'project\n')
        self.commit(self.project, 'start')

    # --- helpers

    def git(self, repo, *args, cwd=None):
        r = subprocess.run(('git', *args), cwd=cwd or repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, f'git {" ".join(args)}: {r.stderr}')
        return r.stdout

    def write(self, repo, path, text):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8') as f:
            f.write(text)

    def read(self, path, repo=None):
        with open(os.path.join(repo or self.project, path), encoding='utf-8') as f:
            return f.read()

    def commit(self, repo, message):
        self.git(repo, 'add', '-A')
        self.git(repo, 'commit', '-q', '--allow-empty', '-m', message)
        return self.git(repo, 'rev-parse', 'HEAD').strip()

    def install(self, project=None, script=None):
        return subprocess.run((sys.executable, '-I', script or os.path.join(self.v2, 'install', 'install.py'),
                               project or self.project, '--no-launch'),
                              env=self.env, capture_output=True, text=True)

    def installed(self):
        """A fresh install, asserted to succeed, committed in the project."""
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.commit(self.project, 'omc installed')
        return r

    def v2_commit(self, files=None, delete=()):
        for path, text in (files or {}).items():
            self.write(self.v2, path, text)
        for path in delete:
            os.remove(os.path.join(self.v2, path))
        return self.commit(self.v2, 'v2 two')

    def calls(self):
        """The fake CLIs' log: every call made, in order."""
        with open(self.state, encoding='utf-8') as f:
            return json.load(f)['log']

    def core(self, text):
        """[text]'s lines without the machinery's (SECTION, PLUGIN, SKIPPED)."""
        return [l for l in text.splitlines() if not l.startswith(('SECTION ', 'PLUGIN ', 'SKIPPED '))]

    def status(self):
        return self.git(self.project, 'status', '--porcelain', '--untracked-files=all')

    def assertRefused(self, r, *words):
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('error:', r.stderr)
        for w in words:
            self.assertIn(w, r.stderr)


class Refusals(Case):

    def test_refuse_non_repo(self):
        plain = os.path.join(os.path.dirname(self.project), 'plain')
        os.makedirs(plain)
        r = self.install(project=plain)
        self.assertRefused(r, 'not a git work tree')
        self.assertEqual(os.listdir(plain), [])

    def test_refuse_subdirectory_of_a_repo(self):
        os.makedirs(os.path.join(self.project, 'sub'))
        r = self.install(project=os.path.join(self.project, 'sub'))
        self.assertRefused(r, 'top')
        self.assertEqual(os.listdir(os.path.join(self.project, 'sub')), [])

    def test_refuse_dirty(self):
        self.write(self.project, 'stray.txt', 'x\n')
        r = self.install()
        self.assertRefused(r, 'dirty')
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc')))
        self.assertFalse(os.path.exists(os.path.join(self.project, 'justfile')))

    def test_recipe_clash_refused(self):
        self.write(self.project, 'justfile', '# own\ndesign:\n    echo mine\n')
        self.commit(self.project, 'own design recipe')
        r = self.install()
        self.assertRefused(r, "'design'")
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc')))
        self.assertEqual(self.status(), '')

    def test_recipe_clash_in_an_imported_file_refused(self):
        self.write(self.project, 'justfile', "import? 'more.just'\n")
        self.write(self.project, 'more.just', '@omc *ARGS:\n    echo mine\n')
        self.commit(self.project, 'own omc recipe')
        r = self.install()
        self.assertRefused(r, "'omc'")
        self.assertEqual(self.status(), '')

    def test_update_refuses_unknown_base(self):
        self.installed()
        self.write(self.project, 'omc/VERSION', 'f' * 40 + '\n')
        self.commit(self.project, 'odd version')
        self.v2_commit({'omc/tools/a.txt': 'A\n'})
        r = self.install()
        self.assertRefused(r, 'f' * 40)
        self.assertEqual(self.read('omc/tools/a.txt'), 'a\n')
        self.assertEqual(self.status(), '')

    def test_symlinks_on_a_write_path_refused(self):
        for link in ('omc', 'omc/tools', '.gitignore', '.cache'):
            with self.subTest(link=link):
                self.git(self.project, 'reset', '-q', '--hard', self.git(self.project, 'rev-list', '--max-parents=0',
                                                                         'HEAD').strip())
                self.git(self.project, 'clean', '-q', '-fdx')
                target = os.path.join(self.project, 'elsewhere')
                os.makedirs(target)
                self.write(self.project, 'elsewhere/keep', 'x\n')
                os.makedirs(os.path.dirname(os.path.join(self.project, link)), exist_ok=True)
                os.symlink('elsewhere' if '/' not in link else '../elsewhere', os.path.join(self.project, link))
                self.commit(self.project, f'{link} a link')
                r = self.install()
                self.assertRefused(r, link, 'symlink')
                self.assertEqual(os.listdir(target), ['keep'])
                self.assertFalse(os.path.exists(os.path.join(self.project, 'omc', 'VERSION')))
                self.assertEqual(self.status(), '')

    def test_a_tree_path_with_a_dot_dot_or_dot_git_component_refused(self):
        for bad in ('..', '.git', '.GIT'):
            with self.subTest(bad=bad):
                r = subprocess.run(('git', 'hash-object', '-w', '--stdin'), cwd=self.v2, env=self.env, input='x\n',
                                   capture_output=True, text=True)
                blob = r.stdout.strip()
                inner = self.mktree(f'100644 blob {blob}\tx\n')
                bad_tree = self.mktree(f'040000 tree {inner}\t{bad}\n100644 blob {blob}\tomc.just\n')
                root = self.mktree(f'040000 tree {bad_tree}\tomc\n')
                sha = self.git(self.v2, 'commit-tree', '-m', 'bad', root).strip()
                self.git(self.v2, 'update-ref', 'HEAD', sha)
                r = self.install()
                self.assertRefused(r, f'omc/{bad}/x')
                self.assertFalse(os.path.exists(os.path.join(self.project, 'omc')))
                self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.project), 'x')))

    def mktree(self, text):
        r = subprocess.run(('git', 'mktree'), cwd=self.v2, env=self.env, input=text, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_update_refuses_dirty(self):
        self.installed()
        self.write(self.project, 'omc/tools/a.txt', 'uncommitted\n')
        self.v2_commit({'omc/tools/b.txt': 'B\n'})
        r = self.install()
        self.assertRefused(r, 'dirty')
        self.assertEqual(self.read('omc/tools/b.txt'), 'b\n')


class Fresh(Case):

    def test_fresh_copies_seeds_and_writes_nothing_under_claude(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        for path, text in V2_FILES.items():
            self.assertEqual(self.read(path), text, path)
        self.assertFalse(os.path.exists(os.path.join(self.project, 'install')))
        self.assertEqual(self.read('omc/VERSION'), self.sha1 + '\n')
        self.assertTrue(os.access(os.path.join(self.project, 'omc/tools/tool.py'), os.X_OK))
        self.assertFalse(os.access(os.path.join(self.project, 'omc/tools/a.txt'), os.X_OK))
        self.assertFalse(os.path.lexists(os.path.join(self.project, '.claude')))
        self.assertFalse(os.path.lexists(os.path.join(self.project, 'AGENTS.md')))
        self.assertFalse(os.path.lexists(os.path.join(self.project, 'CLAUDE.md')))
        self.assertEqual(self.read('omc/AGENTS.md'), machinery.STARTER)

    def test_agents_md_is_seeded_once_and_then_the_projects(self):
        self.installed()
        self.write(self.project, 'omc/AGENTS.md', 'the project\'s own rules\n')
        self.commit(self.project, 'own rules')
        self.v2_commit({'omc/tools/a.txt': 'A\n'})
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('omc/AGENTS.md'), 'the project\'s own rules\n')

    def test_a_v2_commit_holding_omc_agents_md_does_not_ship_it(self):
        self.write(self.v2, 'omc/AGENTS.md', 'v2\'s own rules\n')
        self.commit(self.v2, 'v2 holds an AGENTS.md')
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('omc/AGENTS.md'), machinery.STARTER)

    def test_v2_installed_into_itself_stays_clean(self):
        with open(os.path.join(REPO, '.gitignore'), encoding='utf-8') as f:
            self.write(self.v2, '.gitignore', f.read())
        self.write(self.v2, 'justfile', "import 'omc/omc.just'\n")
        self.commit(self.v2, 'v2 ignores and imports')
        r = self.install(self.v2)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.v2, 'omc/AGENTS.md')))
        self.assertEqual(self.git(self.v2, 'status', '--porcelain', '--untracked-files=all'), '')

    def test_project_agents_md_and_claude_md_are_never_touched(self):
        self.write(self.project, 'AGENTS.md', 'root rules\n')
        self.write(self.project, 'CLAUDE.md', '@AGENTS.md\n')
        self.commit(self.project, 'root instructions')
        self.installed()
        self.assertEqual(self.read('AGENTS.md'), 'root rules\n')
        self.assertEqual(self.read('CLAUDE.md'), '@AGENTS.md\n')

    def test_fresh_creates_justfile_import(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('justfile'), "import 'omc/omc.just'\n")

    def test_fresh_appends_justfile_import_once(self):
        self.write(self.project, 'justfile', '# own\nhello:\n    echo hi')
        self.commit(self.project, 'justfile')
        self.installed()
        self.assertEqual(self.read('justfile'), "# own\nhello:\n    echo hi\nimport 'omc/omc.just'\n")
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.status(), '')

    @unittest.skipUnless(shutil.which('just'), 'just is not installed')
    def test_existing_check_recipe_untouched(self):
        own = ('# The fast gate\ncheck:\n    echo own check\n\nbuild:\n    echo own build\n\n'
               'verify:\n    echo own verify\n')
        self.write(self.project, 'justfile', own)
        self.commit(self.project, 'own gates')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.read('justfile').startswith(own))
        listed = subprocess.run(('just', '--list'), cwd=self.project, env=self.env, capture_output=True, text=True)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        names = {line.split()[0] for line in listed.stdout.splitlines()[1:] if line.strip()}
        self.assertTrue({'check', 'build', 'verify', 'omc', 'design', 'decisions'} <= names, listed.stdout)
        ran = subprocess.run(('just', 'check'), cwd=self.project, env=self.env, capture_output=True, text=True)
        self.assertIn('own check', ran.stdout)

    def test_second_install_same_head_is_noop(self):
        self.installed()
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.status(), '')

    def test_fresh_does_not_copy_bin_or_version_from_v2(self):
        # Neither is ever shipped; were either committed in v2 by mistake, the install still leaves them out
        self.write(self.v2, 'omc/bin/check', 'v2 check\n')
        self.write(self.v2, 'omc/VERSION', '0' * 40 + '\n')
        sha = self.commit(self.v2, 'mistakes')
        self.assertEqual(self.install().returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/bin')))
        self.assertEqual(self.read('omc/VERSION'), sha + '\n')

    def test_fresh_does_not_copy_hook_from_v2(self):
        # omc/hook/ is the project's own, like omc/bin/; were v2 to commit one, the install still leaves it out
        self.write(self.v2, 'omc/hook/investigation/investigation-context.prod.md', 'v2 prod\n')
        self.commit(self.v2, 'a hook by mistake')
        self.assertEqual(self.install().returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/hook')))

    def test_fresh_over_an_existing_omc_lists_what_it_replaced(self):
        self.write(self.project, 'omc/config.yaml', 'base: trunk\n')
        self.write(self.project, 'omc/tools/a.txt', 'a\n')  # the same as shipped: no line
        self.write(self.project, 'omc/tools/mine.txt', 'mine\n')  # the project's only: stays, no line
        self.commit(self.project, 'an omc/ of its own')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        printed = [line for line in r.stdout.splitlines() if line.startswith('REPLACED ')]
        self.assertEqual(printed, ['REPLACED omc/config.yaml'])
        self.assertEqual(self.read('omc/config.yaml'), V2_FILES['omc/config.yaml'])
        self.assertEqual(self.read('omc/tools/mine.txt'), 'mine\n')
        self.assertEqual(self.core(self.read('.cache/omc/install-report')),
                         ['mode: fresh', 'from: -', f'to: {self.sha1}', f'v2: {self.v2}', 'REPLACED omc/config.yaml'])

    def test_fresh_over_a_dangling_symlink_replaces_it(self):
        os.makedirs(os.path.join(self.project, 'omc'), exist_ok=True)
        os.symlink('/nonexistent', os.path.join(self.project, 'omc/config.yaml'))
        self.commit(self.project, 'a dangling link where omc ships a file')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('REPLACED omc/config.yaml', r.stdout.splitlines())
        self.assertFalse(os.path.islink(os.path.join(self.project, 'omc/config.yaml')))
        self.assertEqual(self.read('omc/config.yaml'), V2_FILES['omc/config.yaml'])

    def test_committed_content_not_the_working_tree(self):
        self.write(self.v2, 'omc/tools/a.txt', 'dirty in v2\n')
        self.write(self.v2, 'omc/tools/untracked.txt', 'untracked\n')
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('omc/tools/a.txt'), 'a\n')
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/tools/untracked.txt')))


class Ignore(Case):
    """omc's gate logs, pass records and venv live under the project's .cache/, which the project must ignore."""

    def test_fresh_adds_cache_to_gitignore(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('.gitignore'), '.cache/\n')

    def test_existing_cache_line_not_duplicated(self):
        self.write(self.project, '.gitignore', 'build/\n.cache/\n')
        self.commit(self.project, 'ignores')
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('.gitignore'), 'build/\n.cache/\n')

    def test_existing_rooted_pattern_respected(self):
        self.write(self.project, '.gitignore', '/.cache')
        self.commit(self.project, 'ignores')
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('.gitignore'), '/.cache')

    def test_appends_after_a_missing_trailing_newline(self):
        self.write(self.project, '.gitignore', 'build/')
        self.commit(self.project, 'ignores')
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('.gitignore'), 'build/\n.cache/\n')

    def test_update_adds_it_too(self):
        self.installed()
        self.write(self.project, '.gitignore', 'build/\n')
        self.commit(self.project, 'dropped .cache/')
        self.v2_commit({'omc/tools/a.txt': 'A\n'})
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read('.gitignore'), 'build/\n.cache/\n')

    def test_fresh_writes_the_report(self):
        head = self.git(self.v2, 'rev-parse', 'HEAD').strip()
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.core(self.read('.cache/omc/install-report')),
                         ['mode: fresh', 'from: -', f'to: {head}', f'v2: {self.v2}'])
        self.assertEqual(self.status().count('install-report'), 0, self.status())

    def test_a_gate_log_leaves_the_tree_clean(self):
        self.installed()
        self.write(self.project, '.cache/omc/gates/check.log', 'passed\n')
        self.assertEqual(self.status(), '')


class Update(Case):

    def test_update_clean_merge(self):
        self.installed()
        self.write(self.project, 'omc/tools/notes.txt', 'ONE\ntwo\nthree\nfour\nfive\n')
        self.write(self.project, 'omc/config.yaml', 'base: trunk\nbranch_prefix: feature/\n')
        self.commit(self.project, 'project edits')
        sha2 = self.v2_commit({'omc/tools/notes.txt': 'one\ntwo\nthree\nfour\nFIVE\n',
                               'omc/config.yaml': 'base: main\nbranch_prefix: feature/\nnew_key: 1\n',
                               'omc/tools/new.txt': 'new\n',
                               'omc/skills/answer-doubt/SKILL.md': 'answer\n'},
                              delete=['omc/tools/a.txt', 'omc/skills/explain/SKILL.md'])
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('CONFLICT', r.stdout)
        self.assertEqual(self.read('omc/tools/notes.txt'), 'ONE\ntwo\nthree\nfour\nFIVE\n')
        self.assertEqual(self.read('omc/config.yaml'), 'base: trunk\nbranch_prefix: feature/\nnew_key: 1\n')
        self.assertEqual(self.read('omc/tools/new.txt'), 'new\n')
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/tools/a.txt')))
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/skills/explain')))
        self.assertEqual(self.read('omc/VERSION'), sha2 + '\n')
        self.assertEqual(self.read('justfile'), "import 'omc/omc.just'\n")

    def test_update_conflict_markers(self):
        self.installed()
        self.write(self.project, 'omc/tools/notes.txt', 'one\ntwo\nPROJECT\nfour\nfive\n')
        self.commit(self.project, 'project edit')
        sha2 = self.v2_commit({'omc/tools/notes.txt': 'one\ntwo\nOMC\nfour\nfive\n',
                               'omc/tools/b.txt': 'B\n'})
        r = self.install()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('CONFLICT omc/tools/notes.txt', r.stdout.splitlines())
        text = self.read('omc/tools/notes.txt')
        self.assertIn('<<<<<<< project\nPROJECT\n', text)
        self.assertIn(f'||||||| omc {self.sha1[:7]}\nthree\n', text)
        self.assertIn(f'=======\nOMC\n>>>>>>> omc {sha2[:7]}\n', text)
        self.assertEqual(self.read('omc/tools/b.txt'), 'B\n')
        self.assertEqual(self.read('omc/VERSION'), sha2 + '\n')

    def test_update_deleted_vs_changed(self):
        self.installed()
        os.remove(os.path.join(self.project, 'omc/tools/a.txt'))  # deleted here, changed in omc
        self.write(self.project, 'omc/tools/b.txt', 'project b\n')  # changed here, deleted in omc
        os.remove(os.path.join(self.project, 'omc/tools/c.txt'))  # deleted here, unchanged in omc
        self.commit(self.project, 'project deletes and edits')
        self.v2_commit({'omc/tools/a.txt': 'A\n'}, delete=['omc/tools/b.txt'])
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        self.assertIn('KEPT omc/tools/a.txt (deleted here, changed in omc)', lines)
        self.assertIn('KEPT omc/tools/b.txt (changed here, deleted in omc)', lines)
        self.assertFalse(any('c.txt' in line for line in lines), r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/tools/a.txt')))
        self.assertEqual(self.read('omc/tools/b.txt'), 'project b\n')
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/tools/c.txt')))

    def test_update_report_holds_the_conflict_and_kept_lines_as_printed(self):
        self.installed()
        self.write(self.project, 'omc/tools/notes.txt', 'one\ntwo\nPROJECT\nfour\nfive\n')
        os.remove(os.path.join(self.project, 'omc/tools/a.txt'))
        self.commit(self.project, 'project edits')
        sha2 = self.v2_commit({'omc/tools/notes.txt': 'one\ntwo\nOMC\nfour\nfive\n', 'omc/tools/a.txt': 'A\n'})
        r = self.install()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        printed = [line for line in r.stdout.splitlines() if line.startswith(('CONFLICT ', 'KEPT '))]
        self.assertEqual(sorted(printed), ['CONFLICT omc/tools/notes.txt',
                                           'KEPT omc/tools/a.txt (deleted here, changed in omc)'])
        self.assertEqual(self.core(self.read('.cache/omc/install-report')),
                         ['mode: update', f'from: {self.sha1}', f'to: {sha2}', f'v2: {self.v2}', *printed])

    def test_update_leaves_bin(self):
        self.installed()
        self.write(self.project, 'omc/bin/check', 'project check\n')
        self.commit(self.project, 'own bin')
        self.v2_commit({'omc/bin/check': 'v2 check\n', 'omc/bin/other': 'v2 other\n', 'omc/tools/a.txt': 'A\n'})
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read('omc/bin/check'), 'project check\n')
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/bin/other')))
        self.assertEqual(self.read('omc/tools/a.txt'), 'A\n')

    def test_update_leaves_hook(self):
        self.installed()
        hook = 'omc/hook/investigation/investigation-context.prod.md'
        self.write(self.project, hook, 'project prod\n')
        self.commit(self.project, 'own hook')
        self.v2_commit({hook: 'v2 prod\n', 'omc/tools/a.txt': 'A\n'})
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read(hook), 'project prod\n')
        self.assertNotIn('omc/hook', r.stdout)
        self.assertEqual(self.read('omc/tools/a.txt'), 'A\n')

    def test_update_keeps_project_additions_and_takes_new_exec_bit(self):
        self.installed()
        self.write(self.project, 'omc/tools/mine.txt', 'mine\n')
        self.commit(self.project, 'own file')
        os.chmod(os.path.join(self.v2, 'omc/tools/d.txt'), 0o755)
        self.v2_commit()
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.read('omc/tools/mine.txt'), 'mine\n')
        self.assertTrue(os.access(os.path.join(self.project, 'omc/tools/d.txt'), os.X_OK))


class EarlierClaudeFiles(Case):
    """A project an earlier install (before the omc2 plugin) gave `.claude/skills/<name>` links and SessionStart hooks
    in `.claude/settings.json`: the install removes what that install wrote, listed REMOVED, and leaves the rest."""

    COMPACT = 'cd "$CLAUDE_PROJECT_DIR" && just omc enter --resume'
    HERDR = ('[ "${TERM_PROGRAM-}" = herdr ] && python3 -I -X pycache_prefix="$CLAUDE_PROJECT_DIR/.cache/pycache" '
             '"$CLAUDE_PROJECT_DIR/omc/tools/herdr.py" >/dev/null 2>&1 || true')
    OLD_HERDR = ('[ "${TERM_PROGRAM-}" = herdr ] && python3 -I "$CLAUDE_PROJECT_DIR/omc/tools/herdr.py" '
                 '>/dev/null 2>&1 || true')
    LINKS = {'brainstorm': '../../omc/pipeline/brainstorm', 'check': '../../omc/terminals/check',
             'explain': '../../omc/skills/explain'}

    def earlier(self, settings, links=None):
        """The project as an earlier install left it: omc installed, [links] and [settings] under .claude, committed."""
        self.installed()
        skills = os.path.join(self.project, '.claude', 'skills')
        os.makedirs(skills, exist_ok=True)
        for name, target in (self.LINKS if links is None else links).items():
            os.symlink(target, os.path.join(skills, name))
        if settings is not None:
            self.write(self.project, '.claude/settings.json', json.dumps(settings, indent=2))
        self.commit(self.project, 'earlier install')

    def omc_hooks(self, herdr=None):
        return [{'matcher': 'compact', 'hooks': [{'type': 'command', 'command': self.COMPACT}]},
                {'hooks': [{'type': 'command', 'command': herdr or self.HERDR, 'timeout': 5}]}]

    def test_omcs_links_and_hooks_are_removed_and_the_projects_own_stay(self):
        own_hook = {'type': 'command', 'command': 'echo mine'}
        settings = {'permissions': {'allow': ['Bash(ls)']},
                    'hooks': {'SessionStart': self.omc_hooks() + [{'matcher': 'startup', 'hooks': [own_hook]}],
                              'Stop': [{'hooks': [{'type': 'command', 'command': 'echo stop'}]}]}}
        self.earlier(settings)
        skills = os.path.join(self.project, '.claude', 'skills')
        os.symlink('../../elsewhere/brainstorm-mine', os.path.join(skills, 'mine'))
        os.symlink('../../omc/skills/other-place', os.path.join(skills, 'explain2'))
        self.write(self.project, '.claude/skills/own/SKILL.md', 'own\n')
        self.commit(self.project, 'own skills')
        self.v2_commit({'omc/tools/new.txt': 'new\n'})
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        removed = [l for l in r.stdout.splitlines() if l.startswith('REMOVED ')]
        self.assertEqual(removed, [
            'REMOVED .claude/skills/brainstorm (the omc2 plugin serves it)',
            'REMOVED .claude/skills/check (the omc2 plugin serves it)',
            'REMOVED .claude/skills/explain (the omc2 plugin serves it)',
            f'REMOVED .claude/settings.json SessionStart hook: {self.COMPACT}',
            f'REMOVED .claude/settings.json SessionStart hook: {self.HERDR}',
        ])
        self.assertEqual(sorted(os.listdir(skills)), ['explain2', 'mine', 'own'])
        self.assertEqual(json.loads(self.read('.claude/settings.json')), {
            'permissions': {'allow': ['Bash(ls)']},
            'hooks': {'SessionStart': [{'matcher': 'startup', 'hooks': [own_hook]}],
                      'Stop': [{'hooks': [{'type': 'command', 'command': 'echo stop'}]}]}})
        report = self.read('.cache/omc/install-report').splitlines()
        for line in removed:
            self.assertIn(line, report)
        self.commit(self.project, 'updated')
        again = self.install()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotIn('REMOVED', again.stdout)
        self.assertEqual(self.status(), '')

    def test_a_claude_folder_holding_only_omcs_files_is_removed_whole(self):
        self.earlier({'hooks': {'SessionStart': self.omc_hooks(herdr=self.OLD_HERDR)}})
        r = self.install()  # same head: the clean-up runs all the same
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f'REMOVED .claude/settings.json SessionStart hook: {self.OLD_HERDR}', r.stdout.splitlines())
        self.assertFalse(os.path.lexists(os.path.join(self.project, '.claude')))

    def test_a_hook_sharing_an_entry_with_the_projects_keeps_the_entry(self):
        entry = {'matcher': 'compact', 'hooks': [{'type': 'command', 'command': self.COMPACT},
                                                  {'type': 'command', 'command': 'echo mine'}]}
        self.earlier({'hooks': {'SessionStart': [entry]}}, links={})
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(self.read('.claude/settings.json')), {'hooks': {'SessionStart': [
            {'matcher': 'compact', 'hooks': [{'type': 'command', 'command': 'echo mine'}]}]}})
        self.assertFalse(os.path.lexists(os.path.join(self.project, '.claude', 'skills')))

    def test_a_settings_file_that_is_no_json_object_is_left(self):
        self.earlier(None)
        self.write(self.project, '.claude/settings.json', '{not json')
        self.commit(self.project, 'broken settings')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read('.claude/settings.json'), '{not json')
        self.assertFalse(os.path.lexists(os.path.join(self.project, '.claude', 'skills')))

    def test_a_symlinked_claude_folder_is_left_alone(self):
        self.installed()
        outside = os.path.join(os.path.dirname(self.project), 'outside')
        os.makedirs(os.path.join(outside, 'skills'))
        os.symlink('../../omc/skills/explain', os.path.join(outside, 'skills', 'explain'))
        os.symlink(outside, os.path.join(self.project, '.claude'))
        self.commit(self.project, 'linked claude')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.islink(os.path.join(outside, 'skills', 'explain')))
        self.assertNotIn('REMOVED', r.stdout)


class Machinery(Case):
    """The omc2 section of the global instructions and the omc2 plugin, whatever the project: written by every install."""

    def section(self, harness):
        name = 'CLAUDE.md' if harness == 'claude' else 'AGENTS.md'
        with open(os.path.join(self.claude_home if harness == 'claude' else self.codex_home, name), 'rb') as f:
            return f.read()

    def global_md(self):
        with open(os.path.join(self.v2, 'instructions', 'global.md'), 'rb') as f:
            return f.read()

    def test_fresh_writes_the_section_for_both_harnesses_and_registers_the_plugin(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for harness in ('claude', 'codex'):
            text = self.section(harness)
            self.assertTrue(text.startswith(machinery.BEGIN + b'\n'), harness)
            self.assertTrue(text.endswith(self.global_md() + machinery.END + b'\n'), harness)
        lines = [l for l in r.stdout.splitlines() if l.startswith(('SECTION ', 'PLUGIN '))]
        self.assertEqual([' '.join(l.split()[:3]) for l in lines],
                         ['SECTION claude created', 'PLUGIN claude installed', 'SECTION codex created',
                          'PLUGIN codex installed'])
        self.assertEqual(self.read('.cache/omc/install-report').splitlines()[-4:], lines)
        self.assertEqual(self.calls()[-1], 'codex plugin list --json')
        self.assertIn(f'claude plugin marketplace add {self.v2}', self.calls())
        self.assertIn('claude plugin install omc2@oh-my-clanker-v2 --scope user', self.calls())
        self.assertIn('codex plugin add omc2@oh-my-clanker-v2 --json', self.calls())

    def test_a_second_install_changes_nothing_and_says_current(self):
        self.installed()
        before = (self.section('claude'), self.section('codex'))
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.section('claude'), self.section('codex')), before)
        for line in ('SECTION claude current', 'PLUGIN claude current', 'SECTION codex current',
                     'PLUGIN codex current'):
            self.assertTrue(any(l.startswith(line) for l in r.stdout.splitlines()), line)
        self.assertEqual(self.calls().count('claude plugin install omc2@oh-my-clanker-v2 --scope user'), 1)
        self.assertEqual(self.status(), '')

    def test_the_owners_own_instructions_stay_byte_for_byte(self):
        mine = b'# mine\n\nkeep   me\n'
        after = b'\n## and after\n'
        with open(os.path.join(self.claude_home, 'CLAUDE.md'), 'wb') as f:
            f.write(mine)
        self.installed()
        text = self.section('claude')
        self.assertTrue(text.startswith(mine + b'\n' + machinery.BEGIN), text[:80])
        with open(os.path.join(self.claude_home, 'CLAUDE.md'), 'wb') as f:
            f.write(text + after)
        self.v2_commit({'instructions/global.md': 'a new section\n'})
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('SECTION claude updated', r.stdout)
        self.assertEqual(self.section('claude'), mine + b'\n' + machinery.BEGIN + b'\na new section\n' + machinery.END
                         + b'\n' + after)

    def test_a_plugin_version_bump_updates_the_plugin(self):
        self.installed()
        files = {}
        for rel in ('.claude-plugin/marketplace.json', '.claude-plugin/plugin.json', '.codex-plugin/plugin.json'):
            text = self.read(rel, repo=self.v2)
            version = re.search(r'"version": "([^"]+)"', text).group(1)
            files[rel] = text.replace(f'"version": "{version}"', f'"version": "{version}.1"')
            self.assertNotEqual(files[rel], text, rel)
        self.v2_commit(files)
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('PLUGIN claude updated omc2@oh-my-clanker-v2', r.stdout)
        self.assertIn('PLUGIN codex updated omc2@oh-my-clanker-v2', r.stdout)
        self.assertIn('claude plugin update omc2@oh-my-clanker-v2', self.calls())

    def test_a_marketplace_registered_from_elsewhere_is_replaced(self):
        elsewhere = os.path.join(os.path.dirname(self.v2), 'elsewhere')
        for rel in ('.claude-plugin/marketplace.json', '.claude-plugin/plugin.json'):
            self.write(elsewhere, rel, self.read(rel, repo=self.v2))
        subprocess.run((sys.executable, FAKE, 'claude', 'plugin', 'marketplace', 'add', elsewhere), env=self.env,
                       check=True, capture_output=True)
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('claude: replacing the oh-my-clanker-v2 marketplace registered from elsewhere', r.stdout)
        self.assertIn('claude plugin marketplace remove oh-my-clanker-v2 --scope user', self.calls())
        self.assertIn(f'claude plugin marketplace add {self.v2}', self.calls())

    def test_a_harness_that_is_not_on_the_machine_is_named_and_left_alone(self):
        tools = os.path.join(os.path.dirname(self.v2), 'tools')
        os.makedirs(tools)
        os.symlink(shutil.which('git'), os.path.join(tools, 'git'))
        os.rmdir(self.claude_home)
        os.rmdir(self.codex_home)
        self.env['PATH'] = tools
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f'SKIPPED claude (not on PATH, no {self.claude_home})', r.stdout)
        self.assertIn(f'SKIPPED codex (not on PATH, no {self.codex_home})', r.stdout)
        self.assertFalse(os.path.exists(self.claude_home))
        self.assertFalse(os.path.exists(self.codex_home))
        self.assertFalse(os.path.exists(self.state))

    def test_a_config_folder_without_its_cli_gets_the_section_but_no_plugin(self):
        tools = os.path.join(os.path.dirname(self.v2), 'tools')
        os.makedirs(tools)
        os.symlink(shutil.which('git'), os.path.join(tools, 'git'))
        self.env['PATH'] = tools
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('SKIPPED claude plugin (the claude CLI is not on PATH)', r.stdout)
        self.assertTrue(self.section('claude').startswith(machinery.BEGIN))
        self.assertTrue(self.section('codex').startswith(machinery.BEGIN))

    def test_a_failing_cli_ends_the_install_with_the_command_and_the_project_part_stays(self):
        self.env['FAKE_CLI_FAIL'] = 'marketplace add'
        r = self.install()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('error:', r.stderr)
        self.assertIn('`claude plugin marketplace add', r.stderr)
        self.assertIn('commit the install', r.stderr)
        self.assertIn('then run `just install` again', r.stderr)
        self.assertEqual(self.read('omc/VERSION'), self.sha1 + '\n')
        self.assertTrue(self.read('.cache/omc/install-report').splitlines()[-1].startswith('FAILED '))
        self.assertFalse(any(c.startswith('codex') for c in self.calls()), self.calls())
        self.env.pop('FAKE_CLI_FAIL')
        self.git(self.project, 'add', '-A')
        self.git(self.project, 'commit', '-q', '-m', 'omc')
        self.assertEqual(self.install().returncode, 0)

    def test_a_symlinked_instructions_file_is_refused(self):
        real = os.path.join(os.path.dirname(self.v2), 'real-claude.md')
        with open(real, 'w', encoding='utf-8') as f:
            f.write('mine\n')
        os.symlink(real, os.path.join(self.claude_home, 'CLAUDE.md'))
        r = self.install()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('is a symlink', r.stderr)
        with open(real, encoding='utf-8') as f:
            self.assertEqual(f.read(), 'mine\n')

    def test_malformed_markers_are_refused_and_nothing_is_rewritten(self):
        broken = b'x\n' + machinery.BEGIN + b'\nno end\n'
        with open(os.path.join(self.codex_home, 'AGENTS.md'), 'wb') as f:
            f.write(broken)
        r = self.install()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('malformed omc2 section markers', r.stderr)
        self.assertEqual(self.section('codex'), broken)

    def test_a_refused_install_touches_no_machinery(self):
        self.write(self.project, 'stray.txt', 'x\n')
        r = self.install()
        self.assertRefused(r, 'dirty')
        self.assertFalse(os.path.exists(self.state))
        self.assertEqual(os.listdir(self.claude_home), [])
        self.assertEqual(os.listdir(self.codex_home), [])

    def test_the_project_never_gets_a_claude_folder_or_a_pipeline_section(self):
        self.write(self.project, 'AGENTS.md', '# root\n')
        self.commit(self.project, 'root')
        self.installed()
        self.assertFalse(os.path.lexists(os.path.join(self.project, '.claude')))
        self.assertEqual(self.read('AGENTS.md'), '# root\n')


class RealV2(Case):

    def test_version_never_shipped(self):
        listed = self.git(REPO, 'ls-files', 'omc').splitlines()
        self.assertNotIn('omc/VERSION', listed)
        # v2 tracks its own gates in omc/bin/ (AGENTS.md); the install of the real v2 never ships them
        self.assertTrue([p for p in listed if p.startswith('omc/bin/')])
        r = self.install(script=SCRIPT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.project, 'omc/bin')))

    def test_fresh_from_real_v2(self):
        r = self.install(script=SCRIPT)
        self.assertEqual(r.returncode, 0, r.stderr)
        head = self.git(REPO, 'rev-parse', 'HEAD').strip()
        self.assertEqual(self.read('omc/VERSION'), head + '\n')
        self.assertFalse(os.path.lexists(os.path.join(self.project, '.claude')))
        self.assertEqual(self.read('omc/AGENTS.md'), machinery.STARTER)

    def working_v2(self):
        """A temporary v2 whose one commit holds the real v2's working-tree copy of its tracked omc/, install.py and
        justfile: the install of what this tree would commit."""
        real = os.path.join(os.path.dirname(self.project), 'real-v2')
        self.git(real, 'init', '-q', real, cwd=os.path.dirname(real))
        for rel in self.git(REPO, 'ls-files', '--cached', '--others', '--exclude-standard', 'omc',
                            'install', 'instructions', '.claude-plugin', '.codex-plugin', 'hooks', 'skills',
                            'justfile').splitlines():
            if os.path.isfile(os.path.join(REPO, rel)):
                os.makedirs(os.path.dirname(os.path.join(real, rel)), exist_ok=True)
                shutil.copy2(os.path.join(REPO, rel), os.path.join(real, rel))
        self.commit(real, 'the working tree')
        return real

    def test_the_plugins_herdr_hook_and_a_tool_run_leave_the_tree_clean(self):
        real = self.working_v2()
        r = self.install(script=os.path.join(real, 'install', 'install.py'))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.commit(self.project, 'omc installed')
        with open(os.path.join(REPO, 'hooks', 'hooks.json'), encoding='utf-8') as f:
            entries = json.load(f)['hooks']['SessionStart']
        hooks = [h['command'] for e in entries for h in e['hooks'] if 'herdr' in h['command']]
        self.assertEqual(len(hooks), 1, hooks)
        env = dict(self.env, TERM_PROGRAM='herdr', CLAUDE_PROJECT_DIR=self.project)
        ran = subprocess.run(('bash', '-c', hooks[0]), cwd=self.project, env=env, capture_output=True, text=True,
                             input=json.dumps({'cwd': self.project}))
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(self.status(), '')
        # a tool run by hand, with no pycache prefix, writes omc/tools/__pycache__/, which omc/.gitignore ignores
        tool = 'import sys; sys.path.insert(0, "omc/tools"); import toolctx'
        ran = subprocess.run((sys.executable, '-I', '-c', tool),
                             cwd=self.project, env=self.env, capture_output=True, text=True)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.project, 'omc', 'tools', '__pycache__')))
        self.assertEqual(self.status(), '')

    def odd_project(self):
        """A project whose path holds a space, a double quote and a `$`, installed through v2's own `just install`
        (its justfile's quoting under test too) from a temporary v2 that commits the working tree's tracked omc/, and
        committed."""
        real = self.working_v2()
        odd = os.path.join(os.path.dirname(self.project), 'pro "ject $x')
        self.git(odd, 'init', '-q', odd, cwd=os.path.dirname(odd))
        self.commit(odd, 'start')
        r = subprocess.run(('just', '--justfile', os.path.join(real, 'justfile'), '--working-directory', real,
                            'install', odd, '--no-launch'), env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(odd, 'omc', 'VERSION')))
        self.commit(odd, 'omc installed')
        return odd

    @unittest.skipUnless(shutil.which('just') and shutil.which('uv'), 'just or uv is not installed')
    def test_recipes_run_in_a_path_with_a_space_quote_and_dollar(self):
        odd = self.odd_project()
        r = subprocess.run(('just', 'omc', 'handoff'), cwd=odd, env=self.env, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, 'continue\n'), r.stderr)
        # design's --origin is the invocation directory, one word, unevaluated: as `just -n` prints the line
        r = subprocess.run(('just', '-n', 'design', 'x'), cwd=odd, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'--origin={odd}', shlex.split(r.stderr.strip().splitlines()[-1]))


if __name__ == '__main__':
    unittest.main()
