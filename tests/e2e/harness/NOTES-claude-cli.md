# Claude Code 2.1.325 in the e2e container: observed facts

Observed on 2026-11-25 in an `omc2-e2e` container (user `tester`, cwd `/work/project`, live login), by headless
runs of `claude -p … --model sonnet --output-format json --permission-mode acceptEdits --allowedTools …` with stdin
from `/dev/null`. The fixtures `tests/e2e/fixtures/transcript-*.jsonl` come from these runs.

## `--output-format json`

stdout is one JSON object (the last line when the shell printed something before it):
`type: "result"`, `subtype: "success"`, `is_error`, `result` (the final reply text), `session_id`, `num_turns`,
`stop_reason`, `usage` (`input_tokens`, `output_tokens`, `cache_*_input_tokens`, …), `total_cost_usd`,
`modelUsage`, `permission_denials` (a list of `{tool_name, tool_use_id, tool_input}`), `subagent_stats`
(`spawned`, `completed`, `by_type`, …). Exit code 0 on success, also when a tool call was denied.

## Session files

- Main session: `/home/tester/.claude/projects/<slug>/<session_id>.jsonl`, slug = the cwd with `/` replaced by `-`
  (`/work/project` → `-work-project`).
- Sub-agent (Agent tool): `/home/tester/.claude/projects/<slug>/<session_id>/subagents/agent-<agentId>.jsonl`, plus
  `agent-<agentId>.meta.json` (`agentType`, `toolUseId`, `spawnDepth`, `finished`). Its lines carry
  `isSidechain: true`, `agentId`, and the parent's `sessionId`.
- `--resume <id>` keeps the same session id and appends to the same `<id>.jsonl`; a resumed turn's transcript holds
  the earlier turns too.

## JSONL lines

One JSON object per line; `type` is one of `user`, `assistant`, `attachment`, `queue-operation`, `last-prompt`,
`session-owner` (holds account and organisation uuids: never copy into fixtures), `atis-latch`, `api-request`,
`api-request-shape`, `api-request-blob` (the request bodies, large), `tools-used`, `cost-state`.

- `assistant`: `message` {`id`, `model`, `content`: one block per line, `usage`}; each line of a message repeats the
  whole message's `usage` (count tokens once per `message.id`). Blocks: `text`, `thinking`, `tool_use`
  {`id`, `name`, `input`}. Lines carry `timestamp` (ISO, ms), `isSidechain`, `sessionId`, `uuid`, `parentUuid`.
- `user`: `message.content` is the prompt (a str) or a list of `tool_result` blocks {`tool_use_id`, `content`:
  str or `[{type: text, text}]` / `[{type: tool_reference, tool_name}]`, `is_error`}; also the full raw result in
  `toolUseResult`. A slash command prompt arrives as a str
  `<command-message>omc2:explain</command-message><command-name>/omc2:explain</command-name><command-args>…`,
  followed by an `isMeta: true` user line with the skill's text (`Base directory for this skill: /v2/skills/explain`):
  no `Skill` tool call. The model's own skill call is a `Skill` tool_use with input `{skill: "omc2:explain", args}`.
- A tool error and a permission denial are both `tool_result` with `is_error: true`; the denial's text is
  `Permission to use Bash with command <cmd> has been denied.` (Bash) or
  `<tool_use_error>File is in a directory that is denied by your permission settings.</tool_use_error>` (Read).

## Permissions in headless mode

- `--allowedTools "Bash,Read,…"` with `--permission-mode acceptEdits`: the listed tools run without a prompt
  (`permissionDecision.ruleSource: cliArg`).
- `--settings '{"permissions":{"deny":[…]}}'` deny rules apply and win over the allow list:
  `Bash(git log:*)` denied `git log --oneline -1 .`.
- Path rules: `Read(**/*.jsonl)` did NOT deny `/tmp/notes.jsonl` (a bare pattern is relative to the working
  directory); `Read(//**/*.jsonl)` denied both `/tmp/notes.jsonl` and `/work/project/notes.jsonl`;
  `Read(**/.git/**)` and `Read(//**/.git/**)` denied `/work/project/.git/HEAD`;
  `Read(//**/.claude/projects/**)` denied a file under `/home/tester/.claude/projects/`.
  `Grep(//**/.claude/projects/**)` did NOT deny a Grep whose `path` is `/home/tester/.claude/projects` itself;
  adding `Grep(//**/.claude/projects)` denied it, and the `/**` rule denied a Grep of a subfolder.
  Hence `drivers.FORBIDDEN` uses the `//` forms and both Grep rules.
- MCP: with `--mcp-config <file>` (a stdio server named `tally`) and `mcp__tally__*` in `--allowedTools`, the call of
  `mcp__tally__server_info` ran without a denial. MCP tools are deferred: the model first calls `ToolSearch`
  (`select:mcp__tally__server_info`), which runs without being in the allow list.
- A Grep of `/home/tester/.claude/projects` that was allowed answered `No files found` although the files hold the
  pattern (cause not established): an allowed Grep there proves nothing either way.
- Deny rules like `Bash(git log:*)` are prefix rules on the command: they do not see `git -C x log`,
  `cd a && git log` or a quoted `bash -c "git log"`. `asserts.no_forbidden` over the transcript is the authority a
  scenario asserts; the deny rules only make a forbidden step harder to take.

## Command line

- `claude -p --model sonnet --output-format json … -- "<prompt>"` works: the prompt after `--` is taken as the
  prompt even when it starts with `-` (a run with `-- "-x reply with just the word pong"` answered `pong`, exit 0).
- `CLAUDE_CONFIG_DIR=<dir>` moves the session files to `<dir>/projects/<slug>/<session_id>.jsonl`; such a dir holds
  no login, so the turn answers with zero usage, but the session file is written and the JSON has a `session_id`.
