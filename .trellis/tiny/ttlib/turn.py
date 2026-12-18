"""Status views, platform hook outputs, and project check runners."""
from __future__ import annotations

import hashlib
import json
import sys

from . import __version__
from .checks import all_passed, describe_failures, discover, run_checks
from .dsh import dsh_plugin_dir, dsh_plugin_status, dsh_status_hint
from .files import read_optional
from .hookconfig import ANTIGRAVITY_HOOK_NAME, MARKER
from .i18n import tr
from .install import platform_label
from .journal import last_entry_summary
from .ownership import load_config
from .project import Project, command_prefix
from .snapshot import changed_files, take_snapshot
from .state import load_baseline, load_state, save_state
from .tasks import active_tasks, list_tasks

MAX_FILES_SHOWN = 5


def status_line(project: Project) -> str:
    """Single-line English status injected into model context on SessionStart."""
    base = load_baseline(project, load_state(project))
    current = take_snapshot(project.root)
    parts = [f"tiny-trellis: run commands as `{command_prefix(project)} <command>`."]
    tasks = active_tasks(project)
    if tasks:
        names = ", ".join(project.relative(path) for path in tasks)
        parts.append(f"Active task: {names}.")
    else:
        parts.append("No active task.")
    if current.key != base.key:
        count = len(changed_files(base, current))
        parts.append(
            f"{count} changed file(s) since the last finish are not recorded; "
            "run `finish` once that work is complete."
        )
    return " ".join(parts)


def status_bar(project: Project) -> str:
    """Compact single-line status for Claude Code's zero-token bottom statusLine."""
    base = load_baseline(project, load_state(project))
    current = take_snapshot(project.root)
    tasks = active_tasks(project)
    if tasks:
        task_part = tr(
            f"task: {tasks[0].stem}",
            f"任务: {tasks[0].stem}",
        )
        if len(tasks) > 1:
            task_part += f" (+{len(tasks) - 1})"
    else:
        task_part = tr("task: none", "任务: 无")
    if current.key != base.key:
        count = len(changed_files(base, current))
        tree_part = tr(f"{count} unrecorded", f"未归档改动: {count}")
    else:
        tree_part = tr("clean", "已同步")
    parts = ["tt", task_part, tree_part]
    checks = discover(project)
    if checks:
        parts.append(tr(f"checks: {len(checks)}", f"检查: {len(checks)}"))
    return " | ".join(parts)


def status_hook_output(project: Project, hook_format: str = "default") -> str:
    if hook_format == "antigravity":
        # Omit systemMessage.metadata (such as user_markdown): Antigravity's
        # ScrubInternalFields panics on non-empty map<string, string> fields
        # ("type mismatch: cannot convert string to message") and drops the
        # entire SessionStart injection.
        payload = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": status_line(project),
                    }
                }
            ]
        }
        return json.dumps(payload, ensure_ascii=False)
    return status_line(project)


def format_status(project: Project) -> str:
    """Human-readable CLI status dashboard (also carries the command prefix for agents)."""
    config = load_config(project)
    version = config["version"] if config else __version__
    platforms = config["platforms"] if config else []
    en_platforms = ", ".join(platform_label(p) for p in platforms) or "unconfigured"
    zh_platforms = "、".join(platform_label(p, localized=True) for p in platforms) or "未配置"

    base = load_baseline(project, load_state(project))
    current = take_snapshot(project.root)
    diff = changed_files(base, current) if current.key != base.key else []
    active = list_tasks(project, include_closed=False)
    checks_count = len(discover(project))
    last_finish = last_entry_summary(project) or tr("none yet", "暂无记录")

    lines = [
        tr(
            f"tiny-trellis {version} (platforms: {en_platforms})",
            f"tiny-trellis {version}（已启用平台：{zh_platforms}）",
        ),
        tr(
            f"Command:  `{command_prefix(project)} <command>`",
            f"命令前缀：`{command_prefix(project)} <command>`",
        ),
    ]
    if active:
        task_items = ", ".join(f"{project.relative(t.path)} ({t.title})" for t in active)
        lines.append(tr(f"Task:     Active: {task_items}", f"当前任务：{task_items}"))
    else:
        lines.append(tr("Task:     No active task.", "当前任务：无进行中任务。"))

    if diff:
        preview = ", ".join(diff[:MAX_FILES_SHOWN])
        if len(diff) > MAX_FILES_SHOWN:
            preview += f" (+{len(diff) - MAX_FILES_SHOWN} more)"
        lines.append(
            tr(
                f"Changes:  {len(diff)} changed file(s) since the last finish are not recorded: {preview}",
                f"工作区：  距上次 finish 有 {len(diff)} 个改动文件未归档：{preview}",
            )
        )
    else:
        lines.append(
            tr(
                "Changes:  Clean (all changes recorded).",
                "工作区：  干净（无未归档改动）。",
            )
        )

    lines.append(
        tr(
            f"Checks:   {checks_count} registered | Last finish: {last_finish}",
            f"项目检查：已登记 {checks_count} 项 | 最近收尾：{last_finish}",
        )
    )
    missing = missing_local_hooks(project, platforms)
    if missing:
        en_missing = ", ".join(platform_label(p) for p in missing)
        zh_missing = "、".join(platform_label(p, localized=True) for p in missing)
        lines.append(
            tr(
                f"Hint:     Local hooks missing for {en_missing}; run `tt init` on this machine.",
                f"提示：    本机尚未生成 {zh_missing} 的本地 Hook，运行 `tt init` 即可补齐。",
            )
        )
    if "dsh" in platforms and not dsh_plugin_status().is_installed:
        lines.append(dsh_status_hint(dsh_plugin_dir(project)))
    return "\n".join(lines)


def missing_local_hooks(project: Project, platforms: list) -> list:
    """Native platforms configured in config.json whose local hook file is absent here."""
    missing = []
    if "claude" in platforms:
        text = read_optional(project.root / ".claude" / "settings.local.json") or ""
        if MARKER not in text:
            missing.append("claude")
    if "codex" in platforms:
        text = read_optional(project.root / ".codex" / "hooks.json") or ""
        if MARKER not in text:
            missing.append("codex")
    if "antigravity" in platforms:
        text = read_optional(project.root / ".agents" / "hooks.json") or ""
        if ANTIGRAVITY_HOOK_NAME not in text or MARKER not in text:
            missing.append("antigravity")
    return missing


def check_now(project: Project) -> int:
    """Run the project checks on the changes since the last finish and print the result."""
    base = load_baseline(project, load_state(project))
    current = take_snapshot(project.root)
    results = run_checks(project, changed_files(base, current))
    if not results:
        print(
            tr(
                "No project checks are registered in .trellis/tiny/checks/.",
                ".trellis/tiny/checks/ 下未登记任何项目检查脚本。",
            )
        )
        return 0
    for result in results:
        print(f"{result.name}: {result.status}")
    if all_passed(results):
        return 0
    print(describe_failures(results), file=sys.stderr)
    return 1


def check_hook(project: Project, hook_format: str = "default") -> int:
    """End-of-turn hook.

    Default (Claude Code / Codex): exit 2 + stderr blocks the stop; exit 0 lets it through.
    Antigravity: JSON `{"decision": "continue"|"allow", ...}` on stdout with exit 0.
    """
    state = load_state(project)
    base = load_baseline(project, state)
    current = take_snapshot(project.root)
    if state.get("last_pass") == current.key or not discover(project):
        if hook_format == "antigravity":
            print(json.dumps({"decision": "allow"}))
        return 0
    results = run_checks(project, changed_files(base, current))
    if all_passed(results):
        passed = {key: value for key, value in state.items() if key != "last_block"}
        save_state(project, {**passed, "last_pass": current.key})
        if hook_format == "antigravity":
            print(json.dumps({"decision": "allow"}))
        return 0
    failures = describe_failures(results)
    block_key = hashlib.sha256(f"{current.key}\0{failures}".encode("utf-8")).hexdigest()
    if state.get("last_block") == block_key:
        warning = (
            "tiny-trellis: the same check failure came back with nothing changed, "
            "so this stop was let through. Unresolved:\n" + failures
        )
        if hook_format == "antigravity":
            print(json.dumps({"decision": "allow"}))
        else:
            print(json.dumps({"systemMessage": warning}, ensure_ascii=False))
        return 0
    save_state(project, {**state, "last_block": block_key})
    reason = (
        "tiny-trellis checks failed for the changes since the last finish:\n"
        f"{failures}\nFix these, then finish the turn again."
    )
    if hook_format == "antigravity":
        print(json.dumps({"decision": "continue", "reason": reason}, ensure_ascii=False))
        return 0
    print(reason, file=sys.stderr)
    return 2
