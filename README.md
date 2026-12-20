# memory-ledger

A [Claude Code](https://code.claude.com) plugin that turns auto-memory project notes into a tracked ledger.

- **Dashboard**: `memory-ledger generate` builds `dashboard.md` from the `status`, `observe_until`, `checkpoints`, `chores` and `leftovers` frontmatter of your `project_*.md` memory files: what is overdue, what is due, what is being observed, active, or still a to-do.
- **Validator**: `memory-ledger validate` catches the failures that otherwise go unnoticed: an unknown `status` (the project silently disappears), an unparseable checkpoint date or an unindented list item (it never comes due), dangling `[[wikilinks]]`, and memory files unreachable from the indexes.
- **Hook**: a PostToolUse hook validates every `project_*.md` you write, at write time.
- **Skills**: `memory-ledger:conventions` (the rules, for Claude to follow) and `memory-ledger:due` (a daily review routine with a PASS/FAIL/BLOCKED table).

Pure Python standard library; no dependencies.

## Install

```text
/plugin marketplace add NeoWYM/memory-ledger
/plugin install memory-ledger@memory-ledger
```

Per the Claude Code plugin documentation, a plugin's `bin/` directory is added to the Bash tool's PATH while the plugin is enabled, so Claude can run `memory-ledger` as a bare command. If it is not found, or to use it from your own shell, run the script from the plugin's install directory. Installed plugins are copied to `~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/` ([plugin loading](https://code.claude.com/docs/en/plugins/loading)); `CLAUDE_CODE_PLUGIN_CACHE_DIR`, when set, replaces the `~/.claude/plugins` root ([environment variables](https://code.claude.com/docs/en/env-vars)). The snippet picks the highest installed version and fails with a message if the plugin is not found. It ends with `exit 1` on failure, so in an interactive shell save it as a script or run it via `bash -c` rather than pasting it directly:

```bash
root="${CLAUDE_CODE_PLUGIN_CACHE_DIR:-$HOME/.claude/plugins}"
dir=$(for d in "$root"/cache/*/memory-ledger/*/; do
  [ -f "${d}scripts/memory_ledger.py" ] && printf '%s %s\n' "$(basename "$d")" "$d"
done | sort -V -k1,1 | tail -1 | cut -d' ' -f2-)
[ -n "$dir" ] || { echo "memory-ledger plugin not found under $root/cache" >&2; exit 1; }
python3 "${dir}scripts/memory_ledger.py" validate --memory-dir <dir>
```

Or symlink `bin/memory-ledger` onto your PATH.

## Frontmatter

Put the fields under `metadata:` in the project memory file, the way Claude Code writes memory files. List items must be indented.

```yaml
---
name: example-project
description: One line shown on the dashboard
metadata:
  type: project
  status: observing
  observe_until: 2026-12-01
  checkpoints:
    - 2026-11-20 | verify the first scheduled run produced output
  chores:
    - remove the temporary branch
  leftovers:
    - ~/work/tasks/example/
---
```

| Field | Meaning |
| --- | --- |
| `type: project` | Required for the file to be tracked. |
| `status` | `todo`, `active`, `observing`, `done` or `superseded`. `done` and `superseded` are terminal and leave the dashboard. Anything else is a validation error. |
| `observe_until` | `YYYY-MM-DD`. The project's own observation window; at most one. Shown as overdue once past. |
| `checkpoints` | List of `YYYY-MM-DD \| what to check`. Dated sub-items; shown in their own section, flagged when overdue or due today. |
| `chores` | List of undated to-dos. Rendered even for terminal projects. |
| `leftovers` | List of absolute paths (or `~/...`) expected to be gone once the project is closed, for example a scratch directory or a large export such as `/srv/data/big-export.csv`. Only for `done` and `superseded` projects: each path that still exists is shown as one line in the chores section (and counted there), marked "(leftover path still exists)"; the line disappears once the path does. Do not list a directory you mean to keep. A trailing YAML comment (`- ~/work/tmp/  # scratch`) is ignored. A non-absolute path is a validation error for every status, and is never shown on the dashboard. |

The full rules, and the reasons for them, are in [`skills/conventions/SKILL.md`](skills/conventions/SKILL.md).

## Command line

```text
memory-ledger generate --memory-dir DIR [--output PATH] [--locale en|zh-TW] [--today YYYY-MM-DD] [size flags]
memory-ledger validate --memory-dir DIR [size flags] [FILES...]
memory-ledger agenda [--memory-dir DIR] [--date YYYY-MM-DD] [--json]
memory-ledger hook          # reads PostToolUse JSON on stdin
```

- The memory directory is never derived from the working directory. Pass `--memory-dir` or set `MEMORY_LEDGER_DIR`; without either, `generate` and `validate` refuse to run (exit 2).
- `generate` writes `<memory-dir>/dashboard.md` unless `--output` is given and prints findings as warnings. Exit 0 on success, 2 on a usage or write error.
- `validate` exits 0 when clean, 1 on any finding, 2 on a usage error (no memory directory, a file argument that does not exist) or an internal error. With file arguments it checks only those files and skips the index and size checks.
- `agenda` lists what a dashboard generated for `--date` (default: the system date) would flag, and writes nothing: checkpoints dated on or before the date (with `overdue_days`, 0 on the day itself), `observe_until` dates strictly before it, every `chores` item (closed projects included), and the existing `leftovers` paths of closed projects. It reads the same project files as `generate` and applies the same rules, but only returns raw data. With `--json` the output is `{"date": ..., "items": [...]}`; each item has `kind` (`checkpoint`, `observe_until`, `chore` or `leftover`), `file`, `name`, `status`, `date` and `overdue_days` (both `null` for chores and leftovers) and `text` (the checkpoint text, the project description for `observe_until`, the chore line, or the leftover path without its comment), in UTF-8 and not escaped. Without `--json` the same items are printed in the same order as tab-separated lines: kind, date (`-` if none), overdue days (`-` if none), file, text. Order: overdue items by date (ties by file name, then `observe_until` before checkpoints, then file order), then items due on the date, then chores, then leftovers. Exit 2 with empty stdout when there is no memory directory, the directory does not exist, or `--date` is not a real `YYYY-MM-DD` date.
- `hook` exits 0 (nothing to report, or any internal error) or 2 (findings on stderr).
- `--today` overrides the date (used by the tests and for reproducible output).

## Size warnings

`MEMORY.md` is loaded into every session, so its size is paid on every turn, and a memory file that keeps growing is usually a progress log that should be condensed to its decisions. The unscoped `validate` (and `generate`) measure both and print a warning on stderr when a limit is exceeded. Warnings never change the exit code: the files most likely to be over are the active ones, and failing the daily check for weeks until they close would only teach everyone to ignore it.

| Flag | Environment variable | Default | Measures |
| --- | --- | --- | --- |
| `--index-max-lines` | `MEMORY_LEDGER_INDEX_MAX_LINES` | 120 | lines in `MEMORY.md` |
| `--index-max-bytes` | `MEMORY_LEDGER_INDEX_MAX_BYTES` | 24576 | bytes in `MEMORY.md` |
| `--file-max-lines` | `MEMORY_LEDGER_FILE_MAX_LINES` | 100 | lines in each file linked from `MEMORY.md` |
| `--file-max-bytes` | `MEMORY_LEDGER_FILE_MAX_BYTES` | 20480 | bytes in each file linked from `MEMORY.md` |

`0` disables a limit; a flag wins over the variable. Only files linked from `MEMORY.md` (or a generated `INDEX.md`, see below) are measured: a closed project reachable through `archive_index.md` alone is never loaded unless someone opens it, so its length costs nothing. The hook never runs the size sweep.

The two per-file limits are independent, and a file can be listed under both. Bytes are the better measure of what a file costs to read: a hard-wrapped small file trips the line limit, while a file of very long lines never does. Set `--file-max-lines 0` to rely on bytes alone.

What to do with a file over the limit depends on whether its project is closed. A closed one should be condensed. An open one usually cannot be: its history still carries identifiers and caveats that someone will need. Move it instead:

- Cut the sections of finished stages, verbatim, into a cold companion file (for example `project_x_stage_log.md`) with a terminal `status` and no `section`, and link that file from `archive_index.md` only.
- Leave a short section in the main file that says which situation calls for which part of the cold file.
- Check the move mechanically: the cold file's body equals the lines removed, and `validate` still passes.
- Do not move a section that a checkpoint or an unmet exit condition refers to, and give the cold file no checkpoints.

Nothing is deleted, and the main file shrinks to its current state. The two files together are larger than the original; the saving is in sessions that only need the main file.

## Sub-indexes

Entries that never close — incident write-ups, references — are what makes `MEMORY.md` grow, because the archive flow only drains projects. A sub-index moves a whole directory of them behind one line:

```text
memory-ledger generate --memory-dir DIR --subindex incident_kb
```

writes `incident_kb/INDEX.md`: one line per `*.md` file in that directory, `- [title](file) — hint`. The title comes from frontmatter `title`, then `name`, then the file's first `# ` heading, then the filename; the hint from `open_when`, then `description`. A file with none of these is still listed by title, so it stays reachable. Then replace the per-file lines in `MEMORY.md` with one markdown link such as `- [Incidents](incident_kb/INDEX.md) — read before diagnosing` (a plain mention is not a link) — keep a per-file line only for files whose trigger is "before doing X" rather than a symptom.

- Every `INDEX.md` that memory-ledger generated (recognised by its exact banner line) is refreshed on each `generate`; `--subindex` is only needed to create the first one (it is repeatable, and must name a subdirectory of the memory dir using letters, digits, `_`, `-` and `/`). With `--output` (a preview written elsewhere) existing ones are left alone and only directories named with `--subindex` are written. A hand-written file named `INDEX.md` is never touched and `--subindex` refuses to replace it; it is treated as an ordinary memory file (it needs an index line and its wikilinks are checked), exactly as in 0.1.x.
- Files listed in a generated `INDEX.md` count as indexed only when `MEMORY.md` or `archive_index.md` links to that `INDEX.md`; otherwise the whole directory is unreachable and reported as such. A directory linked only from `archive_index.md` is a closed one: reachable, but not measured by the size sweep. A generated `INDEX.md` itself needs no index line. File names containing `)` cannot be listed (markdown has no plain link form for them) and are reported as unreachable.
- `validate` and `generate` warn (without failing) when a generated `INDEX.md` no longer lists what its directory holds, for example after a new file or a changed `description`. Only the entry lines are compared, so regenerating under another locale does not count as stale. A new file is also reported as unreachable until you regenerate.

## Locale

Dashboard text is selected by `--locale` or `MEMORY_LEDGER_LOCALE`. Available: `en` (default) and `zh-TW` (Traditional Chinese). Most validator messages are English in both locales. Three are localized: the zero-indent list item message, the placeholder inside the malformed-checkpoint message, and the hook hint. Tools that read the dashboard by heading should pin a locale; the emoji prefixes of the section headings are the same in every locale.

## Hook behaviour

`hooks/hooks.json` registers a PostToolUse hook for `Write|Edit|MultiEdit`. Plugin hooks fire in every project, so the hook is deliberately conservative:

- It acts only when `tool_input.file_path` matches `*/memory/project_*.md` and the file's frontmatter has `type: project`; the memory directory is the file's parent directory. Other files (for example notes in an unrelated `memory/` folder) are ignored.
- It validates just that file (statuses, checkpoints, leftovers, list indentation, wikilinks), so a problem in another file does not interrupt an unrelated edit.
- On findings it exits 2 and writes them to stderr, which Claude sees. Otherwise it exits 0 with no output, including on malformed or missing input.
- Optional run log: set `MEMORY_LEDGER_HOOK_LOG` to an absolute path or one starting with `~/` and the hook appends one JSON line per validated file, e.g. `{"ts": "2026-12-18T09:30:00.123456+08:00", "file": "/path/to/memory/project_x.md", "result": "fail", "findings": 2}`. `findings` counts the finding lines printed to stderr, not the hint line (one invalid `status` is 2 lines: heading and detail). Skipped inputs write nothing; unset or empty creates no file; a path that is still relative after `~` expansion is silently not written; the parent directory is not created; a failed write is ignored and never changes the exit code or stderr. The file is opened and closed on every call, so rotating it by rename (logrotate without `copytruncate`) is safe.

## Adopting in an existing memory directory

1. Run `memory-ledger validate --memory-dir <dir>` and read the findings. Old files usually need a `status` (use `done` for finished work) and an entry in `MEMORY.md` or `archive_index.md`.
2. Add `status` (and, where it applies, `observe_until`, `checkpoints`, `chores`, `leftovers`) to the project files you want tracked.
3. Run `memory-ledger generate --memory-dir <dir>`.
4. Move links of finished projects from `MEMORY.md` to `archive_index.md` so the always-loaded index stays small. Both files together, plus any generated `INDEX.md`, are what the validator treats as "the index".
5. When `MEMORY.md` still grows, put evergreen directories behind a sub-index (above).

## Generated MEMORY.md

The index lines in `MEMORY.md` drift: the trigger text is written once and the file moves on. Keeping the trigger next to the file fixes that. Create `MEMORY.header.md` in the memory directory and `generate` writes `MEMORY.md` from it plus the frontmatter of every live file:

```yaml
---
sections:
  - Infrastructure
  - Tools
pinned:
  - Infrastructure | - [incidents](incident_kb/INDEX.md) — read before diagnosing
---
# Memory Index

> Preamble text, kept verbatim at the top.
```

| Field (under `metadata:`) | Meaning |
| --- | --- |
| `section` | Required for the file to appear; must be one of the header's `sections:` (anything else is a validation finding, because the file would silently vanish). |
| `open_when` | The trigger: when to open this file. Missing (and no `group`) falls back to `description` with a warning. |
| `title` | Link text. Defaults to `name`, then the first `# ` heading, then the filename. |
| `group` | Files with the same section and group render on one line: `- [ref] Group: [a](a.md) (when a); [b](b.md)`. |

The label (`[project]`, `[ref]`, `[feedback]`, …) comes from `type`; files under a subindexed directory are labelled by it (`incident_kb/` → `[incident]`). Terminal projects and files linked from `archive_index.md` are never rendered, so closing a project still just means moving its link to the archive. Lines that belong to no file (a pointer at a generated `INDEX.md`) go in `pinned:` as `<section> | - <line>`.

A line added to `MEMORY.md` by hand survives until the next `generate` and the validator warns that the index is out of date; the durable way to add an entry is `section` + `open_when` on the file. `--output` previews the dashboard only and leaves `MEMORY.md` alone.

To adopt an existing hand-written index:

```text
memory-ledger migrate-index --memory-dir DIR --dry-run   # plan: files to tag, unparsed lines, pinned lines, label mismatches
memory-ledger migrate-index --memory-dir DIR             # writes MEMORY.header.md and the per-file fields; prints member-level differences
memory-ledger generate --memory-dir DIR                  # writes MEMORY.md
```

`migrate-index` understands lines of the form `- [label] [title](file) — trigger` and grouped lines `- [label] Group: [a](a.md) (trigger); [b](b.md)` (full-width `：；（）` too). It never overwrites a field that already exists and never writes `MEMORY.md`. Lines that point only at index files (such as `incident_kb/INDEX.md`) are pinned verbatim; anything it cannot place — a line mixing such a pointer with ordinary files, a link outside the memory directory, a missing file, prose inside a section — is printed for you to handle, and so is a hand-written label that disagrees with the file's `type`. Files with a BOM, an unclosed frontmatter or an inline `metadata:` are refused before anything is written. Back the directory up first: it edits the frontmatter of every indexed file. `generate` refuses to write `MEMORY.md` while the header has no `sections:`.

## Upgrading

See [CHANGELOG.md](CHANGELOG.md); each release lists what, if anything, an existing memory directory needs. 0.2.0 needs nothing: its new checks are warnings and sub-indexes are opt-in. 0.3.0 needs nothing either until you create `MEMORY.header.md`; use `migrate-index` for that. 0.4.0 needs nothing: it adds a per-file byte warning. 0.5.0 needs nothing: with no `leftovers` key and `MEMORY_LEDGER_HOOK_LOG` unset, output is identical to 0.4.0; both are opt-in. 0.6.0 needs nothing: it adds the read-only `agenda` subcommand and changes no existing output.

## Development

```text
python3 -m unittest discover -s tests
claude plugin validate .
```

Tests use a synthetic memory directory under `tests/fixtures` and golden dashboards under `tests/golden`.

## Limitations

- It depends on Claude Code's auto-memory file format: markdown files with a leading `---` frontmatter block and `metadata:`-nested fields. If that format changes, the parser may need updating.
- The frontmatter parser is intentionally small, not a YAML parser. It reads flat `key: value` lines plus the list fields (`checkpoints`, `chores`, `leftovers`; `sections`, `pinned` in the header file). It strips one matching pair of surrounding quotes from scalar values and list items (double quotes: `\"` and `\\` are unescaped, other escapes stay literal; single quotes: `''` becomes `'`), which is how Claude Code's memory writer may re-serialize them; unbalanced quotes are left as written. Block scalars (`|`, `>`), flow lists with items and multi-line values are not supported; a list item with no indentation would be ignored, so the validator reports it as a finding.
- Index link detection expects links shaped like `(name.md)` using word characters, hyphens and slashes.
- The hook only sees edits made through the Write, Edit and MultiEdit tools, not edits made by shell commands.
- A `project_*.md` file without `type: project` frontmatter is invisible to the dashboard and to every per-file check. The unscoped `validate` and the regenerate warnings list such files; the hook ignores them.
- `checkpoints`, `chores` and `leftovers` must be lists. A scalar value (`checkpoints: 2026-10-15 | text`) is reported as a finding because the parser would ignore it; use `[]` for none.
- The hook writes the `MEMORY_LEDGER_HOOK_LOG` line before it prints findings to stderr, so a log path that blocks (a FIFO, a stalled network file system) stalls the hook; point it at a local regular file. If an internal check fails and the error is swallowed, the log still records `pass`.

## License

MIT. See [LICENSE](LICENSE).

[繁體中文說明](README.zh-TW.md)
