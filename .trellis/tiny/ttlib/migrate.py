"""Migrating from an upstream Trellis installation without deleting anything.

Files upstream installed move into .trellis/archive/upstream-<time>/ under their
original relative paths. Upstream entries in shared files are removed and copied
verbatim into the archive's MIGRATION.md. spec/, tasks/, and workspace/ stay in place.
"""
from __future__ import annotations

import datetime
import json
from dataclasses import dataclass
from pathlib import Path

from .errors import TinyError
from .files import read_exact, read_optional, write_exact
from .hookcommand import backtick_fence, format_command_code, path_key, single_line
from .managed import line_ending
from .project import Project, git
from .upstream import (AGENTS_FILE, SCRUBBED_JSON, classify, leftovers, manifest_paths,
                       owned_paths, scrub_agents_block, scrub_hooks)

ARCHIVE_ROOT = Path(".trellis") / "archive"
ARCHIVE_GITIGNORE = "# Keep every archived upstream file in Git, even if a parent rule ignores it.\n!*\n"
TASKS_INDEX = "upstream-tasks.md"
FOREIGN_SHOWN = 20


@dataclass(frozen=True)
class MigrationPlan:
    archive: Path
    moves: tuple
    edits: dict
    removed: tuple
    review: tuple
    notes: tuple

    def reader(self):
        """read_optional as it will look after the migration, for planning the install."""
        moved = {source for source, _ in self.moves}

        def read(path: Path) -> str | None:
            if path in self.edits:
                return self.edits[path]
            return None if path in moved else read_optional(path)

        return read


def plan_migration(project: Project, now: datetime.datetime, index_template: str) -> MigrationPlan:
    manifest = manifest_paths(project.root)
    inventory = classify(project.root, manifest)
    unlisted = leftovers(project.root, manifest)
    archive = project.root / ARCHIVE_ROOT / f"upstream-{now:%Y%m%d-%H%M%S}"
    if archive.exists():
        raise TinyError(f"{project.relative(archive)} already exists; run init again in a second")
    moves = tuple((project.root / item, archive / item) for item in inventory.moves)
    edits, removed, review = _scrub_shared(project, inventory, owned_paths(manifest))
    knowledge, unreadable = _knowledge_edits(project, now, index_template)
    edits.update(knowledge)
    notes = tuple(_notes(inventory, unreadable, unlisted, review))
    report = (_report(project, moves, removed, review, notes, now)
              + _foreign_section(inventory.foreign) + _unlisted_section(unlisted))
    edits[archive / "MIGRATION.md"] = report
    edits[archive / ".gitignore"] = ARCHIVE_GITIGNORE
    return MigrationPlan(archive, moves, edits, tuple(removed), tuple(review), notes)


def _foreign_section(foreign: list) -> str:
    if not foreign:
        return ""
    lines = ["## Not handled, left in place", "",
             "These files are in the upstream manifest but this migration does not handle "
             "them; most belong to platforms other than Claude Code and Codex. Their hooks and "
             "settings were not changed. They may run upstream scripts that were moved into this "
             "folder, such as `.trellis/scripts/`, so Trellis on those platforms may stop "
             "working. Move, delete, or fix them by hand.", "", *(f"- {path}" for path in foreign),
             ""]
    return "\n".join(lines)


def _unlisted_section(unlisted: list) -> str:
    if not unlisted:
        return ""
    lines = ["## Left in place for you to review", "",
             "These files are named like upstream's but are not in its manifest, so this "
             "migration did not touch them. An older upstream version may have installed them; "
             "they can still load as skills or commands. Move or delete them by hand if they "
             "are upstream's.", "", *(f"- {path}" for path in unlisted), ""]
    return "\n".join(lines)


def require_clean_tree(project: Project) -> None:
    if git(project.root, "status", "--porcelain").strip():
        raise TinyError("the working tree has uncommitted changes. Commit or stash them first, "
                        "so the migration can be reviewed and undone with Git.")


def apply_migration(plan: MigrationPlan) -> None:
    for source, target in plan.moves:
        if target.exists():
            raise TinyError(f"refusing to overwrite {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
    for path, text in plan.edits.items():
        write_exact(path, text)


def describe(project: Project, plan: MigrationPlan) -> list:
    lines = [f"migrate: archive {len(plan.moves)} upstream file(s) into "
             f"{project.relative(plan.archive)}/"]
    lines += [f"migrate: remove {entry['summary']}" for entry in plan.removed]
    lines += [f"migrate: keep for manual review: {entry['summary']}" for entry in plan.review]
    lines += [f"migrate: note: {note}" for note in plan.notes]
    return lines


def _scrub_shared(project: Project, inventory, owned: set) -> tuple:
    edits, removed, review = {}, [], []
    missing = {path_key(item) for item in inventory.missing}
    scrubbed_json = {path_key(p) for p in SCRUBBED_JSON}
    agents_key = path_key(AGENTS_FILE)
    for item in inventory.scrubbed:
        path = project.root / item
        text = read_exact(path)
        new_text = text
        key = path_key(item)
        if key in scrubbed_json:
            new_text, entries, review_entries = scrub_hooks(text, owned, item, project.root)
            for entry, script in entries:
                removed.append({"file": item,
                                "summary": _summary(item, entry, path_key(script) in missing),
                                "detail": entry})
            for entry in review_entries:
                review.append({"file": item, "summary": _review_summary(item, entry),
                               "detail": entry})
        elif key == agents_key:
            new_text, block = scrub_agents_block(text)
            if block is not None:
                removed.append({"file": item, "summary": "the Trellis block from AGENTS.md",
                                "detail": block})
        if new_text != text:
            edits[path] = new_text
    return edits, removed, review


def _summary(item: str, entry: dict, missing_script: bool = False) -> str:
    if "statusLine" in entry:
        text = f"the Trellis status line from {item}"
    else:
        event = single_line(str(entry["event"]))
        text = f"the {event} hook {format_command_code(entry['handler'])} from {item}"
    return f"{text} (script already missing)" if missing_script else text


def _review_summary(item: str, entry: dict) -> str:
    if "statusLine" in entry:
        return f"the status line in {item}"
    event = single_line(str(entry["event"]))
    return f"the {event} hook {format_command_code(entry['handler'])} in {item}"


def _knowledge_edits(project: Project, now: datetime.datetime, index_template: str) -> tuple:
    """Edits that point the knowledge index at upstream's specs and tasks, and the task.json
    files that could not be read."""
    edits = {}
    lines = []
    tasks_text, unreadable = _tasks_index(project, now)
    if tasks_text is not None:
        edits[project.spec / TASKS_INDEX] = tasks_text
        lines.append(f"- [{TASKS_INDEX}]({TASKS_INDEX}) — tasks from the earlier Trellis "
                     "installation, with links to their PRDs and research")
    for index in sorted(project.spec.glob("*/index.md")):
        name = index.relative_to(project.spec).as_posix()
        lines.append(f"- [{name}]({name}) — {index.parent.name} guidelines carried over "
                     "from Trellis")
    index_path = project.spec / "index.md"
    current = read_optional(index_path) or index_template
    missing = [line for line in lines if line.split(" — ")[0] not in current]
    if missing:
        eol = line_ending(current)
        edits[index_path] = current.rstrip("\r\n") + eol + eol.join(missing) + eol
    return edits, unreadable


def _tasks_index(project: Project, now: datetime.datetime) -> tuple:
    """The index text (or None without tasks) and the task.json files that could not be read."""
    active = sorted(project.tasks.glob("*/task.json"))
    archived = sorted(project.tasks.glob("archive/*/*/task.json"))
    if not active and not archived:
        return None, []
    lines = ["# Upstream Trellis tasks", "",
             f"Listed by tiny-trellis when it replaced Trellis on {now:%Y-%m-%d}. The task "
             "folders were left where they were; read one when its topic comes up. Status "
             "values are upstream's own.", ""]
    unreadable = []
    for heading, files in (("Not archived", active), ("Archived", archived)):
        if not files:
            continue
        lines += [f"## {heading}", ""]
        for task_json in files:
            line, problem = _task_line(project, task_json)
            lines.append(line)
            if problem is not None:
                unreadable.append(f"{project.relative(task_json)} ({problem})")
        lines.append("")
    return "\n".join(lines), unreadable


def _task_line(project: Project, task_json: Path) -> tuple:
    """The index line for one task, and why its task.json could not be read (or None)."""
    folder = task_json.parent
    link = Path("..", folder.relative_to(project.trellis)).as_posix()
    if (folder / "prd.md").is_file():
        link += "/prd.md"
    try:
        data = json.loads(read_exact(task_json))
    except json.JSONDecodeError as error:
        data, problem = None, f"not valid JSON: {error}"
    else:
        problem = None if isinstance(data, dict) else "not a JSON object"
    if problem is not None:
        return f"- [{folder.name}]({link}) — task.json could not be read ({problem})", problem
    title = data.get("title") or data.get("name") or folder.name
    status = data.get("status") or "no status"
    created = f" — created {data['createdAt']}" if data.get("createdAt") else ""
    return f"- [{title}]({link}) — {status}{created}", None


def _notes(inventory, unreadable: list, unlisted: list, review: list) -> list:
    notes = []
    if review:
        notes.append(f"{len(review)} hook(s) mention an upstream script and were kept for manual "
                     "review (listed in MIGRATION.md)")
    if inventory.foreign:
        shown = ", ".join(inventory.foreign[:FOREIGN_SHOWN])
        more = (f", and {len(inventory.foreign) - FOREIGN_SHOWN} more"
                if len(inventory.foreign) > FOREIGN_SHOWN else "")
        notes.append(f"{len(inventory.foreign)} file(s) in the upstream manifest are not handled "
                     "by this migration (tiny-trellis supports Claude Code and Codex only) and "
                     "were left in place; they may depend on the archived upstream scripts, so "
                     f"review them (listed in MIGRATION.md): {shown}{more}")
    if unlisted:
        notes.append(f"{len(unlisted)} file(s) named trellis* are not in the upstream manifest "
                     "and were left in place; they are listed in MIGRATION.md for you to review")
    if any(path_key(item) == path_key(".codex/config.toml") for item in inventory.left):
        notes.append(".codex/config.toml was left as is; upstream's `project_doc_fallback_"
                     "filenames` and `[agents] max_depth = 1` do not affect tiny-trellis")
    if inventory.missing:
        notes.append(f"{len(inventory.missing)} file(s) in the upstream manifest were already "
                     "missing")
    if unreadable:
        notes.append(f"{len(unreadable)} upstream task.json file(s) could not be read; they are "
                     "listed by folder name in upstream-tasks.md and were left unchanged: "
                     + "; ".join(unreadable))
    notes.append("spec/, tasks/, and workspace/ stay in place; old journals sit next to "
                 "tiny-trellis's own tiny-journal.md")
    return notes


def _entry_blocks(entries: list) -> list:
    lines = []
    for entry in entries:
        detail = entry["detail"]
        body = (detail if isinstance(detail, str)
                else json.dumps(detail, indent=2, ensure_ascii=False)).rstrip("\r\n")
        fence = "markdown" if isinstance(detail, str) else "json"
        ticks = backtick_fence(body, 3)
        lines += [f"### {entry['summary']}", "", f"{ticks}{fence}", body, ticks, ""]
    return lines


def _report(project: Project, moves: tuple, removed: list, review: list, notes: tuple,
            now: datetime.datetime) -> str:
    lines = ["# Migration from Trellis", "",
             f"tiny-trellis replaced the upstream Trellis installation on {now:%Y-%m-%d %H:%M}. "
             "Nothing was deleted. To undo it, move the files below back to the same "
             "relative paths and put the removed entries back into their files.", "",
             "## Moved into this folder", ""]
    lines += [f"- {project.relative(source)}" for source, _ in moves] or ["- (none)"]
    lines += ["", "## Removed from shared files", ""]
    lines += _entry_blocks(removed) or ["(none)", ""]
    if review:
        lines += ["## Kept for manual review", "",
                  "These hooks mention an upstream script that was archived (or was already "
                  "missing); they were left unchanged and may fail until edited or removed by "
                  "hand.", ""]
        lines += _entry_blocks(review)
    lines += ["## Notes", "", *(f"- {note}" for note in notes), ""]
    return "\n".join(lines)
