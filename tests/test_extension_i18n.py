from pathlib import Path
import json
import subprocess

import pytest


ROOT = Path(__file__).resolve().parent.parent
I18N_JS = ROOT / "extension" / "src" / "shared" / "i18n.js"
POPUP_HTML = ROOT / "extension" / "src" / "popup" / "popup.html"
POPUP_JS = ROOT / "extension" / "src" / "popup" / "popup.js"
OPTIONS_HTML = ROOT / "extension" / "src" / "options" / "options.html"
OPTIONS_JS = ROOT / "extension" / "src" / "options" / "options.js"
BRIDGE_HTML = ROOT / "bridge" / "static" / "index.html"
BRIDGE_JS = ROOT / "bridge" / "static" / "app.js"


@pytest.mark.parametrize(
    "js_path",
    [I18N_JS, POPUP_JS, OPTIONS_JS, BRIDGE_JS],
    ids=["i18n.js", "popup.js", "options.js", "app.js"],
)
def test_js_syntax_with_node_check(js_path: Path):
    res = subprocess.run(
        ["node", "--check", str(js_path)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"node --check failed for {js_path}: {res.stderr}"


def test_i18n_module_api_and_locales():
    script = f"""
    const i18n = require({json.dumps(str(I18N_JS))});
    const langs = i18n.getAvailableLanguages();
    const enKeys = Object.keys(i18n.LOCALES.en);
    const zhKeys = Object.keys(i18n.LOCALES.zh);
    const missingInZh = enKeys.filter((k) => !zhKeys.includes(k));
    const missingInEn = zhKeys.filter((k) => !enKeys.includes(k));

    i18n.setLanguage('en');
    const enScan = i18n.t('popup.scanNow');
    const enStats = i18n.t('popup.statsLine', {{ today: 3, total: 10 }});

    i18n.setLanguage('zh');
    const zhScan = i18n.t('popup.scanNow');

    // Register a partial locale and verify fallback: LOCALES[lang][key] -> LOCALES.en[key] -> key
    i18n.registerLocale('fr', {{ 'popup.scanNow': 'Analyser' }});
    const langsAfter = i18n.getAvailableLanguages();
    i18n.setLanguage('fr');
    const frScan = i18n.t('popup.scanNow');
    const frFallbackEn = i18n.t('popup.settings');
    const missingKey = i18n.t('nonexistent.key');

    console.log(JSON.stringify({{
      hasGlobal: !!globalThis.GWBI18n,
      hasRegisterLocale: typeof i18n.registerLocale === 'function',
      hasApplyI18n: typeof i18n.applyI18n === 'function',
      hasLoadSave: typeof i18n.loadLanguage === 'function' && typeof i18n.saveLanguage === 'function',
      langs,
      langsAfter,
      missingInZh,
      missingInEn,
      enScan,
      enStats,
      zhScan,
      frScan,
      frFallbackEn,
      missingKey,
    }}));
    """
    res = subprocess.run(
        ["node", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(res.stdout)
    assert data["hasGlobal"] is True
    assert data["hasRegisterLocale"] is True
    assert data["hasApplyI18n"] is True
    assert data["hasLoadSave"] is True
    assert "en" in data["langs"] and "zh" in data["langs"]
    assert "fr" in data["langsAfter"]
    assert data["missingInZh"] == []
    assert data["missingInEn"] == []
    assert data["enScan"] == "Scan Now"
    assert data["enStats"] == "Today 3 · Total 10"
    assert data["zhScan"] == "立即扫描"
    assert data["frScan"] == "Analyser"
    assert data["frFallbackEn"] == "设置"
    assert data["missingKey"] == "nonexistent.key"


def test_html_pages_load_shared_i18n_and_default_english():
    popup_text = POPUP_HTML.read_text(encoding="utf-8")
    assert '<html lang="en">' in popup_text
    assert '<script src="../shared/i18n.js"></script>' in popup_text
    assert 'id="langSelect"' in popup_text

    options_text = OPTIONS_HTML.read_text(encoding="utf-8")
    assert '<html lang="en">' in options_text
    assert '<script src="../shared/i18n.js"></script>' in options_text
    assert 'id="langSelect"' in options_text


def test_companion_web_ui_defaults_to_zh_with_en_toggle():
    bridge_html = BRIDGE_HTML.read_text(encoding="utf-8")
    assert '<html lang="en">' in bridge_html
    assert "<title>Gemini Web Bridge</title>" in bridge_html

    bridge_js = BRIDGE_JS.read_text(encoding="utf-8")
    assert "let lang = localStorage.getItem('gwb_lang') || 'zh';" in bridge_js
    assert "if (!I18N[lang]) lang = 'zh';" in bridge_js
