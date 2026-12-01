---
name: oh-my-clanker
description: "Finish an omc install or resolve an omc update in this project, right after `just install <project>` of oh-my-clanker v2 (which launches `claude /omc2:oh-my-clanker`): fresh, write the gates in omc/bin/, fill omc/config.yaml, write the project's own instructions in omc/AGENTS.md; update, resolve the merge's conflicts and kept files by intent; then verify and offer one commit. /oh-my-clanker <step-id> enters at that step."
disable-model-invocation: true
---

# oh-my-clanker (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/oh-my-clanker/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/oh-my-clanker/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
