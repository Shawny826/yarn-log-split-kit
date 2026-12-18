"""The init command: install tiny-trellis into a project, or upgrade an installation.

A project without .trellis/tiny/config.json gets a fresh install; a project with
one is upgraded to this version; update does the same but refuses a project
without one. Every file's new content is computed before anything is written, so
a problem found in any file stops init with no changes. An upstream Trellis
installation is migrated first, after the user confirms in a terminal, or
without asking when --migrate or --yes is given.
"""
from __future__ import annotations

import datetime
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from . import __version__
from .checks import discover
from .dsh import dsh_home, dsh_next_steps, dsh_plugin_dir, dsh_plugin_status
from .environment import detect_interpreter, detect_shell
from .errors import TinyError
from .files import read_exact, read_optional, write_exact
from .hookconfig import (antigravity_spec, claude_groups, codex_groups,
                         merge_antigravity_hooks, merge_hooks,
                         strip_antigravity_hooks, strip_hooks)
from .i18n import tr
from .managed import IMPORT_LINE, NESTED_IMPORT_LINE, apply_block, with_import, without_import
from .migrate import MigrationPlan, apply_migration, describe, plan_migration, require_clean_tree
from .ownership import (OwnershipPlan, UpdateOptions, apply_owned, compare_versions, load_config,
                        load_manifest, plan_owned, remove_empty_parents, write_records)
from .project import Project, find_project, git
from .skills import agents_skills, claude_skills, dsh_skills
from .snapshot import take_snapshot
from .state import load_baseline, load_state, record_baseline
from .tui import CheckboxOption, can_use_tui, checkbox_select
from .upstream import is_installed

PACKAGE_DIR = Path(__file__).resolve().parent
ASSETS = PACKAGE_DIR / "assets"
NATIVE_PLATFORMS = ("claude", "codex", "antigravity", "dsh")
PLATFORMS = (*NATIVE_PLATFORMS, "generic")
PLATFORM_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "dsh": "DeepSeek Harness",
    "generic": "Generic",
}
PLATFORM_LABELS_ZH = {
    "claude": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "dsh": "DeepSeek Harness",
    "generic": "通用底座 (AGENTS.md + .agents/skills)",
}
TOOL_GITIGNORE = ".runtime/\n.backup-*/\n__pycache__/\n"
HOOK_EXCLUDES = {
    "claude": ("/.claude/settings.local.json", Path(".claude") / "settings.local.json"),
    "codex": ("/.codex/hooks.json", Path(".codex") / "hooks.json"),
    "antigravity": ("/.agents/hooks.json", Path(".agents") / "hooks.json"),
}


@dataclass(frozen=True)
class Write:
    path: Path
    content: str


@dataclass(frozen=True)
class InitOptions:
    platforms: set
    dry_run: bool = False
    migrate: bool = False
    force: bool = False
    keep: bool = False
    allow_downgrade: bool = False
    yes: bool = False
    prompt_platforms: bool = True


@dataclass(frozen=True)
class InitPlan:
    project: Project
    installed: str | None
    previous_platforms: set
    platforms: set
    migration: MigrationPlan | None
    ownership: OwnershipPlan
    writes: list
    removals: list
    read: object


def init(start: Path, options: InitOptions) -> int:
    project = _ensure_ready_repo(start, options)
    plan = _plan(project, options)
    ask = plan.migration is not None and not (options.migrate or options.yes) and not options.dry_run
    _report(plan, options.dry_run or ask)
    if options.dry_run:
        return 0
    if ask and not _confirm_migration():
        print(tr("Nothing was changed.", "未做任何修改。"))
        return 1
    clean_before = _matches_baseline(project)
    now = datetime.datetime.now()
    if plan.migration is not None:
        apply_migration(plan.migration)
    backup = apply_owned(project, plan.ownership, now)
    for write in plan.writes:
        write_exact(write.path, write.content)
    for path in plan.removals:
        if path.is_file():
            path.unlink()
            remove_empty_parents(project, path.parent)
    if clean_before is not False:
        record_baseline(project, load_state(project), take_snapshot(project.root))
    _print_next_steps(plan, backup)
    return 0


def update(start: Path, options: InitOptions) -> int:
    """init for a project that already has tiny-trellis; anything else is refused."""
    try:
        project = find_project(start)
    except TinyError as error:
        raise TinyError(
            tr(
                "not a Git repository ({detail}); run `tt init` to set up a project",
                "当前目录不是 Git 仓库（{detail}）；请运行 `tt init` 初始化项目",
                detail=error,
            )
        ) from error
    if load_config(project) is None:
        raise TinyError(
            tr(
                "tiny-trellis is not installed here, so there is nothing to update; run "
                "`tt init` to install it (init also migrates an upstream Trellis setup)",
                "当前项目尚未安装 tiny-trellis，无法执行 update；请运行 `tt init` 进行安装"
                "（如已有上游 Trellis 也会自动引导迁移）",
            )
        )
    return init(start, replace(options, prompt_platforms=False))


def detect_platforms(root: Path) -> set:
    """Platforms detected on this machine or already present in the repository."""
    if "TT_DETECTED_PLATFORMS" in os.environ:
        raw = os.environ["TT_DETECTED_PLATFORMS"]
        picked = {item.strip().lower() for item in raw.split(",") if item.strip()}
        return picked & set(PLATFORMS)
    found = set()
    if shutil.which("claude") or (root / ".claude").exists():
        found.add("claude")
    if shutil.which("codex") or (root / ".codex").exists():
        found.add("codex")
    if (
        shutil.which("agy")
        or os.environ.get("ANTIGRAVITY_CLI")
        or (root / ".agents" / "hooks.json").exists()
    ):
        found.add("antigravity")
    if (
        shutil.which("dsh")
        or os.environ.get("DSH_HOME", "").strip()
        or os.environ.get("DSH_PROFILE", "").strip()
        or (root / ".dsh").exists()
        or (dsh_home() / "profiles").is_dir()
    ):
        found.add("dsh")
    return found


def platform_label(name: str, localized: bool = False) -> str:
    if localized:
        return tr(PLATFORM_LABELS.get(name, name), PLATFORM_LABELS_ZH.get(name, name))
    return PLATFORM_LABELS.get(name, name)


def _ensure_ready_repo(start: Path, options: InitOptions) -> Project:
    """Ensure `start` is inside a Git repository with user.name and at least one commit."""
    interactive = _is_interactive() and not options.yes and not options.dry_run
    try:
        project = find_project(start)
    except TinyError:
        if options.dry_run:
            raise TinyError(
                tr(
                    "{path} is not a Git repository. Run `git init` and make an initial commit "
                    "before `--dry-run`.",
                    "{path} 还不是 Git 仓库。请先运行 `git init` 并完成首次提交后再使用 `--dry-run`。",
                    path=start,
                )
            ) from None
        if not options.yes and not (
            interactive
            and _ask_yes_no(
                tr(
                    "No Git repository found in {path}. Run `git init` here now? [Y/n] ",
                    "在 {path} 未检测到 Git 仓库。是否立即在此执行 `git init`？[Y/n] ",
                    path=start,
                ),
                default=True,
            )
        ):
            raise TinyError(
                tr(
                    "{path} is not a Git repository. Run `git init` first, or run `tt init --yes` "
                    "to initialize Git and an empty commit automatically.",
                    "{path} 不是 Git 仓库。请先执行 `git init`，或运行 `tt init --yes` 自动初始化。",
                    path=start,
                )
            ) from None
        _run_git_init(start)
        project = find_project(start)
    _ensure_git_identity(project, options, interactive)
    _ensure_head_commit(project, options, interactive)
    return project


def _run_git_init(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(["git", "init", "-q"], cwd=folder, capture_output=True, text=True)
    if completed.returncode != 0:
        raise TinyError(f"git init failed: {completed.stderr.strip()}")
    print(tr("Initialized empty Git repository in {path}.", "已在 {path} 初始化 Git 仓库。", path=folder))


def _ensure_git_identity(project: Project, options: InitOptions, interactive: bool) -> None:
    """Check git user.name upfront so `finish` does not fail later."""
    try:
        name = git(project.root, "config", "user.name").strip()
    except TinyError:
        name = ""
    if name or options.dry_run:
        return
    if interactive:
        entered = _prompt_line(
            tr(
                "Git user.name is not set (used for the change journal). Enter a name for this repo: ",
                "尚未配置 Git user.name（用于变更日志归档）。请输入当前仓库使用的开发者名称：",
            )
        )
        if entered:
            git(project.root, "config", "user.name", entered)
            _ensure_git_email_if_missing(project, entered)
            return
    if options.yes:
        fallback = os.environ.get("USER") or os.environ.get("USERNAME") or "developer"
        git(project.root, "config", "user.name", fallback)
        _ensure_git_email_if_missing(project, fallback)
        return
    raise TinyError(
        tr(
            "git user.name is not set; run `git config user.name \"Your Name\"` before `tt init`.",
            "尚未设置 git user.name；请先运行 `git config user.name \"你的名字\"` 再执行 `tt init`。",
        )
    )


def _ensure_git_email_if_missing(project: Project, name: str) -> None:
    try:
        email = git(project.root, "config", "user.email").strip()
    except TinyError:
        email = ""
    if not email:
        slug = "".join(ch for ch in name.lower() if ch.isalnum()) or "developer"
        git(project.root, "config", "user.email", f"{slug}@localhost")


def _ensure_head_commit(project: Project, options: InitOptions, interactive: bool) -> None:
    try:
        git(project.root, "rev-parse", "--verify", "HEAD")
        return
    except TinyError:
        pass
    if options.dry_run:
        raise TinyError(
            tr(
                "This Git repository has no commits yet. Make an initial commit before `--dry-run`.",
                "当前 Git 仓库还没有任何提交记录。请先创建初始提交后再使用 `--dry-run`。",
            )
        )
    if options.yes or (
        interactive
        and _ask_yes_no(
            tr(
                "This repository has no commits yet. Create an initial empty commit now? [Y/n] ",
                "当前仓库还没有任何提交记录。是否立即创建一笔初始空提交以建立基线？[Y/n] ",
            ),
            default=True,
        )
    ):
        _ensure_git_email_if_missing(project, "developer")
        git(project.root, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty",
            "-m", "chore: initial commit")
        print(tr("Created initial empty commit.", "已创建初始空提交。"))
        return
    raise TinyError(
        tr(
            "This Git repository has no commits yet. Create an initial commit "
            "(for example `git commit --allow-empty -m \"initial\"`) or run `tt init --yes`.",
            "当前 Git 仓库还没有任何提交。请先创建一笔提交（如 `git commit --allow-empty -m \"initial\"`），"
            "或运行 `tt init --yes` 自动完成。",
        )
    )


def _plan(project: Project, options: InitOptions) -> InitPlan:
    config = load_config(project)
    if (
        config is not None
        and compare_versions(config["version"], __version__) > 0
        and not options.allow_downgrade
    ):
        raise TinyError(
            f"this project was set up by tiny-trellis {config['version']}, which is "
            f"newer than this tt ({__version__}). Update tiny-trellis, or run init "
            "--allow-downgrade."
        )
    previous_platforms = set(config["platforms"]) if config is not None else set()
    platforms = _resolve_platforms(project, config, options)
    removed = previous_platforms - platforms
    migration = _migration_plan(project, options.migrate)
    if migration is not None and not options.dry_run:
        require_clean_tree(project)
    local = {"interpreter": detect_interpreter(), "shell": detect_shell()}
    read = migration.reader() if migration is not None else read_optional
    owned, merged, removals = plan_writes(project, platforms, local, read, removed=removed)
    manifest = load_manifest(project)
    held = _copy_records(project, manifest)
    rest = {path: value for path, value in manifest.items() if path not in held}
    ownership = plan_owned(project, owned, rest, UpdateOptions(options.force, options.keep), read)
    ownership.manifest.update(held)
    records = write_records(project, __version__, platforms, ownership.manifest)
    merged += [Write(path, text) for path, text in records]
    writes = ownership.writes + [write for write in merged if read(write.path) != write.content]
    installed = config["version"] if config is not None else None
    return InitPlan(
        project,
        installed,
        previous_platforms,
        platforms,
        migration,
        ownership,
        writes,
        removals,
        read,
    )


def plan_writes(
    project: Project,
    platforms: set,
    local: dict,
    read=read_optional,
    removed: set | None = None,
) -> tuple:
    """(owned, merged, removals): files written whole, edited in place, or removed when emptied."""
    owned = [*_tool_files(project), Write(project.tool / ".gitignore", TOOL_GITIGNORE)]
    merged = []
    removals = []
    index = project.spec / "index.md"
    if read(index) is None:
        merged.append(Write(index, _asset("spec-index.md")))
    agents = project.root / "AGENTS.md"
    merged.append(Write(agents, apply_block(read(agents), _asset("agents-block.md"))))
    with_stop = bool(discover(project))
    if platforms & {"codex", "antigravity", "generic"}:
        owned += [
            Write(project.root / path, text)
            for path, text in agents_skills(with_codex_policy="codex" in platforms).items()
        ]
    if "claude" in platforms:
        claude_md, import_line = _claude_md(project, read)
        settings = project.root / ".claude" / "settings.local.json"
        groups = claude_groups(local["interpreter"], with_stop)
        merged.append(Write(claude_md, with_import(read(claude_md), import_line)))
        merged.append(
            Write(settings, merge_hooks(read(settings), groups, ".claude/settings.local.json"))
        )
        owned.append(
            Write(project.root / ".claude/agents/tiny_trellis_reviewer.md", _asset("reviewer.md"))
        )
        owned += [Write(project.root / path, text) for path, text in claude_skills().items()]
    if "codex" in platforms:
        hooks = project.root / ".codex" / "hooks.json"
        groups = codex_groups(local["interpreter"], project.root, with_stop)
        merged.append(Write(hooks, merge_hooks(read(hooks), groups, ".codex/hooks.json")))
        owned.append(
            Write(project.root / ".codex/agents/tiny_trellis_reviewer.toml", _asset("reviewer.toml"))
        )
    if "antigravity" in platforms:
        agy_hooks = project.root / ".agents" / "hooks.json"
        spec = antigravity_spec(local["interpreter"], project.root, with_stop)
        merged.append(Write(agy_hooks, merge_antigravity_hooks(read(agy_hooks), spec)))
    if "dsh" in platforms:
        owned += [Write(project.root / path, text) for path, text in dsh_skills().items()]
    removed_platforms = removed or set()
    if "claude" in removed_platforms:
        _plan_hook_cleanup(
            project.root / ".claude" / "settings.local.json",
            read,
            strip_hooks,
            ".claude/settings.local.json",
            merged,
            removals,
        )
        for claude_md, import_line in (
            (project.root / "CLAUDE.md", IMPORT_LINE),
            (project.root / ".claude" / "CLAUDE.md", NESTED_IMPORT_LINE),
        ):
            existing = read(claude_md)
            if existing is not None:
                cleaned = without_import(existing, import_line)
                if cleaned is None:
                    removals.append(claude_md)
                elif cleaned != existing:
                    merged.append(Write(claude_md, cleaned))
    if "codex" in removed_platforms:
        _plan_hook_cleanup(
            project.root / ".codex" / "hooks.json",
            read,
            strip_hooks,
            ".codex/hooks.json",
            merged,
            removals,
        )
    if "antigravity" in removed_platforms:
        _plan_hook_cleanup(
            project.root / ".agents" / "hooks.json",
            read,
            strip_antigravity_hooks,
            ".agents/hooks.json",
            merged,
            removals,
        )
    merged.append(Write(project.runtime / "local.json", json.dumps(local, indent=2) + "\n"))
    merged.append(
        _exclude_write(
            project,
            platforms,
            removed=removed_platforms,
            removals=set(removals),
            read=read,
        )
    )
    return owned, merged, removals


def _plan_hook_cleanup(
    path: Path, read, strip_fn, label: str, merged: list, removals: list
) -> None:
    existing = read(path)
    if existing is None:
        return
    cleaned = strip_fn(existing, label)
    if cleaned is None:
        removals.append(path)
    elif cleaned != existing:
        merged.append(Write(path, cleaned))


def _claude_md(project: Project, read) -> tuple:
    """Where the AGENTS.md import goes, and the import line as seen from there."""
    root = project.root / "CLAUDE.md"
    if read(root) is not None:
        return root, IMPORT_LINE
    return project.root / ".claude" / "CLAUDE.md", NESTED_IMPORT_LINE


def _resolve_platforms(project: Project, config: dict | None, options: InitOptions) -> set:
    if config is not None:
        recorded = set(config["platforms"])
        unknown = recorded - set(PLATFORMS)
        if unknown:
            raise TinyError(f".trellis/tiny/config.json lists unknown platforms: {sorted(unknown)}")
        if options.platforms:
            return recorded | set(options.platforms)
        if options.prompt_platforms and _is_interactive() and not options.yes and not options.dry_run:
            detected = detect_platforms(project.root)
            return _prompt_platforms(detected, recorded=recorded)
        return recorded
    if options.platforms:
        return set(options.platforms)
    detected = detect_platforms(project.root)
    if options.prompt_platforms and _is_interactive() and not options.yes and not options.dry_run:
        return _prompt_platforms(detected)
    return detected or {"claude", "codex"}


def _prompt_platforms(detected: set, recorded: set | None = None) -> set:
    default = (detected or {"generic"}) if recorded is None else ((recorded | detected) or {"generic"})
    menu = (
        ("1", "claude", tr("Claude Code (hooks + reviewer + .claude/skills)",
                           "Claude Code（原生 Hook + 独立审查 + .claude/skills）")),
        ("2", "codex", tr("Codex (hooks + reviewer + .agents/skills)",
                          "Codex（原生 Hook + 独立审查 + .agents/skills）")),
        ("3", "antigravity", tr("Antigravity (.agents/hooks.json + .agents/skills)",
                                "Antigravity（原生 Hook + .agents/skills）")),
        ("4", "dsh", tr("DeepSeek Harness (.dsh/skills + native Cordis plugin bundle)",
                        "DeepSeek Harness（.dsh/skills + 原生 Cordis 插件包）")),
        ("5", "generic", tr("Generic base only (AGENTS.md + .agents/skills for Cursor/Windsurf/etc.)",
                            "仅通用底座（AGENTS.md + .agents/skills，适用 Cursor/Windsurf 等）")),
    )
    if can_use_tui():
        title = (
            tr("Select target platform(s):", "请选择要启用的平台：")
            if recorded is None
            else tr("Select target platform(s) to enable:", "请选择最终要启用的平台：")
        )
        options = [
            CheckboxOption(
                value=code,
                label=desc,
                checked=code in default,
                tag=_platform_tag(code, detected, recorded),
            )
            for _, code, desc in menu
        ]
        return checkbox_select(
            title=title,
            options=options,
            summary_label=tr("Target platforms:", "已选择平台："),
            format_value=lambda code: platform_label(code, localized=True),
        )
    return _prompt_platforms_text(menu, default, detected, recorded)


def _platform_tag(code: str, detected: set, recorded: set | None) -> str:
    if recorded is None:
        return tr(" [detected]", " [本机检测到]") if code in detected else ""
    if code in recorded:
        return tr(" [enabled]", " [已启用]")
    if code in detected:
        return tr(" [detected]", " [本机检测到]")
    return ""


def _prompt_platforms_text(menu: tuple, default: set, detected: set, recorded: set | None) -> set:
    header = (
        tr(
            "Select target platform(s) (comma-separated numbers, or Enter for detected default):",
            "请选择要启用的平台（输入逗号分隔的序号，直接回车使用自动检测项）：",
        )
        if recorded is None
        else tr(
            "Select target platform(s) (comma-separated numbers to add/remove, or Enter for default):",
            "请选择最终要启用的平台（输入逗号分隔的序号增减平台，直接回车使用默认项）：",
        )
    )
    default_names = tr(", ", "、").join(platform_label(p, localized=True) for p in sorted(default))
    print(header)
    for key, code, desc in menu:
        mark = "*" if code in default else " "
        tag = _platform_tag(code, detected, recorded) if recorded is not None else ""
        print(f"  [{mark}] {key}) {desc}{tag}")
    answer = _prompt_line(
        tr(
            f"Choice [default: {default_names}]: ",
            f"选择 [默认：{default_names}]：",
        )
    ).lower()
    if not answer:
        return set(default)
    if answer in ("all", "a"):
        return set(NATIVE_PLATFORMS)
    by_key = {key: code for key, code, _ in menu}
    by_name = {code: code for _, code, _ in menu}
    picked = set()
    for token in answer.replace(" ", ",").split(","):
        if not token:
            continue
        chosen = by_key.get(token) or by_name.get(token)
        if chosen is None:
            raise TinyError(
                tr(
                    "unknown platform selection: {token!r} (expected 1-5 or platform names)",
                    "无法识别的平台选项：{token!r}（请输入 1-5 或平台名称）",
                    token=token,
                )
            )
        picked.add(chosen)
    return picked or set(default)


def _migration_plan(project: Project, migrate: bool) -> MigrationPlan | None:
    upstream = is_installed(project.root)
    if migrate and not upstream:
        raise TinyError("--migrate was given, but no upstream Trellis installation was found")
    if not upstream:
        return None
    return plan_migration(project, datetime.datetime.now(), _asset("spec-index.md"))


def _confirm_migration() -> bool:
    """Ask before migrating. Without a terminal there is no one to ask, so init stops."""
    if not sys.stdin.isatty():
        raise TinyError(
            "found an upstream Trellis installation, and migrating it needs a yes "
            "from a terminal. Run `init --migrate` to migrate without asking, or "
            "`init --dry-run` to preview it."
        )
    try:
        answer = input(
            tr(
                "Migrate from Trellis as listed above, then install tiny-trellis? [y/N] ",
                "是否按上述计划迁移上游 Trellis 并安装 tiny-trellis？[y/N] ",
            )
        )
    except EOFError:
        print(
            tr(
                "\nNo answer was given; run `init --migrate` to migrate without asking.",
                "\n未收到确认输入；如需免交互迁移请运行 `init --migrate`。",
            )
        )
        return False
    return answer.strip().lower() in ("y", "yes")


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _ask_yes_no(prompt: str, default: bool = True) -> bool:
    try:
        answer = input(prompt).strip().lower()
    except EOFError:
        return False
    if not answer:
        return default
    return answer in ("y", "yes")


def _prompt_line(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def _exclude_write(
    project: Project,
    platforms: set,
    removed: set | None = None,
    removals: set | None = None,
    read=read_optional,
) -> Write:
    """Keep the machine-specific hook files out of Git through .git/info/exclude."""
    wanted = [HOOK_EXCLUDES[p][0] for p in ("claude", "codex", "antigravity") if p in platforms]
    drop = set()
    removed_paths = removals or set()
    for platform in removed or set():
        if platform not in HOOK_EXCLUDES:
            continue
        entry, rel_path = HOOK_EXCLUDES[platform]
        hook_path = project.root / rel_path
        if read(hook_path) is None or hook_path in removed_paths:
            drop.add(entry)
    relative = git(project.root, "rev-parse", "--git-path", "info/exclude").strip()
    path = Path(relative) if Path(relative).is_absolute() else project.root / relative
    existing = read(path) or ""
    lines = existing.splitlines(keepends=True)
    kept_lines = [line for line in lines if line.strip() not in drop]
    updated = "".join(kept_lines)
    present = {line.strip() for line in updated.splitlines()}
    missing = [line for line in wanted if line not in present]
    if missing:
        separator = "" if not updated or updated.endswith("\n") else "\n"
        updated = updated + separator + "\n".join(missing) + "\n"
    return Write(path, updated)


def _tool_files(project: Project) -> list:
    """tt.py and a copy of the ttlib package, unless init runs from that very copy."""
    files = [Write(project.tool / "tt.py", _asset("tt.py"))]
    if _runs_from_copy(project):
        return files
    for source in sorted(PACKAGE_DIR.rglob("*")):
        if source.is_file() and "__pycache__" not in source.parts:
            target = project.tool / "ttlib" / source.relative_to(PACKAGE_DIR)
            files.append(Write(target, read_exact(source)))
    return files


def _runs_from_copy(project: Project) -> bool:
    return PACKAGE_DIR == (project.tool / "ttlib").resolve()


def _copy_records(project: Project, manifest: dict) -> dict:
    """Manifest entries of the ttlib copy init is running from."""
    if not _runs_from_copy(project):
        return {}
    prefix = project.relative(project.tool / "ttlib") + "/"
    return {path: value for path, value in manifest.items() if path.startswith(prefix)}


def _matches_baseline(project: Project) -> bool | None:
    state = load_state(project)
    if "last_finish" not in state:
        return None
    return take_snapshot(project.root).key == load_baseline(project, state).key


def _asset(name: str) -> str:
    return read_exact(ASSETS / name).replace("\r\n", "\n")


def _report(plan: InitPlan, dry_run: bool) -> None:
    prefix = "would " if dry_run else ""
    names = " and ".join(platform_label(p) for p in sorted(plan.platforms))
    zh_names = "、".join(platform_label(p, localized=True) for p in sorted(plan.platforms))
    if plan.installed is None:
        print(
            tr(
                f"{prefix}install tiny-trellis {__version__} for {names}",
                f"{'将' if dry_run else ''}为 {zh_names} 安装 tiny-trellis {__version__}",
            )
        )
    elif plan.installed != __version__:
        print(
            tr(
                f"{prefix}upgrade tiny-trellis from {plan.installed} to {__version__} for {names}",
                f"{'将' if dry_run else ''}为 {zh_names} 将 tiny-trellis 从 {plan.installed} 升级到 {__version__}",
            )
        )
    elif plan.previous_platforms != plan.platforms:
        print(
            tr(
                f"{prefix}update tiny-trellis platforms to {names}",
                f"{'将' if dry_run else ''}更新 tiny-trellis 平台配置为 {zh_names}",
            )
        )
    for line in describe(plan.project, plan.migration) if plan.migration is not None else []:
        print(prefix + line)
    ownership = plan.ownership
    for relative in ownership.retired:
        print(
            tr(
                f"{prefix}retire {relative} (no longer used; moved into the backup)",
                f"{'将' if dry_run else ''}退役 {relative}（不再使用，已移入备份目录）",
            )
        )
    for label, zh_label, paths in (
        ("kept as you changed it", "检测到手改，已按你的修改保留", ownership.kept),
        ("not recreated because you deleted it", "因你已删除而不再重建", ownership.user_deleted),
        (
            "no longer used, but left because you changed it",
            "新版本不再使用，但因你手改过而保留在原位",
            ownership.retired_but_changed,
        ),
    ):
        for relative in paths:
            print(tr(f"note: {relative} {label}", f"提示：{relative} {zh_label}"))
    if not plan.writes and not plan.removals and not ownership.retired and plan.migration is None:
        print(tr("Everything is already up to date.", "所有文件均已是最新状态。"))
    for write in plan.writes:
        exists = plan.read(write.path) is not None
        rel = plan.project.relative(write.path)
        verb = "update" if exists else "create"
        zh_verb = "更新" if exists else "新建"
        print(tr(f"{prefix}{verb} {rel}", f"{'将' if dry_run else ''}{zh_verb} {rel}"))
    for path in plan.removals:
        rel = plan.project.relative(path)
        print(tr(f"{prefix}remove {rel}", f"{'将' if dry_run else ''}移除 {rel}"))


def _print_next_steps(plan: InitPlan, backup: Path | None) -> None:
    project = plan.project
    if backup is not None:
        rel_backup = project.relative(backup)
        print(
            tr(
                f"Replaced and retired files were backed up in {rel_backup}/.",
                f"被替换与退役的文件已备份至 {rel_backup}/。",
            )
        )
    if plan.migration is not None:
        rel_archive = project.relative(plan.migration.archive)
        print(
            tr(
                f"Migrated from Trellis. What moved and what was removed is listed in "
                f"{rel_archive}/MIGRATION.md; review `git status` and commit when it looks right.",
                f"已完成上游 Trellis 迁移。归档与移除明细见 {rel_archive}/MIGRATION.md；"
                "请检查 `git status` 并在确认无误后提交。",
            )
        )
    if plan.writes or plan.removals or plan.ownership.retired:
        print(
            tr(
                "Start a new agent session so the hooks, skills, and AGENTS.md block load.",
                "请新开一个 Agent 会话以加载最新的 Hook、技能与 AGENTS.md 受管块。",
            )
        )
    if plan.installed is None:
        print(
            tr(
                "Tip: run `tt status` anytime to inspect active tasks and unrecorded changes, "
                "or start `/tt-bootstrap` in your agent to generate initial specs.",
                "提示：随时可运行 `tt status` 查看任务与未归档改动；已有代码的项目可在会话中启动 "
                "`/tt-bootstrap` 生成首批规范。",
            )
        )
    if "codex" in plan.platforms and plan.writes:
        print(
            tr(
                "Codex skips new or changed hooks until you review and trust them: run /hooks "
                "in Codex.",
                "Codex 会跳过新增或变更的 Hook，请在 Codex 中运行 /hooks 审查并信任后生效。",
            )
        )
    if "dsh" in plan.platforms:
        plugin_dir = dsh_plugin_dir(project)
        status = dsh_plugin_status()
        if not status.is_installed or plan.writes:
            for line in dsh_next_steps(plugin_dir, status):
                print(line)
