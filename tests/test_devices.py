"""Tests for device classification, deduplication, and WASAPI loopback discovery."""

from __future__ import annotations

from max_paire.devices import (
    AudioDevice,
    candidate_channels,
    candidate_rates,
    classify_device,
    clean_device_name,
    find_loopback_device,
    match_device_by_name,
    scan_devices,
)


class _FakePA:
    paWASAPI = 13

    def __init__(self, devices: list[dict], host_apis: list[dict], analogue_map: dict | None = None):
        self._devices = devices
        self._host_apis = host_apis
        self._analogue_map = analogue_map or {}

    def get_host_api_info_by_type(self, api_type: int):
        if api_type == self.paWASAPI and self._host_apis:
            return self._host_apis[0]
        raise OSError("WASAPI unavailable")

    def get_host_api_count(self):
        return len(self._host_apis)

    def get_host_api_info_by_index(self, idx: int):
        return self._host_apis[idx]

    def get_device_count(self):
        return len(self._devices)

    def get_device_info_by_index(self, idx: int):
        return self._devices[idx]

    def get_wasapi_loopback_analogue_by_dict(self, info: dict):
        if info["index"] in self._analogue_map:
            return self._devices[self._analogue_map[info["index"]]]
        raise LookupError("No analogue")

    def get_loopback_device_info_generator(self):
        for d in self._devices:
            if d.get("isLoopbackDevice"):
                yield d


def test_classify_device_categories():
    assert classify_device("Headphones (boAt Airdopes 141 Stereo)") == "BT"
    assert classify_device("Headset (AirPods Hands-Free AG Audio)") == "CALL"
    assert classify_device("CABLE Input (VB-Audio Virtual Cable)") == "VIRTUAL"
    assert classify_device("Speakers (Realtek(R) Audio)") == "WIRED"
    assert classify_device("Rahul's WH-1000XM5 🎧") == "BT"
    assert classify_device("Custom DAC Output") == "OTHER"


def test_clean_device_name():
    assert clean_device_name("Headphones (JBL Flip 6) [Loopback]") == "Headphones (JBL Flip 6)"


def test_scan_devices_dedupes_and_sorts():
    devs = [
        {"index": 0, "name": "Speakers (Realtek(R) Audio)", "maxOutputChannels": 2, "maxInputChannels": 0, "defaultSampleRate": 48000, "hostApi": 0, "isLoopbackDevice": False},
        {"index": 1, "name": "Headphones (Sony WH-1000XM5)", "maxOutputChannels": 2, "maxInputChannels": 0, "defaultSampleRate": 44100, "hostApi": 0, "isLoopbackDevice": False},
        {"index": 2, "name": "Headphones (Sony WH-1000XM5)", "maxOutputChannels": 2, "maxInputChannels": 0, "defaultSampleRate": 44100, "hostApi": 0, "isLoopbackDevice": False},
        {"index": 3, "name": "Headset (Sony Hands-Free AG Audio)", "maxOutputChannels": 1, "maxInputChannels": 0, "defaultSampleRate": 16000, "hostApi": 0, "isLoopbackDevice": False},
        {"index": 4, "name": "Headphones (Sony WH-1000XM5) [Loopback]", "maxOutputChannels": 0, "maxInputChannels": 2, "defaultSampleRate": 44100, "hostApi": 0, "isLoopbackDevice": True},
        {"index": 5, "name": "MME Other", "maxOutputChannels": 2, "maxInputChannels": 0, "defaultSampleRate": 44100, "hostApi": 1, "isLoopbackDevice": False},
    ]
    hosts = [{"index": 0, "name": "Windows WASAPI", "defaultOutputDevice": 1}]
    pa = _FakePA(devs, hosts, analogue_map={1: 4})

    default_dev, out_devs, warn = scan_devices(pa, pa)
    assert warn is None
    assert default_dev is not None and default_dev.index == 1
    assert len(out_devs) == 3  # deduped Sony, excludes loopback & MME
    assert out_devs[0].is_default
    assert out_devs[-1].category == "CALL"

    # Analogue loopback match
    lb = find_loopback_device(pa, default_dev)
    assert lb is not None and lb["index"] == 4


def test_find_loopback_handles_truncated_names():
    devs = [
        {"index": 0, "name": "Headphones (OnePlus Nord Buds 2r Stereo)", "maxOutputChannels": 2, "maxInputChannels": 0, "defaultSampleRate": 48000, "hostApi": 0, "isLoopbackDevice": False},
        {"index": 1, "name": "Headphones (OnePlus Nord Buds 2r) [Loopback]", "maxOutputChannels": 0, "maxInputChannels": 2, "defaultSampleRate": 48000, "hostApi": 0, "isLoopbackDevice": True},
    ]
    pa = _FakePA(devs, [{"index": 0, "name": "Windows WASAPI", "defaultOutputDevice": 0}])
    default_dev = AudioDevice.from_raw(devs[0], default_index=0)
    lb = find_loopback_device(pa, default_dev)
    assert lb is not None and lb["index"] == 1


def test_candidate_helpers_and_name_match():
    assert candidate_rates(44100)[0] == 44100
    assert 48000 in candidate_rates(44100)
    assert candidate_channels(6, preferred_ch=2)[0] == 2
    assert 1 in candidate_channels(2)

    d = AudioDevice.from_raw({"index": 9, "name": "Headphones (AirPods Pro)", "maxOutputChannels": 2, "maxInputChannels": 0, "defaultSampleRate": 48000, "hostApi": 0})
    assert match_device_by_name([d], "Headphones (AirPods Pro)") == d
    assert match_device_by_name([d], "airpods pro") == d
