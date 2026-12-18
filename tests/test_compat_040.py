"""0.4.0 output compatibility: memory dirs not using `leftovers` see no change."""
from __future__ import annotations

from helpers import FixtureCase, run_cli

# The 0.4.0 messages, verbatim (commit 4b8468c). Do not edit: the point of this
# test is that they stay byte-identical when no project file uses `leftovers`.
EXPECTED_ERR = {
    "en": (
        "zero-indent list item(s) under checkpoints/chores — indent them below "
        "their key or they are silently ignored:\n"
        "  project_delta_api.md:12: - zero item\n"
        "checkpoints/chores given a scalar value — it is silently ignored; put each "
        "item on its own indented `- ` line (or use `[]` for none):\n"
        "  project_delta_api.md:10: checkpoints: 2026-03-20 | scalar\n"
    ),
    "zh-TW": (
        "checkpoints/chores 底下有零縮排的清單項目——請縮排到該欄位之下，否則會被靜默忽略：\n"
        "  project_delta_api.md:12: - zero item\n"
        "checkpoints/chores 被給了純量值——會被靜默忽略；請改成每項各自一行縮排的 `- `"
        "（沒有項目就寫 `[]`）：\n"
        "  project_delta_api.md:10: checkpoints: 2026-03-20 | scalar\n"
    ),
}


class Compat040Tests(FixtureCase):
    """Zero-indent chores and scalar checkpoints report the 0.4.0 text."""

    def setUp(self) -> None:
        """Break one project file the way 0.4.0 users could."""
        super().setUp()
        self.replace_in(
            "project_delta_api.md",
            "  status: active\n",
            "  status: active\n  checkpoints: 2026-03-20 | scalar\n  chores:\n- zero item\n",
        )

    def test_validate_stderr_is_byte_identical(self) -> None:
        """Full and scoped validate print exactly the 0.4.0 findings."""
        for locale, expected in EXPECTED_ERR.items():
            for scope in ([], [self.path("project_delta_api.md")]):
                code, _, err = run_cli(
                    ["validate", "--memory-dir", self.mem, "--locale", locale, *scope]
                )
                self.assertEqual(code, 1)
                self.assertEqual(err, expected)
