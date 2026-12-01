---
name: design
description: "The pipeline's design phase, entered only by the owner's typed /design once /brainstorm has committed the design doc: bring the branch onto the base branch, harden the record, gather and check the decisions, commit, write the plan, then /implement unless ask_for_provider_handoff; no build, no test. /design <step-id> enters at that step."
disable-model-invocation: true
---

# design (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/pipeline/design/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/pipeline/design/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
