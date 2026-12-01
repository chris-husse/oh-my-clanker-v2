"""Tests of omc/tools/tab_title.py, `just tab-title <text>`: the title held per terminal (herdr's label and OSC 0,
iTerm2's pin, OSC 0 elsewhere), the previous one given back on a signal or a normal end. `run_bounded` is a fake that
logs each argv and answers by it (`herdr workspace get`, `herdr workspace rename`, the iTerm2 worker's `--get` and its writes);
`wait` raises the tool's `_Stop`, or sends the process a real SIGINT. Run from the repository root:
UV_PROJECT_ENVIRONMENT=.cache/venv uv run --project omc --frozen python -I -X pycache_prefix=.cache/pycache omc/tools/test_omc_tab_title.py"""
import contextlib
import io
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)  # python -I leaves the script's directory off the path
import tab_title  # noqa: E402
from toolctx import Ctx  # noqa: E402

SID = "w0t1p0:12345678-1234-1234-1234-123456789abc"
HERDR_ENV = {"TERM_PROGRAM": "herdr", "HERDR_WORKSPACE_ID": "wT"}
ITERM_ENV = {"TERM_PROGRAM": "iTerm.app", "ITERM_SESSION_ID": SID}
LABEL_JSON = '{"id":"cli:workspace:get","result":{"type":"workspace_info","workspace":{"label":"%s","workspace_id":"wT"}}}'
LINE = "tab title 'Hello' — Ctrl+C to restore\n"


def _is_worker(argv):
    return any(part.endswith("iterm2_title.py") for part in argv)


class Harness:
    """A Ctx with a fake `run_bounded`, the calls it saw, and the captured stdout and stderr of one run."""

    def __init__(self, env, *, label="old", rename_rc=0, get_rc=0, get_stdout="", fail_tail=None, tmp):
        """`label=None`: `herdr workspace get` exits 1. `rename_rc`: what `herdr workspace rename` exits with.
        `fail_tail`: a worker write with that tail exits 1."""
        self.calls = []
        self.fail_tail = fail_tail
        self.label = label
        self.rename_rc = rename_rc
        self.get_rc = get_rc
        self.get_stdout = get_stdout
        self.ctx = Ctx(env=env, home=Path(tmp), run_bounded=self.run)
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.seen_at_wait = None

    def run(self, argv, **kwargs):
        argv = list(argv)
        self.calls.append(argv)
        assert kwargs.get("timeout") == 5, kwargs
        if _is_worker(argv):
            if argv[-1] == "--get":
                return subprocess.CompletedProcess(argv, self.get_rc, self.get_stdout, "")
            if self.fail_tail is not None and argv[argv.index("--session-id") + 2:] == self.fail_tail:
                return subprocess.CompletedProcess(argv, 1, "", "")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1:3] == ["workspace", "get"]:
            if self.label is None:
                return subprocess.CompletedProcess(argv, 1, "", "boom")
            return subprocess.CompletedProcess(argv, 0, LABEL_JSON % self.label, "")
        if argv[1:3] == ["workspace", "rename"]:
            return subprocess.CompletedProcess(argv, self.rename_rc, "", "")
        raise AssertionError(f"unexpected argv {argv}")

    def stop(self):
        self.seen_at_wait = [list(c) for c in self.calls]
        raise tab_title._Stop()

    def go(self, title="Hello", wait=None):
        with contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            return tab_title.run_tab_title(self.ctx, title, wait=wait or self.stop)

    def worker_calls(self):
        return [c for c in self.calls if _is_worker(c)]

    def err_lines(self):
        return self.stderr.getvalue().splitlines()


class TabTitleTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def harness(self, env, **kwargs):
        return Harness(env, tmp=self.tmp, **kwargs)

    def test_osc_sets_title_prints_the_line_and_restores_nothing(self):
        h = self.harness({})
        self.assertEqual(h.go(), 0)
        self.assertEqual(h.stdout.getvalue(), "\033]0;Hello\007" + LINE)
        self.assertEqual(h.calls, [])
        self.assertEqual(h.stderr.getvalue(), "")

    def test_herdr_renames_and_gives_the_label_back(self):
        h = self.harness(dict(HERDR_ENV))
        self.assertEqual(h.go(), 0)
        self.assertEqual(h.calls, [
            ["herdr", "workspace", "get", "wT"],
            ["herdr", "workspace", "rename", "wT", "Hello"],
            ["herdr", "workspace", "rename", "wT", "old"],
        ])
        self.assertEqual(h.seen_at_wait, h.calls[:2])
        self.assertTrue(h.stdout.getvalue().startswith("\033]0;Hello\007"))
        self.assertTrue(h.stdout.getvalue().endswith(LINE))
        self.assertEqual(h.stderr.getvalue(), "")

    def test_herdr_unreadable_label_is_left_with_one_line(self):
        h = self.harness(dict(HERDR_ENV), label=None)
        self.assertEqual(h.go(), 0)
        renames = [c for c in h.calls if c[1:3] == ["workspace", "rename"]]
        self.assertEqual(renames, [["herdr", "workspace", "rename", "wT", "Hello"]])
        self.assertEqual(len(h.err_lines()), 1, h.stderr.getvalue())

    def test_herdr_failed_rename_says_so_and_still_waits(self):
        h = self.harness(dict(HERDR_ENV), rename_rc=1)
        self.assertEqual(h.go(), 0)
        self.assertIsNotNone(h.seen_at_wait)
        self.assertTrue(h.stdout.getvalue().endswith(LINE))
        ours = [line for line in h.err_lines() if line.startswith("omc: tab-title:")]
        self.assertEqual(len(ours), 2, h.stderr.getvalue())  # the rename to Hello, then the restore
        self.assertIn("not renamed", ours[0])

    def test_herdr_tab_without_workspace_id_is_osc_only(self):
        h = self.harness({"TERM_PROGRAM": "herdr", "HERDR_TAB_ID": "wT:t1"})
        self.assertEqual(h.go(), 0)
        self.assertEqual(h.calls, [])
        self.assertTrue(h.stdout.getvalue().startswith("\033]0;Hello\007"))

    def test_herdr_inside_iterm2_never_runs_the_worker(self):
        h = self.harness({**HERDR_ENV, "LC_TERMINAL": "iTerm2", "ITERM_SESSION_ID": SID})
        self.assertEqual(h.go(), 0)
        self.assertEqual(h.worker_calls(), [])
        self.assertTrue(h.stdout.getvalue().startswith("\033]0;Hello\007"))
        self.assertEqual(h.calls[-1], ["herdr", "workspace", "rename", "wT", "old"])

    def test_iterm2_restores_the_previous_pin(self):
        h = self.harness(dict(ITERM_ENV), get_stdout="feature/x\n")
        self.assertEqual(h.go(), 0)
        tails = [c[c.index("--session-id") + 2:] for c in h.worker_calls()]
        self.assertEqual(tails, [["--get"], ["--", "Hello"], ["--", "feature/x"]])
        self.assertEqual(h.stderr.getvalue(), "")

    def test_iterm2_restores_a_pin_with_edge_spaces_verbatim(self):
        h = self.harness(dict(ITERM_ENV), get_stdout="  x \n")
        self.assertEqual(h.go(), 0)
        self.assertEqual(h.worker_calls()[-1][-2:], ["--", "  x "])
        self.assertEqual(h.stderr.getvalue(), "")

    def test_iterm2_without_a_pin_releases(self):
        h = self.harness(dict(ITERM_ENV), get_stdout="")
        self.assertEqual(h.go(), 0)
        self.assertEqual(h.worker_calls()[-1][-1], "--release")
        self.assertEqual(len(h.worker_calls()), 3)

    def marker(self):
        return Path(self.tmp) / "title-failed" / SID.split(":", 1)[1]

    def test_iterm2_failed_restore_leaves_the_retry_marker(self):
        for get_stdout, tail in (("feature/x\n", ["--", "feature/x"]), ("", ["--release"])):
            with self.subTest(tail=tail):
                self.marker().unlink(missing_ok=True)
                h = self.harness(dict(ITERM_ENV), get_stdout=get_stdout, fail_tail=tail)
                self.assertEqual(h.go(), 0)
                self.assertEqual(h.worker_calls()[-1][h.worker_calls()[-1].index("--session-id") + 2:], tail)
                self.assertTrue(self.marker().is_file())  # the fish hook pins the branch again at the next prompt
                ours = [line for line in h.err_lines() if line.startswith("omc: tab-title:")]
                self.assertEqual(len(ours), 1, h.stderr.getvalue())

    def test_iterm2_restore_clears_an_old_marker(self):
        self.marker().parent.mkdir(parents=True)
        self.marker().write_text("old failure\n")
        h = self.harness(dict(ITERM_ENV), get_stdout="feature/x\n")
        self.assertEqual(h.go(), 0)
        self.assertFalse(self.marker().exists())
        self.assertEqual(h.stderr.getvalue(), "")

    def test_iterm2_unreadable_pin_is_left_with_one_line(self):
        h = self.harness(dict(ITERM_ENV), get_rc=1)
        self.assertEqual(h.go(), 0)
        tails = [c[c.index("--session-id") + 2:] for c in h.worker_calls()]
        self.assertEqual(tails, [["--get"], ["--", "Hello"]])
        self.assertEqual(len(h.err_lines()), 1, h.stderr.getvalue())
        self.assertTrue(h.stdout.getvalue().endswith(LINE))

        h = self.harness({"TERM_PROGRAM": "iTerm.app"})
        self.assertEqual(h.go(), 0)
        self.assertEqual(h.calls, [])
        self.assertTrue(h.stdout.getvalue().startswith("\033]0;Hello\007"))
        ours = [line for line in h.err_lines() if line.startswith("omc: tab-title:")]
        self.assertEqual(len(ours), 1, h.stderr.getvalue())
        others = [line for line in h.err_lines() if not line.startswith("omc: tab-title:")]
        self.assertEqual(len(others), 1, h.stderr.getvalue())  # Iterm2Terminal's own fallback line
        self.assertIn("OSC fallback", others[0])

    def test_refused_text_changes_nothing(self):
        for text in ("", "a\x07b"):
            with self.subTest(text=text):
                h = self.harness(dict(HERDR_ENV))
                self.assertEqual(h.go(text), 2)
                self.assertEqual(len(h.err_lines()), 1)
                self.assertTrue(h.err_lines()[0].startswith("omc: tab-title:"))
                self.assertEqual(h.stdout.getvalue(), "")
                self.assertEqual(h.calls, [])
                self.assertIsNone(h.seen_at_wait)

    def test_real_sigint_restores_and_exits_0(self):
        before = signal.getsignal(signal.SIGINT)
        h = self.harness(dict(HERDR_ENV))
        self.assertEqual(h.go(wait=lambda: os.kill(os.getpid(), signal.SIGINT)), 0)
        self.assertEqual(h.calls[-1], ["herdr", "workspace", "rename", "wT", "old"])
        self.assertIs(signal.getsignal(signal.SIGINT), before)
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(sig=sig):
                before = signal.getsignal(sig)
                h = self.harness(dict(HERDR_ENV))
                self.assertEqual(h.go(wait=lambda: os.kill(os.getpid(), sig)), 0)
                self.assertEqual(h.calls[-1], ["herdr", "workspace", "rename", "wT", "old"])
                self.assertIs(signal.getsignal(sig), before)

    def test_signals_blocked_during_restore(self):
        mask_before = signal.pthread_sigmask(signal.SIG_BLOCK, [])
        seen = []

        def recording_restore(ctx, saved):
            seen.append(signal.pthread_sigmask(signal.SIG_BLOCK, []))
            os.kill(os.getpid(), signal.SIGINT)  # a second Ctrl+C during the restore

        h = self.harness(dict(HERDR_ENV))
        with mock.patch.object(tab_title, "restore", recording_restore):
            self.assertEqual(h.go(), 0)
        self.assertEqual(len(seen), 1)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            self.assertIn(sig, seen[0])
        self.assertEqual(signal.pthread_sigmask(signal.SIG_BLOCK, []), mask_before)

    def test_normal_end_of_wait_restores(self):
        h = self.harness(dict(HERDR_ENV))
        self.assertEqual(h.go(wait=lambda: None), 0)
        self.assertEqual(h.calls[-1], ["herdr", "workspace", "rename", "wT", "old"])

    def test_text_starting_with_dash_is_a_title(self):
        seen = []
        with mock.patch.object(tab_title, "run_tab_title", lambda ctx, title: seen.append(title) or 0):
            self.assertEqual(tab_title.main(["--", "-x"]), 0)
        self.assertEqual(seen, ["-x"])


@unittest.skipUnless(shutil.which("just") and shutil.which("uv"), "just and uv are needed")
class RecipeTest(unittest.TestCase):
    """`just tab-title` through the real recipe, `just` and `uv` in the chain, in its own session and process group."""

    def _start(self, text):
        env = {k: v for k, v in os.environ.items() if k not in ("TERM_PROGRAM", "LC_TERMINAL", "ITERM_SESSION_ID", "HERDR_TAB_ID", "HERDR_WORKSPACE_ID")}
        return subprocess.Popen(
            ["just", "--justfile", os.path.join(ROOT, "justfile"), "tab-title", text],
            cwd=ROOT, env=env, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def _run_until_restore_line(self, text):
        """Start the recipe, wait for its line, send SIGINT to the whole group; returns (rc, stdout, stderr)."""
        proc = self._start(text)
        out = b""
        try:
            deadline = time.monotonic() + 30  # the first `uv run` may sync the venv
            while b"Ctrl+C to restore" not in out:
                left = deadline - time.monotonic()
                if left <= 0:
                    self.fail(f"no 'Ctrl+C to restore' line in 30 s; stdout {out!r}")
                if select.select([proc.stdout], [], [], left)[0]:
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    if not chunk:
                        break
                    out += chunk
            os.killpg(proc.pid, signal.SIGINT)
            rc = proc.wait(timeout=10)
            out += proc.stdout.read()
            err = proc.stderr.read()
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()
        return rc, out.decode(), err.decode()

    def test_recipe_is_listed(self):
        listing = subprocess.run(["just", "--justfile", os.path.join(ROOT, "justfile"), "--list"], cwd=ROOT,
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn("tab-title", listing.stdout)

    def test_recipe_restores_on_sigint(self):
        rc, out, err = self._run_until_restore_line("Hello")
        # just 1.59 itself exits 130 after any SIGINT it receives, whatever the recipe does (the tool exits 0);
        # 0 is accepted for a future just.
        self.assertIn(rc, (0, 130), err)
        self.assertIn("\033]0;Hello\007", out)
        self.assertLess(out.index("\033]0;Hello\007"), out.index("Ctrl+C to restore"))
        self.assertFalse([line for line in err.splitlines() if line.startswith("error:")], err)

    def test_recipe_passes_the_text_as_one_argument(self):
        rc, out, err = self._run_until_restore_line("a b; echo pwned")
        # just 1.59 itself exits 130 after any SIGINT it receives, whatever the recipe does (the tool exits 0);
        # 0 is accepted for a future just.
        self.assertIn(rc, (0, 130), err)
        self.assertIn("\033]0;a b; echo pwned\007", out)
        self.assertNotIn("pwned", [line.strip() for line in out.splitlines()])
        self.assertFalse([line for line in err.splitlines() if line.startswith("error:")], err)


if __name__ == "__main__":
    unittest.main()
