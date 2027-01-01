# -*- coding: utf-8 -*-
"""进程外 Win32 透明置顶游戏内悬浮窗主界面（纯标准库 Tkinter + Win32 扩展样式）。"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from mcp_server.overlay.client import OverlayDataClient, normalize_overlay_view
from mcp_server.overlay.formatters import format_tab_body, tabs_for_source
from mcp_server.overlay.win32_tracker import (
    HotkeyEdgeDetector,
    VK_F9,
    VK_F10,
    Win32WindowTracker,
    WindowRect,
    compute_overlay_geometry,
)

_BG = "#0d1422"
_HEADER_BG = "#141f35"
_PANEL_BG = "#10192b"
_BORDER = "#2a3c5c"
_TEXT = "#e2e8f0"
_MUTED = "#94a3b8"
_ACCENT = "#38bdf8"
_OK = "#22c55e"
_WARN = "#f59e0b"
_ERR = "#ef4444"


@dataclass
class OverlayConfig:
    """悬浮窗显示与交互参数。"""

    anchor: str = "top-right"
    alpha: float = 0.88
    width: int = 440
    height: int = 340
    collapsed_height: int = 36
    click_through: bool = False
    standalone: bool = False
    poll_interval_ms: int = 650
    track_interval_ms: int = 90


class OverlayHudApp:
    """SiliconOKW 统一游戏内透明置顶 HUD（支持 Arena 多国观战/交互与单人 MCP）。"""

    def __init__(
        self,
        client: OverlayDataClient,
        config: Optional[OverlayConfig] = None,
        *,
        tracker: Optional[Win32WindowTracker] = None,
    ) -> None:
        import tkinter as tk

        self.tk = tk
        self.client = client
        self.cfg = config or OverlayConfig()
        self.tracker = tracker or Win32WindowTracker()
        self.hotkeys = HotkeyEdgeDetector(self.tracker.is_key_down)

        self.root = tk.Tk()
        self.root.title("SiliconOKW HUD")
        self.root.overrideredirect(True)
        self.root.configure(bg=_BORDER)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", self.cfg.alpha)

        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._latest_view: Dict[str, Any] = normalize_overlay_view(None, source="offline")
        self._last_target: Optional[WindowRect] = None
        self._user_hidden = False
        self._auto_hidden = False
        self._collapsed = False
        self._click_through = bool(self.cfg.click_through)
        self._typing_mode = False
        self._offset: Tuple[int, int] = (0, 0)
        self._drag_origin: Optional[Tuple[int, int, int, int]] = None
        self._active_tab = "overview"
        self._rendered_source = ""
        self._last_body_text = ""
        self._tab_buttons: Dict[str, Any] = {}
        self._cable_targets: List[str] = ["ALL"]
        self._toast_text = "就绪"
        self._pending_toast: Optional[str] = None
        self._last_geom = ""

        self._build_ui()
        self.root.update_idletasks()
        self._apply_win32_style()
        self._position_initial()

        self._poll_thread = threading.Thread(
            target=self._poll_loop, name="siliconokw-overlay-poll", daemon=True
        )
        self._poll_thread.start()
        self.root.after(self.cfg.track_interval_ms, self._tick_ui)

    def _build_ui(self) -> None:
        tk = self.tk
        self._outer = tk.Frame(self.root, bg=_BG, padx=1, pady=1)
        self._outer.pack(fill="both", expand=True)

        self._build_header()
        self._body_frame = tk.Frame(self._outer, bg=_BG)
        self._body_frame.pack(fill="both", expand=True)

        self._tab_bar = tk.Frame(self._body_frame, bg=_HEADER_BG)
        self._tab_bar.pack(fill="x", padx=6, pady=(4, 2))

        self._text = tk.Text(
            self._body_frame, bg=_PANEL_BG, fg=_TEXT, insertbackground=_TEXT,
            relief="flat", wrap="word", font=("Consolas", 9), padx=8, pady=6,
            height=11, highlightthickness=1, highlightbackground=_BORDER,
        )
        self._text.pack(fill="both", expand=True, padx=6, pady=(2, 4))
        self._text.configure(state="disabled")
        self._build_controls()
        self._build_cable_bar()
        self._build_footer()

    def _build_header(self) -> None:
        tk = self.tk
        hdr = tk.Frame(self._outer, bg=_HEADER_BG, height=34)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        self._dot_lbl = tk.Label(hdr, text="●", bg=_HEADER_BG, fg=_WARN, font=("Segoe UI", 10, "bold"))
        self._dot_lbl.pack(side="left", padx=(8, 4))
        self._mode_lbl = tk.Label(hdr, text="待机等待", bg=_HEADER_BG, fg=_ACCENT, font=("Microsoft YaHei UI", 9, "bold"))
        self._mode_lbl.pack(side="left")
        self._date_lbl = tk.Label(hdr, text=" -- ", bg=_HEADER_BG, fg=_TEXT, font=("Consolas", 9, "bold"))
        self._date_lbl.pack(side="left", padx=(8, 4))
        self._pause_badge = tk.Label(hdr, text="", bg=_HEADER_BG, fg=_WARN, font=("Microsoft YaHei UI", 8, "bold"))
        self._pause_badge.pack(side="left")
        for w in (hdr, self._dot_lbl, self._mode_lbl, self._date_lbl, self._pause_badge):
            w.bind("<ButtonPress-1>", self._on_drag_start)
            w.bind("<B1-Motion>", self._on_drag_move)
        btn_kw = dict(bg=_PANEL_BG, fg=_TEXT, activebackground=_BORDER, activeforeground=_TEXT, relief="flat", bd=0, padx=6, pady=1, font=("Segoe UI", 9), cursor="hand2")
        tk.Button(hdr, text="×", command=self.close, **btn_kw).pack(side="right", padx=(2, 6))
        self._fold_btn = tk.Button(hdr, text="−", command=self.toggle_collapse, **btn_kw)
        self._fold_btn.pack(side="right", padx=2)
        self._lock_btn = tk.Button(hdr, text="🔓", command=self.toggle_click_through, **btn_kw)
        self._lock_btn.pack(side="right", padx=2)
        self._pause_btn = tk.Button(hdr, text="⏸", command=lambda: self._dispatch_action({"action": "toggle_pause"}), **btn_kw)
        self._pause_btn.pack(side="right", padx=2)

    def _build_controls(self) -> None:
        tk = self.tk
        bar = tk.Frame(self._body_frame, bg=_BG)
        bar.pack(fill="x", padx=6, pady=(0, 3))
        btn_kw = dict(bg=_HEADER_BG, fg=_TEXT, activebackground=_BORDER, activeforeground=_ACCENT, relief="flat", bd=0, padx=6, pady=2, font=("Microsoft YaHei UI", 8), cursor="hand2")
        tk.Button(bar, text="暂停/继续", command=lambda: self._dispatch_action({"action": "toggle_pause"}), **btn_kw).pack(side="left", padx=(0, 4))
        tk.Label(bar, text="速:", bg=_BG, fg=_MUTED, font=("Microsoft YaHei UI", 8)).pack(side="left")
        for spd in (1, 2, 3, 4, 5):
            tk.Button(bar, text=str(spd), width=2, command=lambda s=spd: self._dispatch_action({"action": "set_speed", "speed": s}), **btn_kw).pack(side="left", padx=1)
        self._switch_btn = tk.Button(bar, text="切源", command=self._toggle_source, **btn_kw)
        self._switch_btn.pack(side="right", padx=(4, 0))
        tk.Button(bar, text="刷新", command=lambda: self._dispatch_action({"action": "refresh"}), **btn_kw).pack(side="right")

    def _build_cable_bar(self) -> None:
        tk = self.tk
        self._cable_bar = tk.Frame(self._body_frame, bg=_BG)
        self._target_var = tk.StringVar(value="ALL")
        self._target_menu = tk.OptionMenu(self._cable_bar, self._target_var, "ALL")
        self._target_menu.configure(
            bg=_HEADER_BG, fg=_ACCENT, activebackground=_BORDER, activeforeground=_TEXT,
            highlightthickness=0, bd=0, font=("Consolas", 8, "bold"), width=5,
        )
        self._target_menu["menu"].configure(bg=_HEADER_BG, fg=_TEXT)
        self._target_menu.pack(side="left", padx=(0, 4))

        self._cable_entry = tk.Entry(
            self._cable_bar, bg=_PANEL_BG, fg=_TEXT, insertbackground=_ACCENT,
            relief="flat", font=("Microsoft YaHei UI", 8),
            highlightthickness=1, highlightbackground=_BORDER,
        )
        self._cable_entry.pack(side="left", fill="x", expand=True, padx=(0, 4), ipady=2)
        self._cable_entry.bind("<Button-1>", self._begin_typing)
        self._cable_entry.bind("<FocusOut>", self._end_typing)
        self._cable_entry.bind("<Return>", self._send_cable)
        self._cable_entry.bind("<Escape>", self._cancel_typing)

        tk.Button(
            self._cable_bar, text="发密电", command=self._send_cable,
            bg=_ACCENT, fg="#08101c", activebackground="#7dd3fc",
            relief="flat", bd=0, padx=8, pady=2, font=("Microsoft YaHei UI", 8, "bold"), cursor="hand2",
        ).pack(side="right")

    def _build_footer(self) -> None:
        tk = self.tk
        foot = tk.Frame(self._body_frame, bg=_HEADER_BG, height=22)
        foot.pack(fill="x", side="bottom")
        foot.pack_propagate(False)
        self._toast_lbl = tk.Label(foot, text="F9显隐 · F10穿透 · 就绪", bg=_HEADER_BG, fg=_MUTED, font=("Microsoft YaHei UI", 8))
        self._toast_lbl.pack(side="left", padx=6)
        btn_kw = dict(bg=_PANEL_BG, fg=_MUTED, relief="flat", bd=0, padx=4, font=("Consolas", 8), cursor="hand2")
        tk.Button(foot, text="+", command=lambda: self._adjust_alpha(0.06), **btn_kw).pack(side="right", padx=(1, 6))
        tk.Button(foot, text="−", command=lambda: self._adjust_alpha(-0.06), **btn_kw).pack(side="right", padx=1)
        tk.Label(foot, text="透明", bg=_HEADER_BG, fg=_MUTED, font=("Microsoft YaHei UI", 8)).pack(side="right", padx=2)

    def _hwnd(self) -> int:
        try:
            return int(self.root.winfo_id())
        except (ValueError, RuntimeError, self.tk.TclError):
            return 0

    def _apply_win32_style(self) -> None:
        hwnd = self._hwnd()
        if hwnd:
            self.tracker.apply_overlay_styles(
                hwnd,
                click_through=self._click_through,
                no_activate=(not self._typing_mode),
            )
        self._lock_btn.configure(
            text="🔒" if self._click_through else "🔓",
            fg=_WARN if self._click_through else _TEXT,
        )

    def _position_initial(self) -> None:
        h = self.cfg.collapsed_height if self._collapsed else self.cfg.height
        self.root.geometry(f"{self.cfg.width}x{h}+60+80")

    def _on_drag_start(self, event: Any) -> None:
        if self._click_through:
            return
        self._drag_origin = (event.x_root, event.y_root, self._offset[0], self._offset[1])

    def _on_drag_move(self, event: Any) -> None:
        if self._drag_origin is None or self._click_through:
            return
        sx, sy, ox, oy = self._drag_origin
        self._offset = (ox + (event.x_root - sx), oy + (event.y_root - sy))
        if self._last_target is None:
            h = self.cfg.collapsed_height if self._collapsed else self.cfg.height
            nx = max(0, self.root.winfo_x() + (event.x_root - sx))
            ny = max(0, self.root.winfo_y() + (event.y_root - sy))
            self._drag_origin = (event.x_root, event.y_root, self._offset[0], self._offset[1])
            self.root.geometry(f"{self.cfg.width}x{h}+{nx}+{ny}")

    def _begin_typing(self, _event: Any = None) -> None:
        if self._click_through:
            return
        self._typing_mode = True
        self._apply_win32_style()
        self.root.focus_force()
        self._cable_entry.focus_set()

    def _end_typing(self, _event: Any = None) -> None:
        if self._typing_mode:
            self._typing_mode = False
            self._apply_win32_style()

    def _cancel_typing(self, _event: Any = None) -> None:
        self._end_typing()
        if self._last_target is not None:
            self.tracker.focus_window(self._last_target.hwnd)

    def _adjust_alpha(self, delta: float) -> None:
        self.cfg.alpha = max(0.45, min(0.98, round(self.cfg.alpha + delta, 2)))
        self.root.attributes("-alpha", self.cfg.alpha)
        self._set_toast(f"透明度 {int(self.cfg.alpha * 100)}%")

    def toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        if self._collapsed:
            self._body_frame.pack_forget()
            self._fold_btn.configure(text="+")
        else:
            self._body_frame.pack(fill="both", expand=True)
            self._fold_btn.configure(text="−")
        self._sync_window_geometry()

    def toggle_click_through(self) -> None:
        self._click_through = not self._click_through
        if self._click_through:
            self._typing_mode = False
        self._apply_win32_style()
        if self._click_through and self._last_target is not None:
            self.tracker.focus_window(self._last_target.hwnd)
        self._set_toast("已锁定鼠标穿透 (F10 解锁)" if self._click_through else "已解锁交互 (F10 锁定穿透)")

    def toggle_visibility(self) -> None:
        self._user_hidden = not self._user_hidden
        if self._user_hidden:
            self.root.withdraw()
        elif not self._auto_hidden:
            self.root.deiconify()
            self._apply_win32_style()

    def _toggle_source(self) -> None:
        cur = self.client.preferred_source or self.client.active_source
        nxt = "mcp" if cur == "arena" else "arena"
        self.client.mode = "auto"
        self.client.set_preferred_source(nxt)
        self._set_toast(f"切换数据源 -> {nxt.upper()}")

    def _set_toast(self, text: str) -> None:
        self._toast_text = str(text)[:42]
        self._toast_lbl.configure(text=f"F9显隐·F10穿透 · {self._toast_text}")

    def _dispatch_action(self, payload: Dict[str, Any]) -> None:
        def _worker() -> None:
            res = self.client.send_action(payload)
            msg = f"{payload.get('action')} 成功" if res.get("ok") else f"失败: {res.get('error', 'unknown')}"
            with self._lock:
                self._pending_toast = msg

        threading.Thread(target=_worker, daemon=True).start()

    def _send_cable(self, _event: Any = None) -> None:
        text = self._cable_entry.get().strip()
        if not text:
            self._set_toast("密电正文不能为空")
            return
        target = self._target_var.get().strip().upper() or "ALL"
        with self._lock:
            sender = str(self._latest_view.get("default_sender") or "HUMAN")
        self._cable_entry.delete(0, "end")
        self._dispatch_action({"action": "send_cable", "from": sender, "to": target, "content": text})
        self._cancel_typing()

    def _poll_loop(self) -> None:
        interval = max(0.25, self.cfg.poll_interval_ms / 1000.0)
        while not self._stop_ev.is_set():
            view = self.client.poll()
            with self._lock:
                self._latest_view = view
            self._stop_ev.wait(interval)

    def _rebuild_tabs_if_needed(self, view: Dict[str, Any]) -> None:
        src = str(view.get("source") or "offline")
        if src == self._rendered_source:
            return
        self._rendered_source = src
        for child in self._tab_bar.winfo_children():
            child.destroy()
        self._tab_buttons.clear()
        tabs = tabs_for_source(src)
        self._active_tab = tabs[0][0]
        for key, label in tabs:
            btn = self.tk.Button(
                self._tab_bar, text=label, relief="flat", bd=0, padx=8, pady=2,
                font=("Microsoft YaHei UI", 8, "bold"), cursor="hand2",
                command=lambda k=key: self._select_tab(k),
            )
            btn.pack(side="left", padx=(0, 3))
            self._tab_buttons[key] = btn
        if src == "arena":
            self._cable_bar.pack(fill="x", padx=6, pady=(0, 4))
        else:
            self._cable_bar.pack_forget()
        self._refresh_tab_styles()

    def _select_tab(self, key: str) -> None:
        self._active_tab = key
        self._refresh_tab_styles()
        self._render_view()

    def _refresh_tab_styles(self) -> None:
        for key, btn in self._tab_buttons.items():
            active = (key == self._active_tab)
            btn.configure(bg=_ACCENT if active else _PANEL_BG, fg="#08101c" if active else _MUTED)

    def _sync_cable_targets(self, targets: List[str]) -> None:
        clean = targets or ["ALL"]
        if clean == self._cable_targets:
            return
        self._cable_targets = list(clean)
        menu = self._target_menu["menu"]
        menu.delete(0, "end")
        for tag in clean:
            menu.add_command(label=tag, command=lambda t=tag: self._target_var.set(t))
        if self._target_var.get() not in clean:
            self._target_var.set(clean[0])

    def _render_view(self) -> None:
        with self._lock:
            view = dict(self._latest_view)
        self._rebuild_tabs_if_needed(view)
        connected = bool(view.get("connected"))
        self._dot_lbl.configure(fg=_OK if connected else _WARN)
        self._mode_lbl.configure(text=view.get("mode_label") or "待机等待")
        self._date_lbl.configure(text=f" {view.get('date') or '--'} ")

        paused = view.get("paused")
        if paused is True:
            self._pause_badge.configure(text="已暂停", fg=_WARN)
            self._pause_btn.configure(text="▶")
        elif paused is False:
            self._pause_badge.configure(text="运行中", fg=_OK)
            self._pause_btn.configure(text="⏸")
        else:
            self._pause_badge.configure(text="", fg=_MUTED)

        if view.get("source") == "arena":
            self._sync_cable_targets(list(view.get("cable_targets") or ["ALL"]))

        dual = bool(view.get("arena_online")) and bool(view.get("mcp_online"))
        self._switch_btn.configure(fg=_ACCENT if dual else _MUTED)

        body = format_tab_body(view, self._active_tab)
        if body != self._last_body_text:
            self._last_body_text = body
            self._text.configure(state="normal")
            self._text.delete("1.0", "end")
            self._text.insert("1.0", body)
            self._text.configure(state="disabled")

    def _sync_window_geometry(self) -> None:
        target = self.tracker.find_target()
        self._last_target = target
        h = self.cfg.collapsed_height if self._collapsed else self.cfg.height
        if target is None:
            if not self.cfg.standalone:
                self._auto_hidden = True
                self.root.withdraw()
                return
            self._auto_hidden = False
            if not self._user_hidden and self.root.state() == "withdrawn":
                self.root.deiconify()
                self._apply_win32_style()
            geom = f"{self.cfg.width}x{h}+{self.root.winfo_x()}+{self.root.winfo_y()}"
            if geom != self._last_geom:
                self._last_geom = geom
                self.root.geometry(geom)
            return
        if target.minimized or not target.visible:
            self._auto_hidden = True
            self.root.withdraw()
            return
        self._auto_hidden = False
        if not self._user_hidden and self.root.state() == "withdrawn":
            self.root.deiconify()
            self._apply_win32_style()
        x, y = compute_overlay_geometry(
            target, self.cfg.width, h, anchor=self.cfg.anchor, offset=self._offset
        )
        geom = f"{self.cfg.width}x{h}+{x}+{y}"
        if geom != self._last_geom:
            self._last_geom = geom
            self.root.geometry(geom)

    def _tick_ui(self) -> None:
        if self._stop_ev.is_set():
            return
        try:
            for vk in self.hotkeys.poll_pressed((VK_F9, VK_F10)):
                if vk == VK_F9:
                    self.toggle_visibility()
                elif vk == VK_F10:
                    self.toggle_click_through()
            with self._lock:
                toast = self._pending_toast
                self._pending_toast = None
            if toast is not None:
                self._set_toast(toast)
            if not self._user_hidden:
                self._sync_window_geometry()
                if not self._auto_hidden:
                    self._render_view()
        except (self.tk.TclError, RuntimeError, TypeError, ValueError, OSError) as exc:
            self._toast_text = f"UI警告: {type(exc).__name__}"
        finally:
            if not self._stop_ev.is_set():
                try:
                    self.root.after(self.cfg.track_interval_ms, self._tick_ui)
                except (self.tk.TclError, RuntimeError):
                    self._stop_ev.set()

    def run(self) -> int:
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.root.mainloop()
        finally:
            self._stop_ev.set()
        return 0

    def close(self) -> None:
        self._stop_ev.set()
        try:
            self.root.destroy()
        except (RuntimeError, self.tk.TclError):
            return


def run_overlay_app(client: OverlayDataClient, config: Optional[OverlayConfig] = None) -> int:
    """启动透明置顶游戏内悬浮窗主循环。"""
    app = OverlayHudApp(client, config)
    return app.run()
