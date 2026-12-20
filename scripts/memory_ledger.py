#!/usr/bin/env python3
"""memory-ledger: dashboard generator, validator and hook for Claude Code memory.

Source of truth is the `status` / `observe_until` / `checkpoints` / `chores` /
`leftovers` frontmatter of each `project_*.md` file in a memory directory. `dashboard.md`
is a generated view: edit the frontmatter and regenerate, never hand-edit.

Subcommands:
    generate --memory-dir DIR [--output PATH] [--locale en|zh-TW] [--today DATE]
    validate --memory-dir DIR [FILES...]
    agenda [--memory-dir DIR] [--date DATE] [--json]   (read-only; lists due and overdue items)
    hook     (reads PostToolUse JSON on stdin; exit 2 + stderr on findings)

Environment fallbacks: MEMORY_LEDGER_DIR, MEMORY_LEDGER_LOCALE (default en).
Standard library only.
"""
from __future__ import annotations

import argparse
import fnmatch
import glob
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Dict, List, Optional, Sequence, Tuple

ENV_DIR = "MEMORY_LEDGER_DIR"
ENV_LOCALE = "MEMORY_LEDGER_LOCALE"
ENV_HOOK_LOG = "MEMORY_LEDGER_HOOK_LOG"
DEFAULT_LOCALE = "en"

KV_RE = re.compile(r"^\s*([a-zA-Z_]+):\s*(.*)$")

# A list item inside a frontmatter block: "    - <text>".
LIST_ITEM_RE = re.compile(r"^\s+-\s+(.*)$")

# Frontmatter keys parsed as lists rather than scalars. Any other key keeps the
# flat key/value treatment, including `metadata:` whose indented children are
# deliberately flattened into the top level (that is how `status` is read).
LIST_KEYS = {"checkpoints", "chores", "leftovers"}

# List keys of MEMORY.header.md only. Kept apart from LIST_KEYS so a project
# file that happens to use `sections:` or `pinned:` as a scalar is treated
# exactly as in 0.2.0 by the validator and the hook.
HEADER_LIST_KEYS = {"sections", "pinned"}

# A pinned header line: "<section> | - <index line kept verbatim>". For lines
# that belong to no single file, such as a pointer at a generated INDEX.md.
PINNED_RE = re.compile(r"^(?P<section>[^|]+?)\s*\|\s*(?P<line>- .*)$")

# Values that plain `key: value` YAML would misread must be double-quoted on
# insertion; `unquote` strips the quotes again on read.
YAML_UNSAFE_RE = re.compile(r'(: )|( #)|^[\s"\'\[\]{}*&!|>%@`,#-]|[:\s]$|"')

# "2026-08-14 | verify the first scheduled run". The date is what makes a
# checkpoint come due, so it is required and validated, not free text.
CHECKPOINT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s*\|\s*(\S.*)$")

# Terminal states leave the dashboard; "superseded" is kept distinct from
# "done" because "replaced by another file" is a different fact.
TERMINAL_STATUSES = {"done", "superseded"}

# Any other value would silently drop a project off the dashboard.
VALID_STATUSES = TERMINAL_STATUSES | {"observing", "active", "todo"}

# A generated per-directory index (e.g. incident_kb/INDEX.md): one line per
# sibling file, rendered from frontmatter, so MEMORY.md can point at the
# directory with a single line instead of listing every file.
SUBINDEX_NAME = "INDEX.md"

# Every locale's banner carries this literal; it is how a generated INDEX.md is
# told apart from a hand-written file of the same name, which is never touched.
SUBINDEX_MARKER = "`memory-ledger generate`"

# When this file exists, MEMORY.md is generated from it plus the `section` /
# `open_when` frontmatter of every live file: its `sections:` list fixes the
# section order and its body is the index preamble. Its presence is the
# opt-in; without it MEMORY.md stays hand-written.
HEADER_NAME = "MEMORY.header.md"

# The hand-maintained and generated files at the memory root.
INDEX_FILES = {"MEMORY.md", "dashboard.md", "archive_index.md", HEADER_NAME}

# Index line labels: by directory for files under a subindexed directory
# (`incident_kb/` -> `incident`), else by frontmatter `type`.
LABEL_BY_TYPE = {"project": "project", "reference": "ref", "feedback": "feedback", "user": "user"}
LABEL_ORDER = ["project", "ref", "incident", "feedback", "user"]

# One hand-written index line, as migrate-index reads it. Members are
# `[title](file)` followed by an optional trigger in parentheses (full-width
# or ASCII) or after an em dash; an optional `[label]` may precede each.
INDEX_LABEL_RE = re.compile(r"\[(?P<label>[a-z][\w-]*)\](?!\()\s*")
INDEX_MEMBER_RE = re.compile(
    r"(?:\[(?P<label>[a-z][\w-]*)\](?!\()\s*)?"
    r"\[(?P<title>(?:[^\]\\]|\\.)+)\]\((?P<file>[\w\-/.]+\.md)\)"
    r"(?:\s*(?:（(?P<ow_fw>(?:[^（）]|（[^（）]*）)*)）"
    r"|\((?P<ow_ascii>(?:[^()]|\([^()]*\))*)\)"
    r"|—\s*(?P<ow_dash>.*?)))?"
    r"\s*(?=；\s*\[|;\s*\[|$)"
)


def _unescape_title(title: str) -> str:
    return re.sub(r"\\(.)", r"\1", title)


def frontmatter_close(lines: List[str]) -> Optional[int]:
    """Index of the line closing a frontmatter block that starts at line 0, or None."""
    if not lines or lines[0].strip() != "---":
        return None
    return next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)


def body_after_frontmatter(text: str) -> str:
    """The text after a leading frontmatter block (the whole text when there is none)."""
    lines = text.split("\n")
    close = frontmatter_close(lines)
    return text if close is None else "\n".join(lines[close + 1 :])

# Generated or index files: they are the map, not the territory.
NON_INDEXED_FILES = INDEX_FILES | {SUBINDEX_NAME}

HEADING_RE = re.compile(r"^#[ \t]+(\S.*)$", re.M)
FENCE_RE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.M | re.S)

# The leading link of a generated INDEX.md entry. Looser than LINK_RE on the
# filename (dots and spaces allowed, `)` not) and anchored to the line start,
# so text in the hint that happens to look like `(x.md)` is never read as a
# link. Titles are rendered with `[`/`]` backslash-escaped.
SUBINDEX_ENTRY_RE = re.compile(r"^- \[(?:[^\]\\]|\\.)*\]\(([^)]+\.md)\)", re.M)

# A --subindex directory must survive LINK_RE when MEMORY.md points at its
# INDEX.md, so the same character set applies.
SUBINDEX_DIR_RE = re.compile(r"^[\w\-/]+$")

# Size limits. MEMORY.md is loaded into every session, so its size is paid on
# every turn; a single memory file past ~100 lines is usually a progress log
# that should be condensed to decisions. Exceeding a limit is a warning, never
# a finding: the files most likely to be over are the active ones, and failing
# the daily validate for weeks until they close would teach everyone to ignore
# it. 0 disables a limit.
DEFAULT_INDEX_MAX_LINES = 120
DEFAULT_INDEX_MAX_BYTES = 24576
DEFAULT_FILE_MAX_LINES = 100
# Bytes are the better per-file measure: a hard-wrapped small file trips the
# line limit while a file of very long lines never does.
DEFAULT_FILE_MAX_BYTES = 20480
ENV_INDEX_MAX_LINES = "MEMORY_LEDGER_INDEX_MAX_LINES"
ENV_INDEX_MAX_BYTES = "MEMORY_LEDGER_INDEX_MAX_BYTES"
ENV_FILE_MAX_LINES = "MEMORY_LEDGER_FILE_MAX_LINES"
ENV_FILE_MAX_BYTES = "MEMORY_LEDGER_FILE_MAX_BYTES"

# An unindented list item, which the parser would silently drop.
ZERO_INDENT_ITEM_RE = re.compile(r"^-\s+\S")

DOUBLE_ESCAPE_RE = re.compile(r'\\(["\\])')
COMMENT_RE = re.compile(r"(^|\s)#.*$")
EMPTY_FLOW_LIST_RE = re.compile(r"^\[\s*\]$")

LINK_RE = re.compile(r"\(([\w\-/]+\.md)\)")
WIKILINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")

# Anything else inside [[ ]] (e.g. JSON like [["a","b"]]) is not a link at all.
WIKILINK_TARGET_RE = re.compile(r"^[\w\-/]+$")

HOOK_FILE_GLOB = "project_*.md"
HOOK_DIR_NAME = "memory"

LOCALES: Dict[str, Dict[str, str]] = {
    "en": {
        "title": "# Dashboard — Active / Observing / Todo",
        "banner": (
            "> Generated by `memory-ledger generate` from the "
            "`status`/`observe_until`/`checkpoints`/`chores` frontmatter of "
            "`project_*.md`. **Do not edit by hand** — change the frontmatter of "
            "the matching memory file, then regenerate."
        ),
        "generated": "> Generated: {date}",
        "sec_overdue": "## ⚠️ Observation window passed, needs review",
        "sec_checkpoints": "## 🔔 Checkpoints",
        "sec_chores": "## 🧹 Chores",
        "sec_observing": "## 🔵 Observing",
        "sec_active": "## 🟢 Active",
        "sec_todo": "## 📋 Todo",
        "empty": "(none)",
        "observe_until": " — observing until {observe_until}",
        "overdue": " (overdue {days} {unit})",
        "due_today": " (due today)",
        "cp_hint": "what to check",
        "zero_indent": (
            "zero-indent list item(s) under checkpoints/chores — indent them below "
            "their key or they are silently ignored:"
        ),
        "scalar_list": (
            "checkpoints/chores given a scalar value — it is silently ignored; put each "
            "item on its own indented `- ` line (or use `[]` for none):"
        ),
        "leftover_hint": " (leftover path still exists)",
        "relative_leftover": (
            "`leftovers` item(s) that are not absolute paths — a relative path resolves "
            "against the caller's working directory (use an absolute path or `~/...`):"
        ),
        "not_project": (
            "project_*.md file(s) without `type: project` frontmatter — invisible to "
            "the dashboard and the validator:"
        ),
        "hook_hint": (
            "After fixing the frontmatter, rerun `memory-ledger generate` "
            "to resync dashboard.md."
        ),
        "size_index": (
            "size warning: {name} is {lines} lines / {size} bytes (limit {max_lines} lines / "
            "{max_bytes} bytes) — it is loaded into every session; move closed entries to "
            "archive_index.md or shorten the trigger text"
        ),
        "size_files": (
            "size warning: file(s) over {max} lines — condense them (keep decisions and "
            "current state, drop the narrative):"
        ),
        "size_files_bytes": (
            "size warning: file(s) over {max} bytes — for a project still open, move the "
            "sections of finished stages verbatim to a cold companion file (terminal status, "
            "linked only from archive_index.md) and leave a pointer; condense a closed one:"
        ),
        "subindex_title": "# Index: {dir}/",
        "subindex_banner": (
            "> Generated by `memory-ledger generate` from the files in `{dir}/`. "
            "**Do not edit by hand** — set `open_when` (or `description`) in a file's "
            "frontmatter, then regenerate."
        ),
        "subindex_stale": (
            "generated INDEX.md out of date — rerun `memory-ledger generate` so new or "
            "changed files are listed:"
        ),
        "idx_group_sep": ": ",
        "idx_item_sep": "; ",
        "idx_paren_open": " (",
        "idx_paren_close": ")",
        "idx_stale": (
            "MEMORY.md out of date (MEMORY.header.md present) — rerun `memory-ledger generate`; "
            "a hand-added line survives only if the file also has `section`/`open_when`"
        ),
        "idx_unknown_section": (
            "`section` not listed in MEMORY.header.md `sections:` — the file would be dropped "
            "from the generated MEMORY.md:"
        ),
        "idx_missing_open_when": (
            "file(s) with `section` but no `open_when` (and no `group`) — the index line falls "
            "back to `description`, which is usually progress, not a trigger:"
        ),
    },
    "zh-TW": {
        "title": "# Dashboard — 進行中／觀察中／待辦",
        "banner": (
            "> 本檔由 `memory-ledger generate` 從 `project_*.md` 的 "
            "`status`/`observe_until`/`checkpoints`/`chores` frontmatter 產生。"
            "**請勿手動編輯**——要改狀態就改對應 memory 檔的 frontmatter，"
            "再重新執行 `memory-ledger generate`。"
        ),
        "generated": "> 產生時間：{date}",
        "sec_overdue": "## ⚠️ 觀察期已過，待回查",
        "sec_checkpoints": "## 🔔 查核點",
        "sec_chores": "## 🧹 待收尾",
        "sec_observing": "## 🔵 觀察中",
        "sec_active": "## 🟢 進行中",
        "sec_todo": "## 📋 待辦",
        "empty": "（無）",
        "observe_until": " — 觀察期至 {observe_until}",
        "overdue": "（已過期 {days} 天）",
        "due_today": "（今日到期）",
        "cp_hint": "要查什麼",
        "zero_indent": (
            "checkpoints/chores 底下有零縮排的清單項目——請縮排到該欄位之下，否則會被靜默忽略："
        ),
        "scalar_list": (
            "checkpoints/chores 被給了純量值——會被靜默忽略；請改成每項各自一行縮排的 `- `"
            "（沒有項目就寫 `[]`）："
        ),
        "leftover_hint": "（遺留路徑仍存在）",
        "relative_leftover": (
            "`leftovers` 有非絕對路徑的項目——相對路徑會依呼叫者的工作目錄解析"
            "（請改用絕對路徑或 `~/...`）："
        ),
        "not_project": (
            "project_*.md 檔缺少 `type: project` frontmatter——dashboard 與驗證器都看不到它："
        ),
        "hook_hint": (
            "修正 frontmatter 後，重跑 `memory-ledger generate` 讓 dashboard.md 同步。"
        ),
        "size_index": (
            "尺寸警告：{name} 有 {lines} 行／{size} bytes（上限 {max_lines} 行／{max_bytes} bytes）"
            "——它每個 session 都會載入；把已結案條目搬到 archive_index.md，或精簡觸發語"
        ),
        "size_files": "尺寸警告：下列檔案超過 {max} 行——請濃縮（留決策與現況，刪過程敘事）：",
        "size_files_bytes": (
            "尺寸警告：下列檔案超過 {max} bytes——未結案的專案，把已結束階段的節原文搬到冷檔"
            "（終止狀態、只從 archive_index.md 連）並在主檔留指路；已結案的就濃縮："
        ),
        "subindex_title": "# 索引：{dir}/",
        "subindex_banner": (
            "> 本檔由 `memory-ledger generate` 從 `{dir}/` 底下的檔案產生。"
            "**請勿手動編輯**——要改條目就改該檔 frontmatter 的 `open_when`（或 `description`），"
            "再重新執行 `memory-ledger generate`。"
        ),
        "subindex_stale": "產生的 INDEX.md 已過時——重跑 `memory-ledger generate` 讓新增或修改的檔案列進去：",
        "idx_group_sep": "：",
        "idx_item_sep": "；",
        "idx_paren_open": "（",
        "idx_paren_close": "）",
        "idx_stale": (
            "MEMORY.md 已過時（存在 MEMORY.header.md）——重跑 `memory-ledger generate`；"
            "手加的索引行只有在該檔也有 `section`／`open_when` 時才會留下"
        ),
        "idx_unknown_section": "`section` 不在 MEMORY.header.md 的 `sections:` 清單裡——該檔會從產生的 MEMORY.md 消失：",
        "idx_missing_open_when": (
            "有 `section` 但沒有 `open_when`（也沒有 `group`）的檔案——索引行會退回 `description`，"
            "那通常是進度不是觸發語："
        ),
    },
}


@dataclass
class IndexEntry:
    """One file's line in the generated MEMORY.md."""

    section: str
    label: str
    title: str
    rel: str
    open_when: str
    group: str


def index_label(memory_dir: str, path: str, fm: Dict[str, object]) -> str:
    """Label for an index line.

    A file under a subindexed directory (one holding a generated INDEX.md) is
    labelled by that directory's name without a `_kb` suffix, so every entry
    of `incident_kb/` reads `[incident]`; any other file is labelled by its
    frontmatter `type`.
    """
    rel = os.path.relpath(path, memory_dir)
    top = rel.split(os.sep)[0] if os.sep in rel else ""
    if top and top in existing_subindexes(memory_dir):
        return top[: -len("_kb")] if top.endswith("_kb") else top
    kind = str(fm.get("type", ""))
    return LABEL_BY_TYPE.get(kind, kind or "note")


def header_frontmatter(memory_dir: str) -> Optional[Dict[str, object]]:
    """Frontmatter of MEMORY.header.md, or None when there is no header file."""
    path = os.path.join(memory_dir, HEADER_NAME)
    if not os.path.isfile(path):
        return None
    return parse_frontmatter(path, HEADER_LIST_KEYS) or {}


def header_sections(memory_dir: str) -> Optional[List[str]]:
    """The ordered, de-duplicated `sections:` of the header, or None without a header."""
    fm = header_frontmatter(memory_dir)
    if fm is None:
        return None
    seen: List[str] = []
    for section in fm.get("sections", []):  # type: ignore[union-attr]
        if section not in seen:
            seen.append(section)
    return seen


def header_pinned(memory_dir: str) -> Tuple[Dict[str, List[str]], List[str]]:
    """Verbatim lines the header pins into sections, plus the items it could not parse."""
    pinned: Dict[str, List[str]] = {}
    bad: List[str] = []
    fm = header_frontmatter(memory_dir) or {}
    for raw in fm.get("pinned", []):  # type: ignore[union-attr]
        match = PINNED_RE.match(raw)
        if match:
            pinned.setdefault(match.group("section").strip(), []).append(match.group("line"))
        else:
            bad.append(raw)
    return pinned, bad


def yaml_scalar(value: str) -> str:
    """Render a frontmatter value so the flat parser reads it back unchanged."""
    if not value or YAML_UNSAFE_RE.search(value):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return value


def header_body(memory_dir: str) -> str:
    """The preamble text of MEMORY.header.md (everything after its frontmatter)."""
    return body_after_frontmatter(read_text(os.path.join(memory_dir, HEADER_NAME))).lstrip("\n")


def header_scalar_list_keys(memory_dir: str) -> List[str]:
    """Header list keys written as scalars (`pinned: x`), which the parser would drop."""
    path = os.path.join(memory_dir, HEADER_NAME)
    if not os.path.isfile(path):
        return []
    lines = read_text(path).split("\n")
    close = frontmatter_close(lines) or len(lines)
    bad = []
    for line in lines[1:close]:
        match = KV_RE.match(line)
        if match and match.group(1) in HEADER_LIST_KEYS and list_header_kind(match.group(2).strip()) is None:
            bad.append(match.group(1))
    return bad


def archived_files(memory_dir: str) -> set:
    """Files linked from archive_index.md (closed work: never rendered into MEMORY.md)."""
    path = os.path.join(memory_dir, "archive_index.md")
    return set(LINK_RE.findall(read_text(path))) if os.path.isfile(path) else set()


def collect_index_entries(memory_dir: str) -> Tuple[List[IndexEntry], List[str]]:
    """Every live file carrying `section`, plus the files missing a trigger.

    Returns:
        (entries, missing_open_when): entries for files that have `section`,
        are not terminal and are not archived; and the relative paths of
        entries that have neither `open_when` nor `group` (rendered with
        `description` as a fallback, and reported as a warning).
    """
    archived = archived_files(memory_dir)
    entries: List[IndexEntry] = []
    missing: List[str] = []
    for path in sorted(glob_in(memory_dir, "**", "*.md")):
        base = os.path.basename(path)
        if base in INDEX_FILES or (base == SUBINDEX_NAME and is_generated_subindex(path)):
            continue
        fm = parse_frontmatter(path) or {}
        section = fm.get("section")
        if not section:
            continue
        rel = os.path.relpath(path, memory_dir)
        if rel in archived or fm.get("status") in TERMINAL_STATUSES:
            continue
        open_when = str(fm.get("open_when") or "")
        group = str(fm.get("group") or "")
        if not open_when and not group:
            missing.append(rel)
            open_when = str(fm.get("description") or "")
        title = str(fm.get("title") or fm.get("name") or first_heading(read_text(path)) or base[:-3])
        entries.append(
            IndexEntry(str(section), index_label(memory_dir, path, fm), title, rel, open_when, group)
        )
    return entries, missing


def _label_rank(label: str) -> Tuple[int, str]:
    return (LABEL_ORDER.index(label) if label in LABEL_ORDER else len(LABEL_ORDER), label)


def _escape_title(title: str) -> str:
    return title.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _member(entry: IndexEntry, strings: Dict[str, str], with_label: bool) -> str:
    text = f"[{_escape_title(entry.title)}]({entry.rel})"
    if entry.open_when:
        text += f"{strings['idx_paren_open']}{entry.open_when}{strings['idx_paren_close']}"
    return f"[{entry.label}] {text}" if with_label else text


def index_lines(entries: List[IndexEntry], strings: Dict[str, str]) -> List[str]:
    """Render one section's entries: singles, then groups, label order then filename."""
    singles = sorted((e for e in entries if not e.group), key=lambda e: (_label_rank(e.label), e.rel))
    lines = []
    for entry in singles:
        line = f"- [{entry.label}] [{_escape_title(entry.title)}]({entry.rel})"
        if entry.open_when:
            line += f" — {entry.open_when}"
        lines.append(line)
    groups: Dict[str, List[IndexEntry]] = {}
    for entry in entries:
        if entry.group:
            groups.setdefault(entry.group, []).append(entry)
    for group in sorted(groups, key=lambda g: (_label_rank(min(groups[g], key=lambda e: _label_rank(e.label)).label), g)):
        members = sorted(groups[group], key=lambda e: (_label_rank(e.label), e.rel))
        labels = {m.label for m in members}
        sep = strings["idx_item_sep"]
        if len(labels) == 1:
            body = sep.join(_member(m, strings, with_label=False) for m in members)
            lines.append(f"- [{members[0].label}] {group}{strings['idx_group_sep']}{body}")
        else:
            body = sep.join(_member(m, strings, with_label=True) for m in members)
            lines.append(f"- {group}{strings['idx_group_sep']}{body}")
    return lines


def render_memory_index(memory_dir: str, strings: Dict[str, str]) -> Tuple[str, List[str], List[str]]:
    """Render MEMORY.md from the header and the live files.

    Returns:
        (text, unknown_sections, missing_open_when): the index text, the
        `rel (section)` strings of files whose section is not in the header
        (they are left out), and files rendered with the description fallback.
    """
    sections = header_sections(memory_dir) or []
    pinned, bad_pins = header_pinned(memory_dir)
    entries, missing = collect_index_entries(memory_dir)
    unknown = sorted(f"{e.rel} ({e.section})" for e in entries if e.section not in sections)
    unknown += [f"{HEADER_NAME} pinned item is not `<section> | - line`: {raw}" for raw in bad_pins]
    unknown += [
        f"{HEADER_NAME} `{key}:` is a scalar, not a list — it is ignored"
        for key in header_scalar_list_keys(memory_dir)
    ]
    unknown += [
        f"{HEADER_NAME} pinned section not in sections: {s}" for s in pinned if s not in sections
    ]
    out = [header_body(memory_dir).rstrip("\n")]
    for section in sections:
        own = [e for e in entries if e.section == section]
        extra = pinned.get(section, [])
        if not own and not extra:
            continue
        out.append("")
        out.append(f"## {section}")
        out.append("")
        out.extend(index_lines(own, strings))
        out.extend(extra)
    return "\n".join(out) + "\n", unknown, missing


def index_entry_lines(text: str) -> List[str]:
    """The entry lines of an index (for the stale comparison and migration diff)."""
    return [line.rstrip() for line in text.splitlines() if line.startswith("- ")]


def first_heading(text: str) -> Optional[str]:
    """Return the first `# ` heading of a markdown body (frontmatter and fences skipped)."""
    match = HEADING_RE.search(FENCE_RE.sub("", body_after_frontmatter(text)))
    return match.group(1).strip() if match else None


def subindex_rel_dir(memory_dir: str, raw: str) -> str:
    """Normalise a --subindex argument to a relative directory inside memory_dir.

    Raises LedgerError for anything that would land outside the memory
    directory or on its root: an INDEX.md at the root would list every memory
    file and make the coverage check meaningless.
    """
    rel = os.path.normpath(raw)
    if os.path.isabs(raw) or rel == "." or rel == ".." or rel.startswith(".." + os.sep):
        raise LedgerError(f"--subindex must name a subdirectory of the memory dir, got {raw!r}")
    if not SUBINDEX_DIR_RE.match(rel):
        raise LedgerError(
            f"--subindex directory name may only use letters, digits, `_`, `-` and `/` "
            f"(so MEMORY.md can link to its INDEX.md), got {raw!r}"
        )
    full = os.path.join(memory_dir, rel)
    if not os.path.isdir(full):
        raise LedgerError(f"--subindex directory does not exist: {rel}")
    root = os.path.realpath(memory_dir)
    if not os.path.realpath(full).startswith(root + os.sep):
        raise LedgerError(f"--subindex directory resolves outside the memory dir: {rel}")
    return rel


def is_generated_subindex(path: str) -> bool:
    """True for an INDEX.md that memory-ledger wrote; hand-written ones are left alone.

    The test is the exact banner line of some locale near the top of the
    file, not a substring anywhere in it, so prose that merely mentions the
    command cannot get a hand-written file overwritten.
    """
    if not os.path.isfile(path):
        return False
    rel_dir = os.path.basename(os.path.dirname(path))
    head = read_text(path).splitlines()[:4]
    banners = {
        strings["subindex_banner"].format(dir=d)
        for strings in LOCALES.values()
        for d in (rel_dir, _subindex_dir_of(path))
    }
    return any(line in banners for line in head)


def _subindex_dir_of(path: str) -> str:
    """Best-effort relative directory label as rendered in the banner (nested dirs)."""
    # The banner holds the directory relative to the memory dir; a nested
    # `a/b/INDEX.md` was rendered with "a/b", which the caller cannot know from
    # the path alone. Read it back from the title line instead.
    first = read_text(path).split("\n", 1)[0]
    for strings in LOCALES.values():
        prefix = strings["subindex_title"].split("{dir}")[0]
        suffix = strings["subindex_title"].split("{dir}")[1]
        if first.startswith(prefix) and first.endswith(suffix):
            return first[len(prefix) : len(first) - len(suffix)]
    return ""


def subindex_entries(text: str) -> List[str]:
    """The entry lines of a rendered or on-disk INDEX.md, used for the stale comparison.

    Only entries are compared so that regenerating under another locale (which
    changes just the title and banner) does not report every index as stale.
    """
    return [line for line in text.splitlines() if line.startswith("- [")]


def subindex_entry(path: str) -> str:
    """One index line for a file: `- [title](file) — when to open it`.

    Title falls back from frontmatter `title`, `name`, the first heading, to
    the filename stem; the trailing text from `open_when` to `description`.
    A file with neither is still listed (by title alone) so it stays reachable.
    """
    text = read_text(path)
    fm = parse_frontmatter(path) or {}
    fname = os.path.basename(path)
    title = str(fm.get("title") or fm.get("name") or first_heading(text) or fname[:-3])
    title = title.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    hint = fm.get("open_when") or fm.get("description") or ""
    line = f"- [{title}]({fname})"
    return f"{line} — {hint}" if hint else line


def render_subindex(memory_dir: str, rel_dir: str, strings: Dict[str, str]) -> str:
    """Render INDEX.md for one subdirectory of the memory directory."""
    directory = os.path.join(memory_dir, rel_dir)
    # A file whose name holds `)` cannot be linked in markdown's plain form and
    # would be listed yet never parsed back, so it is skipped and left for the
    # orphan check to report.
    entries = [
        subindex_entry(path)
        for path in sorted(glob_in(directory, "*.md"))
        if os.path.basename(path) not in NON_INDEXED_FILES and ")" not in os.path.basename(path)
    ]
    out = [
        strings["subindex_title"].format(dir=rel_dir),
        "",
        strings["subindex_banner"].format(dir=rel_dir),
        "",
    ]
    out += entries or [strings["empty"]]
    return "\n".join(out) + "\n"


def existing_subindexes(memory_dir: str) -> List[str]:
    """Relative directories that already hold a *generated* INDEX.md.

    A root-level INDEX.md and hand-written ones (no marker) are not subindexes:
    they are neither refreshed nor treated as index sources.
    """
    found = []
    for path in glob_in(memory_dir, "**", SUBINDEX_NAME):
        rel_dir = os.path.relpath(os.path.dirname(path), memory_dir)
        if rel_dir != "." and is_generated_subindex(path):
            found.append(rel_dir)
    return sorted(found)


@dataclass(frozen=True)
class SizeLimits:
    """Size thresholds; 0 disables the corresponding check."""

    index_max_lines: int = DEFAULT_INDEX_MAX_LINES
    index_max_bytes: int = DEFAULT_INDEX_MAX_BYTES
    file_max_lines: int = DEFAULT_FILE_MAX_LINES
    file_max_bytes: int = DEFAULT_FILE_MAX_BYTES


def count_lines(text: str) -> int:
    """Count lines the way `wc -l` does, plus one for an unterminated last line."""
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)

Message = Tuple[str, str]  # (stream, text) where stream is "out" or "err"


class LedgerError(Exception):
    """Raised for usage errors such as a missing memory directory."""


def glob_in(directory: str, *tail: str) -> List[str]:
    """Glob below a directory whose name may itself contain glob characters."""
    return glob.glob(os.path.join(glob.escape(directory), *tail), recursive=True)


def read_text(path: str) -> str:
    """Read a file as UTF-8, replacing undecodable bytes; unreadable files read as empty.

    One bad file must never abort a whole check or hide findings in other files.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def list_header_kind(value: str) -> Optional[str]:
    """Classify the value part of a LIST_KEYS line.

    Returns:
        "open" for an empty value (items follow), "empty" for `[]`, and None
        for any other scalar. A trailing `# comment` is ignored.
    """
    bare = COMMENT_RE.sub("", value).strip()
    if not bare:
        return "open"
    if EMPTY_FLOW_LIST_RE.match(bare):
        return "empty"
    return None


LEFTOVER_COMMENT_RE = re.compile(r"\s+#.*$")


def strip_leftover_comment(raw: str) -> str:
    """Drop a YAML trailing comment (whitespace then `#`) from a `leftovers` item.

    The list parser unquotes before comments are known, so a quoted path followed
    by a comment still carries its quotes here; unquote again after stripping.
    """
    return unquote(LEFTOVER_COMMENT_RE.sub("", raw).strip())


def expand_leftover(raw: str) -> str:
    """Strip a trailing comment, then expand a leading `~` (uses $HOME on POSIX)."""
    return os.path.expanduser(strip_leftover_comment(raw))


def format_overdue(strings: Dict[str, str], days: int) -> str:
    """Render the overdue suffix with a correctly pluralised unit."""
    return strings["overdue"].format(days=days, unit="day" if days == 1 else "days")


def unquote(value: str) -> str:
    """Strip one matching pair of surrounding YAML quotes.

    Double-quoted values unescape `\\"` and `\\\\` (other escapes stay literal);
    single-quoted values unescape `''`. Unbalanced quotes, or a closing quote
    that is itself escaped, leave the value untouched.
    """
    if len(value) < 2 or value[0] != value[-1] or value[0] not in "\"'":
        return value
    inner = value[1:-1]
    if value[0] == "'":
        return inner.replace("''", "'")
    trailing = len(inner) - len(inner.rstrip("\\"))
    if trailing % 2:  # the closing quote was escaped, so the string is unterminated
        return value
    return DOUBLE_ESCAPE_RE.sub(r"\1", inner)


def parse_frontmatter(path: str, list_keys: Optional[set] = None) -> Optional[Dict[str, object]]:
    """Parse the leading `---` block of a markdown file.

    Args:
        path: File to read.
        list_keys: Keys read as lists; defaults to LIST_KEYS (project files).

    Returns:
        Flat dict of keys to strings; list keys are always lists (a scalar
        value on such a key is ignored). None when there is no frontmatter.
    """
    list_keys = LIST_KEYS if list_keys is None else list_keys
    lines = read_text(path).split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    fm: Dict[str, object] = {}
    list_key: Optional[str] = None
    for line in lines[1:]:
        if line.strip() == "---":
            break

        # List items bind to the most recent list-key header. Checked before
        # KV_RE because "- date: x" would otherwise match neither and be lost.
        item = LIST_ITEM_RE.match(line)
        if list_key and item and item.group(1).strip():
            text = unquote(item.group(1).strip())
            if text:
                fm[list_key].append(text)  # type: ignore[union-attr]
            continue

        match = KV_RE.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if key in list_keys:
            kind = list_header_kind(value)
            if kind is not None:
                fm.setdefault(key, [])
                list_key = key if kind == "open" else None
            else:
                list_key = None  # a scalar on a list key is not a list: ignore it
            continue
        # Any other key ends the list block, so a stray item cannot attach to a
        # header several fields above it.
        list_key = None
        # Decide presence on the raw text so `status: ""` is kept (and flagged as
        # invalid) instead of silently dropping the key.
        if value:
            fm[key] = unquote(value)
    return fm


class Validator:
    """Static checks over one memory directory."""

    def __init__(
        self,
        memory_dir: str,
        strings: Dict[str, str],
        limits: Optional[SizeLimits] = None,
    ) -> None:
        """Bind the validator to a directory, a locale table and size limits."""
        self.memory_dir = memory_dir
        self.strings = strings
        self.limits = limits or SizeLimits()
        self.index_path = os.path.join(memory_dir, "MEMORY.md")
        self.archive_index_path = os.path.join(memory_dir, "archive_index.md")
        self.internal_errors: List[str] = []

    def _glob(self, *tail: str) -> List[str]:
        return glob_in(self.memory_dir, *tail)

    def _is_exempt(self, path: str) -> bool:
        """Files that are the map, not the territory: the root indexes, the
        dashboard, and INDEX.md files that memory-ledger generated. A
        hand-written INDEX.md is an ordinary memory file and is checked like one."""
        base = os.path.basename(path)
        if base in INDEX_FILES:
            return True
        return base == SUBINDEX_NAME and is_generated_subindex(path)

    def _guard(self, label: str, func: Callable[..., object], *args: object) -> object:
        """Run one check; record an internal error and return None instead of raising."""
        try:
            return func(*args)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self.internal_errors.append(f"internal error in {label}: {type(exc).__name__}: {exc}")
            return None

    def internal_messages(self) -> List[Message]:
        """Internal errors recorded by _guard, as stderr messages."""
        return [("err", text) for text in self.internal_errors]

    def _project_paths(self) -> List[str]:
        return self._glob("project_*.md")

    def _project_frontmatters(
        self, paths: Optional[Sequence[str]]
    ) -> List[Tuple[str, Dict[str, object]]]:
        """Return (path, frontmatter) for every existing `type: project` file."""
        if paths is None:
            paths = self._project_paths()
        found = []
        for path in sorted(paths):
            if not os.path.isfile(path):
                continue
            fm = parse_frontmatter(path)
            if not fm or fm.get("type") != "project":
                continue
            found.append((path, fm))
        return found

    def find_invalid_statuses(
        self, paths: Optional[Sequence[str]] = None
    ) -> List[Tuple[str, str]]:
        """Collect project files whose `status` is outside VALID_STATUSES.

        Runs independently of the dashboard's observe_until branching, because
        a file with an unknown status but a live observe_until still renders
        and its typo would otherwise never surface.

        Args:
            paths: Files to check. Defaults to every project_*.md.

        Returns:
            (filename, status) pairs, sorted by filename.
        """
        invalid = []
        for path, fm in self._project_frontmatters(paths):
            status = fm.get("status")
            if status is not None and status not in VALID_STATUSES:
                invalid.append((os.path.basename(path), str(status)))
        return invalid

    def find_malformed_checkpoints(
        self, paths: Optional[Sequence[str]] = None
    ) -> List[Tuple[str, str]]:
        """Collect `checkpoints` items that do not parse as "<ISO date> | <text>".

        A checkpoint whose date is malformed never comes due, so it is a
        validation error rather than something rendered best-effort.

        Args:
            paths: Files to check. Defaults to every project_*.md.

        Returns:
            (filename, raw item) pairs, sorted by filename.
        """
        malformed = []
        for path, fm in self._project_frontmatters(paths):
            for raw in fm.get("checkpoints", []):  # type: ignore[union-attr]
                match = CHECKPOINT_RE.match(raw)
                if not match:
                    malformed.append((os.path.basename(path), raw))
                    continue
                try:
                    date.fromisoformat(match.group(1))
                except ValueError:
                    malformed.append((os.path.basename(path), raw))
        return malformed

    def _scan_list_problems(
        self, paths: Optional[Sequence[str]]
    ) -> Tuple[List[Tuple[str, int, str]], List[Tuple[str, int, str]]]:
        """Scan project frontmatter for list keys that the parser would drop.

        Returns:
            (zero_indent, scalar): unindented `- item` lines under an open
            `checkpoints:`/`chores:`/`leftovers:` key, and such lines that
            carry a scalar value instead of a list. Triples are (filename,
            1-based line number, stripped line).
        """
        zero_indent: List[Tuple[str, int, str]] = []
        scalar: List[Tuple[str, int, str]] = []
        for path, _ in self._project_frontmatters(paths):
            fname = os.path.basename(path)
            lines = read_text(path).split("\n")
            list_key: Optional[str] = None
            for number, line in enumerate(lines[1:], start=2):
                if line.strip() == "---":
                    break
                if ZERO_INDENT_ITEM_RE.match(line) and list_key:
                    zero_indent.append((fname, number, line.strip()))
                    continue
                match = KV_RE.match(line)
                if match and not LIST_ITEM_RE.match(line):
                    key, value = match.group(1), match.group(2).strip()
                    kind = list_header_kind(value) if key in LIST_KEYS else "n/a"
                    list_key = key if kind == "open" else None
                    if kind is None:
                        scalar.append((fname, number, line.strip()))
        return zero_indent, scalar

    def find_zero_indent_items(
        self, paths: Optional[Sequence[str]] = None
    ) -> List[Tuple[str, int, str]]:
        """Collect unindented `- item` lines under a list key (checkpoints/chores/leftovers).

        The parser only binds indented items to a list key, so an unindented
        item is valid YAML but would be silently dropped from the dashboard.

        Args:
            paths: Files to check. Defaults to every project_*.md.

        Returns:
            (filename, 1-based line number, stripped line) triples.
        """
        return self._scan_list_problems(paths)[0]

    def find_scalar_list_values(
        self, paths: Optional[Sequence[str]] = None
    ) -> List[Tuple[str, int, str]]:
        """Collect list-key lines (checkpoints/chores/leftovers) holding a scalar.

        Such a value is ignored by the parser, so the entry would never come
        due. `[]` and `key:  # comment` are valid empty lists and not reported.

        Args:
            paths: Files to check. Defaults to every project_*.md.

        Returns:
            (filename, 1-based line number, stripped line) triples.
        """
        return self._scan_list_problems(paths)[1]

    def find_relative_leftovers(
        self, paths: Optional[Sequence[str]] = None
    ) -> List[Tuple[str, str]]:
        """Collect `leftovers` items that are not absolute after `~` expansion.

        A relative path would be checked against whatever directory the caller
        happens to run in, so the dashboard line would flicker.

        Args:
            paths: Files to check. Defaults to every project_*.md.

        Returns:
            (filename, raw item) pairs, sorted by filename.
        """
        relative = []
        for path, fm in self._project_frontmatters(paths):
            for raw in fm.get("leftovers", []):  # type: ignore[union-attr]
                if not os.path.isabs(expand_leftover(raw)):
                    relative.append((os.path.basename(path), raw))
        return relative

    def find_untyped_project_files(self) -> List[str]:
        """Collect top-level project_*.md files that lack `type: project`.

        Both the dashboard and every check skip such files, so a missing or
        mistyped `type` makes a project invisible. Whole-directory property:
        only used by the unscoped run.

        Returns:
            Sorted filenames.
        """
        untyped = []
        for path in self._project_paths():
            if not os.path.isfile(path):
                continue
            fm = parse_frontmatter(path)
            if not fm or fm.get("type") != "project":
                untyped.append(os.path.basename(path))
        return sorted(untyped)

    def _index_links(self, include_archive: bool) -> set:
        """Every file linked from the live indexes, relative to the memory dir.

        Live means MEMORY.md plus every generated INDEX.md that an index links
        to — an INDEX.md nobody points at makes its directory unreachable, so
        it must not count. Entries inside an INDEX.md are relative to its own
        directory. archive_index.md is included only when asked: it keeps
        closed files reachable but never loaded, and an INDEX.md linked only
        from there (a closed directory) likewise keeps its files reachable
        without making them "live" for the size sweep.
        """
        linked = set()
        if os.path.isfile(self.index_path):
            linked |= set(LINK_RE.findall(read_text(self.index_path)))
        if include_archive and os.path.isfile(self.archive_index_path):
            linked |= set(LINK_RE.findall(read_text(self.archive_index_path)))
        for rel_dir in existing_subindexes(self.memory_dir):
            rel_index = os.path.join(rel_dir, SUBINDEX_NAME)
            if rel_index not in linked:
                continue
            text = read_text(os.path.join(self.memory_dir, rel_index))
            for link in SUBINDEX_ENTRY_RE.findall(text):
                linked.add(os.path.normpath(os.path.join(rel_dir, link)))
        return linked

    def find_stale_subindexes(self) -> List[str]:
        """Generated INDEX.md files whose entries no longer match their directory."""
        stale = []
        for rel_dir in existing_subindexes(self.memory_dir):
            path = os.path.join(self.memory_dir, rel_dir, SUBINDEX_NAME)
            fresh = render_subindex(self.memory_dir, rel_dir, self.strings)
            if subindex_entries(read_text(path)) != subindex_entries(fresh):
                stale.append(os.path.join(rel_dir, SUBINDEX_NAME))
        return stale

    def stale_messages(self, stale: List[str]) -> List[Message]:
        """Render the stale-subindex warning (advisory, like the size warnings)."""
        if not stale:
            return []
        return [("err", self.strings["subindex_stale"])] + [("err", f"  {rel}") for rel in stale]

    def check_index_coverage(self) -> Tuple[List[str], List[str]]:
        """Cross-check MEMORY.md + archive_index.md against files on disk.

        This is a whole-index property, so it takes no path filter: a scoped
        run would report every unlisted file as missing.

        Returns:
            (unindexed, dangling): memory files no index link reaches, and
            index links pointing at a path that does not exist.
        """
        if not os.path.isfile(self.index_path):
            return [], []

        linked = self._index_links(include_archive=True)

        on_disk = set()
        for path in self._glob("**", "*.md"):
            if self._is_exempt(path):
                continue
            on_disk.add(os.path.relpath(path, self.memory_dir))

        unindexed = sorted(on_disk - linked)
        dangling = sorted(
            rel for rel in linked if not os.path.isfile(os.path.join(self.memory_dir, rel))
        )
        return unindexed, dangling

    def find_oversized(
        self,
    ) -> Tuple[Optional[Tuple[int, int]], List[Tuple[str, int]], List[Tuple[str, int]]]:
        """Measure MEMORY.md and every memory file against the size limits.

        Whole-directory property (the index is one file; the per-file limit
        is only meaningful as a sweep), so only the unscoped run uses it.

        Returns:
            (index, files, heavy): index is (lines, bytes) of MEMORY.md when
            either exceeds its limit, else None; files is a sorted list of
            (relative path, lines) for memory files over the per-file line
            limit; heavy is the same for (relative path, bytes) over the
            per-file byte limit. A file may appear in both lists.
            Only files still linked from MEMORY.md are measured: a closed
            project reachable only through archive_index.md is never loaded
            unless someone opens it on purpose, so its length costs nothing.
            Generated and index files are never measured either.
        """
        index = None
        lim = self.limits
        if os.path.isfile(self.index_path) and (lim.index_max_lines or lim.index_max_bytes):
            lines = count_lines(read_text(self.index_path))
            size = os.path.getsize(self.index_path)
            if (lim.index_max_lines and lines > lim.index_max_lines) or (
                lim.index_max_bytes and size > lim.index_max_bytes
            ):
                index = (lines, size)

        files: List[Tuple[str, int]] = []
        heavy: List[Tuple[str, int]] = []
        if (lim.file_max_lines or lim.file_max_bytes) and os.path.isfile(self.index_path):
            for rel in sorted(self._index_links(include_archive=False)):
                path = os.path.join(self.memory_dir, rel)
                if not os.path.isfile(path):
                    continue  # dangling: reported by the index check
                if self._is_exempt(path):
                    continue
                if lim.file_max_lines:
                    lines = count_lines(read_text(path))
                    if lines > lim.file_max_lines:
                        files.append((rel, lines))
                if lim.file_max_bytes:
                    size = os.path.getsize(path)
                    if size > lim.file_max_bytes:
                        heavy.append((rel, size))
        return index, files, heavy

    def _wikilink_targets(self) -> set:
        """Every name a `[[link]]` may resolve to, with `-` normalised to `_`.

        Both the filename stem and the frontmatter `name:` field are valid.
        """
        targets = set()
        for path in self._glob("**", "*.md"):
            base = os.path.basename(path)
            if base in INDEX_FILES:
                continue
            targets.add(base[:-3].replace("-", "_"))
            fm = parse_frontmatter(path) or {}
            name = fm.get("name")
            if name:
                targets.add(str(name).replace("-", "_"))
        return targets

    def find_dangling_wikilinks(
        self, paths: Optional[Sequence[str]] = None
    ) -> List[Tuple[str, str]]:
        """Collect `[[links]]` that resolve to no memory file.

        The target set is always built from every file, but only `paths` are
        scanned for links, which makes this check usable in a write-time hook.

        Args:
            paths: Files whose links to check. Defaults to every .md file.

        Returns:
            Sorted unique (relative filename, link text) pairs.
        """
        if paths is None:
            paths = self._glob("**", "*.md")

        # Read the scanned files first: the (whole-directory) target set is only
        # built when some scanned file actually contains a `[[`.
        scanned = []
        for path in sorted(paths):
            if not os.path.isfile(path) or self._is_exempt(path):
                continue
            text = read_text(path)
            if "[[" in text:
                scanned.append((path, text))
        if not scanned:
            return []
        targets = self._wikilink_targets()

        dangling = []
        for path, text in scanned:
            for link in WIKILINK_RE.findall(text):
                if not WIKILINK_TARGET_RE.match(link):
                    continue
                key = link.split("/")[-1].replace("-", "_")
                if key not in targets:
                    dangling.append((os.path.relpath(path, self.memory_dir), link))
        return sorted(set(dangling))

    # --- reporting -------------------------------------------------------

    def status_messages(self, invalid: List[Tuple[str, str]]) -> List[Message]:
        """Format invalid status findings."""
        allowed = ", ".join(sorted(VALID_STATUSES))
        msgs: List[Message] = [("err", f"invalid status value(s) found — allowed: {allowed}")]
        msgs += [("err", f"  {fname}: status: {status}") for fname, status in invalid]
        return msgs

    def checkpoint_messages(self, malformed: List[Tuple[str, str]]) -> List[Message]:
        """Format malformed checkpoint findings."""
        hint = self.strings["cp_hint"]
        msgs: List[Message] = [
            ("err", f'malformed checkpoint(s) — each item must be "YYYY-MM-DD | {hint}":')
        ]
        msgs += [("err", f"  {fname}: - {raw}") for fname, raw in malformed]
        return msgs

    def zero_indent_messages(self, items: List[Tuple[str, int, str]]) -> List[Message]:
        """Format zero-indent list item findings."""
        msgs: List[Message] = [("err", self.strings["zero_indent"])]
        msgs += [("err", f"  {fname}:{number}: {raw}") for fname, number, raw in items]
        return msgs

    def scalar_list_messages(self, items: List[Tuple[str, int, str]]) -> List[Message]:
        """Format scalar-on-list-key findings."""
        msgs: List[Message] = [("err", self.strings["scalar_list"])]
        msgs += [("err", f"  {fname}:{number}: {raw}") for fname, number, raw in items]
        return msgs

    def relative_leftover_messages(self, items: List[Tuple[str, str]]) -> List[Message]:
        """Format relative `leftovers` path findings."""
        msgs: List[Message] = [("err", self.strings["relative_leftover"])]
        msgs += [("err", f"  {fname}: - {raw}") for fname, raw in items]
        return msgs

    def untyped_messages(self, names: List[str]) -> List[Message]:
        """Format findings for project_*.md files without `type: project`."""
        msgs: List[Message] = [("err", self.strings["not_project"])]
        msgs += [("err", f"  {name}") for name in names]
        return msgs

    def wikilink_messages(self, dangling: List[Tuple[str, str]]) -> List[Message]:
        """Format dangling wikilink findings."""
        msgs: List[Message] = [
            (
                "err",
                "[[wikilink]](s) pointing at no memory file — check for a renamed, "
                "deleted or misspelled target:",
            )
        ]
        msgs += [("err", f"  {rel}: [[{link}]]") for rel, link in dangling]
        return msgs

    def index_messages(self, unindexed: List[str], dangling: List[str]) -> List[Message]:
        """Format index coverage findings."""
        msgs: List[Message] = []
        if unindexed:
            msgs.append(
                (
                    "err",
                    "memory file(s) not reachable from MEMORY.md, archive_index.md or a "
                    "generated INDEX.md — active projects need an index line, closed ones "
                    "need an archive_index.md link, files in a subindexed directory need "
                    "`memory-ledger generate`, or they become undiscoverable:",
                )
            )
            msgs += [("err", f"  {rel}") for rel in unindexed]
        if dangling:
            msgs.append(("err", "index link(s) pointing at a missing file:"))
            msgs += [("err", f"  {rel}") for rel in dangling]
        return msgs

    def size_messages(
        self,
        index: Optional[Tuple[int, int]],
        files: List[Tuple[str, int]],
        heavy: Optional[List[Tuple[str, int]]] = None,
    ) -> List[Message]:
        """Render size warnings. They go to stderr but never change the exit code.

        Args:
            index: (lines, bytes) of MEMORY.md when it is over a limit, else None.
            files: (relative path, lines) for files over the per-file line limit.
            heavy: (relative path, bytes) for files over the per-file byte limit.

        Returns:
            The warning messages, all on the "err" stream.
        """
        msgs: List[Message] = []
        if index:
            msgs.append(
                (
                    "err",
                    self.strings["size_index"].format(
                        name="MEMORY.md",
                        lines=index[0],
                        size=index[1],
                        max_lines=self.limits.index_max_lines,
                        max_bytes=self.limits.index_max_bytes,
                    ),
                )
            )
        if files:
            msgs.append(("err", self.strings["size_files"].format(max=self.limits.file_max_lines)))
            msgs += [("err", f"  {rel} ({lines} lines)") for rel, lines in files]
        if heavy:
            msgs.append(
                ("err", self.strings["size_files_bytes"].format(max=self.limits.file_max_bytes))
            )
            msgs += [("err", f"  {rel} ({size} bytes)") for rel, size in heavy]
        return msgs

    def size_warnings(self) -> List[Message]:
        """Size warnings for the whole directory (empty when within limits)."""
        measured = self._guard("size check", self.find_oversized)
        if measured is None:
            return []
        index, files, heavy = measured  # type: ignore[misc]
        return self.size_messages(index, files, heavy)

    def find_index_problems(self) -> Tuple[List[str], List[str], bool]:
        """Checks for a generated MEMORY.md; all empty when there is no header file.

        Returns:
            (unknown_sections, missing_open_when, stale): files whose `section`
            is not in the header (a finding: they would silently vanish), files
            rendered with the `description` fallback (a warning), and whether
            MEMORY.md's entry lines differ from a fresh render (a warning: a
            line added by hand is the normal cause).
        """
        if header_sections(self.memory_dir) is None:
            return [], [], False
        text, unknown, missing = render_memory_index(self.memory_dir, self.strings)
        # Compared as members, not as lines: group punctuation differs per
        # locale, and a validate under another locale must not report the
        # index as stale.
        stale = os.path.isfile(self.index_path) and index_members(
            read_text(self.index_path)
        ) != index_members(text)
        return unknown, missing, stale

    def index_problem_messages(
        self, unknown: List[str], missing: List[str], stale: bool
    ) -> Tuple[List[Message], List[Message]]:
        """(findings, warnings) for the generated-index checks."""
        findings: List[Message] = []
        warnings: List[Message] = []
        if unknown:
            findings.append(("err", self.strings["idx_unknown_section"]))
            findings += [("err", f"  {item}") for item in unknown]
        if missing:
            warnings.append(("err", self.strings["idx_missing_open_when"]))
            warnings += [("err", f"  {rel}") for rel in missing]
        if stale:
            warnings.append(("err", self.strings["idx_stale"]))
        return findings, warnings

    def advisory_messages(self) -> List[Message]:
        """Whole-directory warnings that never fail a run: stale INDEX.md, index hints, sizes."""
        stale = self._guard("subindex check", self.find_stale_subindexes)
        msgs = self.stale_messages(stale) if stale else []  # type: ignore[arg-type]
        problems = self._guard("index field check", self.find_index_problems)
        if problems:
            _, warnings = self.index_problem_messages(*problems)  # type: ignore[misc]
            msgs += warnings
        return msgs + self.size_warnings()

    def warnings(self) -> List[Message]:
        """Findings printed after a normal regenerate (reported, not fatal)."""
        msgs: List[Message] = []
        invalid = self._guard("status check", self.find_invalid_statuses)
        if invalid:
            msgs += self.status_messages(invalid)  # type: ignore[arg-type]
        malformed = self._guard("checkpoint check", self.find_malformed_checkpoints)
        if malformed:
            msgs += self.checkpoint_messages(malformed)  # type: ignore[arg-type]
        flat = self._guard("list indentation check", self.find_zero_indent_items)
        if flat:
            msgs += self.zero_indent_messages(flat)  # type: ignore[arg-type]
        scalars = self._guard("list value check", self.find_scalar_list_values)
        if scalars:
            msgs += self.scalar_list_messages(scalars)  # type: ignore[arg-type]
        relative = self._guard("leftovers path check", self.find_relative_leftovers)
        if relative:
            msgs += self.relative_leftover_messages(relative)  # type: ignore[arg-type]
        untyped = self._guard("project type check", self.find_untyped_project_files)
        if untyped:
            msgs += self.untyped_messages(untyped)  # type: ignore[arg-type]
        bad_links = self._guard("wikilink check", self.find_dangling_wikilinks)
        if bad_links:
            msgs += self.wikilink_messages(bad_links)  # type: ignore[arg-type]
        coverage = self._guard("index check", self.check_index_coverage)
        if coverage:
            msgs += self.index_messages(*coverage)  # type: ignore[misc]
        problems = self._guard("index field check", self.find_index_problems)
        if problems:
            msgs += self.index_problem_messages(*problems)[0]  # type: ignore[misc]
        msgs += self.advisory_messages()
        return msgs + self.internal_messages()

    def validate(self, paths: Optional[Sequence[str]] = None) -> Tuple[int, List[Message]]:
        """Run every check; one crashing check never hides the others' findings.

        Args:
            paths: Files to check. When set, the index coverage check is
                skipped because a scoped run has no opinion on the whole index.

        Returns:
            (exit code, messages): 1 if any check reported a finding, else 0.
            Internal errors are recorded in `self.internal_errors`, not in the
            exit code, so callers decide how to treat them.
        """
        failed = False
        msgs: List[Message] = []

        invalid = self._guard("status check", self.find_invalid_statuses, paths)
        if invalid:
            msgs += self.status_messages(invalid)  # type: ignore[arg-type]
            failed = True
        elif invalid is not None:
            msgs.append(("out", "all project_*.md status values valid"))

        malformed = self._guard("checkpoint check", self.find_malformed_checkpoints, paths)
        if malformed:
            msgs += self.checkpoint_messages(malformed)  # type: ignore[arg-type]
            failed = True
        elif malformed is not None:
            msgs.append(("out", "all checkpoints parse"))

        # No OK line for this check: a clean run keeps the historical output.
        flat = self._guard("list indentation check", self.find_zero_indent_items, paths)
        if flat:
            msgs += self.zero_indent_messages(flat)  # type: ignore[arg-type]
            failed = True

        scalars = self._guard("list value check", self.find_scalar_list_values, paths)
        if scalars:
            msgs += self.scalar_list_messages(scalars)  # type: ignore[arg-type]
            failed = True

        relative = self._guard("leftovers path check", self.find_relative_leftovers, paths)
        if relative:
            msgs += self.relative_leftover_messages(relative)  # type: ignore[arg-type]
            failed = True

        if paths is None:
            untyped = self._guard("project type check", self.find_untyped_project_files)
            if untyped:
                msgs += self.untyped_messages(untyped)  # type: ignore[arg-type]
                failed = True

        bad_links = self._guard("wikilink check", self.find_dangling_wikilinks, paths)
        if bad_links:
            msgs += self.wikilink_messages(bad_links)  # type: ignore[arg-type]
            failed = True
        elif bad_links is not None:
            msgs.append(("out", "all wikilinks resolve"))

        if paths is None:
            coverage = self._guard("index check", self.check_index_coverage)
            if coverage is not None:
                unindexed, dangling = coverage  # type: ignore[misc]
                if unindexed or dangling:
                    msgs += self.index_messages(unindexed, dangling)
                    failed = True
                else:
                    msgs.append(
                        (
                            "out",
                            "all memory files reachable from MEMORY.md/archive_index.md, "
                            "no dangling links",
                        )
                    )
            problems = self._guard("index field check", self.find_index_problems)
            if problems:
                findings, _ = self.index_problem_messages(*problems)  # type: ignore[misc]
                if findings:
                    msgs += findings
                    failed = True
            # Advisory: reported after the findings, never part of `failed`.
            msgs += self.advisory_messages()
        return (1 if failed else 0), msgs


@dataclass
class DashboardResult:
    """Rendered dashboard text plus per-section counts."""

    text: str
    counts: Dict[str, int] = field(default_factory=dict)


class DashboardBuilder:
    """Render dashboard.md from the project frontmatter of a memory directory."""

    def __init__(self, memory_dir: str, strings: Dict[str, str], today: date) -> None:
        """Bind the builder to a directory, a locale table and a date."""
        self.memory_dir = memory_dir
        self.strings = strings
        self.today = today

    def _line(
        self,
        fm: Dict[str, object],
        fname: str,
        observe_until: Optional[str] = None,
        overdue_days: Optional[int] = None,
    ) -> str:
        title = fm.get("name", fname)
        desc = fm.get("description", "")
        line = f"- [{title}]({fname})"
        if observe_until:
            line += self.strings["observe_until"].format(observe_until=observe_until)
            if overdue_days is not None:
                line += format_overdue(self.strings, overdue_days)
        line += f" — {desc}"
        return line

    def build(self) -> DashboardResult:
        """Collect every project and render the sections.

        Returns:
            The dashboard text and a dict of section counts.
        """
        s = self.strings
        overdue: List[Tuple[str, str]] = []
        observing: List[Tuple[str, str]] = []
        active: List[Tuple[str, str]] = []
        todo: List[Tuple[str, str]] = []
        checkpoints: List[Tuple[str, str]] = []
        chores: List[Tuple[str, str]] = []

        for path in sorted(glob_in(self.memory_dir, "project_*.md")):
            fm = parse_frontmatter(path)
            if not fm or fm.get("type") != "project":
                continue
            status = fm.get("status")
            if status is None:
                continue
            fname = os.path.basename(path)

            # Chores outlive their project on purpose: the moment a project goes
            # terminal it leaves every other section, and its leftovers are then
            # the ones most likely to be forgotten.
            for raw in fm.get("chores", []):  # type: ignore[union-attr]
                # No checkbox: dashboard.md is generated, so a tickable-looking box
                # would imply an affordance that regeneration silently discards.
                chores.append((fname, f"- {raw} — [{fname}]({fname})"))

            # Terminal states are skipped before the observe_until branch so a
            # stale deadline on a finished project cannot resurrect it.
            if status in TERMINAL_STATUSES:
                # Only a closed project's leftovers are listed, and only while
                # the path still exists; the line disappears with the path.
                # Only absolute paths are checked, so the line never depends on
                # the caller's working directory (validate reports the rest).
                for raw in fm.get("leftovers", []):  # type: ignore[union-attr]
                    expanded = expand_leftover(raw)
                    if os.path.isabs(expanded) and os.path.exists(expanded):
                        shown = strip_leftover_comment(raw)
                        chores.append(
                            (fname, f"- {shown} — [{fname}]({fname}){s['leftover_hint']}")
                        )
                continue

            for raw in fm.get("checkpoints", []):  # type: ignore[union-attr]
                match = CHECKPOINT_RE.match(raw)
                if not match:
                    continue  # reported by validate; never silently rendered wrong
                cp_date, what = match.group(1), match.group(2)
                try:
                    due = date.fromisoformat(cp_date)
                except ValueError:
                    continue
                line = f"- {cp_date} — {what} — [{fname}]({fname})"
                if due < self.today:
                    line += format_overdue(s, (self.today - due).days)
                elif due == self.today:
                    line += s["due_today"]
                checkpoints.append((cp_date, line))

            observe_until = fm.get("observe_until")

            # observe_until is checked regardless of status: a file left at
            # "active" while carrying a deadline must still warn when it lapses.
            if observe_until:
                try:
                    deadline: Optional[date] = date.fromisoformat(str(observe_until))
                except ValueError:
                    deadline = None
                if deadline and deadline < self.today:
                    days = (self.today - deadline).days
                    overdue.append(
                        (str(observe_until), self._line(fm, fname, str(observe_until), days))
                    )
                    continue
                observing.append((str(observe_until), self._line(fm, fname, str(observe_until))))
            elif status == "observing":
                observing.append(("9999-99-99", self._line(fm, fname)))
            elif status == "active":
                active.append((fname, self._line(fm, fname)))
            elif status == "todo":
                todo.append((fname, self._line(fm, fname)))

        sections = [
            ("sec_overdue", overdue),
            ("sec_checkpoints", checkpoints),
            ("sec_chores", chores),
            ("sec_observing", observing),
            ("sec_active", active),
            ("sec_todo", todo),
        ]
        for _, items in sections:
            items.sort()

        generated = s["generated"].format(date=self.today.isoformat())
        out = [s["title"] + "\n", s["banner"] + "\n", generated + "\n"]
        for index, (key, items) in enumerate(sections):
            out.append(("\n" if index == 0 else "\n\n") + s[key] + "\n")
            if items:
                out.extend(line for _, line in items)
            else:
                out.append(s["empty"])
        out.append("")

        counts = {
            "overdue": len(overdue),
            "observing": len(observing),
            "active": len(active),
            "todo": len(todo),
            "checkpoints": len(checkpoints),
            "chores": len(chores),
        }
        return DashboardResult(text="\n".join(out) + "\n", counts=counts)


AGENDA_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Base-order groups of an agenda: overdue first, then due on the date, then
# chores, then leftovers.
AGENDA_OVERDUE, AGENDA_DUE, AGENDA_CHORE, AGENDA_LEFTOVER = 0, 1, 2, 3


@dataclass
class AgendaItem:
    """One raw agenda entry; `sort_key` fixes the base order and is not exported."""

    kind: str
    file: str
    name: str
    status: str
    date: Optional[str]
    overdue_days: Optional[int]
    text: str
    sort_key: Tuple[object, ...] = ()

    def as_dict(self) -> Dict[str, object]:
        """Return the exported fields in their documented order."""
        return {
            "kind": self.kind,
            "file": self.file,
            "name": self.name,
            "status": self.status,
            "date": self.date,
            "overdue_days": self.overdue_days,
            "text": self.text,
        }


def parse_agenda_date(raw: Optional[str]) -> date:
    """Parse --date strictly as YYYY-MM-DD; default to the system date."""
    if raw is None:
        return date.today()
    if not AGENDA_DATE_RE.match(raw):
        raise LedgerError(f"invalid --date value {raw!r}: expected YYYY-MM-DD")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise LedgerError(f"invalid --date value: {exc}") from exc


def select_agenda(memory_dir: str, today: date) -> List[AgendaItem]:
    """List what a dashboard generated for `today` would flag, in base order.

    Reads the same project files as DashboardBuilder and applies its rules
    separately: checkpoints dated on or before `today` and observe_until dates
    strictly before it (non-terminal projects only), every chore, and the
    leftover paths of terminal projects that still exist.

    Returns:
        Items sorted by group (overdue by date, due today, chores, leftovers),
        then file name, then observe_until before checkpoints, then file order.
    """
    items: List[AgendaItem] = []

    def add(group: int, when: Optional[date], rank: int, seq: int, item: AgendaItem) -> None:
        ordinal = when.toordinal() if when else 0
        item.sort_key = (group, ordinal, item.file, rank, seq)
        items.append(item)

    for path in sorted(glob_in(memory_dir, "project_*.md")):
        fm = parse_frontmatter(path)
        if not fm or fm.get("type") != "project":
            continue
        status = fm.get("status")
        if status is None:
            continue
        fname = os.path.basename(path)
        name = str(fm.get("name", fname))
        status = str(status)

        for seq, raw in enumerate(fm.get("chores", [])):  # type: ignore[arg-type]
            add(AGENDA_CHORE, None, 0, seq,
                AgendaItem("chore", fname, name, status, None, None, raw))

        if status in TERMINAL_STATUSES:
            for seq, raw in enumerate(fm.get("leftovers", [])):  # type: ignore[arg-type]
                expanded = expand_leftover(raw)
                if os.path.isabs(expanded) and os.path.exists(expanded):
                    add(AGENDA_LEFTOVER, None, 0, seq, AgendaItem(
                        "leftover", fname, name, status, None, None, strip_leftover_comment(raw)))
            continue

        observe_until = fm.get("observe_until")
        if observe_until:
            try:
                deadline: Optional[date] = date.fromisoformat(str(observe_until))
            except ValueError:
                deadline = None
            if deadline and deadline < today:
                days = (today - deadline).days
                add(AGENDA_OVERDUE, deadline, 0, 0, AgendaItem(
                    "observe_until", fname, name, status, deadline.isoformat(), days,
                    str(fm.get("description", ""))))

        for seq, raw in enumerate(fm.get("checkpoints", [])):  # type: ignore[arg-type]
            match = CHECKPOINT_RE.match(raw)
            if not match:
                continue
            try:
                due = date.fromisoformat(match.group(1))
            except ValueError:
                continue
            if due <= today:
                days = (today - due).days
                group = AGENDA_OVERDUE if days > 0 else AGENDA_DUE
                add(group, due, 1, seq, AgendaItem(
                    "checkpoint", fname, name, status, match.group(1), days, match.group(2)))

    items.sort(key=lambda item: item.sort_key)
    return items


def agenda_text_line(item: AgendaItem) -> str:
    """Render one item as a tab-separated line: kind, date, days, file, text."""
    cells = [
        item.kind,
        item.date or "-",
        "-" if item.overdue_days is None else str(item.overdue_days),
        item.file,
        item.text.replace("\t", " "),
    ]
    return "\t".join(cells)


def cmd_agenda(args: argparse.Namespace) -> int:
    """Print the agenda for --date as JSON or tab-separated text; writes nothing."""
    memory_dir = resolve_memory_dir(args.memory_dir)
    today = parse_agenda_date(args.date)
    items = select_agenda(memory_dir, today)
    if args.json:
        payload = {"date": today.isoformat(), "items": [item.as_dict() for item in items]}
        out = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    else:
        out = "".join(agenda_text_line(item) + "\n" for item in items)
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    sys.stdout.write(out)
    return 0


def emit(messages: Sequence[Message]) -> None:
    """Print messages to their streams (user-facing CLI output)."""
    for stream, text in messages:
        print(text, file=sys.stderr if stream == "err" else sys.stdout)


def resolve_locale(name: Optional[str]) -> Dict[str, str]:
    """Pick a locale table from a flag value or the environment."""
    chosen = name or os.environ.get(ENV_LOCALE) or DEFAULT_LOCALE
    if chosen not in LOCALES:
        raise LedgerError(f"unknown locale {chosen!r}; available: {', '.join(sorted(LOCALES))}")
    return LOCALES[chosen]


def resolve_limit(flag: Optional[int], env_name: str, default: int) -> int:
    """Pick one size limit: flag, then environment, then default. 0 disables."""
    if flag is not None:
        value = flag
    else:
        raw = os.environ.get(env_name)
        if raw is None or raw == "":
            return default
        try:
            value = int(raw)
        except ValueError as exc:
            raise LedgerError(f"invalid {env_name} value {raw!r}: expected an integer") from exc
    if value < 0:
        raise LedgerError(f"size limits must be 0 (disabled) or positive, got {value}")
    return value


def resolve_limits(args: argparse.Namespace) -> SizeLimits:
    """Build SizeLimits from the parsed flags and the environment."""
    return SizeLimits(
        index_max_lines=resolve_limit(
            args.index_max_lines, ENV_INDEX_MAX_LINES, DEFAULT_INDEX_MAX_LINES
        ),
        index_max_bytes=resolve_limit(
            args.index_max_bytes, ENV_INDEX_MAX_BYTES, DEFAULT_INDEX_MAX_BYTES
        ),
        file_max_lines=resolve_limit(args.file_max_lines, ENV_FILE_MAX_LINES, DEFAULT_FILE_MAX_LINES),
        file_max_bytes=resolve_limit(
            args.file_max_bytes, ENV_FILE_MAX_BYTES, DEFAULT_FILE_MAX_BYTES
        ),
    )


def add_size_flags(parser: argparse.ArgumentParser) -> None:
    """Attach the four size-limit flags shared by generate and validate."""
    parser.add_argument(
        "--index-max-lines",
        type=int,
        help=f"warn when MEMORY.md exceeds this many lines (env: {ENV_INDEX_MAX_LINES}, "
        f"default {DEFAULT_INDEX_MAX_LINES}, 0 disables)",
    )
    parser.add_argument(
        "--index-max-bytes",
        type=int,
        help=f"warn when MEMORY.md exceeds this many bytes (env: {ENV_INDEX_MAX_BYTES}, "
        f"default {DEFAULT_INDEX_MAX_BYTES}, 0 disables)",
    )
    parser.add_argument(
        "--file-max-lines",
        type=int,
        help=f"warn when any memory file exceeds this many lines (env: {ENV_FILE_MAX_LINES}, "
        f"default {DEFAULT_FILE_MAX_LINES}, 0 disables)",
    )
    parser.add_argument(
        "--file-max-bytes",
        type=int,
        help=f"warn when any memory file exceeds this many bytes (env: {ENV_FILE_MAX_BYTES}, "
        f"default {DEFAULT_FILE_MAX_BYTES}, 0 disables)",
    )


def resolve_memory_dir(flag: Optional[str]) -> str:
    """Pick the memory directory from the flag or the environment; never guess."""
    chosen = flag or os.environ.get(ENV_DIR)
    if not chosen:
        raise LedgerError(f"no memory directory: pass --memory-dir or set {ENV_DIR}")
    if not os.path.isdir(chosen):
        raise LedgerError(f"memory directory does not exist: {chosen}")
    return os.path.abspath(chosen)


def cmd_generate(args: argparse.Namespace) -> int:
    """Write dashboard.md (or --output) and print the summary plus warnings."""
    memory_dir = resolve_memory_dir(args.memory_dir)
    strings = resolve_locale(args.locale)
    limits = resolve_limits(args)
    try:
        today = date.fromisoformat(args.today) if args.today else date.today()
    except ValueError as exc:
        raise LedgerError(f"invalid --today value: {exc}") from exc
    # Resolve subindex targets before writing anything, so a bad argument
    # leaves the directory untouched. Existing generated INDEX.md files are
    # refreshed as part of a normal run; with --output (a preview elsewhere)
    # only the explicitly requested ones are written.
    requested = {subindex_rel_dir(memory_dir, raw) for raw in (args.subindex or [])}
    wanted = sorted(requested if args.output else requested | set(existing_subindexes(memory_dir)))
    for rel_dir in requested:
        path = os.path.join(memory_dir, rel_dir, SUBINDEX_NAME)
        if os.path.isfile(path) and not is_generated_subindex(path):
            raise LedgerError(
                f"{os.path.join(rel_dir, SUBINDEX_NAME)} exists and was not generated by "
                "memory-ledger; move it aside before using --subindex on that directory"
            )
    result = DashboardBuilder(memory_dir, strings, today).build()
    output = args.output or os.path.join(memory_dir, "dashboard.md")
    try:
        with open(output, "w", encoding="utf-8") as handle:
            handle.write(result.text)
    except OSError as exc:
        raise LedgerError(f"cannot write {output}: {exc}") from exc
    c = result.counts
    print(
        f"wrote {output}: {c['overdue']} overdue, {c['observing']} observing, "
        f"{c['active']} active, {c['todo']} todo, {c['checkpoints']} checkpoints, "
        f"{c['chores']} chores"
    )
    for rel_dir in wanted:
        text = render_subindex(memory_dir, rel_dir, strings)
        path = os.path.join(memory_dir, rel_dir, SUBINDEX_NAME)
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
        except OSError as exc:
            raise LedgerError(f"cannot write {path}: {exc}") from exc
        entries = sum(1 for line in text.splitlines() if line.startswith("- ["))
        print(f"wrote {path}: {entries} entries")
    # MEMORY.md is generated only when the header file exists (the opt-in),
    # and, like INDEX.md, not during an --output preview.
    sections = header_sections(memory_dir)
    if sections is not None and not args.output:
        if not sections:
            raise LedgerError(
                f"{HEADER_NAME} has no `sections:` list; MEMORY.md was not written "
                "(it would hold only the preamble)"
            )
        text, _, _ = render_memory_index(memory_dir, strings)
        path = os.path.join(memory_dir, "MEMORY.md")
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
        except OSError as exc:
            raise LedgerError(f"cannot write {path}: {exc}") from exc
        print(f"wrote {path}: {len(index_entry_lines(text))} index lines")
    emit(Validator(memory_dir, strings, limits).warnings())
    return 0


def parse_index_line(line: str) -> Optional[Tuple[str, List[Dict[str, str]]]]:
    """Split one hand-written index line into (group, members).

    Returns None when the line holds no parsable member. A member dict has
    `label` (may be ""), `title`, `file`, `open_when`.
    """
    body = line[2:].strip() if line.startswith("- ") else line.strip()
    first = re.search(r"\[[^\]]+\]\([\w\-/.]+\.md\)", body)
    if not first:
        return None
    # Text before the first link: an optional line label, then a group name
    # ending in a separator.
    prefix = body[: first.start()]
    label_match = INDEX_LABEL_RE.match(prefix)
    line_label = label_match.group(1) if label_match else ""
    prefix = prefix[label_match.end() :] if label_match else prefix
    # A label directly before the first member belongs to that member.
    member_start = first.start()
    inner_label = INDEX_LABEL_RE.search(prefix)
    if inner_label and prefix[inner_label.end() :].strip() == "":
        member_start = first.start() - (len(prefix) - inner_label.start())
        prefix = prefix[: inner_label.start()]
    group = prefix.strip().rstrip("：:").strip()
    members = []
    for match in INDEX_MEMBER_RE.finditer(body, member_start):
        ow = match.group("ow_fw") or match.group("ow_ascii") or match.group("ow_dash") or ""
        members.append(
            {
                "label": match.group("label") or line_label,
                "title": _unescape_title(match.group("title")),
                "file": match.group("file"),
                "open_when": ow.strip(),
            }
        )
    return (group, members) if members else None


def _insert_fields(path: str, fields: Dict[str, str], dry_run: bool = False) -> List[str]:
    """Add missing metadata fields to a file's frontmatter as plain text.

    Returns the keys that are (or, with dry_run, would be) written. Existing
    keys are never overwritten; values are quoted when plain YAML would
    misread them; each line keeps its own ending (new lines copy the first
    line's) and the indentation of existing `metadata:` children is reused.
    A file without frontmatter gets a minimal block with `name` and
    `metadata`. The write is atomic (temp file + rename).

    Raises:
        LedgerError: the file starts with a BOM, its frontmatter never
            closes, or `metadata:` is an inline mapping.
    """
    with open(path, encoding="utf-8", errors="replace", newline="") as handle:
        text = handle.read()  # newline="" keeps CRLF visible; read_text would fold it
    if text.startswith("﻿"):
        raise LedgerError(f"{path}: starts with a BOM, which hides its frontmatter; not touched")
    fm = parse_frontmatter(path) or {}
    todo = {k: v for k, v in fields.items() if v and k not in fm}
    if not todo:
        return []
    lines = text.split("\n")  # "\r" stays on CRLF lines, so each line keeps its ending
    cr = "\r" if lines and lines[0].endswith("\r") else ""
    stripped = [line.rstrip("\r") for line in lines]
    if not stripped or stripped[0].strip() != "---":
        stem = os.path.basename(path)[:-3]
        block = ["---", f"name: {stem}", "metadata:"]
        block += [f"  {k}: {yaml_scalar(v)}" for k, v in todo.items()]
        block += ["---", ""]
        new_lines = [line + cr for line in block] + lines
    else:
        close = next((i for i in range(1, len(stripped)) if stripped[i].strip() == "---"), None)
        if close is None:
            raise LedgerError(f"{path}: frontmatter never closes; not touched")
        meta = next(
            (i for i in range(1, close) if re.match(r"^metadata:\s*(#.*)?$", stripped[i])), None
        )
        inline = next((i for i in range(1, close) if stripped[i].startswith("metadata:")), None)
        if meta is None and inline is not None:
            raise LedgerError(f"{path}: `metadata:` is an inline value; add the fields by hand")
        indent = "  "
        if meta is not None:
            # Reuse the indentation of the first real child, skipping blank or comment lines.
            for j in range(meta + 1, close):
                nxt = stripped[j]
                if not nxt.strip() or nxt.lstrip().startswith("#"):
                    continue
                lead = len(nxt) - len(nxt.lstrip(" "))
                if lead and KV_RE.match(nxt):
                    indent = " " * lead
                break
            at = meta + 1
        else:
            lines.insert(close, "metadata:" + cr)
            at = close + 1
        new_lines = list(lines)
        new_lines[at:at] = [f"{indent}{k}: {yaml_scalar(v)}{cr}" for k, v in todo.items()]
    if dry_run:
        return list(todo)
    tmp = path + ".memory-ledger.tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        handle.write("\n".join(new_lines))
    os.replace(tmp, path)
    return list(todo)


def cmd_migrate_index(args: argparse.Namespace) -> int:
    """Turn a hand-written MEMORY.md into MEMORY.header.md plus per-file fields."""
    memory_dir = resolve_memory_dir(args.memory_dir)
    strings = resolve_locale(args.locale)
    index_path = os.path.join(memory_dir, "MEMORY.md")
    header_path = os.path.join(memory_dir, HEADER_NAME)
    if not os.path.isfile(index_path):
        raise LedgerError("no MEMORY.md to migrate")
    if os.path.isfile(header_path):
        raise LedgerError(
            f"{HEADER_NAME} already exists, so MEMORY.md is already generated; "
            "remove the header to migrate again (fields already present are kept)"
        )
    original = read_text(index_path)

    preamble: List[str] = []
    sections: List[str] = []
    plan: Dict[str, Dict[str, str]] = {}  # rel -> fields
    hand_labels: Dict[str, str] = {}  # rel -> label written by hand, if any
    unparsed: List[str] = []  # lines (or members) that need a human
    skipped: List[str] = []  # non-entry lines inside sections, dropped from the index
    pinned: List[Tuple[str, str]] = []  # (section, line) kept verbatim via the header
    root = os.path.realpath(memory_dir)
    current: Optional[str] = None
    for line in original.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            if current not in sections:
                sections.append(current)
            continue
        if current is None:
            preamble.append(line)
            continue
        if not line.strip():
            continue
        if not line.startswith("- "):
            skipped.append(line)
            continue
        parsed = parse_index_line(line)
        if not parsed:
            unparsed.append(line)
            continue
        group, members = parsed
        links = line.count("](")
        if len(members) < links:
            unparsed.append(f"{line}  <- only {len(members)} of {links} links parsed")
        tagged = 0
        exempt = 0
        for member in members:
            rel = os.path.normpath(member["file"])
            full = os.path.join(memory_dir, rel)
            if (
                os.path.isabs(member["file"])
                or rel.startswith("..")
                or not os.path.realpath(full).startswith(root + os.sep)
            ):
                unparsed.append(f"{line}  <- {member['file']} is outside the memory dir")
                continue
            if os.path.basename(rel) in NON_INDEXED_FILES:
                exempt += 1
                continue
            if not os.path.isfile(full):
                unparsed.append(f"{line}  <- missing file {rel}")
                continue
            fields = {"section": current, "title": member["title"], "open_when": member["open_when"]}
            if group:
                fields["group"] = group
            if rel in plan:
                unparsed.append(f"{line}  <- {rel} already indexed elsewhere")
                continue
            plan[rel] = fields
            if member["label"]:
                hand_labels[rel] = member["label"]
            tagged += 1
        if exempt and tagged == 0 and exempt == len(members):
            pinned.append((current, line))  # e.g. a pointer at a generated INDEX.md
        elif exempt and tagged:
            unparsed.append(
                f"{line}  <- mixes a pointer at a generated file with tagged files; "
                "add the pointer to `pinned:` by hand"
            )
    if not sections:
        raise LedgerError("MEMORY.md has no `## ` sections; nothing to migrate")

    print(f"{len(sections)} sections, {len(plan)} files to tag, {len(unparsed)} line(s) needing "
          f"attention, {len(skipped)} non-entry line(s) dropped, "
          f"{len(pinned)} line(s) pinned verbatim via {HEADER_NAME}")
    for line in unparsed:
        print(f"attention: {line}")
    for line in skipped:
        print(f"dropped:   {line}")
    for section, line in pinned:
        print(f"pinned [{section}]: {line}")
    for rel in sorted(hand_labels):
        path = os.path.join(memory_dir, rel)
        derived = index_label(memory_dir, path, parse_frontmatter(path) or {})
        if derived != hand_labels[rel]:
            print(f"label mismatch: {rel} is [{hand_labels[rel]}] by hand but [{derived}] by its "
                  f"`type`/directory; fix `type` or accept the generated label")
    # Pre-flight every file (BOM, unclosed frontmatter, inline metadata) so a
    # refusal surfaces before anything is written — also in --dry-run.
    for rel in sorted(plan):
        _insert_fields(os.path.join(memory_dir, rel), plan[rel], dry_run=True)
    if args.dry_run:
        for rel in sorted(plan):
            print(f"{rel}: " + ", ".join(f"{k}={v!r}" for k, v in plan[rel].items()))
        print("dry run: nothing written")
        return 0

    # Files first, header last: the header is the opt-in switch, so a failure
    # half-way leaves the directory still hand-indexed and the command rerunnable
    # (existing keys are never re-inserted).
    written = 0
    for rel in sorted(plan):
        try:
            keys = _insert_fields(os.path.join(memory_dir, rel), plan[rel])
        except OSError as exc:
            raise LedgerError(
                f"cannot write {rel}: {exc}; {written} file(s) already tagged, no header "
                "written yet — fix the cause and rerun (tagged files are skipped)"
            ) from exc
        if keys:
            written += 1
    header = "---\nsections:\n" + "".join(f"  - {yaml_scalar(s)}\n" for s in sections)
    if pinned:
        header += "pinned:\n" + "".join(f"  - {yaml_scalar(f'{s} | {line}')}\n" for s, line in pinned)
    header += "---\n"
    body = "\n".join(preamble).rstrip("\n") + "\n"
    with open(header_path, "w", encoding="utf-8") as handle:
        handle.write(header + body)
    print(f"tagged {written} file(s); wrote {header_path}")

    rendered, _, _ = render_memory_index(memory_dir, strings)
    before = index_members(original)
    after = index_members(rendered)
    for item in sorted(before - after):
        print(f"- only in hand-written MEMORY.md: {item}")
    for item in sorted(after - before):
        print(f"+ only in generated index:       {item}")
    if before == after:
        print("generated index lists the same members (file, title, trigger, group) as MEMORY.md")
    else:
        print("differences above are real; ordering inside a line and labels are not compared")
    print(
        "MEMORY.md itself was not changed; run `memory-ledger generate` to write it "
        "(this also refreshes generated INDEX.md files, whose titles may have changed)."
    )
    return 0


def index_members(text: str) -> set:
    """Every (section, file, title, open_when, group) an index's entry lines hold.

    Order inside a line and labels are ignored on purpose: the generated
    index sorts members and always labels them, the hand-written one may not,
    and those differences are noise (label mismatches are reported separately).
    """
    found = set()
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if not line.startswith("- "):
            continue
        parsed = parse_index_line(line.rstrip())
        if not parsed:
            continue
        group, members = parsed
        for member in members:
            found.add((section, member["file"], member["title"], member["open_when"], group))
    return found


def cmd_validate(args: argparse.Namespace) -> int:
    """Validate the memory directory; exit 1 on findings, 2 on usage or internal errors."""
    memory_dir = resolve_memory_dir(args.memory_dir)
    strings = resolve_locale(args.locale)
    limits = resolve_limits(args)
    for name in args.files:
        if not os.path.isfile(name):
            raise LedgerError(f"file does not exist: {name}")
    validator = Validator(memory_dir, strings, limits)
    code, msgs = validator.validate(args.files or None)
    emit(msgs)
    if validator.internal_errors:
        emit(validator.internal_messages())
        code = code or 2
    return code


def hook_target(payload: object) -> Optional[str]:
    """Return the edited memory file path, or None when the hook should no-op."""
    if not isinstance(payload, dict):
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return None
    parent = os.path.basename(os.path.dirname(file_path))
    if parent != HOOK_DIR_NAME or not fnmatch.fnmatch(os.path.basename(file_path), HOOK_FILE_GLOB):
        return None
    return file_path if os.path.isfile(file_path) else None


def append_hook_log(target: str, result: str, findings: int) -> None:
    """Append one JSON line describing a hook validation to $MEMORY_LEDGER_HOOK_LOG.

    No-op when the variable is unset or empty. A leading `~` is expanded; a path
    that is still not absolute is silently not written. The file is opened and
    closed on every call so a rename-based rotation is safe. Any error is
    swallowed: the log must never change the hook's exit code or output, and
    missing parent directories are not created.
    """
    path = os.environ.get(ENV_HOOK_LOG)
    if not path:
        return
    try:
        path = os.path.expanduser(path)
        if not os.path.isabs(path):
            return
        record = {
            "ts": datetime.now().astimezone().isoformat(timespec="microseconds"),
            "file": os.path.abspath(target),
            "result": result,
            "findings": findings,
        }
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=True) + "\n")
    except Exception:  # pylint: disable=broad-exception-caught
        return


def cmd_hook(_args: argparse.Namespace) -> int:
    """PostToolUse hook: scoped validate of one edited memory project file.

    Silent exit 0 for anything that is not an existing `*/memory/project_*.md`
    file with `type: project` frontmatter, for unreadable input, and for
    internal errors (fail open). Exit 2 with the findings on stderr otherwise;
    findings already collected are never dropped by a later internal error.
    With MEMORY_LEDGER_HOOK_LOG set, each validation also appends one JSON line.
    """
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        target = hook_target(json.loads(raw))
        if target is None:
            return 0
        fm = parse_frontmatter(target)
        if not fm or fm.get("type") != "project":
            return 0
        try:
            strings = resolve_locale(None)
        except LedgerError:
            strings = LOCALES[DEFAULT_LOCALE]
        memory_dir = os.path.dirname(os.path.abspath(target))
        validator = Validator(memory_dir, strings)
        code, msgs = validator.validate([target])
        if code == 0:
            append_hook_log(target, "pass", 0)
            return 0
        findings = [text for stream, text in msgs if stream == "err"]
        findings += [text for _, text in validator.internal_messages()]
        append_hook_log(target, "fail", len(findings))
        for text in findings + [strings["hook_hint"]]:
            print(text, file=sys.stderr)
        return 2
    except Exception:  # pylint: disable=broad-exception-caught
        return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for all subcommands."""
    parser = argparse.ArgumentParser(prog="memory-ledger", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="regenerate dashboard.md")
    gen.add_argument("--memory-dir", help=f"memory directory (env: {ENV_DIR})")
    gen.add_argument("--output", help="output path (default: <memory-dir>/dashboard.md)")
    gen.add_argument("--locale", help=f"en or zh-TW (env: {ENV_LOCALE}, default en)")
    gen.add_argument("--today", help="override today's date, YYYY-MM-DD (for tests)")
    gen.add_argument(
        "--subindex",
        action="append",
        metavar="DIR",
        help="also generate DIR/INDEX.md (a subdirectory of the memory dir; repeatable). "
        "INDEX.md files generated earlier are refreshed on every run without this flag "
        "(unless --output is given); a hand-written INDEX.md is never touched",
    )
    add_size_flags(gen)
    gen.set_defaults(func=cmd_generate)

    val = sub.add_parser("validate", help="check statuses, checkpoints, links, indexes and sizes")
    val.add_argument("--memory-dir", help=f"memory directory (env: {ENV_DIR})")
    val.add_argument("--locale", help=f"en or zh-TW (env: {ENV_LOCALE}, default en)")
    add_size_flags(val)
    val.add_argument(
        "files", nargs="*", help="limit the check to these files (skips index and size checks)"
    )
    val.set_defaults(func=cmd_validate)

    mig = sub.add_parser(
        "migrate-index",
        help="turn a hand-written MEMORY.md into MEMORY.header.md plus per-file "
        "section/title/open_when/group fields (MEMORY.md is left untouched)",
    )
    mig.add_argument("--memory-dir", help=f"memory directory (env: {ENV_DIR})")
    mig.add_argument("--locale", help=f"en or zh-TW (env: {ENV_LOCALE}, default en)")
    mig.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    mig.set_defaults(func=cmd_migrate_index)

    agenda = sub.add_parser(
        "agenda",
        help="list what a dashboard for --date would flag (read-only; writes nothing)",
    )
    agenda.add_argument("--memory-dir", help=f"memory directory (env: {ENV_DIR})")
    agenda.add_argument("--date", help="date to evaluate, YYYY-MM-DD (default: today)")
    agenda.add_argument(
        "--json", action="store_true", help="print JSON instead of tab-separated lines"
    )
    agenda.set_defaults(func=cmd_agenda)

    hook = sub.add_parser("hook", help="PostToolUse hook; reads JSON on stdin")
    hook.set_defaults(func=cmd_hook)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point."""
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except LedgerError as exc:
        print(f"memory-ledger: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pylint: disable=broad-exception-caught
        print(f"memory-ledger: internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
