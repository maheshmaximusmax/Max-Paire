"""Tests for zero-numpy audio DSP, resampling, metering, and PCMBuffer."""

from __future__ import annotations

import array
import math
import struct

from max_paire.audio_math import (
    PCMBuffer,
    Resampler,
    apply_gain,
    compute_level,
    convert_channels,
    float32_to_int16,
    generate_test_chime,
    int16_to_float32,
    to_int16_pcm,
)


def _sine_int16(freq: float, rate: int, frames: int, channels: int = 2, amp: float = 0.5) -> bytes:
    arr = array.array("h", [0]) * (frames * channels)
    for i in range(frames):
        val = int(math.sin(2.0 * math.pi * freq * i / rate) * amp * 32767.0)
        for c in range(channels):
            arr[i * channels + c] = val
    return arr.tobytes()


def test_float32_roundtrip_and_guards():
    raw = array.array("f", [0.0, 0.5, -0.5, 2.0, -3.0, float("nan")]).tobytes()
    i16 = float32_to_int16(raw)
    vals = array.array("h")
    vals.frombytes(i16)
    assert vals[0] == 0
    assert 16000 < vals[1] < 16500
    assert -16500 < vals[2] < -16000
    assert vals[3] == 32767
    assert vals[4] == -32768
    assert vals[5] == 0

    f32_back = int16_to_float32(i16)
    fvals = array.array("f")
    fvals.frombytes(f32_back)
    assert abs(fvals[1] - 0.5) < 0.001
    assert abs(fvals[2] + 0.5) < 0.001


def test_to_int16_pcm_formats():
    pcm16 = _sine_int16(440, 48000, 128, channels=2)
    assert to_int16_pcm(pcm16, sample_width=2, is_float=False) == pcm16

    f32 = int16_to_float32(pcm16)
    back = to_int16_pcm(f32, sample_width=4, is_float=True)
    assert len(back) == len(pcm16)
    assert compute_level(back) > 0.5

    # 32-bit int -> 16-bit int
    i32 = array.array("i", [1000000000, -1000000000]).tobytes()
    out16 = to_int16_pcm(i32, sample_width=4, is_float=False)
    assert len(out16) == 4


def test_convert_channels_mono_stereo_surround():
    stereo = _sine_int16(440, 48000, 64, channels=2)
    mono = convert_channels(stereo, 2, 1)
    assert len(mono) == 64 * 2
    stereo_again = convert_channels(mono, 1, 2)
    assert len(stereo_again) == 64 * 4

    # 5.1 (6ch) surround -> stereo
    surround = _sine_int16(440, 48000, 64, channels=6, amp=0.2)
    down = convert_channels(surround, 6, 2)
    assert len(down) == 64 * 4
    assert compute_level(down) > 0.3

    # 7.1 (8ch) surround -> stereo
    surround8 = _sine_int16(440, 48000, 64, channels=8, amp=0.2)
    down8 = convert_channels(surround8, 8, 2)
    assert len(down8) == 64 * 4


def test_apply_gain_and_compute_level():
    pcm = _sine_int16(440, 48000, 256, channels=2, amp=0.4)
    assert compute_level(b"\x00" * 512) == 0.0
    assert apply_gain(pcm, 0.0) == b"\x00" * len(pcm)
    assert apply_gain(pcm, 1.0) == pcm

    quieter = apply_gain(pcm, 0.25)
    louder = apply_gain(pcm, 1.5)
    assert compute_level(quieter) < compute_level(pcm) < compute_level(louder) <= 1.0


def test_resampler_stateful_48k_to_44k1():
    rs = Resampler()
    chunk = _sine_int16(440, 48000, 2048, channels=2)
    out1 = rs.convert(chunk, 2, 48000, 44100)
    out2 = rs.convert(chunk, 2, 48000, 44100)
    assert len(out1) > 0 and len(out2) > 0
    # Ratio should be approximately 44100 / 48000
    expected_bytes = 2048 * 4 * (44100 / 48000)
    assert abs(len(out1) - expected_bytes) < 64
    assert len(out1) % 4 == 0


def test_test_chime_generation():
    chime = generate_test_chime(48000, 2, duration_sec=0.5)
    assert len(chime) == int(48000 * 0.5) * 4
    assert compute_level(chime) > 0.2


def test_pcm_buffer_variable_chunks_and_underrun_fade():
    buf = PCMBuffer(channels=2, rate=48000, target_bytes=2048 * 4, max_bytes=8192 * 4)
    # Before priming, reads exact silence
    assert buf.read(1024 * 4) == b"\x00" * (1024 * 4)

    # Write odd variable-sized chunks
    sig = _sine_int16(440, 48000, 3000, channels=2, amp=0.8)
    buf.write(sig[: 517 * 4])
    buf.write(sig[517 * 4 : 1800 * 4])
    buf.write(sig[1800 * 4 :])

    out = buf.read(2048 * 4)
    assert len(out) == 2048 * 4
    assert compute_level(out) > 0.4

    # Drain past available -> underrun emits exact length and fades smoothly toward 0
    drain = buf.read(2048 * 4)
    assert len(drain) == 2048 * 4
    assert buf.underruns >= 1
    last_l, last_r = struct.unpack("<2h", drain[-4:])
    assert last_l == 0 and last_r == 0


def test_pcm_buffer_drift_cap_and_delay():
    buf = PCMBuffer(channels=2, rate=48000, target_bytes=1024 * 4, max_bytes=3072 * 4)
    buf.set_delay_ms(100)
    assert 95 <= buf.delay_ms <= 105

    # Flood buffer well past max + delay -> drift trim prevents unbounded growth
    big = _sine_int16(440, 48000, 20000, channels=2)
    buf.write(big)
    assert buf.overruns >= 1
    assert buf.buffered_ms() < 200.0
