"""Tests of tests/e2e/harness/auth.py, the host auth pre-flight. Tier: t0 (no network, no real claude, no docker).

Run from the repository root: `python3 -I tests/e2e/test_auth.py`. Every case points `home` at a fixture directory and
puts a stub `claude` first on PATH; canary strings stand in for every secret, and the cases assert where they must
never appear."""
import contextlib
import json
import os
import stat
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness import auth  # noqa: E402

ACCESS = 'CANARY-ACCESS-7f3a9c'
REFRESH = 'CANARY-REFRESH-2b8d41'
MCP = 'CANARY-MCP-c05e77'
DEVICE = 'CANARY-DEVICE-91aa0f'
PROJECTS = 'CANARY-PROJECTS-44d2e1'
ACCOUNT = {'accountUuid': 'acct-uuid-fixture', 'emailAddress': 'fixture@example.invalid'}
CANARIES = (ACCESS, REFRESH, MCP, DEVICE, PROJECTS)
SECRETS_NEVER_WRITTEN = (REFRESH, MCP, DEVICE, PROJECTS)

# The stub `claude`: counts its calls in $HOME/calls, prints the access token (prepare() must discard it), and, when
# $HOME/refresh-to-minutes exists, rewrites the credential file's expiresAt that many minutes ahead
STUB = f'''#!{sys.executable} -I
import json, os, sys, time
home = os.environ["HOME"]
with open(os.path.join(home, "calls"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
with open(os.path.join(home, "env"), "w") as f:
    f.write(" ".join(sorted(os.environ)))
print("{ACCESS}")
print("{ACCESS}", file=sys.stderr)
flag = os.path.join(home, "refresh-to-minutes")
if os.path.exists(flag):
    with open(flag) as f:
        minutes = int(f.read())
    path = os.path.join(home, ".claude", ".credentials.json")
    with open(path) as f:
        data = json.load(f)
    data["claudeAiOauth"]["expiresAt"] = int((time.time() + minutes * 60) * 1000)
    with open(path, "w") as f:
        json.dump(data, f)
sys.exit(int(os.environ.get("STUB_EXIT", "0")))
'''


def ms_ahead(minutes):
    return int((time.time() + minutes * 60) * 1000)


class Fixture:
    """A fixture home with host-shaped credential and config files, and a stub `claude` first on PATH."""

    def __init__(self, tc):
        self.tc = tc
        self.tmp = tempfile.TemporaryDirectory(prefix='omc2e-test-auth-')
        tc.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, 'home')
        os.makedirs(os.path.join(self.home, '.claude'))
        bindir = os.path.join(self.tmp.name, 'bin')
        os.mkdir(bindir)
        stub = os.path.join(bindir, 'claude')
        with open(stub, 'w') as f:
            f.write(STUB)
        os.chmod(stub, 0o755)
        old_path = os.environ.get('PATH', '')
        os.environ['PATH'] = bindir + os.pathsep + old_path
        tc.addCleanup(os.environ.__setitem__, 'PATH', old_path)

    def credentials(self, minutes=180, oauth=None, raw=None):
        path = os.path.join(self.home, '.claude', '.credentials.json')
        if raw is None:
            if oauth is None:
                oauth = {'accessToken': ACCESS, 'refreshToken': REFRESH, 'expiresAt': ms_ahead(minutes),
                         'scopes': ['user:inference'], 'subscriptionType': 'max'}
            raw = json.dumps({'claudeAiOauth': oauth, 'mcpOAuth': {'srv': {'accessToken': MCP}},
                              'trustedDeviceToken': DEVICE})
        with open(path, 'w') as f:
            f.write(raw)
        os.chmod(path, 0o600)

    def config(self, account=True):
        data = {'projects': {'/somewhere': {'history': [PROJECTS]}}, 'mcpServers': {'x': {'env': {'K': MCP}}},
                'hasCompletedOnboarding': True, 'userID': PROJECTS}
        if account:
            data['oauthAccount'] = ACCOUNT
        with open(os.path.join(self.home, '.claude.json'), 'w') as f:
            json.dump(data, f)

    def refresh_to(self, minutes):
        with open(os.path.join(self.home, 'refresh-to-minutes'), 'w') as f:
            f.write(str(minutes))

    def calls(self):
        try:
            with open(os.path.join(self.home, 'calls')) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []


@contextlib.contextmanager
def captured_fds():
    """Capture fds 1 and 2 (what a child process inheriting them would print) and sys.stdout/sys.stderr."""
    out = {}
    with tempfile.TemporaryFile() as buf:
        sys.stdout.flush()
        sys.stderr.flush()
        saved = os.dup(1), os.dup(2)
        os.dup2(buf.fileno(), 1)
        os.dup2(buf.fileno(), 2)
        try:
            with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                yield out
        finally:
            os.dup2(saved[0], 1)
            os.dup2(saved[1], 2)
            os.close(saved[0])
            os.close(saved[1])
            buf.seek(0)
            out['text'] = buf.read().decode('utf-8', 'replace')


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class TestPrepare(unittest.TestCase):

    def setUp(self):
        self.fx = Fixture(self)

    def prepare(self, **kw):
        creds = auth.prepare(home=self.fx.home, **kw)
        self.addCleanup(creds.close)
        return creds

    def read_outputs(self, creds):
        with open(os.path.join(creds.path, 'claude.credentials.json'), 'rb') as f:
            cred_bytes = f.read()
        with open(os.path.join(creds.path, 'claude.json'), 'rb') as f:
            conf_bytes = f.read()
        return cred_bytes, conf_bytes

    def assert_clean_message(self, exc):
        for canary in CANARIES:
            self.assertNotIn(canary, str(exc))
            self.assertNotIn(canary, repr(exc))

    def test_missing_file_raises_auth_missing_with_the_fix(self):
        with self.assertRaises(auth.AuthMissing) as cm:
            auth.prepare(home=self.fx.home)
        self.assertIn('claude auth login', str(cm.exception))
        self.assertEqual(self.fx.calls(), [])

    def test_unreadable_or_tokenless_file_raises_auth_missing(self):
        for raw in ('not json', json.dumps([1]), json.dumps({'mcpOAuth': {'a': MCP}}),
                    json.dumps({'claudeAiOauth': {'refreshToken': REFRESH, 'expiresAt': ms_ahead(300)}}),
                    json.dumps({'claudeAiOauth': {'accessToken': '', 'expiresAt': ms_ahead(300)}})):
            with self.subTest(raw=raw[:20]):
                self.fx.credentials(raw=raw)
                with self.assertRaises(auth.AuthMissing) as cm:
                    auth.prepare(home=self.fx.home)
                self.assertIn('claude auth login', str(cm.exception))
                self.assert_clean_message(cm.exception)

    def test_fresh_token_needs_no_refresh(self):
        self.fx.credentials(minutes=180)
        self.fx.config()
        self.prepare()
        self.assertEqual(self.fx.calls(), [])

    def test_short_token_is_refreshed_once_through_claude(self):
        self.fx.credentials(minutes=10)
        self.fx.config()
        self.fx.refresh_to(180)
        with captured_fds() as out:
            creds = self.prepare()
        self.assertEqual(self.fx.calls(), ['-p ok --model sonnet'])
        written = json.loads(self.read_outputs(creds)[0])
        self.assertGreater(auth.minutes_left(written['claudeAiOauth']['expiresAt']), 170)
        for canary in CANARIES:
            self.assertNotIn(canary, out['text'])

    def test_the_refresh_run_gets_no_other_login_in_its_environment(self):
        self.fx.credentials(minutes=10)
        self.fx.config()
        self.fx.refresh_to(180)
        for name in auth.REFRESH_DROPPED:
            self.addCleanup(os.environ.pop, name, None)
            os.environ[name] = 'CANARY-ENV-5c1a'
        self.prepare()
        with open(os.path.join(self.fx.home, 'env'), encoding='utf-8') as f:
            names = f.read().split()
        self.assertEqual(sorted(set(names) & auth.REFRESH_DROPPED), [])
        self.assertIn('HOME', names)
        self.assertEqual(auth.REFRESH_DROPPED, {'ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CONFIG_DIR'})

    def test_need_is_the_scenario_limit_plus_a_margin(self):
        self.assertEqual(auth.need_minutes(900), 15 + auth.MARGIN_MINUTES)
        self.assertEqual(auth.need_minutes(2400), 40 + auth.MARGIN_MINUTES)
        self.assertEqual(auth.need_minutes(901), 16 + auth.MARGIN_MINUTES)

    def test_token_outliving_the_limit_plus_margin_is_accepted_without_refresh(self):
        # 40 min left: far under the old flat 90, enough for a 15 min scenario plus its margin
        self.fx.credentials(minutes=40)
        self.fx.config()
        self.prepare(need_minutes=auth.need_minutes(900))
        self.assertEqual(self.fx.calls(), [])

    def test_the_same_token_is_too_short_for_a_slow_scenario(self):
        self.fx.credentials(minutes=40)
        self.fx.config()
        with captured_fds(), self.assertRaises(auth.AuthExpiring) as cm:
            self.prepare(need_minutes=auth.need_minutes(2400))
        self.assertEqual(len(self.fx.calls()), 1)  # refreshed once, then refused
        self.assertTrue(38 <= cm.exception.minutes_left <= 40, cm.exception.minutes_left)

    def test_default_need_covers_the_default_limit(self):
        self.fx.credentials(minutes=auth.need_minutes(900) - 3)
        self.fx.config()
        with captured_fds(), self.assertRaises(auth.AuthExpiring):
            self.prepare()

    def test_refusal_says_how_long_until_the_cli_renews_the_token(self):
        self.fx.credentials(minutes=30)
        self.fx.config()
        with captured_fds(), self.assertRaises(auth.AuthExpiring) as cm:
            self.prepare(need_minutes=45)
        wait = 30 - auth.CLI_RENEWS_MINUTES
        self.assertRegex(str(cm.exception), rf'in about ({wait}|{wait - 1}) min')
        self.assertIn('need 45', str(cm.exception))
        self.assert_clean_message(cm.exception)

    def test_refusal_of_a_token_about_to_expire_asks_for_no_wait(self):
        self.fx.credentials(minutes=2)
        self.fx.config()
        with captured_fds(), self.assertRaises(auth.AuthExpiring) as cm:
            self.prepare()
        self.assertNotRegex(str(cm.exception), r'in about \d+ min')
        self.assertIn('claude -p ok', str(cm.exception))

    def test_still_short_after_refresh_raises_auth_expiring(self):
        for stub_exit in ('0', '3'):
            with self.subTest(stub_exit=stub_exit):
                fx = Fixture(self)
                fx.credentials(minutes=10)
                fx.config()
                os.environ['STUB_EXIT'] = stub_exit
                self.addCleanup(os.environ.pop, 'STUB_EXIT', None)
                with captured_fds() as out, self.assertRaises(auth.AuthExpiring) as cm:
                    auth.prepare(home=fx.home)
                self.assertEqual(len(fx.calls()), 1)
                self.assertTrue(8 <= cm.exception.minutes_left <= 10, cm.exception.minutes_left)
                self.assert_clean_message(cm.exception)
                for canary in CANARIES:
                    self.assertNotIn(canary, out['text'])

    def test_credentials_copy_holds_only_the_claude_block_without_refresh_token(self):
        self.fx.credentials(minutes=180)
        self.fx.config()
        cred_bytes, conf_bytes = self.read_outputs(self.prepare())
        cred = json.loads(cred_bytes)
        self.assertEqual(list(cred), ['claudeAiOauth'])
        self.assertNotIn('refreshToken', cred['claudeAiOauth'])
        self.assertEqual(cred['claudeAiOauth']['accessToken'], ACCESS)
        for data in (cred_bytes, conf_bytes):
            for key in (b'mcpOAuth', b'trustedDeviceToken', b'refreshToken', b'projects', b'mcpServers'):
                self.assertNotIn(key, data)
            for canary in SECRETS_NEVER_WRITTEN:
                self.assertNotIn(canary.encode(), data)
        self.assertNotIn(ACCESS.encode(), conf_bytes)

    def test_claude_json_has_exactly_the_allowed_keys(self):
        self.fx.credentials(minutes=180)
        self.fx.config()
        conf = json.loads(self.read_outputs(self.prepare())[1])
        self.assertEqual(conf, {'hasCompletedOnboarding': True, 'oauthAccount': ACCOUNT})

    def test_claude_json_without_host_account_or_host_config(self):
        self.fx.credentials(minutes=180)
        self.assertEqual(json.loads(self.read_outputs(self.prepare())[1]), {'hasCompletedOnboarding': True})
        self.fx.config(account=False)
        self.assertEqual(json.loads(self.read_outputs(self.prepare())[1]), {'hasCompletedOnboarding': True})

    def test_modes_when_the_container_uid_is_the_host_uid(self):
        self.fx.credentials(minutes=180)
        self.fx.config()
        creds = self.prepare(container_uid=os.getuid())
        self.assertEqual(mode(creds.path), 0o700)
        for name in ('claude.credentials.json', 'claude.json'):
            self.assertEqual(mode(os.path.join(creds.path, name)), 0o600)
        self.assertEqual(sorted(os.listdir(creds.path)), ['claude.credentials.json', 'claude.json'])

    def test_modes_when_the_container_uid_differs(self):
        self.fx.credentials(minutes=180)
        self.fx.config()
        creds = self.prepare(container_uid=os.getuid() + 1)
        self.assertEqual(mode(os.path.dirname(creds.path)), 0o700)
        self.assertEqual(mode(creds.path), 0o755)
        for name in ('claude.credentials.json', 'claude.json'):
            self.assertEqual(mode(os.path.join(creds.path, name)), 0o644)

    def test_folder_is_removed_at_close_and_after_an_exception(self):
        self.fx.credentials(minutes=180)
        for uid in (os.getuid(), os.getuid() + 1):
            with self.subTest(uid=uid):
                creds = auth.prepare(home=self.fx.home, container_uid=uid)
                top = creds.root
                self.assertTrue(os.path.isdir(creds.path))
                creds.close()
                self.assertFalse(os.path.exists(top))
                creds.close()
                with self.assertRaises(RuntimeError):
                    with auth.prepare(home=self.fx.home, container_uid=uid) as inner:
                        top = inner.root
                        raise RuntimeError('boom')
                self.assertFalse(os.path.exists(top))

    def test_minutes_left(self):
        now = 1_000_000.0
        self.assertEqual(auth.minutes_left(int((now + 600) * 1000), now=now), 10)
        self.assertEqual(auth.minutes_left(int((now - 60) * 1000), now=now), -1)


class TestContainerNeed(unittest.TestCase):
    """A live Container checks the token against its own wall-clock limit when it starts."""

    def need_for(self, **kw):
        from unittest import mock
        from harness import container
        with mock.patch.object(container, 'image_tag', return_value='t'), \
                mock.patch.object(container, 'v2_source', return_value=('c', 'r', 's')), \
                mock.patch.object(auth, 'prepare', side_effect=auth.AuthMissing('stop here')) as prep, \
                mock.patch.object(container.Container, '_finish'):
            with self.assertRaises(auth.AuthMissing):
                container.Container('b', 'A1', live=True, **kw).__enter__()
        return prep.call_args.kwargs['need_minutes']

    def test_need_follows_the_containers_limit(self):
        from harness import container
        self.assertEqual(self.need_for(), auth.need_minutes(container.TIMEOUT))
        self.assertEqual(self.need_for(timeout=container.SLOW_TIMEOUT), auth.need_minutes(container.SLOW_TIMEOUT))


if __name__ == '__main__':
    unittest.main()
