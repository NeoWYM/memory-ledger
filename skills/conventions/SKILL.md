---
name: conventions
description: Conventions for tracking project progress in Claude Code auto-memory with status, observe_until, checkpoints, chores and leftovers frontmatter, the generated dashboard.md, the archive index and wikilinks. Use when creating or updating a project memory file, closing a project, or when the memory-ledger hook or validator reports a finding.
---

# memory-ledger conventions

Project memories carry a few frontmatter fields. A script (`memory-ledger generate`) turns them into `dashboard.md`, and a validator (`memory-ledger validate`, also run by a hook after every write) checks them. The rules below exist because anything maintained by hand in two places drifts, and anything judged by eye gets overdue dates wrong.

## The memory directory

Commands need an explicit directory: `--memory-dir DIR` or the `MEMORY_LEDGER_DIR` environment variable. Use the auto-memory directory given in your system prompt. Never guess it from the working directory.

```bash
memory-ledger generate --memory-dir "<dir>"
memory-ledger validate --memory-dir "<dir>"
```

Output language is `en` by default; set `MEMORY_LEDGER_LOCALE=zh-TW` or pass `--locale` for Traditional Chinese. Optionally set `MEMORY_LEDGER_HOOK_LOG` to an absolute (or `~/`) file path (a relative path writes nothing) to have the PostToolUse hook append one JSON line (`ts`, `file`, `result`, `findings`) per validated project file.

## Frontmatter on `type: project` files

Fields live under `metadata:` in Claude Code's memory format. List items must be indented below their key; an unindented item is valid YAML but is silently dropped by the parser, so the validator reports it (file and line).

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

1. `status` is mandatory on every project file. Exactly five values are valid:
   - `todo`: planned, not started.
   - `active`: in progress with no fixed observation deadline.
   - `observing`: running under observation; normally has `observe_until`.
   - `done`: finished.
   - `superseded`: replaced by another project file; kept as history.

   `done` and `superseded` are terminal: they leave the dashboard, and the terminal check runs before the `observe_until` check, so a stale deadline cannot resurrect a closed project. Any other value (for example `open` or `closed`) makes the project silently vanish from the dashboard, which is why the validator rejects it.
2. `observe_until` (`YYYY-MM-DD`) is the project's own observation window. A project has at most one. It is compared with today's date by the script, not by eye.
3. Dates for sub-items go in `checkpoints`, never in `observe_until`. Each item is `YYYY-MM-DD | what to check`. Borrowing `observe_until` for one lagging sub-item misreports the whole project's window; a date written only in the body is invisible to the dashboard and never comes due. A checkpoint whose date does not parse never comes due either, so the validator rejects it. When a checkpoint is checked, delete the line (record the conclusion in the body) or move it to the next date.
4. Undated to-dos go in `chores`, one line each. A chore is a single action that is already decided, has a known method, and can be done at any time without changing the outcome. All three must hold:
   - no decision: otherwise open a `todo` project;
   - no timing: otherwise use a checkpoint;
   - no result to interpret: if doing it produces a number or a PASS/FAIL, it is a check, so use a checkpoint.

   Chores are rendered even for terminal projects, because a finished project's loose ends are the ones most likely to be forgotten. Do not turn the section into a task list; implementation steps belong in the body. Chores rot silently because nothing expires them, so write each with a one-line way to verify it is still undone, and verify before acting on one. To finish a chore, delete the line from the frontmatter and regenerate; never tick anything in `dashboard.md`.
5. Paths that should disappear after closing go in `leftovers`, filled in when you close the project (`done` or `superseded`; items under any other status are not listed). Use absolute paths or `~/...`; a relative path is a validator finding. List what you expect to be removed, such as a scratch working directory (`~/work/tasks/example/`) or one large artifact (`/srv/data/big-export.csv`), not a whole directory you intend to keep. While a listed path exists, the dashboard shows one line for it in the chores section and counts it; once the path is gone the line disappears on the next `generate`, so there is nothing to delete or tick. Unlike a chore it needs no verification line: the dashboard checks the filesystem itself.
6. Loose to-dos with no project to attach to get a small project file with `status: todo`. `dashboard.md` holds links and one-line summaries only; it is never a content store.

## dashboard.md is generated

Never edit it by hand. Change the frontmatter, then run `memory-ledger generate`. Regenerate rather than read an old snapshot: overdue is computed at generation time.

## Indexes: MEMORY.md and archive_index.md

- `MEMORY.md` is the always-loaded index for things that still affect the next action. One line per entry: what it is and when to open it.
- `archive_index.md` is the permanent, append-only record of closed work, in the same section layout. Keeping closed items out of `MEMORY.md` stops the always-loaded file growing with every finished project.
- When a project becomes `done` or `superseded`, move its link from `MEMORY.md` to `archive_index.md` in the same edit. This is exactly the moment the link is forgotten, because the project has just left the dashboard; forgetting it leaves the file reachable from nowhere.
- The full validator checks both directions across the indexes together (`MEMORY.md`, `archive_index.md`, and any generated `INDEX.md` that one of them links to): every memory file must be reachable from one of them, and every index link must point at an existing file. `MEMORY.md`, `archive_index.md`, `dashboard.md` and generated `INDEX.md` files are exempt from needing an index line; a hand-written `INDEX.md` is an ordinary memory file.
- A scoped validate (with file arguments) skips the index check, because the index is a whole-directory property and a single file would make every other file look orphaned.
- Entries that never close (incidents, references) are what makes `MEMORY.md` grow. A directory of them can sit behind a generated sub-index: `memory-ledger generate --subindex DIR` writes `DIR/INDEX.md` (one line per file, from `open_when` or `description`), and files linked from it count as indexed. `MEMORY.md` must then carry one markdown link to `DIR/INDEX.md` (without it the directory is unreachable; a link only from `archive_index.md` marks the directory as closed); keep a per-file line only when the trigger is "before doing X" rather than a symptom. Generated `INDEX.md` files are refreshed on every `generate` (not with `--output`); when one is out of date the validator warns. Never edit a generated `INDEX.md` by hand — set `open_when` in the file's frontmatter instead. A hand-written `INDEX.md` is left alone and is checked like any other memory file.

## Generated MEMORY.md (when MEMORY.header.md exists)

- If the memory directory holds `MEMORY.header.md`, `MEMORY.md` is generated: never edit it by hand. Its `sections:` list fixes the section order, its body is the preamble, and `pinned:` holds verbatim lines (`<section> | - <line>`) for things that belong to no file, such as the pointer at a generated `INDEX.md`.
- To put a file in the index, set under `metadata:`: `section` (one of the header's sections; any other value is a finding because the file would vanish silently), `open_when` (one sentence: when to open it — a trigger, not progress), optionally `title` (link text; defaults to `name`, then the first heading, then the filename) and `group` (files sharing section and group render on one line; inside a group `open_when` may be omitted). Then run `memory-ledger generate`.
- Creating a memory file therefore means: write the file with `section` + `open_when`, run `generate`. A line appended to `MEMORY.md` by hand is overwritten at the next `generate`; the validator's "out of date" warning says so. Closing a project is unchanged: set a terminal status and move its link to `archive_index.md`; terminal and archived files are never rendered.
- Adopting an existing hand-written index: `memory-ledger migrate-index --memory-dir DIR --dry-run`, read the plan, run without `--dry-run`, review the printed member-level differences (ordering inside a line is ignored; label mismatches between the hand-written `[label]` and the file's `type` are listed), then `generate`. Back the directory up first.

## Wikilinks

- `[[target]]` is the secondary navigation layer between memory files. The target is a filename stem or a frontmatter `name:`; both spellings are valid and `-` is treated as `_`.
- Text inside double brackets that is not a plain name (JSON like `[["a","b"]]`) is not a link and is ignored.
- There is deliberately no exception list; an allow-list rots like the links do. Do not use wikilink syntax for things outside the memory directory; write a plain path instead.
- When writing about wikilink syntax itself, do not type literal double brackets around an example name, or the validator will treat it as a real link.
- Wikilink checks can be scoped to one file, so the hook catches a typo at write time.

## Size warnings

- `MEMORY.md` is loaded into every session, so every line in it is paid on every turn. The unscoped validate warns when it exceeds 120 lines or 24576 bytes (`--index-max-lines` / `--index-max-bytes`, or the matching `MEMORY_LEDGER_*` variables; 0 disables).
- A memory file over 20480 bytes (`--file-max-bytes`) or 100 lines (`--file-max-lines`) is usually a progress log. The two limits are independent; bytes are the better measure, and setting the line limit to 0 relies on them alone. Only files linked from `MEMORY.md` are measured, because a closed project reachable only through `archive_index.md` is never loaded unless opened on purpose.
- A closed project over the limit: condense it. Keep the current state, each decision with its reason, and pointers to where the history lives; drop the step-by-step narrative.
- An open project over the limit: relocate instead of deleting. Move the sections of finished stages verbatim into a cold companion file (`<name>_stage_log.md`, `type: project`, a terminal `status`, no `section`, no checkpoints), link it from `archive_index.md` only, and leave a section in the main file that says when to open which part of it. Check that the cold file's body equals the removed lines. Never move a section that a checkpoint or an unmet exit condition names, and before moving, search the other files for references to the section headings.
- Size warnings never change the exit code and the hook never runs them. Treat a warning as a prompt to act at the next natural boundary (a stage closing, a project going terminal), not as something to silence immediately.

## Validator and hook

- `memory-ledger validate --memory-dir DIR` checks statuses, checkpoint dates, list indentation, wikilinks and index coverage, then prints size warnings. Exit 1 on any finding (size warnings do not count). With file arguments the index and size checks are skipped.
- The plugin installs a PostToolUse hook for Write, Edit and MultiEdit. It acts only on `*/memory/project_*.md`, validates just the edited file (so a stale problem in another file does not flood an unrelated edit), and exits 2 with the findings on stderr. For any other path, or unreadable input, it does nothing.
- `memory-ledger generate` also prints the same findings as warnings after writing, without failing.
- When the hook reports a finding, fix the frontmatter first, then regenerate.
