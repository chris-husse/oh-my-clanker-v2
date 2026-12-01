"""`just tab-title <text>`: hold the current tab's title at <text> while it runs, and give the previous one back on
Ctrl+C (SIGINT), SIGTERM, SIGHUP or a normal end. The recipe in `omc/omc.just` runs
`python -I omc/tools/tab_title.py -- <text>`, the text one argv element.

Per terminal (herdr is checked before `detect_terminal`, so a herdr inside iTerm2 never pins iTerm2's tab):
- herdr (`TERM_PROGRAM=herdr` with `HERDR_WORKSPACE_ID`): the workspace's label, the folder line of the Spaces sidebar,
  is read (`herdr.workspace_label`), the workspace renamed to <text> (`herdr.name_workspace`) and the pane's title set
  with OSC 0; at the end the label read is given back (a rename too: herdr has no way to hand the label back to its
  folder default), the pane's title left to the shell's next prompt. The branch line under it is herdr's own, from
  git; no herdr command sets it, so it stays.
- iTerm2: the pin (`user.omc_title`) is read through the worker's `--get`, <text> pinned (`Iterm2Terminal.set_title`,
  its OSC 0 fallback kept); at the end the earlier pin is pinned again, or the tab released when there was none,
  through `title.run_title_set` / `run_title_release` (a failed write leaves their failure marker, so the fish hook
  pins the branch again at the next prompt).
- elsewhere: OSC 0; nothing is sent at the end (the shell's next prompt puts its own title back).

While it waits it prints one line, `tab title '<text>' — Ctrl+C to restore`. A herdr rename to <text> that fails prints
one `omc: tab-title:` stderr line and the wait goes on. A restore step that cannot be done (the label or pin was not
read, the write failed) prints one `omc: tab-title:` stderr line and leaves the title as it is.
Exit 0 after a restore (failed restore steps included); 2 on a refused text (empty, or a Unicode `Cc` character),
nothing changed. A second signal during the restore is ignored. The standard library only."""
from __future__ import annotations

import argparse
import os
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves the script's directory off the path
import herdr  # noqa: E402
import title as omc_title  # noqa: E402
from terminal_title import validate_title  # noqa: E402
from terminals import Iterm2Terminal, OscTerminal, detect_terminal, iterm2_session_id, worker_argv  # noqa: E402
from toolctx import Ctx, Refusal  # noqa: E402

WORKER_TIMEOUT = 5
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class _Stop(Exception):
    """Raised by the signal handlers: end the wait and restore."""


@dataclass(frozen=True)
class Saved:
    """What `restore` gives back: herdr's `label`, or iTerm2's `pin` when `pin_read` (None: there was none)."""

    kind: str
    label: str | None = None
    pin_read: bool = False
    pin: str | None = None
    session_id: str | None = None


def _warn(text: str) -> None:
    print(f"omc: tab-title: {text}", file=sys.stderr)


def _kind(ctx: Ctx) -> str:
    if ctx.env.get("TERM_PROGRAM") == "herdr" and ctx.env.get("HERDR_WORKSPACE_ID"):
        return "herdr"
    return detect_terminal(ctx.env).name


def capture(ctx: Ctx) -> Saved:
    """Read what will be restored."""
    kind = _kind(ctx)
    if kind == "herdr":
        return Saved(kind="herdr", label=herdr.workspace_label(ctx))
    if kind == "iterm2":
        session_id = iterm2_session_id(ctx.env)
        if session_id is None:
            return Saved(kind="iterm2")
        try:
            proc = ctx.run_bounded(worker_argv(session_id, get=True), timeout=WORKER_TIMEOUT)
        except (OSError, TimeoutError):
            return Saved(kind="iterm2", session_id=session_id)
        if proc.returncode != 0:
            return Saved(kind="iterm2", session_id=session_id)
        pin = proc.stdout.removesuffix("\n")
        return Saved(kind="iterm2", pin_read=True, pin=pin or None, session_id=session_id)
    return Saved(kind="osc")


def set_title(ctx: Ctx, saved: Saved, title: str) -> None:
    if saved.kind == "herdr":
        if herdr.name_workspace(ctx, title) is not True:
            _warn("the herdr workspace was not renamed: `herdr workspace rename` failed")
        OscTerminal().set_title(ctx, title)
    elif saved.kind == "iterm2":
        Iterm2Terminal().set_title(ctx, title)
    else:
        OscTerminal().set_title(ctx, title)


def restore(ctx: Ctx, saved: Saved) -> None:
    if saved.kind == "herdr":
        if saved.label is None:
            _warn("the herdr workspace's label was not restored: it could not be read")
        elif herdr.name_workspace(ctx, saved.label) is not True:
            _warn("the herdr workspace's label was not restored: the rename failed")
    elif saved.kind == "iterm2":
        if not saved.pin_read or saved.session_id is None:
            _warn("the iTerm2 tab's title was not restored: its pin could not be read")
            return
        # Through `just omc title`'s own set and release, so a failed write leaves its failure marker and the fish
        # hook pins the branch again at the next prompt.
        try:
            if saved.pin is None:
                rc = omc_title.run_title_release(ctx)
            else:
                rc = omc_title.run_title_set(ctx, saved.pin)
        except Refusal:
            rc = 2
        if rc != 0:
            _warn("the iTerm2 tab's title was not restored: the iTerm2 API write failed")


def run_tab_title(ctx: Ctx, title: str, *, wait: Callable[[], None] = signal.pause) -> int:
    if not title:
        _warn("the text is empty")
        return 2
    reason = validate_title(title)
    if reason is not None:
        _warn(reason)
        return 2
    saved = capture(ctx)
    stopping = False

    def handler(signum, frame):
        nonlocal stopping
        if not stopping:  # a later signal, during the restore, does nothing
            stopping = True
            raise _Stop()

    previous = {sig: signal.getsignal(sig) for sig in SIGNALS}
    try:
        for sig in SIGNALS:
            signal.signal(sig, handler)
        set_title(ctx, saved, title)
        print(f"tab title '{title}' — Ctrl+C to restore", flush=True)
        wait()
    except _Stop:
        pass
    finally:
        stopping = True
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        try:
            restore(ctx, saved)
        finally:
            # Unblocked while the no-op handler is still installed, so a signal held during the restore is spent here.
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
            for sig, old in previous.items():
                signal.signal(sig, old)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hold this tab's title at TEXT until Ctrl+C, then restore it")
    parser.add_argument("title")
    args = parser.parse_args(argv)
    return run_tab_title(Ctx.from_env(), args.title)


if __name__ == "__main__":
    raise SystemExit(main())
