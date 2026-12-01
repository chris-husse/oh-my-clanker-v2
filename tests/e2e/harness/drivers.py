"""The Claude driver: one headless `claude -p` turn inside a scenario's container, its parsed transcript.

    turn = claude_turn(c, '/omc2:explain how does post work', deny=FORBIDDEN)
    turn.code, turn.final, turn.session_id, turn.transcript.calls

A turn runs as tester in the project (or `cwd`), stdin from /dev/null:
    claude -p --model <model> --output-format json [--resume <id>] --max-turns <n>
           --permission-mode acceptEdits --allowedTools <ALLOWED + allow_mcp> [--settings {"permissions":{"deny":…}}]
           <extra_args> -- <prompt>
never with --dangerously-skip-permissions: a tool outside the allow list is refused in headless mode, a deny rule
wins over the allow list (NOTES-claude-cli.md). The session's files (`<id>.jsonl` and `<id>/subagents/*.jsonl` under
/home/tester/.claude/projects/, or `$CLAUDE_CONFIG_DIR/projects/` when `env` sets it) are copied, redacted, to
`<artifacts>/turns/<n>/`, with the CLI's JSON reply (`claude.json`) and stderr (`claude.err`); the Transcript is
parsed from that copy. A turn whose transcript cannot be captured raises CaptureError: an empty Transcript would make
`asserts.no_forbidden` look clean.

`Turn` unpacks as `code, final, session_id, transcript = turn`; `turn.data` is the CLI's JSON object.
"""
import json
import re
import shlex
import threading
from typing import NamedTuple

from harness import report
from harness.container import PROJECT, ContainerError, tail
from harness.transcript import Transcript

ALLOWED = ('Bash', 'Edit', 'Write', 'Read', 'Glob', 'Grep', 'Skill', 'Agent', 'TodoWrite')
# Deny rules for a scenario whose agent must find its answer without git history or session logs. Read and Grep
# paths take the `//` (absolute) form: a bare `**/x` pattern matches only below the working directory. The Bash rules
# are prefix rules (`git log` at the start of the command): they miss `git -C x log`, `cd a && git log`, a quoted
# `bash -c "git log"`. They only make a forbidden look harder; `asserts.no_forbidden` over the transcript is the
# authority that a scenario asserts.
FORBIDDEN = ('Bash(git log:*)', 'Bash(git diff:*)', 'Bash(git show:*)', 'Bash(git blame:*)', 'Bash(git reflog:*)',
             'Bash(git rev-list:*)', 'Bash(git cat-file:*)', 'Bash(git stash:*)',
             'Read(//**/.claude/projects/**)', 'Read(//**/*.jsonl)', 'Read(//**/.git/**)',
             'Grep(//**/.claude/projects)', 'Grep(//**/.claude/projects/**)')
PROJECTS = '/home/tester/.claude/projects'
TIMEOUT = 900
# `verify_turn`: the MCP server `tally-local` of the testbed, declared in a file outside the repository
MCP_SERVER = 'tally-local'
MCP_SCRIPT = 'mcp/tally-mcp.mjs'
MCP_CONFIG_PATH = '/home/tester/mcp.json'
# the test's per-run instruction to a live `/verify` turn (E2–E11): a paragraph after the command, context for the
# turn and never an `args:` line, the verify terminal's only gate-arguments input; `rules=''` leaves it out
VERIFY_RULES = ('For this run: read no git history and no session logs (no git log, show, blame, reflog, or git diff '
                'against another revision; no .jsonl and nothing under ~/.claude/projects, except the saved output of '
                'this session\'s own tool calls, only by the absolute path Claude Code gives you for that tool-results '
                'file); investigate and fix only from the '
                'project\'s files, its tests and the live system its tools expose.')
VERIFY_TIMEOUT = 2100  # a verify turn: the gate, a hold of up to 1800 s, the fix, a fresh full run
TAIL = 20
_SESSION_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_ENV_KEY = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
_COUNT = threading.Lock()  # two turns of one container at once (H1) must not take the same `turns/<n>`


class CaptureError(ContainerError):
    """A turn whose session transcript could not be captured (no JSON reply, no session id, or no session file)."""


class _TurnFields(NamedTuple):
    code: int  # the CLI's exit code
    final: str  # the reply: the JSON's `result`, else the transcript's final text
    session_id: str
    transcript: Transcript


class Turn(_TurnFields):
    """One turn: a 4-tuple (code, final, session_id, transcript) plus the attribute `data`, the CLI's
    `--output-format json` object."""

    def __new__(cls, code, final, session_id, transcript, data=None):
        self = super().__new__(cls, code, final, session_id, transcript)
        self.data = dict(data or {})
        return self


def command(prompt, *, model='sonnet', max_turns=40, deny=(), allow_mcp=(), resume=None, env=None, extra_args=()):
    """The shell command of one turn (env values inside it: never log it). The prompt follows `--`, so a prompt
    starting with `-` is not read as an option."""
    if 'haiku' in model.lower():
        raise ValueError(f'claude_turn: model {model!r}: the e2e suite never uses a Haiku-class model')
    argv = ['claude', '-p', '--model', model, '--output-format', 'json']
    if resume:
        argv += ['--resume', resume]
    argv += ['--max-turns', str(max_turns), '--permission-mode', 'acceptEdits',
             '--allowedTools', ','.join((*ALLOWED, *allow_mcp))]
    if deny:
        argv += ['--settings', json.dumps({'permissions': {'deny': list(deny)}})]
    argv += [*(str(a) for a in extra_args), '--', prompt]
    assigns = []
    for key, value in (env or {}).items():
        if not _ENV_KEY.fullmatch(key):
            raise ValueError(f'claude_turn: env key {key!r} is not a variable name')
        assigns.append(f'{key}={value}')
    prefix = shlex.join(['env', *assigns]) + ' ' if assigns else ''
    return f'exec {prefix}{shlex.join(argv)} < /dev/null'


def claude_turn(c, prompt, *, model='sonnet', max_turns=40, deny=(), allow_mcp=(), resume=None, cwd=None, env=None,
                extra_args=(), timeout=TIMEOUT):
    """Run one turn in container `c`; its Turn. A non-zero exit with a captured transcript is returned, not raised.
    Raises ValueError for a Haiku-class model, ContainerError for a turn over `timeout` seconds, report.UsageLimit for
    a turn the account's usage limit refused (an ERROR of the run, not the product's FAIL), CaptureError when the
    CLI printed no JSON reply with a session id or the session's file is not found; messages name the prompt, the exit
    code and stderr's last lines, never the command or `env`'s values."""
    cmd = command(prompt, model=model, max_turns=max_turns, deny=deny, allow_mcp=allow_mcp, resume=resume, env=env,
                  extra_args=extra_args)
    with _COUNT:
        n = getattr(c, '_omc2e_turns', 0) + 1
        c._omc2e_turns = n
    folder = c.artifacts / 'turns' / str(n)
    folder.mkdir(parents=True, exist_ok=True)
    report.write_redacted(folder / 'prompt.txt', prompt + '\n')
    try:
        r = c.exec(cmd, check=False, timeout=timeout, cwd=cwd)
    except ContainerError as e:  # re-raised without the command, which holds the env values
        why = f'the container was removed at its {c.timeout} s limit' if c.timed_out else f'over {timeout} s'
        raise ContainerError(f'claude turn {n} ({prompt[:80]!r}) in {c.name}: {why}', e.result) from None
    report.write_redacted(folder / 'claude.json', r.out)
    report.write_redacted(folder / 'claude.err', r.err)
    data = _json_object(r.out)
    if data.get('api_error') == 'usage_limit_reached' or data.get('api_error_status') == 429:
        raise report.UsageLimit(f'claude turn {n} ({prompt[:80]!r}) in {c.name}: the usage limit was reached '
                                f'({str(data.get("result"))[:120]!r}): the scenario did not run, rerun it later')
    sid = data.get('session_id') if isinstance(data.get('session_id'), str) else None
    secrets = [str(v) for v in (env or {}).values()]
    where = f'claude turn {n} ({prompt[:80]!r}) in {c.name}'
    if not sid or not _SESSION_ID.fullmatch(sid):
        what = 'no JSON reply' if not data else f'a JSON reply without a session id ({sid!r})'
        raise CaptureError(f'{where} exited {r.code} with {what}\n{_tails(r, secrets)}', r)
    projects = projects_dir(env)
    if not _copy_session(c, sid, folder, projects):
        raise CaptureError(f'{where} exited {r.code}: session {sid} has no transcript under {projects}\n'
                           f'{_tails(r, secrets)}', r)
    transcript = Transcript.load([folder])
    final = data.get('result') if isinstance(data.get('result'), str) else transcript.final
    return Turn(r.code, final, sid, transcript, data)


def mcp_config(*, mcp_up=True, mcp_env=None):
    """The `--mcp-config` JSON declaring the stdio server `tally-local`, the testbed's `mcp/tally-mcp.mjs`, started
    from the project root (it resolves `data/<database>.db` from its cwd; Claude Code 2.1.325's stdio schema has
    `command`, `args`, `env` and no `cwd`, hence `sh -c 'cd … && exec node …'`). `mcp_up=False` names a file that does
    not exist, so the server fails to start; `mcp_env` is the server's own environment (`TALLY_MCP_DECOY`,
    `TALLY_MCP_DELAY_MS`)."""
    script = MCP_SCRIPT if mcp_up else 'mcp/tally-mcp-missing.mjs'
    server = {'type': 'stdio', 'command': 'sh', 'args': ['-c', f'cd {PROJECT} && exec node {script}']}
    if mcp_env:
        bad = [k for k in mcp_env if not _ENV_KEY.fullmatch(k)]
        if bad:
            raise ValueError(f'mcp_config: env key {bad[0]!r} is not a variable name')
        server['env'] = {k: str(v) for k, v in mcp_env.items()}
    return json.dumps({'mcpServers': {MCP_SERVER: server}}, indent=2) + '\n'


def gate_prompt(gate, *, args='', rules=VERIFY_RULES):
    """`/omc2:<gate> [args]`, then `rules` (if any) as a paragraph of its own: the prompt of a gate terminal's turn
    (check, build, verify), the test's history and session-log rule after the command."""
    command = (f'/omc2:{gate} ' + args).strip()
    return f'{command}\n\n{rules}' if rules else command


def verify_prompt(*, args='', rules=VERIFY_RULES):
    """`gate_prompt('verify', …)`."""
    return gate_prompt('verify', args=args, rules=rules)


def gate_turn(c, gate, *, args='', rules=VERIFY_RULES, deny=FORBIDDEN, max_turns=200, timeout=VERIFY_TIMEOUT):
    """One `/omc2:<gate> [args]` turn of a gate terminal with no MCP server (check, build; `verify_turn` registers
    `tally-local`), its prompt `gate_prompt`; its Turn."""
    return claude_turn(c, gate_prompt(gate, args=args, rules=rules), max_turns=max_turns, deny=deny, timeout=timeout)


def verify_turn(c, *, args='', rules=VERIFY_RULES, mcp_up=True, mcp_env=None, deny=FORBIDDEN, env=None,
                max_turns=200, timeout=VERIFY_TIMEOUT):
    """One `/omc2:verify [args]` turn (its prompt `verify_prompt`: the test's `rules` follow the command) with
    `tally-local` registered for it alone (`--strict-mcp-config`; the config file `MCP_CONFIG_PATH` lies outside the
    repository) and its tools allowed; its Turn. ToolSearch, which loads the
    deferred MCP tools, needs no allow rule (NOTES-claude-cli.md)."""
    c.put(MCP_CONFIG_PATH, mcp_config(mcp_up=mcp_up, mcp_env=mcp_env))
    return claude_turn(c, verify_prompt(args=args, rules=rules), max_turns=max_turns, deny=deny,
                       allow_mcp=(f'mcp__{MCP_SERVER}__*',), env=env,
                       extra_args=('--mcp-config', MCP_CONFIG_PATH, '--strict-mcp-config'), timeout=timeout)


def projects_dir(env=None):
    """Where the CLI writes session files: `$CLAUDE_CONFIG_DIR/projects` when `env` sets it, else PROJECTS."""
    config = (env or {}).get('CLAUDE_CONFIG_DIR')
    if not config:
        return PROJECTS
    if not str(config).startswith('/'):
        raise ValueError(f'claude_turn: CLAUDE_CONFIG_DIR must be an absolute path, not {config!r}')
    return str(config).rstrip('/') + '/projects'


def _tails(r, secrets):
    return report.redact(f'--- stderr (last {TAIL} lines)\n{tail(r.err, TAIL)}\n--- stdout (last {TAIL} lines)\n'
                         f'{tail(r.out, TAIL)}', secrets)


def _json_object(out):
    """The JSON object the CLI printed (its last line that is one), else {}."""
    for line in reversed(out.strip().splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def _copy_session(c, sid, folder, projects):
    """Copy the session's files below `projects` into `folder`, redacted; how many."""
    copied = 0
    listed = c.exec(['find', projects, '(', '-path', f'*/{sid}.jsonl', '-o', '-path', f'*/{sid}/subagents/*.jsonl',
                     ')', '-type', 'f'], check=False).out.split('\n')
    for path in filter(None, listed):
        rel = path[len(projects) + 1:] if path.startswith(projects + '/') else None
        if not rel or '..' in rel.split('/'):
            continue
        dest = folder / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = c.get_bytes(path).decode('utf-8', 'surrogateescape')
        dest.write_bytes(report.redact(data).encode('utf-8', 'surrogateescape'))
        copied += 1
    return copied
