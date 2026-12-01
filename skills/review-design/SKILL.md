---
name: review-design
description: "Review an owner-written review file under paths.questions (a rulings file, an open-items file, a future review): extract its questions, merge similar ones, answer each through /answer-doubt with the owner's recorded answers as input, write the run's question file, and hand over to /review-decisions. The owner invokes this; never run it on your own."
disable-model-invocation: true
---

# review-design (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/review-design/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/review-design/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
