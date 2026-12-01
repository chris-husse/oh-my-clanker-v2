---
name: apply-decision
description: "Apply one recorded (or deferred) decision of the log to the protected documents it reaches (the rules of the theme files, the stories, every file paths.protected matches), mark it applied with the real Affected set, and commit the pages and the log together. Run as an apply task of an implementation plan, as step 3 of /review-decisions, or on the owner's word; never on your own initiative."
---

# apply-decision (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/apply-decision/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/apply-decision/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
