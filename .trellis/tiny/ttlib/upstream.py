"""Reading an upstream Trellis installation: its manifest and its parts of shared files.

Upstream records every file its init/update wrote in .trellis/.template-hashes.json
(schema version 2). Its spec/, tasks/, and workspace/ are user data and are not in
the manifest. Upstream hook commands have the form `<python> [flags] <script path>`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .errors import TinyError
from .files import read_exact
from .hookcommand import command_kind, path_key

MANIFEST = ".trellis/.template-hashes.json"
UPSTREAM_MARKERS = (MANIFEST, ".trellis/workflow.md", ".trellis/scripts/task.py")
EXTRA_METADATA = (MANIFEST, ".trellis/.version")
CONTENT_PREFIXES = (
    ".trellis/", ".claude/hooks/", ".claude/agents/", ".claude/commands/", ".claude/skills/",
    ".codex/hooks/", ".codex/agents/", ".agents/skills/",
)
KEPT_PREFIXES = (".trellis/spec/", ".trellis/tasks/", ".trellis/workspace/", ".trellis/tiny/",
                 ".trellis/archive/")
CLAUDE_SETTINGS = ".claude/settings.json"
SCRUBBED_JSON = (CLAUDE_SETTINGS, ".codex/hooks.json")
AGENTS_FILE = "AGENTS.md"
LEFT_AS_IS = (".codex/config.toml",)
BLOCK_START = "<!-- TRELLIS:START -->"
BLOCK_END = "<!-- TRELLIS:END -->"
LEFTOVER_FOLDERS = (".claude/agents", ".claude/commands", ".claude/skills", ".claude/hooks",
                    ".codex/agents", ".codex/hooks", ".agents/skills")


@dataclass(frozen=True)
class Inventory:
    moves: list
    scrubbed: list
    left: list
    missing: list
    foreign: list


def is_installed(root: Path) -> bool:
    return any((root / marker).exists() for marker in UPSTREAM_MARKERS)


def manifest_paths(root: Path) -> list:
    path = root / MANIFEST
    if not path.is_file():
        raise TinyError(f"{MANIFEST} is missing, so the files upstream installed are unknown. "
                        "Run `trellis update` with the upstream CLI first, or migrate by hand.")
    try:
        data = json.loads(read_exact(path))
    except json.JSONDecodeError as error:
        raise TinyError(f"{MANIFEST} is not valid JSON ({error})") from error
    if not (isinstance(data, dict) and data.get("__version") == 2
            and isinstance(data.get("hashes"), dict)):
        raise TinyError(f"{MANIFEST} is not in the version 2 format this migration reads. "
                        "Run `trellis update` with the upstream CLI first.")
    paths = sorted(data["hashes"])
    for item in paths:
        pure = PurePosixPath(item)
        if pure.is_absolute() or ".." in pure.parts or "\\" in item:
            raise TinyError(f"{MANIFEST} lists a path outside the project: {item!r}")
        if not item or item == "." or pure.as_posix() != item:
            raise TinyError(f"{MANIFEST} lists a non-canonical path: {item!r}")
    return paths


def is_archivable_path(path: str) -> bool:
    """Whether a manifest path is in the scope this migration archives when present."""
    key = path_key(path)
    excluded = tuple(path_key(p) for p in (*SCRUBBED_JSON, AGENTS_FILE, *LEFT_AS_IS))
    content = tuple(path_key(p) for p in CONTENT_PREFIXES)
    kept = tuple(path_key(p) for p in KEPT_PREFIXES)
    return key not in excluded and key.startswith(content) and not key.startswith(kept)


def owned_paths(paths: list) -> set:
    """Manifest paths this migration archives when present, whether or not they still exist."""
    return {item for item in paths if is_archivable_path(item)}


def classify(root: Path, paths: list) -> Inventory:
    """Sort the manifest. Files this migration does not handle, such as other platforms'
    (foreign), are left in place and reported."""
    moves, scrubbed, left, missing, foreign = [], [], [], [], []
    scrubbed_keys = {path_key(p) for p in (*SCRUBBED_JSON, AGENTS_FILE)}
    left_keys = {path_key(p) for p in LEFT_AS_IS}
    for item in paths:
        key = path_key(item)
        if not (root / item).exists():
            missing.append(item)
        elif key in scrubbed_keys:
            scrubbed.append(item)
        elif key in left_keys:
            left.append(item)
        elif is_archivable_path(item):
            moves.append(item)
        else:
            foreign.append(item)
    move_keys = {path_key(item) for item in moves}
    extras = [item for item in EXTRA_METADATA
              if (root / item).is_file() and path_key(item) not in move_keys]
    return Inventory(moves + extras, scrubbed, left, missing, foreign)


def leftovers(root: Path, manifest: list) -> list:
    """Files named trellis* in the platform folders that the manifest does not list, such as
    skills an older upstream version installed. They are reported, never moved."""
    listed = set(manifest)
    found = []
    for folder in LEFTOVER_FOLDERS:
        base = root / folder
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            relative = path.relative_to(root).as_posix()
            parts = PurePosixPath(relative).parts[len(PurePosixPath(folder).parts):]
            if (path.is_file() and relative not in listed
                    and any(part.lower().startswith("trellis") for part in parts)):
                found.append(relative)
    return sorted(found)


def scrub_hooks(text: str, owned: set, label: str, root: Path) -> tuple:
    """Remove hook handlers (and the status line) that directly run an owned upstream script.

    Returns the new text, a list of (removed_entry, matched_script) pairs, and a list of
    entries kept verbatim for manual review. The text is unchanged when nothing was removed."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise TinyError(f"{label} is not valid JSON ({error}); fix it and run init again") \
            from error
    if not isinstance(data, dict):
        raise TinyError(f"{label} must contain a JSON object")
    removed, review = [], []
    result = dict(data)
    if isinstance(data.get("hooks"), dict):
        hooks, removed, review = _scrub_events(data["hooks"], owned, root)
        result.pop("hooks")
        if hooks:
            result["hooks"] = hooks
    if path_key(label) == path_key(CLAUDE_SETTINGS):
        status = data.get("statusLine")
        status_kind, status_script = command_kind(status, owned, root)
        if status_kind == "upstream":
            result.pop("statusLine")
            removed.append(({"statusLine": status}, status_script))
        elif status_kind == "review":
            review.append({"statusLine": status})
    if not removed:
        return text, [], review
    return json.dumps(result, indent=2, ensure_ascii=False) + "\n", removed, review


def scrub_agents_block(text: str) -> tuple:
    """Remove the TRELLIS:START..END block. Returns the new text and the removed block."""
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() == BLOCK_START]
    ends = [i for i, line in enumerate(lines) if line.strip() == BLOCK_END]
    if not starts and not ends:
        return text, None
    if len(starts) != 1 or len(ends) != 1 or starts[0] > ends[0]:
        raise TinyError(f"AGENTS.md has {len(starts)} TRELLIS:START and {len(ends)} TRELLIS:END "
                        "markers; expected one pair. Fix them by hand and run init again.")
    removed = "".join(lines[starts[0]:ends[0] + 1])
    before, after = lines[:starts[0]], lines[ends[0] + 1:]
    if not "".join(before).strip():
        while after and not after[0].strip():
            after.pop(0)
        before = []
    kept = before + after
    while kept and not kept[-1].strip():
        kept.pop()
    new_text = "".join(kept)
    if new_text and not new_text.endswith(("\n", "\r\n")):
        new_text += "\r\n" if "\r\n" in text else "\n"
    return new_text, removed


def _scrub_events(hooks: dict, owned: set, root: Path) -> tuple:
    kept_events, removed, review = {}, [], []
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            kept_events[event] = groups
            continue
        kept_groups = []
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list):
                kept_groups.append(group)
                continue
            classified = [(h, *command_kind(h, owned, root)) for h in handlers]
            removed += [({"event": event, "matcher": group.get("matcher"), "handler": h}, script)
                        for h, kind, script in classified if kind == "upstream"]
            review += [{"event": event, "matcher": group.get("matcher"), "handler": h}
                       for h, kind, _ in classified if kind == "review"]
            rest = [h for h, kind, _ in classified if kind != "upstream"]
            if rest:
                kept_groups.append({**group, "hooks": rest})
        if kept_groups:
            kept_events[event] = kept_groups
    return kept_events, removed, review
