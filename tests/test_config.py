"""Tests for atomic settings persistence and corrupt-file recovery."""

from __future__ import annotations

from max_paire.config import DEFAULT_SETTINGS, load_settings, save_settings


def test_settings_roundtrip_and_unicode(tmp_path):
    path = tmp_path / "settings.json"
    cfg = dict(DEFAULT_SETTINGS)
    cfg["theme"] = "light"
    cfg["latency_mode"] = "stable"
    cfg["master_volume"] = 125
    cfg["saved_devices"] = [
        {"name": "Rahul's AirPods 🎧", "clean_name": "Rahul's AirPods 🎧", "volume": 90, "muted": False, "delay_ms": 40}
    ]
    assert save_settings(cfg, path) is True
    loaded = load_settings(path)
    assert loaded["theme"] == "light"
    assert loaded["latency_mode"] == "stable"
    assert loaded["master_volume"] == 125
    assert loaded["saved_devices"][0]["name"] == "Rahul's AirPods 🎧"


def test_settings_corrupt_json_and_enum_clamping(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{bad json", encoding="utf-8")
    loaded = load_settings(path)
    assert loaded["theme"] == "dark"
    assert loaded["latency_mode"] == "balanced"

    path.write_text('{"theme":"neon","latency_mode":"warp","master_volume":999}', encoding="utf-8")
    loaded2 = load_settings(path)
    assert loaded2["theme"] == "dark"
    assert loaded2["latency_mode"] == "balanced"
    assert loaded2["master_volume"] == 150
