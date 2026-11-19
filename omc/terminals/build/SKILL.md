---
name: build
description: "Run the world build, `just build` (no tests), in the background; fix and rerun until a whole run on a clean tree exits 0. Ends with a report and its OUTCOME line."
---

# build

A terminal of the `omc/` pipeline, and the skill `/build`. It runs in a fresh subagent of the pipeline (/audit), or
inline in whoever ran `/build` (the owner, or an agent at any depth); either way it asks nothing of the owner: it runs
`just build`, fixes what fails, runs it again, and ends with its report and one `OUTCOME` line, its last line. The
pipeline reads the line, a caller by hand the report above it; `needs_user` is an outcome its caller reads and acts on,
never a question this skill puts.

**What it builds.** `just build` is the world build, no tests: `flutter build web` of `src/app` (the native builds run
through `just run <target>`), then the Worker's builds (`gates.py worker-build`: its packages, and per stage its Wasm
build, UAT's test build and prod's production build, bundled by `wrangler deploy --dry-run` into
`.cache/worker/bundle-<stage>` without deploying, no token and no network). It needs no Docker.

**Passing: exit code 0.** Any failing command fails the run; the report names the first failing command and its
error. `just build` writes no status file and takes no gate lock (D17): no tool can confirm its outcome, so the
orchestrator takes it as reported. The passing run is therefore always a whole `just build`, from its first command,
on a clean tree.

**Inputs** (in the prompt, one per line; each has a default, for a `/build` typed without them). `Root:` the worktree;
without it, `git rev-parse --show-toplevel` of the current directory. `commits: new` or `commits: amend`: how the fixes
are committed; without it, `new`. `why` (it may be absent): why the gate runs now; it frames the fixes and the report,
nothing more.

**A gate terminal's rules** (`check`, `build` and `verify` each say them):

- **It fixes and reruns inside itself.** An attempt is one whole run of `just build`. A failed attempt made progress
  when fewer commands or fewer errors fail than in the run before it (the first is compared with nothing). The
  terminal ends with `failed` at the tenth failed attempt, or at the second failed attempt that made no progress.
- **A fix repairs the code under test**, never the gate's definition: nothing under `src/tools/gates/`, never the
  `build` recipe of the justfile, never a build step dropped or a check of the build switched off to pass.
- **A fix that needs a guarded page** (a `.md` under `docs/architecture`, `docs/design`, `docs/screens` or
  `docs/stories`, or `port.yaml`) **or a ruling** edits nothing of it: the terminal commits the fixes it has made and
  returns `needs_user` with the question, its options and the answer it would pick.
- **Its fixes are committed before the run that gives the verdict**, so that the passing run is a run of a clean tree
  (`git status --porcelain` prints nothing before it starts). Each commit stages its paths by name,
  `git add -- <path>…`. With `commits: new`, one commit per fix, its subject `Fix: <what>`, its message ending with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. With `commits: amend`, `git commit --amend --no-edit` into
  the branch's one commit. A changed path this terminal did not write is neither committed nor discarded by it:
  `needs_user`, with the paths.
- **One build or test at a time on this machine**: one flutter build at a time, never in parallel with another build,
  test or render; `just build` takes no lock that would stop it, so this is the terminal's own discipline.

**Shell.** Variables do not survive between commands: run each in the root given, `(cd <root> && …)`. A build may
outlast a command timeout, so it always runs in the background, its output and then its exit line in a file:

```bash
(cd <root> && mkdir -p .cache/omc && rm -f .cache/omc/build.log && { nohup sh -c 'just build > .cache/omc/build.log 2>&1; echo "exit $?" >> .cache/omc/build.log' > /dev/null 2>&1 & echo $! > .cache/omc/build.pid; })
```

Then read it every 30 seconds until its last line is `exit <code>`:

```bash
(cd <root> && sleep 30 && tail -n 40 .cache/omc/build.log; kill -0 "$(cat .cache/omc/build.pid)" 2>/dev/null && echo running || echo gone)
```

`gone` with no exit line means the build died without one: the attempt starts again from step 1. Never start a second
build while the first is `running`.

## The loop

1. **Clean.** `git status --porcelain` prints nothing (else the rule above).
2. **Run** `just build` as above. `exit 0`: the outcome `passed`.
3. **Failed.** Read the first failing command and its error, and the errors after it. Fix the code, commit the fixes,
   and step 1 starts the next attempt.

## The outcome

The report above the line is prose for the orchestrator: the failing command and its error of each attempt, what each
fix changed and its commit. The last line is one of:

```text
OUTCOME {"outcome": "passed", "attempts": 1}
OUTCOME {"outcome": "failed", "summary": "flutter build web: lib/loan_view.dart:41: undefined name 'dueDay'"}
OUTCOME {"outcome": "needs_user", "question": "…", "options": ["…", "…"], "picked": "…"}
```

`attempts` counts the whole runs this terminal started, the passing one included; `summary` names the first failing
command of the last attempt and its error.

## Never

- Never edit `src/tools/gates/` or the `build` recipe, never drop a build step to pass.
- Never edit a guarded page or the log (`docs/reviews/design-decision-log.md`), never record a decision, never write a
  question file: what needs a ruling is `needs_user`.
- Never start an agent or a skill that starts one or that talks to the owner: the report and its `OUTCOME` line are
  the whole answer.
- Never run two builds at once, or a build beside a test or a render.
- Never `git add -A`, `git add .` or `git add -f`.
