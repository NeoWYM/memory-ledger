"""The read-only `agenda` subcommand: selection, order, dashboard agreement, safety."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

from helpers import SCRIPT, FixtureCase, ml, run_cli

D = "2026-03-15"


def project(
    name: str,
    status: Optional[str] = "active",
    observe_until: Optional[str] = None,
    checkpoints: Sequence[str] = (),
    chores: Sequence[str] = (),
    leftovers: Sequence[str] = (),
    desc: str = "desc",
) -> str:
    """Build a project memory file; status None leaves the key out."""
    lines = [f"---\nname: {name}\ndescription: {desc}\nmetadata:\n  type: project"]
    if status is not None:
        lines.append(f"  status: {status}")
    if observe_until:
        lines.append(f"  observe_until: {observe_until}")
    for key, values in (("checkpoints", checkpoints), ("chores", chores), ("leftovers", leftovers)):
        if values:
            lines.append(f"  {key}:")
            lines += [f"    - {value}" for value in values]
    return "\n".join(lines) + "\n---\n\nBody.\n"


class AgendaBase(FixtureCase):
    """Adds a scratch memory dir that holds only the files a test writes."""

    def setUp(self) -> None:
        """Create an empty memory dir and a scratch area for leftover paths."""
        super().setUp()
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="ml-agenda-"))
        self.addCleanup(self._rm_root)
        self.solo = os.path.join(self.root, "memory")
        os.makedirs(self.solo)
        self.here = os.path.join(self.root, "present")
        os.makedirs(self.here)
        self.gone = os.path.join(self.root, "absent")

    def _rm_root(self) -> None:
        """Remove the scratch tree (files first, then directories)."""
        for base, dirs, files in os.walk(self.root, topdown=False):
            for name in files:
                os.remove(os.path.join(base, name))
            for name in dirs:
                os.rmdir(os.path.join(base, name))
        os.rmdir(self.root)

    def put(self, directory: str, name: str, text: str) -> None:
        """Write one file into a directory."""
        with open(os.path.join(directory, name), "w", encoding="utf-8") as handle:
            handle.write(text)

    def agenda(self, directory: str, when: str, *extra: str) -> Dict[str, object]:
        """Run `agenda --json` in-process and return the parsed document."""
        code, out, err = run_cli(["agenda", "--memory-dir", directory, "--date", when, "--json", *extra])
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)


def item(
    kind: str, fname: str, name: str, status: str, when: Optional[str],
    days: Optional[int], text: str,
) -> Dict[str, object]:
    """Build one expected agenda item with every key."""
    return {
        "kind": kind, "file": fname, "name": name, "status": status,
        "date": when, "overdue_days": days, "text": text,
    }


class SelectionTests(AgendaBase):
    """ac1: boundaries, terminal projects, status-less files, field values."""

    def build(self) -> str:
        """Write the ac1 fixture (D = 2026-03-15) and return the leftover path used."""
        existing = os.path.join(self.here, "scratch dir")
        os.makedirs(existing)
        s = self.solo
        self.put(s, "project_a_live.md", project("live-a", "observing", "2026-03-13", desc="desc a"))
        self.put(s, "project_b_live.md", project("live-b", "observing", "2026-03-15"))
        self.put(s, "project_c_live.md", project("live-c", "observing", "2026-03-16"))
        self.put(s, "project_d_cps.md", project("d-cps", "active", checkpoints=[
            "2026-03-12 | minus three", "2026-03-14 | minus one", "2026-03-15 | on the day",
            "2026-03-16 | plus one", "2026-02-30 | impossible date", "not a dated checkpoint",
        ]))
        self.put(s, "project_e_chore.md", project("e-chore", "active", chores=["收尾：刪除暫存分支 🧹"]))
        self.put(s, "project_f_done.md", project(
            "f-done", "done", "2026-02-13", ["2026-03-14 | stale"], ["f chore text"]))
        self.put(s, "project_g_nostatus.md", project(
            "g-nostatus", None, "2026-01-01", ["2026-03-14 | no status"], ["g chore text"]))
        self.put(s, "project_h_closed.md", project(
            "h-closed", "superseded", leftovers=[f"{existing}  # old build", self.gone]))
        return existing

    def test_whole_objects_match_hand_written_document(self) -> None:
        """Every key of every item equals the expected document."""
        existing = self.build()
        expected = {
            "date": D,
            "items": [
                item("checkpoint", "project_d_cps.md", "d-cps", "active", "2026-03-12", 3, "minus three"),
                item("observe_until", "project_a_live.md", "live-a", "observing", "2026-03-13", 2, "desc a"),
                item("checkpoint", "project_d_cps.md", "d-cps", "active", "2026-03-14", 1, "minus one"),
                item("checkpoint", "project_d_cps.md", "d-cps", "active", D, 0, "on the day"),
                item("chore", "project_e_chore.md", "e-chore", "active", None, None, "收尾：刪除暫存分支 🧹"),
                item("chore", "project_f_done.md", "f-done", "done", None, None, "f chore text"),
                item("leftover", "project_h_closed.md", "h-closed", "superseded", None, None, existing),
            ],
        }
        self.assertEqual(self.agenda(self.solo, D), expected)

    def test_non_ascii_is_not_escaped(self) -> None:
        """stdout carries the characters themselves, not \\u escapes."""
        self.build()
        _, out, _ = run_cli(["agenda", "--memory-dir", self.solo, "--date", D, "--json"])
        self.assertIn("收尾：刪除暫存分支 🧹", out)
        self.assertNotIn("\\u", out)

    def test_days_follow_the_requested_date(self) -> None:
        """The same fixture gives different counts for another date."""
        self.build()
        later = self.agenda(self.solo, "2026-03-20")
        days = [(i["kind"], i["date"], i["overdue_days"]) for i in later["items"]
                if i["kind"] in ("checkpoint", "observe_until")]
        self.assertIn(("observe_until", "2026-03-13", 7), days)
        self.assertIn(("checkpoint", "2026-03-16", 4), days)
        self.assertEqual(later["date"], "2026-03-20")

    def test_observe_until_on_the_date_is_not_listed(self) -> None:
        """The deadline day itself is not overdue; the day after is."""
        self.put(self.solo, "project_b_live.md", project("live-b", "observing", "2026-03-15"))
        self.assertEqual(self.agenda(self.solo, "2026-03-15")["items"], [])
        listed = self.agenda(self.solo, "2026-03-16")["items"]
        self.assertEqual([(i["kind"], i["overdue_days"]) for i in listed], [("observe_until", 1)])


class OrderTests(AgendaBase):
    """ac2: base order and the text mode."""

    def build(self) -> None:
        """Write the ac2 fixture: file names sort opposite to the dates."""
        s = self.solo
        self.put(s, "project_a.md", project(
            "pa", "active", checkpoints=["2026-03-14 | a-late", "2026-03-15 | a-due"], chores=["a-chore"]))
        self.put(s, "project_b.md", project(
            "pb", "observing", "2026-03-10", ["2026-03-10 | b-same", "2026-03-15 | b-due"], desc="b-desc"))
        self.put(s, "project_c.md", project(
            "pc", "active", checkpoints=["2026-03-12 | c-zeta", "2026-03-12 | c-alpha"]))
        self.put(s, "project_d.md", project("pd", "active", checkpoints=["2026-03-12 | d-share"]))
        self.put(s, "project_k.md", project("pk", "done", leftovers=[self.here]))
        self.put(s, "project_m.md", project("pm", "todo", chores=["m-zz", "m-aa"]))
        self.put(s, "project_y.md", project("py", "active", checkpoints=["2026-03-15 | y-due"]))
        self.put(s, "project_z.md", project("pz", "active", checkpoints=["2026-03-08 | z-early"]))

    EXPECTED = [
        ("checkpoint", "project_z.md", "z-early"),
        ("observe_until", "project_b.md", "b-desc"),
        ("checkpoint", "project_b.md", "b-same"),
        ("checkpoint", "project_c.md", "c-zeta"),
        ("checkpoint", "project_c.md", "c-alpha"),
        ("checkpoint", "project_d.md", "d-share"),
        ("checkpoint", "project_a.md", "a-late"),
        ("checkpoint", "project_a.md", "a-due"),
        ("checkpoint", "project_b.md", "b-due"),
        ("checkpoint", "project_y.md", "y-due"),
        ("chore", "project_a.md", "a-chore"),
        ("chore", "project_m.md", "m-zz"),
        ("chore", "project_m.md", "m-aa"),
        ("leftover", "project_k.md", None),
    ]

    def test_json_order(self) -> None:
        """Overdue by date, due on D, chores, leftovers; ties by file, kind, file order."""
        self.build()
        got = [(i["kind"], i["file"], i["text"]) for i in self.agenda(self.solo, D)["items"]]
        want = [(k, f, t if t is not None else self.here) for k, f, t in self.EXPECTED]
        self.assertEqual(got, want)

    def test_text_mode_matches_json(self) -> None:
        """Without --json the same items come out in the same order, one per line."""
        self.build()
        items = self.agenda(self.solo, D)["items"]
        code, out, err = run_cli(["agenda", "--memory-dir", self.solo, "--date", D])
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), len(items))
        for line, entry in zip(lines, items):
            cells = line.split("\t")
            self.assertEqual(len(cells), 5, line)
            days = entry["overdue_days"]
            self.assertEqual(cells, [
                entry["kind"], entry["date"] or "-", "-" if days is None else str(days),
                entry["file"], entry["text"],
            ])

    def test_tab_in_text_does_not_break_columns(self) -> None:
        """A tab inside item text is flattened so every line keeps five columns."""
        self.put(self.solo, "project_t.md", project("pt", "active", chores=["left\tright"]))
        _, out, _ = run_cli(["agenda", "--memory-dir", self.solo, "--date", D])
        self.assertEqual(out.splitlines(), ["chore\t-\t-\tproject_t.md\tleft right"])

    def test_empty_agenda(self) -> None:
        """Nothing due: empty items, and no output at all in text mode."""
        self.assertEqual(self.agenda(self.solo, D), {"date": D, "items": []})
        self.assertEqual(run_cli(["agenda", "--memory-dir", self.solo, "--date", D]), (0, "", ""))


SEC_KEYS = ("sec_overdue", "sec_checkpoints", "sec_chores")
OBS_RE = re.compile(r"^- \[.*?\]\((.+?)\) — observing until (\d{4}-\d{2}-\d{2}) "
                    r"\(overdue (\d+) days?\) — (.*)$")
CP_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) — (.*) — \[.+?\]\((.+?)\)"
                   r"(?: \(overdue (\d+) days?\)| \(due today\))$")
CHORE_RE = re.compile(r"^- (.*) — \[.+?\]\((.+?)\)( \(leftover path still exists\))?$")


def parse_dashboard(text: str) -> List[Tuple[object, ...]]:
    """Turn dashboard text into sorted comparable tuples, as the oracle for agenda."""
    strings = ml.LOCALES["en"]
    titles = {strings[key]: key for key in SEC_KEYS}
    section = ""
    found: List[Tuple[object, ...]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            section = titles.get(line, "")
            continue
        if section == "sec_overdue":
            m = OBS_RE.match(line)
            if m:
                found.append(("observe_until", m.group(1), m.group(2), int(m.group(3)), m.group(4)))
        elif section == "sec_checkpoints":
            m = CP_RE.match(line)
            if m:
                days = int(m.group(4)) if m.group(4) else 0
                found.append(("checkpoint", m.group(3), m.group(1), days, m.group(2)))
        elif section == "sec_chores":
            m = CHORE_RE.match(line)
            if m:
                found.append(("leftover" if m.group(3) else "chore", m.group(2), None, None, m.group(1)))
    return sorted(found, key=repr)


def agenda_tuples(doc: Dict[str, object]) -> List[Tuple[object, ...]]:
    """Convert agenda items into the same tuple shape parse_dashboard produces."""
    out = []
    for i in doc["items"]:  # type: ignore[union-attr]
        out.append((i["kind"], i["file"], i["date"], i["overdue_days"], i["text"]))
    return sorted(out, key=repr)


class DashboardAgreementTests(AgendaBase):
    """ac3: agenda equals what generate --today marks, for eleven dates."""

    def setUp(self) -> None:
        """Extend the stock fixture with every checkpoint date and leftovers."""
        super().setUp()
        cps = [f"2026-03-{day:02d} | step {day} — with a dash" for day in range(10, 21)]
        self.write("project_theta_dates.md", project("theta", "active", "2026-03-17", cps, ["theta chore"]))
        self.write("project_kappa_todo.md", project("kappa", "todo", "2026-03-12", desc="kappa — d"))
        self.write("project_iota_closed.md", project(
            "iota", "done", "2026-03-01", ["2026-03-11 | closed cp"], ["iota chore"],
            [f"{self.here}  # comment", self.gone, "relative/path"]))
        self.write("project_lambda_nostatus.md", project("lambda", None, "2026-03-01", ["2026-03-11 | x"], ["l"]))

    def test_every_date_matches_dashboard(self) -> None:
        """Eleven dates, each compared item by item with parsed dashboard text."""
        for day in range(10, 21):
            when = f"2026-03-{day:02d}"
            out = os.path.join(self.root, f"dash-{day}.md")
            code, _, _ = run_cli(
                ["generate", "--memory-dir", self.mem, "--today", when, "--locale", "en", "--output", out])
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8") as handle:
                oracle = parse_dashboard(handle.read())
            self.assertTrue(oracle, when)
            self.assertEqual(agenda_tuples(self.agenda(self.mem, when)), oracle, when)

    def test_oracle_sees_all_four_kinds(self) -> None:
        """The fixture is not vacuous: checkpoints, windows, chores and leftovers all occur."""
        out = os.path.join(self.root, "dash.md")
        run_cli(["generate", "--memory-dir", self.mem, "--today", D, "--locale", "en", "--output", out])
        with open(out, encoding="utf-8") as handle:
            kinds = {t[0] for t in parse_dashboard(handle.read())}
        self.assertEqual(kinds, {"checkpoint", "observe_until", "chore", "leftover"})


def snapshot(directory: str) -> Dict[str, str]:
    """Map every relative path under a directory to a sha256 (or 'dir')."""
    seen: Dict[str, str] = {}
    for base, dirs, files in os.walk(directory):
        for name in dirs:
            seen[os.path.relpath(os.path.join(base, name), directory)] = "dir"
        for name in files:
            full = os.path.join(base, name)
            with open(full, "rb") as handle:
                seen[os.path.relpath(full, directory)] = hashlib.sha256(handle.read()).hexdigest()
    return seen


class ReadOnlyAndExitTests(AgendaBase):
    """ac4: writes nothing, defaults, error paths."""

    def cli(self, *argv: str, cwd: Optional[str] = None) -> subprocess.CompletedProcess:
        """Run the script as a subprocess with MEMORY_LEDGER_* removed."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEMORY_LEDGER_")}
        return subprocess.run(
            [sys.executable, "-B", SCRIPT, "agenda", *argv], capture_output=True, text=True,
            env=env, cwd=cwd or self.root, check=False,
        )

    def test_nothing_is_written(self) -> None:
        """File hashes, the directory listing and the working directory are unchanged."""
        cwd = os.path.join(self.root, "cwd")
        os.makedirs(cwd)
        self.put(cwd, "keep.txt", "x")
        before = (snapshot(self.mem), snapshot(cwd))
        for as_json in (True, False):
            extra = ["--json"] if as_json else []
            proc = self.cli("--memory-dir", self.mem, "--date", D, *extra, cwd=cwd)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""))
            run_cli(["agenda", "--memory-dir", self.mem, "--date", D, *extra])
            self.assertEqual((snapshot(self.mem), snapshot(cwd)), before)
        self.assertNotIn("dashboard.md", snapshot(self.mem))

    def test_json_is_the_only_stdout(self) -> None:
        """Under --json stdout parses as one JSON document."""
        proc = self.cli("--memory-dir", self.mem, "--date", D, "--json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["date"], D)

    def test_default_date_is_the_system_date(self) -> None:
        """Without --date the output equals --date <today>."""
        for _ in range(2):  # retry once if midnight passes between the two calls
            first = date.today().isoformat()
            default = run_cli(["agenda", "--memory-dir", self.mem, "--json"])
            explicit = run_cli(["agenda", "--memory-dir", self.mem, "--date", first, "--json"])
            if date.today().isoformat() == first:
                break
        self.assertEqual(default[0], 0)
        self.assertEqual(default, explicit)

    def test_environment_directory_is_used(self) -> None:
        """MEMORY_LEDGER_DIR stands in for --memory-dir; the flag wins over it."""
        explicit = run_cli(["agenda", "--memory-dir", self.mem, "--date", D, "--json"])
        os.environ["MEMORY_LEDGER_DIR"] = self.mem
        self.assertEqual(run_cli(["agenda", "--date", D, "--json"]), explicit)
        os.environ["MEMORY_LEDGER_DIR"] = self.gone
        self.assertEqual(run_cli(["agenda", "--memory-dir", self.mem, "--date", D, "--json"]), explicit)

    def test_non_ascii_survives_an_ascii_terminal(self) -> None:
        """With an ASCII stdout encoding the script still writes UTF-8 bytes."""
        self.put(self.solo, "project_u.md", project("pu", "active", chores=["收尾：清理"]))
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEMORY_LEDGER_")}
        env.update({"PYTHONIOENCODING": "ascii", "LC_ALL": "C"})
        for extra in (["--json"], []):
            proc = subprocess.run(
                [sys.executable, "-B", SCRIPT, "agenda", "--memory-dir", self.solo, "--date", D,
                 *extra], capture_output=True, env=env, cwd=self.root, check=False)
            self.assertEqual((proc.returncode, proc.stderr), (0, b""), extra)
            self.assertIn("收尾：清理".encode("utf-8"), proc.stdout)

    def assert_usage_error(self, *argv: str) -> None:
        """Exit 2, empty stdout, a message on stderr."""
        code, out, err = run_cli(["agenda", *argv])
        self.assertEqual((code, out), (2, ""), argv)
        self.assertTrue(err.strip(), argv)

    def test_error_paths_exit_2_with_empty_stdout(self) -> None:
        """No directory, a missing directory and bad dates all fail cleanly."""
        self.assert_usage_error("--date", D, "--json")
        self.assert_usage_error("--memory-dir", self.gone, "--date", D, "--json")
        for bad in ("2026-02-30", "2026-3-5", "20260315", "", "tomorrow", "2026-03-15T00:00"):
            self.assert_usage_error("--memory-dir", self.mem, "--date", bad, "--json")
        self.assert_usage_error("--memory-dir", self.mem, "--no-such-flag")
        proc = self.cli("--date", D)
        self.assertEqual((proc.returncode, proc.stdout), (2, ""))
        proc = self.cli("--memory-dir", self.mem, "--date", "2026-02-30", "--json")
        self.assertEqual((proc.returncode, proc.stdout), (2, ""))


if __name__ == "__main__":
    import unittest
    unittest.main()
