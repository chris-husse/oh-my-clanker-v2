"""Is it done (the record's "Is it done: four records and one comparison", D16): `just omc gate run | passed | skip`,
`reviewed [--record]` and `settled [--record]`. A record names the commit it was made at and holds for the tree of now
when everything changed since that commit (the working tree and the index against it, plus the untracked files) is
a path the record does not cover (`gate_keep`, `review_keep`, `settled_keep`, of omc/config.yaml's `paths`). A
settled design holds across the plan's commit and its ticks (`paths.plans` in `settled_keep`, as in `gate_keep`: the
record of
2026-11-18-omc-session-review-terminal-tab-names › "`/design` (changed)"), so `/design` started again after its `plan`
step skips its hardening.

The records: `gate run <gate>` runs the project's own command `omc/bin/<gate>` at the root, its output passed through
and teed to `.cache/omc/gates/<gate>.log`; a full run (no ARGS) that exits 0 and started on a clean tree (`just omc
git clean`) is a pass, `.cache/omc/passes/<gate>/<HEAD sha>.json` `{"gate", "head", "at"}`; a removed one is a gate
not passed. The owner's skip of a gate is
`.cache/omc/skips/<HEAD sha>`, one gate per line; a review `.cache/omc/reviewed/<HEAD sha>.json` and a settled design
`.cache/omc/settled/<HEAD sha>.json`, each `{"head": "<sha>", "at": "<iso time>"}`. Every
record is written to a temporary file and renamed; a file that does not parse is skipped. The standard library only;
every git call goes through repo.git."""
import datetime
import codecs
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves the script's directory off the path
import config  # noqa: E402
import repo  # noqa: E402

Refused = config.Refused  # exit 2, `error: <why>`

# What each record holds although it changed, of config.Paths [paths]: (folders, one `startswith` each; globs, one
# config.matches each)
GATE_NOTES = ('omc/bin/*.md',)  # the gates' notes


def gate_keep(paths):
    return (paths.briefs, paths.plans), paths.screenshots + paths.baselines + GATE_NOTES


def review_keep(paths):
    return (paths.briefs,), paths.baselines


def settled_keep(paths):
    return (paths.briefs, paths.plans), ()


BIN = os.path.join('omc', 'bin')  # the project's gate commands, omc/bin/<gate>
LOGS = os.path.join('.cache', 'omc', 'gates')
PASSES = os.path.join('.cache', 'omc', 'passes')
SKIPS = os.path.join('.cache', 'omc', 'skips')
REVIEWED = os.path.join('.cache', 'omc', 'reviewed')
SETTLED = os.path.join('.cache', 'omc', 'settled')
GONE = 'the commit is gone'
SHOWN = 5  # the paths a miss names


def _names(root, *args):
    return [p for p in repo.output(root, *args).split('\0') if p]


def changed_paths(root, commit):
    """Every path that differs from [commit]: the working tree and the index against it, and the untracked files;
    sorted, unique. None when git cannot find [commit]."""
    if repo.git(root, 'cat-file', '-e', f'{commit}^{{commit}}').returncode != 0:
        return None
    return sorted(set(_names(root, 'diff', '--name-only', '-z', '--no-renames', commit, '--'))
                  | set(_names(root, 'ls-files', '-z', '--others', '--exclude-standard')))


def holds(root, commit, keep):
    """(True, []) when every path changed since [commit] starts with a folder of [keep] or matches one of its globs
    (`gate_keep`), else (False, the others); (False, ['the commit is gone']) when git cannot find [commit]."""
    changed = changed_paths(root, commit)
    if changed is None:
        return False, [GONE]
    folders, globs = keep
    others = [p for p in changed if not (p.startswith(folders) or config.matches(p, globs))]
    return not others, others


def _head(root):
    r = repo.git(root, 'rev-parse', '--verify', '-q', 'HEAD')
    if r.returncode != 0 or not r.stdout.strip():
        raise Refused('HEAD names no commit')
    return r.stdout.strip()


def _read_json(path):
    """The JSON object of [path], or None when it is gone or does not parse."""
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _write_atomic(path, text):
    """[text] into [path] through `<path>.tmp-<pid>` and a rename."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.tmp-{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)


def _first_that_holds(root, candidates, keep):
    """[candidates] ((commit, what), newest first): (the first that holds, None), or (None, the why of the newest
    one, naming its first paths), or (None, None) when there is none."""
    why = None
    for commit, what in candidates:
        ok, others = holds(root, commit, keep)
        if ok:
            return (commit, what), None
        if why is None:
            why = f'{what} at {commit[:8]} does not hold: {", ".join(others[:SHOWN])}'
    return None, why


def _now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


def _passes(root, gate):
    """The pass records of [gate], newest first, as (head, 'run')."""
    found = []
    for path in glob.glob(os.path.join(root, PASSES, gate, '*.json')):
        rec = _read_json(path)
        if rec and rec.get('gate') == gate and isinstance(rec.get('head'), str) and rec['head']:
            found.append(((str(rec.get('at') or ''), _mtime(path)), rec['head']))
    found.sort(key=lambda c: c[0], reverse=True)
    return [(head, 'run') for _, head in found]


def gate_run(root, gate, args=()):
    """Runs `omc/bin/<gate> [args]` at [root], its stdout and stderr passed to ours and teed into
    `.cache/omc/gates/<gate>.log` (truncated); its exit code. Exit 0 of a full run (no [args]) that started on a clean
    tree (repo.dirty_paths) writes `.cache/omc/passes/<gate>/<HEAD sha>.json`. Refused when the command is missing or
    not executable."""
    command = os.path.join(root, BIN, gate)
    if not os.path.isfile(command):
        raise Refused(f'no gate command {BIN}/{gate}')
    if not os.access(command, os.X_OK):
        raise Refused(f'{BIN}/{gate} is not executable')
    head = _head(root)
    clean = not repo.dirty_paths(root)
    log = os.path.join(root, LOGS, f'{gate}.log')
    os.makedirs(os.path.dirname(log), exist_ok=True)
    decode = codecs.getincrementaldecoder('utf-8')(errors='replace')
    with open(log, 'wb') as f:
        try:
            proc = subprocess.Popen((command, *args), cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as e:
            raise Refused(f'cannot run {BIN}/{gate}: {e.strerror}') from None
        with proc:
            while chunk := proc.stdout.read1(65536):
                f.write(chunk)
                f.flush()
                sys.stdout.write(decode.decode(chunk))
                sys.stdout.flush()
        sys.stdout.write(decode.decode(b'', final=True))
        sys.stdout.flush()
    code = proc.returncode
    if code == 0 and clean and not args:
        _write_atomic(os.path.join(root, PASSES, gate, f'{head}.json'),
                      json.dumps({'gate': gate, 'head': head, 'at': _now()}) + '\n')
    return code


def _skip_files(root):
    return [p for p in glob.glob(os.path.join(root, SKIPS, '*')) if '.tmp-' not in os.path.basename(p)]


def _skips(root, gate):
    """The owner's skips of [gate], newest first, as (commit, 'skip')."""
    found = []
    for path in _skip_files(root):
        try:
            with open(path, encoding='utf-8') as f:
                gates = f.read().split()
        except OSError:
            continue
        if gate in gates:
            found.append((_mtime(path), os.path.basename(path)))
    found.sort(reverse=True)
    return [(commit, 'skip') for _, commit in found]


def gate_passed(root, gate):
    """(True, 'passed: run at <head>' or 'skipped by the owner at <head>') for the newest pass of [gate], else the
    newest skip of it, that holds with gate_keep; else (False, 'not passed: <why>')."""
    keep = gate_keep(config.load(root).paths)
    hit, why = _first_that_holds(root, _passes(root, gate), keep)
    if hit:
        return True, f'passed: {hit[1]} at {hit[0][:8]}'
    skip, skip_why = _first_that_holds(root, _skips(root, gate), keep)
    if skip:
        return True, f'skipped by the owner at {skip[0][:8]}'
    return False, f'not passed: {why or skip_why or "no passed run started on a clean tree"}'


def gate_skip(root, gate):
    """Appends [gate] to `.cache/omc/skips/<HEAD sha>` (once); its path. Refused when the tree has changes the skip
    would not cover."""
    head = _head(root)
    ok, others = holds(root, head, gate_keep(config.load(root).paths))
    if not ok:
        raise Refused(f'the tree has changes a skip would not cover: {", ".join(others)}')
    path = os.path.join(root, SKIPS, head)
    try:
        with open(path, encoding='utf-8') as f:
            gates = f.read().split()
    except FileNotFoundError:
        gates = []
    if gate not in gates:
        _write_atomic(path, ''.join(f'{g}\n' for g in (*gates, gate)))
    return path


def _recorded(root, directory, keep, word, label, none):
    """(True, '<word> at <head>') for the newest record of [directory] that holds with [keep], else
    (False, 'not <word>: <why>'), the why naming the newest record as '<label> at <head>'."""
    found = []
    for path in glob.glob(os.path.join(root, directory, '*.json')):
        rec = _read_json(path)
        if rec and isinstance(rec.get('head'), str) and rec['head']:
            found.append(((str(rec.get('at') or ''), _mtime(path)), rec['head']))
    found.sort(key=lambda c: c[0], reverse=True)
    hit, why = _first_that_holds(root, [(head, label) for _, head in found], keep)
    if hit:
        return True, f'{word} at {hit[0][:8]}'
    return False, f'not {word}: {why or none}'


def _record(root, directory, keep, what):
    """Writes `<directory>/<HEAD sha>.json`; its path. Refused when the tree has changes the record would not
    cover."""
    head = _head(root)
    ok, others = holds(root, head, keep)
    if not ok:
        raise Refused(f'the tree has changes {what} would not cover: {", ".join(others)}')
    path = os.path.join(root, directory, f'{head}.json')
    _write_atomic(path, json.dumps({'head': head, 'at': _now()}) + '\n')
    return path


def reviewed(root):
    """(True, 'reviewed at <head>') when a review holds for this tree with review_keep, else (False, 'not reviewed:
    <why>')."""
    return _recorded(root, REVIEWED, review_keep(config.load(root).paths), 'reviewed', 'the review',
                     'no review recorded')


def record_review(root):
    """`.cache/omc/reviewed/<HEAD sha>.json`; refused when the tree has changes a review would not cover."""
    return _record(root, REVIEWED, review_keep(config.load(root).paths), 'a review')


def settled(root):
    """(True, 'settled at <head>') when a settled design holds for this tree with settled_keep, else (False, 'not
    settled: <why>')."""
    return _recorded(root, SETTLED, settled_keep(config.load(root).paths), 'settled', 'the settled design',
                     'nothing settled recorded')


def record_settled(root):
    """`.cache/omc/settled/<HEAD sha>.json`; refused when the tree has changes the record would not cover."""
    return _record(root, SETTLED, settled_keep(config.load(root).paths), 'a settled design')
