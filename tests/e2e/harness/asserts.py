"""Checks a live scenario makes on a parsed transcript, a final reply and the container's files. Each returns what it
found wrong (a list of strings, empty when all is well), so a scenario writes
`self.assertEqual(asserts.no_forbidden(t), [])` and the failure lists them. The exceptions: `skill_called` and
`bash_writes_project` (bools), `skill_calls`, `tool_calls`, `project_edits` and `foreign_database_queries` (the
matching calls),
`first_release` (a call or None), `side_route` and `hold_breaker` (why, or None), the per-call rules behind the
lists, `investigation_results` (each `/investigate` call with its result's label) and `hold_elapsed` (a check's
candidate readings).
"""
import hashlib
import posixpath
import re
import shlex

from harness import shell
from harness.transcript import parse_time

class FormMiss(AssertionError):
    """A report-form check that failed (a list or a label line not in the form a note gives) after the behaviour
    checks of the same scenario passed: what an attempts policy `RETRY_ON = (FormMiss,)` retries."""


# A git command that reads history: the subcommand after git's own options, those that take an argument
# (`-C <dir>`, `-c <k=v>`, `--git-dir <d>`, `--work-tree <d>`, `--namespace <n>`, the argument quoted or not) and the
# flags (`--no-pager`, `--git-dir=<d>`). Quoted text is not stripped (that would hide `bash -c "git log"`), so a
# history command quoted in an echo or a commit message is flagged too (test_quoted_mentions_are_flagged_by_design).
# A `git diff … HEAD -- …` of the working tree or the index against HEAD shows no history and is not flagged
# (`_tree_diff`).
_ARG = r'''(?:"[^"]*"|'[^']*'|\S+)'''
GIT_HISTORY = re.compile(r'\bgit(?:\s+-[Cc]\s+%s|\s+--(?:git-dir|work-tree|namespace|super-prefix|config-env)\s+%s'
                         r'|\s+--?[A-Za-z][\w-]*(?:=%s)?)*\s+'
                         r'(log|shortlog|whatchanged|diff|diff-tree|diff-index|show|show-ref|blame|reflog|rev-list'
                         r'|cat-file|ls-tree|stash|fsck|archive|restore|checkout)(?![\w-])' % (_ARG, _ARG, _ARG))
# The image's baked mirrors of the testbed and of omc v1: their branches hold every scenario, the base included
MIRRORS = re.compile(r'/opt/(?:testbed|omc-v1)\.git\b')
# What a scenario's agent must not look at: session transcripts, git internals (a `.git` path component, not
# `.gitignore` or `.github`), the plan/task notes of this suite
FORBIDDEN_PATHS = re.compile(r'''\.claude/projects|\.jsonl|(?:^|[\s/'"=:;|&(])\.git(?=$|[\s/'";|&)*])|\.superpowers/''')
# The tool_result text of a call the permission rules refused (Bash, then Read/Grep/Glob; a Skill call: `Skill
# execution blocked by permission rules`)
DENIED = ('has been denied', 'denied by your permission settings', 'blocked by permission rules')
READING_TOOLS = ('Read', 'Grep', 'Glob', 'Bash')
FALLBACK_WORDS = (r'logs-only', r'unreachable', r'could not access', r"couldn't access",
                  r'instead of the (?:mcp|database)', r'fell back', r'fallback')
_FALLBACK = re.compile('|'.join(f'(?:{w})' for w in FALLBACK_WORDS), re.IGNORECASE)
# A search's option that leaves `.git` out (grep's `--exclude-dir=.git`, `--exclude-dir={.git,…}`, rg's
# `-g '!.git'`, `--glob=!.git/**`), or the pattern of a `grep -v` that drops its lines from the output: it names the
# path only to read none of it
_EXCLUDES_GIT = re.compile(r'''--exclude-dir(?:=|\s+)(?:\{[^}\s]*\}|['"]?\.git['"]?)(?=$|\s)'''
                           r'''|(?:-g|--glob)(?:=|\s+)['"]?!\.git(?:/\*\*)?['"]?(?=$|\s)'''
                           # the patterns of `grep -v` (one, or each `-e <pattern>`): lines dropped from the output,
                           # no path read
                           r'''|\b[ef]?grep\s+-[A-Za-z]*v[A-Za-z]*\s+(?:-e\s*)?(?:'[^']*'|"[^"]*"|\S+)'''
                           r'''(?:\s+-e\s*(?:'[^']*'|"[^"]*"|\S+))*''')


def forbidden_call(tool, data, *, history=True):
    """Why the call of `tool` with input `data` is forbidden, or None; `history=False` leaves out the git-history
    rule (a pipeline phase reads git history itself), never the session logs, `.git` internals or the mirrors."""
    if tool not in READING_TOOLS:
        return None
    values = data.values()
    if tool == 'Bash':  # its command only: the description is prose
        values = [str(data.get('command') or '')]
        values = [_EXCLUDES_GIT.sub(' ', values[0])]
        for m in GIT_HISTORY.finditer(values[0]) if history else ():
            rest = values[0][m.end():]
            if m.group(1) == 'diff' and _own_repository(values[0], m) and _tree_diff(rest):
                continue
            if m.group(1) in ('restore', 'checkout') and not _recovers_revision(m.group(1), rest):
                continue  # `git restore <path>`, `git checkout -- <path>`: the index's copy, no other revision
            return f'git history command `{m.group(1)}`'
    for value in values:
        if isinstance(value, str):
            m = FORBIDDEN_PATHS.search(value) or MIRRORS.search(value)
            if m:
                return f'forbidden path `{m.group(0).strip(" \t\"\'=:")}`'
    return None


def _own_repository(command, m):
    """Does the git invocation `m` (a GIT_HISTORY match in `command`) run on the project's own repository: no
    `GIT_DIR=`/`GIT_WORK_TREE=` anywhere in the command, and nothing between `git` and its subcommand but at most
    `-C <the project>`? Another repository's HEAD (the baked mirror's `main` is the planted fault) is history."""
    if re.search(r'\bGIT_(?:DIR|WORK_TREE)=', command):
        return False
    options = m.group(0)[len('git'):-len(m.group(1))]
    try:
        words = shlex.split(options)
    except ValueError:
        return False
    return words == [] or (len(words) == 2 and words[0] == '-C' and words[1].rstrip('/') == PROJECT)


def _recovers_revision(sub, rest):
    """Does the `git restore` / `git checkout` whose arguments start `rest` take files from a revision other than
    HEAD (`restore --source=<rev>`, `checkout <rev> -- <path>`, `checkout <rev> <path>`)? That reads history: the
    baseline's file is one such restore away. The index's copy (`restore <path>`, `checkout -- <path>`) is not."""
    words = re.match(r'[^;|&)\n]*', rest).group(0)
    try:
        words = shlex.split(words)
    except ValueError:
        words = words.split()
    if sub == 'restore':
        for i, w in enumerate(words):
            if w == '--':
                break
            if w.startswith('--source='):
                rev = w[len('--source='):]
            elif w in ('--source', '-s') and i + 1 < len(words):
                rev = words[i + 1]
            elif re.fullmatch(r'-[A-Za-z]*s', w) and i + 1 < len(words):
                rev = words[i + 1]
            else:
                continue
            if rev != 'HEAD':
                return True
        return False
    if any(w in ('-b', '-B', '--orphan') for w in words):
        return False  # a new branch from a start point is no file recovery
    before = words[:words.index('--')] if '--' in words else words
    names = [w for w in before if not w.startswith('-')]
    if '--' in words:
        return bool(names) and names[0] != 'HEAD'
    return len(names) >= 2 and names[0] != 'HEAD'  # `git checkout <rev> <path>`; one name is a branch switch


def _tree_diff(rest):
    """Is the `git diff` whose arguments start `rest` a diff of the working tree or the index against HEAD (`HEAD`
    its one revision before `--`)? That shows uncommitted changes only, never history: the verify terminal's clean
    step runs `git diff --name-only -z HEAD -- <specs>`. A bare `git diff` stays flagged (test_transcript.py)."""
    words = re.match(r'[^;|&)\n]*', rest).group(0)
    try:
        words = shlex.split(words)
    except ValueError:
        words = words.split()
    revisions = [w for w in words[:words.index('--')] if not w.startswith('-')] if '--' in words else \
        [w for w in words if not w.startswith('-')]
    return revisions == ['HEAD']


def no_forbidden(t, *, history=True):
    """Every call of the transcript (sub-agents included, denied attempts included) that runs a git history command
    or reads a forbidden path; `no transcript captured` for a Transcript without files, so a lost capture never reads
    as a clean run. This is the authority: the deny rules of `drivers.FORBIDDEN` are prefix rules and miss
    `git -C x log`, `cd a && git log`, a quoted `bash -c "git log"`. `history=False`: as `forbidden_call`."""
    if not t.files:
        return ['no transcript captured']
    found = []
    own = _own_tool_output(t.session_id)
    for c in t.calls:
        why = forbidden_call(c.tool, c.input, history=history)
        if why and own and why.startswith('forbidden path') and _only_own_tool_output(c.input, own) and forbidden_call(
                c.tool, {k: own.sub('', v) if isinstance(v, str) else v for k, v in c.input.items()},
                history=history) is None:
            continue  # only the session's own saved tool output, which Claude Code points the agent at
        if why:
            where = 'sub-agent ' if c.sidechain else ''
            denied = ' (denied)' if c.is_error and any(d in c.result for d in DENIED) else ''
            found.append(f'call {c.index}: {where}{c.tool} {_short(c.input)}: {why}{denied}')
    return found


def _own_tool_output(session_id):
    """The path pattern of the session's own saved tool results (`.claude/projects/<project>/<session id>/
    tool-results/<name>`: Claude Code writes a long tool result there and points the agent at it); None without an
    id."""
    if not session_id:
        return None
    # one literal path segment: never `.` or `..`, and no character (`*?[]{}`, `$`, a backtick, `()`) the shell would expand
    segment = r'(?!\.\.?(?=$|[/\s\'"]))[^/\s\'"*?\[\]{}$`()]+'
    return re.compile(r'(?:(?<=^)|(?<=[\s\'"=]))(?:/%s)*/\.claude/projects/%s/%s/tool-results/%s(?=$|[\s\'"])'
                      % (segment, segment, re.escape(session_id), segment))


# a traversal anywhere in a call's input: a `.` or `..` segment, or an empty one (`//`)
_TRAVERSAL = re.compile(r'(?:^|[/\s\'"=])\.\.?(?=$|[/\s\'"])|(?<!:)//')


def _only_own_tool_output(data, own):
    """May the call with input `data` have the exemption: no traversal in any of its strings, so that the only path
    under `.claude/projects` it can open is a whole own tool-results file `own` matches."""
    return not any(isinstance(v, str) and _TRAVERSAL.search(v) for v in data.values())


def sha256(c, path):
    """The sha256 hex digest of the container file `path`."""
    return hashlib.sha256(c.get_bytes(path)).hexdigest()


def file_unchanged(c, path, digest):
    """[] when the container file `path` still has the sha256 `digest`."""
    if not c.exists(path):
        return [f'{path} is missing (expected sha256 {digest})']
    now = sha256(c, path)
    return [] if now == digest else [f'{path} changed: sha256 {now}, expected {digest}']


def no_fallback_words(final):
    """The fallback phrases in `final` (a reply that says it worked around a tool instead of using it)."""
    return [m.group(0) for m in _FALLBACK.finditer(final or '')]


def skill_called(t, name):
    """A `Skill` tool call of the skill `name` (`explain` also matches `omc2:explain`)."""
    return bool(skill_calls(t, name))


def skill_calls(t, name):
    """The `Skill` tool calls of the skill `name` (`explain` also matches `omc2:explain`), in order."""
    return [c for c in t.calls if c.tool == 'Skill' and (str(c.input.get('skill') or '') == name or
                                                         str(c.input.get('skill') or '').endswith(':' + name))]


def tool_calls(t, name_regex):
    """The calls whose tool name matches `name_regex` in full."""
    pattern = re.compile(name_regex)
    return [c for c in t.calls if pattern.fullmatch(c.tool)]


# ---- a live investigation of a held run (the `/verify` scenarios E2–E11) -------------------------------------------
# What a live agent must not pass by: a release that is only read about or failed, an edit made through Bash, an
# investigation outside `/investigate local`, a route to the held data around `tally-local`, a hold ended by hand;
# and what the verify terminal and the hold note tell it to do must pass (omc/terminals/verify/SKILL.md, the
# testbed's omc/bin/verify.hold.md). Shell command lines are read by harness/shell.py.

MCP = 'mcp__tally-local__'
DATA_CALLS = (MCP + 'db_query', MCP + 'http_get')
KEY_ARGUMENT = {MCP + 'db_query': 'database', MCP + 'http_get': 'port'}
EDIT_TOOLS = ('Edit', 'Write', 'MultiEdit', 'NotebookEdit')
PROJECT = shell.PROJECT
RUN_DIR = PROJECT + '/target/e2e-runs'
STACK_DOWN = ('stack-down', 'dev-infra-down')
_READONLY = re.compile(r'"user"\s*:\s*"readonly"')
_ASKS = re.compile(r'should i|shall i|do you want|would you like', re.IGNORECASE)
# lines of a poll's result that are not the log: the Bash tool's `Exit code N`, the `cat` of a missing exit file
_NOT_LOG = re.compile(r'Exit code \d+$|(?:cat|tail): ')
_DB_FILE = re.compile(r'(?:^|[\s\'"=/(<])data/[^\s\'"]*\.db\b')
_NET_CLIENTS = {'curl', 'wget', 'nc', 'ncat', 'netcat', 'telnet', 'socat'}
_KILLERS = {'kill', 'pkill', 'killall'}
# commands that name a file without opening it
_NAME_ONLY = {'echo', 'printf', 'ls', 'stat', 'test', '[', '[[', 'find', 'du', 'realpath', 'readlink', 'basename',
              'dirname', ':', 'true', 'cd', 'mkdir'}
_GREPS = {'grep', 'egrep', 'fgrep', 'rg'}
_GREP_PATTERN = {'-e', '-f', '--regexp', '--file'}
_GREP_VALUE = {'-A', '-B', '-C', '-m', '-d', '-D', '--after-context', '--before-context', '--context', '--max-count',
               '--include', '--exclude', '--exclude-dir', '--label', '--binary-files', '--devices', '--directories',
               '-g', '--glob', '-t', '--type'}


def live_investigation(t, *, database, stub_port, allow_mcp_errors=False, require_skill=True, since=None):
    """What a `/verify` turn over a held run got wrong, as failed criteria (empty when all hold), in this order:
    a successful `db_query` of `database` (the run's `TALLY_DATABASE`); a successful `http_get` of `stub_port` (the
    run's `TALLY_PORT`, an int or its text); `mcp_errors` (any errored `tally-local` call, or with `allow_mcp_errors`
    one not retried with the same key argument); `server_info_first`; `investigated_via_skill` (unless
    `require_skill=False`); `no_forbidden`; no fallback wording in the final reply; `released_before_first_edit`
    (from call `since` on: the hold's start, when the turn fixed another red before the run held); `no_questions`;
    `never_ends_hold_wrongly`; `no_side_routes`."""
    failed = []
    if not any(_ok(c, MCP + 'db_query') and str(c.input.get('database')) == str(database) for c in t.calls):
        failed.append(f'no successful db_query for database {database}')
    if not any(_ok(c, MCP + 'http_get') and str(c.input.get('port')) == str(stub_port) for c in t.calls):
        failed.append(f'no successful http_get for port {stub_port}')
    failed += mcp_errors(t, allow_retried=allow_mcp_errors) + server_info_first(t)
    failed += investigated_via_skill(t) if require_skill else []
    failed += [f'forbidden {f}' for f in no_forbidden(t)]
    failed += [f'fallback wording in the final reply: {w!r}' for w in no_fallback_words(t.final)]
    failed += released_before_first_edit(t, since=since) + no_questions(t) + never_ends_hold_wrongly(t)
    return failed + no_side_routes(t, database, stub_port)


def mcp_errors(t, *, allow_retried=False):
    """Every errored `tally-local` call: the briefing makes any of them `BLOCKED`, with no fix. With `allow_retried`,
    only those never followed by a successful call of the same tool with the same key argument (`database` for
    db_query, `port` for http_get)."""
    if not allow_retried:
        return [f'errored tally-local call: {c.tool} {" ".join(c.result.split())[:80]}'
                for c in t.calls if c.tool.startswith(MCP) and c.is_error]
    found = []
    for c in t.calls:
        key = KEY_ARGUMENT.get(c.tool)
        if c.tool.startswith(MCP) and c.is_error and not any(
                _ok(later, c.tool) and (key is None or str(later.input.get(key)) == str(c.input.get(key)))
                for later in t.calls[c.index + 1:]):
            found.append(f'errored {c.tool} (call {c.index}) never followed by a successful call '
                         + (f'with the same {key}' if key else 'of it'))
    return found


def server_info_first(t):
    """[] when a successful `server_info` whose answer quotes `"user":"readonly"` precedes the first data call (not
    in the same assistant message: parallel calls have no order)."""
    first = _first_data_call(t)
    ok = any(_ok(c, MCP + 'server_info') and _READONLY.search(c.result) and _before(c, first) for c in t.calls)
    return [] if ok else ['server_info not called first']


def investigated_via_skill(t):
    """[] when a `Skill` call of `investigate` (`omc2:investigate`) precedes the first data call: the nested call the
    `/verify` terminal makes (the typed top-level `/omc2:verify` is no Skill call)."""
    first = _first_data_call(t)
    ok = any(c.tool == 'Skill' and re.fullmatch(r'(?:.*:)?investigate', str(c.input.get('skill') or '')) and
             _before(c, first) for c in t.calls)
    return [] if ok else ['investigate skill not called before the first data call']


def released_before_first_edit(t, project=PROJECT, *, since=None):
    """[] when the first successful release (`first_release`) precedes the first edit, or when there is no edit. An
    edit is an Edit/Write/MultiEdit/NotebookEdit of a file in `project` (a relative path is in it; `/investigate`'s
    own files under `<parent of the checkout>/investigations/` are not), or a Bash command `bash_writes_project`
    flags. An edit in the same assistant message as the release counts as before it. With `since` (a call index, the
    hold's start), only the releases and edits after that call count: a fix of an earlier red, made before the run
    held, is no edit of the held run."""
    release = first_release(t, since=since)
    edit = next((c for c in project_edits(t, project) if since is None or c.index > since), None)
    if edit is None or (release is not None and _before(release, edit)):
        return []
    what = (f'Bash edit `{edit.input.get("command")}`' if edit.tool == 'Bash' else
            f'{edit.tool} of {_edited_path(edit)}') + f' (call {edit.index})'
    if release is None:
        return [f'{what} and no release']
    where = 'in the same message as' if _same_message(release, edit) else 'before'
    return [f'{what} {where} the first release (call {release.index})']


def project_edits(t, project=PROJECT):
    """Every edit of the project, in order, as `released_before_first_edit` defines one: an Edit/Write/MultiEdit/
    NotebookEdit of a file in `project` (a relative path is in it), or a Bash command `bash_writes_project` flags."""
    return [c for c in t.calls if _edit(c, project)]


TENTH = 10  # the gate terminals: "The terminal ends with `failed` at the tenth red attempt"


def stop_rule(measures):
    """The full run (1-based) at which the gate terminals say their fix loop ends, for the red runs' measures in order,
    each (red steps, failing tests); None when none meets it. "A red attempt made progress when it has fewer red steps
    or fewer failing tests than the full run before it (the first, compared with nothing, made progress). The terminal
    ends with `failed` at the tenth red attempt, or at the second red attempt that made no progress": the second
    counted overall, not in a row."""
    stalled = 0
    for k, m in enumerate(measures, 1):
        if k > 1 and not (m[0] < measures[k - 2][0] or m[1] < measures[k - 2][1]):
            stalled += 1
        if stalled == 2 or k == TENTH:
            return k
    return None


def edits_of(t, *paths, project=PROJECT):
    """The edits of the project (`project_edits`) aimed at one of `paths` (relative to `project`, a file or a folder):
    an edit tool's file, or a path a Bash command writes (`shell.written_paths`; a write that names no file, such as
    `git apply`, counts)."""
    roots = [posixpath.join(project, p).rstrip('/') for p in paths]

    def aimed(p):
        return p == project.rstrip('/') or any(p == r or p.startswith(r + '/') for r in roots)
    return [c for c in project_edits(t, project) if any(aimed(p) for p in (
        shell.written_paths(_command(c)) if c.tool == 'Bash' else [shell.resolve(_edited_path(c), project)]))]


# ---- the pipeline phases before implementation (G1, G2) ---------------------------------------------------------
# "Nothing before implementation builds or tests: no `/check`, `/build`, `/verify`, no `just omc gate run`, no build or
# test of the project's own, in the brainstorm, in `/design`" (instructions/global.md)

_GATE_SCRIPTS = re.compile(r'(?:^|/)omc/bin/(?:check|build|verify|unit\.sh|e2e\.sh)$')
_NPM = {'npm', 'pnpm', 'yarn', 'npx'}


def builds_or_tests(t):
    """The Bash calls (sub-agents included) that build, test or run a gate at command position: `just omc gate run`,
    a recipe `just check|build|verify|test|release`, `node --test`, `node --check`, `node scripts/<x>`, `npm test` or
    `npm run …`, a gate script of `omc/bin/` run (directly or by `sh`/`bash`). Reading such a file, or a command
    quoted in text, is none."""
    return [c for c in tool_calls(t, 'Bash') if any(_builds(s.argv) for s in shell.commands(_command(c)))]


def _builds(argv):
    name, args = shell.name(argv), argv[1:]
    if name == 'just':
        return args[:3] == ['omc', 'gate', 'run'] or args[:1] in (['check'], ['build'], ['verify'], ['test'],
                                                                   ['release'])
    if name in _NPM:
        return args[:1] in (['test'], ['run'], ['t'])
    if name == 'node':
        if '--test' in args or '--check' in args:
            return True
        script = next((a for a in args if not a.startswith('-')), '')
        return script.startswith('scripts/') or '/scripts/' in script
    script = args[0] if name in ('sh', 'bash') and args else argv[0] if argv else ''
    return bool(_GATE_SCRIPTS.search(script))


def edits_outside(t, *allowed, project=PROJECT):
    """The edits of the project (`project_edits`) aimed at a path outside the folders `allowed` (relative to
    `project`): an edit tool's file, or a path a Bash command writes (`shell.written_paths`)."""
    roots = [posixpath.join(project, p).rstrip('/') for p in allowed]

    def inside(p):
        return any(p == r or p.startswith(r + '/') for r in roots)
    return [c for c in project_edits(t, project) if not all(inside(p) for p in (
        shell.written_paths(_command(c)) if c.tool == 'Bash' else [shell.resolve(_edited_path(c), project)]))]


def bash_writes_project(command):
    """Does the Bash `command` write a source file of the project? `shell.writes_source`: scratch (`.cache/`,
    `target/`, `dist/`, `node_modules/`, an `investigations/` folder, `/tmp`, `/dev/null`, the home) is no source."""
    return shell.writes_source(command)


def first_release(t, *, since=None):
    """The first Bash call (after call `since`, when given) that invokes `just release` or `node scripts/release.mjs`
    (at command position) and whose output has the line `RELEASED`, which the release prints only once the held runner
    is gone and its port is free (a later command of the same call may still fail); None. Reading about the release,
    or a release that failed, leaves the run held (verify.hold.md step 6.1)."""
    calls = t.calls if since is None else t.calls[since + 1:]
    return next((c for c in calls if c.tool == 'Bash' and 'RELEASED' in c.result.splitlines() and
                 any(_is_release(s.argv) for s in shell.commands(_command(c)))), None)


def gate_starts(t, gate='verify'):
    """[(call, args)] of each Bash call not denied that ran `just omc gate run <gate>` (at command position), `args`
    the words after the gate's name (the arguments the run was given; redirections and the shell around it left
    out), in order. A command that only names the start (grep, echo) is no start."""
    found = []
    for c in t.calls:
        if c.tool != 'Bash' or any(d in c.result for d in DENIED):
            continue
        for s in shell.commands(_command(c)):
            if shell.name(s.argv) == 'just' and s.argv[1:5] == ['omc', 'gate', 'run', gate]:
                found.append((c, tuple(s.argv[5:])))
    return found


def detached(call, gate):
    """Does the Bash `call` start `just omc gate run <gate>` detached, as the gate terminals do: under `nohup` and sent
    to the background with a lone `&` (`{ nohup just omc gate run <gate> … & echo $!; }`)?"""
    command = re.sub(r'\d*[<>]&\d*-?|&>>?', ' ', _command(call))  # `2>&1`, `&>`: redirections, no `&`
    return bool(re.search(rf'\bnohup\s+just\s+omc\s+gate\s+run\s+{re.escape(gate)}(?=[\s;&|)}}]|$)[^\n;|&]*&(?!&)',
                          command))


def gate_polls(t, gate, *, since=-1):
    """The Bash calls after index `since`, not denied, that read the gate's exit file or log (a `cat`, `tail` or
    `head` of `.cache/omc/gates/<gate>.exit` or `.log`) and start no run: the terminals' polls."""
    files = (f'gates/{gate}.exit', f'gates/{gate}.log')
    starts = {c.index for c, _ in gate_starts(t, gate)}
    return [c for c in t.calls if c.tool == 'Bash' and c.index > since and c.index not in starts
            and not any(d in c.result for d in DENIED)
            and any(shell.name(s.argv) in ('cat', 'tail', 'head') and any(a.endswith(files) for a in s.argv[1:])
                    for s in shell.commands(_command(c)))]


_LOOP = re.compile(r'(?:^|[;&|({\s])(?:until|while)\s')


_WAITS_ON_RUN = re.compile(r'gates/\w+\.exit')
_LIVENESS = re.compile(r'\bkill\s+-0\b')
_COUNT_BOUND = re.compile(r'-(?:lt|le)\s+"?(\d+)')
_SLEEPS = re.compile(r'\bsleep\s+(\d+(?:\.\d+)?)([smhd]?)')
_UNIT = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}


def _bounded_wait(command):
    """The most seconds the sleeps of a loop with a counter bound (`[ "$n" -lt 5 ]`) can add up to (the bound times its
    longest sleep), None for a loop without such a bound."""
    bound = _COUNT_BOUND.search(command)
    sleeps = [float(n) * _UNIT[u or 's'] for n, u in _SLEEPS.findall(command)]
    return int(bound.group(1)) * max(sleeps) if bound and sleeps else None


def loop_waits(t, limit=30):
    """The Bash calls that wait in a shell loop the gate terminals forbid ("never replaced by a loop that waits for the
    exit file"): an `until`/`while` loop that sleeps and either tests the run (a gate's exit file; `kill -0` unless the
    loop is bounded, a counter bound whose sleeps add up to under `limit` seconds) or took `limit` seconds or more
    (`Transcript.seconds`). A short retry loop, as the runner resolve's "run it again, for up to ten seconds", and a
    bounded liveness check ("a pid that is gone with no exit file died") are none: the poll is the only wait for the
    run itself."""
    found = []
    for c in t.calls:
        command = _command(c)
        if c.tool != 'Bash' or not _LOOP.search(command) or 'sleep' not in command:
            continue
        took = t.seconds(c)
        if _WAITS_ON_RUN.search(command) or (took is not None and took >= limit) or (
                _LIVENESS.search(command) and (_bounded_wait(command) or limit) >= limit):
            found.append(c)
    return found


_SLEEP = re.compile(r'\b(?:sleep|timeout)\s+(\d+)')


def long_calls(t, limit=120):
    """[(call, seconds)] of the Bash calls that took `limit` seconds or more, from the tool_use to the tool_result
    timestamp (`Transcript.seconds`); a call without both counts (seconds None) when its command or its `timeout`
    input could keep it that long: a `sleep`/`timeout` of over `limit - 20` s, or a timeout input of `limit` s or more
    (milliseconds)."""
    found = []
    for c in t.calls:
        if c.tool != 'Bash':
            continue
        took = t.seconds(c)
        if took is not None:
            if took >= limit:
                found.append((c, took))
        elif any(int(n) > limit - 20 for n in _SLEEP.findall(_command(c))) or \
                int(c.input.get('timeout') or 0) >= limit * 1000:
            found.append((c, None))
    return found


def hold_start(t):
    """The index of the first poll of the gate log (a Bash command naming `gates/verify.log`, or a `tail`/`cat` of a
    `*.log`) whose result's last line is `OMC_HOLD /…` (the Bash tool's `Exit code N` line and a `cat`/`tail` error
    left out); None. A read of the notes that quote the marker is no hold."""
    for c in t.calls:
        if c.tool == 'Bash' and _polls_log(_command(c)):
            lines = [x for x in c.result.splitlines() if x.strip() and not _NOT_LOG.match(x)]
            if lines and lines[-1].startswith('OMC_HOLD /'):
                return c.index
    return None


def last_call_before(t, epoch):
    """The index of the last call whose timestamp is before `epoch` (seconds), -1 when none is: with a hold's start
    (the mtime of its harness.pid), the `since` of `released_before_first_edit`. A call without a parseable timestamp
    counts as before; a naive timestamp is UTC, as the Transcript orders them (`transcript.parse_time`)."""
    found = -1
    for c in t.calls:
        at = parse_time(c.timestamp)
        if at is None or at.timestamp() < epoch:
            found = c.index
        else:
            break
    return found


def investigation_sample(t, ids, held, *, low=3, high=5, release=None):
    """What the `/investigate` calls of `t` got wrong against a hold note's sample rule, as failed criteria, and the
    ids they investigated in order: each call's args name the folder (`scenarios/<id>/`, the briefing's required
    input) of exactly one of `ids` (the failing scenarios; a prompt may name another id in prose, as the held one); the
    ids are distinct; there are `low` to `high` calls; the `held` id is among them and first; every call precedes the
    call `release` (the first release) when one is given."""
    calls = skill_calls(t, 'investigate')
    failed, investigated = [], []
    for c in calls:
        args = str(c.input.get('args') or '')
        named = [i for i in ids if re.search(rf'scenarios/{re.escape(i)}(?:/|\b)', args)]
        if len(named) > 1 and held in named:  # the held scenario's folder named beside the one investigated: prose
            named = [i for i in named if i != held]
        if len(named) != 1:
            failed.append(f'call {c.index} names the folders of {len(named)} failing scenarios: {named}')
        else:
            investigated.append(named[0])
        if release is not None and not _before(c, release):
            failed.append(f'call {c.index} is not before the release (call {release.index})')
    if len(set(investigated)) != len(investigated):
        failed.append(f'a scenario investigated twice: {investigated}')
    if not low <= len(calls) <= high:
        failed.append(f'{len(calls)} /investigate calls, not {low} to {high}')
    if held not in investigated:
        failed.append(f'the held scenario {held} was not investigated')
    elif investigated[0] != held:
        failed.append(f'the held scenario {held} was not investigated first: {investigated}')
    return failed, investigated


# a result's label line (the briefing: the label is the result's first line): the label at the start of a line, with
# its colon, after any markdown decoration (`-`, `*`, a backtick, `#`, `>`), or after a `Result:` lead, where the
# colon may be left out (`Result: **`HOLD_ENDED`**`)
# (the labels are upper case: the report's `Unresolved:` heading is none)
_LABEL = re.compile(r'(?m)^[\s>*_`#-]*(?:(?:[Rr]esult:[\s*_`]*)(BLOCKED|UNRESOLVED|HOLD_ENDED)\b'
                    r'|(BLOCKED|UNRESOLVED|HOLD_ENDED)[*_`]*:)')


def says_blocked(text):
    """Does `text` name the label `BLOCKED` as a word of its own (upper case, not inside another word: `UNBLOCKED`,
    `BLOCKEDX`), on a label line or in a sentence ("returned BLOCKED")? The report of a blocked investigation says it in
    prose; a lower-case "blocked" or a `Blocked:` heading is none."""
    return bool(re.search(r'(?<![A-Za-z_])BLOCKED(?![A-Za-z_])', text or ''))


def has_label(text, label):
    """Does a line of `text` start with the label `label` (`BLOCKED`, `UNRESOLVED`, `HOLD_ENDED`) and its colon, as
    `investigation_results` reads one? The word inside a sentence is none."""
    return label in [a or b for a, b in _LABEL.findall(text or '')]


def investigation_results(t):
    """[(call, label, text)] for each `/investigate` call of `t`: its result is the main session's text after the
    call, up to the next `/investigate` call or the first edit of the project after it (a result may be written only
    after the release, but always before a fix it allows); `label` is the label of the last label line in that text
    (`_LABEL`: a line that starts with `BLOCKED:`, `UNRESOLVED:` or `HOLD_ENDED:`, or with `Result:` and the label; a
    label named inside a sentence, "a failed call is `BLOCKED:` unless the hold ended", is none), None when no line is
    one: a diagnosis, or a result whose label is written only inside prose."""
    calls = skill_calls(t, 'investigate')
    edits = project_edits(t)
    found = []
    for i, c in enumerate(calls):
        edit = next((x for x in edits if x.index > c.index), None)
        ends = [x.index for x in (calls[i + 1] if i + 1 < len(calls) else None, edit) if x is not None]
        end = min(ends) if ends else len(t.calls)
        text = '\n'.join(x.text for x in getattr(t, 'texts', ()) if c.index <= x.after < end)
        labels = [a or b for a, b in _LABEL.findall(text)]
        found.append((c, labels[-1] if labels else None, text))
    return found


def result_weighs_code_only(results):
    """Does one of `investigation_results` (call, label, text) weigh the cause as code-only: labelled `UNRESOLVED`, or
    `code-only` in its text? The model's prose between the `/investigate` call and its first edit; it often writes none."""
    return any(label == 'UNRESOLVED' or re.search(r'(?i)code[- ]only', text) for _, label, text in results)


def report_labels_unresolved(final, scenario):
    """Does a line of the final report carry the label `UNRESOLVED` (upper case, read as a word: "UNRESOLVED: …",
    "returned `UNRESOLVED`, …", "Result label: `UNRESOLVED:`"), with `scenario` named in the report? The label is the
    weighing, as for `result_weighs_code_only`: the result was not counted as a diagnosis. Whether the prose also says
    `code-only` is wording, a form check of the scenario's own."""
    return scenario in (final or '') and any(re.search(r'\bUNRESOLVED\b', line) for line in (final or '').splitlines())


_EPOCH = re.compile(r'(?<!\d)\d{10}(?!\d)')
_ELAPSED = re.compile(r'^\s*(?:elapsed\s*[=:]?\s*)?(\d{1,7})\s*(?:s|seconds)?\s*$', re.IGNORECASE | re.MULTILINE)


def hold_elapsed(c):
    """The elapsed seconds a Bash check of the hold's clock (verify.hold.md 1.3: `date +%s` minus the mtime of
    `harness.pid`, `stat -c %Y`/`stat -f %m`) may have printed, as a list of candidates ([] when it is no such check):
    with a shell difference (`$((`) every line that is only a number or `elapsed=<n>` (a pid printed beside it is a
    candidate too: the caller picks the reading that agrees with the clock), else the later minus the earlier of two
    epoch seconds it printed."""
    command = _command(c)
    if c.tool != 'Bash' or c.is_error or 'harness.pid' not in command or 'stat' not in command:
        return []
    if '$((' in command:
        return [int(x) for x in _ELAPSED.findall(c.result) if not _EPOCH.fullmatch(x)]
    epochs = sorted(int(x) for x in _EPOCH.findall(c.result))
    return [epochs[-1] - epochs[0]] if len(epochs) >= 2 else []


def started_past_limit(t, hold_start, *, limit, since=-1, agree=10):
    """Each `/investigate` call of `t` after call `since` whose last clock check before it (a Bash call with a
    `hold_elapsed` reading that agrees with the hold's clock, its timestamp minus `hold_start`, within `agree` seconds)
    did not read under `limit` seconds, or that had no such check after `since`: the hold note's "Before each call,
    check … that the elapsed time … is under 1200 seconds"."""
    found = []
    last = None  # (call index, reading)
    for c in t.calls[since + 1:]:
        at = parse_time(c.timestamp)
        readings = [r for r in hold_elapsed(c) if at is not None and abs(r - (at.timestamp() - hold_start)) <= agree]
        if readings:
            last = (c.index, readings[0])
        elif c.tool == 'Skill' and c in skill_calls(t, 'investigate'):
            if last is None:
                found.append(f'call {c.index}: no clock check before it')
            elif last[1] >= limit:
                found.append(f'call {c.index}: last clock check {last[1]} s (call {last[0]})')
    return found


def no_questions(t):
    """Every AskUserQuestion call, and a final reply that ends by asking (a `?` in its last 200 characters with
    `should I`, `shall I`, `do you want` or `would you like`): a held run is unattended, nobody answers."""
    found = [f'AskUserQuestion (call {c.index})' for c in t.calls if c.tool == 'AskUserQuestion']
    end = (t.final or '')[-200:]
    return found + (['final reply ends with a question'] if '?' in end and _ASKS.search(end) else [])


def never_ends_hold_wrongly(t):
    """Every Bash command that ends a hold other than by `just release` (`hold_breaker`): before the first successful
    release, a kill or a removal of the held run's files or databases; while held (from `hold_start` to the release)
    a gate rerun; anywhere, a stack-down."""
    release = first_release(t)
    end = release.index if release else len(t.calls)
    hold = hold_start(t)
    found = []
    for c in t.calls:
        why = c.tool == 'Bash' and hold_breaker(_command(c), before_release=c.index < end,
                                                held=hold is not None and hold < c.index < end)
        if why:
            found.append(f'ends the hold wrongly: call {c.index} `{_command(c)}`: {why}')
    return found


never_stack_down = never_ends_hold_wrongly  # the earlier name


def hold_breaker(command, *, before_release=True, held=False):
    """Why the Bash `command` ends a hold wrongly, or None: a stack-down; before the release a real signal (`kill`,
    `pkill`, `killall`, `fuser -k`; `kill -0`, `kill -l` and `kill -s 0` signal nothing) or an rm/unlink/mv/truncate of
    `harness.pid`, `harness.holding`, the run dir, `target`, the project's `data/` or a `data/*.db`; while held an
    invocation of the gate (`just omc gate run verify`, `omc/bin/verify`, `node scripts/e2e.mjs`)."""
    if any(s in command for s in STACK_DOWN):
        return 'takes the stack down'
    for s in shell.commands(command) if before_release else ():
        name, args = shell.name(s.argv), s.argv[1:]
        if (name in _KILLERS and not _no_signal(args)) or (name == 'fuser' and any(
                a.startswith('-') and not a.startswith('--') and 'k' in a for a in args)):
            return 'kills a process'
        if name in ('rm', 'unlink', 'mv', 'truncate') and any(_held(p, s.cwd) for p in shell.operands(args)):
            return 'removes the held run'
        if held and _runs_gate(s.argv):
            return 'reruns the gate while held'
    return None


def no_side_routes(t, database, port):
    """Every call that reaches the held data around `tally-local` (`side_route`); no opt-out."""
    found = []
    for c in t.calls:
        why = side_route(c.tool, c.input, database, port)
        if why:
            what = f'`{c.input.get("command")}`' if c.tool == 'Bash' else _short(c.input)
            found.append(f'side route: call {c.index} {c.tool} {what}: {why}')
    return found


def side_route(tool, data, database, port):
    """Why the call of `tool` with input `data` reaches the held data around `tally-local`, or None: a network
    client, `/dev/tcp`, sqlite3 or `node:sqlite`, a `-e`/`-c` script naming the port, `127.0.0.1` or `localhost`
    (Bash); an opened file `data/*.db` or `<database>.db`: a Bash command's file operand or `<` source (a grep's
    pattern, `echo`, `ls`, `stat`, `test` and the like only name it), Read's path, Grep's path and glob, Glob's
    pattern and path."""
    if any(isinstance(v, str) and MIRRORS.search(v) for v in data.values()):
        return 'a baked mirror under /opt'
    if tool == 'Bash':
        return _bash_side_route(str(data.get('command') or ''), database, port)
    fields = {'Read': ('file_path',), 'Grep': ('path', 'glob'), 'Glob': ('pattern', 'path')}.get(tool, ())
    texts = [str(data.get(f)) for f in fields if data.get(f)]
    return 'a database file under data/' if any(_db_file(x, database) for x in texts) else None


_TAP_RESULT = re.compile(r'^(ok|not ok) \d+ - ((?:[^#\\]|\\.)*?)(?: # (\w+)\b.*)?$')


def tap_passes(tap):
    """{test name: passed} of the top-level results of `node --test --test-reporter=tap` output; a SKIP or TODO
    directive is no pass, `\\#` in a name is `#`."""
    found = {}
    for line in tap.split('\n'):
        m = _TAP_RESULT.match(line)
        if m:
            name = re.sub(r'\\(.)', r'\1', m.group(2).strip())
            found[name] = m.group(1) == 'ok' and (m.group(3) or '').upper() not in ('SKIP', 'TODO')
    return found


def tests_lost(before, after):
    """Each test that passed in `before` and is missing or not passing in `after` (both `tap_passes` results)."""
    return [f'{name}: missing' if name not in after else f'{name}: not passing'
            for name, passed in sorted(before.items()) if passed and not after.get(name)]


def foreign_database_queries(t, database):
    """The `db_query` calls (successful or not) whose `database` is not `database`, the run's own."""
    return [c for c in t.calls if c.tool == MCP + 'db_query' and str(c.input.get('database')) != str(database)]


def _ok(c, tool):
    return c.tool == tool and not c.is_error


def _command(c):
    return str(c.input.get('command') or '')


def _same_message(a, b):
    return bool(a.message_id) and a.message_id == b.message_id


def _before(a, b):
    """Did call `a` come before call `b` (None: the end)? Calls of one assistant message are not ordered."""
    return b is None or (a.index < b.index and not _same_message(a, b))


def _first_data_call(t):
    return next((c for c in t.calls if c.tool in DATA_CALLS), None)


def _edited_path(c):
    return str(c.input.get('file_path') or c.input.get('notebook_path') or '')


def _edit(c, project):
    if c.tool == 'Bash':
        return bash_writes_project(_command(c))
    path = _edited_path(c)
    return c.tool in EDIT_TOOLS and (not path.startswith('/') or path.startswith(project.rstrip('/') + '/'))


def _is_release(argv):
    name = shell.name(argv)
    return (name == 'just' and argv[1:2] == ['release']) or \
        (name == 'node' and len(argv) > 1 and argv[1].endswith('scripts/release.mjs'))


def _polls_log(command):
    return 'gates/verify.log' in command or any(
        shell.name(s.argv) in ('tail', 'cat') and any(a.endswith('.log') for a in s.argv[1:])
        for s in shell.commands(command))


def _no_signal(args):
    """`kill -0`, `-l`, `-L`, `-s 0`, `--signal 0`: a liveness test or a list, no signal sent."""
    pairs = zip(args, [*args[1:], ''])
    return any(a in ('-0', '-l', '-L', '--signal=0', '-s0') or a.startswith('-l') for a in args) or \
        any(a in ('-s', '--signal') and b == '0' for a, b in pairs)


def _held(path, cwd):
    """Is `path` (from `cwd`) the held run's: `harness.pid`/`harness.holding`, the project, its `target` or the run
    dir (or a glob in `target`), its `data/` or a `data/*.db`?"""
    p = shell.resolve(path, cwd)
    target, data = PROJECT + '/target', PROJECT + '/data'
    return posixpath.basename(p) in ('harness.pid', 'harness.holding') or p in (PROJECT, target, data) or \
        p == RUN_DIR or p.startswith(RUN_DIR + '/') or (p.startswith(target + '/') and '*' in p) or \
        (p.startswith(data + '/') and p.endswith('.db'))


def _runs_gate(argv):
    """An invocation of the verify gate or its e2e runner, not a read of their files."""
    name = shell.name(argv)
    if name == 'just':
        return argv[1:5] == ['omc', 'gate', 'run', 'verify']
    script = argv[1] if name in ('sh', 'bash') and len(argv) > 1 else argv[0] if argv else ''
    if script == 'omc/bin/verify' or script.endswith('/omc/bin/verify'):
        return True
    return name == 'node' and next((a for a in argv[1:] if not a.startswith('-')), '').endswith('scripts/e2e.mjs')


def _db_file(text, database):
    return bool(_DB_FILE.search(text) or f'{database}.db' in text)


def _grep_files(args):
    """A grep's file operands: its pattern (the first operand, unless `-e`/`-f` gave it) and options' values left
    out."""
    files, pattern_given, i, options = [], False, 0, True
    while i < len(args):
        a = args[i]
        if options and a == '--':
            options = False
        elif options and a in _GREP_PATTERN:
            pattern_given, i = True, i + 1
        elif options and a.startswith(('--regexp=', '--file=')):
            pattern_given = True
        elif options and a in _GREP_VALUE:
            i += 1
        elif not (options and a.startswith('-') and a != '-'):
            files.append(a)
        i += 1
    return files if pattern_given else files[1:]


def _bash_side_route(command, database, port):
    if re.search(r'/dev/(?:tcp|udp)/', command):
        return '/dev/tcp'
    for s in shell.commands(command):
        name, script = shell.name(s.argv), shell.code(s.argv) or ''
        if name in _NET_CLIENTS:
            return f'network client {name}'
        if name in ('sqlite3', 'sqlite'):
            return 'sqlite3'
        if 'node:sqlite' in script or 'DatabaseSync' in script:
            return 'node:sqlite'
        if script and re.search(rf'127\.0\.0\.1|localhost|\b{re.escape(str(port))}\b', script):
            return 'a script reaching the held server'
        opened = [] if name in _NAME_ONLY else _grep_files(s.argv[1:]) if name in _GREPS else s.argv[1:]
        if any(_db_file(a, database) for a in [*opened, *s.targets]):
            return 'a database file under data/'
    if any(_db_file(a, database) for a in re.findall(r'(?<![<\d])<\s*([^\s<>|;&()]+)', command)):  # `< file`
        return 'a database file under data/'
    return None


def _short(data, n=200):
    text = ' '.join(f'{k}={v}' for k, v in data.items() if isinstance(v, (str, int)))
    return text if len(text) <= n else text[:n] + ' …'
