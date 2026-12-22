"""Windows platform helpers (safely no-op on non-Windows for testing)."""

from __future__ import annotations

import logging
import os
import platform
import subprocess
import sys
import webbrowser
from pathlib import Path

from . import APP_NAME

logger = logging.getLogger("max_paire.win_utils")

_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE_NAME = "MaxPaire"
_MUTEX_NAME = "Local\\MaxPaire_SingleInstance_Mutex_v2"
_mutex_handle = None


def is_windows() -> bool:
    return sys.platform == "win32"


def get_resource_path(relative_path: str) -> Path:
    """Resolve asset path both in source checkout and PyInstaller bundles."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / relative_path
    # Package lives in <repo>/max_paire/win_utils.py -> project root is parent.parent
    return Path(__file__).resolve().parent.parent / relative_path


def get_executable_command(minimized: bool = False) -> str:
    """Return command string for launching Max Paire (works frozen or from source)."""
    flag = " --minimized" if minimized else ""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"{flag}'
    entry = Path(__file__).resolve().parent.parent / "app.py"
    return f'"{sys.executable}" "{entry}"{flag}'


def enable_dpi_awareness() -> None:
    """Enable sharp rendering across 100%-200% Windows DPI scales safely."""
    if not is_windows():
        return
    try:
        import ctypes

        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        import ctypes

        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def set_app_user_model_id() -> None:
    """Ensure Windows taskbar groups and shows the proper Max Paire icon."""
    if not is_windows():
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "MaheshMaximusMax.MaxPaire.2"
        )
    except Exception:
        pass


def init_com() -> None:
    """Initialize COM on the current thread so WASAPI behaves consistently."""
    if not is_windows():
        return
    try:
        import ctypes

        # COINIT_APARTMENTTHREADED = 0x2
        ctypes.windll.ole32.CoInitializeEx(None, 0x2)
    except Exception:
        pass


def acquire_single_instance() -> bool:
    """Return True if this is the only running Max Paire instance."""
    global _mutex_handle
    if not is_windows():
        return True
    try:
        import ctypes

        ERROR_ALREADY_EXISTS = 183
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        if not handle:
            return True
        last_err = kernel32.GetLastError()
        _mutex_handle = handle
        if last_err == ERROR_ALREADY_EXISTS:
            focus_existing_window()
            return False
        return True
    except Exception:
        logger.debug("Single-instance check failed; continuing anyway.", exc_info=True)
        return True


def focus_existing_window() -> None:
    """Attempt to bring an already-running Max Paire window to the foreground."""
    if not is_windows():
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, APP_NAME)
        if hwnd:
            SW_RESTORE = 9
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def show_native_error(title: str, message: str) -> None:
    """Display an OS-native error dialog even if CustomTkinter/Tk failed to load."""
    logger.error("%s: %s", title, message)
    if is_windows():
        try:
            import ctypes

            MB_ICONERROR = 0x10
            MB_OK = 0x0
            ctypes.windll.user32.MessageBoxW(None, message, title, MB_OK | MB_ICONERROR)
            return
        except Exception:
            pass
    try:
        print(f"[ERROR] {title}: {message}", file=sys.stderr)
    except Exception:
        pass


def set_start_with_windows(enabled: bool) -> bool:
    """Toggle launch-at-login via HKCU Run registry key (zero admin, no PowerShell)."""
    if not is_windows():
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(
                    key,
                    _RUN_VALUE_NAME,
                    0,
                    winreg.REG_SZ,
                    get_executable_command(minimized=True),
                )
            else:
                try:
                    winreg.DeleteValue(key, _RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        logger.warning("Failed to update startup registry key.", exc_info=True)
        return False


def is_start_with_windows_enabled() -> bool:
    if not is_windows():
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_READ
        ) as key:
            val, _ = winreg.QueryValueEx(key, _RUN_VALUE_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except Exception:
        return False


def create_desktop_shortcut() -> tuple[bool, str]:
    """Create a Desktop shortcut on user request (never runs silently on startup)."""
    if not is_windows():
        return False, "Desktop shortcuts are only supported on Windows."
    try:
        desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
        if not desktop.exists():
            # Fallback for OneDrive-redirected Desktop
            onedrive = os.environ.get("OneDrive")
            if onedrive and (Path(onedrive) / "Desktop").exists():
                desktop = Path(onedrive) / "Desktop"
            else:
                return False, "Could not locate your Desktop folder."

        shortcut_path = desktop / f"{APP_NAME}.lnk"
        if getattr(sys, "frozen", False):
            target = sys.executable
            args = ""
            workdir = str(Path(sys.executable).parent)
            icon_loc = f"{sys.executable},0"
        else:
            target = sys.executable
            entry = str(Path(__file__).resolve().parent.parent / "app.py")
            args = f'"{entry}"'
            workdir = str(Path(entry).parent)
            ico = get_resource_path("assets/app_icon.ico")
            icon_loc = f"{ico},0" if ico.exists() else f"{target},0"

        def _ps_escape(s: str) -> str:
            return s.replace("'", "''")

        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$sc = $ws.CreateShortcut('{_ps_escape(str(shortcut_path))}'); "
            f"$sc.TargetPath = '{_ps_escape(target)}'; "
            f"$sc.Arguments = '{_ps_escape(args)}'; "
            f"$sc.WorkingDirectory = '{_ps_escape(workdir)}'; "
            f"$sc.IconLocation = '{_ps_escape(icon_loc)}'; "
            "$sc.Description = 'Mirror PC audio to multiple Bluetooth earbuds'; "
            "$sc.Save()"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=12,
            creationflags=creationflags,
        )
        if res.returncode == 0 and shortcut_path.exists():
            return True, f"Shortcut created at {shortcut_path}"
        return False, (res.stderr or "Could not create shortcut.").strip()
    except Exception as exc:
        logger.warning("Shortcut creation failed.", exc_info=True)
        return False, str(exc)


def open_windows_settings(uri: str) -> None:
    """Open ms-settings:bluetooth or ms-settings:sound safely."""
    if is_windows():
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            return
        except Exception:
            logger.debug("os.startfile(%s) failed", uri, exc_info=True)
    try:
        webbrowser.open(uri)
    except Exception:
        pass


def open_folder(path: Path) -> None:
    """Open a folder in Explorer (or fallback cleanly)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        if is_windows():
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        logger.warning("Could not open folder %s", path, exc_info=True)


def get_system_summary() -> dict[str, str]:
    """Collect safe, non-personal OS/runtime details for diagnostics."""
    return {
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "arch": platform.machine(),
        "python": platform.python_version(),
        "frozen": str(bool(getattr(sys, "frozen", False))),
        "executable": sys.executable,
    }
