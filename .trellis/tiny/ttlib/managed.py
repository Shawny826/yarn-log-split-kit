"""Text edits that init makes to files the user also edits: AGENTS.md and CLAUDE.md."""
from __future__ import annotations

from .errors import TinyError

BEGIN_PREFIX = "<!-- tiny-trellis:begin"
END_LINE = "<!-- tiny-trellis:end -->"
IMPORT_LINE = "@AGENTS.md"
NESTED_IMPORT_LINE = "@../AGENTS.md"


def apply_block(existing: str | None, block: str) -> str:
    """Insert or replace the managed block, leaving text outside the markers alone."""
    block = block.replace("\r\n", "\n")
    if not block.endswith("\n"):
        block += "\n"
    if existing is None or not existing.strip():
        return block
    eol = line_ending(existing)
    block = block.replace("\n", eol)
    lines = existing.splitlines(keepends=True)
    begins = [i for i, line in enumerate(lines) if line.strip().startswith(BEGIN_PREFIX)]
    ends = [i for i, line in enumerate(lines) if line.strip() == END_LINE]
    if not begins and not ends:
        return existing.rstrip("\r\n") + eol + eol + block
    if len(begins) == 1 and len(ends) == 1 and begins[0] < ends[0]:
        return "".join(lines[: begins[0]]) + block + "".join(lines[ends[0] + 1:])
    raise TinyError(
        f"AGENTS.md has {len(begins)} begin and {len(ends)} end tiny-trellis markers; "
        "expected one pair. Fix the markers by hand and run init again."
    )


def with_import(existing: str | None, line: str = IMPORT_LINE) -> str:
    """CLAUDE.md content that imports AGENTS.md, so Claude Code reads the managed block.
    `line` is the import as seen from the CLAUDE.md being edited."""
    if existing is None or not existing.strip():
        return line + "\n"
    if any(current.strip() == line for current in existing.splitlines()):
        return existing
    eol = line_ending(existing)
    return line + eol + eol + existing


def without_import(existing: str | None, line: str = IMPORT_LINE) -> str | None:
    """Remove `line` from a CLAUDE.md file. Returns None when nothing else remains."""
    if existing is None:
        return None
    lines = existing.splitlines(keepends=True)
    if not any(current.strip() == line for current in lines):
        return existing
    kept = []
    skip_blank = False
    for current in lines:
        if current.strip() == line:
            skip_blank = True
            continue
        if skip_blank and not current.strip():
            skip_blank = False
            continue
        skip_blank = False
        kept.append(current)
    result = "".join(kept)
    return result if result.strip() else None


def line_ending(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"
