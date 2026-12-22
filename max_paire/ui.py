"""Modern CustomTkinter desktop UI & system tray for Max Paire v2.0."""

from __future__ import annotations

import json
import logging
import threading
import urllib.request
import webbrowser
from typing import Any

from . import APP_NAME, APP_VERSION, GITHUB_RELEASES_API, GITHUB_RELEASES_URL, GITHUB_URL
from .config import LATENCY_PRESETS, get_data_dir, load_settings, save_settings
from .devices import AudioDevice, match_device_by_name
from .engine import AudioSyncEngine, TargetSlot
from .win_utils import (
    create_desktop_shortcut,
    get_resource_path,
    is_start_with_windows_enabled,
    is_windows,
    open_folder,
    open_windows_settings,
    set_start_with_windows,
)

logger = logging.getLogger("max_paire.ui")

# Palette tuples: (light, dark)
C_BG = ("#F3F4F9", "#0D0E1A")
C_CARD = ("#FFFFFF", "#161829")
C_CARD_ALT = ("#F7F8FC", "#1C1F34")
C_BORDER = ("#E2E5F0", "#262942")
C_TEXT = ("#111827", "#F3F4F6")
C_MUTED = ("#6B7280", "#9CA3AF")
C_SUBTLE = ("#E9ECF5", "#22253B")
C_PURPLE = "#7C3AED"
C_PURPLE_HOVER = "#6D28D9"
C_PURPLE_SOFT = ("#EDE9FE", "#2E1F5E")
C_PURPLE_TEXT = ("#5B21B6", "#C4B5FD")
C_GREEN = "#10B981"
C_AMBER = "#F59E0B"
C_RED = "#EF4444"
C_RED_HOVER = "#DC2626"
C_SLATE = "#64748B"


def _parse_version(tag: str) -> tuple[int, ...]:
    cleaned = tag.strip().lstrip("vV").split("-", 1)[0]
    parts: list[int] = []
    for seg in cleaned.split("."):
        try:
            parts.append(int(seg))
        except ValueError:
            parts.append(0)
    return tuple(parts or [0])


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m {s:02d}s"
    return f"{m:02d}m {s:02d}s"


class MaxPaireApp:
    """Single-root CustomTkinter desktop application for Max Paire."""

    def __init__(self, start_minimized: bool = False) -> None:
        import customtkinter as ctk
        from tkinter import messagebox

        self._ctk = ctk
        self._messagebox = messagebox

        self.settings = load_settings()
        if is_windows():
            # Keep registry truth in sync with toggle
            self.settings["start_with_windows"] = is_start_with_windows_enabled()

        ctk.set_appearance_mode(self.settings.get("theme", "dark"))
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.root.title(APP_NAME)
        self.root.geometry("700x720")
        self.root.minsize(620, 580)
        self.root.configure(fg_color=C_BG)

        self._apply_window_icon()

        self.engine = AudioSyncEngine()
        self.engine.latency_mode = self.settings.get("latency_mode", "balanced")
        self.engine.auto_reconnect = bool(self.settings.get("auto_reconnect", True))
        self.engine.master_volume = int(self.settings.get("master_volume", 100))

        self._tray_icon: Any = None
        self._closing = False
        self._update_url: str | None = None
        self._last_health_check = 0.0
        self._restored_saved = False
        self._slot_widgets: dict[str, dict[str, Any]] = {}
        self._btn_mute_all: Any = None
        self._save_after_id: str | None = None

        self._build_ui()
        self._bind_shortcuts()
        self._setup_tray()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)

        if start_minimized and self._tray_icon is not None:
            self.root.withdraw()

        # Initial background scan + optional update check
        self._refresh_devices_async(restore_saved=True, auto_start=bool(self.settings.get("auto_start_sync", False)))
        if self.settings.get("check_updates", True):
            self._check_updates_async(silent=True)

        # Smooth UI meter & status polling loop
        self.root.after(120, self._ui_tick)

    def _apply_window_icon(self) -> None:
        ico_path = get_resource_path("assets/app_icon.ico")
        if not ico_path.exists():
            ico_path = get_resource_path("app_icon.ico")
        if is_windows() and ico_path.exists():
            try:
                self.root.iconbitmap(str(ico_path))
            except Exception:
                logger.debug("iconbitmap failed", exc_info=True)

    def _load_logo_image(self, size: int = 36) -> Any | None:
        png_path = get_resource_path("assets/app_icon.png")
        if not png_path.exists():
            png_path = get_resource_path("app_icon.png")
        if not png_path.exists():
            return None
        try:
            from PIL import Image

            img = Image.open(png_path).convert("RGBA")
            return self._ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
        except Exception:
            logger.debug("Logo load failed", exc_info=True)
            return None

    # ── UI Construction ──────────────────────────────────────────────────
    def _build_ui(self) -> None:
        ctk = self._ctk

        # Top header bar
        header = ctk.CTkFrame(self.root, fg_color=C_CARD, corner_radius=0, height=64)
        header.pack(fill="x")
        header.pack_propagate(False)

        header_inner = ctk.CTkFrame(header, fg_color="transparent")
        header_inner.pack(fill="both", expand=True, padx=20)

        brand_left = ctk.CTkFrame(header_inner, fg_color="transparent")
        brand_left.pack(side="left", pady=12)

        self._logo_img = self._load_logo_image(36)
        if self._logo_img is not None:
            ctk.CTkLabel(brand_left, image=self._logo_img, text="").pack(side="left", padx=(0, 10))

        title_stack = ctk.CTkFrame(brand_left, fg_color="transparent")
        title_stack.pack(side="left")

        title_row = ctk.CTkFrame(title_stack, fg_color="transparent")
        title_row.pack(anchor="w")
        ctk.CTkLabel(
            title_row,
            text=APP_NAME,
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            text_color=C_TEXT,
        ).pack(side="left")
        ctk.CTkLabel(
            title_row,
            text=f"v{APP_VERSION}",
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            fg_color=C_PURPLE_SOFT,
            text_color=C_PURPLE_TEXT,
            corner_radius=6,
            padx=6,
            pady=1,
        ).pack(side="left", padx=(8, 0))

        ctk.CTkLabel(
            title_stack,
            text="Multi-device Bluetooth & audio mirroring for Windows",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=C_MUTED,
        ).pack(anchor="w")

        # Header right actions
        brand_right = ctk.CTkFrame(header_inner, fg_color="transparent")
        brand_right.pack(side="right", pady=14)

        self._theme_var = ctk.StringVar(value=self.settings.get("theme", "dark"))
        self._btn_theme = ctk.CTkButton(
            brand_right,
            text="Light" if self._theme_var.get() == "dark" else "Dark",
            width=64,
            height=32,
            corner_radius=8,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._toggle_theme,
        )
        self._btn_theme.pack(side="right", padx=(6, 0))

        ctk.CTkButton(
            brand_right,
            text="Settings",
            width=76,
            height=32,
            corner_radius=8,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._open_settings_dialog,
        ).pack(side="right")

        # Hairline divider under header
        ctk.CTkFrame(self.root, fg_color=C_BORDER, height=1, corner_radius=0).pack(fill="x")

        # Non-blocking update banner (hidden until update found)
        self._update_banner = ctk.CTkFrame(
            self.root, fg_color=C_PURPLE_SOFT, corner_radius=10, height=40
        )
        self._update_banner_lbl = ctk.CTkLabel(
            self._update_banner,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=C_PURPLE_TEXT,
        )
        self._update_banner_lbl.pack(side="left", padx=14, pady=6)
        ctk.CTkButton(
            self._update_banner,
            text="Dismiss",
            width=62,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            hover_color=C_BORDER,
            text_color=C_PURPLE_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            command=lambda: self._update_banner.pack_forget(),
        ).pack(side="right", padx=(4, 10), pady=6)
        ctk.CTkButton(
            self._update_banner,
            text="Download",
            width=78,
            height=26,
            corner_radius=6,
            fg_color=C_PURPLE,
            hover_color=C_PURPLE_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            command=lambda: webbrowser.open(self._update_url or GITHUB_RELEASES_URL),
        ).pack(side="right", padx=4, pady=6)

        # Scroll-safe content wrapper
        body = ctk.CTkFrame(self.root, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=(14, 10))

        # ── Card 1: Default Output (Primary) ──
        card_def = ctk.CTkFrame(
            body, fg_color=C_CARD, corner_radius=14, border_width=1, border_color=C_BORDER
        )
        card_def.pack(fill="x", pady=(0, 12))

        def_top = ctk.CTkFrame(card_def, fg_color="transparent")
        def_top.pack(fill="x", padx=16, pady=(12, 4))

        ctk.CTkLabel(
            def_top,
            text="DEFAULT OUTPUT  ·  PRIMARY",
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=C_PURPLE_TEXT,
        ).pack(side="left")

        quick_row = ctk.CTkFrame(def_top, fg_color="transparent")
        quick_row.pack(side="right")
        ctk.CTkButton(
            quick_row,
            text="Bluetooth",
            width=76,
            height=26,
            corner_radius=7,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            command=lambda: open_windows_settings("ms-settings:bluetooth"),
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            quick_row,
            text="Sound",
            width=60,
            height=26,
            corner_radius=7,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            command=lambda: open_windows_settings("ms-settings:sound"),
        ).pack(side="left")

        def_mid = ctk.CTkFrame(card_def, fg_color="transparent")
        def_mid.pack(fill="x", padx=16, pady=(2, 6))

        self._lbl_default_name = ctk.CTkLabel(
            def_mid,
            text="Scanning audio devices...",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            text_color=C_TEXT,
            anchor="w",
        )
        self._lbl_default_name.pack(side="left", fill="x", expand=True)

        self._lbl_default_meta = ctk.CTkLabel(
            def_mid,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=C_MUTED,
        )
        self._lbl_default_meta.pack(side="right", padx=(8, 0))

        # Master meter + master volume row
        master_row = ctk.CTkFrame(card_def, fg_color="transparent")
        master_row.pack(fill="x", padx=16, pady=(2, 12))

        self._master_meter = ctk.CTkProgressBar(
            master_row,
            height=6,
            corner_radius=3,
            progress_color=C_GREEN,
            fg_color=C_SUBTLE,
        )
        self._master_meter.set(0.0)
        self._master_meter.pack(side="left", fill="x", expand=True, padx=(0, 12))

        self._btn_mute_all = ctk.CTkButton(
            master_row,
            text="Mute All",
            width=70,
            height=24,
            corner_radius=6,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            command=self._toggle_mute_all,
        )
        self._btn_mute_all.pack(side="left", padx=(0, 8))

        ctk.CTkLabel(
            master_row,
            text="Master",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=C_MUTED,
        ).pack(side="left", padx=(0, 4))

        self._master_vol_slider = ctk.CTkSlider(
            master_row,
            from_=0,
            to=150,
            number_of_steps=150,
            width=96,
            height=14,
            button_color=C_PURPLE,
            button_hover_color=C_PURPLE_HOVER,
            progress_color=C_PURPLE,
            command=self._on_master_volume,
        )
        self._master_vol_slider.set(self.engine.master_volume)
        self._master_vol_slider.pack(side="left")

        self._lbl_master_vol = ctk.CTkLabel(
            master_row,
            text=f"{self.engine.master_volume}%",
            width=36,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=C_MUTED,
        )
        self._lbl_master_vol.pack(side="left", padx=(4, 0))

        # ── Card 2: Mirror Targets ──
        card_targets = ctk.CTkFrame(
            body, fg_color=C_CARD, corner_radius=14, border_width=1, border_color=C_BORDER
        )
        card_targets.pack(fill="both", expand=True)

        tgt_header = ctk.CTkFrame(card_targets, fg_color="transparent")
        tgt_header.pack(fill="x", padx=16, pady=(12, 8))

        tgt_title_wrap = ctk.CTkFrame(tgt_header, fg_color="transparent")
        tgt_title_wrap.pack(side="left")
        ctk.CTkLabel(
            tgt_title_wrap,
            text="MIRROR TARGETS",
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=C_PURPLE_TEXT,
        ).pack(side="left")
        self._lbl_target_count = ctk.CTkLabel(
            tgt_title_wrap,
            text="0 devices",
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            fg_color=C_SUBTLE,
            text_color=C_MUTED,
            corner_radius=6,
            padx=7,
            pady=1,
        )
        self._lbl_target_count.pack(side="left", padx=(8, 0))

        tgt_actions = ctk.CTkFrame(tgt_header, fg_color="transparent")
        tgt_actions.pack(side="right")

        ctk.CTkButton(
            tgt_actions,
            text="+ Add Device",
            width=102,
            height=28,
            corner_radius=7,
            fg_color=C_PURPLE,
            hover_color=C_PURPLE_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._open_add_dialog,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            tgt_actions,
            text="Auto-Add BT",
            width=90,
            height=28,
            corner_radius=7,
            fg_color=C_PURPLE_SOFT,
            hover_color=C_BORDER,
            text_color=C_PURPLE_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._auto_add_bt,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            tgt_actions,
            text="Refresh",
            width=66,
            height=28,
            corner_radius=7,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=lambda: self._refresh_devices_async(restore_saved=False),
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            tgt_actions,
            text="Clear",
            width=54,
            height=28,
            corner_radius=7,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=self._clear_targets,
        ).pack(side="left")

        # Scrollable targets list
        self._targets_scroll = ctk.CTkScrollableFrame(
            card_targets,
            fg_color=C_CARD_ALT,
            corner_radius=10,
            border_width=0,
        )
        self._targets_scroll.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        self._render_targets()

        # ── Bottom Docked Sync Controls Bar ──
        footer = ctk.CTkFrame(
            self.root, fg_color=C_CARD, corner_radius=0, border_width=0
        )
        footer.pack(fill="x", side="bottom")
        ctk.CTkFrame(footer, fg_color=C_BORDER, height=1, corner_radius=0).pack(fill="x")

        footer_inner = ctk.CTkFrame(footer, fg_color="transparent")
        footer_inner.pack(fill="x", padx=18, pady=12)

        # Left side: latency mode selector + status text
        left_ctrl = ctk.CTkFrame(footer_inner, fg_color="transparent")
        left_ctrl.pack(side="left", fill="x", expand=True)

        lat_row = ctk.CTkFrame(left_ctrl, fg_color="transparent")
        lat_row.pack(anchor="w")
        ctk.CTkLabel(
            lat_row,
            text="Latency:",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=C_MUTED,
        ).pack(side="left", padx=(0, 8))

        self._latency_seg = ctk.CTkSegmentedButton(
            lat_row,
            values=["Low", "Balanced", "Stable"],
            selected_color=C_PURPLE,
            selected_hover_color=C_PURPLE_HOVER,
            unselected_color=C_SUBTLE,
            unselected_hover_color=C_BORDER,
            text_color=C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._on_latency_mode,
        )
        mode_map = {"low": "Low", "balanced": "Balanced", "stable": "Stable"}
        self._latency_seg.set(mode_map.get(self.engine.latency_mode, "Balanced"))
        self._latency_seg.pack(side="left")

        status_row = ctk.CTkFrame(left_ctrl, fg_color="transparent")
        status_row.pack(anchor="w", pady=(8, 0))

        self._lbl_status_dot = ctk.CTkLabel(
            status_row,
            text="●",
            font=ctk.CTkFont(size=12),
            text_color=C_SLATE,
        )
        self._lbl_status_dot.pack(side="left", padx=(0, 6))

        self._status_var = ctk.StringVar(value="Ready — add your earbuds and press Start Sync")
        ctk.CTkLabel(
            status_row,
            textvariable=self._status_var,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=C_TEXT,
        ).pack(side="left")

        self._info_var = ctk.StringVar(value="")
        ctk.CTkLabel(
            status_row,
            textvariable=self._info_var,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=C_MUTED,
        ).pack(side="left", padx=(10, 0))

        # Right side: big Start/Stop CTA button
        self._btn_sync = ctk.CTkButton(
            footer_inner,
            text="▶  Start Sync",
            width=168,
            height=48,
            corner_radius=12,
            fg_color=C_PURPLE,
            hover_color=C_PURPLE_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
            command=self._toggle_sync,
        )
        self._btn_sync.pack(side="right", padx=(14, 0))

    def _bind_shortcuts(self) -> None:
        self.root.bind("<F5>", lambda _e: self._refresh_devices_async(restore_saved=False))
        self.root.bind("<Control-m>", lambda _e: self._toggle_mute_all())
        self.root.bind("<Control-M>", lambda _e: self._toggle_mute_all())
        self.root.bind("<Control-Return>", lambda _e: self._toggle_sync())

    # ── Render Target Device Cards ───────────────────────────────────────
    def _render_targets(self) -> None:
        ctk = self._ctk
        for child in self._targets_scroll.winfo_children():
            child.destroy()
        self._slot_widgets.clear()

        targets = list(self.engine.targets)
        self._lbl_target_count.configure(
            text=f"{len(targets)} device" + ("" if len(targets) == 1 else "s")
        )

        if not targets:
            empty = ctk.CTkFrame(self._targets_scroll, fg_color="transparent")
            empty.pack(fill="both", expand=True, pady=24, padx=20)

            ctk.CTkLabel(
                empty,
                text="Ready to mirror audio to multiple earbuds",
                font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
                text_color=C_TEXT,
            ).pack(pady=(6, 4))
            ctk.CTkLabel(
                empty,
                text="Your default earbud plays normally — every device you add below plays the same audio in sync.",
                font=ctk.CTkFont(family="Segoe UI", size=11),
                text_color=C_MUTED,
                wraplength=460,
            ).pack(pady=(0, 16))

            steps_frame = ctk.CTkFrame(empty, fg_color="transparent")
            steps_frame.pack(fill="x", padx=12)
            steps = [
                ("1", "Pair & Connect", "Connect your earbuds in Windows Bluetooth Settings"),
                ("2", "Add Earbuds", "Click Auto-Add BT or + Add Device above"),
                ("3", "Start Sync", "Press the purple Start Sync button — done!"),
            ]
            for num, title, desc in steps:
                row = ctk.CTkFrame(
                    steps_frame,
                    fg_color=C_CARD,
                    corner_radius=10,
                    border_width=1,
                    border_color=C_BORDER,
                )
                row.pack(fill="x", pady=4)
                badge = ctk.CTkLabel(
                    row,
                    text=num,
                    width=26,
                    height=26,
                    corner_radius=13,
                    fg_color=C_PURPLE,
                    text_color="#FFFFFF",
                    font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
                )
                badge.pack(side="left", padx=12, pady=10)
                txt = ctk.CTkFrame(row, fg_color="transparent")
                txt.pack(side="left", fill="x", expand=True, pady=8)
                ctk.CTkLabel(
                    txt,
                    text=title,
                    font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                    text_color=C_TEXT,
                    anchor="w",
                ).pack(anchor="w")
                ctk.CTkLabel(
                    txt,
                    text=desc,
                    font=ctk.CTkFont(family="Segoe UI", size=10),
                    text_color=C_MUTED,
                    anchor="w",
                ).pack(anchor="w")
            return

        for slot in targets:
            self._build_target_card(slot)

    def _build_target_card(self, slot: TargetSlot) -> None:
        ctk = self._ctk
        key = slot.device.key

        card = ctk.CTkFrame(
            self._targets_scroll,
            fg_color=C_CARD,
            corner_radius=11,
            border_width=1,
            border_color=C_BORDER,
        )
        card.pack(fill="x", pady=5, padx=2)

        # Top row: status dot, device name, category tag, level meter, test, remove
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(10, 4))

        dot_color = self._status_color(slot.status)
        lbl_dot = ctk.CTkLabel(
            top, text="●", font=ctk.CTkFont(size=12), text_color=dot_color, width=16
        )
        lbl_dot.pack(side="left", padx=(0, 6))

        ctk.CTkLabel(
            top,
            text=slot.device.clean_name,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=C_TEXT,
            anchor="w",
        ).pack(side="left")

        cat_colors = {
            "BT": (("#DCFCE7", "#143528"), ("#166534", "#6EE7B7")),
            "CALL": (("#FEF3C7", "#3B280D"), ("#92400E", "#FCD34D")),
            "VIRTUAL": (("#FEF3C7", "#3B280D"), ("#92400E", "#FCD34D")),
            "WIRED": (("#E0F2FE", "#102A3C"), ("#075985", "#7DD3FC")),
        }
        badge_bg, badge_fg = cat_colors.get(slot.device.category, (C_SUBTLE, C_MUTED))
        ctk.CTkLabel(
            top,
            text=slot.device.category_label,
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            fg_color=badge_bg,
            text_color=badge_fg,
            corner_radius=5,
            padx=6,
            pady=1,
        ).pack(side="left", padx=(8, 0))

        # Right buttons on top row
        ctk.CTkButton(
            top,
            text="✕",
            width=26,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=C_SUBTLE,
            text_color=C_MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda k=key: self._remove_target(k),
        ).pack(side="right", padx=(4, 0))

        ctk.CTkButton(
            top,
            text="Test",
            width=46,
            height=24,
            corner_radius=6,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            command=lambda k=key: self._play_test(k),
        ).pack(side="right", padx=(6, 0))

        lbl_state = ctk.CTkLabel(
            top,
            text=self._slot_state_label(slot),
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=C_MUTED,
        )
        lbl_state.pack(side="right", padx=(6, 0))

        # Hands-Free warning banner inside card
        if slot.device.is_hands_free:
            ctk.CTkLabel(
                card,
                text="⚠  Hands-Free call profile (8kHz mono). Pick the 'Stereo' / 'Headphones' entry for crisp music quality.",
                font=ctk.CTkFont(family="Segoe UI", size=10),
                text_color=C_AMBER,
                anchor="w",
            ).pack(fill="x", padx=34, pady=(0, 2))

        # Live level meter bar
        meter = ctk.CTkProgressBar(
            card,
            height=4,
            corner_radius=2,
            progress_color=C_PURPLE,
            fg_color=C_SUBTLE,
        )
        meter.set(slot.level)
        meter.pack(fill="x", padx=14, pady=(2, 6))

        # Bottom controls row: Mute | Volume slider | Delay slider
        ctrl = ctk.CTkFrame(card, fg_color="transparent")
        ctrl.pack(fill="x", padx=12, pady=(0, 10))

        btn_mute = ctk.CTkButton(
            ctrl,
            text="Muted" if slot.muted else "Mute",
            width=54,
            height=24,
            corner_radius=6,
            fg_color=C_RED if slot.muted else C_SUBTLE,
            hover_color=C_RED_HOVER if slot.muted else C_BORDER,
            text_color="#FFFFFF" if slot.muted else C_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            command=lambda k=key: self._toggle_target_mute(k),
        )
        btn_mute.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(
            ctrl,
            text="Vol",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=C_MUTED,
        ).pack(side="left", padx=(0, 4))

        lbl_vol = ctk.CTkLabel(
            ctrl,
            text=f"{slot.volume}%",
            width=36,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=C_TEXT,
        )

        vol_slider = ctk.CTkSlider(
            ctrl,
            from_=0,
            to=150,
            number_of_steps=150,
            height=14,
            button_color=C_PURPLE,
            button_hover_color=C_PURPLE_HOVER,
            progress_color=C_PURPLE,
            command=lambda val, k=key, lbl=lbl_vol: self._on_target_volume(k, val, lbl),
        )
        vol_slider.set(slot.volume)
        vol_slider.pack(side="left", fill="x", expand=True, padx=(0, 4))
        lbl_vol.pack(side="left", padx=(0, 12))

        ctk.CTkLabel(
            ctrl,
            text="Delay",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=C_MUTED,
        ).pack(side="left", padx=(0, 4))

        lbl_delay = ctk.CTkLabel(
            ctrl,
            text=f"{slot.delay_ms}ms",
            width=42,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=C_TEXT,
        )

        delay_slider = ctk.CTkSlider(
            ctrl,
            from_=0,
            to=500,
            number_of_steps=100,
            width=110,
            height=14,
            button_color=C_PURPLE,
            button_hover_color=C_PURPLE_HOVER,
            progress_color=C_PURPLE,
            command=lambda val, k=key, lbl=lbl_delay: self._on_target_delay(k, val, lbl),
        )
        delay_slider.set(slot.delay_ms)
        delay_slider.pack(side="left", padx=(0, 4))
        lbl_delay.pack(side="left")

        self._slot_widgets[key] = {
            "dot": lbl_dot,
            "state": lbl_state,
            "meter": meter,
            "mute_btn": btn_mute,
        }

    @staticmethod
    def _status_color(status: str) -> str:
        if status == "active":
            return C_GREEN
        if status == "reconnecting":
            return C_AMBER
        if status == "error":
            return C_RED
        return C_SLATE

    @staticmethod
    def _slot_state_label(slot: TargetSlot) -> str:
        if slot.status == "active":
            return f"{slot.stream_rate // 1000}kHz" if slot.stream_rate % 1000 == 0 else f"{slot.stream_rate/1000:.1f}kHz"
        if slot.status == "reconnecting":
            return "Reconnecting..."
        if slot.status == "error":
            return "Error"
        return "Ready"

    # ── Device Scanning & Actions ────────────────────────────────────────
    def _refresh_devices_async(self, restore_saved: bool = False, auto_start: bool = False) -> None:
        def _worker() -> None:
            default_dev, devices, warning = self.engine.refresh_devices()
            self.root.after(
                0,
                lambda: self._on_devices_refreshed(default_dev, devices, warning, restore_saved, auto_start),
            )

        threading.Thread(target=_worker, daemon=True).start()

    def _on_devices_refreshed(
        self,
        default_dev: AudioDevice | None,
        devices: list[AudioDevice],
        warning: str | None,
        restore_saved: bool,
        auto_start: bool,
    ) -> None:
        if default_dev is not None:
            self._lbl_default_name.configure(text=default_dev.clean_name)
            ch_lbl = "Stereo" if default_dev.max_output_channels == 2 else f"{default_dev.max_output_channels}ch"
            self._lbl_default_meta.configure(text=f"{default_dev.default_sample_rate} Hz  ·  {ch_lbl}")
        else:
            self._lbl_default_name.configure(text="No default output device found")
            self._lbl_default_meta.configure(text="Connect audio device")

        if warning and not self.engine.running:
            self._status_var.set(warning)
        elif not self.engine.running:
            bt_count = sum(1 for d in devices if d.category == "BT" and not d.is_default)
            self._status_var.set(
                f"Found {bt_count} other Bluetooth device(s) — ready" if bt_count else f"Found {len(devices)} audio output device(s)"
            )

        # Restore remembered devices once on startup
        if restore_saved and not self._restored_saved and self.settings.get("remember_devices", True):
            self._restored_saved = True
            saved = self.settings.get("saved_devices", [])
            added_any = False
            for entry in saved:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("name") or entry.get("clean_name") or "")
                dev = match_device_by_name(devices, name)
                if dev is not None and not dev.is_default:
                    slot = self.engine.add_target(
                        dev,
                        volume=int(entry.get("volume", 100)),
                        muted=bool(entry.get("muted", False)),
                        delay_ms=int(entry.get("delay_ms", 0)),
                    )
                    if slot is not None:
                        added_any = True
            if added_any:
                self._render_targets()
                if auto_start and not self.engine.running:
                    self._toggle_sync()

    def _save_devices(self, debounced: bool = False) -> None:
        if not self.settings.get("remember_devices", True):
            return
        if debounced:
            if self._save_after_id is not None:
                try:
                    self.root.after_cancel(self._save_after_id)
                except Exception:
                    pass
            self._save_after_id = self.root.after(250, lambda: self._save_devices(debounced=False))
            return
        self._save_after_id = None
        self.settings["saved_devices"] = self.engine.get_saved_devices()
        save_settings(self.settings)

    def _auto_add_bt(self) -> None:
        added = 0
        for dev in self.engine.all_devices:
            if dev.is_default or dev.category != "BT":
                continue
            if self.engine.add_target(dev) is not None:
                added += 1
        if added:
            self._render_targets()
            self._save_devices()
            self._status_var.set(f"Auto-added {added} Bluetooth device(s)!")
        else:
            self._messagebox.showinfo(
                APP_NAME,
                "No additional Bluetooth earbuds/speakers found.\n\n"
                "Pair them in Windows Bluetooth Settings, then click Refresh.",
                parent=self.root,
            )

    def _open_add_dialog(self) -> None:
        ctk = self._ctk
        existing_keys = {t.device.key for t in self.engine.targets}
        all_candidates = [d for d in self.engine.all_devices if d.key not in existing_keys and not d.is_default]

        if not all_candidates:
            self._messagebox.showinfo(
                APP_NAME,
                "No other audio output devices available.\n\n"
                "Pair your earbuds in Windows Bluetooth Settings, then click Refresh.",
                parent=self.root,
            )
            return

        dlg = ctk.CTkToplevel(self.root)
        dlg.title("Add Mirror Devices")
        dlg.geometry("500x480")
        dlg.minsize(420, 380)
        dlg.configure(fg_color=C_BG)
        dlg.transient(self.root)
        dlg.grab_set()

        top = ctk.CTkFrame(dlg, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(16, 8))
        ctk.CTkLabel(
            top,
            text="Select one or more devices to mirror audio to",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            text_color=C_TEXT,
            anchor="w",
        ).pack(anchor="w")

        search_var = ctk.StringVar(value="")
        search_entry = ctk.CTkEntry(
            top,
            textvariable=search_var,
            placeholder_text="Search earbuds, speakers, headphones...",
            height=34,
            corner_radius=8,
        )
        search_entry.pack(fill="x", pady=(8, 6))

        hide_call_var = ctk.BooleanVar(value=bool(self.settings.get("hide_call_devices", True)))
        hide_virt_var = ctk.BooleanVar(value=bool(self.settings.get("hide_virtual_devices", True)))
        filter_row = ctk.CTkFrame(top, fg_color="transparent")
        filter_row.pack(fill="x")

        list_frame = ctk.CTkScrollableFrame(
            dlg, fg_color=C_CARD, corner_radius=10, border_width=1, border_color=C_BORDER
        )
        list_frame.pack(fill="both", expand=True, padx=18, pady=(0, 10))

        checks: dict[str, tuple[Any, AudioDevice]] = {}

        def _populate(*_args: Any) -> None:
            for w in list_frame.winfo_children():
                w.destroy()
            q = search_var.get().strip().lower()
            shown = 0
            for d in all_candidates:
                if hide_call_var.get() and d.category == "CALL":
                    continue
                if hide_virt_var.get() and d.category == "VIRTUAL":
                    continue
                if q and q not in d.clean_name.lower() and q not in d.category_label.lower():
                    continue
                if d.key in checks:
                    var = checks[d.key][0]
                else:
                    var = ctk.BooleanVar(value=(d.category == "BT"))
                    checks[d.key] = (var, d)
                row = ctk.CTkFrame(list_frame, fg_color=C_CARD_ALT, corner_radius=8)
                row.pack(fill="x", pady=3, padx=2)
                cb = ctk.CTkCheckBox(
                    row,
                    text=f"{d.clean_name}  ({d.category_label} · {d.default_sample_rate // 1000}kHz)",
                    variable=var,
                    fg_color=C_PURPLE,
                    hover_color=C_PURPLE_HOVER,
                    text_color=C_TEXT,
                    font=ctk.CTkFont(family="Segoe UI", size=11),
                )
                cb.pack(side="left", padx=10, pady=10, fill="x", expand=True)
                shown += 1
            if shown == 0:
                ctk.CTkLabel(
                    list_frame,
                    text="No matching devices. Try unchecking filters above.",
                    font=ctk.CTkFont(family="Segoe UI", size=11),
                    text_color=C_MUTED,
                ).pack(pady=30)

        ctk.CTkCheckBox(
            filter_row,
            text="Hide Hands-Free (Call)",
            variable=hide_call_var,
            fg_color=C_PURPLE,
            hover_color=C_PURPLE_HOVER,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            command=_populate,
        ).pack(side="left", padx=(0, 12))
        ctk.CTkCheckBox(
            filter_row,
            text="Hide Virtual",
            variable=hide_virt_var,
            fg_color=C_PURPLE,
            hover_color=C_PURPLE_HOVER,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            command=_populate,
        ).pack(side="left")

        search_var.trace_add("write", _populate)
        _populate()

        def _confirm() -> None:
            self.settings["hide_call_devices"] = bool(hide_call_var.get())
            self.settings["hide_virtual_devices"] = bool(hide_virt_var.get())
            added = 0
            for var, dev in checks.values():
                if var.get():
                    if self.engine.add_target(dev) is not None:
                        added += 1
            if added:
                self._render_targets()
                self._save_devices()
                self._status_var.set(f"Added {added} device(s)!")
            dlg.destroy()

        btn_bar = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_bar.pack(fill="x", padx=18, pady=(0, 16))
        ctk.CTkButton(
            btn_bar,
            text="Cancel",
            width=90,
            height=36,
            corner_radius=8,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            command=dlg.destroy,
        ).pack(side="right", padx=(8, 0))
        ctk.CTkButton(
            btn_bar,
            text="Add Selected",
            height=36,
            corner_radius=8,
            fg_color=C_PURPLE,
            hover_color=C_PURPLE_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=_confirm,
        ).pack(side="right")

    def _remove_target(self, key: str) -> None:
        self.engine.remove_target(key)
        self._render_targets()
        self._save_devices()

    def _clear_targets(self) -> None:
        if not self.engine.targets:
            return
        if self.engine.running:
            self.engine.stop()
            self._update_sync_button(False)
        self.engine.clear_targets()
        self._render_targets()
        self._save_devices()
        self._status_var.set("Cleared all targets.")

    # ── Per-Device & Master Audio Controls ───────────────────────────────
    def _on_master_volume(self, value: float) -> None:
        vol = int(round(value))
        self.engine.master_volume = vol
        self._lbl_master_vol.configure(text=f"{vol}%")
        self.settings["master_volume"] = vol
        self._save_devices(debounced=True)

    def _toggle_mute_all(self) -> None:
        new_state = not self.engine.master_muted
        self.engine.master_muted = new_state
        if self._btn_mute_all is not None:
            self._btn_mute_all.configure(
                text="Unmute" if new_state else "Mute All",
                fg_color=C_RED if new_state else C_SUBTLE,
                hover_color=C_RED_HOVER if new_state else C_BORDER,
                text_color="#FFFFFF" if new_state else C_TEXT,
            )

    def _on_target_volume(self, key: str, value: float, label: Any) -> None:
        vol = int(round(value))
        self.engine.set_target_volume(key, vol)
        label.configure(text=f"{vol}%")
        self._save_devices(debounced=True)

    def _on_target_delay(self, key: str, value: float, label: Any) -> None:
        ms = int(round(value / 5.0) * 5)
        self.engine.set_target_delay(key, ms)
        label.configure(text=f"{ms}ms")
        self._save_devices(debounced=True)

    def _toggle_target_mute(self, key: str) -> None:
        slot = next((t for t in self.engine.targets if t.device.key == key), None)
        if slot is None:
            return
        new_muted = not slot.muted
        self.engine.set_target_muted(key, new_muted)
        widgets = self._slot_widgets.get(key)
        if widgets:
            widgets["mute_btn"].configure(
                text="Muted" if new_muted else "Mute",
                fg_color=C_RED if new_muted else C_SUBTLE,
                hover_color=C_RED_HOVER if new_muted else C_BORDER,
                text_color="#FFFFFF" if new_muted else C_TEXT,
            )
        self._save_devices()

    def _play_test(self, key: str) -> None:
        ok, msg = self.engine.play_test_chime(key)
        self._status_var.set(msg)
        if not ok:
            self._messagebox.showwarning(APP_NAME, msg, parent=self.root)

    def _on_latency_mode(self, label: str) -> None:
        mode = label.strip().lower()
        if mode in LATENCY_PRESETS:
            self.engine.latency_mode = mode
            self.settings["latency_mode"] = mode
            save_settings(self.settings)
            if self.engine.running:
                self._status_var.set(f"Latency set to {label} — restart sync to apply buffer size.")

    # ── Sync Toggle ──────────────────────────────────────────────────────
    def _toggle_sync(self) -> None:
        if self.engine.running:
            self.engine.stop()
            self._update_sync_button(False)
            self._status_var.set("Stopped. Ready.")
            self._info_var.set("")
            self._lbl_status_dot.configure(text_color=C_SLATE)
            self._render_targets()
            return

        ok, msg = self.engine.start()
        if not ok:
            self._messagebox.showerror(APP_NAME, msg, parent=self.root)
            self._status_var.set("Could not start sync — see message.")
            self._lbl_status_dot.configure(text_color=C_RED)
            return

        self._update_sync_button(True)
        self._lbl_status_dot.configure(text_color=C_GREEN)
        self._status_var.set(msg)
        self._render_targets()

    def _update_sync_button(self, running: bool) -> None:
        if running:
            self._btn_sync.configure(
                text="■  Stop Sync",
                fg_color=C_RED,
                hover_color=C_RED_HOVER,
            )
        else:
            self._btn_sync.configure(
                text="▶  Start Sync",
                fg_color=C_PURPLE,
                hover_color=C_PURPLE_HOVER,
            )

    # ── Live UI Tick (Meters + Health Monitor) ───────────────────────────
    def _ui_tick(self) -> None:
        if self._closing:
            return
        try:
            st = self.engine.get_status()
            self._master_meter.set(st.master_level if st.running else 0.0)

            for slot in self.engine.targets:
                w = self._slot_widgets.get(slot.device.key)
                if not w:
                    continue
                w["meter"].set(slot.level if (st.running and slot.status == "active" and not slot.muted) else 0.0)
                w["dot"].configure(text_color=self._status_color(slot.status))
                w["state"].configure(text=self._slot_state_label(slot))

            if st.running:
                dur = _format_duration(st.uptime_sec)
                self._status_var.set(
                    f"Syncing {st.active_count + 1} device(s)  ·  {dur}"
                )
                fmt = "f32" if st.capture_is_float else "i16"
                self._info_var.set(
                    f"{st.capture_rate // 1000}kHz {st.capture_ch}ch {fmt}  ·  ~{st.latency_ms:.0f}ms"
                )
                # Periodic health & auto-reconnect check every ~1.5s
                import time

                now = time.monotonic()
                if now - self._last_health_check >= 1.5:
                    self._last_health_check = now
                    events = self.engine.poll_health()
                    if events:
                        self._info_var.set(events[-1])
        except Exception:
            logger.debug("UI tick error", exc_info=True)
        finally:
            if not self._closing:
                self.root.after(120, self._ui_tick)

    # ── Theme Toggle ─────────────────────────────────────────────────────
    def _toggle_theme(self) -> None:
        cur = self._theme_var.get()
        nxt = "light" if cur == "dark" else "dark"
        self._theme_var.set(nxt)
        self._ctk.set_appearance_mode(nxt)
        self._btn_theme.configure(text="Light" if nxt == "dark" else "Dark")
        self.settings["theme"] = nxt
        save_settings(self.settings)

    # ── Settings & Diagnostics Dialogs ───────────────────────────────────
    def _open_settings_dialog(self) -> None:
        ctk = self._ctk
        dlg = ctk.CTkToplevel(self.root)
        dlg.title(f"{APP_NAME} — Settings")
        dlg.geometry("460x540")
        dlg.resizable(False, False)
        dlg.configure(fg_color=C_BG)
        dlg.transient(self.root)
        dlg.grab_set()

        card = ctk.CTkFrame(
            dlg, fg_color=C_CARD, corner_radius=12, border_width=1, border_color=C_BORDER
        )
        card.pack(fill="both", expand=True, padx=18, pady=18)

        ctk.CTkLabel(
            card,
            text="Preferences",
            font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
            text_color=C_TEXT,
        ).pack(anchor="w", padx=18, pady=(16, 10))

        toggles = [
            ("start_with_windows", "Start with Windows (minimized to tray)"),
            ("auto_reconnect", "Auto-reconnect when Bluetooth drops"),
            ("auto_start_sync", "Auto-start sync when app opens"),
            ("remember_devices", "Remember last connected devices"),
            ("minimize_to_tray", "Minimize to system tray when closing (X)"),
            ("check_updates", "Check for updates on startup"),
        ]
        vars_map: dict[str, Any] = {}
        for key, label in toggles:
            var = ctk.BooleanVar(value=bool(self.settings.get(key, False)))
            vars_map[key] = var
            sw = ctk.CTkSwitch(
                card,
                text=label,
                variable=var,
                progress_color=C_PURPLE,
                button_color="#FFFFFF",
                font=ctk.CTkFont(family="Segoe UI", size=11),
                text_color=C_TEXT,
                command=lambda k=key, v=var: self._apply_setting_toggle(k, bool(v.get())),
            )
            sw.pack(anchor="w", padx=18, pady=7)

        ctk.CTkFrame(card, fg_color=C_BORDER, height=1).pack(fill="x", padx=18, pady=12)

        ctk.CTkLabel(
            card,
            text="Tools & Support",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=C_TEXT,
        ).pack(anchor="w", padx=18, pady=(0, 8))

        btn_grid = ctk.CTkFrame(card, fg_color="transparent")
        btn_grid.pack(fill="x", padx=18)

        ctk.CTkButton(
            btn_grid,
            text="Diagnostics Report",
            height=34,
            corner_radius=8,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            command=lambda: self._open_diagnostics_dialog(dlg),
        ).grid(row=0, column=0, sticky="ew", padx=(0, 6), pady=4)

        ctk.CTkButton(
            btn_grid,
            text="Open Log Folder",
            height=34,
            corner_radius=8,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            command=lambda: open_folder(get_data_dir()),
        ).grid(row=0, column=1, sticky="ew", padx=(6, 0), pady=4)

        ctk.CTkButton(
            btn_grid,
            text="Desktop Shortcut",
            height=34,
            corner_radius=8,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            command=self._on_create_shortcut,
        ).grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=4)

        ctk.CTkButton(
            btn_grid,
            text="Check Updates",
            height=34,
            corner_radius=8,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            command=lambda: self._check_updates_async(silent=False),
        ).grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=4)

        btn_grid.grid_columnconfigure(0, weight=1)
        btn_grid.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card,
            text=f"{APP_NAME} v{APP_VERSION}  ·  100% offline audio  ·  No tracking or ads",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=C_MUTED,
        ).pack(pady=(16, 2))
        ctk.CTkButton(
            card,
            text="GitHub Repository",
            width=140,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            hover_color=C_SUBTLE,
            text_color=C_PURPLE_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            command=lambda: webbrowser.open(GITHUB_URL),
        ).pack(pady=(0, 12))

    def _apply_setting_toggle(self, key: str, value: bool) -> None:
        self.settings[key] = value
        if key == "auto_reconnect":
            self.engine.auto_reconnect = value
        elif key == "start_with_windows":
            ok = set_start_with_windows(value)
            if not ok and is_windows():
                self._messagebox.showwarning(
                    APP_NAME, "Could not update Windows startup setting.", parent=self.root
                )
        save_settings(self.settings)

    def _on_create_shortcut(self) -> None:
        ok, msg = create_desktop_shortcut()
        if ok:
            self._messagebox.showinfo(APP_NAME, msg, parent=self.root)
        else:
            self._messagebox.showwarning(APP_NAME, msg, parent=self.root)

    def _open_diagnostics_dialog(self, parent: Any) -> None:
        ctk = self._ctk
        report = self.engine.build_diagnostic_report()

        dlg = ctk.CTkToplevel(parent)
        dlg.title(f"{APP_NAME} — Diagnostics")
        dlg.geometry("580x440")
        dlg.configure(fg_color=C_BG)
        dlg.transient(parent)
        dlg.grab_set()

        box = ctk.CTkTextbox(dlg, font=ctk.CTkFont(family="Consolas", size=11))
        box.pack(fill="both", expand=True, padx=16, pady=(16, 10))
        box.insert("1.0", report)
        box.configure(state="disabled")

        def _copy() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(report)
            self._messagebox.showinfo(APP_NAME, "Diagnostic report copied to clipboard!", parent=dlg)

        bar = ctk.CTkFrame(dlg, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(
            bar,
            text="Copy Report",
            height=34,
            corner_radius=8,
            fg_color=C_PURPLE,
            hover_color=C_PURPLE_HOVER,
            text_color="#FFFFFF",
            command=_copy,
        ).pack(side="right", padx=(8, 0))
        ctk.CTkButton(
            bar,
            text="Close",
            height=34,
            width=80,
            corner_radius=8,
            fg_color=C_SUBTLE,
            hover_color=C_BORDER,
            text_color=C_TEXT,
            command=dlg.destroy,
        ).pack(side="right")

    # ── Update Checker (GitHub Releases, non-blocking) ───────────────────
    def _check_updates_async(self, silent: bool = True) -> None:
        def _worker() -> None:
            try:
                req = urllib.request.Request(
                    GITHUB_RELEASES_API,
                    headers={"User-Agent": f"MaxPaire/{APP_VERSION}"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                tag = str(data.get("tag_name", ""))
                url = str(data.get("html_url", GITHUB_RELEASES_URL))
                if tag and _parse_version(tag) > _parse_version(APP_VERSION):
                    self.root.after(0, lambda: self._show_update_banner(tag, url))
                elif not silent:
                    self.root.after(
                        0,
                        lambda: self._messagebox.showinfo(
                            APP_NAME,
                            f"You're running the latest version (v{APP_VERSION})!",
                            parent=self.root,
                        ),
                    )
            except Exception:
                if not silent:
                    self.root.after(
                        0,
                        lambda: self._messagebox.showinfo(
                            APP_NAME,
                            "Could not check for updates right now (offline or rate-limited).",
                            parent=self.root,
                        ),
                    )

        threading.Thread(target=_worker, daemon=True).start()

    def _show_update_banner(self, tag: str, url: str) -> None:
        self._update_url = url
        self._update_banner_lbl.configure(text=f"New version available: {tag}")
        self._update_banner.pack(fill="x", padx=18, pady=(10, 0), before=self._body_frame)

    # ── System Tray ──────────────────────────────────────────────────────
    def _setup_tray(self) -> None:
        try:
            import pystray
            from PIL import Image
        except Exception:
            logger.debug("pystray unavailable; running without system tray.")
            return

        png_path = get_resource_path("assets/app_icon.png")
        if not png_path.exists():
            png_path = get_resource_path("app_icon.png")
        if not png_path.exists():
            return

        try:
            img = Image.open(png_path).convert("RGBA")
            menu = pystray.Menu(
                pystray.MenuItem("Open Max Paire", lambda _i, _it: self.root.after(0, self._show_window), default=True),
                pystray.MenuItem(
                    lambda _it: "Stop Sync" if self.engine.running else "Start Sync",
                    lambda _i, _it: self.root.after(0, self._toggle_sync),
                ),
                pystray.MenuItem(
                    lambda _it: "Unmute All" if self.engine.master_muted else "Mute All",
                    lambda _i, _it: self.root.after(0, self._toggle_mute_all),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", lambda _i, _it: self.root.after(0, self._quit_app)),
            )
            self._tray_icon = pystray.Icon("MaxPaire", img, APP_NAME, menu)
            threading.Thread(target=self._tray_icon.run, daemon=True).start()
        except Exception:
            logger.debug("Failed to initialize system tray icon.", exc_info=True)
            self._tray_icon = None

    def _show_window(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    def _on_close_window(self) -> None:
        if self.settings.get("minimize_to_tray", True) and self._tray_icon is not None:
            self.root.withdraw()
            return
        self._quit_app()

    def _quit_app(self) -> None:
        self._closing = True
        save_settings(self.settings)
        try:
            self.engine.stop()
        except Exception:
            pass
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
            self._tray_icon = None
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        self.root.mainloop()
