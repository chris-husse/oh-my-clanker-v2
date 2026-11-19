---
name: check
description: "Run the fast gate, `just check`, detached and polled; fix and rerun until a full run on a clean tree is green. Ends with a report and its OUTCOME line."
---

# check

A terminal of the `omc/` pipeline, and the skill `/check`. It runs in a fresh subagent of the pipeline (/implement,
/audit), or inline in whoever ran `/check` (the owner, or an agent at any depth); either way it asks nothing of the
owner: it runs `just check`, fixes what is red, runs it again, and ends with its report and one `OUTCOME` line, its last
line. The pipeline reads the line, a caller by hand the report above it; `needs_user` is an outcome its caller reads and
acts on, never a question this skill puts. The gate tool's contract is `docs/tools/gates.md`: its JSON answers, the
status file, "Polling", and in "The three gates" and the `just check` paragraph the steps `check` runs, which this skill
does not list, and in "Which steps check runs" how DVC decides which of them run.

**A full run** is a run without `--only`: `just check`, DVC deciding which steps run (each only when its inputs changed
since it last passed; a red step always runs again). `just check --full` runs every step, DVC asked only of the TLC
stage; it is the bypass for a caller who asks for it, never this terminal's own choice, and its run counts as a full
run too.

**Inputs** (in the prompt, one per line; each has a default, for a `/check` typed without them). `Root:` the worktree;
without it, `git rev-parse --show-toplevel` of the current directory. `commits: new` or `commits: amend`: how the fixes
are committed; without it, `new`. `why` (it may be absent): why the gate runs now (after a task, after a rebase, after
review fixes); it frames the fixes and the report, nothing more.

**A gate terminal's rules** (`check`, `build` and `verify` each say them):

- **It fixes and reruns inside itself.** An attempt is one full run. A red attempt made progress when it has fewer red
  steps or fewer failing tests than the full run before it (the first is compared with nothing). The terminal ends
  with `failed` at the tenth red attempt, or at the second red attempt that made no progress. The one extra run of a
  recurring flake (below) is not an attempt.
- **A fix repairs the code under test**, never the gate's definition: nothing under `src/tools/gates/`, never the
  `check` recipe of the justfile, never a step moved out of `check`, never a test or a scenario skipped, deleted or
  loosened to pass.
- **A fix that needs a guarded page** (a `.md` under `docs/architecture`, `docs/design`, `docs/screens` or
  `docs/stories`, or `port.yaml`) **or a ruling** edits nothing of it: the terminal commits the fixes it has made and
  returns `needs_user` with the question, its options and the answer it would pick.
- **Its fixes are committed before the run that gives the verdict**, so that the passing run is a run of a clean tree:
  a run started with uncommitted changes never counts (`just omc gate passed check` does not hold it). Each commit
  stages its paths by name, `git add -- <path>…`. With `commits: new`, one commit per fix, its subject
  `Check fix: <what>`, its message ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. With
  `commits: amend`, `git commit --amend --no-edit` into the branch's one commit. A changed path this terminal did not
  write is neither committed nor discarded by it: `needs_user`, with the paths.
- **One build or test at a time on this machine**: never a run beside another; the gate runs its steps one at a time
  and the test runners parallelize inside.

**Shell.** Variables do not survive between commands: run each in the root given, `(cd <root> && …)`.

## The loop

1. **Clean.** `git status --porcelain` prints nothing (else the rule above).
2. **Start.** `just check --detach` prints one JSON line, `{"ok": true, "pid": PID, "stage": "check", "log": "…"}`.
   `{"ok": false, "error": "an instance is still running: PID", …}`: see "The lock" below.
3. **Poll.** `sleep 5 && just check --query PID --since N`, N the highest `seq` seen so far (0 at first), until `state`
   is `done`. Each answer carries `state`, `current_step`, `progress`, `elapsed`, `quiet_seconds` and the failures
   after N, each with its `rerun`. A detached `check` does not hold: it exits when done, `--query` then answers `done`
   with its `verdict`, and there is nothing to kill.
4. **Stuck?** `quiet_seconds` over 60 while `state` is `running`: nothing of the run has written anything for a minute,
   and it is likely stuck. Read the end of the log and the running step's output in the `.steps/` directory beside
   it; when it is stuck, `just check --kill PID`: the attempt is red, that step its red step. The gate never kills a
   run on its own; that decision is this terminal's.
5. **Done.** The `verdict`, the `steps` (each with its `result` and `seconds`) and the `failures` are the attempt's
   report; a fresh step (`"fresh": true`, `result` `ok`, its note `fresh: inputs unchanged since it last passed`) did
   not run and is green, and a fixed step's inputs changed, so the next full run runs it; the log holds every step's output under its `── step <name> ──` header. A `passed` verdict of a full run
   started on a clean tree ends the loop: the outcome `passed`. Anything else is a red attempt.

## A red attempt

Every step runs, so every red step and failing test is read, not only the first. For each failure: its `message`,
its `excerpt`, the log. Fix it, then run its `rerun` command (a partial run, `just check --only '…'`; a single test
in the foreground, a whole step detached and polled as above), once per fixed failure; a rerun still red is fixed
again without another rerun. Then commit the fixes, green or not, and a full run from step 1 is the next attempt, where
a failure still red counts. A partial run never gives the verdict.

- **The ratchet** (`ratchet memory-memory`, against `verify`'s baseline `test/e2e/baseline/pglite-memory.json`): a
  scenario that stops earlier there (BACK) or is missing (GONE) is red, and is fixed like any other red with the rule
  behind the scenario (its `@R` tags, `docs/design/T*.md`) as the yardstick, as `/e2e-tests` says: the code changes
  when it disagrees with the rule, a scenario only to say what its rule says. A rule that is unclear, or that the fix
  would have to change, is `needs_user`. A scenario that gets further (AHEAD) is printed and never written: `verify`
  writes the advances.
- **The Wasm flake.** Exit 132 (or a death by SIGILL) in a scenario step is the known Wasm flake of this machine: the
  gate reruns the step once by itself (its line says `rerun after exit 132`). If it comes back, commit the other
  fixes and start one more full run, which is not an attempt; if it comes back in that run too, `failed`, the summary
  naming it. Never investigate it.
- **The budget.** Three minutes, with or without `--full` (`stages.py` › `check`: `Stage('check', …, soft=180,
  hard=None)`): past 180 s the `warning` names the slowest steps; there is no hard budget, and nothing kills the run.
  The warning is never a red: the verdict is the steps' alone. It is reported in the prose as a flag (with other agents
  testing on the machine it may simply be load; say so when other runs were going). The first `check` of a worktree
  (no local DVC lock: every step runs), a `--full` run, a change to the books model (TLC, about two and a half
  minutes), a bridge recompile (the slowest line names `e2e-bridge`) or a cold cache (a package's first `dart test`
  compile, a fresh `node_modules`) can do it. It is never a reason to move a step out of `check`: what leaves a gate is
  the owner's call.
- **A generator's red.** `emit`, `screens index`, `STEPS.md` or `tla-model-check` red with `<step> regenerated N
  files: commit them` is not a failure to fix: the files it wrote are the generator's, from inputs that changed;
  read them (`git status`, `git diff`), commit them as a fix, and the next full run is green.
- **The `dvc` step red** (DVC not installed, a broken lock, a `sys.path` line the derivation cannot resolve: its
  message says which; every other step is skipped, `waited_on` `dvc`): a broken local `dvc.lock` is deleted
  (`rm <root>/dvc.lock`, git-ignored, the worktree's own; the next run runs every step); a `sys.path` line is fixed in
  the tool that wrote it, in a shape the derivation resolves; anything else is `failed`, the summary naming DVC's
  message.

## The lock

`an instance is still running: PID` means a run of this worktree (a `verify`, an `e2e-tests`, perhaps detached) holds
the worktree's lock. Ask it first: `just check --query PID` (any stage word answers any run of this worktree). When
its `state` is `done` or `died`, it is a leftover: `just check --kill PID`, then start again. When it is still
`running`, never kill it (the owner may have started it): `needs_user`, naming its PID and its stage, with the options
to wait for it or to kill it.

## The outcome

The report above the line is prose for the orchestrator: every red step and test of the last attempt, what each fix
changed and its commit, the budget's flag. The last line is one of:

```text
OUTCOME {"outcome": "passed", "attempts": 2}
OUTCOME {"outcome": "failed", "summary": "2 steps red: dart domain (test/loan_test.dart › due day), ratchet memory-memory (E5.2-1 BACK)"}
OUTCOME {"outcome": "needs_user", "question": "…", "options": ["…", "…"], "picked": "…"}
```

`attempts` counts the full runs this terminal started, the passing one included; `summary` names the red steps and
the failing tests of the last attempt.

## Never

- Never edit `src/tools/gates/` or the `check` recipe, never move a step out of `check`, never skip or delete a test
  to pass.
- Never edit a guarded page or the log (`docs/reviews/design-decision-log.md`), never record a decision, never write a
  question file: what needs a ruling is `needs_user`.
- Never start an agent or a skill that starts one or that talks to the owner: the report and its `OUTCOME` line are
  the whole answer.
- Never take a partial run, or a run started on a dirty tree, for the verdict.
- Never start a run beside another, and never kill a `running` run of another stage.
- Never investigate the exit-132 flake.
- Never `git add -A`, `git add .` or `git add -f`.
