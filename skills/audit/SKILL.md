---
name: audit
description: "The pipeline's push gate, entered by /implement or typed: squash and rebase onto the base branch, the reviews, verify, the shots assessed and the owner's screenshot review, their rulings on the run's entries (each applied or deferred), the description, the push. /audit <step-id> enters at that step."
---

# audit (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/pipeline/audit/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/pipeline/audit/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
