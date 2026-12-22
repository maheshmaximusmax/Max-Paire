"""Zero-numpy, C-speed audio DSP, resampling, level metering, and PCM ring buffer.

Uses Python 3.12's built-in ``audioop`` C module so Max Paire ships without a
25 MB OpenBLAS/NumPy bundle and never crashes on older CPUs lacking AVX2.
"""

from __future__ import annotations

import array
import math
import struct
import threading
import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    import audioop  # type: ignore[import-not-found]


def float32_to_int16(data: bytes) -> bytes:
    """Convert interleaved IEEE float32 PCM [-1.0, 1.0] to signed 16-bit PCM."""
    if not data:
        return b""
    usable = (len(data) // 4) * 4
    if usable == 0:
        return b""
    samples = array.array("f")
    samples.frombytes(data[:usable])
    out = array.array("h", [0]) * len(samples)
    for i, val in enumerate(samples):
        if val >= 1.0:
            out[i] = 32767
        elif val <= -1.0:
            out[i] = -32768
        elif val != val:  # NaN guard
            out[i] = 0
        else:
            out[i] = int(val * 32767.0)
    return out.tobytes()


def to_int16_pcm(data: bytes, sample_width: int, is_float: bool = False) -> bytes:
    """Normalize incoming PCM (float32 / int32 / int24 / int16) to signed int16."""
    if not data:
        return b""
    if is_float and sample_width == 4:
        return float32_to_int16(data)
    if sample_width == 2:
        return data[: (len(data) // 2) * 2]
    if sample_width in (1, 3, 4):
        usable = (len(data) // sample_width) * sample_width
        if usable == 0:
            return b""
        return audioop.lin2lin(data[:usable], sample_width, 2)
    return b""


def int16_to_float32(data: bytes) -> bytes:
    """Convert signed 16-bit PCM to interleaved IEEE float32 PCM [-1.0, 1.0]."""
    if not data:
        return b""
    usable = (len(data) // 2) * 2
    if usable == 0:
        return b""
    samples = array.array("h")
    samples.frombytes(data[:usable])
    inv = 1.0 / 32768.0
    out = array.array("f", (s * inv for s in samples))
    return out.tobytes()


def convert_channels(data: bytes, in_ch: int, out_ch: int) -> bytes:
    """Convert interleaved int16 PCM between mono, stereo, and surround (4/6/8ch)."""
    if not data or in_ch == out_ch:
        return data
    if in_ch < 1 or out_ch < 1:
        return b""

    frame_bytes = in_ch * 2
    usable = (len(data) // frame_bytes) * frame_bytes
    if usable == 0:
        return b""
    data = data[:usable]

    # Downmix surround (3..8+ channels) -> stereo using L/R (and center if >= 3ch)
    if in_ch > 2:
        samples = array.array("h")
        samples.frombytes(data)
        frames = len(samples) // in_ch
        if out_ch == 2:
            stereo = array.array("h", [0]) * (frames * 2)
            has_center = in_ch >= 3
            for f in range(frames):
                base = f * in_ch
                left = samples[base]
                right = samples[base + 1]
                if has_center:
                    center = samples[base + 2]
                    left = int(left + center * 0.707)
                    right = int(right + center * 0.707)
                if in_ch >= 6:
                    # Mix rear L/R gently (indices 4, 5 in standard 5.1/7.1 layout)
                    left = int(left + samples[base + 4] * 0.5)
                    right = int(right + samples[base + 5] * 0.5)
                if left > 32767:
                    left = 32767
                elif left < -32768:
                    left = -32768
                if right > 32767:
                    right = 32767
                elif right < -32768:
                    right = -32768
                stereo[f * 2] = left
                stereo[f * 2 + 1] = right
            return stereo.tobytes()
        elif out_ch == 1:
            data = convert_channels(data, in_ch, 2)
            return audioop.tomono(data, 2, 0.5, 0.5)
        else:
            # Arbitrary >2ch output target: pad/truncate frames
            out_arr = array.array("h", [0]) * (frames * out_ch)
            copy_ch = min(in_ch, out_ch)
            for f in range(frames):
                src_base = f * in_ch
                dst_base = f * out_ch
                for c in range(copy_ch):
                    out_arr[dst_base + c] = samples[src_base + c]
            return out_arr.tobytes()

    if in_ch == 2 and out_ch == 1:
        return audioop.tomono(data, 2, 0.5, 0.5)
    if in_ch == 1 and out_ch == 2:
        return audioop.tostereo(data, 2, 1.0, 1.0)
    if in_ch == 1 and out_ch > 2:
        samples = array.array("h")
        samples.frombytes(data)
        out_arr = array.array("h", [0]) * (len(samples) * out_ch)
        for f, s in enumerate(samples):
            out_arr[f * out_ch] = s
            out_arr[f * out_ch + 1] = s
        return out_arr.tobytes()
    if in_ch == 2 and out_ch > 2:
        samples = array.array("h")
        samples.frombytes(data)
        frames = len(samples) // 2
        out_arr = array.array("h", [0]) * (frames * out_ch)
        for f in range(frames):
            out_arr[f * out_ch] = samples[f * 2]
            out_arr[f * out_ch + 1] = samples[f * 2 + 1]
        return out_arr.tobytes()
    return data


def apply_gain(data: bytes, gain: float) -> bytes:
    """Scale signed int16 PCM volume with C-level saturation (0.0 to 1.5)."""
    if not data:
        return b""
    if gain <= 0.001:
        return b"\x00" * len(data)
    if abs(gain - 1.0) < 0.005:
        return data
    clamped = min(gain, 2.0)
    return audioop.mul(data, 2, clamped)


def compute_level(data: bytes) -> float:
    """Return normalized perceptual level in [0.0, 1.0] for smooth UI meters."""
    if not data or len(data) < 2:
        return 0.0
    usable = (len(data) // 2) * 2
    rms = audioop.rms(data[:usable], 2)
    if rms <= 1:
        return 0.0
    # Convert RMS to perceptual dBFS scale (-54 dB .. 0 dB)
    db = 20.0 * math.log10(rms / 32768.0)
    norm = (db + 54.0) / 54.0
    if norm < 0.0:
        return 0.0
    if norm > 1.0:
        return 1.0
    return norm


def generate_test_chime(
    rate: int,
    channels: int,
    duration_sec: float = 0.65,
    volume: float = 0.35,
) -> bytes:
    """Generate a pleasant two-note stereo chime (C5 -> E5 -> G5) as int16 PCM."""
    if rate <= 0 or channels <= 0:
        return b""
    total_frames = int(rate * duration_sec)
    notes = [
        (0.00, 0.22, 523.25),  # C5
        (0.14, 0.38, 659.25),  # E5
        (0.28, 0.65, 783.99),  # G5
    ]
    out = array.array("h", [0]) * (total_frames * channels)
    two_pi = 2.0 * math.pi
    for i in range(total_frames):
        t = i / rate
        sample = 0.0
        for start, end, freq in notes:
            if start <= t < end:
                local = t - start
                span = end - start
                # Smooth attack/decay envelope
                attack = min(1.0, local / 0.015)
                decay = max(0.0, 1.0 - (local / span)) ** 1.4
                sample += math.sin(two_pi * freq * local) * attack * decay
        val = int(max(-1.0, min(1.0, sample * volume * 0.65)) * 32767.0)
        base = i * channels
        for c in range(channels):
            out[base + c] = val
    return out.tobytes()


class Resampler:
    """Stateful C-speed sample rate converter — zero clicks across chunks."""

    def __init__(self) -> None:
        self._state = None
        self._last_sig: tuple[int, int, int] | None = None

    def reset(self) -> None:
        self._state = None
        self._last_sig = None

    def convert(self, data: bytes, channels: int, in_rate: int, out_rate: int) -> bytes:
        if not data or in_rate == out_rate or in_rate <= 0 or out_rate <= 0:
            return data
        sig = (channels, in_rate, out_rate)
        if sig != self._last_sig:
            self._state = None
            self._last_sig = sig
        frame_bytes = channels * 2
        usable = (len(data) // frame_bytes) * frame_bytes
        if usable == 0:
            return b""
        converted, self._state = audioop.ratecv(
            data[:usable], 2, channels, in_rate, out_rate, self._state
        )
        return converted


class PCMBuffer:
    """Thread-safe byte-exact ring buffer with drift trim, delay line, and soft underrun.

    Solves the #1 Windows WASAPI mirroring bug: capture callbacks frequently
    deliver variable chunk sizes that differ from output ``frame_count``.
    """

    def __init__(
        self,
        channels: int,
        rate: int,
        target_bytes: int,
        max_bytes: int,
    ) -> None:
        self.channels = max(1, channels)
        self.rate = max(8000, rate)
        self.frame_bytes = self.channels * 2
        self.target_bytes = self._align(max(self.frame_bytes, target_bytes))
        self.max_bytes = self._align(max(self.target_bytes * 2, max_bytes))
        self._delay_bytes = 0
        self._buf = bytearray()
        self._last_sample_bytes = b"\x00" * self.frame_bytes
        self._lock = threading.Lock()
        self.underruns = 0
        self.overruns = 0
        self._primed = False

    def _align(self, nbytes: int) -> int:
        return (nbytes // self.frame_bytes) * self.frame_bytes

    def set_delay_ms(self, delay_ms: int) -> None:
        clamped = max(0, min(500, int(delay_ms)))
        delay_b = self._align(int(self.rate * (clamped / 1000.0)) * self.frame_bytes)
        with self._lock:
            self._delay_bytes = delay_b
            # Reset priming slightly so larger delays fill smoothly
            if delay_b > len(self._buf):
                self._primed = False

    @property
    def delay_ms(self) -> int:
        with self._lock:
            frames = self._delay_bytes // self.frame_bytes
            return int(round(frames * 1000.0 / self.rate))

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()
            self._last_sample_bytes = b"\x00" * self.frame_bytes
            self._primed = False

    def fill_ratio(self) -> float:
        with self._lock:
            denom = max(self.frame_bytes, self.target_bytes + self._delay_bytes)
            return min(1.0, len(self._buf) / denom)

    def buffered_ms(self) -> float:
        with self._lock:
            frames = len(self._buf) // self.frame_bytes
            return (frames * 1000.0) / self.rate

    def write(self, data: bytes) -> None:
        if not data:
            return
        usable = self._align(len(data))
        if usable == 0:
            return
        with self._lock:
            self._buf.extend(data[:usable])
            cap = self.max_bytes + self._delay_bytes
            if len(self._buf) > cap:
                # Smooth drift trim back down to target + delay (keep freshest audio)
                keep = self.target_bytes + self._delay_bytes
                drop = self._align(len(self._buf) - keep)
                if drop > 0:
                    del self._buf[:drop]
                    self.overruns += 1

    def read(self, nbytes: int) -> bytes:
        nbytes = self._align(nbytes)
        if nbytes <= 0:
            return b""
        with self._lock:
            prime_goal = self._delay_bytes + min(self.target_bytes, nbytes * 2)
            if not self._primed:
                if len(self._buf) < prime_goal:
                    return b"\x00" * nbytes
                self._primed = True

            avail = len(self._buf)
            if avail >= nbytes:
                out = bytes(self._buf[:nbytes])
                del self._buf[:nbytes]
                self._last_sample_bytes = out[-self.frame_bytes :]
                return out

            # Partial / empty underrun: emit remaining audio + short fade-out to silence
            self.underruns += 1
            if avail == 0:
                self._primed = False
                return self._fade_from_last(nbytes)

            head = bytes(self._buf)
            self._buf.clear()
            self._primed = False
            self._last_sample_bytes = head[-self.frame_bytes :]
            tail_len = nbytes - avail
            return head + self._fade_from_last(tail_len)

    def _fade_from_last(self, nbytes: int) -> bytes:
        """Ramp gently from last sample to zero so underruns never click loudly."""
        frames = nbytes // self.frame_bytes
        fade_frames = min(frames, 32)
        if fade_frames <= 0 or not any(self._last_sample_bytes):
            return b"\x00" * nbytes
        last_vals = struct.unpack(f"<{self.channels}h", self._last_sample_bytes)
        ramp = bytearray(nbytes)
        fmt = f"<{self.channels}h"
        for i in range(fade_frames):
            scale = 1.0 - ((i + 1) / (fade_frames + 1))
            vals = tuple(int(v * scale) for v in last_vals)
            struct.pack_into(fmt, ramp, i * self.frame_bytes, *vals)
        self._last_sample_bytes = b"\x00" * self.frame_bytes
        return bytes(ramp)
