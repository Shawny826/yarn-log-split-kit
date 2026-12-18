"""The append-only change journal in .trellis/workspace/<developer>/tiny-journal.md."""
from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path

from .errors import TinyError
from .files import append_exact, read_exact, write_exact
from .i18n import tr
from .project import Project, developer_slug

JOURNAL_NAME = "tiny-journal.md"
HEADER = "# Change journal (tiny-trellis)\n"


@dataclass(frozen=True)
class Entry:
    when: datetime.datetime
    reason: str
    changed: list
    verification: str
    checks: str
    review: str
    task: str | None
    commit: str


def render(entry: Entry) -> str:
    lines = [
        f"## {entry.when:%Y-%m-%d %H:%M}",
        f"- Reason: {entry.reason}",
        f"- Changed: {', '.join(entry.changed)}",
        f"- Verify: {entry.verification}",
        f"- Checks: {entry.checks}",
        f"- Review: {entry.review}",
    ]
    if entry.task:
        lines.append(f"- Task: {entry.task}")
    lines.append(f"- Commit: {entry.commit}")
    return "\n".join(lines) + "\n"


def append_entry(project: Project, developer: str, text: str) -> Path:
    path = project.trellis / "workspace" / developer / JOURNAL_NAME
    if not path.exists():
        write_exact(path, HEADER)
    append_exact(path, "\n" + text)
    return path


def last_entry_summary(project: Project) -> str | None:
    """Short `<timestamp> (<commit>)` summary of the latest journal entry, or None."""
    _, entries, _ = read_recent_entries(project, limit=1)
    if not entries:
        return None
    lines = entries[0].splitlines()
    when = lines[0][3:].strip() if lines and lines[0].startswith("## ") else ""
    commit = ""
    for line in lines:
        if line.startswith("- Commit: "):
            commit = line[len("- Commit: "):].split()[0]
            break
    return f"{when} ({commit})" if commit else (when or None)


def read_recent_entries(project: Project, limit: int = 5) -> tuple:
    """Return (relative_path, newest_first_entries, total_count)."""
    path = _locate_journal(project)
    if path is None:
        return None, [], 0
    blocks = _split_entries(read_exact(path))
    if limit <= 0:
        shown = []
    else:
        shown = list(reversed(blocks[-limit:]))
    return project.relative(path), shown, len(blocks)


def format_log(project: Project, limit: int = 5) -> str:
    if limit < 1:
        raise TinyError("--limit must be at least 1")
    rel_path, entries, total = read_recent_entries(project, limit=limit)
    if not entries or rel_path is None:
        return tr(
            "No journal entries recorded yet.",
            "尚无变更收尾记录（运行 `finish` 后会自动记录在此）。",
        )
    header = tr(
        f"Recent changes ({len(entries)}/{total}) in {rel_path}:",
        f"最近变更记录（显示 {len(entries)}/{total}，位于 {rel_path}）：",
    )
    return header + "\n\n" + "\n\n".join(entries)


def _locate_journal(project: Project) -> Path | None:
    workspace = project.trellis / "workspace"
    if not workspace.is_dir():
        return None
    try:
        preferred = workspace / developer_slug(project) / JOURNAL_NAME
        if preferred.is_file():
            return preferred
    except TinyError:
        pass
    candidates = sorted(workspace.glob(f"*/{JOURNAL_NAME}"))
    return candidates[-1] if candidates else None


def _split_entries(text: str) -> list:
    entries = []
    current: list = []
    for line in text.splitlines():
        if line.startswith("## "):
            if current:
                entries.append("\n".join(current).strip())
            current = [line]
        elif current:
            current.append(line)
    if current:
        entries.append("\n".join(current).strip())
    return [entry for entry in entries if entry]
