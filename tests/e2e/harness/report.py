"""Run ids, artifact folders, redaction, token counts and run summaries of the e2e suite.

Artifacts of a run live in `<root>/<run-id>/<scenario-id>/`, the root being `.cache/e2e/` of this checkout (or
$OMC2E_ARTIFACTS); each run writes `<root>/<run-id>/summary.json`. Everything copied out of a container passes
`redact()` first.
"""
import json
import os
import re
import secrets as _secrets
import threading
import time
from pathlib import Path

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(EH))
PASS = 'PASS'
RESULTS = (PASS, 'FAIL', 'ERROR', 'TIMEOUT', 'SKIP')
MASK = '[REDACTED]'


class UsageLimit(Exception):
    """A `claude` turn refused for the account's usage limit (`api_error` `usage_limit_reached`, HTTP 429): the
    scenario did not run, so the result is ERROR, never a FAIL of the product, and its attempts are not retried."""

# a letter after the number names one method of a scenario of several (E9a, E9b)
_SCENARIO_METHOD = re.compile(r'^test_([A-Za-z]\d+[A-Za-z]?)_')
_run_lock = threading.Lock()
_run_id = None
_secrets_lock = threading.Lock()
_known_secrets = set()  # literals redacted everywhere in this process: the mounted creds' token and identity

# Secret-shaped strings, and the values of keys that hold a token or the account's identity. A key's value is
# replaced in JSON (`"key": "v"`), in JSON escaped inside a JSON string (`\"key\": \"v\"`) and in `key: v`/`key=v`.
_SK = re.compile(r'(?<![A-Za-z0-9_-])sk-(?:ant-)?[A-Za-z0-9_-]{8,}')
_BEARER = re.compile(r'(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]{8,}')
_KEYS = ('accessToken', 'refreshToken', 'emailAddress', 'displayName', 'organizationName')
_KEY = r'(?<![A-Za-z0-9_])(?:%s)' % '|'.join(_KEYS)
_KEY_QUOTED = re.compile(r'''(%s\\?["']\s*:\s*\\?")([^"\\]*)''' % _KEY)
_KEY_BARE = re.compile(r'''(%s\s*[:=]\s*)([^"'\\\s,}]+)''' % _KEY)


def scenario_id(method_name):
    """The scenario id of a `test_<ID>_<slug>` method name, upper-cased (`test_e11_x` -> `E11`, `test_E9a_x` -> `E9A`),
    else None."""
    m = _SCENARIO_METHOD.match(method_name)
    return m.group(1).upper() if m else None


def new_run_id():
    return time.strftime('%Y%m%d-%H%M%S') + '-' + _secrets.token_hex(3)


def run_id():
    """This process's run id: $OMC2E_RUN_ID (set by run.py for its scenarios), else one made on the first call."""
    global _run_id
    env = os.environ.get('OMC2E_RUN_ID')
    if env:
        return env
    with _run_lock:
        if _run_id is None:
            _run_id = new_run_id()
        return _run_id


def artifacts_root():
    return Path(os.environ.get('OMC2E_ARTIFACTS') or os.path.join(REPO, '.cache', 'e2e'))


_attempt = threading.local()


def set_attempt(k):
    """This thread's attempt of a scenario allowed several (`run.py`, ATTEMPTS > 1), or None: `scenario_dir` then
    gives `<sid>/attempt-<k>/`, so each attempt keeps its own artifacts."""
    _attempt.k = k


def attempt():
    """This thread's attempt (`set_attempt`), or None."""
    return getattr(_attempt, 'k', None)


def scenario_dir(sid, run=None, root=None):
    """`<root>/<run>/<sid>/`, or `<root>/<run>/<sid>/attempt-<k>/` during attempt k (`set_attempt`), created."""
    path = Path(root or artifacts_root()) / (run or run_id()) / sid
    if attempt() is not None:
        path = path / f'attempt-{attempt()}'
    path.mkdir(parents=True, exist_ok=True)
    return path


def add_secrets(values):
    """Redact these literals (4 characters or more) in everything this process writes from now on."""
    with _secrets_lock:
        _known_secrets.update(v for v in values if isinstance(v, str) and len(v) >= 4)


def redact(text, secrets=()):
    """`text` with `sk-…`/`sk-ant-…` strings, `Bearer …` tokens, the values of the token and identity keys
    (accessToken, refreshToken, emailAddress, displayName, organizationName) and every literal in `secrets` replaced
    by [REDACTED], and so is every literal given to `add_secrets`; the line structure and the JSON around a replaced
    value stay intact."""
    with _secrets_lock:
        literals = set(_known_secrets)
    literals.update(s for s in secrets if s and len(s) >= 4)
    for literal in sorted(literals, key=len, reverse=True):
        text = text.replace(literal, MASK)
    text = _SK.sub(MASK, text)
    text = _BEARER.sub(lambda m: m.group(1) + MASK, text)
    text = _KEY_QUOTED.sub(lambda m: m.group(1) + MASK, text)
    return _KEY_BARE.sub(lambda m: m.group(1) + MASK, text)


def write_redacted(path, text):
    """Write `redact(text)` to `path`: how the runner writes every file of the artifacts folder."""
    with open(path, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(redact(text))


def tokens(folder):
    """`Transcript.tokens` of every `*.jsonl` file under `folder` (input + output tokens of each assistant message,
    counted once however many copies of a session the folder holds), or None without any."""
    from harness.transcript import Transcript  # transcript imports this module
    folder = Path(folder)
    if not folder.is_dir() or not any(folder.rglob('*.jsonl')):
        return None
    return Transcript.load([folder]).tokens


def is_flaky(previous, now):
    """A pass after a non-pass, or the reverse, across the last two runs of a scenario."""
    return previous is not None and (previous == PASS) != (now == PASS)


def passed_late(r):
    """Did the scenario pass only on a later attempt than the first (a failure followed by a pass in one run)?"""
    return r.get('result') == PASS and any(a['attempt'] > 1 and a['result'] == PASS for a in r.get('attempts') or ())


def previous_results(root, current_run):
    """id -> result of each scenario's latest run before `current_run`, from the summaries under `root`."""
    summaries = []
    root = Path(root)
    for path in root.glob('*/summary.json') if root.is_dir() else ():
        if path.parent.name == current_run:
            continue
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            summaries.append(data)
    found = {}
    for data in sorted(summaries, key=lambda d: d.get('started') or 0):
        for result in data.get('results') or ():
            found[result['id']] = result['result']
    return found


def write_summary(root, run, results, *, image, testbed_sha, started, seconds):
    """Write `<root>/<run>/summary.json`; its path."""
    path = Path(root) / run / 'summary.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {'run_id': run, 'image': image, 'testbed_sha': testbed_sha, 'started': started, 'seconds': seconds,
            'results': list(results)}
    tmp = path.with_suffix('.json.tmp')
    write_redacted(tmp, json.dumps(data, indent=2) + '\n')
    os.replace(tmp, path)
    return path


def shown(r):
    """A result as the table shows it: `PASS (k/n)` for a scenario allowed n attempts that passed on attempt k,
    `FAIL (0/n)` (or another non-pass) when all n failed, the plain result when it is allowed one; FLAKY appended."""
    text = r['result']
    if (r.get('allowed') or 1) > 1 and text != 'SKIP':
        passed = next((a['attempt'] for a in r.get('attempts') or () if a['result'] == PASS), 0)
        text += f" ({passed}/{r['allowed']})"
    return text + (' FLAKY' if r.get('flaky') else '')


def table(results):
    """The run's table: id, result (`shown`), seconds, tokens."""
    rows = [('id', 'result', 'seconds', 'tokens')]
    for r in results:
        rows.append((r['id'], shown(r), f"{r['seconds']:.1f}",
                     '-' if r.get('tokens') is None else str(r['tokens'])))
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    return '\n'.join('  '.join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows)
