<p align="center">
  <img src="app_icon.png" alt="Max Paire Logo" width="120">
</p>

<h1 align="center">Max Paire v2.0</h1>

<p align="center">
  <strong>Connect multiple Bluetooth earbuds & speakers to one Windows PC — hear audio on all of them in sync!</strong>
</p>

<p align="center">
  <a href="https://github.com/maheshmaximusmax/Max-Paire/releases/latest"><img src="https://img.shields.io/github/v/release/maheshmaximusmax/Max-Paire?style=for-the-badge&color=7C3AED&label=Download" alt="Download"></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D4?style=for-the-badge&logo=windows" alt="Windows">
  <img src="https://img.shields.io/badge/Price-Free-00C853?style=for-the-badge" alt="Free">
  <img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="MIT License">
</p>

<p align="center">
  <a href="#-download--install">Download</a> •
  <a href="#-whats-new-in-v20">What's New</a> •
  <a href="#-features">Features</a> •
  <a href="#-how-it-works">How It Works</a> •
  <a href="#-troubleshooting">Troubleshooting</a> •
  <a href="#-build-from-source">Build from Source</a>
</p>

---

## 😤 The Problem

You have **2 or more Bluetooth earbuds** (or speakers) and want to listen to the **same audio** on all of them from your Windows laptop — but Windows only plays audio to **one device at a time**.

## 🎉 The Solution — Max Paire v2.0

**Max Paire** mirrors your Windows audio to **2, 3, 4, or more** Bluetooth earbuds, headphones, or speakers simultaneously — with zero ads, zero tracking, and a real **one-click installer** that works cleanly across Windows 10 & 11 laptops without requiring administrator privileges.

---

## 📥 Download & Install

Go to [**Releases**](https://github.com/maheshmaximusmax/Max-Paire/releases/latest) and choose:

| File | Best For |
|------|----------|
| **`MaxPaire-Setup.exe`** *(Recommended)* | **One-click installer** — no admin prompt needed, installs to `%LOCALAPPDATA%\Programs\MaxPaire`, adds Start Menu + Desktop shortcut, clean uninstaller in Add/Remove Programs, instant startup |
| **`MaxPaire-Portable.exe`** | Single portable file — no installation needed |
| **`SHA256SUMS.txt`** | Verify file integrity |

**Requirements:** Windows 10 (1809+) or Windows 11, 64-bit. No Python or extra runtimes required!

### Quick Start
1. Pair & connect your earbuds in **Windows Settings → Bluetooth**
2. Run **`MaxPaire-Setup.exe`** (one click, installs in seconds!)
3. Launch **Max Paire** → click **Auto-Add BT** (or **+ Add Device** to search & multi-select)
4. Click **Start Sync** — all earbuds play together! 🎶

---

## 🚀 What's New in v2.0

### Universal Windows Compatibility Fixes
- **Real One-Click Installer (`MaxPaire-Setup.exe`)** — built with Inno Setup (`PrivilegesRequired=lowest`, zero UAC prompt, proper Add/Remove Programs entry, instant `--onedir` launch instead of slow temp extraction).
- **Removed silent PowerShell self-copy installer** that triggered Defender / SmartScreen / AppLocker blocks on other laptops.
- **Switched from Python 3.14 + NumPy/OpenBLAS (~25 MB bloat & AVX2 crash risk) to Python 3.12 x64 + C-speed `audioop`** — smaller, faster, and dramatically more compatible across Intel/AMD Windows laptops.
- **Fixed WASAPI Loopback & Format Failures** — uses `pyaudiowpatch`'s official `get_wasapi_loopback_analogue_by_dict()` instead of brittle string matching, negotiates `paInt16` and `paFloat32`, downmixes 5.1/7.1 surround sound to stereo, and supports mixed sample rates (44.1 / 48 / 96 kHz).
- **Fixed Audio Crackling, Static & Drift** — replaced raw deque chunk passing with a thread-safe byte-exact `PCMBuffer` featuring stateful resampling, drift trimming, and smooth underrun fade-to-zero.
- **No More Silent Crashes** — rotating UTF-8 log file (`%LOCALAPPDATA%\MaxPaire\maxpaire.log`), native Windows error dialogs, single-instance guard, and PerMonitorV2 DPI scaling manifest.
- **100% Open & Reproducible Build** — full source code, tests, `BUILD.bat`, and GitHub Actions Windows CI workflow published in this repository (resolves [#2](https://github.com/maheshmaximusmax/Max-Paire/issues/2)).

### UI & Feature Upgrades
- **Modern Redesigned UI** — clean dark/light theme cards, crisp Segoe UI typography, live master & per-device audio level meters, and a guided 3-step empty state.
- **Per-Device Volume (`0–150%`) & Mute** + **Master Volume & Mute All** (`Ctrl+M`).
- **Per-Device Lip-Sync Delay (`0–500 ms`)** — align two different earbud brands perfectly!
- **Latency Mode Selector** — switch between `Low (~25ms)`, `Balanced (~50ms)`, and `Stable (~100ms)`.
- **Built-in Test Chime** — click **Test** on any device card to verify audio instantly.
- **Smart Add Device Dialog** — live search, multi-select checkboxes, one-click **Auto-Add BT**, and Hands-Free / Virtual device filters.
- **Auto-Reconnect** — automatically recovers when a Bluetooth earbud drops and reconnects.
- **Start with Windows** — clean `HKCU\...\Run` toggle (minimized to system tray, zero admin needed).
- **Diagnostics Report** — one-click **Copy Report** inside Settings (or run `MaxPaire.exe --diag`).

---

## ✨ Features

| Feature | Description |
|---------|-------------|
| 🎧 **Multi-Device** | Mirror audio to 2, 3, 4+ earbuds or speakers simultaneously |
| 🎚️ **Per-Device Controls** | Individual volume, mute, lip-sync delay, live level meter & test chime |
| ⚡ **Smooth & Reliable** | Byte-exact ring buffer + stateful resampling + float32/surround support |
| 🔄 **Auto-Reconnect** | Recovers automatically from Bluetooth dropouts |
| 🌙 **Dark / Light Theme** | Modern CustomTkinter UI with High-DPI scaling (100%–200%) |
| 📌 **System Tray** | Start/stop sync, mute all, or restore right from the taskbar |
| 🔒 **Private & Offline** | Zero ads, zero tracking, zero audio recorded or uploaded |

---

## 🧠 How It Works

```text
Your Windows PC plays audio
       ↓
Default output (Earbud A) plays normally
       ↓
Max Paire captures it via WASAPI loopback (int16 or float32, any channels)
       ↓
Stateful resampling + per-device gain & lip-sync delay buffer
       ↓
Mirrors to Earbud B, C, D... in real time! 🎶
```

---

## 🔧 Troubleshooting

- **Windows SmartScreen warning:** The installer is unsigned (EV code signing costs \$200+/yr). Click **More info → Run anyway**. Every release is built transparently by GitHub Actions from this public source code and ships with `SHA256SUMS.txt`.
- **Crackling or drops on Bluetooth:** Switch **Latency** at the bottom from `Low` to **`Balanced`** or **`Stable`**.
- **Muddy / telephone audio quality:** Make sure you selected the **Stereo / Headphones** device, **not** `Hands-Free AG Audio`.
- **No sound captured:** Ensure your primary earbud is set as the default output in Windows Sound Settings, and try disabling Spatial Audio / Exclusive Mode if needed.
- **Reporting an issue:** Open **Settings → Diagnostics Report → Copy Report** (or run `MaxPaire.exe --diag` from Command Prompt) and paste it into a [GitHub Issue](https://github.com/maheshmaximusmax/Max-Paire/issues).

---

## 🛠️ Build from Source

### Requirements
- Windows 10/11 (64-bit)
- Python 3.12 (64-bit)
- *(Optional)* [Inno Setup 6](https://jrsoftware.org/isinfo.php) to compile `MaxPaire-Setup.exe`

### One-Click Build
```bat
git clone https://github.com/maheshmaximusmax/Max-Paire.git
cd Max-Paire
BUILD.bat
```

Outputs:
- `dist\MaxPaire\MaxPaire.exe` (onedir bundle)
- `dist\MaxPaire-Portable.exe` (single-file portable executable)
- `dist\installer\MaxPaire-Setup.exe` (one-click installer, if Inno Setup 6 is installed)

### Automated CI/CD
Every push and pull request runs [.github/workflows/build-windows.yml](.github/workflows/build-windows.yml):
1. Runs `pytest` on Linux and Windows
2. Builds `MaxPaire-Setup.exe` and `MaxPaire-Portable.exe` on `windows-latest` (Python 3.12 x64)
3. Smoke-tests both executables (`--version` and `--diag`)
4. Generates `SHA256SUMS.txt` and uploads build artifacts (auto-publishes on `v*` tags!)

### Project Layout
```text
Max-Paire/
├── app.py                        # Top-level launcher
├── max_paire/
│   ├── __init__.py               # Version & app metadata
│   ├── __main__.py               # CLI flags, crash hooks, single-instance guard
│   ├── audio_math.py             # Zero-numpy DSP, resampler, PCMBuffer, test chime
│   ├── config.py                 # Atomic settings JSON, presets, rotating logger
│   ├── devices.py                # Classification, dedupe, WASAPI loopback lookup
│   ├── engine.py                 # Thread-safe multi-device WASAPI sync engine
│   ├── ui.py                     # Modern CustomTkinter UI & system tray
│   └── win_utils.py              # DPI, COM, startup registry, native error dialogs
├── packaging/
│   ├── app.manifest              # Windows 10/11 PerMonitorV2 & asInvoker manifest
│   ├── installer.iss             # Inno Setup 6 one-click per-user installer
│   ├── max_paire.spec            # PyInstaller spec (onedir & onefile)
│   └── version_info.txt          # Windows PE version metadata
├── scripts/make_icon.py          # Reproducible multi-size .ico generator
├── tests/                        # Unit & end-to-end audio engine tests
├── BUILD.bat                     # Local Windows build script
└── .github/workflows/build-windows.yml
```

---

## 📄 License

MIT License — free to use, modify, and share. See [LICENSE](LICENSE).

<p align="center">
  <strong>Made with 💜 by <a href="https://github.com/maheshmaximusmax">Max</a></strong>
</p>
