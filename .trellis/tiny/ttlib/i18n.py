"""Lightweight en/zh UI language selection for human-facing CLI and status output.

Model-facing prompts, skills, and hook messages stay in English; human-facing
CLI wizards, dashboards, and UI status bars/cards use `tr(en, zh)`.
"""
from __future__ import annotations

import ctypes
import locale
import os
import sys

LANGUAGES = ("en", "zh")
_LANG_CHINESE_PRIMARY = 0x04
_current: str | None = None


def set_lang(lang: str | None) -> str:
    """Pin the active UI language for this process (or None to re-detect)."""
    global _current
    if lang is None:
        _current = None
        return get_lang()
    normalized = _normalize(lang)
    if normalized is None:
        raise ValueError(f"unsupported language: {lang!r} (expected 'en' or 'zh')")
    _current = normalized
    return _current


def get_lang() -> str:
    """Return 'en' or 'zh', caching the detected environment default."""
    global _current
    if _current is None:
        _current = resolve_lang()
    return _current


def resolve_lang(explicit: str | None = None, env: dict | None = None) -> str:
    """Resolve 'en' or 'zh' from explicit flag -> TT_LANG -> POSIX locale -> OS UI language."""
    if explicit is not None:
        parsed = _normalize(explicit)
        if parsed is not None:
            return parsed
    environ = os.environ if env is None else env
    tt_lang = _normalize(environ.get("TT_LANG", ""))
    if tt_lang is not None:
        return tt_lang
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = environ.get(key, "").strip()
        if value:
            return "zh" if _is_chinese_tag(value) else "en"
    if env is None and sys.platform == "win32" and _windows_ui_is_chinese():
        return "zh"
    if env is None:
        try:
            loc = locale.getlocale()[0] or ""
        except Exception:
            loc = ""
        if _is_chinese_tag(loc):
            return "zh"
    return "en"


def tr(en: str, zh: str, **kwargs: object) -> str:
    """Return the active language's template, formatted with kwargs if given."""
    template = zh if get_lang() == "zh" else en
    return template.format(**kwargs) if kwargs else template


def _normalize(value: str) -> str | None:
    clean = value.strip().lower().replace("_", "-")
    if clean in ("en", "english") or clean.startswith("en-"):
        return "en"
    if clean in ("zh", "cn", "chinese") or clean.startswith("zh-"):
        return "zh"
    return None


def _is_chinese_tag(value: str) -> bool:
    clean = value.strip().lower()
    return clean.startswith("zh") or "chinese" in clean


def _windows_ui_is_chinese() -> bool:
    try:
        lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        return (int(lang_id) & 0x3FF) == _LANG_CHINESE_PRIMARY
    except Exception:
        return False
