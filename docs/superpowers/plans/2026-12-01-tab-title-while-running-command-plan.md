# `just tab-title` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `just tab-title <text>` holds the current tab's title (herdr label and OSC title, iTerm2 pin, or OSC 0) at
`<text>` while it runs and gives the previous title back on Ctrl+C, SIGTERM, SIGHUP or a normal end.

**Architecture:** Two small read helpers are added beside the code that already writes titles: `herdr.tab_label` and
the iTerm2 worker's `--get`. A new tool, `omc/tools/tab_title.py`, reads what it will restore, installs the signal
handlers, sets the title, waits, and restores in one `finally`. A thin `tab-title` recipe in `omc/omc.just` runs it.

**Tech Stack:** Python 3 standard library (`signal`, `json`, `unittest`), `just`, `uv` (`omc_py`); the `iterm2`
package stays inside the worker.

**Spec:** `docs/superpowers/specs/2026-12-01-tab-title-while-running-command-design.md`

## Global Constraints

- Standard library only in `tab_title.py` and `herdr.py`; `iterm2` is imported only inside `iterm2_title.py`.
- Each tool's test sits beside it as `omc/tools/test_omc_<name>.py`, `unittest`, runnable on its own:
  `UV_PROJECT_ENVIRONMENT=.cache/venv uv run --project omc --frozen python -I -X pycache_prefix=.cache/pycache omc/tools/test_omc_<name>.py`
- Every tool module starts `HERE = …; sys.path.insert(0, HERE)` (python `-I` leaves the script's directory off the
  path), as the other tools do.
- External commands (`herdr`, the worker) run only through `ctx.run_bounded(argv, timeout=5)`; tests replace
  `Ctx.run_bounded`.
- The text reaches the tool as one argv element, never interpolated into a shell line.
- Line printed while waiting, exactly: `tab title '<text>' — Ctrl+C to restore` (stdout, after the title is set).
- Exit codes: 0 after a restore (a signal or a normal end, failed restore steps included); 2 on a refused text
  (empty, or a Unicode `Cc` character), nothing changed.
- No new skill: no `just plugin-skills`, no plugin version bump.

## Review Focus

1. **A herdr running inside iTerm2** (`TERM_PROGRAM=herdr`, `LC_TERMINAL=iTerm2`, a valid `ITERM_SESSION_ID`): only the
   herdr label and OSC 0 change, the iTerm2 worker is never run (Task 2's `test_herdr_inside_iterm2_never_runs_the_worker`).
2. **A second Ctrl+C during the restore**: the restore still finishes (Task 2's `test_signals_blocked_during_restore`).
3. **Ctrl+C reaching `just` and `uv` as well as the tool**: through the real recipe, the exit is 0 (or 130, which `just` 1.59 itself forces after a SIGINT; see the record) and `just` prints no
   error line (Task 3's `test_recipe_restores_on_sigint`).
4. **A text that starts with `-`** (`just tab-title -- -x` or `'-x'`): it is a title, not an option (Task 2's
   `test_text_starting_with_dash_is_a_title`).
5. **An iTerm2 pin that cannot be read** (no `ITERM_SESSION_ID`, or the worker exits 1): the title is still set, and at
   the end nothing is restored, with one stderr line (Task 2's `test_iterm2_unreadable_pin_is_left_with_one_line`).

---

### Task 1: Read what will be restored: `herdr.tab_label` and the worker's `--get`

Complexity: simple

**Files:**
- Modify: `omc/tools/herdr.py` (beside `name_tab`)
- Modify: `omc/tools/iterm2_title.py` (`get_title_variable`, `_run`, `main`, `USAGE`, the docstring's argv line)
- Modify: `omc/tools/terminals.py` (`worker_argv`)
- Test: `omc/tools/test_omc_herdr.py`, `omc/tools/test_omc_iterm2_title.py`

**Interfaces:**
- Produces: `herdr.tab_label(ctx: Ctx) -> str | None`. It runs `[<$HERDR_BIN_PATH or herdr>, "tab", "get", <$HERDR_TAB_ID>]`
  with `timeout=5` and returns the JSON's `result.tab.label` when that is a `str`. It returns `None` outside herdr
  (the same test as `name_tab`), on a non-zero exit, on `OSError`/`TimeoutError`, on bad JSON or a missing key. It
  never raises.
- Produces: `terminals.worker_argv(session_id, *, title=None, release=False, get=False) -> list[str]`. `get=True`
  ends the argv with `--get`. It raises `ValueError` unless exactly one of title, `release` or `get` is given.
- Produces: the worker CLI `iterm2_title.py --session-id ID --get`. It prints the tab's `user.omc_title` and a `\n`
  on stdout, or prints nothing when the variable is unset or empty, and exits 0. On an SDK error it prints the same
  fixed line `omc: iTerm2 title update failed` and exits 1. Exactly one of `--release`, `--get` or a title is
  accepted (exit 2 otherwise).
- Produces: `async iterm2_title.get_title_variable(connection, session_id, sdk) -> str | None`, which is
  `await tab.async_get_variable("user.omc_title")` on `_target_tab`.

- [x] **Step 1: Write the failing tests**

  In `test_omc_herdr.py`, a new `TabLabelTest` with a `Ctx(env=…, home=…)` whose `run_bounded` is a fake that records
  the argv:
  - `test_tab_label_reads_result_tab_label`: the fake returns rc 0 and stdout
    `{"id":"cli:tab:get","result":{"tab":{"label":"my-tab","tab_id":"wT:t1"},"type":"tab_info"}}`. The env is
    `{"TERM_PROGRAM": "herdr", "HERDR_TAB_ID": "wT:t1"}`. Assert the result is `"my-tab"` and the argv is
    `["herdr", "tab", "get", "wT:t1"]` with `timeout=5`.
  - `test_tab_label_uses_herdr_bin_path`: with `HERDR_BIN_PATH=/x/herdr`, `argv[0] == "/x/herdr"`.
  - `test_tab_label_none_outside_herdr`: env `{}`, and also `TERM_PROGRAM=herdr` without `HERDR_TAB_ID`. Both give
    `None`, and the fake is never called.
  - `test_tab_label_none_on_failure`: rc 1; stdout `not json`; stdout `{"result":{}}`; the fake raising `TimeoutError`;
    the fake raising `OSError`. Each gives `None`.

  In `test_omc_iterm2_title.py`:
  - `test_get_reads_the_omc_title_variable`: a fake `Tab` whose `async_get_variable(name)` records `name` and returns
    `"feature/x"`. `asyncio.run(get_title_variable(conn, sid, SDK))` is `"feature/x"`, and the name read is
    `"user.omc_title"`.
  - `test_main_get_prints_the_value`: with a fake `iterm2` module in `sys.modules`, a connection whose tab holds
    `"feature/x"`, `main(["--session-id", SID, "--get"])` returns 0 and stdout is `"feature/x\n"`. When the tab holds
    `None`, it returns 0 and stdout is `""`.
  - Extend `test_worker_argv_forms`: `worker_argv("abc", get=True) == [*base, "--get"]`, and
    `worker_argv("abc", title="t", get=True)` raises `ValueError`.
  - Extend `test_main_requires_exactly_one_of_release_or_title`: `--get --release` and `--get -- title` each return 2.
  - Extend `test_main_swallows_sdk_errors_with_the_fixed_stderr_line`: a third call with `--get` returns 1, gives the
    same line, and puts nothing on stdout.

- [x] **Step 2: Run them and see them fail**

  Run: `UV_PROJECT_ENVIRONMENT=.cache/venv uv run --project omc --frozen python -I -X pycache_prefix=.cache/pycache omc/tools/test_omc_herdr.py`
  and the same for `test_omc_iterm2_title.py`.
  Expected: `AttributeError` (`tab_label` / `get_title_variable`) and the argv and exit-code assertions FAIL.

- [x] **Step 3: Implement**

  - `tab_label`: mirror `name_tab`'s guard and its `try` around `run_bounded`, then `json.loads` and the key walk.
  - The worker: `_run(session_id, title, release, get)` returns the value for `get`. `main` prints it with
    `print(value)` only when it is a non-empty `str`. Argument check: exactly one of `args.release`, `args.get` or
    `args.title is not None`.
  - `worker_argv`: the `get` form and the one-of check.
  - Update the module docstrings' argv lines: `--session-id <id> (--release | --get | -- <title>)`. The worker's
    "Stdout is never used" becomes "stdout carries only `--get`'s value".

- [x] **Step 4: Run them and see them pass**

  The same two commands. Expected: every test OK, the old ones included.

- [x] **Step 5: Commit**

  ```bash
  git add -- omc/tools/herdr.py omc/tools/iterm2_title.py omc/tools/terminals.py omc/tools/test_omc_herdr.py omc/tools/test_omc_iterm2_title.py
  git commit -m "herdr.tab_label and the iTerm2 worker's --get read the title tab-title will restore"
  ```

### Task 2: The tool, `omc/tools/tab_title.py`

Complexity: medium

**Files:**
- Create: `omc/tools/tab_title.py`
- Test: `omc/tools/test_omc_tab_title.py`

**Interfaces:**
- Consumes: `herdr.tab_label`, `herdr.name_tab(ctx, label) -> bool | None`, `terminals.worker_argv(..., get=True)`,
  `terminals.iterm2_session_id(env)`, `terminals.detect_terminal(env)`, `terminals.OscTerminal`,
  `terminals.Iterm2Terminal.set_title(ctx, title) -> bool`, `terminal_title.validate_title(title) -> str | None`,
  `toolctx.Ctx`.
- Produces: `tab_title.main(argv: list[str] | None = None) -> int`. It parses one positional `title` with argparse
  (the recipe passes `-- "$1"`, so a text starting with `-` is a title) and runs `run_tab_title(Ctx.from_env(), title)`.
- Produces: `tab_title.run_tab_title(ctx: Ctx, title: str, *, wait: Callable[[], None] = signal.pause) -> int`.
- Internal (names fixed for the tests): `capture(ctx) -> Saved`, `set_title(ctx, saved, title) -> None`,
  `restore(ctx, saved) -> None`. `Saved` is a frozen dataclass with `kind: str` (`"herdr"`, `"iterm2"` or `"osc"`),
  `label: str | None` (herdr), `pin_read: bool` and `pin: str | None` (iTerm2), and `session_id: str | None`.

Behaviour, as the record says:
- **Picking the kind.** herdr first (`TERM_PROGRAM == "herdr"` and `HERDR_TAB_ID`), else `detect_terminal(ctx.env).name`.
- **herdr.** `capture` reads `tab_label`. `set_title` runs `name_tab(ctx, title)` and then
  `OscTerminal().set_title(ctx, title)`. `restore` runs `name_tab(ctx, saved.label)` when the label was read. With
  no label read, or a failed rename, it prints one stderr line and nothing else. It sends no OSC.
- **iTerm2.** `capture`: with a valid session id it runs the worker's `--get` (5 s). rc 0 gives `pin_read=True` and
  `pin` = the stripped stdout, or `None` when that is empty. Anything else gives `pin_read=False`. `set_title` uses
  `Iterm2Terminal().set_title(ctx, title)` (its own fallback line and OSC 0 stand). `restore`, when `pin_read`, runs
  the worker with `title=pin`, or with `release=True` when `pin` is `None`. When the pin was not read, or the worker
  fails, it prints one stderr line.
- **osc.** `set_title` uses `OscTerminal().set_title`. `restore` does nothing.
- **The order** in `run_tab_title`:
  1. Refuse an empty text or `validate_title(title)` with `omc: tab-title: <reason>` on stderr and return 2, before
     anything else.
  2. `capture`.
  3. Install handlers for `SIGINT`, `SIGTERM` and `SIGHUP` that raise a private `_Stop` exception.
  4. `set_title`.
  5. Print the line (flushed) and call `wait()`.
  6. In `finally`: `signal.pthread_sigmask(SIG_BLOCK, {INT, TERM, HUP})`, then `restore`, then put the previous mask
     and the previous handlers back.
  7. Return 0.

  `_Stop` and a normal return of `wait` both end in 0.

- [x] **Step 1: Write the failing tests** in `test_omc_tab_title.py`

  Fixture: a `Ctx(env=…, home=tmp)` whose `run_bounded` is a fake. It records each argv and answers by argv: `tab get`
  gives the label JSON, `tab rename` gives rc 0, and the worker's `--get` gives a configurable rc/stdout. stdout and
  stderr are captured with `contextlib.redirect_*`. `wait` is a function that records the calls made so far and then
  raises `_Stop`, or calls `os.kill(os.getpid(), signal.SIGINT)` for the real-signal case.
  - `test_osc_sets_title_prints_the_line_and_restores_nothing`: env `{}`. rc 0, stdout is
    `"\033]0;Hello\007" + "tab title 'Hello' — Ctrl+C to restore\n"`, and no `run_bounded` call.
  - `test_herdr_renames_and_gives_the_label_back`: env `TERM_PROGRAM=herdr, HERDR_TAB_ID=wT:t1`, label `"old"`. The
    calls in order are `tab get wT:t1`, `tab rename wT:t1 Hello`, `tab rename wT:t1 old`. stdout starts with
    `"\033]0;Hello\007"`. rc 0.
  - `test_herdr_unreadable_label_is_left_with_one_line`: `tab get` rc 1. It still renames to `Hello`, never renames
    back, prints exactly one stderr line, and returns rc 0.
  - `test_herdr_inside_iterm2_never_runs_the_worker`: herdr env plus `LC_TERMINAL=iTerm2` and a valid
    `ITERM_SESSION_ID`. No argv contains `iterm2_title.py`.
  - `test_iterm2_restores_the_previous_pin`: `TERM_PROGRAM=iTerm.app`, a valid `ITERM_SESSION_ID`, `--get` gives
    `"feature/x\n"`. The worker calls are `--get`, `-- Hello`, `-- feature/x`. rc 0.
  - `test_iterm2_without_a_pin_releases`: `--get` gives rc 0 with empty stdout. The last worker call ends `--release`.
  - `test_iterm2_unreadable_pin_is_left_with_one_line`: `--get` gives rc 1. It sets `Hello`, makes no third worker
    call, prints one stderr line, and returns rc 0. With no `ITERM_SESSION_ID` at all, the same holds (the set falls
    back to OSC 0 with `Iterm2Terminal`'s own line).
  - `test_refused_text_changes_nothing`: `""` and `"a\x07b"` each give rc 2, one stderr line starting
    `omc: tab-title:`, no stdout, and no `run_bounded` call.
  - `test_real_sigint_restores_and_exits_0`: herdr env, `wait` sends itself `SIGINT`. The restore rename happened,
    rc 0, and the handler for `SIGINT` afterwards is the one before the call.
  - `test_signals_blocked_during_restore`: a `restore` patched to record
    `signal.pthread_sigmask(signal.SIG_BLOCK, [])` shows `SIGINT`, `SIGTERM` and `SIGHUP` in it. After the call the
    mask is the previous one.
  - `test_text_starting_with_dash_is_a_title`: `main(["--", "-x"])` with a patched `run_tab_title` receives `"-x"`.

- [x] **Step 2: Run it and see it fail**

  Run: `UV_PROJECT_ENVIRONMENT=.cache/venv uv run --project omc --frozen python -I -X pycache_prefix=.cache/pycache omc/tools/test_omc_tab_title.py`
  Expected: `ModuleNotFoundError: No module named 'tab_title'`.

- [x] **Step 3: Implement `omc/tools/tab_title.py`** as the Interfaces and Behaviour above say. The module docstring
  names the recipe, the per-terminal behaviour and the exit codes, in the other tools' style.

- [x] **Step 4: Run it and see it pass**

  The same command. Expected: every test OK.

- [x] **Step 5: Commit**

  ```bash
  git add -- omc/tools/tab_title.py omc/tools/test_omc_tab_title.py
  git commit -m "tab_title.py holds a tab title until a signal and gives the previous one back"
  ```

### Task 3: The `tab-title` recipe in `omc/omc.just`

Complexity: simple

**Files:**
- Modify: `omc/omc.just` (a new recipe after `omc`)
- Test: `omc/tools/test_omc_tab_title.py` (a `RecipeTest` class)

**Interfaces:**
- Consumes: `omc/tools/tab_title.py`'s CLI (one positional text).
- Produces: `just tab-title TEXT`.

- [x] **Step 1: Write the failing tests** in `RecipeTest` (each skipped when `shutil.which("just")` or `"uv"` is `None`)

  - `test_recipe_is_listed`: `just --justfile <ROOT>/justfile --list` lists `tab-title`.
  - `test_recipe_restores_on_sigint`: start `just --justfile <ROOT>/justfile tab-title Hello` with `cwd=ROOT`,
    `start_new_session=True`, stdout/stderr piped, and an env of `os.environ` without `TERM_PROGRAM`, `LC_TERMINAL`,
    `ITERM_SESSION_ID`, `HERDR_TAB_ID`. Read stdout until `"Ctrl+C to restore"` appears (30 s deadline, since the
    first `uv run` may sync the venv). Then `os.killpg(proc.pid, signal.SIGINT)` and wait 10 s. Assert rc 0, that
    stdout holds `"\033]0;Hello\007"` before the line, and that stderr has no line starting `error:`.
  - `test_recipe_passes_the_text_as_one_argument`: the text `"a b; echo pwned"` with the same harness. stdout holds
    `"\033]0;a b; echo pwned\007"` and no line `pwned`.

- [x] **Step 2: Run it and see it fail**

  The Task 2 command. Expected: `RecipeTest` FAILs (`tab-title` not listed, `just` "no recipe").

- [x] **Step 3: Add the recipe**

  ```just
  # Hold this tab's title at TEXT while it runs (herdr: the tab's label and the pane's title; iTerm2: the pinned title; elsewhere OSC 0); Ctrl+C, SIGTERM or SIGHUP gives the previous title back (herdr's label, iTerm2's earlier pin or its default; elsewhere the shell's next prompt)
  [no-exit-message]
  [positional-arguments]
  @tab-title TEXT:
      {{omc_py}} omc/tools/tab_title.py -- "$1"
  ```

- [x] **Step 4: Run it and see it pass**

  The Task 2 command. Expected: every test OK. If `test_recipe_restores_on_sigint` shows `just` or `uv` turning the
  signal into a non-zero exit, fix that in the recipe (for example `exec` in a shebang body), never in the test.

- [x] **Step 5: Commit**

  ```bash
  git add -- omc/omc.just omc/tools/test_omc_tab_title.py
  git commit -m "just tab-title: hold a tab title while it runs, restored on Ctrl+C"
  ```
