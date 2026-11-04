"""Generated per-directory INDEX.md files and how the indexes treat them."""
from __future__ import annotations

import os
import unittest

from helpers import TODAY, FixtureCase, run_cli

INDEX = os.path.join("incident_kb", "INDEX.md")
POINTER = "- [incidents](incident_kb/INDEX.md) — read before diagnosing\n"


def read(path: str) -> str:
    """Read a UTF-8 file."""
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class SubindexTests(FixtureCase):
    """Behaviour of `--subindex`, the refresh on every generate, and the checks."""

    def generate(self, *args: str):
        """Run generate with the default dashboard path (inside the temp memory dir)."""
        return run_cli(["generate", "--memory-dir", self.mem, "--today", TODAY, *args])

    def validate(self, *args: str):
        """Run an unscoped validate."""
        return run_cli(["validate", "--memory-dir", self.mem, *args])

    def test_committed_index_matches_renderer(self) -> None:
        """The fixture INDEX.md is exactly what generate produces (so it is never stale)."""
        before = read(self.path(INDEX))
        code, out, err = self.generate()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("INDEX.md: 2 entries", out)
        self.assertEqual(read(self.path(INDEX)), before)

    def test_entry_fallbacks(self) -> None:
        """open_when beats description; a file without frontmatter is titled by its heading."""
        text = read(self.path(INDEX))
        self.assertIn("— a node reports DiskPressure", text)
        self.assertNotIn("pods evicted with DiskPressure while", text)
        self.assertIn("- [Legacy incident without frontmatter](legacy-no-frontmatter.md)\n", text)

    def test_title_precedence_and_stem_fallback(self) -> None:
        """`title` beats `name`; no frontmatter and no heading falls back to the stem."""
        self.write("incident_kb/t.md", "---\nname: n\ntitle: Shown Title\n---\nbody\n")
        self.write("incident_kb/bare-stem.md", "just text, no heading\n")
        self.assertEqual(self.generate()[0], 0)
        text = read(self.path(INDEX))
        self.assertIn("- [Shown Title](t.md)\n", text)
        self.assertIn("- [bare-stem](bare-stem.md)\n", text)

    def test_heading_skips_fences(self) -> None:
        """A `# comment` inside a code fence is not the title."""
        self.write("incident_kb/f.md", "```bash\n# not a heading\n```\n\n# Real heading\n")
        self.assertEqual(self.generate()[0], 0)
        self.assertIn("- [Real heading](f.md)\n", read(self.path(INDEX)))

    def test_subindex_files_count_as_indexed_only_when_pointed_at(self) -> None:
        """Files are reachable through INDEX.md only if MEMORY.md links to that INDEX.md."""
        self.assertEqual(self.validate()[0], 0)
        self.replace_in("MEMORY.md", POINTER, "")
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("incident_kb/disk-full-on-worker.md", err)
        self.assertIn("incident_kb/legacy-no-frontmatter.md", err)
        self.assertIn("generated INDEX.md", err)

    def test_missing_index_is_dangling_and_orphans(self) -> None:
        """Deleting a generated INDEX.md is a finding, not a silent pass."""
        os.remove(self.path(INDEX))
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("incident_kb/INDEX.md", err)
        self.assertIn("incident_kb/disk-full-on-worker.md", err)

    def test_new_file_makes_index_stale_and_regenerate_fixes_it(self) -> None:
        """A new file in the directory is an orphan plus a stale warning until regenerate."""
        self.write("incident_kb/new-one.md", "---\nname: new-one\ndescription: fresh\n---\nx\n")
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("out of date", err)
        self.assertIn("incident_kb/INDEX.md", err)
        code, out, _ = self.generate()  # no --subindex: existing ones refresh anyway
        self.assertEqual(code, 0)
        self.assertIn("INDEX.md: 3 entries", out)
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_changed_hint_is_only_a_warning(self) -> None:
        """A changed hint leaves exit 0 but reports the index as out of date."""
        self.replace_in("incident_kb/disk-full-on-worker.md", "open_when: a node", "open_when: any node")
        code, _, err = self.validate()
        self.assertEqual(code, 0)
        self.assertIn("out of date", err)

    def test_locale_change_is_not_stale(self) -> None:
        """Regenerating under zh-TW then validating under en compares entries, not banners."""
        self.assertEqual(self.generate("--locale", "zh-TW")[0], 0)
        text = read(self.path(INDEX))
        self.assertTrue(text.startswith("# 索引：incident_kb/\n"))
        self.assertIn("請勿手動編輯", text)
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))
        _, _, err = self.validate("--locale", "zh-TW", "--file-max-lines", "1")
        self.assertIn("尺寸警告", err)  # zh-TW advisory strings still reach stderr

    def test_hint_text_that_looks_like_a_link_is_not_a_link(self) -> None:
        """`(x.md)` inside a hint is neither a dangling link nor an index entry."""
        self.replace_in(
            "incident_kb/disk-full-on-worker.md",
            "open_when: a node reports DiskPressure or pods are evicted without an OOM",
            "open_when: see the runbook (ghost.md) before acting",
        )
        self.assertEqual(self.generate()[0], 0)
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_bootstrap_new_directory(self) -> None:
        """--subindex creates INDEX.md for a directory that has none; trailing slash is fine."""
        self.assertEqual(self.generate("--subindex", "notes/")[0], 0)
        text = read(self.path(os.path.join("notes", "INDEX.md")))
        self.assertIn("# Index: notes/", text)
        self.assertIn("- [sample-incident](sample_incident.md) — A sample incident note", text)
        self.assertEqual(self.validate()[0], 0)  # notes/sample_incident.md is still linked directly

    def test_nested_directory(self) -> None:
        """A subindex two levels down resolves its entries relative to itself."""
        self.write("kb/net/dns.md", "---\nname: dns\ndescription: dns broke\n---\nx\n")
        self.assertEqual(self.generate("--subindex", "kb/net")[0], 0)
        with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
            handle.write("- [net](kb/net/INDEX.md) — network incidents\n")
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_subindex_rejects_escapes_and_root(self) -> None:
        """Absolute paths, `..`, the memory root, odd names and symlinks out are usage errors."""
        os.symlink("/tmp", self.path("escape"))
        os.makedirs(self.path("kb.v2"))
        for bad in ("/tmp", "..", "../x", ".", "incident_kb/../..", "nope", "escape", "kb.v2"):
            code, _, err = self.generate("--subindex", bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("--subindex", err)
        self.assertFalse(os.path.exists(self.path("dashboard.md")))

    def test_subindex_accepts_dot_slash_and_dedups(self) -> None:
        """`./dir`, `dir/` and `dir` are the same target and are written once."""
        code, out, _ = self.generate("--subindex", "./notes", "--subindex", "notes/", "--subindex", "notes")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("notes/INDEX.md"), 1)
        self.assertTrue(read(self.path("notes/INDEX.md")).startswith("# Index: notes/\n"))

    def test_root_index_is_inert_even_with_banner(self) -> None:
        """A root-level INDEX.md, even one carrying the banner, is never a sub-index."""
        banner = read(self.path(INDEX)).splitlines()[2].replace("incident_kb", "memory")
        self.write("INDEX.md", "# Index: memory/\n\n" + banner + "\n\n- [ghost](reference_ghost.md)\n")
        before = read(self.path("INDEX.md"))
        self.assertEqual(self.generate()[0], 0)
        self.assertEqual(read(self.path("INDEX.md")), before)  # not refreshed
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))  # its ghost link is not an index link

    def test_hand_written_index_is_an_ordinary_file(self) -> None:
        """A user's own INDEX.md survives generate, is refused by --subindex, and is checked like any file."""
        self.write("notes/INDEX.md", "# My notes\n\nRun `memory-ledger generate` daily.\n\nSee [[nowhere]].\n")
        before = read(self.path("notes/INDEX.md"))
        self.assertEqual(self.generate()[0], 0)
        self.assertEqual(read(self.path("notes/INDEX.md")), before)  # prose mention is not the banner
        code, _, err = self.generate("--subindex", "notes")
        self.assertEqual(code, 2)
        self.assertIn("not generated by memory-ledger", err)
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("notes/INDEX.md", err)  # orphan, like in 0.1.x
        self.assertIn("nowhere", err)  # its broken wikilink is still reported
        self.assertNotIn("out of date", err)

    def test_output_preview_does_not_refresh_unless_asked(self) -> None:
        """--output previews elsewhere; existing INDEX.md stays, an explicit --subindex still writes."""
        self.write("incident_kb/new-one.md", "---\nname: new-one\ndescription: fresh\n---\nx\n")
        before = read(self.path(INDEX))
        out_path = os.path.join(os.path.dirname(self.mem), "preview.md")
        code, out, _ = self.generate("--output", out_path)
        self.assertEqual(code, 0)
        self.assertNotIn("INDEX.md", out)
        self.assertEqual(read(self.path(INDEX)), before)
        code, out, _ = self.generate("--output", out_path, "--subindex", "incident_kb")
        self.assertEqual(code, 0)
        self.assertIn("INDEX.md: 3 entries", out)

    def test_archive_linked_index_keeps_files_reachable(self) -> None:
        """An INDEX.md linked only from archive_index.md still indexes its files (closed dir)."""
        self.replace_in("MEMORY.md", POINTER, "")
        with open(self.path("archive_index.md"), "a", encoding="utf-8") as handle:
            handle.write("- [old incidents](incident_kb/INDEX.md) — closed\n")
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))
        with open(self.path("incident_kb/disk-full-on-worker.md"), "a", encoding="utf-8") as handle:
            handle.write("filler\n" * 200)
        self.assertEqual(self.validate()[2], "")  # archived directory is not size-measured

    def test_title_with_brackets_round_trips(self) -> None:
        """A `]` in the title is escaped on render and parsed back, so the file stays reachable."""
        self.write("incident_kb/wip.md", "# [WIP] cache\n\nx\n")
        self.assertEqual(self.generate()[0], 0)
        self.assertIn("- [\\[WIP\\] cache](wip.md)\n", read(self.path(INDEX)))
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_index_itself_is_exempt(self) -> None:
        """A generated INDEX.md needs no index line and is not size-measured."""
        with open(self.path(INDEX), "a", encoding="utf-8") as handle:
            handle.write("filler\n" * 200)
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_wikilink_to_index_still_resolves(self) -> None:
        """`[[INDEX]]` resolved in 0.1.x and still does."""
        with open(self.path("project_delta_api.md"), "a", encoding="utf-8") as handle:
            handle.write("\nSee [[INDEX]].\n")
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))


if __name__ == "__main__":
    unittest.main()
