"""Modular internationalization (i18n) support for Gemini Web Bridge CLI.

Language resolution priority:
  1. ``GWB_LANG`` environment variable (if registered)
  2. Explicit active session language set via ``set_language(...)``
  3. ``config["ui"]["language"]`` from the passed ``config`` dict
  4. ``ui.language`` from ``config.json`` in the project root
  5. ``"zh"`` (default)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .en import MESSAGES as EN_MESSAGES
from .zh import MESSAGES as ZH_MESSAGES

LOCALES: Dict[str, Dict[str, str]] = {
    "en": dict(EN_MESSAGES),
    "zh": dict(ZH_MESSAGES),
}

_ACTIVE_LANGUAGE: Optional[str] = None


def register_locale(lang: str, messages: Dict[str, str]) -> str:
    """Register a new locale or extend an existing locale's message table."""
    norm = (lang or "").strip().lower()
    if not norm:
        raise ValueError("Language code must be a non-empty string")
    if norm in LOCALES:
        LOCALES[norm].update(messages)
    else:
        LOCALES[norm] = dict(messages)
    return norm


def available_languages() -> List[str]:
    """Return the list of currently registered language codes."""
    return list(LOCALES.keys())


def _read_config_json_language() -> Optional[str]:
    root = Path(os.environ.get("GEMINI_BRIDGE_ROOT", Path(__file__).resolve().parent.parent.parent))
    cfg_path = root / "config.json"
    if not cfg_path.exists():
        return None
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            ui = data.get("ui")
            if isinstance(ui, dict):
                raw = str(ui.get("language") or "").strip().lower()
                if raw:
                    return raw
    except Exception:
        pass
    return None


def get_language(config: Optional[Dict[str, Any]] = None) -> str:
    """Resolve the active UI language following the configured priority order."""
    env_lang = os.environ.get("GWB_LANG", "").strip().lower()
    if env_lang and env_lang in LOCALES:
        return env_lang

    if _ACTIVE_LANGUAGE and _ACTIVE_LANGUAGE in LOCALES:
        return _ACTIVE_LANGUAGE

    if isinstance(config, dict):
        ui = config.get("ui")
        if isinstance(ui, dict):
            cfg_lang = str(ui.get("language") or "").strip().lower()
            if cfg_lang and cfg_lang in LOCALES:
                return cfg_lang

    file_lang = _read_config_json_language()
    if file_lang and file_lang in LOCALES:
        return file_lang

    return "zh"


def set_language(lang: str) -> str:
    """Set the active session language if registered, otherwise fall back to 'en'."""
    global _ACTIVE_LANGUAGE
    norm = (lang or "").strip().lower()
    if norm in LOCALES:
        _ACTIVE_LANGUAGE = norm
        return norm
    _ACTIVE_LANGUAGE = "en"
    return "en"


def reset_language() -> None:
    """Clear the explicit session language override (primarily for tests)."""
    global _ACTIVE_LANGUAGE
    _ACTIVE_LANGUAGE = None


def t(key: str, *, lang: Optional[str] = None, **kwargs: Any) -> str:
    """Translate ``key`` into the resolved language with safe fallback to ``'en'`` and ``key``."""
    resolved = (lang or "").strip().lower() if lang else get_language()
    if resolved not in LOCALES:
        resolved = "en"

    loc = LOCALES.get(resolved) or {}
    if key in loc:
        msg = loc[key]
    elif key in LOCALES.get("en", {}):
        msg = LOCALES["en"][key]
    else:
        msg = key

    if kwargs:
        try:
            return msg.format(**kwargs)
        except Exception:
            return msg
    return msg


__all__ = [
    "LOCALES",
    "available_languages",
    "get_language",
    "register_locale",
    "reset_language",
    "set_language",
    "t",
]
