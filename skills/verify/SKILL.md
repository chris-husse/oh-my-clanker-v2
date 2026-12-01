---
name: verify
description: "Run the milestone gate, the project's `omc/bin/verify` through `just omc gate run verify`, started detached and polled, then the design integrity check; fix while it runs, rerun the fixes, pass on a fresh full run of a clean tree. Commits the baselines it advanced, regenerates the screenshots, never judges them. Ends with a report and its OUTCOME line."
---

# verify (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/terminals/verify/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/terminals/verify/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
