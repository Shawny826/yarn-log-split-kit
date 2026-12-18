"""Parsing and classifying upstream Trellis hook commands."""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

PYTHON_PROGRAM = re.compile(r"(python[0-9.]*|py)(\.exe)?")
PYTHON_VALUE_OPTIONS = frozenset(("-X", "-W", "--check-hash-based-pycs"))
SHELL_PUNCTUATION = frozenset(";&|()<>")
CONTROL_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t", "\u2028": "\\u2028", "\u2029": "\\u2029"}
WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:/")
WINDOWS_NATIVE_PREFIX = re.compile(r"([A-Za-z]:\\|\\\\)")
PROJECT_DIR_PREFIXES = (
    "$CLAUDE_PROJECT_DIR/",
    "${CLAUDE_PROJECT_DIR}/",
    "%CLAUDE_PROJECT_DIR%/",
)
BASH_ESCAPED_CHARS = " \t'\"`();&|<>#$*?[]{}!~"
ESCAPE_PLACEHOLDERS = {ch: chr(0xE000 + ord(ch)) for ch in BASH_ESCAPED_CHARS}
RESTORE_ESCAPES = str.maketrans({placeholder: ch for ch, placeholder in ESCAPE_PLACEHOLDERS.items()})
WORD_DELIMITERS = ";|&()<>"
WINDOWS_WORD_STOP = ";|&<>"
WINDOWS_PROTECTED_CHARS = "()[]{}'\"#$*?!~`"


def path_key(path: str) -> str:
    """Canonical comparison key for POSIX-style project paths (case-folded on Windows)."""
    return path.lower() if os.name == "nt" else path


def single_line(text: str) -> str:
    """Replace control and line-separator characters with visible escapes."""
    return "".join(
        CONTROL_ESCAPES.get(ch, f"\\x{ord(ch):02x}" if ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F else ch)
        for ch in text
    )


def backtick_fence(text: str, minimum: int = 1) -> str:
    """Return a backtick run longer than any contiguous backtick run in text."""
    longest = max((len(match.group(0)) for match in re.finditer(r"`+", text)), default=0)
    return "`" * max(minimum, longest + 1)


def format_command_code(handler: dict) -> str:
    """Format a hook handler's command (shell or exec form) as a single-line CommonMark code span."""
    command = handler.get("command") or ""
    args = handler.get("args")
    if isinstance(args, list):
        raw = " ".join(part for part in (str(command), *(str(arg) for arg in args)) if part)
    else:
        raw = str(command)
    safe = single_line(raw)
    ticks = backtick_fence(safe, 1)
    pad = " " if (safe.startswith("`") or safe.endswith("`")
                  or (safe.startswith(" ") and safe.endswith(" ") and safe.strip())) else ""
    return f"{ticks}{pad}{safe}{pad}{ticks}"


def _strip_base(script_parts: list, norm_script: list, base: Path) -> str | None:
    base_parts = base.as_posix().rstrip("/").split("/")
    if base_parts == [""]:
        return "/".join(script_parts[1:]) if len(script_parts) > 1 and script_parts[1] != "" else None
    norm_base = [os.path.normcase(part) for part in base_parts]
    if len(script_parts) > len(base_parts) and norm_script[:len(base_parts)] == norm_base:
        return "/".join(script_parts[len(base_parts):])
    return None


def _relative_to_root(script: str, root: Path) -> str | None:
    script_parts = script.split("/")
    norm_script = [os.path.normcase(part) for part in script_parts]
    matched = _strip_base(script_parts, norm_script, root)
    if matched is not None:
        return matched
    resolved = root.resolve()
    return None if resolved == root else _strip_base(script_parts, norm_script, resolved)


def _resolve_script(token: str, root: Path) -> str | None:
    script = token.strip("\"'").replace("\\", "/")
    if not script or ".." in script.split("/"):
        return None
    for prefix in PROJECT_DIR_PREFIXES:
        if script.startswith(prefix):
            script = script[len(prefix):]
            break
    else:
        if script.startswith("/") or WINDOWS_DRIVE.match(script):
            script = _relative_to_root(script, root)
            if script is None:
                return None
    while script.startswith("./"):
        script = script[2:]
    if not script or script.startswith(("$", "~", "%")):
        return None
    return script


def _matched_owned(token: str, owned: set, root: Path) -> str | None:
    rel = _resolve_script(token, root)
    if rel is None:
        return None
    if rel in owned:
        return rel
    if os.name == "nt":
        key = path_key(rel)
        for path in owned:
            if path_key(path) == key:
                return path
    return None


def _consume_windows_word(command: str, start: int, out: list) -> int:
    i, n = start, len(command)
    while i < n:
        ch = command[i]
        if ch.isspace() or ch in WINDOWS_WORD_STOP:
            break
        out.append(ESCAPE_PLACEHOLDERS[ch] if ch in WINDOWS_PROTECTED_CHARS else ch)
        i += 1
    return i


def _preprocess_command(command: str) -> str:
    """Strip Bash comments starting a word and protect Bash-escaped chars outside quotes."""
    out = []
    quote = None
    at_word_start = True
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if quote is not None:
            out.append(ch)
            if ch == quote:
                quote = None
                at_word_start = False
            i += 1
        elif at_word_start and WINDOWS_NATIVE_PREFIX.match(command, i):
            i = _consume_windows_word(command, i, out)
            at_word_start = False
        elif ch == "#" and at_word_start:
            while i < n and command[i] != "\n":
                i += 1
        elif ch == "\\" and i + 1 < n and command[i + 1] == "\n":
            i += 2
        elif ch == "\\" and i + 2 < n and command[i + 1:i + 3] == "\r\n":
            i += 3
        elif ch == "\n":
            out.append(";")
            at_word_start = True
            i += 1
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
            at_word_start = False
            i += 1
        elif ch == "\\" and i + 1 < n and command[i + 1] in ESCAPE_PLACEHOLDERS:
            out.append(ESCAPE_PLACEHOLDERS[command[i + 1]])
            at_word_start = False
            i += 2
        else:
            out.append(ch)
            at_word_start = ch.isspace() or ch in WORD_DELIMITERS
            i += 1
    return "".join(out)


def _tokenize_raw(prepared: str) -> list:
    lexer = shlex.shlex(prepared, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.escape = ""  # keep Windows backslashes
    lexer.commenters = ""
    return list(lexer)


def _tokenize(prepared: str) -> list:
    return [token.translate(RESTORE_ESCAPES) for token in _tokenize_raw(prepared)]


def _has_shell_composition(raw_tokens: list) -> bool:
    return any(
        (token and all(ch in SHELL_PUNCTUATION for ch in token))
        or "`" in token
        or "$(" in token
        for token in raw_tokens
    )


def _program_name(token: str) -> str:
    return token.strip("\"'").replace("\\", "/").rsplit("/", 1)[-1].lower()


def _is_python(token: str) -> bool:
    return bool(PYTHON_PROGRAM.fullmatch(_program_name(token)))


def _short_option_step(token: str) -> int | None:
    """For a single-dash option token (not '-' or '--*'), return tokens to skip or None."""
    flags = token[1:]
    if flags and flags[0].isdigit():
        return 1
    for idx, ch in enumerate(flags):
        if ch in ("c", "m"):
            return None
        if ch in ("X", "W"):
            return 1 if idx + 1 < len(flags) else 2
    return 1


def _script_token(tokens: list) -> str | None:
    is_py_launcher = _program_name(tokens[0]) in ("py", "py.exe")
    i, n = 1, len(tokens)
    while i < n:
        token = tokens[i]
        if token == "--":
            return tokens[i + 1] if i + 1 < n else None
        if token == "-":
            return None
        if is_py_launcher and token.startswith(("-V:", "-v:")):
            i += 1
            continue
        if token in PYTHON_VALUE_OPTIONS:
            i += 2
            continue
        if token.startswith("--"):
            i += 1
            continue
        if token.startswith("-"):
            step = _short_option_step(token)
            if step is None:
                return None
            i += step
            continue
        return token
    return None


def _direct_call_script(tokens: list, owned: set, root: Path) -> str | None:
    if len(tokens) < 2 or not _is_python(tokens[0]):
        return None
    script_token = _script_token(tokens)
    return None if script_token is None else _matched_owned(script_token, owned, root)


def _mentions_owned(tokens: list, raw_texts: list, owned: set, root: Path) -> bool:
    if any(_matched_owned(token, owned, root) is not None for token in tokens):
        return True
    owned_keys = [path_key(path) for path in owned]
    for text in raw_texts:
        norm = path_key(text.replace("\\", "/"))
        if any(key in norm for key in owned_keys):
            return True
    return False


def command_kind(entry: object, owned: set, root: Path) -> tuple:
    """Return (kind, matched_script): "upstream" for a direct Python call to an owned script,
    "review" for any other entry that mentions an owned script, and "other" otherwise."""
    if not isinstance(entry, dict):
        return "other", None
    command = entry.get("command")
    if not isinstance(command, str) or not command.strip():
        return "other", None
    args = entry.get("args")
    if isinstance(args, list):
        if all(isinstance(arg, str) for arg in args):
            script = _direct_call_script([command, *args], owned, root)
            if script is not None:
                return "upstream", script
        strings = [command, *(arg for arg in args if isinstance(arg, str))]
        return ("review", None) if _mentions_owned(strings, strings, owned, root) else ("other", None)
    prepared = _preprocess_command(command)
    restored_raw = prepared.translate(RESTORE_ESCAPES)
    try:
        raw_tokens = _tokenize_raw(prepared)
    except ValueError:
        mentioned = _mentions_owned([], [restored_raw, command], owned, root)
        return ("review", None) if mentioned else ("other", None)
    tokens = [token.translate(RESTORE_ESCAPES) for token in raw_tokens]
    if tokens and not _has_shell_composition(raw_tokens):
        script = _direct_call_script(tokens, owned, root)
        if script is not None:
            return "upstream", script
    mentioned = _mentions_owned(tokens, [restored_raw, command], owned, root)
    return ("review", None) if mentioned else ("other", None)
