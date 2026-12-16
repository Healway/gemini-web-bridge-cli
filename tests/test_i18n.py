"""Tests for the modular bridge/i18n package."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bridge import cli as cli_mod
from bridge import features as features_mod
from bridge.i18n import (
    LOCALES,
    available_languages,
    get_language,
    register_locale,
    reset_language,
    set_language,
    t,
)


@pytest.fixture(autouse=True)
def _clean_i18n_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.delenv("GWB_LANG", raising=False)
    monkeypatch.setenv("GEMINI_BRIDGE_ROOT", str(tmp_path))
    reset_language()
    yield
    reset_language()
    LOCALES.pop("es", None)


def test_default_language_is_english() -> None:
    assert get_language() == "en"
    assert "Stop" in t("cmd.exit") or "Exit" in t("cmd.exit")
    assert t("cli.status.connected") == "● Web Bridge"


def test_set_language_zh_and_unknown_fallback() -> None:
    assert set_language("zh") == "zh"
    assert get_language() == "zh"
    assert t("cli.status.connected") == "● 网页桥"
    assert "退出 CLI" in t("cmd.exit")

    # Unknown language falls back to "en"
    assert set_language("xx_unknown") == "en"
    assert get_language() == "en"


def test_env_var_and_config_priority(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"ui": {"language": "zh"}}), encoding="utf-8")

    # 1. config.json fallback
    assert get_language() == "zh"

    # 2. Passed config dict overrides config.json
    assert get_language({"ui": {"language": "en"}}) == "en"

    # 3. Explicit active session language overrides config dict
    set_language("zh")
    assert get_language({"ui": {"language": "en"}}) == "zh"

    # 4. GWB_LANG env var overrides everything
    monkeypatch.setenv("GWB_LANG", "en")
    assert get_language({"ui": {"language": "zh"}}) == "en"


def test_register_locale_extensibility_and_missing_key_fallback() -> None:
    register_locale("es", {"cli.status.connected": "● Puente Web"})
    assert "es" in available_languages()
    set_language("es")
    assert get_language() == "es"

    # Translated key uses "es"
    assert t("cli.status.connected") == "● Puente Web"
    # Missing key in "es" falls back to "en"
    assert t("cli.status.generating") == LOCALES["en"]["cli.status.generating"]
    # Completely unknown key returns key itself
    assert t("nonexistent.i18n.key") == "nonexistent.i18n.key"


def test_t_safe_formatting() -> None:
    assert t("cli.status.quota_cur", lang="en", pct=85) == "Web 85%"
    assert t("cli.status.quota_cur", lang="zh", pct=85) == "网页余 85%"
    # Missing format kwarg should not raise
    raw = t("cli.status.quota_cur", lang="en")
    assert "{pct}" in raw


def test_en_zh_key_parity() -> None:
    en_keys = set(LOCALES["en"].keys())
    zh_keys = set(LOCALES["zh"].keys())
    assert en_keys == zh_keys, f"Missing in zh: {en_keys - zh_keys}; extra in zh: {zh_keys - en_keys}"


def test_dynamic_slash_commands_and_lang_command() -> None:
    set_language("en")
    en_cmds = dict(cli_mod.get_slash_commands())
    assert "/lang" in en_cmds
    assert "language" in en_cmds["/lang"].lower()

    v11_en = dict(features_mod.get_v11_slash_commands())
    assert "autonomous" in v11_en["/goal"].lower()

    set_language("zh")
    zh_cmds = dict(cli_mod.get_slash_commands())
    assert "语言" in zh_cmds["/lang"]
    v11_zh = dict(features_mod.get_v11_slash_commands())
    assert "自主长任务" in v11_zh["/goal"]
