---
name: verify
description: "Run the milestone gate, `just verify` (every check step, then the slow tests, the shots and every scenario), detached and polled; fix while it runs, rerun the fixes, pass on a fresh full run of a clean tree. Regenerates the shots, never judges them. Ends with a report and its OUTCOME line."
---

# verify

A terminal of the `omc/` pipeline, and the skill `/verify`. It runs in a fresh subagent of the pipeline (/audit), or
inline in whoever ran `/verify` (the owner, or an agent at any depth); either way it asks nothing of the owner: it runs
`just verify`, fixes what is red while it runs, reruns what it fixed, gives its verdict from a fresh full run on a clean
tree, and ends with its report and one `OUTCOME` line, its last line. The pipeline reads the line, a caller by hand the
report above it; `needs_user` is an outcome its caller reads and acts on, never a question this skill puts.
`just verify` never ends on its own: when every step has run it reports its verdict and holds until it is killed. So it
runs detached and is polled, never in the foreground under a command timeout. The gate tool's contract is
`docs/tools/gates.md` (the JSON answers, the status file, the selectors, "Polling", "The E2E baseline", "The scenario
runner").

**Inputs** (in the prompt, one per line; each has a default, for a `/verify` typed without them). `Root:` the
worktree; without it, `git rev-parse --show-toplevel` of the current directory. `commits: new` or `commits: amend`:
how its fixes and the baseline's advances are committed; without it, `new`. The audit passes `commits: amend`, on its
squashed branch: everything goes into the branch's one commit. `commits: new`, for a `/verify` by hand on a branch not
yet squashed: each fix its own commit, the baseline's advances one commit of their own, nothing amended.

**A gate terminal's rules** (`check`, `build` and `verify` each say them):

- **It fixes and reruns inside itself.** An attempt is one full run. A red attempt made progress when it has fewer red
  steps or fewer failing tests than the full run before it (the first is compared with nothing). The terminal ends
  with `failed` at the tenth red attempt, or at the second red attempt that made no progress. The one extra run of a
  recurring flake (below) is not an attempt.
- **A fix repairs the code under test**, never the gate's definition: nothing under `src/tools/gates/` (but a DVC
  gap's deps, below: the one exception, which the report names), never the `verify` recipe of the justfile, never a
  step moved out of `verify`, never a test or a scenario skipped, deleted or loosened to pass.
- **A fix that needs a guarded page** (a `.md` under `docs/architecture`, `docs/design`, `docs/screens` or
  `docs/stories`, or `port.yaml`) **or a ruling** edits nothing of it: the terminal commits the fixes it has made and
  returns `needs_user` with the question, its options and the answer it would pick.
- **Its fixes are committed before the run that gives the verdict**, so that the passing run is a run of a clean tree: a
  run started with uncommitted changes never counts (`just omc gate passed verify` does not hold it). Each commit stages
  its paths by name, `git add -- <path>…`. With `commits: new`, one commit per fix, its subject `Verify fix: <what>`,
  its message ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. With `commits: amend`,
  `git commit --amend --no-edit` into the branch's one commit. A changed path this terminal did not write (the shots and
  the baseline aside, below) is neither committed nor discarded by it: `needs_user`, with the paths.
- **One build, test or render at a time on this machine**: nothing else runs beside `verify`; one run per worktree,
  so a `rerun` waits until the run before it is killed.

**Shell.** Variables do not survive between commands: run each in the root given, `(cd <root> && …)`.

## What it runs

Every step of `just check --full` first, in its order (each runs whatever DVC says, but a fresh TLC stage, and none
runs twice but the screens index), then the milestone steps: the screenshots harness's widget walks, the
screens regenerated (every screen page's shot into `docs/screens/shots/`, left uncommitted; red only when a page's
walk throws or ends on another view), the app's tests and its web build's smoke test, `deps-audit`, the view tests,
the test-build programs, the slow tests, the playground's one step, the screens index check, the tools' tests, `design-integrity-check`, the live
PGlite link test, the gate tool's own tests, every memory × memory scenario again with fresh worlds and the
`snapshot guard` (a difference between the fresh run's record and `check`'s run's is red: the snapshots changed an
answer, so fix the snapshot, never the scenario), every scenario on pglite-memory (the pair's `e2e` and `ratchet`
steps, then `e2e changed`), the http-only scenarios on worker × http against a held `wrangler dev`, and the chaos
monkey over T15 (a fresh seed each run; when red, its last line reruns it). `docs/tools/gates.md` and the `verify`
recipe's comment list every step by name. `just verify --detach --pair sqlite-memory` runs the scenarios on
sqlite-memory instead, to tell whether an issue is PGlite's; such a run is a diagnosis, never the verdict.

The pglite-memory scenarios are a full pair run: the ratchet compares every scenario with
`test/e2e/baseline/pglite-memory.json` and writes the advances there as an uncommitted change. A scenario that went
back or disappeared fails the ratchet step and keeps its baseline value. Each scenario failure carries `scenario` (its
`@E` id) and `baseline` (the committed value, or `null`), so what got worse than the baseline is told from what was
already red while the run goes on.

## The loop

1. **Clean.** Before every full run, the previous run's shots and baseline go back to `HEAD`, which holds every fix
   and advance this terminal committed, new or amended (the run writes every one of them again, so this hides
   nothing), and the tree must then be clean:

   ```bash
   (cd <root> && git restore --source=HEAD --staged --worktree -- docs/screens/shots test/e2e/baseline && git clean -fdq -- test/e2e/baseline docs/screens/shots && git status --porcelain)
   ```

   The last command prints nothing, or the rule above applies.
2. **Start.** `just verify --detach` prints one JSON line, `{"ok": true, "pid": PID, "stage": "verify", "log": "…"}`.
   On `{"ok": false, "error": "an instance is still running: PID", …}`, a run of this worktree holds the lock: ask it
   first, `just verify --query PID` (any stage word answers any run). When its `state` is `done` or `died`, it is a
   leftover: `just verify --kill PID`, then start again. When it is still `running`, whatever its stage (the owner may
   have started it), never kill it: `needs_user`, naming its PID and its stage, with the options to wait for it or to
   kill it.
3. **Poll.** `sleep 30 && just verify --query PID --since N`, N the highest `seq` seen so far (0 at first); each call
   takes about half a minute, far below the command timeout. Each answer carries `state`, `current_step`,
   `progress`, `elapsed`, `quiet_seconds` and the failures after N. `quiet_seconds` over 60 while `state` is
   `running`: nothing of the run has written anything for a minute, and it is likely stuck. Read the end of the log
   and the running step's output in the `.steps/` directory beside it; when it is stuck, `just verify --kill PID`,
   name the step in the report, fix it, commit the fix, and start again from step 1. The gate never kills a run for
   its time or its silence; that decision is this terminal's.
4. **Fix while it runs.** Analyze each failure as it appears (its `message`, its `excerpt`, the log) and fix it while
   the run goes on; do not wait for the end. Run nothing else meanwhile.
5. **Done.** When `state` is `done`, read the `verdict`, then `just verify --kill PID`. A `passed` verdict of a full
   run started on a clean tree is the verdict: on to "After the passing run". Otherwise run each fixed failure's
   `rerun` (`just verify --only '…'`, detached, polled and killed the same way), one after another, fixing again what
   is still red without another rerun. Then commit the fixes, green or not, and a fresh full run from step 1 is the
   next attempt, where a failure still red counts; a partial run never gives the verdict.
6. **Died.** `state` `died` (killed from outside, or crashed): read the end of the log and the `.steps/` directory
   beside it, then start again from step 1; the dead run counts as an attempt.

## What is red, and how it is fixed

- **A `check` step red inside `verify`** is never just rerun to green: a `check` step never fails inside `verify`, and
  one that does is explained and fixed. The gate sorts it (docs/tools/gates.md › "The sort of `verify`"): a red step
  DVC would have skipped in `check` is rerun once by the gate, and its record carries `sort` and its note. `flaky`
  (green on the rerun, still red in the verdict) is fixed in the test or in the code under it, whatever made it pass
  one time and fail another. `gap` (red again on inputs DVC called unchanged: an input is missing from its deps) is
  fixed by adding the missing input to the step's deps in `src/tools/gates/stages.py` (a hand-declared dep, with a
  comment saying where the step reads it), or to the derivation, `src/tools/gates/stage_deps.py`, when it is a kind of
  input the derivation misses; and the failure itself is fixed as any red. This is the one exception to the rule that
  a fix never touches `src/tools/gates/`, and the report names each such fix, its step and its input. A red `check`
  step with no `sort` (DVC would have run it) is an ordinary failure, fixed as below.
- **The scenarios.** A scenario failure is fixed with the rule behind the scenario (its `@R` tags,
  `docs/design/T*.md`) as the yardstick, as `/e2e-tests` says: the code is changed when it disagrees with the rule, a
  scenario only to say what its rule says. A rule that is unclear, or that the fix would have to change, is
  `needs_user`. What makes the scenarios red is a scenario that went back or disappeared (the `ratchet` step), a
  broken run (the `e2e` step), or a scenario this branch added or changed that did not pass (`e2e changed`: fix the
  code to the rule, as for any scenario). An unchanged scenario that stopped no earlier than its baseline is a feature
  not yet built, not this gate's to fix.
- **`design-integrity-check`** is read line by line, by the check each `PROBLEM: <check>:` line names. Its
  `links-check` lines are fixed like any red step (`/reconcile-links`; where that skill would leave a question, or a
  link waits for a decision, `needs_user`). Every other check (`pending`, `questions`, `record`, `guard`,
  `decisions check`) is never fixed here: this terminal never edits the log, never records a decision, never writes a
  row into the record, never writes a question file and never undoes a page edit. The run's other failures are still
  fixed; once it is done and killed, each fixed failure's `rerun` runs as in step 5, the fixes are committed, and the
  outcome is `integrity` with those `PROBLEM` lines, without a fresh run.
- **The Wasm flake.** Exit 132 (or a death by SIGILL) in a scenario step, and a PGlite timeout, is the known Wasm
  flake of this machine: the gate reruns a step that died with 132 once by itself (noted `rerun after exit 132`). If
  it comes back, commit the other fixes and start one more full run, which is not an attempt; if it comes back in that
  run too, `failed`, the summary naming it. Never investigate it.
- **The budget.** The soft budget is 360 s (`warning`: report it, with the slowest steps); the hard budget is 720 s:
  `over_budget` true (with `over_budget_at`, the steps that were running then) kills nothing and is not red. Report it
  in the prose as a bug to investigate, and say whether other agents' runs loaded the machine meanwhile, which may be
  all it is. A passing run over its budget is still `passed`, its timing told in the prose. Nothing leaves `verify`
  without the owner's ruling: only a terminal that proposes to move a step out of it returns `needs_user`, with the
  timing table (every step's `seconds`), and nothing moves.

## After the passing run

1. **The baseline.** `git diff test/e2e/baseline` shows the advances the full pair run wrote. Analyze them: do they
   match what was fixed, or what the branch changed; was anything raised that should not be (name it in the report).
   Then commit them, when there are any. With `commits: amend`, into the branch's one commit:

   ```bash
   (cd <root> && { git diff --quiet HEAD -- test/e2e/baseline || { git add -- test/e2e/baseline && git commit --amend --no-edit; }; } && git show --stat --format='%h %s' HEAD)
   ```

   With `commits: new`, as one commit of their own:

   ```bash
   (cd <root> && { git diff --quiet HEAD -- test/e2e/baseline || { git add -- test/e2e/baseline && git commit -m 'E2E baseline: the advances of verify' -m 'Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>'; }; } && git show --stat --format='%h %s' HEAD)
   ```

2. **The shots.** The regenerated shots stay in the tree, uncommitted: this terminal never looks at them, judges
   them, adds, restores or deletes one after the passing run; judging them is `screens-judge`'s. `shots_changed` is
   `true` when `git status --porcelain docs/screens/shots` lists any line, else `false`.

## Not here: the wiring test

The wiring test's gate (the pictures against the committed shots, the ratchet) and its breakages run in
`just wiring-tests` (docs/tools/gates.md), not in `verify`: it runs after a change to a screen, a view or the harness,
detached and polled like `verify`, and killed when done. `just e2e-tests` runs its steps too, after the pairs'
(`--only 'flutter wiring'` reruns one). Its macOS ruling (the pixel comparisons ignored there) is in
docs/tools/gates.md beside it.

## The outcome

The report above the line is prose for the orchestrator: every red step and test of each attempt, what each fix
changed, the baseline's advances, the budget's flag. The last line is one of:

```text
OUTCOME {"outcome": "passed", "attempts": 1, "shots_changed": true}
OUTCOME {"outcome": "failed", "summary": "2 steps red: flutter app (test/loan_test.dart › shows the due day), ratchet pglite-memory (E5.2-1 BACK)"}
OUTCOME {"outcome": "integrity", "problems": ["PROBLEM: pending: …", "PROBLEM: record: …"]}
OUTCOME {"outcome": "needs_user", "question": "…", "options": ["…", "…"], "picked": "…"}
```

`attempts` counts the full runs this terminal started, the passing one included; `summary` names the red steps and
the failing tests of the last attempt; `problems` holds the `PROBLEM` lines of every check but `links-check`.

## Never

- Never judge a shot; never add, commit, restore or delete one but in the clean-tree step before a full run.
- Never edit `src/tools/gates/` (but a DVC gap's missing input, in `stages.py` or `stage_deps.py`) or the `verify`
  recipe, never move a step out of `verify`, never skip or delete a test to pass.
- Never edit a guarded page or the log (`docs/reviews/design-decision-log.md`), never record a decision, never write a
  row into the record or a question file: what needs a ruling is `needs_user`, and the log's own problems are
  `integrity`.
- Never start an agent or a skill that starts one or that talks to the owner: the report and its `OUTCOME` line are
  the whole answer.
- Never run `just verify` in the foreground, never a run beside another, never kill a `running` run of any stage.
- Never take a partial run, a `--pair sqlite-memory` run or a run started on a dirty tree for the verdict.
- Never run `just wiring-tests` from here: the wiring test is its own gate, not `verify`'s.
- Never investigate the exit-132 flake.
- Never `git add -A`, `git add .` or `git add -f`.
