"""The tiny-trellis skills, written for each platform from one source per skill.

Each source SKILL.md has only `name` and `description` in its frontmatter, the
fields all platforms read. Skills the user starts by hand are marked per platform:
Claude Code and DeepSeek Harness with `disable-model-invocation: true` in the
frontmatter (its description then stays out of context), and Codex with
`policy.allow_implicit_invocation: false` in agents/openai.yaml. Antigravity and
the generic base read `.agents/skills/*/SKILL.md` directly.
"""
from __future__ import annotations

from pathlib import Path

from .errors import TinyError
from .files import read_exact

SOURCE = Path(__file__).resolve().parent / "assets" / "skills"
USER_ONLY = ("tt-digest", "tt-bootstrap", "tt-grillme", "tt-status")
CLAUDE_USER_ONLY_LINE = "disable-model-invocation: true\n"
DSH_USER_ONLY_LINE = CLAUDE_USER_ONLY_LINE
CODEX_USER_ONLY_POLICY = "policy:\n  allow_implicit_invocation: false\n"


def skill_names() -> list:
    return sorted(path.parent.name for path in SOURCE.glob("*/SKILL.md"))


def claude_skills() -> dict:
    """Relative path -> content for .claude/skills/."""
    return _frontmatter_marked_skills(".claude", CLAUDE_USER_ONLY_LINE)


def dsh_skills() -> dict:
    """Relative path -> content for .dsh/skills/ (rank 100 in DeepSeek Harness)."""
    return _frontmatter_marked_skills(".dsh", DSH_USER_ONLY_LINE)


def _frontmatter_marked_skills(root_dir: str, user_only_line: str) -> dict:
    files = {}
    for name in skill_names():
        text = _source(name)
        if name in USER_ONLY:
            text = _add_frontmatter_line(text, user_only_line, name)
        files[Path(root_dir, "skills", name, "SKILL.md")] = text
    return files


def agents_skills(with_codex_policy: bool = False) -> dict:
    """Relative path -> content for .agents/skills/ (shared by Codex, Antigravity, and generic)."""
    files = {}
    for name in skill_names():
        folder = Path(".agents", "skills", name)
        files[folder / "SKILL.md"] = _source(name)
        if with_codex_policy and name in USER_ONLY:
            files[folder / "agents" / "openai.yaml"] = CODEX_USER_ONLY_POLICY
    return files


def codex_skills() -> dict:
    """Relative path -> content for .agents/skills/ with Codex's user-only policy files."""
    return agents_skills(with_codex_policy=True)


def _source(name: str) -> str:
    return read_exact(SOURCE / name / "SKILL.md").replace("\r\n", "\n")


def _add_frontmatter_line(text: str, line: str, name: str) -> str:
    if not text.startswith("---\n"):
        raise TinyError(f"skill {name} has no frontmatter on its first line")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise TinyError(f"skill {name} has an unterminated frontmatter")
    return text[:end + 1] + line + text[end + 1:]
