"""Persistent settings, paths, and rotating diagnostic logging."""

from __future__ import annotations

import copy
import json
import logging
import os
import sys
import tempfile
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from . import APP_NAME

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "dark",
    "latency_mode": "balanced",  # low | balanced | stable
    "auto_reconnect": True,
    "auto_start_sync": False,
    "remember_devices": True,
    "minimize_to_tray": True,
    "start_with_windows": False,
    "check_updates": True,
    "master_volume": 100,
    "hide_call_devices": True,
    "hide_virtual_devices": True,
    "show_welcome_tips": True,
    # List of {"name": str, "clean_name": str, "volume": int, "muted": bool, "delay_ms": int}
    "saved_devices": [],
}

LATENCY_PRESETS: dict[str, dict[str, Any]] = {
    "low": {
        "label": "Low (~25ms)",
        "chunk_frames": 1024,
        "target_chunks": 3,
        "max_chunks": 10,
        "description": "Best for videos & gaming on strong Bluetooth connections.",
    },
    "balanced": {
        "label": "Balanced (~50ms)",
        "chunk_frames": 2048,
        "target_chunks": 3,
        "max_chunks": 12,
        "description": "Recommended for most earbuds and laptops.",
    },
    "stable": {
        "label": "Stable (~100ms)",
        "chunk_frames": 4096,
        "target_chunks": 4,
        "max_chunks": 14,
        "description": "Smoothest playback on weak Bluetooth or older laptops.",
    },
}


def get_data_dir() -> Path:
    """Return per-user writable data directory (no admin required)."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "MaxPaire"
    return Path.home() / ".local" / "share" / "MaxPaire"


def get_settings_path() -> Path:
    return get_data_dir() / "settings.json"


def get_log_path() -> Path:
    return get_data_dir() / "maxpaire.log"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure UTF-8 rotating file logging safely (never crashes app)."""
    logger = logging.getLogger("max_paire")
    if logger.handlers:
        return logger
    logger.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    try:
        data_dir = get_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(
            get_log_path(),
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
            delay=True,
        )
        fh.setFormatter(formatter)
        logger.addHandler(fh)
    except OSError:
        # Read-only environment fallback — keep running without file log.
        pass

    if getattr(sys, "stderr", None) is not None:
        try:
            sh = logging.StreamHandler(sys.stderr)
            sh.setFormatter(formatter)
            logger.addHandler(sh)
        except Exception:
            pass

    if not logger.handlers:
        logger.addHandler(logging.NullHandler())

    return logger


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """Load settings JSON merged over defaults; survives corrupt or missing files."""
    target = path or get_settings_path()
    data = copy.deepcopy(DEFAULT_SETTINGS)
    try:
        if target.exists():
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if key in DEFAULT_SETTINGS:
                        data[key] = value
                # Validate constrained enums
                if data["theme"] not in ("dark", "light"):
                    data["theme"] = "dark"
                if data["latency_mode"] not in LATENCY_PRESETS:
                    data["latency_mode"] = "balanced"
                if not isinstance(data["saved_devices"], list):
                    data["saved_devices"] = []
                try:
                    data["master_volume"] = max(0, min(150, int(data["master_volume"])))
                except (TypeError, ValueError):
                    data["master_volume"] = 100
    except Exception:
        logging.getLogger("max_paire").warning(
            "Failed to load settings from %s; using defaults.", target, exc_info=True
        )
    return data


def save_settings(settings: dict[str, Any], path: Path | None = None) -> bool:
    """Atomically write settings JSON so power loss never corrupts config."""
    target = path or get_settings_path()
    tmp_path: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(settings, indent=2, ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".settings_", suffix=".tmp", dir=str(target.parent)
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        return True
    except Exception:
        logging.getLogger("max_paire").warning(
            "Failed to save settings for %s to %s", APP_NAME, target, exc_info=True
        )
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        return False
