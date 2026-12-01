---
name: investigate
description: "Investigate a bug, failure or behaviour question against a named environment (`/investigate <environment> <prompt>`; `just investigate <text>` launches it on prod): env-locked, read-only, evidence-quoted, confidence-driven. omc brings the HOW (worker protocol, query competence on Splunk, Grafana, VictoriaMetrics, SQL, MCP tooling); the WHERE comes from the project's own `omc/hook/investigation/investigation-context.<env>.md`, which is REQUIRED: without it this skill refuses and says what to write."
---

# investigate (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/investigate/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/investigate/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
