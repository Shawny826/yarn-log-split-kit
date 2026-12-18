"""Cross-session task files, one Markdown file per task in .trellis/tasks/."""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import TinyError
from .files import read_exact, write_exact
from .i18n import tr
from .project import Project

ACTIVE_LINE = "- Status: active"
CLOSED_LINE = "- Status: closed"
TEMPLATE = Path(__file__).parent / "assets" / "task.md"


@dataclass(frozen=True)
class TaskSummary:
    path: Path
    title: str
    status: str
    goal: str
    next_step: str


def new_task(project: Project, title: str, today: datetime.date) -> Path:
    clean_title = title.strip()
    if not clean_title:
        raise TinyError("a task needs a title")
    stem = f"{today.isoformat()}-{_slug(clean_title)}"
    path = project.tasks / f"{stem}.md"
    counter = 2
    while path.exists():
        path = project.tasks / f"{stem}-{counter}.md"
        counter += 1
    write_exact(path, read_exact(TEMPLATE).replace("{title}", clean_title))
    return path


def active_tasks(project: Project) -> list:
    if not project.tasks.is_dir():
        return []
    return [path for path in sorted(project.tasks.glob("*.md")) if _is_active(path)]


def list_tasks(project: Project, include_closed: bool = False) -> list:
    """Return TaskSummary records for tiny-trellis task Markdown files."""
    if not project.tasks.is_dir():
        return []
    summaries = [_parse_summary(path) for path in sorted(project.tasks.glob("*.md"))]
    if include_closed:
        return summaries
    return [item for item in summaries if item.status == "active"]


def format_task_list(project: Project, include_closed: bool = False) -> str:
    all_tasks = list_tasks(project, include_closed=True)
    if not all_tasks:
        return tr(
            "No cross-session tasks in .trellis/tasks/.",
            ".trellis/tasks/ 下暂无跨会话任务。",
        )
    shown = all_tasks if include_closed else [t for t in all_tasks if t.status == "active"]
    closed_count = sum(1 for t in all_tasks if t.status != "active")
    lines = []
    if not shown:
        lines.append(tr("No active tasks.", "当前没有进行中的跨会话任务。"))
    for item in shown:
        badge = (
            tr("active", "进行中")
            if item.status == "active"
            else tr(item.status, "已关闭" if item.status == "closed" else item.status)
        )
        lines.append(f"- [{badge}] {project.relative(item.path)} — {item.title}")
        if item.goal:
            lines.append(tr(f"    Goal: {item.goal}", f"    目标：{item.goal}"))
        if item.status == "active" and item.next_step:
            lines.append(tr(f"    Next: {item.next_step}", f"    下一步：{item.next_step}"))
    if not include_closed and closed_count:
        lines.append(
            tr(
                f"({closed_count} closed task(s) hidden; pass --all to list them.)",
                f"（另有 {closed_count} 个已关闭任务已折叠；加 --all 可查看全部。）",
            )
        )
    return "\n".join(lines)


def find_active(project: Project, name: str) -> Path:
    path = _task_path(project, name)
    if not _is_active(path):
        raise TinyError(f"{project.relative(path)} is not an active task")
    return path


def find_task(project: Project, name: str) -> Path:
    """Resolve an active or closed tiny-trellis task file in .trellis/tasks/."""
    path = _task_path(project, name)
    if not (_is_active(path) or _is_closed(path)):
        raise TinyError(f"{project.relative(path)} is not a tiny-trellis task file")
    return path


def closed_tasks_in(project: Project, rel_paths: list) -> list:
    """Return closed task files under .trellis/tasks/ present in rel_paths."""
    closed = []
    for rel in rel_paths:
        path = project.root / rel
        if path.parent == project.tasks and path.suffix == ".md" and path.is_file() and _is_closed(path):
            closed.append(path)
    return closed


def close_task(project: Project, name: str) -> Path:
    path = find_active(project, name)
    text = read_exact(path)
    lines = text.splitlines(keepends=True)
    matches = [index for index, line in enumerate(lines) if line.rstrip("\r\n") == ACTIVE_LINE]
    if len(matches) != 1:
        raise TinyError(f"{project.relative(path)} has {len(matches)} status lines; expected one")
    index = matches[0]
    ending = lines[index][len(ACTIVE_LINE):]
    lines[index] = CLOSED_LINE + ending
    write_exact(path, "".join(lines))
    return path


def _parse_summary(path: Path) -> TaskSummary:
    lines = read_exact(path).splitlines()
    title = path.stem
    status = "unknown"
    goal = ""
    next_step = ""
    in_next = False
    for raw in lines:
        stripped = raw.strip()
        if stripped.startswith("# ") and title == path.stem:
            title = stripped[2:].strip() or path.stem
        elif stripped == ACTIVE_LINE:
            status = "active"
        elif stripped == CLOSED_LINE:
            status = "closed"
        elif stripped.startswith("- Goal:"):
            goal = stripped[len("- Goal:"):].strip()
        elif stripped.startswith("## "):
            in_next = stripped == "## Next"
        elif in_next and stripped and not next_step:
            next_step = stripped.lstrip("-* ").strip()
    return TaskSummary(path=path, title=title, status=status, goal=goal, next_step=next_step)


def _task_path(project: Project, name: str) -> Path:
    file_name = name if name.endswith(".md") else f"{name}.md"
    path = project.tasks / Path(file_name).name
    if not path.is_file():
        raise TinyError(f"no task file named {file_name} in {project.relative(project.tasks)}")
    return path


def _is_active(path: Path) -> bool:
    return any(line.rstrip() == ACTIVE_LINE for line in read_exact(path).splitlines())


def _is_closed(path: Path) -> bool:
    return any(line.rstrip() == CLOSED_LINE for line in read_exact(path).splitlines())


def _slug(title: str) -> str:
    slug = re.sub(r"[^\w]+", "-", title).strip("-_").lower()
    return slug[:60] or "task"
