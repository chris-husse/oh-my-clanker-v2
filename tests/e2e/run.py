"""The e2e runner: discovers the scenarios, selects some, runs them in parallel and summarises the run.

    python3 -I tests/e2e/run.py [--list] [-n N] [--tag t0|live|slow] [<id>…]   run (or list) the selection
    python3 -I tests/e2e/run.py --prune [--label-run RUN]                      remove every omc2e container
    python3 -I tests/e2e/run.py --check-testbed                                image's testbed sha vs the remote's

Scenarios are the `test_<ID>_<slug>` methods of the `unittest` classes in `scenarios/test_*.py` ($OMC2E_SCENARIOS_DIR
overrides the folder); an id is a letter and a number, with a letter after it for one method of a scenario of several
(`E9a`, `E9b`); a class's `TIER` is 't0' or 'live', `SLOW = True` adds the tag `slow`. Ids match case-insensitively;
ids and `--tag` together select the ids that carry the tag; neither selects everything. Each
scenario runs in its own `unittest` runner on a thread of a pool of N (default min(4, CPUs)), its runner output in
`<artifacts>/<run-id>/<id>/unittest.log` (redacted, as is every file the runner writes). The table gives id,
PASS/FAIL/ERROR/TIMEOUT/SKIP, seconds and tokens (from the scenario's transcripts), `FLAKY` where the result differs
(pass against non-pass) from the scenario's previous run. A scenario is retried only when its method or class sets
`ATTEMPTS = n` (n > 1): a failing one runs again, in fresh containers, up to n attempts in all, each attempt's
artifacts in `<id>/attempt-<k>/`; `RETRY_ON = (<exception class>, …)` on the method or class retries only an attempt
whose every failure is one of them (`asserts.FormMiss`: a report-form miss after the behaviour passed), any other
failure is final; the table shows `PASS (k/n)` (passed on attempt k) or `FAIL (0/n)`, and `summary.json` lists every
attempt (`attempts`, with each one's `error_class`, the class of its first failure; `allowed`).
`<artifacts>/<run-id>/summary.json` holds the same. Exit 0 when every scenario passed (on any of its attempts), 1
otherwise, 2 for a bad selection. OMC2E_SKIP_AUTH_PREFLIGHT=1 skips the host auth pre-flight (the runner's tests);
each live Container still checks the login itself.
"""
import argparse
import concurrent.futures
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import unittest
from typing import NamedTuple

EH = os.path.dirname(os.path.abspath(__file__))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness import report  # noqa: E402
from harness.report import scenario_id  # noqa: E402

TIERS = ('t0', 'live')
TAGS = (*TIERS, 'slow')


class SelectionError(Exception):
    """An unknown id, a duplicate id or a bad tier."""


class Entry(NamedTuple):
    id: str
    tier: str
    slow: bool
    doc: str
    cls: type
    method: str
    attempts: int = 1  # ATTEMPTS of the method, else of the class: the runs a failing scenario gets in all
    retry_on: tuple = None  # RETRY_ON of the method, else of the class: the failures retried (None: every one)


def scenarios_dir():
    return os.environ.get('OMC2E_SCENARIOS_DIR') or os.path.join(EH, 'scenarios')


def sort_key(sid):
    """Letter, number, then the method letter (`E9` < `E9A` < `E9B` < `E10`)."""
    number = sid[1:].rstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ')
    return sid[0], int(number), sid[1 + len(number):]


def discover(directory=None):
    """Every scenario of the `test_*.py` modules in `directory`, sorted by id."""
    directory = directory or scenarios_dir()
    found = {}
    for name in sorted(os.listdir(directory)):
        if not (name.startswith('test_') and name.endswith('.py')):
            continue
        module_name = f'omc2e_scenarios_{name[:-3]}'
        spec = importlib.util.spec_from_file_location(module_name, os.path.join(directory, name))
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        for cls in vars(module).values():
            if not (isinstance(cls, type) and issubclass(cls, unittest.TestCase) and cls.__module__ == module_name):
                continue
            for method in sorted(m for m in dir(cls) if m.startswith('test_')):
                sid = scenario_id(method)
                if sid is None:
                    raise SelectionError(f'{name}: {cls.__name__}.{method} is not named test_<ID>_<slug>')
                tier = getattr(cls, 'TIER', None)
                if tier not in TIERS:
                    raise SelectionError(f'{sid}: {cls.__name__}.TIER is {tier!r}, not one of {", ".join(TIERS)}')
                if sid in found:
                    raise SelectionError(f'{sid} is defined twice ({found[sid].cls.__name__}.{found[sid].method} and '
                                         f'{cls.__name__}.{method})')
                doc = (getattr(cls, method).__doc__ or '').strip().splitlines()
                attempts = getattr(getattr(cls, method), 'ATTEMPTS', None)
                if attempts is None:
                    attempts = getattr(cls, 'ATTEMPTS', 1)
                if not (isinstance(attempts, int) and not isinstance(attempts, bool) and attempts >= 1):
                    raise SelectionError(f'{sid}: ATTEMPTS is {attempts!r}, not a whole number of at least 1')
                retry_on = getattr(getattr(cls, method), 'RETRY_ON', None) or getattr(cls, 'RETRY_ON', None)
                if retry_on is not None and not (isinstance(retry_on, tuple) and retry_on and all(
                        isinstance(x, type) and issubclass(x, BaseException) for x in retry_on)):
                    raise SelectionError(f'{sid}: RETRY_ON is {retry_on!r}, not a tuple of exception classes')
                found[sid] = Entry(sid, tier, bool(getattr(cls, 'SLOW', False)), doc[0].strip() if doc else '',
                                   cls, method, attempts, retry_on)
    return [found[k] for k in sorted(found, key=sort_key)]


def select(entries, ids=(), tag=None):
    """The entries named by `ids` (any case) that carry `tag`; all of them without ids."""
    by_id = {e.id: e for e in entries}
    wanted = {i.upper() for i in ids}
    unknown = sorted(wanted - set(by_id))
    if unknown:
        raise SelectionError(f'unknown scenario id {", ".join(unknown)} (known: {", ".join(by_id) or "none"})')
    chosen = [e for e in entries if not wanted or e.id in wanted]
    if tag == 'slow':
        return [e for e in chosen if e.slow]
    return [e for e in chosen if tag is None or e.tier == tag]


def run_one(entry, run, root):
    """Run one scenario, up to `entry.attempts` times until one attempt passes (or skips), each in its own unittest
    runner and fresh containers; its result dict (also written as result.json). With more than one attempt allowed,
    each attempt's artifacts, unittest.log and result.json are in `<id>/attempt-<k>/`. The result is the last
    attempt's: a pass when any attempt passed; `attempts` lists every attempt's result, `allowed` the limit."""
    folder = report.scenario_dir(entry.id, run, root)
    start = time.monotonic()
    attempts = []
    for k in range(1, entry.attempts + 1):
        report.set_attempt(k if entry.attempts > 1 else None)
        try:
            data = _attempt(entry, report.scenario_dir(entry.id, run, root))
        finally:
            report.set_attempt(None)
        attempts.append({'attempt': k, **{key: data[key] for key in ('result', 'seconds', 'tokens')},
                         'error_class': data['errors'][0].__name__ if data['errors'] else None})
        if data['result'] in (report.PASS, 'SKIP'):
            break
        if any(issubclass(e, report.UsageLimit) for e in data['errors']):
            break  # the account's usage limit: a retry is refused the same way
        if entry.retry_on is not None and not (data['errors'] and all(issubclass(e, entry.retry_on)
                                                                       for e in data['errors'])):
            break  # a failure RETRY_ON does not name is final
    data = {'id': entry.id, 'tier': entry.tier, 'slow': entry.slow, 'result': attempts[-1]['result'],
            'seconds': round(time.monotonic() - start, 1), 'tokens': report.tokens(folder),
            'allowed': entry.attempts, 'attempts': attempts}
    if entry.attempts > 1:
        report.write_redacted(folder / 'result.json', json.dumps(data, indent=2) + '\n')
    return data


def timeout_files(folder):
    """The `status.txt` of the attempt's containers: `<folder>/status.txt` and `<folder>/<suffix>/status.txt`, never
    those inside the copied `project-cache/` or `claude-projects/` (the project's own files)."""
    return [p for p in [folder / 'status.txt', *sorted(folder.glob('*/status.txt'))]
            if p.is_file() and not set(p.relative_to(folder).parts) & {'project-cache', 'claude-projects'}]


def _attempt(entry, folder):
    """One attempt of the scenario, its artifacts in `folder`; its result dict, written there as result.json."""
    start = time.monotonic()
    log = io.StringIO()  # tracebacks carry command output: written only through report.redact
    errors = []  # the class of each failure and error, in order (what RETRY_ON is matched against)
    try:
        res = unittest.TextTestRunner(stream=log, verbosity=2, resultclass=_classes_kept(errors)).run(
            entry.cls(entry.method))
        if res.failures:
            result = 'FAIL'
        elif res.errors:
            result = 'ERROR'
        elif res.skipped:
            result = 'SKIP'
        else:
            result = report.PASS
    except Exception as e:  # the runner itself broke
        traceback.print_exc(file=log)
        errors.append(type(e))
        result = 'ERROR'
    report.write_redacted(folder / 'unittest.log', log.getvalue())
    if any(p.read_text(encoding='utf-8').startswith('TIMEOUT') for p in timeout_files(folder)):
        result = 'TIMEOUT'
    data = {'id': entry.id, 'tier': entry.tier, 'slow': entry.slow, 'result': result,
            'seconds': round(time.monotonic() - start, 1), 'tokens': report.tokens(folder)}
    report.write_redacted(folder / 'result.json', json.dumps(data, indent=2) + '\n')
    return {**data, 'errors': errors}


def _classes_kept(errors):
    """A TextTestResult class that appends the class of every failure and error (sub-tests included) to `errors`."""
    class Result(unittest.TextTestResult):
        def addFailure(self, test, err):
            errors.append(err[0])
            super().addFailure(test, err)

        def addError(self, test, err):
            errors.append(err[0])
            super().addError(test, err)

        def addSubTest(self, test, subtest, err):
            if err is not None:
                errors.append(err[0])
            super().addSubTest(test, subtest, err)
    return Result


def prune(run=None):
    """Remove every omc2e container, or only those of the run label `run`."""
    label = f'omc2e={run}' if run else 'omc2e'
    names = subprocess.run(['docker', 'ps', '-a', '--filter', f'label={label}', '--format', '{{.Names}}'],
                           capture_output=True, text=True, check=True, timeout=60).stdout.split()
    if names:
        subprocess.run(['docker', 'rm', '-f', *names], capture_output=True, check=True, timeout=300)
    for name in names:
        print(f'removed {name}')
    print(f'{len(names)} omc2e container(s) removed')
    return 0


def check_testbed():
    from harness import image
    tag = os.environ.get('OMC2E_IMAGE') or image.compute_tag(image.main_sha(os.environ.get('TESTBED_SRC') or None))
    if not image.exists(tag):
        print(f'no image {tag}; build it with: just e2e-image', file=sys.stderr)
        return 1
    baked, remote = image.testbed_sha(tag), image.main_sha()
    print(f'image {tag} testbed {baked}')
    print(f'remote main          {remote}')
    if baked != remote:
        print('the image tests a stale testbed; rebuild with: just e2e-image --refresh-testbed', file=sys.stderr)
        return 1
    return 0


def resolve_image():
    """The run's image tag and the testbed sha it carries ('-' when it cannot be read)."""
    from harness import container, image
    tag = container.image_tag()
    os.environ['OMC2E_IMAGE'] = tag
    try:
        sha = image.testbed_sha(tag)
    except (OSError, subprocess.SubprocessError):
        sha = '-'
    return tag, sha or '-'


def uncommitted(repo):
    """The paths of `repo` with uncommitted changes (untracked included) outside tests/e2e/, as `git status` lists
    them. The container's /v2 is a copy of the working tree, so `install/`, `skills/`, `hooks/`, `instructions/` and
    the manifests run as they are on disk; `omc/` is installed from the commit."""
    try:
        out = subprocess.run(['git', 'status', '--porcelain', '--', '.', ':(exclude)tests/e2e'], cwd=repo,
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line for line in out.splitlines() if line.strip()]


def warn_uncommitted():
    dirty = uncommitted(report.REPO)
    if dirty:
        print(f'warning: uncommitted changes outside tests/e2e/ ({len(dirty)}, first: {dirty[0].strip()}): the '
              'scenarios install the COMMITTED omc/, but run install/, skills/, hooks/, instructions/ and the '
              'manifests from the working tree', file=sys.stderr)


def preflight_need(selected):
    """The minutes of token life the longest wall-clock limit the selected live scenarios can use needs. A scenario
    passes its container's limit at the call site (`self.container(branch, timeout=FLOW_TIMEOUT)`), so the longest is
    the largest int `*_TIMEOUT` constant of a selected live scenario's module (imported ones included), at least the
    default or slow limit: an early warning that may overstate; each container checks its own limit when it starts."""
    from harness import auth, container
    limits = []
    for e in selected:
        if e.tier == 'live':
            module = sys.modules.get(e.cls.__module__)
            limits += [v for k, v in vars(module).items() if k.endswith('_TIMEOUT') and type(v) is int] \
                if module else []
            limits.append(container.SLOW_TIMEOUT if e.slow else container.TIMEOUT)
    return auth.need_minutes(max(limits))


def preflight_auth(selected):
    """One host auth check before the threads start, so an expiring token is refreshed once, not per container, and
    the run fails early when no container could get a token lasting its limit; a failure is printed and each live
    scenario then fails on its own with the command to run (each container checks its own limit when it starts)."""
    if os.environ.get('OMC2E_SKIP_AUTH_PREFLIGHT') == '1':
        return
    from harness import auth
    try:
        with auth.prepare(need_minutes=preflight_need(selected)):
            pass
    except Exception as e:  # noqa: BLE001 - the messages name the fix and never a token
        print(f'auth: {e}', file=sys.stderr)


def execute(selected, n):
    run = report.new_run_id()
    os.environ['OMC2E_RUN_ID'] = run
    root = report.artifacts_root()
    tag, sha = resolve_image()
    print(f'run {run}  image {tag}  testbed main {sha}', flush=True)
    warn_uncommitted()
    if any(e.tier == 'live' for e in selected):
        preflight_auth(selected)
    started, t0 = time.time(), time.monotonic()
    pool = concurrent.futures.ThreadPoolExecutor(n)
    try:
        results = list(pool.map(lambda e: run_one(e, run, root), selected))
        pool.shutdown()
    finally:
        # Also on Ctrl-C: removing the run's containers makes the scenarios still running fail fast
        pool.shutdown(wait=False, cancel_futures=True)
        if shutil.which('docker'):
            from harness import container
            container.remove_all(run)
    previous = report.previous_results(root, run)
    for r in results:
        r['flaky'] = report.is_flaky(previous.get(r['id']), r['result']) or report.passed_late(r)
    path = report.write_summary(root, run, results, image=tag, testbed_sha=sha, started=started,
                                seconds=round(time.monotonic() - t0, 1))
    print(report.table(results))
    print(f'summary {path}')
    return 0 if all(r['result'] == report.PASS for r in results) else 1


def main(argv):
    parser = argparse.ArgumentParser(prog='run.py', description='Run the omc2 e2e scenarios.')
    parser.add_argument('--list', action='store_true', help='print id, tier, slow and summary of the selection')
    parser.add_argument('-n', type=int, default=min(4, os.cpu_count() or 1), help='scenarios run at once')
    parser.add_argument('--tag', choices=TAGS)
    parser.add_argument('--prune', action='store_true', help='remove every omc2e container (of any run) and exit')
    parser.add_argument('--label-run', metavar='RUN', help='with --prune: only the containers labelled omc2e=RUN')
    parser.add_argument('--check-testbed', action='store_true',
                        help="fail when the image's testbed sha differs from the remote main")
    parser.add_argument('ids', nargs='*', metavar='id')
    args = parser.parse_args(argv)
    if args.prune:
        return prune(args.label_run)
    if args.check_testbed:
        return check_testbed()
    if args.n < 1:
        parser.error('-n must be at least 1')
    try:
        selected = select(discover(), args.ids, args.tag)
    except SelectionError as e:
        print(f'error: {e}', file=sys.stderr)
        return 2
    if args.list:
        for e in selected:
            print(f'{e.id:4} {e.tier:4} {"slow" if e.slow else "-":4} {e.doc}'.rstrip())
        return 0
    if not selected:
        print('error: the selection is empty', file=sys.stderr)
        return 2
    try:
        return execute(selected, args.n)
    except KeyboardInterrupt:
        print('interrupted; containers of this run removed', file=sys.stderr)
        return 130


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
