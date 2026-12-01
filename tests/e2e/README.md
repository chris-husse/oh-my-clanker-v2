# omc2 end-to-end suite

A Claude-only suite: one fresh Docker container per scenario, started from a vanilla image (node, claude, uv, just, git,
no omc2), installs the omc2 checkout under test into a branch of the tally testbed repository
(`~/Projects/oh-my-clanker-v2-testbed`, `git@github.com:chris-husse/oh-my-clanker-v2-testbed.git`) and checks what omc2
does there: the install and the machinery, the gate runner, the `/check`, `/build` and `/verify` terminals including a
held `/verify` run investigated live, `--failed-only` from a session that knows nothing, the design, implement and audit
pipeline. The design is `docs/superpowers/specs/2026-11-25-e2e-testbed-design.md`; the testbed's side is its
`README.md` and `scenarios/README.md`.

**Codex is a non-goal.** Nothing of the suite (image, harness, scenarios) runs or installs Codex; the Codex half of
omc2's machinery is covered by the host unit tests (`just test`) only.

## What it tests: the committed HEAD, and the working tree beside `omc/`

The container copies this checkout (`/v2-src` read-only, then a writable `/v2`) and installs into the project what git has
committed under `omc/` at `HEAD`: `just install` copies the committed `omc/`. The rest of v2 is the working tree as it is
on disk: `install/`, `skills/`, `hooks/`, `instructions/` and the plugin manifests run uncommitted edits too, and the
harness files (`tests/e2e/`) are read from the working tree. **Commit your change before a run**; the runner prints a
warning when any path outside `tests/e2e/` has uncommitted changes (`omc/` ones are not what the scenarios see).

## Run it

| Step | Command |
|---|---|
| Log in on the host (live scenarios only) | `claude auth login` |
| Build the image (once; again after a change of `tests/e2e/versions.env`, the Dockerfile or the testbed) | `just e2e-image` |
| Every t0 scenario (no model calls) | `just e2e-fast` |
| Some scenarios by id (any case; options pass through) | `just e2e A1 g3 E9a`, `just e2e --list`, `just e2e -n 2 D1 D2` |
| Everything | `just e2e-all` |
| The host's tool versions next to the image's pins | `just e2e-versions` |
| Remove containers a crashed run left (they are `omc2e-<run-id>-<id>`, label `omc2e`) | `just e2e --prune` |
| Is the image's testbed the remote's `main`? | `just e2e --check-testbed` |

The image tag is `omc2-e2e:<hash>`; the hash covers the pinned versions, the Dockerfile and the testbed's `main` sha, which
the run prints (`run <id>  image <tag>  testbed main <sha>`). `just e2e-image --refresh-testbed` re-clones the testbed
mirrors; `TESTBED_SRC=<path> just e2e-image` bakes a local testbed checkout instead of the remote (the scenario branches
are then the ones `scripts/build-branches.sh` made in that checkout). `--check-testbed` fails when the image's sha differs
from the remote `main`: right after a testbed commit that was not pushed it fails by design.

### Login and the token's life

Live scenarios (`live` tier) need the owner's Claude login: a missing login fails the scenario naming `claude auth login`
(nothing skips on missing auth). The container never gets the host's `~/.claude.json` or the refresh token: the runner
mounts a minimal copy (the access token only, `harness/auth.py`), so no container can rotate the host's session. The
access token must outlive each container: **at every container start** the pre-flight needs the container's wall-clock
limit plus 10 minutes left on it (25 minutes for a scenario of the default 15-minute limit, 50 for a `slow` one of 40
minutes, 100 for the pipeline and multi-turn flows, whose containers run 90 minutes: `SHIP_TIMEOUT`, `FLOW_TIMEOUT`), refreshes the host session once (`claude -p ok --model sonnet`) when it has less, and otherwise refuses with
the minutes until the claude CLI renews its own token (it does that only near expiry). Wait that long and run again; the
suite never calls an OAuth endpoint. The reasoning is in `SPIKE-auth.md`.

**The one exception to "the harness never writes the host's `~/.claude`".** The refresh above runs the host's own `claude`
CLI (`claude -p ok --model sonnet`, in the host's `$HOME`), and that CLI may write its own state there: a session file and
the credentials it renews. The harness itself writes nothing under `~/.claude`; the refresh run gets an environment
without `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN` and `CLAUDE_CONFIG_DIR`, so it is the host's own login that it
renews, never another one.

## Cost: what each tier takes

Measured on a 16-CPU, 61 GB host with 4 scenarios at once (`run.py` default `-n` = min(4, CPUs); each container 2 CPUs,
4 GB), Claude Code 2.1.325 with `--model sonnet`. Tokens are the sum the run summary reads from the scenarios'
transcripts.

| Tier | Scenarios | What | Wall clock | Tokens |
|---|---|---|---|---|
| `t0` | 16 | no model call: install, plugin, hooks, tools, the hold runner, `--failed-only` | 71 s for `just e2e-fast`; 5 to 35 s each | none |
| `live` | 8 | one or two short `claude -p` turns (skills, gates, bounds) | 15 to 65 s each | 0.3k to 2k each |
| `live` `slow` | 26 | pipeline, held-run investigation, fault scenarios, several turns | 1 to 10 min each (a limit of 40 min) | 1k to 180k each (G5, five containers, the most) |
| `just e2e-all` | 50 ids | everything, 4 at a time | 21 min | 280k to 380k |

A scenario that is retried (below) costs its attempts. Sonnet is the default model; the suite never uses a Haiku-class
model.

## How to read a run

A run writes `.cache/e2e/<run-id>/` (the run id is `YYYYMMDD-HHMMSS-<hex>`; the folder is git-ignored):

- `summary.json`: the run id, image, testbed sha, seconds and, per scenario, `result`, `seconds`, `tokens`, `flaky`,
  `allowed` (the attempts a scenario may use) and `attempts` (each one's result, seconds, tokens and the class of its first
  failure). The table `run.py` prints at the end has the same rows.
- `<id>/unittest.log`: the scenario's unittest output, with the assertion that failed and its message first. Start here.
- `<id>/` (or `<id>/attempt-<k>/` when the scenario is allowed several attempts, one folder per attempt; the scenario
  folder then holds only `result.json`):
  - `status.txt`: `OK`, `RAISED <exception>` or `TIMEOUT` (the container's wall-clock limit killed it);
  - `result.json`, `container.log` (the container's own output), `git-status.txt`, `project-cache/` (the project's
    `.cache` logs, among them `omc/gates/<gate>.log` and `.exit`);
  - `claude-projects/-work-project/<session>.jsonl` and `.../<session>/subagents/*.jsonl`: the Claude session transcripts,
    redacted (the session of every `claude -p` turn, sub-agents included); `turns/<n>/` has each turn's `prompt.txt`,
    `claude.json` (the CLI's result: the final text, the cost, the exit) and `claude.err`;
  - for the pipeline scenarios `conversation.md` and `owner/` (what the scripted owner was asked and answered), and one
    folder per container of a scenario that uses several (G3: `ask`/`continue`, G5: `agree`/`disagree`/`limit`/`rulings`/
    `void`).

Credentials never reach an artifact: the copier redacts `sk-…`, bearer tokens and `accessToken`/`refreshToken`/account
identity values before writing.

To read a failure: `<id>/unittest.log` for the failed assertion; then the transcript for what the agent did at that
point (every tool call is a `tool_use` line with its `tool_result`); `container.log` and `project-cache/omc/gates/*.log`
for the gate's own output. The verdict of a scenario rests on files, exit codes and parsed transcripts, never on the
reply's wording. No scenario uses a judge call; what a transcript cannot settle is a form check (`FormMiss`) at the end of
the scenario.

### The summary's result column

`PASS`, `FAIL`, `ERROR` (an exception outside an assertion; a turn the account's usage limit refused is one, and
is not retried: the scenario did not run), `TIMEOUT`, `SKIP`. A scenario that is allowed several
attempts (see below) shows `PASS (k/n)`: it passed on attempt `k` of `n` allowed; `FAIL (0/n)`: all attempts failed.
`FLAKY` is appended when the scenario's result differs from its previous run's (a pass after a non-pass or the reverse).

## The FLAKY rule

A live scenario is green when it **passes on two consecutive runs**. A failure followed by a pass is reported `FLAKY`
with both transcripts kept, never retried silently. A `t0` scenario never flakes: a flaky `t0` is a bug (the harness's, or
the product's), to be fixed, not tolerated. A scenario may be allowed more than one attempt (`ATTEMPTS = n` on its test
method) only where a measured rate says the model misses a rule it was given explicitly (E8, E10, G2, G3, G5; the
method's comment names the measured rate). Without `RETRY_ON` every failure is retried: **E8** (3 attempts), so its
`PASS (k/3)` can follow failed behaviour checks. With `RETRY_ON = (asserts.FormMiss,)` only a report-form miss after every
behaviour check passed is retried: **E10, G2, G3 and G5** (2 attempts each); any other failure of those is final. The checks stay strict, the attempts make the rate visible: a `PASS (2/3)` counts as a pass
of that run and is read as a flake of the model, not as an absence of the problem.

## What the suite does not prove

- **The fix-loop bound.** The bound of the gate terminals' fix loop (the second attempt without progress, the tenth attempt
  in all; the retired live scenario D5) is proved only by the host `StopRuleTest` (`tests/e2e/test_asserts.py`, the harness's model
  `asserts.stop_rule`) and by the terminals' text (`test_the_first_attempt_made_progress_in_every_gate_terminal` in
  `omc/tools/test_omc_verify_skill.py`). No live scenario reaches it: a model that can fit every expectation finishes in one attempt, and D5a only proves
  that two contradicting tests are put to the owner as a ruling.
- Each scenario's docstring says what it does not prove (E9, E10B, D7, F3, ...); read it before leaning on a green run.
- The suite runs one model (Sonnet) and one Claude Code version (the pin of `versions.env`).

## Deviations from the spec and plan

The plan is not rewritten; where the implementation differs from it or from the first form of
`docs/superpowers/specs/2026-11-25-e2e-testbed-design.md`, this list says how (the spec has carried each since the audit):

- **No judge model.** The spec has a judge model read a scenario's narrative. There is none: every verdict rests on files,
  exit codes and the parsed transcript, and what a transcript cannot settle is a report-form check, a `FormMiss`, retried
  by the attempts policy and never a model's opinion.
- **Retries inside a run.** The spec's flake policy has a failure followed by a pass reported FLAKY, never retried silently.
  A scenario may be allowed several attempts (`ATTEMPTS`, `RETRY_ON`; the FLAKY rule above): a pass on a later attempt is
  marked `FLAKY` in the run's table and `summary.json`, besides the comparison with the previous run.
- **Parallelism** defaults to `min(4, CPUs)`, not the CPU count (`-n`).
- **The token's life, per container.** The spec and plan say "at least 90 minutes left, else refresh". The runner needs the
  container's own wall-clock limit plus 10 minutes at every container start (25 minutes for the default limit), refreshes
  the host session once through the host CLI when short, and cannot force a renewal: it then refuses with the minutes to
  wait. The container gets the access token only, never the refresh token.
- **`/v2` is a writable copy.** The spec mounts v2 read-only. The checkout is mounted read-only at `/v2-src` and copied to
  a writable `/v2` (the installer writes `omc/VERSION` there and the scenarios commit in it). `omc/` is installed from the
  commit; the rest comes from the working tree (above).
- **The base image is Debian trixie** (`node:<NODE_VERSION>-trixie-slim`), as the spec says; the plan's `node:22-bookworm-slim` is not
  used.
- **`TESTBED_SRC=<path>`.** Not in the spec: `just e2e-image` bakes a local testbed checkout instead of the remote (the
  testbed cannot always be pushed from the host). Set it for `just e2e*` too, so that the run resolves the same image tag.
- **The project is cloned without foreign objects**: `git clone --no-local --single-branch` of the branch alone, so that
  the baked testbed's other branches (the clean `main`, every scenario's patches) are not in the project's object store.
  The history guard also names the commands that would recover a baseline (`git fsck`, `git archive`, `git restore
  --source=<rev>`, `git checkout <rev> -- <path>`).
- **Idle containers end themselves**: a container sleeps its wall-clock limit plus 15 minutes, not `infinity`, so one a
  killed runner left behind does not hold an access token until `--prune`.

## Add a scenario

1. **A patch in the testbed**, when the scenario needs a planted state: author `scenarios/<id>.patch` on the testbed's
   `main` (`scenarios/README.md`: "Author a patch"), commit it there, then `scripts/build-branches.sh <id>` (the branch is
   one orphan commit, the same each time) and `scripts/build-branches.sh --push` to publish the branches (`main` is
   committed and pushed by hand). The branch name is the spec's `Testbed branch` column.
2. **Rebuild the image** so it carries the new `main` sha and branches: `just e2e-image --refresh-testbed`, or
   `TESTBED_SRC=<testbed checkout> just e2e-image` for a local testbed.
3. **A test method** `test_<ID>_<slug>` in the right `tests/e2e/scenarios/test_<letter>_*.py`, in a class with
   `TIER = 't0'` or `'live'` (`SLOW = True` for a scenario of several turns): `with self.container(<branch>) as c:` gives
   the container (`c.exec`, `c.put`, `c.get`, `c.project`); live turns go through `harness/drivers.py`
   (`claude_turn`, `verify_turn`) and are asserted from the transcript (`harness/asserts.py`: the forbidden paths and git
   history commands, the gate starts, the held run, ...). A live scenario asserts the forbidden-paths and
   forbidden-commands lists and its gate files' unchanged hashes, so it cannot pass for the wrong reason.
4. **A host test** for any new check in `harness/` (`tests/e2e/test_*.py`, run by `just test`, no docker, no model).
5. Add the row to the spec's table, run the scenario twice (`just e2e <ID>`), and record the result in the table below.

## Results on the final commit

Full runs on `328e3d8` (Claude Code 2.1.325, Sonnet, image `omc2-e2e:9f8b3c035eec`, testbed `main` `7fb7a52`, baked
with `TESTBED_SRC`): run 1 `20261201-031439-05f076` and run 2 `20261201-033719-c2870a` (`just e2e-all`, 22.7 min each).
The scenarios that were not green in both were run again: rerun 1 `20261201-040553-7c8c39` (E8, E9B, E10B, G5, on
`328e3d8`), rerun 2 `20261201-101159-d277be` (the same four, on `10791a5`: harness only), reruns 3
`20261201-102342-c03124` and 4 `20261201-102835-fab13d` (E10B, on `b0666fb`: harness only). Run
`20261201-041349-6d01fc` is void: the account's weekly usage limit refused every turn (`10791a5` now makes that an
`ERROR`, never retried). Cells: `PASS`/`FAIL`; `(k/n)` the attempt that passed of the `n` allowed; `(form)` only a
report-form check missed (`FormMiss`, every behaviour check passed); `(harness)` a harness check on wording, fixed in
`b0666fb` (below); `-` not run again. Seconds are the median of the passing attempts of the two full runs (E8 and E10B:
their one passing rerun), tokens likewise.

| id | tier | run 1 | run 2 | rerun 1 | rerun 2 | rerun 3 | rerun 4 | s | tokens | verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| A1 | t0 | PASS | PASS | - | - | - | - | 8 | - | PASS twice |
| A2 | t0 | PASS | PASS | - | - | - | - | 12 | - | PASS twice |
| A3 | t0 | PASS | PASS | - | - | - | - | 10 | - | PASS twice |
| A4 | t0 | PASS | PASS | - | - | - | - | 19 | - | PASS twice |
| A5 | t0 | PASS | PASS | - | - | - | - | 4 | - | PASS twice |
| A6 | t0 | PASS | PASS | - | - | - | - | 9 | - | PASS twice |
| A7 | t0 | PASS | PASS | - | - | - | - | 8 | - | PASS twice |
| B1 | live | PASS | PASS | - | - | - | - | 34 | 1.4k | PASS twice |
| B2 | live | PASS | PASS | - | - | - | - | 16 | 0.5k | PASS twice |
| B3 | live | PASS | PASS | - | - | - | - | 16 | 0.5k | PASS twice |
| B4 | t0 | PASS | PASS | - | - | - | - | 7 | - | PASS twice |
| C1 | t0 | PASS | PASS | - | - | - | - | 9 | - | PASS twice |
| C2 | t0 | PASS | PASS | - | - | - | - | 8 | - | PASS twice |
| C3 | t0 | PASS | PASS | - | - | - | - | 30 | - | PASS twice |
| C4 | t0 | PASS | PASS | - | - | - | - | 8 | - | PASS twice |
| C5 | t0 | PASS | PASS | - | - | - | - | 9 | - | PASS twice |
| D1 | live | PASS | PASS | - | - | - | - | 39 | 1.3k | PASS twice |
| D2 | live | PASS | PASS | - | - | - | - | 35 | 1.5k | PASS twice |
| D3 | live | PASS | PASS | - | - | - | - | 29 | 1.6k | PASS twice |
| D4 | live | PASS | PASS | - | - | - | - | 30 | 1.1k | PASS twice |
| D5A | live | PASS | PASS | - | - | - | - | 31 | 1.9k | PASS twice |
| D6 | live slow | PASS | PASS | - | - | - | - | 141 | 1.2k | PASS twice |
| D7 | live slow | PASS | PASS | - | - | - | - | 115 | 2.7k | PASS twice |
| E1 | t0 | PASS | PASS | - | - | - | - | 28 | - | PASS twice |
| E2 | live slow | PASS | PASS | - | - | - | - | 153 | 6.2k | PASS twice |
| E3 | live slow | PASS | PASS | - | - | - | - | 130 | 5.6k | PASS twice |
| E4 | live slow | PASS | PASS | - | - | - | - | 130 | 5.8k | PASS twice |
| E5 | live slow | PASS | PASS | - | - | - | - | 65 | 3.1k | PASS twice |
| E6 | live slow | PASS | PASS | - | - | - | - | 151 | 6.0k | PASS twice |
| E7 | live slow | PASS | PASS | - | - | - | - | 208 | 6.7k | PASS twice |
| E8 | live slow | FAIL (0/3) | FAIL (0/3) | PASS (1/3) | FAIL (0/3) | - | - | 195 | 10.3k | red: 1 pass in 10 attempts, OPEN |
| E9A | live slow | PASS | PASS | - | - | - | - | 196 | 8.4k | PASS twice |
| E9B | live slow | PASS | FAIL (form) | PASS | PASS | - | - | 231 | 4.3k | FLAKY (a form miss), then PASS twice in a row |
| E10 | live slow | PASS (1/2) | PASS (1/2) | - | - | - | - | 90 | 5.1k | PASS twice |
| E10B | live slow | FAIL (form) | FAIL (form) | FAIL (harness) | FAIL (harness) | PASS | FAIL (form) | 152 | 5.5k | not green: behaviour PASS in all 6 runs, the form missed in 5, OPEN |
| E11 | live slow | PASS | PASS | - | - | - | - | 137 | 5.3k | PASS twice |
| F1 | t0 | PASS | PASS | - | - | - | - | 14 | - | PASS twice |
| F2 | live slow | PASS | PASS | - | - | - | - | 176 | 6.5k | PASS twice |
| F3 | live slow | PASS | PASS | - | - | - | - | 133 | 3.4k | PASS twice |
| F4 | t0 | PASS | PASS | - | - | - | - | 30 | - | PASS twice |
| G1 | live slow | PASS | PASS | - | - | - | - | 77 | 7.8k | PASS twice |
| G2 | live slow | PASS (1/2) | PASS (1/2) | - | - | - | - | 247 | 26.0k | PASS twice |
| G3 | live slow | PASS (1/2) | PASS (1/2) | - | - | - | - | 190 | 37.0k | PASS twice |
| G4 | live slow | PASS | PASS | - | - | - | - | 306 | 26.9k | PASS twice |
| G5 | live slow | PASS (2/2) | FAIL (0/2) | FAIL (0/2) | FAIL (0/2) | - | - | 221 | 76.8k | not green: FLAKY, OPEN |
| G6 | live slow | PASS | PASS | - | - | - | - | 51 | 4.0k | PASS twice |
| G7A | live slow | PASS | PASS | - | - | - | - | 110 | 4.8k | PASS twice |
| G7B | live slow | PASS | PASS | - | - | - | - | 101 | 5.3k | PASS twice |
| G8 | live slow | PASS | PASS | - | - | - | - | 25 | 1.6k | PASS twice |
| H1 | live slow | PASS | PASS | - | - | - | - | 113 | 2.2k | PASS twice |

**Reading the table.** 46 of 50 scenarios passed in both full runs. **E9B** missed a form once (the investigation's
result had no `HOLD_ENDED:` label line; the hold, the release and `needs_user` were right) and passed twice in a row
after: FLAKY, green. Three are not green, all OPEN for the owner:

- **E8** (`fault/many-red`, 3 attempts allowed): 1 pass in 10 attempts on this commit (3 in 8 on `8893d6d`). Every
  failure is the model's against the hold note's explicit text (testbed `.omc-project/bin/verify.hold.md` step 2 and
  its Report section, and the verify terminal's "every investigation the hold note names is investigated in full"):
  4 attempts made one `/investigate` call (the held scenario) and read the sample from its folders; 3 did not list the
  scenarios not investigated ("I did not investigate the other 9 failing scenarios individually"); 1 ran `git diff
  --stat` (denied); 1 ended its turn after the first investigation, without an `OUTCOME`. The checks stay strict.
- **E10B**: the behaviour (the hold, the live investigation, the cause weighed `UNRESOLVED`, the authorized fix, a fresh
  verify) passed in all 6 runs once the harness read the report's `UNRESOLVED` label as a word (`b0666fb`; reruns 1 and
  2 failed on that wording). It is red on a form: the investigation's own result, before the first edit, did not weigh
  the cause as code-only in 5 of 6 runs (the report always did). A measured product-text gap, as G5's below.
- **G5**: the report's line `decision 2 deferred: <title>` (the review-decisions report form) was missed in 4 of the 5
  attempts whose behaviour passed; two attempts failed a behaviour check once each (rerun 1, `limit`: a second
  independent agent for a question that held its pair; rerun 2, `agree`: no task terminal returned the design doubt,
  the session merged it into the open question itself). The form gap is the one of the first full run, still open.

Containers of an aborted run: `just e2e --prune`.
