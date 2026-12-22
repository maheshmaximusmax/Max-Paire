"""End-to-end audio engine tests using a simulated WASAPI PyAudio backend."""

from __future__ import annotations

import array
import math

from max_paire.engine import AudioSyncEngine


class _FakeStream:
    def __init__(self, kwargs, active: bool = True):
        self.kwargs = kwargs
        self.active = active
        self.closed = False
        self.stopped = False

    def is_active(self):
        return self.active and not self.closed and not self.stopped

    def stop_stream(self):
        self.stopped = True

    def close(self):
        self.closed = True


class _FakePyAudioMod:
    paInt16 = 8
    paFloat32 = 1
    paContinue = 0
    paComplete = 1
    paWASAPI = 13

    def __init__(self, *, reject_int16_capture: bool = False, drop_once_index: int | None = None):
        self.reject_int16_capture = reject_int16_capture
        self.drop_once_index = drop_once_index
        self.dropped = False
        self.opened_streams: list[_FakeStream] = []
        self.devices = [
            {"index": 0, "name": "Speakers (Realtek Audio)", "maxOutputChannels": 6, "maxInputChannels": 0, "defaultSampleRate": 48000, "hostApi": 0, "isLoopbackDevice": False},
            {"index": 1, "name": "Headphones (boAt Airdopes)", "maxOutputChannels": 2, "maxInputChannels": 0, "defaultSampleRate": 44100, "hostApi": 0, "isLoopbackDevice": False},
            {"index": 2, "name": "Speakers (Realtek Audio) [Loopback]", "maxOutputChannels": 0, "maxInputChannels": 6, "defaultSampleRate": 48000, "hostApi": 0, "isLoopbackDevice": True},
        ]
        self.host_apis = [{"index": 0, "name": "Windows WASAPI", "defaultOutputDevice": 0, "deviceCount": 3}]

    def PyAudio(self):
        return _FakePAInstance(self)


class _FakePAInstance:
    def __init__(self, mod: _FakePyAudioMod):
        self._mod = mod
        self.terminated = False

    def get_host_api_info_by_type(self, _t):
        return self._mod.host_apis[0]

    def get_host_api_count(self):
        return 1

    def get_host_api_info_by_index(self, i):
        return self._mod.host_apis[i]

    def get_device_count(self):
        return len(self._mod.devices)

    def get_device_info_by_index(self, i):
        return self._mod.devices[i]

    def get_wasapi_loopback_analogue_by_dict(self, info):
        if info["index"] == 0:
            return self._mod.devices[2]
        raise LookupError()

    def get_loopback_device_info_generator(self):
        yield self._mod.devices[2]

    def open(self, **kwargs):
        if kwargs.get("input") and self._mod.reject_int16_capture and kwargs.get("format") == self._mod.paInt16:
            raise OSError("Format not supported")
        idx = kwargs.get("output_device_index")
        if self._mod.drop_once_index is not None and idx == self._mod.drop_once_index and not self._mod.dropped:
            self._mod.dropped = True
            st = _FakeStream(kwargs, active=False)
        else:
            st = _FakeStream(kwargs, active=True)
        self._mod.opened_streams.append(st)
        return st

    def terminate(self):
        self.terminated = True


def _make_float32_6ch(frames: int, rate: int = 48000) -> bytes:
    arr = array.array("f", [0.0]) * (frames * 6)
    for i in range(frames):
        v = math.sin(2.0 * math.pi * 440.0 * i / rate) * 0.5
        base = i * 6
        arr[base] = v
        arr[base + 1] = v
    return arr.tobytes()


def test_engine_negotiates_float32_surround_and_resamples():
    mod = _FakePyAudioMod(reject_int16_capture=True)
    engine = AudioSyncEngine(pa_module=mod)
    default_dev, devices, warning = engine.refresh_devices()
    assert warning is None
    assert default_dev is not None and default_dev.index == 0

    bt = next(d for d in devices if d.index == 1)
    slot = engine.add_target(bt, volume=110, delay_ms=25)
    assert slot is not None

    ok, msg = engine.start()
    assert ok is True, msg
    st = engine.get_status()
    assert st.running is True
    assert st.capture_is_float is True
    assert st.active_count == 1

    # Feed variable-size float32 6ch chunks through capture callback
    cap_cb = engine._cap_stream.kwargs["stream_callback"]
    out_cb = slot.stream.kwargs["stream_callback"]
    cap_cb(_make_float32_6ch(1500), 1500, {}, 0)
    cap_cb(_make_float32_6ch(2500), 2500, {}, 0)
    cap_cb(_make_float32_6ch(2500), 2500, {}, 0)

    # Queue test chime & read output callback
    ok_chime, _ = engine.play_test_chime(bt.key)
    assert ok_chime is True
    out_bytes, flag = out_cb(None, 2048, {}, 0)
    assert flag == mod.paContinue
    assert len(out_bytes) == 2048 * slot.stream_ch * (4 if slot.stream_is_float else 2)

    engine.stop()
    assert engine.running is False


def test_engine_auto_reconnects_dropped_stream():
    mod = _FakePyAudioMod(drop_once_index=1)
    engine = AudioSyncEngine(pa_module=mod)
    _, devices, _ = engine.refresh_devices()
    bt = next(d for d in devices if d.index == 1)
    slot = engine.add_target(bt)
    assert slot is not None

    ok, _ = engine.start()
    assert ok is True

    # First health poll detects dead stream -> switches to reconnecting
    events1 = engine.poll_health()
    assert any("disconnected" in e for e in events1)
    assert slot.status == "reconnecting"

    # Advance reconnect deadline and poll again -> succeeds!
    slot.next_reconnect_at = 0.0
    events2 = engine.poll_health()
    assert any("Reconnected" in e for e in events2)
    assert slot.status == "active"

    engine.stop()


def test_diagnostic_report_format():
    mod = _FakePyAudioMod()
    engine = AudioSyncEngine(pa_module=mod)
    report = engine.build_diagnostic_report()
    assert "Max Paire Diagnostic Report" in report
    assert "Windows WASAPI" in report
    assert "boAt Airdopes" in report
