# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow the plugin's `version` in `.claude-plugin/plugin.json`.

## [Unreleased]

## [0.6.0] - 2026-12-20

### Added

- `memory-ledger agenda [--memory-dir DIR] [--date YYYY-MM-DD] [--json]`: a read-only listing of what a dashboard generated for `--date` (default: the system date) would flag. It selects checkpoints of non-terminal projects dated on or before the date (`overdue_days` is 0 on the day itself), `observe_until` dates of non-terminal projects strictly before it, every `chores` item (closed projects included), and the existing `leftovers` paths of closed projects (kind `leftover`). Checkpoint lines that do not parse or carry a date that does not exist are skipped, as in the dashboard. With `--json` it prints `{date, items[]}` where each item has `kind`, `file`, `name`, `status`, `date`, `overdue_days` and `text` (`date` and `overdue_days` are `null` for chores and leftovers; UTF-8 is not escaped); without it, the same items as tab-separated lines (kind, date or `-`, overdue days or `-`, file, text). Order: overdue items by date (ties by file name, then `observe_until` before checkpoints, then file order), items due on the date, chores, leftovers. `MEMORY_LEDGER_DIR` is the fallback for `--memory-dir`. It exits 2 with empty stdout when there is no memory directory, the directory is missing, or `--date` is not a real `YYYY-MM-DD` date. It writes nothing.

### Changed

- Tests only: `test_unset_or_empty_creates_no_file` in `tests/test_hook_log.py` now checks that the hook creates no file anywhere when `MEMORY_LEDGER_HOOK_LOG` is unset or empty (the whole temp tree with cwd, `HOME` and `TMPDIR` pointed at it, plus every write-capable open during an in-process run). The earlier version let a default log inside the memory directory or at a fixed path outside the test tree go unnoticed. Production code is unchanged.

### Upgrading from 0.5.x

- Nothing to change: `generate`, `validate` and `hook` behave exactly as in 0.5.0.

## [0.5.0] - 2026-12-18

### Added

- `leftovers` frontmatter list (a sibling of `chores`, under `metadata:`): paths that should be gone once a project is closed, such as a scratch working directory or a large intermediate file. For a project whose `status` is `done` or `superseded`, `generate` expands each item with `~` and, if it still exists (file or directory), shows one line in the chores section with the suffix "(leftover path still exists)" (zh-TW: 「（遺留路徑仍存在）」); these lines count toward the chores total. When the path is gone the line disappears by itself, so there is nothing to tick off. Items under a project that is not terminal are not listed. `validate` reports a scalar value, a zero-indent item, and any item that is not an absolute path after `~` expansion (checked for every status, since a relative path would be resolved against whatever directory the caller runs in). A relative item is never shown on the dashboard, so it does not change with the working directory. A trailing YAML comment (whitespace then `#`) on a `leftovers` item is ignored, both for the existence check and in the displayed text.
- `MEMORY_LEDGER_HOOK_LOG` (environment variable, opt-in): when set to an absolute path or one starting with `~/`, the PostToolUse hook appends one JSON line per validated project file with `ts` (ISO 8601 with microseconds and time zone, e.g. `2026-12-18T09:30:00.123456+08:00`), `file` (absolute path), `result` (`pass` or `fail`) and `findings` (number of finding lines the hook printed to stderr, not counting the hint line; one invalid `status` counts as 2: the heading plus the detail line). Skipped inputs write nothing. Unset or empty means no file is created. A path that is still relative after `~` expansion is silently not written. The parent directory is not created, and any error while writing is swallowed, so the hook's exit code and stderr are unchanged. The file is opened for append and closed on every call, so rename-style log rotation is safe.

### Upgrading from 0.4.x

- Nothing to change: with no `leftovers` key and `MEMORY_LEDGER_HOOK_LOG` unset, behaviour is identical to 0.4.0.
- To use `leftovers`, add the list when you close a project and list only paths you expect to disappear, as absolute paths or `~/...`; do not list a directory you intend to keep.
- To record hook runs, export `MEMORY_LEDGER_HOOK_LOG=/absolute/path/to/hook.log` (or `~/...`; a relative path writes nothing) in the environment Claude Code runs the hook in (for example the `env` block of its `settings.json`); create the parent directory yourself. If you rotate the file with logrotate, a plain rename-style rotation is enough, and `copytruncate` is not needed.

## [0.4.0] - 2026-12-16

### Added

- Per-file byte limit: the unscoped `validate` and `generate` warn when a file linked from `MEMORY.md` (or a generated `INDEX.md`) exceeds 20480 bytes. Tune or disable with `--file-max-bytes` or `MEMORY_LEDGER_FILE_MAX_BYTES` (`0` disables). The line limit is unchanged and independent, so a file can be listed under both. Line counts miss files made of few, very long lines and flag small hard-wrapped ones; bytes do neither.
- The byte warning names the remedy: for a project still open, move the sections of finished stages verbatim to a cold companion file (terminal status, linked only from `archive_index.md`) and leave a pointer; condense a closed one. The README and the `memory-ledger:conventions` skill describe the steps and what must not be moved.

### Upgrading from 0.3.x

- Nothing to change. Expect a new warning for files over 20480 bytes that the line limit did not catch. To rely on bytes alone, set `--file-max-lines 0` or `MEMORY_LEDGER_FILE_MAX_LINES=0`.

## [0.3.0] - 2026-11-04

### Added

- Generated `MEMORY.md`, opt-in by creating `MEMORY.header.md`: its `sections:` list fixes the section order, its body is the preamble, and an optional `pinned:` list (`<section> | - <line>`) keeps verbatim lines that belong to no single file. Each live file joins the index through frontmatter `section` (required), `open_when` (the trigger; falls back to `description` with a warning), optional `title` (defaults to `name`, the first heading, then the filename) and optional `group` (files sharing a section and group render on one line). Labels come from the directory for files under a subindexed directory (`incident_kb/` → `[incident]`) and from `type` otherwise. Terminal projects and files linked from `archive_index.md` are never rendered. `generate` writes `MEMORY.md` whenever the header exists (not with `--output`).
- `memory-ledger migrate-index --memory-dir DIR [--dry-run]`: reads a hand-written `MEMORY.md` (refused when it has no `## ` sections), tags each linked file with `section`/`title`/`open_when`/`group` (plain-text insertion that keeps each line's ending and the existing child indentation, quotes YAML-unsafe values, never overwrites a key, gives a file without frontmatter a minimal block, and refuses files with a BOM, an unclosed frontmatter or an inline `metadata:` — checked before anything is written, also in `--dry-run`), then writes `MEMORY.header.md` last. Lines whose links all point at index files (a pointer at a generated `INDEX.md`) are pinned verbatim; lines mixing such a pointer with tagged files, links outside the memory directory, missing files, partially parsed lines and prose inside a section are listed for attention; hand-written labels that disagree with the file's `type` are reported. It ends with the member-level (section, file, title, trigger, group) difference between the hand-written index and a fresh render. `MEMORY.md` itself is not written; run `generate` afterwards (which also refreshes generated `INDEX.md` files, whose titles may have changed).
- Validator: a `section` missing from the header, a malformed `pinned:` item, a pinned section not in `sections:` and a header list key written as a scalar are findings (each would silently drop something from the index); a missing `open_when` and a `MEMORY.md` whose members differ from a fresh render (typically a line added by hand) are warnings. `generate` refuses to write `MEMORY.md` when the header has no `sections:` (it would hold only the preamble).

### Upgrading from 0.2.x

- Nothing changes until you create `MEMORY.header.md`. To adopt: `memory-ledger migrate-index --memory-dir DIR --dry-run`, read the plan (unparsed lines, pinned lines, label mismatches), run it without `--dry-run`, review the printed differences, then `memory-ledger generate`. Keep a backup of the memory directory first: migrate-index edits the frontmatter of every indexed file.
- After adoption, a line added to `MEMORY.md` by hand survives only until the next `generate`; the durable way to add an entry is `section` + `open_when` on the file. The validator's "out of date" warning is the reminder.
- The `memory-ledger:conventions` skill describes the fields and the adoption steps.

## [0.2.0] - 2026-11-04

### Added

- Size warnings: the unscoped `validate` and `generate` warn when `MEMORY.md` exceeds 120 lines or 24576 bytes, or when a file linked from `MEMORY.md` (or a generated `INDEX.md`) exceeds 100 lines. Tune or disable with `--index-max-lines`, `--index-max-bytes`, `--file-max-lines` or the matching `MEMORY_LEDGER_*` environment variables (`0` disables). Warnings never change the exit code.
- Generated sub-indexes: `generate --subindex DIR` writes `DIR/INDEX.md` with one line per file (title from `title`, `name`, the first heading or the filename; hint from `open_when` or `description`). Generated `INDEX.md` files (recognised by their exact banner line) are refreshed on each `generate` without `--output`; `--subindex` is only needed the first time. Files listed in a generated `INDEX.md` that `MEMORY.md` (or, for a closed directory, `archive_index.md`) links to count as indexed, so `MEMORY.md` can point at a directory with one line instead of listing every file.
- `validate` and `generate` warn when a generated `INDEX.md` no longer lists what its directory holds.
- `CHANGELOG.md`.

### Changed

- The "link(s) pointing at a missing file" finding is now titled `index link(s)` rather than `MEMORY.md link(s)`, since generated `INDEX.md` entries are checked too.

### Upgrading from 0.1.x

- No migration for existing memory directories. Exit codes are unchanged for existing inputs; the new output is the advisory size warning on stderr, which is likely to list some files on first run. Condense them at the next natural boundary or raise the limit.
- A file you already have named `INDEX.md` (any directory) is left exactly as it is and keeps its 0.1.x treatment as an ordinary memory file (needs an index line, wikilinks checked): it is not refreshed, not read as an index, and `--subindex` on that directory is refused until you move it aside.
- To start using sub-indexes, run `memory-ledger generate --memory-dir DIR --subindex <subdir>` once, add a line to `MEMORY.md` pointing at `<subdir>/INDEX.md`, then remove the per-file lines it replaces. Keep a per-file line for anything whose trigger is "before doing X" rather than a symptom.
- The `memory-ledger:conventions` skill gained a "Size warnings" section and a note on sub-indexes.

## [0.1.1] - 2026-10-08

### Fixed

- Quoted YAML scalars and list items (as re-serialized by Claude Code's memory writer) are unquoted before validation; an empty quoted `status` is still reported.

## [0.1.0] - 2026-10-08

### Added

- Initial release: dashboard generator, validator, PostToolUse hook, `conventions` and `due` skills.
