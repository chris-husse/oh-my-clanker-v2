"""The host auth pre-flight: the owner's Claude login, copied minimal into a temporary folder that the live scenario
containers mount read-only as /creds (the image's entrypoint.sh installs it for user tester).

`prepare()` reads `~/.claude/.credentials.json` and writes into the folder only
  - claude.credentials.json: {"claudeAiOauth": <the host block without refreshToken>}
  - claude.json: {"hasCompletedOnboarding": true, "oauthAccount": <host ~/.claude.json's block, when present>}
No other key of either host file is copied (they hold other services' tokens, the owner's project history and MCP
configuration), and no token value is ever printed, logged or put into an exception. An access token with under
the container's need left is refreshed first by one host `claude -p ok --model sonnet` run. SPIKE-auth.md records why
the refresh token stays out.

The need is per container, checked when it starts (`Container.__enter__` calls `prepare`, the runner once more before
its threads): the container's wall-clock limit (15 min, 40 min for a slow scenario) plus MARGIN_MINUTES, so no
container is handed a token that dies before its scenario's limit, and a token with 40 min left still serves the
15 min scenarios. The claude CLI renews its own session only when the token is close to expiry (CLI_RENEWS_MINUTES);
this module never calls an OAuth endpoint and never touches the refresh token: a token that is long enough for no
scenario is refused with the minutes until the CLI renews it.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time

DEFAULT_LIMIT = 900  # container.TIMEOUT, the wall-clock limit of a scenario's container (seconds)
MARGIN_MINUTES = 10  # the token must outlive the limit by this much (setup, collection, clock skew)
MIN_MINUTES = DEFAULT_LIMIT // 60 + MARGIN_MINUTES
CLI_RENEWS_MINUTES = 5  # the CLI renews its token once under about this many minutes remain (observed, not documented)
REFRESH_TIMEOUT = 120
# environment variables that would make the refresh run use another login or another config folder than the host's
REFRESH_DROPPED = frozenset({'ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CONFIG_DIR'})
CONTAINER_UID = 1000
CREDENTIALS = 'claude.credentials.json'
CONFIG = 'claude.json'


class AuthMissing(RuntimeError):
    """No usable Claude login on the host."""


class AuthExpiring(RuntimeError):
    """The host access token stays too short-lived after one refresh attempt."""

    def __init__(self, minutes_left, need=MIN_MINUTES):
        self.minutes_left = minutes_left
        self.need = need
        wait = minutes_left - CLI_RENEWS_MINUTES
        if wait > 0:
            fix = (f'the claude CLI renews it once under about {CLI_RENEWS_MINUTES} min remain, in about {wait} min; '
                   f'retry then (or run: claude auth login)')
        else:
            fix = 'run: claude -p ok --model sonnet (or claude auth login), then retry'
        super().__init__(f'the Claude access token has {minutes_left} min left (need {need}) after one refresh '
                         f'attempt; {fix}')


class CredsDir:
    """The temporary creds folder: `.path` is the folder to mount as /creds:ro, `.root` the temporary directory
    removed by `close()` (also at context exit, exceptions included)."""

    def __init__(self, root, path):
        self.root = root
        self.path = path

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def minutes_left(expires_at_ms, now=None):
    """Whole minutes until `expires_at_ms` (ms since the epoch), rounded down; negative once expired."""
    now = time.time() if now is None else now
    return int((expires_at_ms / 1000 - now) // 60)


def need_minutes(limit_seconds):
    """The minutes a token must have left for a container with a wall-clock limit of `limit_seconds`."""
    return -(-limit_seconds // 60) + MARGIN_MINUTES


def prepare(home=None, container_uid=CONTAINER_UID, need_minutes=MIN_MINUTES):
    """Check the host login has `need_minutes` left (refreshing it once when short) and return the CredsDir."""
    home = home or os.path.expanduser('~')
    oauth = read_oauth(home)
    if minutes_left(oauth['expiresAt']) < need_minutes:
        refresh(home)
        oauth = read_oauth(home)
        left = minutes_left(oauth['expiresAt'])
        if left < need_minutes:
            raise AuthExpiring(left, need_minutes)
    config = {'hasCompletedOnboarding': True}
    account = read_json(os.path.join(home, '.claude.json')).get('oauthAccount')
    if account is not None:
        config['oauthAccount'] = account
    return write_creds({'claudeAiOauth': {k: v for k, v in oauth.items() if k != 'refreshToken'}}, config,
                       container_uid)


def read_json(path):
    """The JSON object at `path`, or {} when it is missing, unreadable or not an object."""
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_oauth(home):
    path = os.path.join(home, '.claude', '.credentials.json')
    oauth = read_json(path).get('claudeAiOauth')
    if not isinstance(oauth, dict) or not isinstance(oauth.get('accessToken'), str) or not oauth['accessToken'] \
            or not isinstance(oauth.get('expiresAt'), (int, float)):
        raise AuthMissing(f'no Claude login in {path} (a claudeAiOauth access token with its expiry); '
                          f'run: claude auth login')
    return oauth


def refresh(home):
    """One host `claude -p` run, which refreshes an expiring access token; its output is discarded unread. This is the
    one thing the harness does that may write the host's `~/.claude` (the CLI's own session file, and the credentials
    it renews): its environment holds no other login (`REFRESH_DROPPED`), so it is the host's own login it renews."""
    try:
        subprocess.run(['claude', '-p', 'ok', '--model', 'sonnet'], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=home,
                       env={**{k: v for k, v in os.environ.items() if k not in REFRESH_DROPPED}, 'HOME': home},
                       timeout=REFRESH_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        pass  # the re-read decides


def write_creds(credentials, config, container_uid):
    """Write both files into a fresh temporary folder readable by `container_uid` through a read-only bind mount.

    The container user is the host user (the usual case): 0600 files in the 0700 temporary directory itself. Any
    other uid: 0644 files in a 0755 subfolder of the 0700 temporary directory, which no other host user can
    traverse, so only the container (through the mount) reads them."""
    root = tempfile.mkdtemp(prefix='omc2e-creds-')
    try:
        if container_uid == os.getuid():
            path, dir_mode, file_mode = root, 0o700, 0o600
        else:
            path, dir_mode, file_mode = os.path.join(root, 'creds'), 0o755, 0o644
            os.mkdir(path)
        for name, data in ((CREDENTIALS, credentials), (CONFIG, config)):
            target = os.path.join(path, name)
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            os.chmod(target, file_mode)
        os.chmod(path, dir_mode)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return CredsDir(root, path)
