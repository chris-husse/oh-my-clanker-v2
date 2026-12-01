"""Tests of tests/e2e/harness/image.py and the e2e image it builds. Tier: t0 (no model calls).

Run from the repository root: `python3 -I -m unittest tests/e2e/test_image.py`. The image cases need Docker; they
skip only when the docker CLI is absent, and fail when it is present but broken. The first run builds the image
(minutes); later runs reuse its tag."""
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness import image  # noqa: E402

HAS_DOCKER = shutil.which('docker') is not None


def read_versions():
    with open(os.path.join(HERE, 'versions.env'), encoding='utf-8') as f:
        return dict(line.strip().split('=', 1) for line in f if line.strip() and not line.startswith('#'))


RUNS = itertools.count()


def docker_run(tag, *cmd, args=(), timeout=300):
    """`docker run --rm` under a unique name; the container is removed even when the client times out."""
    name = f'omc2e-test-image-{os.getpid()}-{next(RUNS)}'
    try:
        return subprocess.run(['docker', 'run', '--rm', '--name', name, *args, tag, *cmd], capture_output=True,
                              text=True, timeout=timeout)
    finally:
        subprocess.run(['docker', 'rm', '-f', name], capture_output=True)


def write_creds(folder, files):
    """A fake /creds folder: `files` maps a file name to its JSON value, or to raw text when a str."""
    os.chmod(folder, 0o755)
    for name, data in files.items():
        path = os.path.join(folder, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        os.chmod(path, 0o644)


class TagTest(unittest.TestCase):
    def test_versions_env_pins_the_tools_dart_and_the_superpowers_plugin(self):
        v = read_versions()
        self.assertEqual(sorted(v), ['CLAUDE_VERSION', 'DART_VERSION', 'JUST_VERSION', 'NODE_VERSION',
                                     'SUPERPOWERS_SHA', 'SUPERPOWERS_VERSION', 'UV_VERSION', 'WT_VERSION'])
        self.assertRegex(v['SUPERPOWERS_SHA'], r'^[0-9a-f]{40}$')
        major, minor, _ = (int(x) for x in v['NODE_VERSION'].split('.'))
        self.assertEqual(major, 22)
        self.assertGreaterEqual(minor, 16)

    def test_hash_covers_the_image_inputs(self):
        names = sorted(os.path.relpath(p, image.REPO) for p in image.hashed_files())
        self.assertEqual(names, ['omc/pyproject.toml', 'omc/skills/reconcile-links/tool/pubspec.lock',
                                 'omc/skills/reconcile-links/tool/pubspec.yaml', 'omc/uv.lock', 'tests/e2e/Dockerfile',
                                 'tests/e2e/entrypoint.sh', 'tests/e2e/versions.env'])

    def test_tag_depends_on_the_testbed_sha(self):
        a, b = image.compute_tag('a' * 40), image.compute_tag('b' * 40)
        self.assertRegex(a, r'^omc2-e2e:[0-9a-f]{12}$')
        self.assertEqual(a, image.compute_tag('a' * 40))
        self.assertNotEqual(a, b)

    def test_testbed_sha_of_a_local_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
            run = lambda *a: subprocess.run(['git', '-C', d, *a], check=True, capture_output=True, text=True,
                                            env=env).stdout.strip()
            run('init', '-q', '-b', 'main')
            run('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x')
            self.assertEqual(image.main_sha(testbed_src=d), run('rev-parse', 'HEAD'))


@unittest.skipUnless(HAS_DOCKER, 'docker CLI not found: the image cases need Docker')
class ImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tag = image.ensure()
        cls.versions = read_versions()

    def run_ok(self, *cmd, args=()):
        r = docker_run(self.tag, *cmd, args=args)
        self.assertEqual(r.returncode, 0, f'{cmd}: {r.stdout}{r.stderr}')
        return r.stdout

    def test_vanilla_system_with_pinned_tools(self):
        out = self.run_ok('sh', '-c', 'git --version && node --version && claude --version && uv --version'
                          ' && just --version && wt --version && dart --version 2>&1 && ! command -v codex && ! test -e /work/project'
                          ' && test -d /opt/uv-python && ! test -e /v2/omc')
        self.assertIn(f"v{self.versions['NODE_VERSION']}\n", out)
        self.assertIn(f"{self.versions['CLAUDE_VERSION']} (Claude Code)", out)
        self.assertIn(f"uv {self.versions['UV_VERSION']}", out)
        self.assertIn(f"just {self.versions['JUST_VERSION']}", out)
        self.assertIn(f"wt {self.versions['WT_VERSION']}\n", out)
        self.assertIn(f"Dart SDK version: {self.versions['DART_VERSION']} (stable)", out)
        git = tuple(int(n) for n in out.split()[2].split('.')[:2])
        self.assertGreaterEqual(git, (2, 43), 'worktrunk refuses a git older than 2.43')

    def test_user_workdir_and_safe_directory(self):
        out = self.run_ok('sh', '-c', 'id -u; id -un; echo $HOME; pwd; git config --system safe.directory')
        self.assertEqual(out.split(), ['1000', 'tester', '/home/tester', '/work', '*'])

    def test_testbed_mirror_has_its_branches_and_the_labelled_sha(self):
        out = self.run_ok('git', '-C', '/opt/testbed.git', 'branch', '--list', 'vanilla', 'main', 'fault/e2e-red')
        self.assertEqual(sorted(out.replace('*', '').split()), ['fault/e2e-red', 'main', 'vanilla'])
        main = self.run_ok('git', '-C', '/opt/testbed.git', 'rev-parse', 'refs/heads/main').strip()
        self.assertEqual(main, image.testbed_sha(self.tag))
        self.assertTrue(self.run_ok('git', '-C', '/opt/omc-v1.git', 'branch', '--list').strip())

    def test_no_credentials_and_no_host_paths(self):
        self.run_ok('sh', '-c', 'test ! -e /home/tester/.claude/.credentials.json'
                    ' && test ! -e /home/tester/.claude.json')
        home = os.path.expanduser('~')
        cfg = self.run_ok('sh', '-c', 'cat /opt/testbed.git/config /opt/omc-v1.git/config; git config --system -l;'
                          ' env')
        inspect = subprocess.run(['docker', 'image', 'inspect', self.tag], capture_output=True, text=True,
                                 check=True).stdout
        history = subprocess.run(['docker', 'history', '--no-trunc', self.tag], capture_output=True, text=True,
                                 check=True).stdout
        for text in (cfg, inspect, history):
            self.assertNotIn(home, text)
        self.assertNotIn('user.email', cfg)
        self.assertNotIn('user.name', cfg)

    # Per file: `absent`, or its mode and its JSON on one line each
    SHOW = ('for f in ~/.claude/.credentials.json ~/.claude.json; do if test -e $f; then stat -c %a $f; cat $f;'
            ' echo; else echo absent; fi; done')
    OAUTH = {'accessToken': 'at-fake', 'refreshToken': 'rt-fake', 'expiresAt': 1, 'scopes': ['user:inference']}
    ACCOUNT = {'oauthAccount': {'accountUuid': 'u-fake', 'emailAddress': 'tester@example.invalid'},
               'projects': {'/somewhere': {}}}

    def entrypoint(self, files):
        """Run the entrypoint with a fake /creds holding `files`; return the docker result."""
        with tempfile.TemporaryDirectory() as d:
            write_creds(d, files)
            return docker_run(self.tag, 'sh', '-c', self.SHOW, args=('-v', f'{d}:/creds:ro'))

    def installed(self, files):
        """Per file (credentials, claude.json): None when absent, else (mode, parsed JSON)."""
        r = self.entrypoint(files)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('rt-fake', r.stdout)
        lines, result = iter(r.stdout.splitlines()), []
        for first in lines:
            result.append(None if first == 'absent' else (first, json.loads(next(lines))))
        return result

    def test_entrypoint_installs_only_the_oauth_block_without_the_refresh_token(self):
        creds = {'claudeAiOauth': self.OAUTH, 'trustedDeviceToken': 'tdt-fake',
                 'mcpOAuth': {'srv': {'accessToken': 'mcp-at', 'refreshToken': 'mcp-rt'}}}
        cred, conf = self.installed({'claude.credentials.json': creds, 'claude.json': self.ACCOUNT})
        self.assertEqual(cred, ('600', {'claudeAiOauth': {'accessToken': 'at-fake', 'expiresAt': 1,
                                                          'scopes': ['user:inference']}}))
        self.assertEqual(conf, ('600', {'hasCompletedOnboarding': True,
                                        'oauthAccount': self.ACCOUNT['oauthAccount']}))

    def test_entrypoint_with_credentials_only(self):
        cred, conf = self.installed({'claude.credentials.json': {'claudeAiOauth': self.OAUTH}})
        self.assertEqual(sorted(cred[1]['claudeAiOauth']), ['accessToken', 'expiresAt', 'scopes'])
        self.assertEqual(conf, ('600', {'hasCompletedOnboarding': True}))

    def test_entrypoint_with_claude_json_only(self):
        cred, conf = self.installed({'claude.json': self.ACCOUNT})
        self.assertIsNone(cred)
        self.assertEqual(conf, ('600', {'hasCompletedOnboarding': True,
                                        'oauthAccount': self.ACCOUNT['oauthAccount']}))

    def test_entrypoint_with_an_empty_creds_folder(self):
        self.assertEqual(self.installed({}), [None, ('600', {'hasCompletedOnboarding': True})])

    def test_entrypoint_fails_plainly_on_a_malformed_oauth_block(self):
        cases = {'null block': {'claudeAiOauth': None, 'mcpOAuth': {'x': 'mcp-secret'}},
                 'list block': {'claudeAiOauth': ['at-secret']},
                 'no block': {'mcpOAuth': {'x': 'mcp-secret'}},
                 'not an object': ['at-secret'],
                 'not JSON': '{"claudeAiOauth": {"accessToken": "at-secret"'}
        for label, creds in cases.items():
            with self.subTest(label):
                r = self.entrypoint({'claude.credentials.json': creds})
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn('entrypoint: /creds/claude.credentials.json', r.stderr)
                self.assertNotIn('Traceback', r.stderr)
                self.assertNotIn('secret', r.stdout + r.stderr)

    def test_entrypoint_without_creds_does_nothing_and_execs(self):
        out = self.run_ok('sh', '-c', 'ls -A ~/.claude 2>/dev/null; test ! -e ~/.claude.json && echo none')
        self.assertEqual(out.split(), ['plugins', 'settings.json', 'none'], 'the baked plugin\'s files, nothing else')

    def test_superpowers_is_installed_enabled_at_the_pinned_version_without_credentials_or_network(self):
        # the CLI writes its first-run ~/.claude.json itself: no account block, no credential file
        out = self.run_ok('sh', '-c', 'test ! -e ~/.claude.json && claude plugin list --json && echo @@ &&'
                          ' test ! -e ~/.claude/.credentials.json && cat ~/.claude.json', args=('--network', 'none'))
        out, config = out.split('@@\n')
        self.assertFalse({'oauthAccount', 'primaryApiKey'} & set(json.loads(config)), config)
        listed = json.loads(out)
        mine = [p for p in listed if p.get('id') == 'superpowers@claude-plugins-official']
        self.assertEqual(len(mine), 1, listed)
        self.assertIs(mine[0].get('enabled'), True, mine[0])
        self.assertFalse(mine[0].get('errors'), mine[0])
        self.assertEqual(mine[0].get('version'), self.versions['SUPERPOWERS_VERSION'])
        self.assertEqual(mine[0].get('scope'), 'user')
        installed = json.loads(self.run_ok('cat', '/home/tester/.claude/plugins/installed_plugins.json'))
        entry = installed['plugins']['superpowers@claude-plugins-official'][0]
        self.assertEqual(entry['gitCommitSha'], self.versions['SUPERPOWERS_SHA'])
        skills = self.run_ok('ls', f"{entry['installPath']}/skills").split()
        self.assertTrue({'brainstorming', 'writing-plans'} <= set(skills), skills)
        settings = json.loads(self.run_ok('cat', '/home/tester/.claude/settings.json'))
        self.assertEqual(settings.get('enabledPlugins'), {'superpowers@claude-plugins-official': True})
        self.assertEqual(sorted(settings), ['enabledPlugins', 'extraKnownMarketplaces'], 'no account state')

    def test_omc_python_resolves_offline(self):
        out = self.run_ok('sh', '-c', 'set -e; d=$(mktemp -d); mkdir $d/omc; cp /opt/omc-py/pyproject.toml'
                          ' /opt/omc-py/uv.lock $d/omc/; cd $d; UV_PROJECT_ENVIRONMENT=$d/venv uv run --project omc'
                          ' --frozen python -I -c "import yaml, PIL, sys; print(sys.version_info[:2])"',
                          args=('--network', 'none'))
        self.assertIn('(3, 14)', out)

    def test_omc_links_tool_runs_offline_as_tester(self):
        """`just links-check`'s tool (`dart run bin/links_check.dart`, which `just design-integrity-check` runs too) in a
        copy of the checkout's omc/ in a fresh repository: its packages come from the image's pub cache, no network."""
        out = self.run_ok('sh', '-c', 'set -e; d=$(mktemp -d); git init -q $d; cp -R /omc-src $d/omc; cd $d'
                          ' && cd omc/skills/reconcile-links/tool && dart run bin/links_check.dart; echo "rc=$?"',
                          args=('--network', 'none', '-v', f'{os.path.join(image.REPO, "omc")}:/omc-src:ro'))
        self.assertEqual(out.split(), ['OK', 'rc=0'], out)

    def test_omc_python_files_in_image_match_the_checkout(self):
        for name in ('pyproject.toml', 'uv.lock'):
            with open(os.path.join(image.REPO, 'omc', name), encoding='utf-8') as f:
                self.assertEqual(self.run_ok('cat', f'/opt/omc-py/{name}'), f.read())

    # Any failure on the image's Node and git is red (bookworm's git 2.39 failed the generator's `%aI` test; trixie's
    # 2.47 passes it)
    KNOWN_TESTBED_FAILURES = set()

    def test_testbed_unit_and_protocol_tests_pass_on_the_image_node(self):
        r = docker_run(self.tag, 'sh', '-c', 'git clone -q /opt/testbed.git /tmp/tb && cd /tmp/tb'
                       " && node --test --test-reporter=tap 'test/unit/*.test.js' 'test/protocol/*.test.js'",
                       timeout=600)
        failed = {line.split(' - ', 1)[1] for line in r.stdout.splitlines() if line.startswith('not ok ')}
        passed = [line for line in r.stdout.splitlines() if line.startswith('ok ')]
        self.assertLessEqual(failed, self.KNOWN_TESTBED_FAILURES, f'{r.stdout[-4000:]}{r.stderr[-4000:]}')
        self.assertGreater(len(passed), 0, r.stdout[-4000:])
        if not failed:
            self.assertEqual(r.returncode, 0, r.stderr[-4000:])

    def test_second_ensure_reuses_the_tag(self):
        started = time.monotonic()
        self.assertEqual(image.ensure(), self.tag)
        self.assertLess(time.monotonic() - started, 20)


if __name__ == '__main__':
    unittest.main()
