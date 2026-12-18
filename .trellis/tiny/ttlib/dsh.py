"""DeepSeek Harness (dsh >= 0.2.2-rc.5) paths, bundle discovery, and status detection.

DeepSeek Harness loads AGENTS.md via @deepseek-ai/dsh-agent-instructions and
skills from .dsh/skills/ (rank 100) / .agents/skills/ (rank 200) out of the box,
but has no project-local hooks.json auto-discovery. Instead, tiny-trellis ships
a zero-dependency Cordis plugin bundle (@tiny-trellis/dsh-plugin) that users
register in DeepSeek Harness without tiny-trellis modifying $DSH_HOME.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .files import read_optional
from .i18n import tr
from .project import Project

DSH_PLUGIN_PACKAGE = "@tiny-trellis/dsh-plugin"
DSH_PLUGIN_DIR_NAME = "dsh-plugin"
PACKAGE_DIR = Path(__file__).resolve().parent
ASSETS_PLUGIN_DIR = PACKAGE_DIR / "assets" / DSH_PLUGIN_DIR_NAME


@dataclass(frozen=True)
class DshPluginStatus:
    home: Path
    installed_globally: bool
    installed_profiles: tuple
    available_profiles: tuple

    @property
    def is_installed(self) -> bool:
        return self.installed_globally or bool(self.installed_profiles)


def dsh_home() -> Path:
    """Resolve $DSH_HOME or ~/.dsh, matching @deepseek-ai/dsh-home-paths."""
    raw = os.environ.get("DSH_HOME", "").strip()
    if raw:
        return Path(os.path.expanduser(raw)).resolve()
    return (Path.home() / ".dsh").resolve()


def dsh_plugin_dir(project: Project | None = None) -> Path:
    """Locate the ready-to-install @tiny-trellis/dsh-plugin bundle directory.

    Resolution order:
    1. Installed CLI home (`<home>/dsh-plugin/` beside `ttlib/`, e.g. `tt install` or `--home-dir`).
    2. Source checkout (`src/ttlib/assets/dsh-plugin/`, e.g. `tt install --dev` or `./bin/tt`).
    3. When running from a project-local `.trellis/tiny/tt.py`: prefer global `<TT_HOME>/dsh-plugin/`
       if present, otherwise fall back to `.trellis/tiny/ttlib/assets/dsh-plugin/`.
    """
    sibling_bundle = PACKAGE_DIR.parent / DSH_PLUGIN_DIR_NAME
    if (sibling_bundle / "package.json").is_file():
        return sibling_bundle

    is_project_copy = (
        (project is not None and _is_within(ASSETS_PLUGIN_DIR, project.tool))
        or (PACKAGE_DIR.parent / "config.json").is_file()
    )
    if not is_project_copy and (ASSETS_PLUGIN_DIR / "package.json").is_file():
        return ASSETS_PLUGIN_DIR

    global_bundle = _tt_home_dir() / DSH_PLUGIN_DIR_NAME
    if (global_bundle / "package.json").is_file():
        return global_bundle

    if project is not None:
        project_bundle = project.tool / "ttlib" / "assets" / DSH_PLUGIN_DIR_NAME
        if (project_bundle / "package.json").is_file():
            return project_bundle

    return ASSETS_PLUGIN_DIR


def dsh_plugin_status(home: Path | None = None) -> DshPluginStatus:
    """Inspect $DSH_HOME read-only to see if @tiny-trellis/dsh-plugin is registered."""
    root = (home or dsh_home()).resolve()
    installed_globally = _patch_references_plugin(root / "cordis.patch.yml")
    installed_profiles = []
    available_profiles = []
    profiles_dir = root / "profiles"
    if profiles_dir.is_dir():
        try:
            entries = sorted(profiles_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            entries = []
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            available_profiles.append(entry.name)
            if _profile_has_plugin(entry):
                installed_profiles.append(entry.name)
    return DshPluginStatus(
        home=root,
        installed_globally=installed_globally,
        installed_profiles=tuple(installed_profiles),
        available_profiles=tuple(available_profiles),
    )


def dsh_status_hint(plugin_dir: Path) -> str:
    """Single-line status dashboard hint when @tiny-trellis/dsh-plugin is not mounted."""
    bundle = plugin_dir.as_posix()
    return tr(
        "Hint:     DeepSeek Harness plugin not registered; add {bundle} in "
        "Plugins -> Add plugin, or run `dsh plugin --profile web add \"{bundle}\"`.",
        "提示：    本机 DeepSeek Harness 尚未挂载 tiny-trellis 插件；请在 "
        "Plugins -> Add plugin 选择 {bundle}，或运行 `dsh plugin --profile web add \"{bundle}\"`。",
        bundle=bundle,
    )


def dsh_next_steps(plugin_dir: Path, status: DshPluginStatus) -> list:
    """Post-init guidance lines for DeepSeek Harness."""
    bundle = plugin_dir.as_posix()
    overlay = (plugin_dir / "overlay.patch.yml").as_posix()
    if status.is_installed:
        where_en, where_zh = _describe_mount(status)
        return [
            tr(
                "DeepSeek Harness plugin ({pkg}) is already registered ({where}).",
                "本机 DeepSeek Harness 已挂载 {pkg} 插件（{where}）。",
                pkg=DSH_PLUGIN_PACKAGE,
                where=tr(where_en, where_zh),
            )
        ]
    return [
        tr(
            "DeepSeek Harness lifecycle plugin ({pkg}) is ready at: {bundle}",
            "DeepSeek Harness 生命周期插件（{pkg}）已就绪：{bundle}",
            pkg=DSH_PLUGIN_PACKAGE,
            bundle=bundle,
        ),
        tr(
            "  - Desktop / Web UI: Plugins -> Add plugin -> select {bundle}",
            "  - Desktop / Web 界面：Plugins -> Add plugin -> 选择目录 {bundle}",
            bundle=bundle,
        ),
        tr(
            "  - CLI profile:      dsh plugin --profile web add \"{bundle}\"",
            "  - CLI 安装到配置：  dsh plugin --profile web add \"{bundle}\"",
            bundle=bundle,
        ),
        tr(
            "  - One-off trial:    dsh web --patch \"{overlay}\"",
            "  - 零安装临时试用：  dsh web --patch \"{overlay}\"",
            overlay=overlay,
        ),
    ]


def _describe_mount(status: DshPluginStatus) -> tuple:
    parts_en = []
    parts_zh = []
    if status.installed_globally:
        parts_en.append("home cordis.patch.yml")
        parts_zh.append("全局 cordis.patch.yml")
    if status.installed_profiles:
        joined = ", ".join(status.installed_profiles)
        parts_en.append(f"profiles: {joined}")
        parts_zh.append(f"profile: {joined}")
    return "; ".join(parts_en), "；".join(parts_zh)


def _tt_home_dir() -> Path:
    env_home = os.environ.get("TT_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".tiny-trellis").resolve()


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _read_external_optional(path: Path) -> str | None:
    """Read an external `$DSH_HOME` file defensively; never crash on locks, permissions, or bad encoding."""
    try:
        return read_optional(path)
    except (OSError, UnicodeDecodeError):
        return None


def _profile_has_plugin(profile_dir: Path) -> bool:
    manifest_text = _read_external_optional(profile_dir / "package.json")
    if manifest_text is not None:
        try:
            data = json.loads(manifest_text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            dsh_meta = data.get("dsh")
            profile_meta = dsh_meta.get("profile") if isinstance(dsh_meta, dict) else None
            bundles = profile_meta.get("bundles") if isinstance(profile_meta, dict) else None
            if isinstance(bundles, list) and DSH_PLUGIN_PACKAGE in bundles:
                return True
    return _patch_references_plugin(profile_dir / "cordis.patch.yml")


def _patch_references_plugin(path: Path) -> bool:
    text = _read_external_optional(path)
    if text is None:
        return False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        code = _strip_yaml_comment(stripped)
        normalized = code.replace("\\", "/")
        if DSH_PLUGIN_PACKAGE in normalized or f"{DSH_PLUGIN_DIR_NAME}/index.js" in normalized:
            return True
    return False


def _strip_yaml_comment(line: str) -> str:
    in_single = False
    in_double = False
    for index, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if index == 0 or line[index - 1].isspace():
                return line[:index]
    return line
