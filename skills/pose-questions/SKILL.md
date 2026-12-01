---
name: pose-questions
description: "Take the run's entries the owner did not rule and the open questions of question files to them: the disagreed entries one at a time, the agreed entries five at a time, then the agreeing questions five at a time with the picked answer and the rest one at a time; confirm or overrule each entry, record every ruling at once through /record-decision and ask the follow-up doubts while the owner has the context; after design (from /audit, or by hand), one message to apply or defer the new rulings, on their word."
---

# pose-questions (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/pose-questions/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/pose-questions/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
