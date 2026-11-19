"""Is it done (the record's "Is it done: four records and one comparison", D16): `just omc gate passed | skip`,
`reviewed [--record]` and `settled [--record]`. A record names the commit it was made at and holds for the tree of now
when everything changed since that commit (the working tree and the index against it, plus the untracked files) is
a path the record does not cover (`gate_keep`, `review_keep`, `settled_keep`, of omc/config.yaml's `paths`). A
settled design holds across the plan's commit and its ticks (`paths.plans` in `settled_keep`, as in `gate_keep`: the
record of
2026-11-18-omc-session-review-terminal-tab-names › "`/design` (changed)"), so `/design` started again after its `plan`
step skips its hardening.

The records: a gate run is the gate tool's own status file `.cache/gates/runs/<pid>.json` (docs/tools/gates.md ›
"The status file"), read, never written; a pruned one is a gate not passed. The owner's skip of a gate is
`.cache/omc/skips/<HEAD sha>`, one gate per line; a review `.cache/omc/reviewed/<HEAD sha>.json` and a settled design
`.cache/omc/settled/<HEAD sha>.json`, each `{"head": "<sha>", "at": "<iso time>"}`. Every
record is written to a temporary file and renamed, as the gate tool writes its own; a file that does not parse is
skipped, as `instance.read_status` does. The standard library only; every git call goes through repo.git."""
import datetime
import glob
import hashlib
import json
import os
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


RUNS = os.path.join('.cache', 'gates', 'runs')
SKIPS = os.path.join('.cache', 'omc', 'skips')
REVIEWED = os.path.join('.cache', 'omc', 'reviewed')
SETTLED = os.path.join('.cache', 'omc', 'settled')
GONE = 'the commit is gone'
SHOWN = 5  # the paths a miss names


def worktree_id(root):
    """The gate tool's id of the worktree at [root] (`src/tools/gates/instance.py:worktree_id`, the same one line)."""
    return hashlib.sha256(os.path.realpath(root).encode()).hexdigest()[:8]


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
    """[text] into [path] through `<path>.tmp-<pid>` and a rename, as the gate tool's `env.write_atomic`."""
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


def _runs(root, gate):
    """The gate tool's runs of [gate] in this worktree that count: full, passed, started on a clean tree, at a
    commit; newest first, as (head, 'run <pid>')."""
    me = worktree_id(root)
    found = []
    for path in glob.glob(os.path.join(root, RUNS, '*.json')):
        st = _read_json(path)
        if not st or not (st.get('stage') == gate and st.get('verdict') == 'passed' and st.get('partial') is False
                          and st.get('dirty') is False and isinstance(st.get('head'), str) and st['head']
                          and st.get('worktree_id') == me):
            continue
        pid = st.get('pid', os.path.basename(path)[:-len('.json')])
        found.append(((str(st.get('started') or ''), _mtime(path)), st['head'], f'run {pid}'))
    found.sort(key=lambda c: c[0], reverse=True)
    return [(head, what) for _, head, what in found]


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
    """(True, 'passed: run <pid> at <head>' or 'skipped by the owner at <head>') for the newest full passed clean run
    of [gate], else the newest skip of it, that holds with gate_keep; else (False, 'not passed: <why>')."""
    keep = gate_keep(config.load(root).paths)
    hit, why = _first_that_holds(root, _runs(root, gate), keep)
    if hit:
        return True, f'passed: {hit[1]} at {hit[0][:8]}'
    skip, skip_why = _first_that_holds(root, _skips(root, gate), keep)
    if skip:
        return True, f'skipped by the owner at {skip[0][:8]}'
    return False, f'not passed: {why or skip_why or "no full passed run started on a clean tree"}'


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
    at = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    _write_atomic(path, json.dumps({'head': head, 'at': at}) + '\n')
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
