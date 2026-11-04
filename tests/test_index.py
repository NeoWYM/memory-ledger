"""Generated MEMORY.md (opt-in via MEMORY.header.md) and migrate-index."""
from __future__ import annotations

import os
import unittest

from helpers import TODAY, FixtureCase, ml, run_cli

HEADER = "MEMORY.header.md"


def read(path: str) -> str:
    """Read a UTF-8 file."""
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class IndexTests(FixtureCase):
    """Rendering, validation and migration of the generated index."""

    def generate(self, *args: str):
        return run_cli(["generate", "--memory-dir", self.mem, "--today", TODAY, *args])

    def validate(self, *args: str):
        return run_cli(["validate", "--memory-dir", self.mem, *args])

    def migrate(self, *args: str):
        return run_cli(["migrate-index", "--memory-dir", self.mem, *args])

    def test_without_header_nothing_changes(self) -> None:
        """No MEMORY.header.md: MEMORY.md stays hand-written and no index checks run."""
        before = read(self.path("MEMORY.md"))
        code, out, err = self.generate()
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("index lines", out)
        self.assertEqual(read(self.path("MEMORY.md")), before)

    def test_migrate_dry_run_writes_nothing(self) -> None:
        """--dry-run prints the plan and leaves every file alone."""
        snapshot = {n: read(self.path(n)) for n in os.listdir(self.mem) if n.endswith(".md")}
        code, out, _ = self.migrate("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("files to tag", out)
        self.assertIn("project_alpha_migration.md: section='Projects'", out)
        self.assertIn("dry run: nothing written", out)
        self.assertFalse(os.path.exists(self.path(HEADER)))
        for name, text in snapshot.items():
            self.assertEqual(read(self.path(name)), text, name)

    def test_migrate_then_generate_round_trips(self) -> None:
        """migrate-index + generate reproduce the hand-written members; validate stays clean."""
        original = read(self.path("MEMORY.md"))
        code, out, err = self.migrate()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("same members", out)
        self.assertIn("pinned [Notes]: - [incidents](incident_kb/INDEX.md)", out)
        self.assertTrue(os.path.exists(self.path(HEADER)))
        self.assertIn("  section: Projects\n", read(self.path("project_alpha_migration.md")))
        self.assertIn("  open_when: move the batch job\n", read(self.path("project_alpha_migration.md")))
        self.assertEqual(read(self.path("MEMORY.md")), original)  # migrate never writes it
        code, out, _ = self.generate()
        self.assertEqual(code, 0)
        self.assertIn("index lines", out)
        generated = read(self.path("MEMORY.md"))
        self.assertEqual(ml.index_members(original), ml.index_members(generated))
        self.assertTrue(generated.startswith("# Memory Index\n"))
        self.assertIn("## Projects\n", generated)
        self.assertIn("- [project] [alpha-migration](project_alpha_migration.md) — move the batch job\n", generated)
        self.assertIn("- [incidents](incident_kb/INDEX.md) — read before diagnosing\n", generated)
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_migrate_refuses_twice(self) -> None:
        """A second migrate-index is a usage error, not a double tagging."""
        self.assertEqual(self.migrate()[0], 0)
        code, _, err = self.migrate()
        self.assertEqual(code, 2)
        self.assertIn(HEADER, err)

    def test_terminal_and_archived_files_are_left_out(self) -> None:
        """A done project or an archived file never gets an index line even with section."""
        self.migrate()
        self.replace_in(
            "project_zeta_shipped.md", "  status: done\n", "  status: done\n  section: Projects\n  open_when: never\n"
        )
        self.generate()
        self.assertNotIn("zeta", read(self.path("MEMORY.md")))
        self.assertEqual(self.validate()[0], 0)

    def test_unknown_section_is_a_finding(self) -> None:
        """A section missing from the header would drop the file silently, so it fails."""
        self.migrate()
        self.replace_in("project_delta_api.md", "  section: Projects\n", "  section: Nope\n")
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("project_delta_api.md (Nope)", err)

    def test_missing_open_when_is_a_warning(self) -> None:
        """section without open_when/group renders the description and warns, exit 0."""
        self.migrate()
        self.replace_in("project_delta_api.md", "  open_when: pagination\n", "")
        self.generate()
        self.assertIn("(project_delta_api.md) — ", read(self.path("MEMORY.md")))
        code, _, err = self.validate()
        self.assertEqual(code, 0)
        self.assertIn("no `open_when`", err)
        self.assertIn("project_delta_api.md", err)

    def test_hand_added_line_is_only_a_warning_until_regenerate(self) -> None:
        """A line appended by hand makes MEMORY.md stale (warning), and generate rewrites it."""
        self.migrate()
        self.generate()
        self.write("reference_new.md", "---\nname: new\nmetadata:\n  type: reference\n---\nx\n")
        with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
            handle.write("- [new](reference_new.md) — hand added\n")
        code, _, err = self.validate()
        self.assertEqual(code, 0)
        self.assertIn("out of date", err)
        self.generate()  # the file has no section, so it drops out and becomes an orphan
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("reference_new.md", err)

    def test_group_rendering(self) -> None:
        """Same-label groups share one label; mixed labels are written per member."""
        self.migrate()
        self.write("reference_a.md", "---\nname: a\nmetadata:\n  type: reference\n  section: Notes\n  group: Tools\n  open_when: using a\n---\nx\n")
        self.write("reference_b.md", "---\nname: b\nmetadata:\n  type: reference\n  section: Notes\n  group: Tools\n---\nx\n")
        self.generate()
        self.assertIn("- [ref] Tools: [a](reference_a.md) (using a); [b](reference_b.md)\n", read(self.path("MEMORY.md")))
        self.write("feedback_c.md", "---\nname: c\nmetadata:\n  type: feedback\n  section: Notes\n  group: Tools\n  open_when: c time\n---\nx\n")
        self.generate()
        self.assertIn(
            "- Tools: [ref] [a](reference_a.md) (using a); [ref] [b](reference_b.md); [feedback] [c](feedback_c.md) (c time)\n",
            read(self.path("MEMORY.md")),
        )
        self.assertEqual(self.validate()[0], 0)

    def test_label_by_directory_and_title_escape(self) -> None:
        """Files under a subindexed directory are labelled by it; `title` wins and brackets round-trip."""
        self.migrate()
        self.replace_in(
            "incident_kb/disk-full-on-worker.md",
            "  type: incident\n",
            "  type: incident\n  section: Notes\n  title: \"[WIP] Disk full\"\n",
        )
        self.generate()
        self.assertIn("- [incident] [\\[WIP\\] Disk full](incident_kb/disk-full-on-worker.md) — a node reports", read(self.path("MEMORY.md")))
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))  # the escaped title parses back, so not stale

    def test_output_preview_leaves_memory_md(self) -> None:
        """--output writes the dashboard elsewhere and does not regenerate MEMORY.md."""
        self.migrate()
        before = read(self.path("MEMORY.md"))
        out = os.path.join(os.path.dirname(self.mem), "preview.md")
        self.assertEqual(self.generate("--output", out)[0], 0)
        self.assertEqual(read(self.path("MEMORY.md")), before)

    def test_zh_tw_punctuation(self) -> None:
        """zh-TW groups use full-width separators."""
        self.migrate()
        self.write("reference_a.md", "---\nname: a\nmetadata:\n  type: reference\n  section: Notes\n  group: 工具\n  open_when: 用 a 時\n---\nx\n")
        self.write("reference_b.md", "---\nname: b\nmetadata:\n  type: reference\n  section: Notes\n  group: 工具\n---\nx\n")
        self.generate("--locale", "zh-TW")
        self.assertIn("- [ref] 工具：[a](reference_a.md)（用 a 時）；[b](reference_b.md)\n", read(self.path("MEMORY.md")))
        code, _, err = self.validate()  # en validate after a zh-TW generate: members match, not stale
        self.assertEqual((code, err), (0, ""))


class IndexEdgeTests(FixtureCase):
    """Review-driven edge cases: 0.2.0 parity, frontmatter surgery, migrate safety."""

    def validate(self, *args: str):
        return run_cli(["validate", "--memory-dir", self.mem, *args])

    def migrate(self, *args: str):
        return run_cli(["migrate-index", "--memory-dir", self.mem, *args])

    def generate(self, *args: str):
        return run_cli(["generate", "--memory-dir", self.mem, "--today", TODAY, *args])

    def test_header_keys_in_a_project_file_are_not_list_keys(self) -> None:
        """Without a header, `sections: 3` / `pinned: true` on a project are plain scalars (0.2.0 parity)."""
        self.replace_in("project_delta_api.md", "  status: active\n", "  status: active\n  pinned: true\n  sections: 3\n")
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))
        code, _, err = self.validate(self.path("project_delta_api.md"))  # the hook's path
        self.assertEqual((code, err), (0, ""))

    def test_insert_keeps_crlf_and_indent_and_quotes(self) -> None:
        """CRLF files, 4-space metadata children and YAML-unsafe values survive migration."""
        self.write(
            "reference_crlf.md",
            "---\r\nname: crlf\r\nmetadata: \r\n    type: reference\r\n---\r\nbody\r\n",
        )
        with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
            handle.write('- [PVE: KVM "uaf"](reference_crlf.md) — before: pinning #1\n')
        self.assertEqual(self.migrate()[0], 0)
        with open(self.path("reference_crlf.md"), encoding="utf-8", newline="") as handle:
            text = handle.read()  # keep CRLF visible
        self.assertIn('\r\n    title: "PVE: KVM \\"uaf\\""\r\n', text)
        self.assertIn('\r\n    open_when: "before: pinning #1"\r\n', text)
        self.assertEqual(text.count("metadata:"), 1)
        fm = ml.parse_frontmatter(self.path("reference_crlf.md"))
        self.assertEqual(fm["title"], 'PVE: KVM "uaf"')
        self.assertEqual(fm["open_when"], "before: pinning #1")
        self.assertEqual(fm["type"], "reference")

    def test_insert_into_file_without_frontmatter(self) -> None:
        """A bare file gets a minimal frontmatter block and is rendered afterwards."""
        self.write("reference_bare.md", "# Bare notes\n\ntext\n")
        with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
            handle.write("- [Bare](reference_bare.md) — when bare\n")
        self.assertEqual(self.migrate()[0], 0)
        self.assertTrue(read(self.path("reference_bare.md")).startswith("---\nname: reference_bare\nmetadata:\n  section: Notes\n"))
        self.generate()
        self.assertIn("- [note] [Bare](reference_bare.md) — when bare\n", read(self.path("MEMORY.md")))

    def test_links_outside_memory_dir_are_refused(self) -> None:
        """`../x.md` and absolute links are reported, never written to."""
        outside = os.path.join(os.path.dirname(self.mem), "outside.md")
        with open(outside, "w", encoding="utf-8") as handle:
            handle.write("---\nname: o\nmetadata:\n  type: reference\n---\n")
        with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
            handle.write(f"- [o](../outside.md) — nope\n- [a](/tmp/x.md) — nope\n")
        code, out, _ = self.migrate()  # a real run: the protection is in the write path
        self.assertEqual(code, 0)
        self.assertEqual(out.count("outside the memory dir"), 2)
        self.assertNotIn("section", read(outside))

    def test_no_sections_is_refused(self) -> None:
        """A MEMORY.md with no `## ` heading cannot be migrated."""
        self.write("MEMORY.md", "# Index\n\n- [x](reference_glossary.md) — terms\n")
        code, _, err = self.migrate()
        self.assertEqual(code, 2)
        self.assertIn("no `## ` sections", err)
        self.assertFalse(os.path.exists(self.path(HEADER)))

    def test_empty_sections_header_refuses_to_write(self) -> None:
        """A header without sections must not blank MEMORY.md."""
        self.write(HEADER, "---\nsections: []\n---\n# Index\n")
        before = read(self.path("MEMORY.md"))
        code, _, err = self.generate()
        self.assertEqual(code, 2)
        self.assertIn("no `sections:`", err)
        self.assertEqual(read(self.path("MEMORY.md")), before)

    def test_mixed_pointer_line_needs_attention(self) -> None:
        """A line holding both an INDEX.md pointer and a file is flagged, not silently split."""
        self.replace_in(
            "MEMORY.md",
            "- [incidents](incident_kb/INDEX.md) — read before diagnosing\n",
            "- [incidents](incident_kb/INDEX.md)（diagnosing）；[glossary](reference_glossary.md)（terms）\n",
        )
        self.replace_in("MEMORY.md", "- [reference-glossary](reference_glossary.md) — terms\n", "")
        code, out, _ = self.migrate("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("add the pointer to `pinned:` by hand", out)

    def test_non_entry_lines_are_reported_as_dropped(self) -> None:
        """Prose inside a section is listed so nothing disappears unnoticed."""
        self.replace_in("MEMORY.md", "## Notes\n", "## Notes\n\nSome prose here.\n")
        code, out, _ = self.migrate("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("dropped:   Some prose here.", out)

    def test_unknown_section_stays_silent_in_scoped_validate(self) -> None:
        """The hook path never runs the generated-index checks."""
        self.migrate()
        self.replace_in("project_delta_api.md", "  section: Projects\n", "  section: Nope\n")
        code, _, err = self.validate(self.path("project_delta_api.md"))
        self.assertEqual((code, err), (0, ""))

    def test_label_from_type_not_from_plain_subdirectory(self) -> None:
        """notes/ holds no generated INDEX.md, so its file is labelled by type, not `[notes]`."""
        self.migrate()
        self.generate()
        text = read(self.path("MEMORY.md"))
        self.assertNotIn("[notes]", text)
        self.assertIn("(notes/sample_incident.md)", text)

    def test_broken_frontmatter_is_refused_before_writing(self) -> None:
        """Unclosed frontmatter, inline metadata and a BOM stop migrate-index in dry-run too."""
        cases = {
            "reference_open.md": "---\nname: o\nmetadata:\n  type: reference\nno closing\n",
            "reference_inline.md": "---\nname: i\nmetadata: {type: reference}\n---\nx\n",
            "reference_bom.md": "﻿---\nname: b\nmetadata:\n  type: reference\n---\nx\n",
        }
        for name, text in cases.items():
            self.setUp()
            self.write(name, text)
            with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
                handle.write(f"- [x]({name}) — when\n")
            code, _, err = self.migrate("--dry-run")
            self.assertEqual(code, 2, name)
            self.assertIn(name, err)
            self.assertFalse(os.path.exists(self.path(HEADER)), name)
            self.assertNotIn("section:", read(self.path("project_alpha_migration.md")), name)

    def test_mixed_line_endings_keep_frontmatter(self) -> None:
        """An LF file with one CRLF line in the body is still recognised and edited in place."""
        self.write("reference_mixed.md", "---\nname: m\nmetadata:\n  type: reference\n---\nbody\r\nmore\n")
        with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
            handle.write("- [m](reference_mixed.md) — when m\n")
        self.assertEqual(self.migrate()[0], 0)
        text = read(self.path("reference_mixed.md"))
        self.assertEqual(text.count("---"), 2)
        self.assertEqual(ml.parse_frontmatter(self.path("reference_mixed.md"))["type"], "reference")

    def test_duplicate_section_headings_are_merged(self) -> None:
        """`## X` twice in MEMORY.md yields one section, rendered once."""
        with open(self.path("MEMORY.md"), "a", encoding="utf-8") as handle:
            handle.write("\n## Projects\n\n- [again](project_gamma_docs.md) — onboarding guide\n")
        self.replace_in("MEMORY.md", "- [gamma-docs](project_gamma_docs.md) — onboarding guide\n", "")
        self.assertEqual(self.migrate()[0], 0)
        self.assertEqual(read(self.path(HEADER)).count("- Projects"), 1)
        self.generate()
        self.assertEqual(read(self.path("MEMORY.md")).count("## Projects"), 1)

    def test_header_scalar_list_key_and_unknown_pinned_section(self) -> None:
        """`pinned: x` (scalar) and a pinned section outside `sections:` are findings."""
        self.migrate()
        self.replace_in(HEADER, "pinned:\n  - Notes | ", "pinned:\n  - Nowhere | ")
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("pinned section not in sections: Nowhere", err)
        self.write(HEADER, "---\nsections:\n  - Projects\n  - Notes\npinned: Notes | - x\n---\n# Index\n")
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("`pinned:` is a scalar", err)

    def test_section_change_makes_index_stale(self) -> None:
        """Moving a file to another section without regenerating is reported as out of date."""
        self.migrate()
        self.generate()
        self.replace_in("project_delta_api.md", "  section: Projects\n", "  section: Notes\n")
        code, _, err = self.validate()
        self.assertEqual(code, 0)
        self.assertIn("out of date", err)

    def test_bad_pinned_item_is_a_finding(self) -> None:
        """A pinned entry without the `section | - line` shape is reported, not dropped."""
        self.migrate()
        self.replace_in(HEADER, "pinned:\n", "pinned:\n  - garbage without a pipe\n")
        code, _, err = self.validate()
        self.assertEqual(code, 1)
        self.assertIn("pinned item", err)


class ParseIndexLineTests(unittest.TestCase):
    """The hand-written line grammar migrate-index understands."""

    def test_forms(self) -> None:
        single = ml.parse_index_line("- [ref] [Title](reference_x.md) — when x; with semicolon")
        self.assertEqual(single, ("", [{"label": "ref", "title": "Title", "file": "reference_x.md", "open_when": "when x; with semicolon"}]))
        group = ml.parse_index_line("- [ref] Tools：[A](a.md)（when a）；[B](b.md)；[feedback] [C](c.md) (when c)")
        self.assertIsNotNone(group)
        name, members = group  # type: ignore[misc]
        self.assertEqual(name, "Tools")
        self.assertEqual([m["file"] for m in members], ["a.md", "b.md", "c.md"])
        self.assertEqual([m["label"] for m in members], ["ref", "ref", "feedback"])
        self.assertEqual([m["open_when"] for m in members], ["when a", "", "when c"])
        mixed = ml.parse_index_line("- DNS：[project] [P](p.md)（before）；[ref] [R](r.md)")
        self.assertEqual(mixed[0], "DNS")  # type: ignore[index]
        self.assertEqual([m["label"] for m in mixed[1]], ["project", "ref"])  # type: ignore[index]
        self.assertIsNone(ml.parse_index_line("- just text, no link"))


if __name__ == "__main__":
    unittest.main()
