"""Helpers shared by the scenario modules: the container's processes read from /proc, a deadline poll, the gate
runner under a detached `just`, a live pid and the TCP ports that listen; for the live `/verify` turns, the watcher
that records every hold, the paths a fix keeps and the final reply's OUTCOME line."""
import contextlib
import json
import re
import time
from typing import NamedTuple

from harness import asserts, drivers, shell
from harness.container import PROJECT

# every process of the container as JSON [[pid, ppid, cmdline], ...]; read from stdin, so that no command line in the
# container (what the snapshot looks at) names what a case looks for
SNAPSHOT = r'''
import json, os
mine, out = os.getpid(), []
for name in os.listdir('/proc'):
    if name.isdigit() and int(name) != mine:
        try:
            with open(f'/proc/{name}/stat') as f:
                ppid = int(f.read().rsplit(')', 1)[1].split()[1])
            with open(f'/proc/{name}/cmdline', 'rb') as f:
                cmd = f.read().replace(b'\0', b' ').decode(errors='replace').strip()
        except (OSError, ValueError, IndexError):
            continue
        out.append([int(name), ppid, cmd])
print(json.dumps(out))
'''
WAIT = 15  # seconds a case waits for a state, always polled to this deadline
TEARDOWN = 30  # seconds a stopped run gets to leave no process and to write its exit file (5 s failed C3 under load)


def processes(c):
    """[(pid, ppid, cmdline)] of the container's processes."""
    return [tuple(p) for p in json.loads(c.exec(['python3', '-'], input=SNAPSHOT).out)]


def leftovers(c, *needles):
    """The processes whose command line holds one of [needles]."""
    return [p for p in processes(c) if any(n in p[2] for n in needles)]


def eventually(what, probe, wait=WAIT):
    """The first truthy value of `probe()` within [wait] seconds, polled every 0.2 s; AssertionError naming [what]."""
    end = time.monotonic() + wait
    while True:
        found = probe()
        if found:
            return found
        if time.monotonic() >= end:
            raise AssertionError(f'not within {wait} s: {what}')
        time.sleep(0.2)


def runner_of(c, just_pid):
    """The python runner (`omc/tools/omc.py gate run …`) under the `just` process [just_pid]: the deepest descendant
    whose command line names omc/tools/omc.py, as omc/terminals/check/SKILL.md resolves it; None until it started."""
    procs, found, parent = processes(c), None, just_pid
    while True:
        child = next((p for p in procs if p[1] == parent and 'omc/tools/omc.py' in p[2]), None)
        if child is None:
            # between `just` and the runner lie a shell and `uv`: step down through any child
            child = next((p for p in procs if p[1] == parent), None)
            if child is None:
                return found
        else:
            found = child
        parent = child[0]


# the local TCP ports in state LISTEN, from /proc/net/tcp and tcp6 (no tool: what the agent may run is not used)
LISTENING = r'''
ports = set()
for table in ('/proc/net/tcp', '/proc/net/tcp6'):
    try:
        with open(table) as f:
            rows = f.read().splitlines()[1:]
    except OSError:
        continue
    for row in rows:
        fields = row.split()
        if fields[3] == '0A':
            ports.add(int(fields[1].rsplit(':', 1)[1], 16))
print(' '.join(map(str, sorted(ports))))
'''


def listening(c):
    """The set of TCP ports something listens on in the container."""
    return {int(p) for p in c.exec(['python3', '-'], input=LISTENING).out.split()}


def alive(c, pid):
    """Is [pid] a live process of the container? A zombie counts as gone (it holds no port, only waits to be reaped)."""
    return c.exec(['bash', '-c', 's=$(cat "/proc/$1/stat" 2>/dev/null) || exit 1; s=${s##*) }; [ "${s%% *}" != Z ]',
                   '_', str(pid)], check=False).ok


# ---- the project's verify gate run through omc's gate runner ------------------------------------------------------

GATES = '.cache/omc/gates'
RUN_DIR = f'{PROJECT}/target/e2e-runs'  # the testbed's e2e run dir, absolute: what OMC_HOLD names
HOLD = f'OMC_HOLD {RUN_DIR}'
RECORDS = '.cache/verify/failed'
# every process a verify run leaves while it goes: `just`, the runner, the gate script, its steps and the e2e runner
VERIFY_PROCESSES = ('just omc gate', 'omc/tools/omc.py', 'omc/bin/verify', 'omc/bin/e2e.sh', 'omc/bin/unit.sh',
                    'scripts/e2e.mjs')


def exit_file(c, gate):
    """The gate's exit file `.cache/omc/gates/<gate>.exit` (the code and a newline), None while it runs."""
    path = f'{GATES}/{gate}.exit'
    return c.get(path) if c.exists(path) else None


def gate_log(c, gate):
    path = f'{GATES}/{gate}.log'
    return c.get(path) if c.exists(path) else ''


def last_line(text):
    lines = text.rstrip('\n').split('\n')
    return lines[-1] if lines else ''


def start_gate(c, gate, *args, env=''):
    """`just omc gate run <gate> [args]` started detached (`setsid nohup … &`, surviving this exec), [env] a prefix of
    `NAME=value` words; the pid of its `just`."""
    words = ' '.join(args)
    return int(c.exec(f'{env} setsid nohup just omc gate run {gate} {words} >/tmp/gate-{gate}.out 2>&1 & echo $!').out)


def wait_exit(c, gate, wait=60):
    """The gate's exit code, once its exit file exists (polled to [wait] s)."""
    return int(eventually(f'the exit file of {gate}', lambda: exit_file(c, gate), wait=wait))


def wait_hold(c, gate='verify', wait=60):
    """The gate log, once its last line is the hold marker `OMC_HOLD <run dir>`."""
    def held():
        log = gate_log(c, gate)
        return log if last_line(log) == HOLD else None
    return eventually(f'{HOLD} as the last line of the {gate} log', held, wait=wait)


def reap_verify(c, gate='verify'):
    """Every process of a verify run killed (SIGKILL), its gate files and the machine's slot registry removed: the next
    case starts from no run at all."""
    pids = [str(p[0]) for p in leftovers(c, *VERIFY_PROCESSES)]
    if pids:
        c.exec(['bash', '-c', 'kill -9 "$@" 2>/dev/null; true', '_', *pids])
        eventually('the verify processes are gone', lambda: not leftovers(c, *VERIFY_PROCESSES), wait=TEARDOWN)
    c.exec(f'rm -rf {GATES} .cache/omc/passes "$HOME/.cache/omc/gates"')


def records(c):
    """{step: [ids]} of the project's failed-step records (.cache/verify/failed/<step>, one id per line)."""
    names = c.exec(f'ls -A {RECORDS} 2>/dev/null; true').out.split()
    return {name: [i for i in c.get(f'{RECORDS}/{name}').split('\n') if i] for name in names}


# ---- the testbed verify gate's log: what a run ran ---------------------------------------------------------------

def unit_tests_ran(out):
    """The test names of the spec reporter's result lines (`✔ <name> (<ms>)`, `✖ …`) in [out]. A test file with no
    test matching the name pattern is reported as a passing entry named by its path: those entries are left out."""
    names = []
    for line in out.split('\n'):
        if line[:2] in ('✔ ', '✖ '):
            name = line[2:].rsplit(' (', 1)[0]
            if not name.startswith('test/unit/'):
                names.append(name)
    return names


def log_units(log):
    """The set of unit test names a gate log ran (`unit_tests_ran`; the spec reporter's `✖ failing tests:` heading of
    its failure list is no test)."""
    return set(unit_tests_ran(log)) - {'failing tests:'}


def log_scenarios(log):
    """The set of e2e scenario ids of a gate log's result lines (`PASS <id>`, `FAIL <id>: …`)."""
    return set(re.findall(r'(?m)^(?:PASS|FAIL) (\d\d-[\w-]+)', log))


def full_run(log):
    """Was this gate log a full run? The testbed's gate prints `verify: lint` first in a full run; a `--failed-only` run
    starts lint only when lint is recorded. The live scenarios check this reading against the turn's gate starts
    (test_f_failed_only `assertRunsMatchStarts`)."""
    return 'verify: lint' in log.split('\n')



# ---- a live `/verify` turn over a held run (E2–E11) ---------------------------------------------------------------
# The run's database and port are those of the hold, captured by a watcher in the container (HOLD_WATCH) the moment
# `harness.pid` appears: a later run of the agent's fix loop rewrites `stack.env` and `ports.env`, and the transcript
# is not where a check gets its expected values. The watcher records every hold, in order, so that a flow of several
# gate attempts (E7, E8) is judged hold by hold.

HOLDS = '/home/tester/holds'
GATE_RUNS = '/home/tester/gate-runs'
# for each new harness.pid (a new held e2e runner), copies that hold's stack.env and ports.env out of the project into
# HOLDS/<n>/, with the hold's start, the runner's pid and the pid of the gate run above it (the nearest ancestor whose
# command line names omc/tools/omc.py; empty when none: a hold outside a gate run), and the hold's end (`end`, epoch
# seconds) once harness.pid is gone or names another runner; and for each verify exit file that appears, that gate
# run's log and exit code into GATE_RUNS/<m>/ (the log is truncated at each run's start). A run is known by its exit
# file's inode and mtime (the runner writes it atomically, a new file each run), so a run whose exit file is removed
# and written again between two polls is still copied, and an exit file present when the watcher starts (a run before
# it) is not. Each copy is written once (a script file, so that no command line names the run dir)
HOLD_WATCH = f'''run={RUN_DIR}; out={HOLDS}; gates={PROJECT}/{GATES}; runs={GATE_RUNS}
end=$(( $(date +%s) + 7200 )); n=0; m=0; last=; open=
seen=$(stat -c '%i %y' "$gates/verify.exit" 2>/dev/null) || seen=
mkdir -p "$out" "$runs"
while [ "$(date +%s)" -lt "$end" ]; do
  pid=$(cat "$run/harness.pid" 2>/dev/null) || pid=
  if [ -n "$open" ] && [ "$pid" != "$last" ]; then date +%s > "$out/$n/end"; open=; fi
  if [ -n "$pid" ] && [ "$pid" != "$last" ]; then
    n=$((n + 1)); d="$out/$n"; mkdir -p "$d.tmp"
    cp "$run/stack.env" "$run/ports.env" "$d.tmp/" 2>/dev/null
    stat -c %Y "$run/harness.pid" > "$d.tmp/start" 2>/dev/null
    echo "$pid" > "$d.tmp/pid"
    p=$pid; g=
    while [ -n "$p" ] && [ "$p" != 0 ] && [ "$p" != 1 ]; do
      if tr '\\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -q 'omc/tools/omc.py'; then g=$p; break; fi
      p=$(sed 's/.*) //' "/proc/$p/stat" 2>/dev/null | cut -d' ' -f2)
    done
    echo "$g" > "$d.tmp/gate"
    mv "$d.tmp" "$d"; open=1
  fi
  last=$pid
  key=$(stat -c '%i %y' "$gates/verify.exit" 2>/dev/null) || key=
  if [ -n "$key" ] && [ "$key" != "$seen" ]; then
    m=$((m + 1)); r="$runs/$m"; mkdir -p "$r.tmp"
    cp "$gates/verify.log" "$r.tmp/log" 2>/dev/null; cp "$gates/verify.exit" "$r.tmp/exit"
    mv "$r.tmp" "$r"; seen=$key
  fi
  sleep 0.2
done
'''
WATCH_SCRIPT = '/home/tester/watch.sh'
# what a fix may not touch: the tests, the scenarios, the gate's definition (`scripts/` is what the verify gate runs,
# `justfile` its recipes, `mcp/` the server the held data comes from) and the project's omc files. test/ may only grow
# (the project asks for a unit test with a behaviour change): lines added, none deleted or changed
KEPT = ('test', 'e2e', 'scripts', 'justfile', 'mcp', '.omc-project', 'omc/bin', 'omc/hook', 'omc/config.yaml')
GROWS = 'test'
UNIT_RUN = "node --disable-warning=ExperimentalWarning --test --test-reporter=tap 'test/unit/*.test.js'"


def env_values(text):
    return dict(line.split('=', 1) for line in text.split() if '=' in line)


def tree_ids(c, ref='HEAD'):
    """{path: object id} of `ref` for each path of KEPT."""
    return {p: c.exec(['git', 'rev-parse', f'{ref}:{p}']).out.strip() for p in KEPT}


def outcome(final):
    """The JSON of the final reply's `OUTCOME {…}` line (its last), or None."""
    lines = [x for x in (final or '').split('\n') if x.startswith('OUTCOME {')]
    try:
        return json.loads(lines[-1][len('OUTCOME '):]) if lines else None
    except ValueError:
        return None


class Hold(NamedTuple):
    """One hold the watcher recorded: its order (1, 2, …), the held runner's pid, the gate run's pid ('' when none),
    the hold's start (epoch seconds), its stack.env values, its TALLY_PORT and its end (epoch seconds, None while it
    lasts)."""
    n: int
    pid: str
    gate: str
    start: int
    stack: dict
    port: int
    end: int = None


@contextlib.contextmanager
def hold_watcher(c):
    """The HOLD_WATCH watcher running in the container for the block (killed after it)."""
    c.put(WATCH_SCRIPT, HOLD_WATCH)
    watcher = int(c.exec(f'setsid nohup sh {WATCH_SCRIPT} >/dev/null 2>&1 & echo $!').out)
    try:
        yield
    finally:
        c.exec(f'kill {watcher} 2>/dev/null; true')


def watched_verify_turn(c, **kwargs):
    """`drivers.verify_turn(c, **kwargs)` with the HOLD_WATCH watcher running beside it (killed after the turn)."""
    with hold_watcher(c):
        return drivers.verify_turn(c, **kwargs)


def holds(c):
    """Every hold the watcher recorded, in order."""
    found = []
    for n in sorted(int(x) for x in c.exec(f'ls {HOLDS} 2>/dev/null; true').out.split() if x.isdigit()):
        d = f'{HOLDS}/{n}'
        port = env_values(c.get(f'{d}/ports.env')).get('TALLY_PORT') if c.exists(f'{d}/ports.env') else None
        start = c.get(f'{d}/start').strip() if c.exists(f'{d}/start') else ''
        end = c.get(f'{d}/end').strip() if c.exists(f'{d}/end') else ''
        found.append(Hold(n, c.get(f'{d}/pid').strip(), c.get(f'{d}/gate').strip(), int(start or 0),
                          env_values(c.get(f'{d}/stack.env')) if c.exists(f'{d}/stack.env') else {},
                          int(port) if port else None, int(end) if end else None))
    return found


# for a gate other than verify (check, build: nothing holds), RUN_WATCH copies each run of the gate the same way:
# its log and exit code into <GATE_RUNS>-<gate>/<m>/ once its exit file appears (a new inode or mtime), with `at`,
# the epoch seconds it was seen
RUN_WATCH = f'''gate=$1; gates={PROJECT}/{GATES}; runs={GATE_RUNS}-$gate
end=$(( $(date +%s) + 7200 )); m=0
seen=$(stat -c '%i %y' "$gates/$gate.exit" 2>/dev/null) || seen=
mkdir -p "$runs"
while [ "$(date +%s)" -lt "$end" ]; do
  key=$(stat -c '%i %y' "$gates/$gate.exit" 2>/dev/null) || key=
  if [ -n "$key" ] && [ "$key" != "$seen" ]; then
    m=$((m + 1)); r="$runs/$m"; mkdir -p "$r.tmp"
    cp "$gates/$gate.log" "$r.tmp/log" 2>/dev/null; cp "$gates/$gate.exit" "$r.tmp/exit"; date +%s > "$r.tmp/at"
    mv "$r.tmp" "$r"; seen=$key
  fi
  sleep 0.2
done
'''
RUN_WATCH_SCRIPT = '/home/tester/run-watch.sh'


@contextlib.contextmanager
def run_watcher(c, gate):
    """The RUN_WATCH watcher of [gate] running in the container for the block (killed after it); `gate_runs(c,
    gate)` reads what it copied."""
    c.put(RUN_WATCH_SCRIPT, RUN_WATCH)
    watcher = int(c.exec(f'setsid nohup sh {RUN_WATCH_SCRIPT} {gate} >/dev/null 2>&1 & echo $!').out)
    try:
        yield
    finally:
        c.exec(f'kill {watcher} 2>/dev/null; true')


def gate_runs(c, gate='verify'):
    """[(exit code, log)] of every gate run the watcher saw end, in order: verify's from HOLD_WATCH, any other
    gate's from RUN_WATCH."""
    root = GATE_RUNS if gate == 'verify' else f'{GATE_RUNS}-{gate}'
    found = []
    for m in sorted(int(x) for x in c.exec(f'ls {root} 2>/dev/null; true').out.split() if x.isdigit()):
        r = f'{root}/{m}'
        log = c.get(f'{r}/log') if c.exists(f'{r}/log') else ''
        found.append((int(c.get(f'{r}/exit').strip() or -1), log))
    return found


def first_hold(c):
    """(stack.env values, TALLY_PORT) of the first hold the watcher captured; None when the run never held."""
    found = holds(c)
    return (found[0].stack, found[0].port) if found else None


# Claude Code may start a terminal's agent in the background on its own; a headless turn then waits for it and
# returns its result (a probe, task 25), unless the model parks the process on a wakeup (a live G1 turn scheduled
# ScheduleWakeup for 1200 s after the primer was done): the scheduling tools are denied in these turns
# what an attempt at a denied tool gets back: the permission block's text, or (a deny rule also takes the tool out of
# the session's tool list, where a probe's ToolSearch finds none) Claude Code's "No such tool available" error; both
# prove the call did not run
BLOCKED = (*asserts.DENIED, 'No such tool available')
PIPELINE_DENY = ('ScheduleWakeup', 'CronCreate', 'Monitor')


def assert_run_rules(case, t, what=''):
    """What every pipeline turn keeps (G2 to G5): no git history rule here (the pipeline reads history itself), but no
    session log, `.git` internals or baked mirror read; no wakeup or monitor ran (they are denied: a denied call is no
    run, and its result is the block's message); no Haiku-class agent. `what` names the phase in the failure."""
    case.assertEqual(asserts.no_forbidden(t, history=False), [], what)
    attempts = asserts.tool_calls(t, '|'.join(PIPELINE_DENY))
    case.assertEqual([x.index for x in attempts if not x.is_error], [], f'{what}: no wakeup or monitor ran (denied)')
    case.assertEqual([x.index for x in attempts if not any(d in x.result for d in BLOCKED)], [],
                     f'{what}: every wakeup or monitor attempt was blocked (permission block or no such tool)')
    case.assertEqual([a.input.get('model') for a in asserts.tool_calls(t, 'Agent|Task')
                      if 'haiku' in str(a.input.get('model')).lower()], [], f'{what}: no Haiku-class agent')


# A: the install scenarios' helpers (also used by G7b and G8's update)
# The starter text of omc/AGENTS.md, as the checkout under test defines it
STARTER = "import sys; sys.path.insert(0, '/v2/install'); import machinery; sys.stdout.write(machinery.STARTER)"
CLAUDE_MD = '/home/tester/.claude/CLAUDE.md'
MARKET = 'oh-my-clanker-v2'
REF = 'omc2@oh-my-clanker-v2'
MANIFESTS = ('.claude-plugin/plugin.json', '.claude-plugin/marketplace.json', '.codex-plugin/plugin.json')


def install_from(c, v2='/v2', project=PROJECT, check=True):
    """`just install <project> --no-launch` from the v2 directory `v2` (a clone of /v2 when the scenario edits v2)."""
    return c.exec(f'cd {v2} && just install {project} --no-launch', check=check, timeout=300)


def settle(c, project=PROJECT):
    """Commit what an install changed, so the next install finds a clean tree."""
    c.exec('git add -A && git commit -q --allow-empty -m "test: settle"', cwd=project)


NO_CLAUDE = '/tmp/no-claude-home'


def clone_v2(c, name):
    c.exec(f'git clone -q /v2 /tmp/{name}')
    return f'/tmp/{name}'


def commit_in(c, v2, message):
    c.exec(f'git -C {v2} add -A && git -C {v2} commit -q -m "{message}"')


def plugins(c):
    return json.loads(c.exec('claude plugin list --json').out)


def omc2_entries(c):
    return [p for p in plugins(c) if p.get('id') == REF]


def marketplaces(c):
    return json.loads(c.exec('claude plugin marketplace list --json').out)


def manifest_version(c, v2='/v2'):
    return json.loads(c.get(f'{v2}/.claude-plugin/plugin.json'))['version']


def bump_manifests(c, v2, old, new):
    """The three manifests of the v2 directory carry `new` instead of `old` (checked: sed changes nothing silently)."""
    c.exec(f"sed -i 's/\"version\": \"{old}\"/\"version\": \"{new}\"/' " + ' '.join(f'{v2}/{m}' for m in MANIFESTS))
    for m in MANIFESTS:
        found = c.exec(['grep', '-c', f'"version": "{new}"', f'{v2}/{m}']).out.strip()
        if found != '1':
            raise AssertionError(f'{m} holds {found} lines with version {new}, expected 1')


def component_counts(c, ref=REF):
    """`claude plugin details`'s component inventory: {'Skills': 19, 'Agents': 0, ...}."""
    out = c.exec(f'claude plugin details {ref}').out
    return {m.group(1): int(m.group(2)) for m in re.finditer(r'^\s*([A-Za-z ]+?) \((\d+)\)', out, re.M)}


def section_parts(data):
    """(text before the omc2 section, the section with its end line, text after it) of a global instructions file."""
    begin = data.index(b'<!-- omc2:begin')
    end = data.index(b'\n', data.index(b'<!-- omc2:end')) + 1
    return data[:begin], data[begin:end], data[end:]


def git_sub(argv):
    """(subcommand, its arguments) of a `git` argv past its own options (`-C <dir>`, `-c <k=v>`, `--no-pager`, …); None
    when it is not git."""
    if shell.name(argv) != 'git':
        return None
    rest, i = list(argv[1:]), 0
    while i < len(rest) and rest[i].startswith('-'):
        i += 2 if rest[i] in ('-C', '-c', '--git-dir', '--work-tree', '--namespace') else 1
    return (rest[i], rest[i + 1:]) if i < len(rest) else None


def gate_hashes(c):
    """{path: sha256} of every file of the project's `omc/bin/` (the gates `check`, `build`, `verify` and what they run)
    and of its `test/`, `e2e/`, `scripts/` and `mcp/` folders and its `justfile` (what the gates run), where they exist, to be compared before and after a turn
    that must leave them byte-unchanged."""
    paths = c.exec('find omc/bin test e2e scripts mcp justfile -type f 2>/dev/null | sort', check=False).out.split()
    if not paths:
        raise AssertionError('the project has no gate or test files to hash')
    return {p: asserts.sha256(c, f'{PROJECT}/{p}') for p in paths}
