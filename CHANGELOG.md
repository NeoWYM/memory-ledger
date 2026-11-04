# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow the plugin's `version` in `.claude-plugin/plugin.json`.

## [Unreleased]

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
