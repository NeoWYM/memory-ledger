"""Size warnings: advisory output that never changes the exit code."""
from __future__ import annotations

import os
import unittest

from helpers import TODAY, FixtureCase, run_cli

OK_LINES = 4  # status, checkpoints, wikilinks, index coverage


def pad(case: FixtureCase, name: str, lines: int) -> None:
    """Append `lines` filler lines to a fixture file."""
    with open(case.path(name), "a", encoding="utf-8") as handle:
        handle.write("filler\n" * lines)


def fatten(case: FixtureCase, name: str, size: int) -> None:
    """Append one long line of `size` bytes to a fixture file (few lines, many bytes)."""
    with open(case.path(name), "a", encoding="utf-8") as handle:
        handle.write("x" * (size - 1) + "\n")


class SizeTests(FixtureCase):
    """Behaviour of the four size limits."""

    def validate(self, *args: str):
        """Run an unscoped validate with extra flags."""
        return run_cli(["validate", "--memory-dir", self.mem, *args])

    def test_fixture_within_limits(self) -> None:
        """The unmodified fixture produces no size output at all."""
        code, out, err = self.validate()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(out.splitlines()), OK_LINES)

    def test_oversized_live_file_is_warned_not_failed(self) -> None:
        """A file linked from MEMORY.md over the limit is listed; exit stays 0."""
        pad(self, "reference_glossary.md", 101)
        code, out, err = self.validate()
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), OK_LINES)
        self.assertIn("size warning", err)
        self.assertIn("over 100 lines", err)
        self.assertRegex(err, r"reference_glossary\.md \(\d+ lines\)")

    def test_archived_file_is_not_measured(self) -> None:
        """A file reachable only via archive_index.md is never loaded, so never warned."""
        pad(self, "project_zeta_shipped.md", 200)
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_file_limit_flag_and_disable(self) -> None:
        """--file-max-lines moves the threshold; 0 switches the check off."""
        pad(self, "reference_glossary.md", 20)
        self.assertIn("reference_glossary.md", self.validate("--file-max-lines", "10")[2])
        self.assertEqual(self.validate("--file-max-lines", "0")[2], "")
        pad(self, "reference_glossary.md", 200)
        self.assertEqual(self.validate("--file-max-lines", "0")[2], "")

    def test_heavy_file_is_warned_by_bytes_not_lines(self) -> None:
        """A file of few, long lines trips the byte limit only; exit stays 0."""
        fatten(self, "reference_glossary.md", 20481)
        code, out, err = self.validate()
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), OK_LINES)
        self.assertIn("over 20480 bytes", err)
        self.assertIn("cold companion file", err)
        self.assertRegex(err, r"reference_glossary\.md \(\d+ bytes\)")
        self.assertNotIn("lines", err)

    def test_file_over_both_limits_is_listed_twice(self) -> None:
        """The two per-file limits are independent."""
        pad(self, "reference_glossary.md", 101)
        fatten(self, "reference_glossary.md", 20481)
        _, _, err = self.validate()
        self.assertRegex(err, r"reference_glossary\.md \(\d+ lines\)")
        self.assertRegex(err, r"reference_glossary\.md \(\d+ bytes\)")

    def test_archived_file_is_not_measured_by_bytes(self) -> None:
        """The byte sweep skips files reachable only via archive_index.md too."""
        fatten(self, "project_zeta_shipped.md", 50000)
        code, _, err = self.validate()
        self.assertEqual((code, err), (0, ""))

    def test_file_bytes_flag_env_and_disable(self) -> None:
        """--file-max-bytes moves the threshold, the variable sets it, 0 switches it off."""
        self.assertIn("reference_glossary.md", self.validate("--file-max-bytes", "10")[2])
        self.assertIn("over 10 bytes", self.validate("--file-max-bytes", "10")[2])
        fatten(self, "reference_glossary.md", 50000)
        self.assertEqual(self.validate("--file-max-bytes", "0")[2], "")
        os.environ["MEMORY_LEDGER_FILE_MAX_BYTES"] = "0"
        try:
            self.assertEqual(self.validate()[2], "")
            self.assertIn("over 99 bytes", self.validate("--file-max-bytes", "99")[2])  # flag wins
        finally:
            os.environ.pop("MEMORY_LEDGER_FILE_MAX_BYTES")
        code, _, err = self.validate("--file-max-bytes", "-1")
        self.assertEqual(code, 2)
        self.assertIn("0 (disabled) or positive", err)

    def test_index_limits(self) -> None:
        """MEMORY.md over either limit is reported with its measurements."""
        _, _, err = self.validate("--index-max-bytes", "100")
        self.assertIn("MEMORY.md is", err)
        self.assertIn("limit 120 lines / 100 bytes", err)
        _, _, err = self.validate("--index-max-lines", "3")
        self.assertIn("MEMORY.md is", err)
        _, _, err = self.validate("--index-max-lines", "0", "--index-max-bytes", "0")
        self.assertEqual(err, "")

    def test_env_fallbacks_and_bad_values(self) -> None:
        """Environment variables set the limits; junk or negatives are usage errors."""
        os.environ["MEMORY_LEDGER_INDEX_MAX_BYTES"] = "100"
        self.assertIn("MEMORY.md is", self.validate()[2])
        self.assertEqual(self.validate("--index-max-bytes", "0")[2], "")  # flag wins
        os.environ["MEMORY_LEDGER_INDEX_MAX_BYTES"] = "lots"
        code, _, err = self.validate()
        self.assertEqual(code, 2)
        self.assertIn("MEMORY_LEDGER_INDEX_MAX_BYTES", err)
        os.environ.pop("MEMORY_LEDGER_INDEX_MAX_BYTES")
        code, _, err = self.validate("--file-max-lines", "-1")
        self.assertEqual(code, 2)
        self.assertIn("0 (disabled) or positive", err)

    def test_scoped_validate_skips_size(self) -> None:
        """With file arguments the size sweep does not run (the hook path)."""
        pad(self, "reference_glossary.md", 200)
        code, _, err = self.validate(self.path("project_delta_api.md"), "--index-max-bytes", "1")
        self.assertEqual((code, err), (0, ""))

    def test_generate_prints_size_warnings(self) -> None:
        """generate reports the same warnings after writing the dashboard."""
        pad(self, "reference_glossary.md", 101)
        code, _, err = run_cli(
            ["generate", "--memory-dir", self.mem, "--today", TODAY,
             "--output", self.path("out.md")]
        )
        self.assertEqual(code, 0)
        self.assertIn("reference_glossary.md", err)

    def test_zh_tw_strings(self) -> None:
        """Both warnings are localized."""
        pad(self, "reference_glossary.md", 101)
        _, _, err = self.validate("--locale", "zh-TW", "--index-max-bytes", "1")
        self.assertIn("尺寸警告：MEMORY.md 有", err)
        self.assertIn("尺寸警告：下列檔案超過 100 行", err)
        fatten(self, "reference_glossary.md", 20481)
        _, _, err = self.validate("--locale", "zh-TW")
        self.assertIn("尺寸警告：下列檔案超過 20480 bytes", err)
        self.assertIn("冷檔", err)


if __name__ == "__main__":
    unittest.main()
