"""Zero-dependency inline TUI prompts using Python's standard library.

Provides an Inquirer-style interactive checkbox multi-select (arrow keys to move,
Space to toggle, `a` to toggle all, `i` to invert, Enter to confirm, Esc/Ctrl+C
to cancel) using Windows console APIs (`msvcrt` + VT mode) or POSIX `termios`/`tty`.
Falls back cleanly whenever the terminal does not support raw-mode ANSI rendering.
"""
from __future__ import annotations

import os
import shutil
import sys
import unicodedata
from dataclasses import dataclass

from .errors import TinyError
from .i18n import tr

# ANSI escape sequences
HIDE_CURSOR = "\x1b[?25l"
SHOW_CURSOR = "\x1b[?25h"
CLEAR_LINE = "\x1b[2K"
CLEAR_TO_END = "\x1b[J"
RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
CYAN = "\x1b[36m"
GREEN = "\x1b[32m"
RED = "\x1b[31m"
YELLOW = "\x1b[33m"

_STD_INPUT_HANDLE = -10
_STD_OUTPUT_HANDLE = -11
_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


@dataclass(frozen=True)
class CheckboxOption:
    value: str
    label: str
    checked: bool = False
    tag: str = ""


class CheckboxState:
    """Pure state machine for an interactive multi-select checkbox list."""

    def __init__(self, options: list, min_selected: int = 1) -> None:
        if not options:
            raise ValueError("options must not be empty")
        self.options = list(options)
        self.min_selected = min_selected
        self.cursor = 0
        self.selected = {opt.value for opt in self.options if opt.checked}
        self.error = ""

    def selected_values(self) -> list:
        """Selected values in menu order."""
        return [opt.value for opt in self.options if opt.value in self.selected]

    def handle_key(self, key: str) -> str | None:
        """Apply one logical key action. Returns 'submit', 'cancel', or None."""
        count = len(self.options)
        if key == "up":
            self.cursor = (self.cursor - 1) % count
            self.error = ""
            return None
        if key == "down":
            self.cursor = (self.cursor + 1) % count
            self.error = ""
            return None
        if key == "toggle":
            value = self.options[self.cursor].value
            if value in self.selected:
                self.selected.remove(value)
            else:
                self.selected.add(value)
            self.error = ""
            return None
        if key == "toggle_all":
            all_values = {opt.value for opt in self.options}
            if self.selected == all_values:
                self.selected.clear()
            else:
                self.selected = set(all_values)
            self.error = ""
            return None
        if key == "invert":
            all_values = {opt.value for opt in self.options}
            self.selected = all_values - self.selected
            self.error = ""
            return None
        if len(key) == 1 and "1" <= key <= "9":
            index = int(key) - 1
            if index < count:
                self.cursor = index
                value = self.options[index].value
                if value in self.selected:
                    self.selected.remove(value)
                else:
                    self.selected.add(value)
                self.error = ""
            return None
        if key == "submit":
            if len(self.selected) < self.min_selected:
                self.error = tr(
                    "Select at least one option.",
                    "请至少选择一项。",
                )
                return None
            return "submit"
        if key == "cancel":
            return "cancel"
        return None


def can_use_tui() -> bool:
    """Return True when stdin/stdout support raw-mode key reading and ANSI redraw."""
    if os.environ.get("TT_PLAIN_PROMPT", "").strip().lower() in ("1", "true", "yes"):
        return False
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    if sys.platform == "win32":
        return _win32_supports_tui()
    if os.environ.get("TERM", "") in ("", "dumb"):
        return False
    try:
        import termios

        termios.tcgetattr(sys.stdin.fileno())
        return True
    except Exception:
        return False


def checkbox_select(
    title: str,
    options: list,
    summary_label: str,
    format_value=None,
    min_selected: int = 1,
    read_key=None,
    stream=None,
    columns: int | None = None,
) -> set:
    """Run an inline interactive checkbox prompt and return the selected values."""
    state = CheckboxState(options, min_selected=min_selected)
    out = stream if stream is not None else sys.stdout
    key_reader = read_key if read_key is not None else _make_key_reader()
    hint = tr(
        "  (↑/↓ move, Space toggle, a toggle all, Enter confirm, Esc cancel)",
        "  （↑/↓ 移动，空格 勾选/取消，a 全选，Enter 确认，Esc 取消）",
    )
    rendered_lines = 0
    restore = _enter_terminal_mode() if read_key is None else (lambda: None)
    try:
        out.write(HIDE_CURSOR)
        out.flush()
        while True:
            cols = columns if columns is not None else _terminal_columns()
            lines = render_checkbox(title, hint, state, cols)
            _draw(out, lines, rendered_lines)
            rendered_lines = len(lines)

            action = state.handle_key(key_reader())
            if action == "submit":
                picked = state.selected_values()
                formatter = format_value or (lambda value: value)
                sep = tr(", ", "、")
                names = sep.join(formatter(v) for v in picked)
                prefix_w = display_width(f"✓ {summary_label} ")
                shown_names = _truncate_width(names, max(8, max(20, cols - 1) - prefix_w))
                summary = f"{GREEN}✓{RESET} {BOLD}{summary_label}{RESET} {CYAN}{shown_names}{RESET}"
                _draw(out, [summary], rendered_lines)
                out.write("\n")
                out.flush()
                return set(picked)
            if action == "cancel":
                _clear_block(out, rendered_lines)
                out.flush()
                raise TinyError(tr("Selection cancelled.", "已取消选择。"))
    except KeyboardInterrupt as error:
        _clear_block(out, rendered_lines)
        out.flush()
        raise TinyError(tr("Selection cancelled.", "已取消选择。")) from error
    finally:
        out.write(SHOW_CURSOR)
        out.flush()
        restore()


def render_checkbox(title: str, hint: str, state: CheckboxState, columns: int) -> list:
    """Render all lines of the checkbox widget, each constrained to <= columns - 1."""
    max_width = max(20, columns - 1)
    lines = [
        f"{CYAN}?{RESET} {BOLD}{_truncate_width(title, max_width - 2)}{RESET}",
        f"{DIM}{_truncate_width(hint, max_width)}{RESET}",
    ]
    for index, opt in enumerate(state.options):
        focused = index == state.cursor
        checked = opt.value in state.selected
        prefix_plain = "> [x] " if focused and checked else (
            "> [ ] " if focused else ("  [x] " if checked else "  [ ] ")
        )
        avail = max(8, max_width - display_width(prefix_plain))
        shown_label, shown_tag = _fit_label_and_tag(opt.label, opt.tag, avail)

        pointer = f"{CYAN}>{RESET}" if focused else " "
        box = f"{GREEN}[x]{RESET}" if checked else f"{DIM}[ ]{RESET}"
        if focused:
            body = f"{CYAN}{BOLD}{shown_label}{RESET}"
            tag_part = f"{YELLOW}{shown_tag}{RESET}" if shown_tag else ""
        else:
            body = shown_label
            tag_part = f"{DIM}{shown_tag}{RESET}" if shown_tag else ""
        lines.append(f"{pointer} {box} {body}{tag_part}")
    if state.error:
        lines.append(f"{RED}  ! {_truncate_width(state.error, max_width - 4)}{RESET}")
    return lines


def display_width(text: str) -> int:
    """Terminal column width for plain text (wide CJK characters count as 2)."""
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def _truncate_width(text: str, max_width: int) -> str:
    if max_width <= 0:
        return ""
    if display_width(text) <= max_width:
        return text
    if max_width == 1:
        return "…"
    budget = max_width - 1
    parts = []
    used = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + w > budget:
            break
        parts.append(ch)
        used += w
    return "".join(parts) + "…"


def _fit_label_and_tag(label: str, tag: str, max_width: int) -> tuple:
    tag_w = display_width(tag)
    if display_width(label) + tag_w <= max_width:
        return label, tag
    if tag and tag_w + 4 <= max_width:
        return _truncate_width(label, max_width - tag_w), tag
    return _truncate_width(label + tag, max_width), ""


def _draw(out, lines: list, prev_count: int) -> None:
    if prev_count > 1:
        out.write(f"\x1b[{prev_count - 1}A")
    if prev_count > 0:
        out.write("\r")
    rendered = "\n".join(f"{CLEAR_LINE}{line}" for line in lines)
    out.write(rendered + CLEAR_TO_END)
    out.flush()


def _clear_block(out, prev_count: int) -> None:
    if prev_count <= 0:
        return
    if prev_count > 1:
        out.write(f"\x1b[{prev_count - 1}A")
    out.write(f"\r{CLEAR_TO_END}")


def _terminal_columns() -> int:
    try:
        return shutil.get_terminal_size((100, 24)).columns
    except OSError:
        return 100


def _win32_supports_tui() -> bool:
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        in_handle = kernel32.GetStdHandle(_STD_INPUT_HANDLE)
        out_handle = kernel32.GetStdHandle(_STD_OUTPUT_HANDLE)
        in_mode = ctypes.c_uint32()
        out_mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(in_handle, ctypes.byref(in_mode)):
            return False
        if not kernel32.GetConsoleMode(out_handle, ctypes.byref(out_mode)):
            return False
        if not (out_mode.value & _ENABLE_VIRTUAL_TERMINAL_PROCESSING):
            if not kernel32.SetConsoleMode(
                out_handle, out_mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING
            ):
                return False
            kernel32.SetConsoleMode(out_handle, out_mode.value)
        return True
    except Exception:
        return False


def _enter_terminal_mode():
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        out_handle = kernel32.GetStdHandle(_STD_OUTPUT_HANDLE)
        original = ctypes.c_uint32()
        if kernel32.GetConsoleMode(out_handle, ctypes.byref(original)):
            kernel32.SetConsoleMode(
                out_handle, original.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING
            )
            return lambda: kernel32.SetConsoleMode(out_handle, original.value)
        return lambda: None

    import termios
    import tty

    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    return lambda: termios.tcsetattr(fd, termios.TCSADRAIN, original)


def _make_key_reader():
    if sys.platform == "win32":
        return _read_key_win32
    return _read_key_posix


def _read_key_win32() -> str:
    import msvcrt

    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):
        code = msvcrt.getwch()
        if code == "H":
            return "up"
        if code == "P":
            return "down"
        return ""
    if ch == "\x1b":
        if msvcrt.kbhit():
            second = msvcrt.getwch()
            if second in ("[", "O") and msvcrt.kbhit():
                third = msvcrt.getwch()
                if third == "A":
                    return "up"
                if third == "B":
                    return "down"
            return ""
        return "cancel"
    return decode_single_char(ch)


def _read_key_posix() -> str:
    import select

    fd = sys.stdin.fileno()
    raw = os.read(fd, 1)
    if not raw:
        return "cancel"
    ch = raw.decode("utf-8", "ignore")
    if ch == "\x1b":
        ready, _, _ = select.select([fd], [], [], 0.05)
        if not ready:
            return "cancel"
        second = os.read(fd, 1).decode("utf-8", "ignore")
        if second in ("[", "O"):
            ready, _, _ = select.select([fd], [], [], 0.05)
            if ready:
                third = os.read(fd, 1).decode("utf-8", "ignore")
                if third == "A":
                    return "up"
                if third == "B":
                    return "down"
        return ""
    return decode_single_char(ch)


def decode_single_char(ch: str) -> str:
    """Map a single non-escape character to a logical CheckboxState key."""
    if ch in ("\r", "\n"):
        return "submit"
    if ch == " ":
        return "toggle"
    if ch == "\x03":
        return "cancel"
    if ch in ("k", "K"):
        return "up"
    if ch in ("j", "J"):
        return "down"
    if ch in ("a", "A"):
        return "toggle_all"
    if ch in ("i", "I"):
        return "invert"
    if len(ch) == 1 and "1" <= ch <= "9":
        return ch
    return ""
