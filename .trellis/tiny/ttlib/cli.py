"""Command-line parsing and dispatch for tt.py."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import traceback
from pathlib import Path

from . import __version__
from .errors import TinyError
from .finish import FinishOptions, finish
from .i18n import LANGUAGES, set_lang, tr
from .install import NATIVE_PLATFORMS, PLATFORMS, InitOptions, init, update
from .journal import format_log
from .launcher import install, uninstall
from .project import Project, open_installed
from .state import ensure_runtime
from .tasks import close_task, format_task_list, new_task
from .turn import check_hook, check_now, format_status, status_bar, status_hook_output

HOOK_FORMATS = ("default", "antigravity")


def build_parser() -> argparse.ArgumentParser:
    lang_parent = argparse.ArgumentParser(add_help=False)
    lang_parent.add_argument(
        "--lang",
        choices=LANGUAGES,
        default=argparse.SUPPRESS,
        help="UI language for human-facing output (en or zh)",
    )

    parser = argparse.ArgumentParser(prog="tt", description="tiny-trellis project workflow")
    parser.add_argument("--version", action="version", version=f"tiny-trellis {__version__}")
    parser.add_argument(
        "--lang",
        choices=LANGUAGES,
        default=None,
        help="UI language for human-facing output (en or zh; default: TT_LANG or OS locale)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    init_parser = commands.add_parser(
        "init",
        parents=[lang_parent],
        help="install tiny-trellis here, or upgrade the installation to this version",
    )
    _add_setup_arguments(init_parser)
    init_parser.add_argument("--migrate", action="store_true", help=argparse.SUPPRESS)

    _add_setup_arguments(
        commands.add_parser(
            "update",
            parents=[lang_parent],
            help="upgrade the installation here to this version (init, for an installed project only)",
        )
    )

    install_parser = commands.add_parser(
        "install",
        parents=[lang_parent],
        help="put the tt command on this machine's PATH",
    )
    install_parser.add_argument("--python", help="interpreter for tt (default: the one running now)")
    install_parser.add_argument("--bin-dir", help="folder on PATH for the launcher")
    install_parser.add_argument(
        "--home-dir",
        help="where to copy tiny-trellis runtime files (default: ~/.tiny-trellis)",
    )
    install_parser.add_argument(
        "--dev",
        action="store_true",
        help="point `tt` directly at this checkout instead of copying into ~/.tiny-trellis",
    )
    path_group = install_parser.add_mutually_exclusive_group()
    path_group.add_argument(
        "--add-path",
        action="store_true",
        help="add the launcher directory to user PATH without prompting",
    )
    path_group.add_argument(
        "--no-modify-path",
        action="store_true",
        help="do not modify user PATH even if the launcher directory is missing from it",
    )

    uninstall_parser = commands.add_parser(
        "uninstall",
        parents=[lang_parent],
        help="remove the tt command and runtime home that install wrote",
    )
    uninstall_parser.add_argument("--python", help="interpreter for tt (default: the one running now)")
    uninstall_parser.add_argument("--bin-dir", help="folder on PATH for the launcher")
    uninstall_parser.add_argument("--home-dir", help="runtime directory written by `tt install`")

    status_parser = commands.add_parser(
        "status",
        parents=[lang_parent],
        help="show project workflow status",
    )
    status_mode = status_parser.add_mutually_exclusive_group()
    status_mode.add_argument("--hook", action="store_true", help="read hook input from stdin")
    status_mode.add_argument("--bar", action="store_true", help="print compact one-line status bar")
    status_parser.add_argument(
        "--format",
        dest="hook_format",
        choices=HOOK_FORMATS,
        default="default",
        help="hook output format",
    )

    check_parser = commands.add_parser(
        "check",
        parents=[lang_parent],
        help="run project checks",
    )
    check_parser.add_argument("--hook", action="store_true", help="read hook input from stdin")
    check_parser.add_argument(
        "--format",
        dest="hook_format",
        choices=HOOK_FORMATS,
        default="default",
        help="hook output format",
    )

    finish_parser = commands.add_parser(
        "finish",
        parents=[lang_parent],
        help="check, verify, and record a change",
    )
    finish_parser.add_argument("--reason", required=True, help="one sentence: why the change")
    verify = finish_parser.add_mutually_exclusive_group(required=True)
    verify.add_argument("--verify", help="command that shows the change works")
    verify.add_argument("--no-verify", dest="no_verify", help="why nothing can be run")
    finish_parser.add_argument("--review", required=True, choices=("self", "independent"))
    finish_parser.add_argument("--task", help="task file name (active or closed), when more than one task applies")

    task_parser = commands.add_parser(
        "task",
        parents=[lang_parent],
        help="cross-session task files",
    )
    task_commands = task_parser.add_subparsers(dest="task_command", required=True)
    new_p = task_commands.add_parser("new", parents=[lang_parent], help="create a task file")
    new_p.add_argument("title")
    close_p = task_commands.add_parser("close", parents=[lang_parent], help="mark a task closed")
    close_p.add_argument("name")
    list_p = task_commands.add_parser("list", parents=[lang_parent], help="list tasks")
    list_p.add_argument("--all", action="store_true", help="include closed tasks")

    log_parser = commands.add_parser(
        "log",
        parents=[lang_parent],
        help="show recent finish entries from tiny-journal.md",
    )
    log_parser.add_argument(
        "-n",
        "--limit",
        type=int,
        default=5,
        help="number of recent entries to display (default: 5)",
    )
    return parser


def _add_setup_arguments(parser: argparse.ArgumentParser) -> None:
    """The options init and update share."""
    parser.add_argument("--claude", action="store_true", help="set up Claude Code")
    parser.add_argument("--codex", action="store_true", help="set up Codex")
    parser.add_argument("--antigravity", action="store_true", help="set up Antigravity")
    parser.add_argument("--dsh", action="store_true", help="set up DeepSeek Harness (dsh)")
    parser.add_argument(
        "--generic",
        action="store_true",
        help="set up generic AGENTS.md + .agents/skills base only",
    )
    parser.add_argument(
        "--all",
        dest="all_platforms",
        action="store_true",
        help="set up Claude Code, Codex, Antigravity, and DeepSeek Harness",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="accept default choices without interactive prompts",
    )
    parser.add_argument("--dry-run", action="store_true", help="list changes only")
    changed = parser.add_mutually_exclusive_group()
    changed.add_argument(
        "--force",
        action="store_true",
        help="back up tiny-trellis files you changed, then overwrite them",
    )
    changed.add_argument(
        "--keep",
        action="store_true",
        help="leave tiny-trellis files you changed as they are",
    )
    parser.add_argument(
        "--allow-downgrade",
        action="store_true",
        help="install this version over a newer one",
    )


def main(argv: list | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    set_lang(getattr(args, "lang", None))
    if args.command == "check" and args.hook:
        return _guarded_check_hook(args.hook_format)
    if args.command == "status" and args.bar:
        return _safe_status_bar()
    try:
        return _dispatch(args)
    except TinyError as error:
        print(f"tiny-trellis: {error}", file=sys.stderr)
        return 1


def _dispatch(args: argparse.Namespace) -> int:
    if args.command in ("init", "update"):
        platforms = {name for name in PLATFORMS if getattr(args, name, False)}
        if getattr(args, "all_platforms", False):
            platforms |= set(NATIVE_PLATFORMS)
        migrate = getattr(args, "migrate", False)
        options = InitOptions(
            platforms=platforms,
            dry_run=args.dry_run,
            migrate=migrate,
            force=args.force,
            keep=args.keep,
            allow_downgrade=args.allow_downgrade,
            yes=args.yes,
        )
        run = init if args.command == "init" else update
        return run(Path.cwd(), options)
    if args.command == "install":
        modify_path: bool | None = None
        if args.add_path:
            modify_path = True
        elif args.no_modify_path:
            modify_path = False
        return install(
            args.python,
            args.bin_dir,
            dev=args.dev,
            home_dir=args.home_dir,
            modify_path=modify_path,
        )
    if args.command == "uninstall":
        return uninstall(args.python, args.bin_dir, home_dir=args.home_dir)
    if args.command == "status":
        if args.hook:
            project = _hook_project(_read_hook_input())
            ensure_runtime(project)
            print(status_hook_output(project, args.hook_format))
        else:
            project = open_installed(Path.cwd())
            ensure_runtime(project)
            print(format_status(project))
        return 0
    project = open_installed(Path.cwd())
    ensure_runtime(project)
    if args.command == "check":
        return check_now(project)
    if args.command == "finish":
        options = FinishOptions(args.reason, args.verify, args.no_verify, args.review, args.task)
        return finish(project, options)
    if args.command == "log":
        print(format_log(project, limit=args.limit))
        return 0
    return _task(project, args)


def _task(project: Project, args: argparse.Namespace) -> int:
    if args.task_command == "list":
        print(format_task_list(project, include_closed=args.all))
        return 0
    if args.task_command == "new":
        path = new_task(project, args.title, datetime.date.today())
        rel = project.relative(path)
        print(
            tr(
                f"Created {rel}; fill in the goal and acceptance criteria.",
                f"已创建任务文件 {rel}；请补充目标（Goal）与验收标准（Acceptance criteria）。",
            )
        )
    else:
        path = close_task(project, args.name)
        rel = project.relative(path)
        print(tr(f"Closed {rel}.", f"已关闭任务 {rel}。"))
    return 0


def _safe_status_bar() -> int:
    """Never fail loudly in an editor's status bar."""
    try:
        project = open_installed(Path.cwd())
        ensure_runtime(project)
        print(status_bar(project))
    except Exception:
        print(tr("tt | not initialized", "tt | 未初始化"))
    return 0


def _guarded_check_hook(hook_format: str = "default") -> int:
    """A failure of the hook itself blocks the stop once, so a broken check never passes
    silently. If the stop was already continued by a hook and it fails again, the stop is
    let through with a warning instead of looping forever."""
    data: dict = {}
    try:
        raw = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if isinstance(raw, dict):
            data = raw
        validated = _validate_hook_input(raw)
        project = _hook_project(validated)
        ensure_runtime(project)
        return check_hook(project, hook_format=hook_format)
    except Exception:
        details = traceback.format_exc()
        already_continued = (
            data.get("stop_hook_active") is True or data.get("continuationActive") is True
        )
        if already_continued:
            warning = (
                "tiny-trellis: the end-of-turn check failed twice in a row, so this "
                "stop was let through. Fix the check hook:\n" + details
            )
            if hook_format == "antigravity":
                print(json.dumps({"decision": "allow"}))
            else:
                print(json.dumps({"systemMessage": warning}, ensure_ascii=False))
            return 0
        reason = (
            f"{details}\ntiny-trellis: the end-of-turn check could not run, so this stop is "
            "blocked until the problem above is fixed."
        )
        if hook_format == "antigravity":
            print(json.dumps({"decision": "continue", "reason": reason}, ensure_ascii=False))
            return 0
        print(details, file=sys.stderr)
        print(
            "tiny-trellis: the end-of-turn check could not run, so this stop is blocked "
            "until the problem above is fixed.",
            file=sys.stderr,
        )
        return 2


def _read_hook_input() -> dict:
    raw = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    return _validate_hook_input(raw)


def _validate_hook_input(data: object) -> dict:
    if not isinstance(data, dict):
        raise TinyError("hook input on stdin must be a JSON object with a cwd field")
    cwd = data.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return data
    workspaces = data.get("workspacePaths")
    if isinstance(workspaces, list):
        for workspace in workspaces:
            if isinstance(workspace, str) and workspace.strip():
                return {**data, "cwd": workspace}
    raise TinyError("hook input on stdin must be a JSON object with a cwd field")


def _hook_project(data: dict) -> Project:
    return open_installed(Path(os.path.expanduser(data["cwd"])))
