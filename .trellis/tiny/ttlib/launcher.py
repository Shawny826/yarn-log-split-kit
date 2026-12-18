"""`tt install` and `tt uninstall`: put the `tt` command on this machine's PATH.

By default `tt install` copies `tt.py` and `ttlib/` into `~/.tiny-trellis/` (or
`--home-dir` / `TT_HOME`), so moving or deleting the original git clone never
breaks `tt`. Pass `--dev` when working on tiny-trellis itself to point the
launcher directly at the source checkout instead. Only launchers and home
folders carrying tiny-trellis's own markers are ever overwritten or removed,
and optional PATH updates touch only user-scoped configuration.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

from .errors import TinyError
from .files import read_exact, read_optional, write_exact
from .i18n import tr

MARKER = "tiny-trellis launcher, written by `tt install`"
HOME_MARKER_FILE = ".tt-installed"
PATH_COMMENT = "# added by tiny-trellis"
PACKAGE_DIR = Path(__file__).resolve().parent
SOURCE_SCRIPT = PACKAGE_DIR.parent / "tt.py"
SCRIPTS_PROBE = "import sysconfig; print(sysconfig.get_path('scripts'))"
VERSION_PROBE = "import sys; print(sys.version_info >= (3, 9))"


def install(
    python: str | None,
    bin_dir: str | None,
    dev: bool = False,
    home_dir: str | None = None,
    modify_path: bool | None = None,
) -> int:
    interpreter = _interpreter(python)
    target = Path(bin_dir) if bin_dir else _default_bin_dir(interpreter)
    checkout_script, checkout_pkg = _locate_checkout_source()
    if dev:
        entry_script = checkout_script
    else:
        home = _resolve_home(home_dir)
        entry_script = _copy_runtime(home, checkout_script, checkout_pkg)
    launchers = _launchers(interpreter, entry_script)
    for name in launchers:
        _require_ours_or_absent(target / name)
    target.mkdir(parents=True, exist_ok=True)
    for name, text in launchers.items():
        path = target / name
        write_exact(path, text)
        if not name.endswith(".cmd"):
            path.chmod(0o755)
        print(tr("wrote {path}", "已写入 {path}", path=path))
    mode_note = (
        tr("linked to checkout {script}", "开发链接模式 -> {script}", script=entry_script)
        if dev
        else tr("installed in {home}", "自包含安装于 {home}", home=entry_script.parent)
    )
    print(
        tr(
            "`tt` now runs {script} with {interpreter} ({mode}).",
            "`tt` 已就绪：使用 {interpreter} 运行 {script}（{mode}）。",
            script=entry_script,
            interpreter=interpreter,
            mode=mode_note,
        )
    )
    _handle_path(target, bin_dir=bin_dir, modify_path=modify_path)
    return 0


def uninstall(
    python: str | None,
    bin_dir: str | None,
    home_dir: str | None = None,
) -> int:
    target = Path(bin_dir) if bin_dir else _default_bin_dir(_interpreter(python))
    removed = 0
    for name in ("tt", "tt.cmd"):
        path = target / name
        text = read_optional(path)
        if text is None:
            continue
        if MARKER not in text:
            print(
                tr(
                    "left {path}: it was not written by `tt install`",
                    "保留 {path}：该文件不是由 `tt install` 创建的",
                    path=path,
                )
            )
            continue
        path.unlink()
        removed += 1
        print(tr("removed {path}", "已移除 {path}", path=path))
    home = _resolve_home(home_dir)
    if _remove_home_if_ours(home):
        removed += 1
        print(tr("removed {path}", "已移除 {path}", path=home))
    if removed == 0:
        print(
            tr(
                "no tiny-trellis launcher found in {target}",
                "在 {target} 中未找到 tiny-trellis 启动脚本",
                target=target,
            )
        )
    return 0


def add_to_user_path(target: Path) -> str:
    """Add target to the current user's PATH and return a description of what changed."""
    resolved = str(target.resolve())
    if sys.platform == "win32":
        return _add_windows_user_path(resolved)
    return _add_posix_user_path(resolved, _default_posix_profile())


def _resolve_home(home_dir: str | None) -> Path:
    if home_dir:
        return Path(home_dir).expanduser().resolve()
    env_home = os.environ.get("TT_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".tiny-trellis").resolve()


def _locate_checkout_source() -> tuple:
    """Find (tt.py, ttlib/) from the running checkout, or from cwd if invoked via ~/.tiny-trellis."""
    own_root = SOURCE_SCRIPT.parent.resolve()
    if SOURCE_SCRIPT.is_file() and not (own_root / HOME_MARKER_FILE).is_file():
        return SOURCE_SCRIPT, PACKAGE_DIR
    cwd = Path.cwd().resolve()
    for base in (cwd / "src", cwd):
        candidate_script, candidate_pkg = base / "tt.py", base / "ttlib"
        if (
            candidate_script.is_file()
            and (candidate_pkg / "__init__.py").is_file()
            and not (base / HOME_MARKER_FILE).is_file()
        ):
            return candidate_script, candidate_pkg
    raise TinyError(
        tr(
            "run `tt install` from a tiny-trellis source checkout directory",
            "请在 tiny-trellis 源码仓库目录中运行 `tt install`",
        )
    )


def _copy_runtime(home: Path, source_script: Path, source_pkg: Path) -> Path:
    """Copy tt.py and ttlib/ into home so the installed CLI does not depend on the clone."""
    if home == source_script.parent.resolve():
        raise TinyError(
            tr(
                "--home-dir cannot point at the source checkout itself; use --dev to link to it",
                "--home-dir 不能指向源码目录本身；如需直接链接源码请使用 --dev",
            )
        )
    marker = home / HOME_MARKER_FILE
    if home.exists() and not marker.is_file():
        if any(home.iterdir()):
            raise TinyError(
                tr(
                    "{home} already exists and was not created by `tt install`. "
                    "Pass --home-dir to choose another directory.",
                    "{home} 已存在且不是由 `tt install` 创建的。请通过 --home-dir 指定其他目录。",
                    home=home,
                )
            )
    home.mkdir(parents=True, exist_ok=True)
    write_exact(marker, MARKER + "\n")
    target_script = home / "tt.py"
    write_exact(target_script, read_exact(source_script))
    target_pkg = home / "ttlib"
    if target_pkg.exists():
        shutil.rmtree(target_pkg)
    for source in sorted(source_pkg.rglob("*")):
        if source.is_file() and "__pycache__" not in source.parts:
            write_exact(target_pkg / source.relative_to(source_pkg), read_exact(source))
    _copy_dsh_plugin(home, source_pkg)
    return target_script


def _copy_dsh_plugin(home: Path, source_pkg: Path) -> None:
    """Mirror the DSH Cordis plugin bundle to `<home>/dsh-plugin/` for stable registration."""
    source_plugin = source_pkg / "assets" / "dsh-plugin"
    if not source_plugin.is_dir():
        return
    target_plugin = home / "dsh-plugin"
    if target_plugin.exists():
        shutil.rmtree(target_plugin)
    for source in sorted(source_plugin.rglob("*")):
        if source.is_file():
            write_exact(target_plugin / source.relative_to(source_plugin), read_exact(source))


def _remove_home_if_ours(home: Path) -> bool:
    if not home.is_dir() or (home / ".git").exists():
        return False
    marker = home / HOME_MARKER_FILE
    text = read_optional(marker)
    if text is None or MARKER not in text:
        return False
    shutil.rmtree(home)
    return True


def _handle_path(target: Path, bin_dir: str | None, modify_path: bool | None) -> None:
    if _on_path(target):
        return
    should_add = modify_path
    if should_add is None and bin_dir is None and sys.stdin.isatty() and sys.stdout.isatty():
        prompt = tr(
            "{target} is not on PATH. Add it to your user PATH now? [Y/n] ",
            "{target} 尚未加入 PATH。是否自动写入当前用户的 PATH 环境变量？[Y/n] ",
            target=target,
        )
        try:
            answer = input(prompt).strip().lower()
        except EOFError:
            answer = "n"
        should_add = answer in ("", "y", "yes")
    if should_add:
        where = add_to_user_path(target)
        print(
            tr(
                "Added {target} to user PATH ({where}). Open a new terminal to use `tt`.",
                "已将 {target} 写入用户 PATH（{where}）。请新开一个终端窗口使用 `tt`。",
                target=target,
                where=where,
            )
        )
        return
    print(
        tr(
            "{target} is not on PATH yet. Add it to PATH (or run `tt install --add-path`), "
            "then open a new terminal.",
            "{target} 尚未在 PATH 中。请将其加入 PATH（或运行 `tt install --add-path`），"
            "然后新开终端窗口。",
            target=target,
        )
    )


def _add_windows_user_path(folder: str) -> str:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            current, reg_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, reg_type = "", winreg.REG_EXPAND_SZ
        entries = [item for item in current.split(";") if item.strip()]
        wanted = os.path.normcase(os.path.normpath(folder))
        if not any(os.path.normcase(os.path.normpath(item)) == wanted for item in entries):
            entries.append(folder)
            winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(entries))
            _broadcast_windows_env_change()
    return r"HKCU\Environment\Path"


def _broadcast_windows_env_change() -> None:
    try:
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 1000, None
        )
    except Exception:
        pass


def _default_posix_profile() -> Path:
    shell = os.environ.get("SHELL", "")
    home = Path.home()
    if shell.endswith("zsh"):
        return home / ".zshrc"
    if shell.endswith("bash") and (home / ".bashrc").is_file():
        return home / ".bashrc"
    return home / ".profile"


def _add_posix_user_path(folder: str, profile: Path) -> str:
    existing = read_optional(profile) or ""
    export_line = f'export PATH="$PATH:{folder}"'
    if export_line not in existing:
        separator = "" if not existing or existing.endswith("\n") else "\n"
        write_exact(profile, f"{existing}{separator}{PATH_COMMENT}\n{export_line}\n")
    return str(profile)


def _launchers(interpreter: str, script: Path) -> dict:
    """Launcher scripts by file name. On Windows, tt.cmd serves cmd and PowerShell, and the
    extensionless `tt` serves Git Bash, which does not look for .cmd files."""
    python_posix, script_posix = Path(interpreter).as_posix(), script.as_posix()
    shell = f'#!/bin/sh\n# {MARKER}\nexec "{python_posix}" "{script_posix}" "$@"\n'
    if sys.platform != "win32":
        return {"tt": shell}
    batch = f'@echo off\r\nrem {MARKER}\r\n"{interpreter}" "{script}" %*\r\n'
    return {"tt": shell, "tt.cmd": batch}


def _interpreter(python: str | None) -> str:
    """The running interpreter (the launcher starts it as python3), or the one given."""
    if python is None:
        return sys.executable
    probe = subprocess.run([python, "-c", VERSION_PROBE], capture_output=True, text=True)
    if probe.returncode != 0 or probe.stdout.strip() != "True":
        raise TinyError(
            f"{python} is not a Python 3.9+ interpreter "
            f"(exit {probe.returncode}: {probe.stderr.strip() or probe.stdout.strip()})"
        )
    path = subprocess.run(
        [python, "-c", "import sys; print(sys.executable)"],
        capture_output=True,
        text=True,
        check=True,
    )
    return path.stdout.strip()


def _default_bin_dir(interpreter: str) -> Path:
    """Windows: the interpreter's Scripts folder, where pip puts commands too.
    Elsewhere: ~/.local/bin."""
    if sys.platform != "win32":
        return Path.home() / ".local" / "bin"
    if Path(interpreter) == Path(sys.executable):
        return Path(sysconfig.get_path("scripts"))
    probe = subprocess.run(
        [interpreter, "-c", SCRIPTS_PROBE], capture_output=True, text=True, check=True
    )
    return Path(probe.stdout.strip())


def _require_ours_or_absent(path: Path) -> None:
    text = read_optional(path)
    if text is not None and MARKER not in text:
        raise TinyError(
            f"{path} already exists and was not written by `tt install`. "
            "Remove it, or pass --bin-dir to install somewhere else."
        )


def _on_path(folder: Path) -> bool:
    try:
        wanted = os.path.normcase(str(folder.resolve()))
    except OSError:
        return False
    entries = os.environ.get("PATH", "").split(os.pathsep)
    for entry in entries:
        if not entry:
            continue
        try:
            if os.path.normcase(str(Path(entry).resolve())) == wanted:
                return True
        except OSError:
            continue
    return False
