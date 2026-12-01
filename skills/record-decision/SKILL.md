---
name: record-decision
description: "Record a ruling of the owner in the one log the moment it is made, in any flow (brainstorm, design, plan, implementation, audit, a review, a question file's answer), through `just decisions add-decision` (with --defer, then `just decisions defer`, for a ruling the owner deferred in the same answer). Edits no page; /apply-decision does that. Used by the AI whenever the owner has ruled, for the agreement of /answer-doubt's two answers from /design on (Automated), and for a pick acted on there although the two answers disagreed (disagreed); never on the owner's word."
---

# record-decision (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/record-decision/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/record-decision/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
