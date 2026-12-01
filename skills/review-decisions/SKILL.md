---
name: review-decisions
description: "Carry every pending decision through: trim the log, pose the run's entries the owner did not rule and its open questions (not in a deferred run), apply every recorded entry in id order (one fresh agent and one commit each; a deferred entry is skipped and named), append the record's missing rows, then the follow-through (links, then code) until the gate is green: /check run from /implement or /audit, /verify run by hand. Runs at the end of /implement, from /audit's rebase (the impact reading), its screens step (its pose skipped), its red decision checks and its push item after the owner's screenshot review, and on its own."
---

# review-decisions (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/review-decisions/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/review-decisions/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
