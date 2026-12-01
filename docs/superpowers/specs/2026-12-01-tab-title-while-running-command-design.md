# `just tab-title`: a tab title held while a command runs

A small change: the short design.

## Intent

`just tab-title 'Hello'` sets the current tab's title to `Hello` while it runs and puts the previous title back when it
ends, so the owner can label a tab (in herdr, iTerm2 or any other terminal) for as long as they need and get the default
back with Ctrl+C.

## Goals

- `just tab-title <text>` from any checkout of an omc2 project: a recipe in `omc/omc.just`, so it ships to every
  project on install and update.
- While it runs: one line, `tab title '<text>' — Ctrl+C to restore`, then it waits, doing nothing else.
- It restores the title on SIGINT (Ctrl+C), SIGTERM, SIGHUP (the tab or terminal closed) and a normal exit. A crash or
  SIGKILL may leave the title set.
- Per terminal:
  - **herdr** (`TERM_PROGRAM=herdr` with `HERDR_TAB_ID`): both the sidebar tab's label and the pane's OSC 0 title. The
    label it found (`herdr tab get <id>` › `label`) is read first and given back with `herdr tab rename` at the end;
    the pane's title is left to the shell's next prompt, as in any other terminal. herdr is checked before
    `detect_terminal`: a herdr started inside iTerm2 may inherit `LC_TERMINAL=iTerm2`, which `detect_terminal` reads
    as iTerm2, and this tool never pins the tab of iTerm2 that hosts herdr.
  - **iTerm2** (`detect_terminal` → `Iterm2Terminal`): the title is pinned through the API worker. On exit the title
    that was pinned before (the tab variable `user.omc_title`, usually the branch the fish hook pinned) is pinned
    again; with none pinned before, the tab is released to iTerm2's live default (`--release`). The fish hook does not
    re-pin by itself (it dispatches only when its desired request changes), so the tool must restore it.
  - **any other terminal**: OSC 0. Nothing is sent on exit: the shell's next prompt puts its own title back (the
    `fish_title` / `precmd` / `PROMPT_COMMAND` the omc shells define). Where no shell re-sends a title, `<text>` stays.

## Non-goals

- The xterm title stack (`CSI 22;0 t` / `CSI 23;0 t`).
- Re-arming the fish hook from the child process (impossible; restoring the previous pin makes it unnecessary).
- Setting a title from inside Claude Code (its Bash calls have no tty; the owner runs this in a terminal).
- A new skill (so no `just plugin-skills`, no plugin version bump).

## Constraints

- `omc/` ships to every project: the recipe in `omc/omc.just`, the tool under `omc/tools/`, run through `omc_py` like
  the other recipes; the e2e suite runs after the change.
- The standard library only in the tool; the `iterm2` package stays isolated in the worker (`iterm2_title.py`).
- Each Python tool has its test beside it (`omc/tools/test_omc_tab_title.py`).
- `just install` refuses a project whose justfile (or a file it imports) defines a recipe of `omc/omc.just`
  (`install/install.py`): a project with a `tab-title` recipe of its own has to rename it before its next update.
- Under fish, the title is sent after `just` has started, so fish's own preexec title has already been written and
  ours wins.

## Approaches

1. **A Python tool, `omc/tools/tab_title.py`, behind a thin `tab-title` recipe.** Picked. It reuses `detect_terminal`,
   `validate_title`, `herdr.name_tab` and the iTerm2 worker. The INT/TERM/HUP handlers, the set, the wait and the
   restore in one `finally` all sit in one testable module.
2. A bash recipe with `trap`. OSC and herdr are short in bash, but iTerm2 still needs the Python worker. That splits the
   logic across two languages, which the project's `test_omc_*.py` pattern cannot test. Dropped.
3. A `just omc title hold <text>` verb in `omc.py`, plus the recipe calling it. Dropped in the seed in favour of a
   recipe running its own tool. `just omc title` is the quiet, iTerm2-only helper of the fish hook, and its contract
   (no stdout, the cooldown) does not fit a foreground, every-terminal command.

## The parts decided

- **The recipe.** `tab-title TEXT` in `omc/omc.just`, `[no-exit-message]` and `[positional-arguments]`, running
  `{{omc_py}} omc/tools/tab_title.py` with the text as a shell argument (`"$1"`, as the other recipes pass `"$@"`),
  never interpolated into the command line.
- **herdr.** `omc/tools/herdr.py` gains `tab_label(ctx) -> str | None`: `herdr tab get $HERDR_TAB_ID`, the JSON's
  `result.tab.label`, 5 s at most, `None` outside herdr or on any failure. The restore uses the existing `name_tab`.
  When the label cannot be read, the tab is still renamed and, at the end, left as it is with one stderr line. The
  pane's title is `OscTerminal`'s OSC 0, written directly, not `detect_terminal`'s pick.
- **iTerm2.** The worker `omc/tools/iterm2_title.py` gains `--get`, which prints the tab's `user.omc_title` (nothing
  when unset) on stdout. Its stdout is used only for that one value; SDK errors stay swallowed into the one fixed
  stderr line. `terminals.worker_argv` gains the matching `get=True` form. The set uses `Iterm2Terminal.set_title`,
  which keeps its OSC 0 fallback; the restore is the worker's set with the previous value, or `--release` when there
  was none. When the pin cannot be read (no valid `ITERM_SESSION_ID`, the worker fails or times out), the title is
  still set and, at the end, the tab is left as it is with one stderr line, as with herdr's label.
- **The order.**
  1. Validate the text: an empty text (the tool's own check, as `title.py`'s `_title_problem`; `validate_title`
     lets it through), or one with a Unicode `Cc` character (`terminal_title.validate_title`), is refused with exit 2
     and changes nothing.
  2. Read what will be restored: the herdr label, the iTerm2 pin.
  3. Install the handlers.
  4. Set the title.
  5. Print the line and wait.
  6. On any of the endings, restore and exit.
- **Exit codes.** 0 after a restore on a signal or a normal end; 2 on a refused text. A restore step that fails prints
  one stderr line naming what was not restored and the exit stays 0, since the owner asked it to stop. A second signal
  during the restore is ignored until the restore finishes. The codes are the tool's; through `just tab-title`, just 1.59
  itself turns a Ctrl+C into exit 130 (silently, with `[no-exit-message]`).

## Left to the builder

- How the wait is written (`signal.pause()` or an `Event`), and how the tests drive the signals and fake the `herdr`
  and worker calls (the existing `test_omc_herdr.py` / `test_omc_terminals.py` fakes).
- The exact wording of the stderr lines.
- The recipe's comment line in `omc/omc.just` (the style of the other recipes) and any mention in the docs that
  list the recipes (the repository has no root `README`; `instructions/global.md` names the recipes of the pipeline).
