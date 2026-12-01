---
name: find-related-todos
description: "From a brief, pick the known open work that fits it (briefs, deferred rulings, open questions, the project's own sources, TODO comments), each with why it fits. `/find-related-todos <brief>`, run inline by the primer; reads only."
---

# find-related-todos (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/find-related-todos/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/find-related-todos/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
