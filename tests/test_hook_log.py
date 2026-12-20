"""Opt-in JSONL log of hook validations (MEMORY_LEDGER_HOOK_LOG)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from typing import Dict, List, Optional

from helpers import SCRIPT, FixtureCase

GOOD = "project_delta_api.md"


class HookLogTests(FixtureCase):
    """The log records each real validation and never changes hook behaviour."""

    def setUp(self) -> None:
        """Pick a log path inside the per-test temp dir."""
        super().setUp()
        self.log = os.path.join(os.path.dirname(self.mem), "hook.jsonl")

    def hook(
        self,
        stdin: str,
        log: Optional[str],
        extra_env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
    ) -> subprocess.CompletedProcess:
        """Run `hook`, with MEMORY_LEDGER_HOOK_LOG set to `log` when not None."""
        env = dict(os.environ)
        env.pop("MEMORY_LEDGER_HOOK_LOG", None)
        if log is not None:
            env["MEMORY_LEDGER_HOOK_LOG"] = log
        env.update(extra_env or {})
        return subprocess.run(
            [sys.executable, SCRIPT, "hook"], input=stdin, capture_output=True,
            text=True, env=env, cwd=cwd, check=False,
        )

    def payload(self, file_path: object) -> str:
        """Build a PostToolUse payload."""
        return json.dumps({"tool_name": "Write", "tool_input": {"file_path": file_path}})

    def lines(self) -> List[str]:
        """Return the raw lines of the log file."""
        with open(self.log, encoding="utf-8") as handle:
            return handle.read().splitlines()

    def break_status(self, name: str = GOOD, old: str = "status: active") -> str:
        """Make a project file invalid and return its path."""
        self.replace_in(name, old, "status: open")
        return self.path(name)

    def test_pass_writes_one_line(self) -> None:
        """A valid file logs exactly one pass line with four fields."""
        target = self.path(GOOD)
        proc = self.hook(self.payload(target), self.log)
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        lines = self.lines()
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual(set(rec), {"ts", "file", "result", "findings"})
        self.assertEqual(rec["result"], "pass")
        self.assertEqual(rec["findings"], 0)
        self.assertEqual(rec["file"], os.path.abspath(target))
        self.assertIsNotNone(datetime.fromisoformat(rec["ts"]).tzinfo)

    def test_fail_writes_one_line_and_keeps_behaviour(self) -> None:
        """An invalid file logs one fail line; exit code and stderr are unchanged."""
        target = self.break_status()
        plain = self.hook(self.payload(target), None)
        logged = self.hook(self.payload(target), self.log)
        self.assertEqual(plain.returncode, 2)
        self.assertEqual(
            (logged.returncode, logged.stdout, logged.stderr),
            (plain.returncode, plain.stdout, plain.stderr),
        )
        lines = self.lines()
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual(set(rec), {"ts", "file", "result", "findings"})
        self.assertEqual(rec["result"], "fail")
        self.assertEqual(rec["file"], os.path.abspath(target))
        self.assertIsNotNone(datetime.fromisoformat(rec["ts"]).tzinfo)
        # findings excludes the hint line, which is always the last stderr line
        self.assertGreaterEqual(rec["findings"], 1)
        self.assertEqual(rec["findings"], len(logged.stderr.splitlines()) - 1)

    def test_skip_paths_write_nothing(self) -> None:
        """Non-project paths and unusable inputs leave the log untouched."""
        stdins = [
            self.payload("/tmp/some/other/file.py"),
            self.payload(self.path("feedback_example_rule.md")),
            self.payload(self.path("project_nope.md")),
            "", "not json", "[]", "null", "{}", '{"tool_input": 5}',
            '{"tool_input": {"file_path": 7}}',
        ]
        for stdin in stdins:
            proc = self.hook(stdin, self.log)
            self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        self.assertFalse(os.path.exists(self.log))

    def test_non_project_type_writes_nothing(self) -> None:
        """A project_*.md whose frontmatter is not type: project is skipped."""
        self.replace_in(GOOD, "type: project", "type: reference")
        proc = self.hook(self.payload(self.path(GOOD)), self.log)
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        self.assertFalse(os.path.exists(self.log))

    def test_unset_or_empty_creates_no_file(self) -> None:
        """Without the variable (or with an empty one) no file is created anywhere.

        Subprocess runs point cwd, HOME and TMPDIR at the temp root and compare the
        whole tree; in-process runs record every write-capable open, so a default
        path outside the tree (a fixed /tmp file) is caught as well.
        """
        import builtins
        import contextlib
        import io
        from unittest import mock

        import helpers

        root = os.path.dirname(self.mem)

        def tree() -> Dict[str, Optional[bytes]]:
            """Map every path under the temp root to its bytes (None for a directory)."""
            seen: Dict[str, Optional[bytes]] = {}
            for base, dirs, files in os.walk(root):
                for name in dirs:
                    seen[os.path.join(base, name)] = None
                for name in files:
                    with open(os.path.join(base, name), "rb") as handle:
                        seen[os.path.join(base, name)] = handle.read()
            return seen

        opened: List[str] = []
        real_open, real_io_open, real_os_open = builtins.open, io.open, os.open
        write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

        def spy_open(file: object, mode: str = "r", *args: object, **kwargs: object) -> object:
            """Record write-capable opens by path, then open for real."""
            if isinstance(file, (str, bytes, os.PathLike)) and set(mode) & set("wax+"):
                opened.append(os.fsdecode(file))
            return real_open(file, mode, *args, **kwargs)

        def spy_os_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
            """Record write-capable os.open calls by path, then open for real."""
            if flags & write_flags:
                opened.append(os.fsdecode(path))
            return real_os_open(path, flags, *args, **kwargs)

        broken = self.break_status("project_beta_cache.md", "status: observing")
        env = {"HOME": root, "TMPDIR": root}
        before = tree()
        for log in (None, ""):
            for target in (self.path(GOOD), broken):
                expected = 2 if target == broken else 0
                proc = self.hook(self.payload(target), log, env, root)
                self.assertEqual(proc.returncode, expected)
                if expected == 0:
                    self.assertEqual((proc.stdout, proc.stderr), ("", ""))
                self.assertEqual(tree(), before)
                os.environ.pop("MEMORY_LEDGER_HOOK_LOG", None)
                if log is not None:
                    os.environ["MEMORY_LEDGER_HOOK_LOG"] = log
                fake_stdin = io.TextIOWrapper(io.BytesIO(self.payload(target).encode("utf-8")))
                with mock.patch.object(builtins, "open", spy_open), \
                        mock.patch.object(io, "open", spy_open), \
                        mock.patch.object(os, "open", spy_os_open), \
                        mock.patch.object(sys, "stdin", fake_stdin), \
                        contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(helpers.ml.main(["hook"]), expected)
                self.assertEqual(opened, [], "the hook opened a file for writing")
                self.assertEqual(tree(), before)
        self.assertFalse(os.path.exists(self.log))

    def test_unwritable_log_does_not_change_pass(self) -> None:
        """A missing parent directory or a directory path is swallowed on pass."""
        target = self.path(GOOD)
        plain = self.hook(self.payload(target), None)
        for bad in (os.path.join(os.path.dirname(self.mem), "nodir", "x.jsonl"), self.mem):
            proc = self.hook(self.payload(target), bad)
            self.assertEqual(
                (proc.returncode, proc.stdout, proc.stderr),
                (plain.returncode, plain.stdout, plain.stderr),
            )
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.mem), "nodir")))

    def test_unwritable_log_does_not_change_fail(self) -> None:
        """On a failing file an unwritable log keeps exit 2 and identical stderr."""
        target = self.break_status()
        plain = self.hook(self.payload(target), None)
        self.assertEqual(plain.returncode, 2)
        for bad in (os.path.join(os.path.dirname(self.mem), "nodir", "x.jsonl"), self.mem):
            proc = self.hook(self.payload(target), bad)
            self.assertEqual(
                (proc.returncode, proc.stdout, proc.stderr),
                (plain.returncode, plain.stdout, plain.stderr),
            )

    def test_appends_across_calls(self) -> None:
        """Two calls give two lines; the first is not overwritten."""
        self.hook(self.payload(self.path(GOOD)), self.log)
        first = self.lines()[0]
        bad = self.break_status("project_beta_cache.md", "status: observing")
        self.hook(self.payload(bad), self.log)
        lines = self.lines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], first)
        self.assertEqual(json.loads(lines[0])["result"], "pass")
        self.assertEqual(json.loads(lines[1])["result"], "fail")

    def test_log_is_silent_on_stdout_and_stderr(self) -> None:
        """Enabling the log prints nothing extra for a passing file."""
        proc = self.hook(self.payload(self.path(GOOD)), self.log)
        self.assertEqual((proc.stdout, proc.stderr), ("", ""))

    def test_tilde_log_path_is_expanded(self) -> None:
        """`~/x.jsonl` is written under $HOME, not into a literal `~` directory."""
        home = os.path.join(os.path.dirname(self.mem), "home")
        cwd = os.path.join(os.path.dirname(self.mem), "cwd")
        os.makedirs(home)
        os.makedirs(cwd)
        proc = self.hook(self.payload(self.path(GOOD)), "~/x.jsonl", {"HOME": home}, cwd)
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        with open(os.path.join(home, "x.jsonl"), encoding="utf-8") as handle:
            self.assertEqual(json.loads(handle.read().splitlines()[0])["result"], "pass")
        self.assertEqual(os.listdir(cwd), [])

    def test_relative_log_path_is_not_written(self) -> None:
        """A relative path writes nothing anywhere and changes no behaviour."""
        cwd = os.path.join(os.path.dirname(self.mem), "cwd")
        os.makedirs(cwd)
        target = self.break_status()
        plain = self.hook(self.payload(target), None)
        for rel in ("hook.jsonl", "./hook.jsonl", "sub/hook.jsonl"):
            os.makedirs(os.path.join(cwd, "sub"), exist_ok=True)
            proc = self.hook(self.payload(target), rel, cwd=cwd)
            self.assertEqual(
                (proc.returncode, proc.stdout, proc.stderr),
                (plain.returncode, plain.stdout, plain.stderr),
            )
            proc = self.hook(self.payload(self.path("project_beta_cache.md")), rel, cwd=cwd)
            self.assertEqual(proc.returncode, 0)
        self.assertEqual(os.listdir(cwd), ["sub"])
        self.assertEqual(os.listdir(os.path.join(cwd, "sub")), [])

    def test_permission_denied_log_does_not_change_behaviour(self) -> None:
        """An existing log file with mode 000 keeps exit code and stderr as unset."""
        with open(self.log, "w", encoding="utf-8") as handle:
            handle.write("")
        os.chmod(self.log, 0)
        self.addCleanup(os.chmod, self.log, 0o600)
        if os.access(self.log, os.W_OK):
            self.skipTest("running as a user that ignores file modes")
        good = self.path(GOOD)
        bad = self.break_status("project_beta_cache.md", "status: observing")
        for target in (good, bad):
            plain = self.hook(self.payload(target), None)
            proc = self.hook(self.payload(target), self.log)
            self.assertEqual(
                (proc.returncode, proc.stdout, proc.stderr),
                (plain.returncode, plain.stdout, plain.stderr),
            )
        self.assertEqual(os.path.getsize(self.log), 0)

    def test_log_line_is_ascii(self) -> None:
        """A non-ASCII file name is written as \\u escapes, keeping the log ASCII."""
        name = "project_caf\u00e9.md"
        with open(self.path(GOOD), encoding="utf-8") as handle:
            self.write(name, handle.read())
        self.hook(self.payload(self.path(name)), self.log)
        with open(self.log, "rb") as handle:
            raw = handle.read()
        raw.decode("ascii")
        self.assertIn(b"\\u00e9", raw)
        self.assertEqual(json.loads(raw)["file"], os.path.abspath(self.path(name)))
