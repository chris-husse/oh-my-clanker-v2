---
name: answer-doubt
description: "Use whenever you have a design doubt, a question whose answer would change a rule or a protected document, in any flow (a brainstorm, /design, a plan, an implementation task, an audit, a test fix): first the gate (which page would change; none means it is not a doubt, ask or decide it yourself), then the docs. In the brainstorm a doubt that needs a ruling is asked in the conversation and recorded when the owner rules; from /design on (the autonomous run to the push) an independent agent answers it too and the question goes to the run's question file with your picked answer: both agreeing, the ruling is recorded at once (Automated) and acted on; a disagreement is acted on all the same and recorded at once as disagreed, ruled by the owner after their screenshot review in /audit; the sixth disagreed entry not yet ruled stops the run, and the owner is asked about all of them, one at a time."
---

# answer-doubt (omc2 proxy)

This skill is a proxy. The skill itself is the project's copy, `omc/skills/answer-doubt/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/skills/answer-doubt/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
