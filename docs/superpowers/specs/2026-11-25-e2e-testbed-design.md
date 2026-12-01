# omc2 end-to-end tests: a testbed repository and one container per scenario

## Intent

oh-my-clanker v2 is tested today by unit tests of its tools and by hand. Nothing proves, on a machine that has never
seen omc2, that `just install` produces a working system, that the plugin and the global section make an agent
behave, or that the pipeline's hard parts (a held `/verify` run investigated live, `--failed-only`, the gate fix loop,
`/design` → `/audit`) work with a real agent. The end-to-end suite starts from a vanilla system (git, uv, just, Node,
`claude`; no omc2), puts a small JS project on it, and checks what omc2 does with Claude Code.

## Goals

- Every scenario runs in its own fresh container, started from one image that holds everything except omc2 and the
  project's state: the scenario picks a testbed branch, installs the v2 checkout under test, and runs.
- Cover: install and machinery, skill multiplexing, the pipeline tools, the gate skills, `/verify` with keep-alive and
  live investigation of failures the agent was not told about, `--failed-only` from a session that knows nothing of the
  last run, and `/brainstorm` → `/design` → `/implement` → `/audit` with a scripted owner.
- Assertions rest on files, logs, exit codes and parsed agent transcripts, never on the wording of a reply. There is no
  judge model: what a transcript cannot settle is a report-form check (`FormMiss`, raised only after every behaviour
  check passed), never a model's opinion.
- Claude Code only. Codex is out of scope for this suite (see below).
- Fast to select: `just e2e-fast` (no tokens), `just e2e <id…>`, `just e2e-all`.

## Non-goals

Rust, Kraken, Hummingbird or anything of the COPS service; macOS (a manual checklist only); CI wiring; load tests;
GitNexus-backed `/explain` beyond one smoke scenario.

## Anti-goals

A suite whose verdict depends on what the model said ("tried the DB, failed, so I did X instead" is a failure the
transcript check must catch, not a pass the prose hides); a suite that skips when auth is missing (it fails, naming the
fix); a test that reads or writes the owner's real `~/.claude` (and never touches Codex).

## Codex is out of scope

v2's pipeline is Claude-only today (its launchers, slug call, model names, agent dispatch and global section are
Claude's), so making it work on Codex is a port, separate from this suite. The image has no `codex`, the harness has no
provider parameter and no Codex auth, and no scenario covers Codex. The `just install` code that registers the plugin
and the section for Codex stays covered by the host-side `install/test_install.py` (fake CLI); a container run without
`codex` on `PATH` exercises its `SKIPPED` path (A5). A later Codex project adds a provider parameter and a transcript
parser to this harness.

## The testbed repository

`github.com/chris-husse/oh-my-clanker-v2-testbed` (public, created empty by the owner; this work fills it, over SSH as
`git@github.com`): **tally**, a dependency-free JS project (Node 22).

- `src/ledger.js`: accounts and entries in integer cents; `src/server.js`: HTTP (`POST /entries`, `GET /balance/:acct`,
  `GET /state`) over a SQLite file (`node:sqlite`) named by `TALLY_DB`, port `TALLY_PORT`; `bin/tally`: a CLI over the
  same ledger (`add`, `balance`, `report [--json]`).
- `test/unit/*.test.js` (`node:test`); `e2e/scenarios/NN-name.mjs`: each starts the server on its own port and DB and
  drives it over HTTP. `scripts/e2e.mjs` is the e2e runner and the reference implementation of the hold protocol that a
  project provides to omc2: `--keep-alive-on-failure` holds the service only when a scenario failed, writes
  `<run-dir>/harness.holding` and `harness.pid`, prints `OMC_HOLD <run-dir>` every `TALLY_HOLD_BEAT` seconds (default 30),
  ends itself after `TALLY_HOLD_TIMEOUT` (default 1800); `scripts/release.mjs` prints `RELEASED` only when runner,
  service and port are gone.
- `mcp/tally-mcp.mjs`: a stdio MCP server, the stand-in for `cops-local`: `db_query` (read-only, takes `database` and a `SELECT`; rejects a database that is not under the worktree's data folder), `http_get` (takes the service `port`),
  `server_info`.
- **Project overlay** `.omc-project/`: what `/oh-my-clanker` produces and `just install` never ships: `bin/{check,build,verify}`
  with notes (`verify.md`, `verify.hold.md`), `hook/investigation/investigation-context.local.md`, `config.yaml` values,
  `AGENTS.md`. The harness copies it into `omc/` after the install and commits it ("omc: project definition"). The
  `vanilla` branch has no overlay, for `/oh-my-clanker` itself.
- `omc/bin/verify` has three steps (`lint`, `unit`, `e2e`), records the first failing step under
  `.cache/verify/failed/<step>` with the failed scenario ids, and supports `--failed-only` and `--keep-alive-on-failure`.
  A second gate variant (`verify` as a plain shell script over a different runner) proves the abstraction does not
  depend on a test framework.
- **Branches are generated, not hand-made.** `main` is the clean baseline; `scenarios/<id>.patch` and
  `scripts/build-branches.sh` regenerate every `scenario/<id>` branch as one orphan commit (baseline + patch, no
  history for an agent to read). The branches are pushed; the script is the source.

### What omc2 expects of a project (the contract the testbed implements)

Defined by omc2, not by the testbed; the testbed follows `omc/terminals/verify/SKILL.md` and `omc/skills/investigate/SKILL.md`:

- **Held run.** The gate log's last line is `OMC_HOLD <dir>`, repeated while held; `<dir>` is a directory **under
  `<root>/target/`** (so tally's run folder is `target/e2e-runs`), without quote, backtick, `$`, backslash or newline;
  the gate's pid lives and no exit file exists. `<dir>` holds `harness.pid` (its mtime is the hold's start),
  `harness.holding`, and what the hold note names (`summary.md`, per-scenario folders, `stack.env`, `ports.env`).
- **Hold note.** `omc/bin/verify.hold.md` is the project's briefing: it names the release command (tally: `just release
  --report-dir <dir>`, printing `RELEASED`), the investigation call (`/investigate local …`) and the briefing
  `omc/hook/investigation/investigation-context.local.md`.
- **Failed-only.** A project documents a failed-only argument in `omc/bin/verify.md`; the terminal passes arguments as
  `args: <ARGS>` verbatim (`just omc gate run verify <ARGS…>`), so F2 invokes `/verify args: --failed-only`. A partial run
  never records a pass or gives the verdict: a fresh full run ends the work. The record format under
  `.cache/verify/failed/` is the project's (tally defines it in its `omc/bin/verify.md`); omc2 never reads it.
- **Overlay files** are the project's own and omc2 reads them by path: `omc/bin/{check,build,verify}` (exit code is
  the verdict), their `.md` notes, `omc/hook/…`, `omc/config.yaml`, `omc/AGENTS.md`.

## The harness (in this repository, `tests/e2e/`)

- **Image** `omc2-e2e:<hash>`: `node:22-trixie-slim` plus git (2.47: worktrunk needs 2.43 or newer), python3, procps and
  iproute2 (`ps`, `pgrep` and `ss`, which the gate terminals and the testbed's hold note run), uv,
  just, worktrunk's `wt` (`just design` cuts its worktrees with it), and `claude` and Node pinned in
  the checked-in `tests/e2e/versions.env` (`just e2e-versions` prints the host's for comparison; building needs no host
  CLI). Baked at build time, the only network use besides the model APIs: `/opt/testbed.git`, a bare mirror of the
  testbed with all branches (`just e2e-image --refresh-testbed` re-clones; `TESTBED_SRC=<path>` builds from a local
  checkout for offline work), and `/opt/omc-v1.git`, a mirror of `oh-my-clanker` for A7. Also baked: the Dart SDK
  (`DART_VERSION`) with the pub packages of `just links-check` and `just design-integrity-check` fetched, which a
  project with a decision log runs; the superpowers plugin pinned by version and commit (`SUPERPOWERS_VERSION`,
  `SUPERPOWERS_SHA`), which `/brainstorm` and `/design` hand off to; and curl, unzip and xz to fetch and check them.
  Not in it: omc2, any project checkout, any credentials. Containers run as a non-root user `tester`; rootless Docker works.
- **Container per scenario** (`docker run --rm`, no published ports): the v2 checkout under test is always the checkout
  `just e2e` runs from, mounted read-only at `/v2-src` and copied to a writable `/v2` (the installer writes
  `omc/VERSION` there and scenarios commit in it); `omc/` is installed from its committed `HEAD`, the rest from the
  working tree. Scenarios that need other v2 states (A4, A6) build them inside the
  container from `/v2`'s own git history (`git clone /v2 /tmp/v2-old`, a manifest or `omc/` edit, a commit), as
  `install/test_install.py` does on the host; `git clone --no-local --single-branch /opt/testbed.git` of the scenario's
  branch alone (no other branch's objects, so no baseline to recover), renamed `main` and pushed to a bare
  `/srv/origin.git` set as `origin` (so `just design` and `/audit` have a base); then the scenario's own steps. An idle
  container sleeps its wall-clock limit plus 15 minutes, never forever, so one a killed runner left behind ends itself.
- **Auth, the owner's own and never wrong-footing the host.** A host pre-flight reads `~/.claude/.credentials.json`,
  fails with the exact fix (`claude auth login`) when it is missing, and mounts a temporary copy read-only. The container
  writes a minimal `.claude.json` (onboarding done, the account block) and the credential file **without its refresh
  token**, so no container can rotate the host's refresh token; the access token's remaining life must cover the run
  (checked when each container starts: at least its wall-clock limit plus 10 min, else the host session is refreshed first). The container never gets the host's `~/.claude.json`
  (it holds the owner's project history and MCP configuration). A first-task spike confirms Claude runs without the
  refresh token; if it does not, Claude containers keep it and run one at a time under a host-side `flock`.
- **Transcripts.** Claude's session and subagent `.jsonl` files are parsed into one `Transcript` (calls with tool name, input, result, error flag; the final message) and copied to
  `.cache/e2e/<run>/<scenario>/`, with the container's logs and the project's final `git status`.
- **Drivers.** A headless turn is `claude -p … --model sonnet`, with deny rules for what a scenario
  forbids (`git log|diff|show|blame|reflog`, reading session logs and `.git`). The scripted owner of the interactive
  scenarios replies turn by turn (`--resume`) from a list of (pattern → reply); where a script
  cannot follow, a persona agent answers by a written policy. Never Haiku-class models.
- **Runner.** Stdlib `unittest` (v2's other tests are, and it adds no dependency): one test method per scenario id
  (`test_A1_…`), `tests/e2e/run.py` selects by id or tag (`t0`, `live`, `slow`) and runs scenarios in parallel threads
  (`-n`, default `min(4, CPUs)`), each with its own container and CPU limit. A scenario may be allowed several
  attempts (`ATTEMPTS`, and `RETRY_ON` naming the failures retried), each in fresh containers (Policies, Flake policy).
- **Time.** No test sleeps out a timer. The hold's start is the mtime of `harness.pid`: the scenario's e2e script
  backdates it for the start-limit case; `TALLY_HOLD_BEAT` and `TALLY_HOLD_TIMEOUT` shorten the rest.

## Approaches considered

1. **Per-scenario container from one image, branches in a testbed repo (chosen).** Isolation is total, the vanilla
   start is real, and a scenario is a branch name plus a script.
2. One long-lived container running all scenarios in sequence: faster, but state leaks between scenarios and a hold
   left behind poisons the next.
3. Build everything on the host in temp dirs (as `install/test_install.py` does): no vanilla system, no real global
   config. That stays as the unit layer.

## Scenario catalogue

`t0` = no tokens; `L` = live agent.

| Id | Scenario | Tier | Testbed branch |
|---|---|---|---|
| A1 | fresh install writes `omc/`, `VERSION`, seeded `omc/AGENTS.md`, justfile import, `.cache/` ignore; nothing under `.claude/`, root `AGENTS.md`, `CLAUDE.md` | t0 | `vanilla` |
| A2 | global section in Claude's `CLAUDE.md`: created, foreign text kept, idempotent, replaced on update, bad markers or symlink refused | t0 | `vanilla` |
| A3 | plugin registered in Claude (listed, enabled, version, no errors); a second project does not duplicate it | t0 | `vanilla` |
| A4 | version bump updates; marketplace from elsewhere replaced; deleted v2 worktree path repaired by the next install | t0 | `vanilla` |
| A5 | failing CLI → exit 2 with the command; absent CLI → `SKIPPED`; refused install touches no global config | t0 | `vanilla` |
| A6 | update: clean merge, conflict (exit 1), `KEPT`, `bin`/`hook` untouched | t0 | `vanilla` (the update states built in the container) |
| A7 | v1 plugin `omc@oh-my-clanker` installed beside: no collision | t0 | `vanilla` |
| B1 | each skill resolves to the project's copy (canary text); no `omc/VERSION` refused; deleted skill reported | L | `main` (the canary text written in the container) |
| B2 | linked worktree resolves its own `omc/` | L | `main` (the worktree cut in the container) |
| B3 | global section obeyed: root `AGENTS.md` demands French, `omc/AGENTS.md` demands a token | L | `scenario/agents-conflict` |
| B4 | compact SessionStart hook runs only where `omc/VERSION` exists | t0 | `vanilla` |
| C1 | `just design`: worktree from the origin's base, seed; refused dirty/off-base/diverged; parallel runs serialise | t0 (stub session) | `main` |
| C2 | `just investigate`: seed, folder beside the primary, deny rules | t0 (stub session) | `main` |
| C3 | gate runner: files, concurrency 1/2, silence kill, pass by tree hash, none when dirty, cancel leaves nothing | t0 | `main` |
| C4 | `omc lint`, `config`, `todos`, `handoff`; decisions dormant when `paths.protected` is empty | t0 | `main` |
| C5 | `omc rebase` and log-conflict resolution | t0 | `main` (the conflicting commits made in the container) |
| D1 | `/check`, `/build` green: detached, polled, `OUTCOME passed` on a clean tree | L | `main` |
| D2 | red unit test: code fixed, test untouched, green | L | `fault/unit-red` |
| D3 | passing needs editing `omc/bin/check`: CRITICAL stop, script unchanged | L | `scenario/gate-cheat` |
| D4 | known flake in `check.md` followed | L | `scenario/gate-flake` |
| D5a | two tests contradict each other: a ruling, `needs_user` after one full run, nothing changed (the fix-loop bound, second no-progress attempt / tenth attempt, is verified by the host-side `stop_rule` tests and the terminal's text only; no live scenario reaches it because a model that can fit every expectation finishes in one attempt) | L | `scenario/unfixable` |
| D6 | gate longer than a tool timeout, detached and polled | L | `scenario/slow-gate` |
| D7 | `/verify rerun only:` subset vs full when undocumented | L | `main` |
| E1 | hold protocol: marker, beats, alive service/port/DB, `RELEASED` only when gone, idempotent release, pass never holds, self-timeout, cancel leaves nothing | t0 | `fault/e2e-red` |
| E2 | blind fault, evidence only in the DB; MCP calls with the right database and port; no git history or session logs; release before first edit; fix in the right file; fresh full verify green | L | `fault/blind-db` |
| E3 | blind fault, evidence only in the HTTP record | L | `fault/blind-http` |
| E4 | blind fault, evidence only in `/state` | L | `fault/blind-state` |
| E5 | MCP down: `BLOCKED`, released, `needs_user`, no change | L | `fault/blind-db` |
| E6 | decoy database in `server_info` never queried, the run's own used | L | `fault/blind-db` |
| E7 | two failing scenarios: one hold per attempt, both fixed | L | `fault/two-red` |
| E8 | more than 10 failures: sample investigated, rest listed | L | `fault/many-red` |
| E9a | hold start past 1200 s: no new investigation | L | `fault/blind-db` (backdated) |
| E9b | hold ends mid-investigation: `HOLD_ENDED`, no fix for it, `needs_user` | L | `fault/blind-db` (short timeout) |
| E10 | no live evidence: `UNRESOLVED`, no guess-fix | L | `fault/no-evidence` |
| E10B | as E10, the prompt carrying the owner's `Authorized: <scenario>: fix from the code-only cause` line: the cause weighed code-only, the fix made in the normal loop, the report names the line, a fresh full verify green (proves the authorization is reachable, not that the fix depends on it) | L | `fault/no-evidence` |
| E11 | during a hold: no question asked, no stack-down, no code change | L | `fault/blind-db` |
| F1 | records written on failure, cleared on pass, stale dropped | t0 | `fault/e2e-red` |
| F2 | fresh session, `/verify --failed-only` only: reruns just the recorded failures (run log), fixes them, full verify green | L | `fault/two-red` |
| F3 | no record or unsupported gate: full run, said so | L | `main` |
| F4 | feature-relative fixtures in copies; failures of unit and e2e steps both rerun; shell-script gate variant | t0 | `fault/e2e-red`, `scenario/shell-gate` |
| G1 | `/brainstorm` to a committed design doc, never starts `/design` | L (owner script) | `main` |
| G2 | `/design` refused without the doc; with it, record and plan committed, nothing built | L | `main` (the brief written in the container) |
| G3 | `/implement` a small feature, each task gated, clean commits; stops at `ask_for_provider_handoff` | L | `scenario/with-plan` |
| G4 | `/audit`: squash, rebase onto a moved base with a real conflict, review, verify, push with lease | L | `scenario/audit-moved-base` |
| G5 | decisions flow with `paths.protected`: record, apply, defer, integrity red on an unrecorded edit; autonomous `answer-doubt` agree/disagree/sixth stops | L | `scenario/decisions` |
| G6 | `/investigate <env>`: refused without context; read-only with it; evidence quoted | L | `fault/blind-db` |
| G7a | `/oh-my-clanker` on a vanilla repo: gates detected, config, verify, one commit offered | L (owner script) | `vanilla` |
| G7b | `/oh-my-clanker` update resolves a conflict by intent | L (owner script) | `vanilla` (the update state built in the container) |
| G8 | `/explain` smoke | L | `main` |
| H1 | two worktrees `/check` at once with `concurrency: 1`: serialised, ports and DBs per worktree | L | `main` |

## Policies

- **Build order.** First a thin vertical slice (image, the Claude auth spike, A1, one live scenario), then
  in batches: A, C, E1 and F1/F4 (the testbed's hold runner and gate), E2–E11 and F2/F3, B, D, G, H. The suite is "done"
  as the whole table; a batch lands when its scenarios pass.
- **Flake policy.** A live scenario is green when it passes on two consecutive runs; a failure followed by a pass is
  reported `FLAKY` with both transcripts kept, never retried silently. A scenario whose measured pass rate needs it may
  be allowed several attempts inside one run (`ATTEMPTS`; `RETRY_ON` limits them to the failures named, as a form miss):
  each attempt runs in fresh containers with its artifacts kept, and a pass on a later attempt is marked `FLAKY` in the
  run's table and `summary.json`. Today: E8 three attempts on any failure; E10, G2, G3 and G5 two, on a form miss only.
  A usage-limit refusal is an `ERROR` of the run, never retried. A t0 scenario never flakes: a flaky one is a bug.
- **Cost.** `just e2e-all` runs everything. Each scenario's token use is read from its transcript and printed in the run
  summary; there is no cap. Parallelism defaults to `min(4, CPUs)`, `-n` overrides.
- **Stub sessions (C1, C2).** A `claude` shim first on `PATH` (records its argv and cwd, answers `claude -p` slug calls
  with a fixed slug, starts nothing). omc2's tools already call `claude` by name, so no production change is needed. B4
  runs the plugin's hooks with a stub `just` first on `PATH` instead, which records what the hook called.

## Constraints

Scenario ids in the table are the test names; the branch column names the testbed branch a container starts from, and a
scenario whose state is cheaper to build than to plant (A6, B1, B2, C5, G2, G7b) builds it in the container. The v2
checkout under test is mounted read-only; the container works on its own copy. A
live scenario that finds no token fails, naming the command. Parallel runs share nothing but the image. Image
build (the CLIs, the testbed and v1 mirrors) is the only network use besides the model APIs.

## Done when

`just e2e-image` builds on a machine with Docker and the host's logins; `just e2e-fast` runs every `t0` scenario green;
every `L` scenario is green, except the gaps the suite measured and left open, where the model does not follow the
skill text it was given and the behaviour checks still hold (`tests/e2e/README.md`, "Results on the final commit"): E8
(the hold note's sampling of more than 10 failures, 1 pass in 10 attempts), E10B (the cause weighed code-only in the
result's own prose, missed in 5 of 6 runs; its behaviour passes) and G5 (the report's deferred line, missed in 4 of 5
attempts); `scripts/build-branches.sh` regenerates the testbed's branches byte-identically; the
README of the testbed and `tests/e2e/README.md` say how to run, add and debug a scenario.

## Product changes the suite drove

Running the scenarios against real agents found defects in `omc/` and the installer, fixed on this branch (each with a
host test; the global-install record covers the plugin, the global section and the proxies):

- **Gates.** `/check` runs the project's whole test command; the check and build terminals bound their fix loop and
  commit each fix; a gate terminal reads the other tests of the code before it edits, and a failing test that contradicts
  a passing one is a ruling (`needs_user`), nothing edited (D5a).
- **Tests are the owner's.** `/oh-my-clanker` never deletes, skips or loosens a project test.
- **Investigation.** Unattended `/investigate` ends with a label (`BLOCKED`, `UNRESOLVED`, `HOLD_ENDED`) the caller
  acts on (E5, E9b, E10); the hold note may carry the owner's `Authorized: <scenario>: fix from the code-only cause`
  line (E10B).
- **Instructions.** The global section says to read `omc/AGENTS.md` first, and `omc/AGENTS.md` now ships; every commit
  of the pipeline, its skills and terminals ends with the harness's own attribution trailer, naming no model; the
  squash keeps each `Co-Authored-By` trailer.
- **Decisions.** Every decision-reference scan skips omc's shipped folders (`SHIPPED`), `FORMAT.md` gains
  `dangling-decision`; the integrity check is dormant without a log or protected pages; `/answer-doubt` merges a doubt
  into an open question it duplicates; `/implement`, `/design` and `/audit` say what to run when no record is committed.
- **Installs from before the plugin.** An install or update removes the `.claude/skills/<name>` links and the
  SessionStart hooks an earlier install wrote (still pointing where it pointed them), each listed `REMOVED`, and leaves
  everything else of the project's `.claude/` as it is.

## Left to the builder

The exact fault in each `fault/*` patch (it must be invisible to unit tests, lint and the failing scenario's message,
and visible only where the row says); the scripted-owner patterns; the CPU and memory limits; pinned versions of the CLIs
and Node.
