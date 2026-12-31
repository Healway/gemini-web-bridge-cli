"""Shared pytest fixtures isolating bridge state from local config.json overrides."""

from __future__ import annotations

import pytest

from bridge import server as srv


@pytest.fixture(autouse=True)
def _isolate_local_title_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", True)
    monkeypatch.setitem(srv.state.config, "auto_title_timestamp", False)
    monkeypatch.setitem(srv.state.config, "auto_fallback_title_prefix", "")
    srv.state.stamped_conv_ids.clear()
