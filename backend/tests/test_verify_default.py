"""Intensive Fact Verification (agent.verify: background research + answer checks) is off by default, also where the old default was saved; a choice stays."""
import json

import web_backend as wb


def load(tmp_path, monkeypatch, agent):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"agent": agent}))
    monkeypatch.setattr(wb, "SETTINGS_PATH", str(p))
    return wb.Store._load_settings(object.__new__(wb.Store))["agent"]


def test_off_for_new_and_existing_installs_and_a_later_choice_stays(tmp_path, monkeypatch):
    assert load(tmp_path, monkeypatch, {})["verify"] is False
    old = load(tmp_path, monkeypatch, {"verify": True, "_v2": True})
    assert old["verify"] is False
    assert load(tmp_path, monkeypatch, {**old, "verify": True})["verify"] is True
