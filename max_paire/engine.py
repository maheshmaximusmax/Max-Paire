"""Thread-safe multi-device WASAPI audio mirroring engine."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .audio_math import (
    PCMBuffer,
    Resampler,
    apply_gain,
    compute_level,
    convert_channels,
    generate_test_chime,
    int16_to_float32,
    to_int16_pcm,
)
from .config import LATENCY_PRESETS
from .devices import (
    AudioDevice,
    candidate_channels,
    candidate_rates,
    find_loopback_device,
    match_device_by_name,
    scan_devices,
)
from .win_utils import get_system_summary, init_com

logger = logging.getLogger("max_paire.engine")


def load_pyaudio_module() -> tuple[Any | None, str | None]:
    """Import pyaudiowpatch (preferred on Windows) or fallback to pyaudio."""
    try:
        import pyaudiowpatch as pa_mod  # type: ignore[import-not-found]

        return pa_mod, None
    except Exception as exc_wp:
        logger.debug("pyaudiowpatch import failed: %s", exc_wp)
        try:
            import pyaudio as pa_mod  # type: ignore[import-not-found]

            return pa_mod, None
        except Exception as exc_pa:
            return None, f"Audio driver library unavailable ({exc_wp}; fallback: {exc_pa})"


@dataclass
class TargetSlot:
    """State and audio pipeline for a single mirrored output device."""

    device: AudioDevice
    volume: int = 100  # 0..150 (%)
    muted: bool = False
    delay_ms: int = 0  # 0..500 (ms)

    status: str = "ready"  # ready | active | reconnecting | error
    error_msg: str = ""
    level: float = 0.0
    stream_rate: int = 48000
    stream_ch: int = 2
    stream_is_float: bool = False

    # Runtime handles (managed exclusively under engine lock)
    stream: Any = field(default=None, repr=False)
    buffer: PCMBuffer | None = field(default=None, repr=False)
    resampler: Resampler = field(default_factory=Resampler, repr=False)
    chime_buf: bytearray = field(default_factory=bytearray, repr=False)
    chime_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    reconnect_fails: int = 0
    next_reconnect_at: float = 0.0
    last_callback_at: float = 0.0

    def queue_chime(self, data: bytes) -> None:
        with self.chime_lock:
            self.chime_buf.extend(data)

    def read_chime(self, nbytes: int) -> bytes:
        with self.chime_lock:
            if not self.chime_buf:
                return b""
            take = min(len(self.chime_buf), nbytes)
            out = bytes(self.chime_buf[:take])
            del self.chime_buf[:take]
            return out

    def to_saved_dict(self) -> dict[str, Any]:
        return {
            "name": self.device.name,
            "clean_name": self.device.clean_name,
            "volume": int(max(0, min(150, self.volume))),
            "muted": bool(self.muted),
            "delay_ms": int(max(0, min(500, self.delay_ms))),
        }


@dataclass
class EngineStatus:
    running: bool
    active_count: int
    total_targets: int
    capture_rate: int
    capture_ch: int
    capture_is_float: bool
    latency_ms: float
    master_level: float
    uptime_sec: float
    default_device_name: str
    default_changed: bool = False
    warning: str = ""


class AudioSyncEngine:
    """Captures Windows default output (WASAPI loopback) and mirrors to N targets."""

    def __init__(self, pa_module: Any | None = None) -> None:
        self._lock = threading.RLock()
        self._stopping = False
        self._running = False
        self._session_start = 0.0

        if pa_module is not None:
            self._pa_mod = pa_module
            self._pa_error: str | None = None
        else:
            self._pa_mod, self._pa_error = load_pyaudio_module()

        self._pa: Any = None
        self._cap_stream: Any = None
        self._cap_rate = 48000
        self._cap_ch = 2
        self._cap_is_float = False
        self._cap_width = 2
        self._cap_device_name = ""
        self._master_level = 0.0
        self._master_volume = 100
        self._master_muted = False
        self._latency_mode = "balanced"
        self._auto_reconnect = True
        self._default_changed = False
        self._last_warning = ""

        self.default_device: AudioDevice | None = None
        self.all_devices: list[AudioDevice] = []
        self.targets: list[TargetSlot] = []
        self._test_lock = threading.Lock()

    # ── Properties ───────────────────────────────────────────────────────
    @property
    def pa_available(self) -> bool:
        return self._pa_mod is not None

    @property
    def pa_error(self) -> str | None:
        return self._pa_error

    @property
    def running(self) -> bool:
        return self._running

    @property
    def latency_mode(self) -> str:
        return self._latency_mode

    @latency_mode.setter
    def latency_mode(self, mode: str) -> None:
        if mode in LATENCY_PRESETS:
            self._latency_mode = mode

    @property
    def master_volume(self) -> int:
        return self._master_volume

    @master_volume.setter
    def master_volume(self, value: int) -> None:
        self._master_volume = max(0, min(150, int(value)))

    @property
    def master_muted(self) -> bool:
        return self._master_muted

    @master_muted.setter
    def master_muted(self, muted: bool) -> None:
        self._master_muted = bool(muted)

    @property
    def auto_reconnect(self) -> bool:
        return self._auto_reconnect

    @auto_reconnect.setter
    def auto_reconnect(self, enabled: bool) -> None:
        self._auto_reconnect = bool(enabled)

    # ── Device scanning ──────────────────────────────────────────────────
    def _ensure_idle_pa(self) -> Any:
        init_com()
        if self._pa is None:
            self._pa = self._pa_mod.PyAudio()
        return self._pa

    def refresh_devices(self) -> tuple[AudioDevice | None, list[AudioDevice], str | None]:
        """Scan WASAPI output devices safely without breaking active playback."""
        if not self.pa_available:
            return None, [], self._pa_error or "Audio engine unavailable."
        with self._lock:
            temp_pa = None
            try:
                if self._running and self._pa is not None:
                    # While active, use a fresh short-lived enumerator so PortAudio
                    # streams on self._pa are never disturbed.
                    init_com()
                    pa = self._pa_mod.PyAudio()
                    temp_pa = pa
                else:
                    # When idle, recreate PyAudio so newly paired Bluetooth devices appear!
                    self._terminate_pa_locked()
                    pa = self._ensure_idle_pa()
                default_dev, devices, warning = scan_devices(pa, self._pa_mod)
                self.default_device = default_dev
                self.all_devices = devices
                if warning:
                    self._last_warning = warning
                return default_dev, list(devices), warning
            except Exception as exc:
                logger.exception("Device scan failed")
                return self.default_device, list(self.all_devices), f"Scan failed: {exc}"
            finally:
                if temp_pa is not None:
                    try:
                        temp_pa.terminate()
                    except Exception:
                        pass

    def _terminate_pa_locked(self) -> None:
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                logger.debug("PyAudio terminate warning", exc_info=True)
            self._pa = None

    # ── Target management ────────────────────────────────────────────────
    def add_target(
        self,
        device: AudioDevice,
        volume: int = 100,
        muted: bool = False,
        delay_ms: int = 0,
    ) -> TargetSlot | None:
        with self._lock:
            if any(t.device.key == device.key for t in self.targets):
                return None
            slot = TargetSlot(
                device=device,
                volume=max(0, min(150, int(volume))),
                muted=bool(muted),
                delay_ms=max(0, min(500, int(delay_ms))),
            )
            self.targets.append(slot)
            if self._running:
                preset = LATENCY_PRESETS[self._latency_mode]
                self._open_target_stream_locked(slot, preset)
            return slot

    def remove_target(self, device_key: str) -> None:
        with self._lock:
            keep: list[TargetSlot] = []
            for slot in self.targets:
                if slot.device.key == device_key:
                    self._close_slot_stream_locked(slot)
                else:
                    keep.append(slot)
            self.targets = keep

    def clear_targets(self) -> None:
        with self._lock:
            for slot in self.targets:
                self._close_slot_stream_locked(slot)
            self.targets.clear()

    def set_target_volume(self, device_key: str, volume: int) -> None:
        with self._lock:
            for slot in self.targets:
                if slot.device.key == device_key:
                    slot.volume = max(0, min(150, int(volume)))
                    return

    def set_target_muted(self, device_key: str, muted: bool) -> None:
        with self._lock:
            for slot in self.targets:
                if slot.device.key == device_key:
                    slot.muted = bool(muted)
                    return

    def set_target_delay(self, device_key: str, delay_ms: int) -> None:
        with self._lock:
            for slot in self.targets:
                if slot.device.key == device_key:
                    slot.delay_ms = max(0, min(500, int(delay_ms)))
                    if slot.buffer is not None:
                        slot.buffer.set_delay_ms(slot.delay_ms)
                    return

    def get_saved_devices(self) -> list[dict[str, Any]]:
        with self._lock:
            return [t.to_saved_dict() for t in self.targets]

    # ── Stream negotiation ───────────────────────────────────────────────
    def _format_candidates(self) -> list[tuple[Any, int, bool]]:
        pa_mod = self._pa_mod
        return [
            (pa_mod.paInt16, 2, False),
            (pa_mod.paFloat32, 4, True),
        ]

    def _open_capture_stream_locked(
        self, loopback: dict[str, Any], chunk_frames: int
    ) -> tuple[Any, int, int, int, bool] | tuple[None, int, int, int, bool]:
        pref_rate = int(float(loopback.get("defaultSampleRate", 48000)))
        max_ch = max(1, int(loopback.get("maxInputChannels", 2)))
        rates = candidate_rates(pref_rate)
        channels = candidate_channels(max_ch, preferred_ch=2)
        formats = self._format_candidates()
        dev_idx = int(loopback["index"])

        for fmt, width, is_float in formats:
            for ch in channels:
                for rate in rates:
                    try:
                        stream = self._pa.open(
                            format=fmt,
                            channels=ch,
                            rate=rate,
                            input=True,
                            input_device_index=dev_idx,
                            frames_per_buffer=chunk_frames,
                            stream_callback=self._capture_callback,
                        )
                        logger.info(
                            "Opened loopback '%s' (%d Hz, %d ch, %s, buf=%d)",
                            loopback.get("name"),
                            rate,
                            ch,
                            "float32" if is_float else "int16",
                            chunk_frames,
                        )
                        return stream, rate, ch, width, is_float
                    except Exception as exc:
                        logger.debug(
                            "Loopback open failed (%s, %dHz, %dch, %s): %s",
                            loopback.get("name"),
                            rate,
                            ch,
                            "f32" if is_float else "i16",
                            exc,
                        )
        return None, pref_rate, max_ch, 2, False

    def _open_target_stream_locked(self, slot: TargetSlot, preset: dict[str, Any]) -> bool:
        chunk_frames = int(preset["chunk_frames"])
        target_chunks = int(preset["target_chunks"])
        max_chunks = int(preset["max_chunks"])

        pref_rate = self._cap_rate if self._cap_rate >= 8000 else slot.device.default_sample_rate
        rates = candidate_rates(pref_rate)
        if slot.device.default_sample_rate not in rates:
            rates.insert(0, slot.device.default_sample_rate)
        channels = candidate_channels(slot.device.max_output_channels, preferred_ch=2)
        formats = self._format_candidates()

        last_err = ""
        for fmt, _width, is_float in formats:
            for ch in channels:
                for rate in rates:
                    buf = PCMBuffer(
                        channels=ch,
                        rate=rate,
                        target_bytes=chunk_frames * target_chunks * ch * 2,
                        max_bytes=chunk_frames * max_chunks * ch * 2,
                    )
                    buf.set_delay_ms(slot.delay_ms)
                    slot.buffer = buf
                    slot.resampler.reset()
                    slot.stream_rate = rate
                    slot.stream_ch = ch
                    slot.stream_is_float = is_float
                    cb = self._make_output_callback(slot)
                    try:
                        stream = self._pa.open(
                            format=fmt,
                            channels=ch,
                            rate=rate,
                            output=True,
                            output_device_index=slot.device.index,
                            frames_per_buffer=chunk_frames,
                            stream_callback=cb,
                        )
                        slot.stream = stream
                        slot.status = "active"
                        slot.error_msg = ""
                        slot.reconnect_fails = 0
                        slot.next_reconnect_at = 0.0
                        slot.last_callback_at = time.monotonic()
                        logger.info(
                            "Opened output '%s' (%d Hz, %d ch, %s)",
                            slot.device.clean_name,
                            rate,
                            ch,
                            "float32" if is_float else "int16",
                        )
                        return True
                    except Exception as exc:
                        last_err = str(exc)
                        logger.debug(
                            "Output open failed (%s, %dHz, %dch, %s): %s",
                            slot.device.clean_name,
                            rate,
                            ch,
                            "f32" if is_float else "i16",
                            exc,
                        )

        slot.stream = None
        slot.buffer = None
        slot.status = "error"
        slot.error_msg = last_err or "Could not open audio stream."
        return False

    def _close_slot_stream_locked(self, slot: TargetSlot) -> None:
        stream = slot.stream
        slot.stream = None
        if stream is not None:
            try:
                stream.stop_stream()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if slot.buffer is not None:
            slot.buffer.clear()
        slot.level = 0.0
        if slot.status != "error":
            slot.status = "ready"

    # ── Callbacks (real-time PortAudio threads — keep fast & safe!) ──────
    def _capture_callback(
        self, in_data: bytes, frame_count: int, time_info: Any, status: int
    ) -> tuple[None, int]:
        pa_mod = self._pa_mod
        if self._stopping or not self._running:
            return (None, pa_mod.paComplete)
        if not in_data:
            return (None, pa_mod.paContinue)

        try:
            pcm = to_int16_pcm(in_data, self._cap_width, is_float=self._cap_is_float)
            if not pcm:
                return (None, pa_mod.paContinue)

            # Fast master level update (smooth decay handled in UI)
            lvl = compute_level(pcm)
            self._master_level = max(lvl, self._master_level * 0.65)

            master_gain = 0.0 if self._master_muted else (self._master_volume / 100.0)
            cap_ch = self._cap_ch
            cap_rate = self._cap_rate

            # Snapshot list reference (GIL-atomic; no heavy lock in RT callback)
            for slot in list(self.targets):
                buf = slot.buffer
                if slot.status != "active" or buf is None:
                    continue
                if slot.muted or master_gain <= 0.001:
                    slot.level *= 0.6
                    # Still push silence to keep buffer clock smooth
                    out_frames = int(frame_count * slot.stream_rate / max(1, cap_rate))
                    if out_frames > 0:
                        buf.write(b"\x00" * (out_frames * slot.stream_ch * 2))
                    continue

                data = pcm
                if slot.stream_ch != cap_ch:
                    data = convert_channels(data, cap_ch, slot.stream_ch)
                if slot.stream_rate != cap_rate:
                    data = slot.resampler.convert(data, slot.stream_ch, cap_rate, slot.stream_rate)
                gain = master_gain * (slot.volume / 100.0)
                if abs(gain - 1.0) >= 0.005:
                    data = apply_gain(data, gain)
                slot_lvl = compute_level(data)
                slot.level = max(slot_lvl, slot.level * 0.65)
                buf.write(data)
        except Exception:
            logger.debug("Capture callback error", exc_info=True)

        return (None, pa_mod.paContinue)

    def _make_output_callback(self, slot: TargetSlot):
        pa_mod = self._pa_mod

        def _callback(
            in_data: bytes, frame_count: int, time_info: Any, status: int
        ) -> tuple[bytes, int]:
            if self._stopping or not self._running:
                nbytes = frame_count * slot.stream_ch * (4 if slot.stream_is_float else 2)
                return (b"\x00" * nbytes, pa_mod.paComplete)

            slot.last_callback_at = time.monotonic()
            pcm_bytes_needed = frame_count * slot.stream_ch * 2
            buf = slot.buffer
            if buf is None:
                out = b"\x00" * pcm_bytes_needed
            else:
                out = buf.read(pcm_bytes_needed)

            # Mix optional test chime right on top so user hears it immediately
            chime = slot.read_chime(pcm_bytes_needed)
            if chime:
                if len(chime) < pcm_bytes_needed:
                    chime = chime + b"\x00" * (pcm_bytes_needed - len(chime))
                try:
                    import warnings

                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", DeprecationWarning)
                        import audioop  # type: ignore[import-not-found]

                    out = audioop.add(out, chime, 2)
                except Exception:
                    out = chime

            if slot.stream_is_float:
                return (int16_to_float32(out), pa_mod.paContinue)
            return (out, pa_mod.paContinue)

        return _callback

    # ── Start / Stop lifecycle ───────────────────────────────────────────
    def start(self) -> tuple[bool, str]:
        """Start capturing Windows default audio and mirroring to all targets."""
        if not self.pa_available:
            return False, self._pa_error or "Audio engine unavailable on this system."

        with self._lock:
            if self._running:
                return True, "Already syncing."
            if not self.targets:
                return False, "Add at least one earbud or speaker first."

            self._stopping = False
            self._default_changed = False
            self._terminate_pa_locked()
            try:
                pa = self._ensure_idle_pa()
            except Exception as exc:
                return False, f"Could not initialize Windows audio: {exc}"

            # Refresh default & re-match target indices cleanly
            default_dev, devices, warning = scan_devices(pa, self._pa_mod)
            if default_dev is None:
                self._terminate_pa_locked()
                return (
                    False,
                    "No default audio output device found.\n\n"
                    "Connect your main earbud or speaker and set it as default in Windows Sound Settings.",
                )
            self.default_device = default_dev
            self.all_devices = devices
            self._last_warning = warning or ""

            # Re-bind targets to fresh indices (crucial after BT reconnect!)
            for slot in self.targets:
                matched = match_device_by_name(devices, slot.device.name)
                if matched is not None:
                    slot.device = matched

            loopback = find_loopback_device(pa, default_dev)
            if loopback is None:
                self._terminate_pa_locked()
                return (
                    False,
                    "Windows WASAPI loopback device could not be found.\n\n"
                    "Make sure your default output device is turned on and playing stereo audio in Sound Settings.",
                )

            preset = LATENCY_PRESETS[self._latency_mode]
            chunk_frames = int(preset["chunk_frames"])

            # Capture loopback first so we know its exact negotiated sample rate!
            cap_stream, cap_rate, cap_ch, cap_width, cap_float = (
                self._open_capture_stream_locked(loopback, chunk_frames)
            )
            if cap_stream is None:
                self._terminate_pa_locked()
                return (
                    False,
                    "Could not open WASAPI loopback capture stream.\n\n"
                    "Try switching Latency mode to 'Balanced' or 'Stable', or disable Spatial Audio / Exclusive Mode in Windows Sound Settings.",
                )

            self._cap_stream = cap_stream
            self._cap_rate = cap_rate
            self._cap_ch = cap_ch
            self._cap_width = cap_width
            self._cap_is_float = cap_float
            self._cap_device_name = default_dev.clean_name

            opened = 0
            for slot in self.targets:
                if self._open_target_stream_locked(slot, preset):
                    opened += 1

            if opened == 0:
                self._close_capture_locked()
                self._terminate_pa_locked()
                first_err = next((t.error_msg for t in self.targets if t.error_msg), "")
                return (
                    False,
                    "Could not open any target earbud/speaker.\n\n"
                    "Ensure the earbuds are connected (Stereo/Headphones, not Hands-Free)."
                    + (f"\nDetails: {first_err}" if first_err else ""),
                )

            self._running = True
            self._session_start = time.monotonic()
            return True, f"Syncing to {opened + 1} device(s)!"

    def _close_capture_locked(self) -> None:
        stream = self._cap_stream
        self._cap_stream = None
        if stream is not None:
            try:
                stream.stop_stream()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def stop(self) -> None:
        """Cleanly stop capture and all output streams without deadlocking PortAudio."""
        with self._lock:
            self._stopping = True
            self._running = False
            self._close_capture_locked()
            for slot in self.targets:
                self._close_slot_stream_locked(slot)
                slot.status = "ready"
                slot.reconnect_fails = 0
                slot.next_reconnect_at = 0.0
            self._master_level = 0.0
            self._default_changed = False
            self._terminate_pa_locked()

    # ── Health monitor & auto-reconnect ──────────────────────────────────
    def poll_health(self) -> list[str]:
        """Check active streams, detect default output changes, and auto-reconnect.

        Intended to be called periodically (~1.5s) on a background thread or UI timer.
        Returns human-readable event strings for optional UI status updates.
        """
        events: list[str] = []
        if not self._running:
            return events

        now = time.monotonic()
        with self._lock:
            if not self._running or self._pa is None:
                return events

            # 1) Check capture stream liveness
            if self._cap_stream is not None:
                try:
                    if not self._cap_stream.is_active():
                        events.append("Default audio stream paused — check default output device.")
                except Exception:
                    events.append("Default audio stream interrupted.")

            # 2) Check each output slot and attempt exponential-backoff reconnect
            preset = LATENCY_PRESETS[self._latency_mode]
            for slot in self.targets:
                if slot.stream is not None:
                    alive = True
                    try:
                        alive = bool(slot.stream.is_active())
                    except Exception:
                        alive = False
                    if not alive:
                        logger.info("Stream dropped on '%s'", slot.device.clean_name)
                        self._close_slot_stream_locked(slot)
                        slot.status = "reconnecting" if self._auto_reconnect else "error"
                        slot.error_msg = "Disconnected"
                        slot.next_reconnect_at = now + 1.5
                        events.append(f"'{slot.device.clean_name}' disconnected.")
                        continue

                if (
                    self._auto_reconnect
                    and slot.status in ("reconnecting", "error")
                    and now >= slot.next_reconnect_at
                    and slot.reconnect_fails < 8
                ):
                    slot.status = "reconnecting"
                    slot.reconnect_fails += 1
                    ok = self._open_target_stream_locked(slot, preset)
                    if ok:
                        events.append(f"Reconnected '{slot.device.clean_name}'!")
                    else:
                        backoff = min(15.0, 1.5 * (1.6 ** (slot.reconnect_fails - 1)))
                        slot.next_reconnect_at = now + backoff
                        slot.status = "reconnecting" if slot.reconnect_fails < 8 else "error"
                        if slot.reconnect_fails == 8:
                            events.append(f"Could not reconnect '{slot.device.clean_name}'.")

        return events

    def get_status(self) -> EngineStatus:
        with self._lock:
            active_count = sum(1 for t in self.targets if t.status == "active" and t.stream is not None)
            preset = LATENCY_PRESETS[self._latency_mode]
            latency_ms = (
                (int(preset["chunk_frames"]) * int(preset["target_chunks"])) / max(1, self._cap_rate)
            ) * 1000.0
            uptime = (time.monotonic() - self._session_start) if self._running else 0.0
            return EngineStatus(
                running=self._running,
                active_count=active_count,
                total_targets=len(self.targets),
                capture_rate=self._cap_rate,
                capture_ch=self._cap_ch,
                capture_is_float=self._cap_is_float,
                latency_ms=latency_ms,
                master_level=self._master_level,
                uptime_sec=uptime,
                default_device_name=(
                    self.default_device.clean_name if self.default_device else "None"
                ),
                default_changed=self._default_changed,
                warning=self._last_warning,
            )

    # ── Built-in Test Chime ──────────────────────────────────────────────
    def play_test_chime(self, device_key: str) -> tuple[bool, str]:
        """Play a gentle 3-note chime on a single device (works idle or live)."""
        with self._lock:
            slot = next((t for t in self.targets if t.device.key == device_key), None)
            if slot is None:
                return False, "Device not in target list."
            if self._running and slot.status == "active" and slot.stream is not None:
                chime = generate_test_chime(slot.stream_rate, slot.stream_ch)
                slot.queue_chime(chime)
                return True, f"Playing test chime on {slot.device.clean_name}."
            target_dev = slot.device

        # Idle standalone playback in short daemon thread so UI stays responsive
        if not self.pa_available:
            return False, self._pa_error or "Audio engine unavailable."

        def _worker() -> None:
            if not self._test_lock.acquire(blocking=False):
                return
            pa = None
            stream = None
            try:
                init_com()
                pa = self._pa_mod.PyAudio()
                rates = candidate_rates(target_dev.default_sample_rate)
                channels = candidate_channels(target_dev.max_output_channels, preferred_ch=2)
                for rate in rates:
                    for ch in channels:
                        try:
                            chime = generate_test_chime(rate, ch)
                            stream = pa.open(
                                format=self._pa_mod.paInt16,
                                channels=ch,
                                rate=rate,
                                output=True,
                                output_device_index=target_dev.index,
                                frames_per_buffer=1024,
                            )
                            stream.write(chime)
                            return
                        except Exception:
                            if stream is not None:
                                try:
                                    stream.close()
                                except Exception:
                                    pass
                                stream = None
            except Exception:
                logger.debug("Standalone chime failed", exc_info=True)
            finally:
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass
                if pa is not None:
                    try:
                        pa.terminate()
                    except Exception:
                        pass
                self._test_lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return True, f"Playing test chime on {target_dev.clean_name}."

    # ── Diagnostics ──────────────────────────────────────────────────────
    def build_diagnostic_report(self) -> str:
        """Generate a safe diagnostic text report (no personal audio/files)."""
        lines = ["=== Max Paire Diagnostic Report ==="]
        for k, v in get_system_summary().items():
            lines.append(f"{k}: {v}")
        lines.append(f"pyaudio_available: {self.pa_available}")
        if self._pa_error:
            lines.append(f"pyaudio_error: {self._pa_error}")
            return "\n".join(lines)

        pa = None
        try:
            init_com()
            pa = self._pa_mod.PyAudio()
            host_count = int(pa.get_host_api_count())
            lines.append(f"host_api_count: {host_count}")
            for i in range(host_count):
                info = pa.get_host_api_info_by_index(i)
                lines.append(
                    f"  API[{i}]: {info.get('name')} | defaultOut={info.get('defaultOutputDevice')} | devices={info.get('deviceCount')}"
                )
            default_dev, devices, warning = scan_devices(pa, self._pa_mod)
            if warning:
                lines.append(f"warning: {warning}")
            lines.append(
                f"default_output: {default_dev.clean_name if default_dev else 'NONE'} "
                f"({default_dev.default_sample_rate if default_dev else 0}Hz, "
                f"{default_dev.max_output_channels if default_dev else 0}ch)"
            )
            lb = find_loopback_device(pa, default_dev)
            lines.append(
                f"wasapi_loopback: {lb.get('name') if lb else 'NONE'} "
                f"({int(float(lb.get('defaultSampleRate', 0))) if lb else 0}Hz, "
                f"{lb.get('maxInputChannels', 0) if lb else 0}ch)"
            )
            lines.append(f"output_devices ({len(devices)}):")
            for d in devices:
                tag = " [DEFAULT]" if d.is_default else ""
                lines.append(
                    f"  [{d.index}] {d.clean_name}{tag} | {d.category} | "
                    f"{d.default_sample_rate}Hz | {d.max_output_channels}ch"
                )
        except Exception as exc:
            lines.append(f"diagnostic_error: {exc}")
        finally:
            if pa is not None:
                try:
                    pa.terminate()
                except Exception:
                    pass
        return "\n".join(lines)
