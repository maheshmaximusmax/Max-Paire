"""Audio device classification, stable matching, and WASAPI loopback discovery."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("max_paire.devices")

FALLBACK_RATES = [48000, 44100, 96000, 88200, 32000, 24000, 22050, 16000]

BT_WORDS = (
    "bluetooth",
    "airpod",
    "buds",
    "tws",
    "jbl",
    "sony",
    "bose",
    "boat",
    "airdopes",
    "noise",
    "oneplus",
    "realme",
    "samsung",
    "galaxy buds",
    "pixel buds",
    "nothing ear",
    "cmf",
    "earbuds",
    "headphone",
    "headset",
    "wireless",
    "neckband",
    "jabra",
    "sennheiser",
    "skullcandy",
    "anker",
    "soundcore",
    "marshall",
    "enco",
    "vivo tws",
    "mi true",
    "redmi",
    "oppo",
    "edifier",
    "boult",
    "truke",
    "ptron",
    "mivi",
    "zebronics",
    "portronics",
    "beats",
    "wh-1000",
    "wf-1000",
    "qc",
    "bt ",
    "(bt)",
    "stereo",
)

BT_GENERIC_WORDS = (
    "speaker",
    "portable",
)

CALL_WORDS = (
    "hands-free",
    "handsfree",
    "ag audio",
    "hfp",
    "hsp",
)

VIRTUAL_WORDS = (
    "virtual",
    "vb-audio",
    "voicemeeter",
    "cable input",
    "cable output",
    "blackhole",
    "steam streaming",
    "nvidia virtual",
    "oculus virtual",
    "steelseries sonar",
    "elgato wave",
    "parsec virtual",
)

WIRED_WORDS = (
    "realtek",
    "conexant",
    "synaptics",
    "intel",
    "amd high definition",
    "high definition audio",
    "usb audio",
    "hdmi",
    "displayport",
    "nvidia high definition",
)

CATEGORY_LABELS = {
    "BT": "Bluetooth",
    "CALL": "Call / Low Quality",
    "VIRTUAL": "Virtual",
    "WIRED": "Speaker / Wired",
    "OTHER": "Audio Output",
}


def classify_device(name: str) -> str:
    """Classify an audio output device name into BT / CALL / VIRTUAL / WIRED / OTHER."""
    low = (name or "").lower()
    if any(w in low for w in CALL_WORDS):
        return "CALL"
    if any(w in low for w in VIRTUAL_WORDS):
        return "VIRTUAL"
    if any(w in low for w in BT_WORDS if w not in BT_GENERIC_WORDS):
        return "BT"
    if any(w in low for w in WIRED_WORDS):
        return "WIRED"
    if any(w in low for w in BT_GENERIC_WORDS):
        return "BT"
    return "OTHER"


def clean_device_name(name: str) -> str:
    """Remove '[Loopback]' markers and collapse extra whitespace for clean UI labels."""
    text = re.sub(r"\s*\[loopback\]\s*", " ", name or "", flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_key(name: str) -> str:
    """Produce a stable case-insensitive matching key across reboots."""
    cleaned = clean_device_name(name).lower()
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned).strip()
    return cleaned


@dataclass(frozen=True)
class AudioDevice:
    index: int
    name: str
    clean_name: str
    max_output_channels: int
    max_input_channels: int
    default_sample_rate: int
    host_api: int
    is_loopback: bool
    is_default: bool
    category: str

    @property
    def key(self) -> str:
        return normalize_key(self.clean_name)

    @property
    def category_label(self) -> str:
        return CATEGORY_LABELS.get(self.category, "Audio Output")

    @property
    def is_hands_free(self) -> bool:
        return self.category == "CALL"

    @classmethod
    def from_raw(
        cls, raw: dict[str, Any], default_index: int | None = None
    ) -> "AudioDevice":
        name = str(raw.get("name", "Unknown Device"))
        cleaned = clean_device_name(name)
        idx = int(raw.get("index", -1))
        return cls(
            index=idx,
            name=name,
            clean_name=cleaned,
            max_output_channels=max(0, int(raw.get("maxOutputChannels", 0))),
            max_input_channels=max(0, int(raw.get("maxInputChannels", 0))),
            default_sample_rate=max(8000, int(float(raw.get("defaultSampleRate", 48000)))),
            host_api=int(raw.get("hostApi", -1)),
            is_loopback=bool(raw.get("isLoopbackDevice", False)),
            is_default=(default_index is not None and idx == default_index),
            category=classify_device(cleaned),
        )


def find_wasapi_host_api(pa: Any, pyaudio_mod: Any) -> dict[str, Any] | None:
    """Return the WASAPI host API info dict if available."""
    try:
        return pa.get_host_api_info_by_type(pyaudio_mod.paWASAPI)
    except Exception:
        pass
    # Fallback: scan host APIs by name
    try:
        for i in range(pa.get_host_api_count()):
            info = pa.get_host_api_info_by_index(i)
            if "wasapi" in str(info.get("name", "")).lower():
                return info
    except Exception:
        pass
    return None


def scan_devices(
    pa: Any,
    pyaudio_mod: Any,
) -> tuple[AudioDevice | None, list[AudioDevice], str | None]:
    """Enumerate WASAPI output devices cleanly, separating default output.

    Returns ``(default_device, all_output_devices, warning_message)``.
    Falls back to the default host API if WASAPI isn't reported cleanly.
    """
    wasapi = find_wasapi_host_api(pa, pyaudio_mod)
    host_idx: int | None = None
    default_out_idx: int | None = None
    warning: str | None = None

    if wasapi is not None:
        host_idx = int(wasapi.get("index", -1))
        raw_def = wasapi.get("defaultOutputDevice", -1)
        if raw_def is not None and int(raw_def) >= 0:
            default_out_idx = int(raw_def)
    else:
        warning = "WASAPI not available — audio loopback may be unavailable on this PC."
        try:
            def_info = pa.get_default_output_device_info()
            default_out_idx = int(def_info.get("index", -1))
            host_idx = int(def_info.get("hostApi", -1))
        except Exception:
            pass

    default_dev: AudioDevice | None = None
    if default_out_idx is not None and default_out_idx >= 0:
        try:
            raw_def_info = pa.get_device_info_by_index(default_out_idx)
            default_dev = AudioDevice.from_raw(raw_def_info, default_index=default_out_idx)
        except Exception:
            logger.debug("Could not read default output device %s", default_out_idx)

    devices: list[AudioDevice] = []
    seen_keys: set[tuple[str, int]] = set()
    try:
        count = int(pa.get_device_count())
    except Exception as exc:
        return default_dev, [], f"Could not query audio devices: {exc}"

    for i in range(count):
        try:
            raw = pa.get_device_info_by_index(i)
        except Exception:
            continue
        if raw.get("isLoopbackDevice", False):
            continue
        if int(raw.get("maxOutputChannels", 0)) <= 0:
            continue
        if host_idx is not None and host_idx >= 0 and int(raw.get("hostApi", -1)) != host_idx:
            continue
        dev = AudioDevice.from_raw(raw, default_index=default_out_idx)
        dedupe = (dev.key, dev.host_api)
        if dedupe in seen_keys:
            continue
        seen_keys.add(dedupe)
        devices.append(dev)

    # Sort: Bluetooth first, then Wired, Other, Virtual, Call last; alphabetical within group
    order = {"BT": 0, "WIRED": 1, "OTHER": 2, "VIRTUAL": 3, "CALL": 4}
    devices.sort(key=lambda d: (0 if d.is_default else 1, order.get(d.category, 5), d.clean_name.lower()))

    return default_dev, devices, warning


def find_loopback_device(
    pa: Any,
    default_dev: AudioDevice | None = None,
) -> dict[str, Any] | None:
    """Find the matching WASAPI loopback device reliably across any Windows locale.

    Strategy:
    1. Official pyaudiowpatch ``get_wasapi_loopback_analogue_by_dict``
    2. Exact cleaned name match among ``get_loopback_device_info_generator()``
    3. Substring/prefix match (handles truncated device names)
    4. Fallback: first available loopback device
    """
    target_raw: dict[str, Any] | None = None
    if default_dev is not None and default_dev.index >= 0:
        try:
            target_raw = pa.get_device_info_by_index(default_dev.index)
        except Exception:
            target_raw = None

    # 1) Official pyaudiowpatch helper
    if target_raw is not None and hasattr(pa, "get_wasapi_loopback_analogue_by_dict"):
        try:
            lb = pa.get_wasapi_loopback_analogue_by_dict(target_raw)
            if lb and int(lb.get("maxInputChannels", 0)) > 0:
                return lb
        except Exception:
            logger.debug("get_wasapi_loopback_analogue_by_dict failed", exc_info=True)

    # Gather all loopback devices
    loopbacks: list[dict[str, Any]] = []
    if hasattr(pa, "get_loopback_device_info_generator"):
        try:
            for lb in pa.get_loopback_device_info_generator():
                if int(lb.get("maxInputChannels", 0)) > 0:
                    loopbacks.append(lb)
        except Exception:
            logger.debug("get_loopback_device_info_generator failed", exc_info=True)

    if not loopbacks:
        try:
            for i in range(int(pa.get_device_count())):
                info = pa.get_device_info_by_index(i)
                if info.get("isLoopbackDevice", False) and int(info.get("maxInputChannels", 0)) > 0:
                    loopbacks.append(info)
        except Exception:
            pass

    if not loopbacks:
        return None

    if default_dev is None:
        return loopbacks[0]

    target_key = default_dev.key
    # 2) Exact normalized name match
    for lb in loopbacks:
        if normalize_key(str(lb.get("name", ""))) == target_key:
            return lb
    # 3) Prefix / substring match (handles Windows 31-char name truncation)
    for lb in loopbacks:
        lb_key = normalize_key(str(lb.get("name", "")))
        if lb_key and target_key and (target_key in lb_key or lb_key in target_key):
            return lb
    # 4) Fallback to first loopback so user still hears something
    logger.warning(
        "No exact loopback match for '%s'; falling back to '%s'",
        default_dev.clean_name,
        loopbacks[0].get("name"),
    )
    return loopbacks[0]


def candidate_rates(preferred_rate: int) -> list[int]:
    """Return deduplicated list of sample rates with preferred rate first."""
    out = [int(preferred_rate)] if preferred_rate >= 8000 else []
    for r in FALLBACK_RATES:
        if r not in out:
            out.append(r)
    return out


def candidate_channels(max_ch: int, preferred_ch: int = 2) -> list[int]:
    """Return safe channel negotiation order (prefers stereo when supported)."""
    out: list[int] = []
    if max_ch >= preferred_ch and preferred_ch >= 1:
        out.append(preferred_ch)
    if max_ch >= 2 and 2 not in out:
        out.append(2)
    if max_ch >= 1 and max_ch not in out:
        out.append(max_ch)
    if max_ch >= 1 and 1 not in out:
        out.append(1)
    return out or [2, 1]


def match_device_by_name(devices: list[AudioDevice], saved_name: str) -> AudioDevice | None:
    """Match a remembered device name to a currently connected AudioDevice."""
    key = normalize_key(saved_name)
    if not key:
        return None
    for d in devices:
        if d.key == key:
            return d
    for d in devices:
        if key in d.key or d.key in key:
            return d
    return None
