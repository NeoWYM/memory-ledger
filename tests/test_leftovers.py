"""Tests for the `leftovers` frontmatter list: dashboard lines and validation."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from typing import Dict, List, Optional

from helpers import GOLDEN_DIR, TODAY, FixtureCase, ml, run_cli

PLACEHOLDER = "<TMP>"


def read(path: str) -> str:
    """Read a UTF-8 file."""
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def project(name: str, status: str, leftovers: List[str], extra: str = "") -> str:
    """Build a project memory file whose frontmatter lists the given leftovers."""
    items = "".join(f"    - {item}\n" for item in leftovers)
    return (
        f"---\nname: {name}\ndescription: d\nmetadata:\n  type: project\n"
        f"  status: {status}\n{extra}  leftovers:\n{items}---\n\nBody.\n"
    )


class LeftoversBase(FixtureCase):
    """Runtime-built paths: a scratch tree and a fake HOME, never a real path."""

    def setUp(self) -> None:
        """Create the scratch tree, the fake HOME and an isolated memory dir."""
        super().setUp()
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="ml-leftovers-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = os.path.join(self.root, "home")
        os.makedirs(self.home)
        os.environ["HOME"] = self.home
        self.task_dir = os.path.join(self.root, "tasks", "old-task")
        self.big_file = os.path.join(self.root, "big.out")
        self.missing = os.path.join(self.root, "gone")
        os.makedirs(self.task_dir)
        with open(self.big_file, "w", encoding="utf-8") as handle:
            handle.write("x")
        with open(os.path.join(self.home, "kept.txt"), "w", encoding="utf-8") as handle:
            handle.write("x")
        self.solo = os.path.join(self.root, "memory")
        os.makedirs(self.solo)

    def norm(self, text: str) -> str:
        """Replace the scratch prefix so output compares against a golden."""
        return text.replace(self.root, PLACEHOLDER)

    def solo_generate(self, files: Dict[str, str], locale: str = "en") -> str:
        """Generate a dashboard for a memory dir holding only `files`."""
        for name in os.listdir(self.solo):
            os.remove(os.path.join(self.solo, name))
        for name, text in files.items():
            with open(os.path.join(self.solo, name), "w", encoding="utf-8") as handle:
                handle.write(text)
        out = os.path.join(self.root, f"dash-{locale}.md")
        code, _, _ = run_cli(
            ["generate", "--memory-dir", self.solo, "--locale", locale,
             "--today", TODAY, "--output", out]
        )
        self.assertEqual(code, 0)
        return self.norm(read(out))

    def add_project(self, name: str, text: str) -> str:
        """Add an indexed project file to the fixture memory dir."""
        path = self.write(f"project_{name}.md", text)
        with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
            handle.write(f"- [{name}](project_{name}.md) — {name}\n")
        return path

    def validate(self, *args: str, locale: Optional[str] = None):
        """Run validate over the fixture dir."""
        extra = ["--locale", locale] if locale else []
        return run_cli(["validate", "--memory-dir", self.mem, *extra, *args])


class LeftoversGenerateTests(LeftoversBase):
    """Dashboard output."""

    def mixed_files(self) -> Dict[str, str]:
        """Terminal and non-terminal projects, existing and missing paths."""
        return {
            "project_done_exists.md": project(
                "done-exists", "done",
                [self.task_dir, self.big_file, self.missing],
                extra="  chores:\n    - an ordinary chore\n",
            ),
            "project_sup_home.md": project(
                "sup-home", "superseded", ["~/kept.txt", "~/not-there.txt"]
            ),
            "project_done_missing.md": project("done-missing", "done", [self.missing]),
            "project_active_exists.md": project("active-exists", "active", [self.task_dir]),
            "project_todo_exists.md": project("todo-exists", "todo", [self.big_file]),
        }

    def test_golden_en(self) -> None:
        """English output matches the leftovers golden file."""
        text = self.solo_generate(self.mixed_files(), "en")
        self.assertEqual(text, read(os.path.join(GOLDEN_DIR, "leftovers-en.md")))

    def test_golden_zh_tw(self) -> None:
        """zh-TW output matches the leftovers golden file."""
        text = self.solo_generate(self.mixed_files(), "zh-TW")
        self.assertEqual(text, read(os.path.join(GOLDEN_DIR, "leftovers-zh-TW.md")))

    def test_terminal_existing_path_gives_one_line_en(self) -> None:
        """A done project with an existing path adds exactly one chores line."""
        files = {"project_a.md": project("a", "done", [self.task_dir])}
        text = self.solo_generate(files, "en")
        line = f"- {self.task_dir} — [project_a.md](project_a.md) (leftover path still exists)"
        self.assertEqual(text.count(self.norm(line)), 1)
        self.assertEqual(text.count("](project_a.md)"), 1)

    def test_terminal_existing_path_gives_one_line_zh_tw(self) -> None:
        """The zh-TW locale renders the same single line."""
        files = {"project_a.md": project("a", "superseded", [self.big_file])}
        text = self.solo_generate(files, "zh-TW")
        line = f"- {self.big_file} — [project_a.md](project_a.md)（遺留路徑仍存在）"
        self.assertEqual(text.count(self.norm(line)), 1)
        self.assertEqual(text.count("](project_a.md)"), 1)

    def test_missing_path_gives_no_line(self) -> None:
        """The same project with a path that does not exist renders nothing."""
        files = {"project_a.md": project("a", "done", [self.missing])}
        for locale in ("en", "zh-TW"):
            self.assertNotIn("project_a.md", self.solo_generate(files, locale))

    def test_line_disappears_when_path_is_removed(self) -> None:
        """Removing the path is all it takes for the line to go away."""
        files = {"project_a.md": project("a", "done", [self.big_file])}
        self.assertIn("project_a.md", self.solo_generate(files))
        os.remove(self.big_file)
        self.assertNotIn("project_a.md", self.solo_generate(files))

    def test_non_terminal_existing_path_gives_no_line(self) -> None:
        """Only a closed project's leftovers are listed."""
        for status in ("active", "todo", "observing"):
            files = {"project_a.md": project("a", status, [self.task_dir])}
            for locale in ("en", "zh-TW"):
                text = self.solo_generate(files, locale)
                self.assertNotIn(self.norm(self.task_dir), text, status)

    def test_tilde_is_expanded_from_home(self) -> None:
        """A leading `~` resolves through $HOME before the existence check."""
        files = {"project_a.md": project("a", "done", ["~/kept.txt"])}
        self.assertIn("- ~/kept.txt — [project_a.md]", self.solo_generate(files))
        files = {"project_a.md": project("a", "done", ["~/absent.txt"])}
        self.assertNotIn("project_a.md", self.solo_generate(files))

    def test_directory_counts_as_existing(self) -> None:
        """Files and directories both count."""
        files = {"project_a.md": project("a", "done", [self.task_dir])}
        self.assertIn("project_a.md", self.solo_generate(files))

    def test_counts_line_includes_leftovers(self) -> None:
        """The summary counts leftover lines as chores."""
        files = {"project_a.md": project("a", "done", [self.task_dir, self.big_file])}
        for name, text in files.items():
            with open(os.path.join(self.solo, name), "w", encoding="utf-8") as handle:
                handle.write(text)
        code, out, _ = run_cli(
            ["generate", "--memory-dir", self.solo, "--today", TODAY,
             "--output", os.path.join(self.root, "d.md")]
        )
        self.assertEqual(code, 0)
        self.assertIn("2 chores", out)

    def test_parse_frontmatter_reads_leftovers_as_list(self) -> None:
        """`leftovers` is a list key like `chores`."""
        path = self.write("project_p.md", project("p", "done", ["/a/b", "~/c"]))
        self.assertEqual(ml.parse_frontmatter(path)["leftovers"], ["/a/b", "~/c"])
        self.assertIn("leftovers", ml.LIST_KEYS)

    def test_trailing_comment_is_ignored(self) -> None:
        """`- ~/x  # note` checks and shows the path without the comment."""
        files = {
            "project_a.md": project(
                "a", "done",
                [f"{self.task_dir}  # scratch", "~/kept.txt # note", "~/absent.txt  # gone"],
            )
        }
        text = self.solo_generate(files)
        self.assertIn(
            self.norm(f"- {self.task_dir} — [project_a.md](project_a.md)"
                      " (leftover path still exists)"), text)
        self.assertIn("- ~/kept.txt — [project_a.md](project_a.md) (leftover", text)
        self.assertNotIn("# scratch", text)
        self.assertNotIn("# note", text)
        self.assertNotIn("absent", text)
        self.assertEqual(ml.expand_leftover("~/work/tmp/  # scratch"),
                         os.path.join(self.home, "work/tmp/"))
        self.assertEqual(ml.expand_leftover("/p#q"), "/p#q")

    def test_quoted_path_with_trailing_comment(self) -> None:
        """Quotes left on by the list parser are removed once the comment is gone."""
        self.assertEqual(ml.expand_leftover('"~/work/tmp/"  # scratch'),
                         os.path.join(self.home, "work/tmp/"))
        self.assertEqual(ml.expand_leftover("'/srv/x' # c"), "/srv/x")

    def test_relative_path_is_never_shown(self) -> None:
        """A relative item is not checked against the cwd, whatever exists there."""
        cwd = os.path.join(self.root, "cwd")
        os.makedirs(os.path.join(cwd, "tasks", "old-task"))
        files = {"project_a.md": project("a", "done", ["tasks/old-task", "./tasks"])}
        old = os.getcwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, old)
        for locale in ("en", "zh-TW"):
            self.assertNotIn("project_a.md", self.solo_generate(files, locale))
        os.chdir(old)
        self.assertNotIn("project_a.md", self.solo_generate(files))


class LeftoversValidateTests(LeftoversBase):
    """Validator findings."""

    def test_absolute_and_tilde_paths_are_clean(self) -> None:
        """Absolute paths, `~` paths and an empty list pass with no extra output."""
        self.add_project("a", project("a", "done", [self.task_dir, "~/kept.txt"]))
        self.add_project("b", project("b", "done", []))
        code, out, err = self.validate()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(out.splitlines()), 4)

    def test_quoted_path_with_comment_is_clean(self) -> None:
        """A quoted absolute path followed by a comment is not a relative-path finding."""
        self.add_project("q", project("q", "done", ['"/srv/x"  # c', "'~/y' # d"]))
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_relative_path_is_a_finding(self) -> None:
        """A relative item is reported with file and item, exit 1."""
        self.add_project("rel", project("rel", "done", ["tasks/old-task"]))
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("not absolute paths", err)
        self.assertIn("project_rel.md: - tasks/old-task", err)

    def test_relative_path_localized(self) -> None:
        """The zh-TW locale reports it in Chinese."""
        path = self.add_project("rel", project("rel", "done", ["./x"]))
        code, _, err = self.validate(path, locale="zh-TW")
        self.assertEqual(code, 1)
        self.assertIn("非絕對路徑", err)
        self.assertIn("project_rel.md: - ./x", err)

    def test_relative_path_scoped_and_non_terminal(self) -> None:
        """Scoped runs and non-terminal projects are checked too."""
        path = self.add_project("rel", project("rel", "active", ["x/y"]))
        self.assertEqual(self.validate(path)[0], 1)

    def test_relative_path_warns_on_generate(self) -> None:
        """generate prints it as a warning and still exits 0."""
        self.add_project("rel", project("rel", "done", ["x/y"]))
        code, _, err = run_cli(["generate", "--memory-dir", self.mem, "--today", TODAY])
        self.assertEqual(code, 0)
        self.assertIn("not absolute paths", err)

    def test_scalar_value_is_a_finding(self) -> None:
        """`leftovers: /path` would be silently ignored, so it is reported."""
        text = (
            "---\nname: sc\ndescription: d\nmetadata:\n  type: project\n"
            f"  status: done\n  leftovers: {self.task_dir}\n---\n"
        )
        self.add_project("sc", text)
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("project_sc.md:7: leftovers:", err)
        self.assertIn("checkpoints/chores given a scalar value", err)
        code, _, err = self.validate(locale="zh-TW")
        self.assertEqual(code, 1)
        self.assertIn("純量值", err)

    def test_zero_indent_item_is_a_finding(self) -> None:
        """An unindented item under `leftovers:` is reported with its line."""
        text = (
            "---\nname: zi\ndescription: d\nmetadata:\n  type: project\n"
            f"  status: done\n  leftovers:\n- {self.task_dir}\n---\n"
        )
        self.add_project("zi", text)
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("zero-indent list item(s) under checkpoints/chores — indent", err)
        self.assertIn(f"project_zi.md:8: - {self.task_dir}", err)
        code, _, err = self.validate(locale="zh-TW")
        self.assertEqual(code, 1)
        self.assertIn("零縮排", err)

    def test_empty_forms_are_not_findings(self) -> None:
        """`leftovers: []` is a valid empty list, not a scalar finding."""
        text = (
            "---\nname: em\ndescription: d\nmetadata:\n  type: project\n"
            "  status: done\n  leftovers: []\n---\n"
        )
        self.add_project("em", text)
        self.assertEqual(self.validate()[0], 0)


if __name__ == "__main__":
    unittest.main()
