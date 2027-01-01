# -*- coding: utf-8 -*-
"""进程外 Win32 透明置顶覆盖层窗口跟踪、穿透样式与热键检测（纯标准库 `ctypes`）。

特点：
  - 模块 import 期零 Win32 调用与零进程探测，Linux / 离线单测可直接导入；
  - 自动定位可见且非 0x0 的 HOI4 主窗口，计算锚定坐标并钳制在窗口边界内；
  - 通过 `WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED` 实现无任务栏透明悬浮窗，
    动态切换 `WS_EX_TRANSPARENT`（鼠标穿透）与 `WS_EX_NOACTIVATE`（不抢游戏焦点）。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

VK_F9 = 0x78
VK_F10 = 0x79


@dataclass(frozen=True)
class WindowRect:
    """目标游戏主窗口几何与可见性快照。"""

    hwnd: int
    left: int
    top: int
    right: int
    bottom: int
    minimized: bool
    visible: bool
    foreground: bool
    title: str = ""

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


def compute_overlay_geometry(
    target: WindowRect,
    overlay_w: int,
    overlay_h: int,
    *,
    anchor: str = "top-right",
    offset: Tuple[int, int] = (0, 0),
    margin_x: int = 16,
    margin_y: int = 64,
) -> Tuple[int, int]:
    """按锚点与用户自定义偏移计算悬浮窗屏幕坐标，并钳制在目标窗口可视范围内。"""
    ow = max(80, int(overlay_w))
    oh = max(32, int(overlay_h))
    dx, dy = int(offset[0]), int(offset[1])
    norm = str(anchor or "top-right").strip().lower()

    if norm == "top-left":
        base_x = target.left + margin_x
        base_y = target.top + margin_y
    elif norm == "bottom-left":
        base_x = target.left + margin_x
        base_y = target.bottom - oh - margin_x
    elif norm == "bottom-right":
        base_x = target.right - ow - margin_x
        base_y = target.bottom - oh - margin_x
    else:
        base_x = target.right - ow - margin_x
        base_y = target.top + margin_y

    x = base_x + dx
    y = base_y + dy
    min_x = target.left + 4
    max_x = max(min_x, target.right - ow - 4)
    min_y = target.top + 4
    max_y = max(min_y, target.bottom - oh - 4)
    return (max(min_x, min(max_x, x)), max(min_y, min(max_y, y)))


def _load_user32() -> Any:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.GetForegroundWindow.restype = wintypes.HWND
    u32.GetParent.argtypes = [wintypes.HWND]
    u32.GetParent.restype = wintypes.HWND
    u32.IsIconic.argtypes = [wintypes.HWND]
    u32.IsIconic.restype = wintypes.BOOL
    u32.IsWindowVisible.argtypes = [wintypes.HWND]
    u32.IsWindowVisible.restype = wintypes.BOOL
    u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u32.GetWindowTextW.restype = ctypes.c_int
    u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u32.GetWindowRect.restype = wintypes.BOOL
    u32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    u32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    u32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    u32.SetWindowPos.restype = wintypes.BOOL
    u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    u32.SetForegroundWindow.restype = wintypes.BOOL
    u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u32.GetAsyncKeyState.restype = ctypes.c_short
    return u32


class Win32WindowTracker:
    """定位 HOI4 主窗口并维护悬浮窗 Win32 透明/置顶/穿透扩展样式。"""

    def __init__(self, title_keyword: str = "hearts of iron") -> None:
        self._keyword = str(title_keyword or "hearts of iron").lower()
        self._u32: Any = None
        self._u32_loaded = False

    def _api(self) -> Any:
        if not self._u32_loaded:
            self._u32 = _load_user32()
            self._u32_loaded = True
        return self._u32

    def find_target(self) -> Optional[WindowRect]:
        u32 = self._api()
        if u32 is None:
            return None
        import ctypes
        from ctypes import wintypes

        candidates: List[Tuple[Tuple[int, int, int, int], WindowRect]] = []
        fg = int(u32.GetForegroundWindow() or 0)
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            buf = ctypes.create_unicode_buffer(256)
            if u32.GetWindowTextW(hwnd, buf, 256) <= 0:
                return True
            title = buf.value
            if self._keyword not in title.lower():
                return True
            vis = bool(u32.IsWindowVisible(hwnd))
            iconic = bool(u32.IsIconic(hwnd))
            rc = wintypes.RECT()
            if not u32.GetWindowRect(hwnd, ctypes.byref(rc)):
                return True
            w = max(0, int(rc.right) - int(rc.left))
            h = max(0, int(rc.bottom) - int(rc.top))
            rect = WindowRect(
                hwnd=int(hwnd),
                left=int(rc.left),
                top=int(rc.top),
                right=int(rc.right),
                bottom=int(rc.bottom),
                minimized=iconic,
                visible=vis,
                foreground=(int(hwnd) == fg),
                title=title,
            )
            score = (int(vis), int(w >= 200 and h >= 200), int(not iconic), w * h)
            candidates.append((score, rect))
            return True

        u32.EnumWindows(enum_proc(_cb), 0)
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    def apply_overlay_styles(
        self,
        hwnd: int,
        *,
        click_through: bool,
        no_activate: bool = True,
    ) -> bool:
        u32 = self._api()
        if u32 is None or not hwnd:
            return False
        top_hwnd = int(u32.GetParent(int(hwnd)) or hwnd)
        cur = int(u32.GetWindowLongPtrW(top_hwnd, GWL_EXSTYLE))
        style = cur | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED
        if click_through:
            style |= WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        if no_activate:
            style |= WS_EX_NOACTIVATE
        else:
            style &= ~WS_EX_NOACTIVATE
        u32.SetWindowLongPtrW(top_hwnd, GWL_EXSTYLE, style)
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED
        return bool(u32.SetWindowPos(top_hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags))

    def focus_window(self, hwnd: int) -> bool:
        u32 = self._api()
        if u32 is None or not hwnd:
            return False
        return bool(u32.SetForegroundWindow(int(hwnd)))

    def is_key_down(self, vk_code: int) -> bool:
        u32 = self._api()
        if u32 is None:
            return False
        return bool(u32.GetAsyncKeyState(int(vk_code)) & 0x8000)


class HotkeyEdgeDetector:
    """无钩子边沿触发全局热键轮询器（默认 F9 显隐、F10 穿透切换）。"""

    def __init__(self, key_down_fn: Any) -> None:
        self._key_down_fn = key_down_fn
        self._prev: dict[int, bool] = {}

    def poll_pressed(self, vk_codes: Tuple[int, ...]) -> List[int]:
        fired: List[int] = []
        for vk in vk_codes:
            down = bool(self._key_down_fn(vk))
            was_down = self._prev.get(vk, False)
            self._prev[vk] = down
            if down and not was_down:
                fired.append(vk)
        return fired
