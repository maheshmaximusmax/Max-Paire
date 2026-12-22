"""CLI / GUI entry point for Max Paire v2.0."""

from __future__ import annotations

import argparse
import sys
import threading
import traceback

from . import APP_NAME, APP_VERSION
from .config import get_log_path, setup_logging
from .win_utils import (
    acquire_single_instance,
    enable_dpi_awareness,
    init_com,
    set_app_user_model_id,
    show_native_error,
)


def _install_crash_hooks(logger) -> None:
    def _excepthook(exc_type, exc_value, exc_tb):
        details = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        logger.critical("Unhandled exception:\n%s", details)
        show_native_error(
            f"{APP_NAME} Error",
            f"An unexpected error occurred:\n\n{exc_value}\n\n"
            f"Log saved to:\n{get_log_path()}",
        )

    def _thread_excepthook(args):
        details = "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        )
        logger.error("Unhandled thread exception in %s:\n%s", args.thread, details)

    sys.excepthook = _excepthook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_excepthook


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION}")
    parser.add_argument(
        "--diag",
        action="store_true",
        help="Print audio & system diagnostic report and exit.",
    )
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="Start minimized to the system tray.",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print version and exit.",
    )
    args = parser.parse_args(argv)

    if args.version:
        print(f"{APP_NAME} {APP_VERSION}")
        return 0

    logger = setup_logging()
    _install_crash_hooks(logger)
    logger.info("Starting %s v%s (args=%s)", APP_NAME, APP_VERSION, args)

    init_com()

    if args.diag:
        from .engine import AudioSyncEngine

        engine = AudioSyncEngine()
        report = engine.build_diagnostic_report()
        logger.info("Diagnostic report:\n%s", report)
        try:
            print(report)
        except Exception:
            pass
        return 0

    if not acquire_single_instance():
        logger.info("Another instance is already running; exiting.")
        return 0

    enable_dpi_awareness()
    set_app_user_model_id()

    try:
        from .ui import MaxPaireApp

        app = MaxPaireApp(start_minimized=args.minimized)
        app.run()
        return 0
    except Exception as exc:
        logger.critical("Fatal startup failure", exc_info=True)
        show_native_error(
            f"{APP_NAME} — Could Not Start",
            f"Max Paire failed to start:\n\n{exc}\n\n"
            f"Diagnostic log saved to:\n{get_log_path()}\n\n"
            "Please share this log at github.com/maheshmaximusmax/Max-Paire/issues",
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
