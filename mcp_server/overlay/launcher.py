# -*- coding: utf-8 -*-
"""游戏内透明悬浮窗命令行入口与独立子进程拉起器。"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from typing import List, Optional, Sequence

from mcp_server.overlay.client import DEFAULT_ARENA_URL, DEFAULT_MCP_URL, OverlayDataClient


def build_overlay_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="clausewitz overlay",
        description="SiliconOKW 进程外 Win32 透明置顶游戏内悬浮窗（统一支持 Arena & 单人 MCP）",
    )
    ap.add_argument(
        "--mode",
        choices=("auto", "arena", "mcp"),
        default="auto",
        help="数据源模式：auto 自动发现 Arena/MCP，或强制指定 arena / mcp（默认 auto）",
    )
    ap.add_argument("--arena-url", default=DEFAULT_ARENA_URL, help=f"Arena 观战台基址（默认 {DEFAULT_ARENA_URL}）")
    ap.add_argument("--mcp-url", default=DEFAULT_MCP_URL, help=f"单人 MCP 遥测基址（默认 {DEFAULT_MCP_URL}）")
    ap.add_argument(
        "--anchor",
        choices=("top-right", "top-left", "bottom-right", "bottom-left"),
        default="top-right",
        help="贴合 HOI4 窗口的默认锚角（默认 top-right）",
    )
    ap.add_argument("--alpha", type=float, default=0.88, help="悬浮窗透明度 0.45..0.98（默认 0.88）")
    ap.add_argument("--click-through", action="store_true", help="启动时默认进入鼠标穿透锁定态（F10 解锁交互）")
    ap.add_argument("--standalone", action="store_true", help="未检测到 HOI4 窗口时仍保持显示（便于调试预览）")
    ap.add_argument("--poll-ms", type=int, default=650, help="状态刷新周期毫秒（默认 650）")
    return ap


def spawn_overlay_process(
    *,
    mode: str = "auto",
    arena_url: str = DEFAULT_ARENA_URL,
    mcp_url: str = DEFAULT_MCP_URL,
    anchor: str = "top-right",
    alpha: float = 0.88,
    click_through: bool = False,
    standalone: bool = False,
) -> subprocess.Popen:
    """以独立后台子进程拉起透明悬浮窗，避免干扰 stdio JSON-RPC 或对局主线程。"""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cmd: List[str] = [
        sys.executable,
        "-m",
        "mcp_server.overlay.launcher",
        "--mode",
        str(mode),
        "--arena-url",
        str(arena_url),
        "--mcp-url",
        str(mcp_url),
        "--anchor",
        str(anchor),
        "--alpha",
        str(alpha),
    ]
    if click_through:
        cmd.append("--click-through")
    if standalone:
        cmd.append("--standalone")

    kwargs: dict = {
        "cwd": root,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return subprocess.Popen(cmd, **kwargs)


def run_overlay_cli(argv: Optional[Sequence[str]] = None) -> int:
    args = build_overlay_arg_parser().parse_args(argv)
    from mcp_server.overlay.hud_app import OverlayConfig, run_overlay_app

    client = OverlayDataClient(
        mode=args.mode,
        arena_url=args.arena_url,
        mcp_url=args.mcp_url,
    )
    cfg = OverlayConfig(
        anchor=args.anchor,
        alpha=max(0.45, min(0.98, float(args.alpha))),
        click_through=bool(args.click_through),
        standalone=bool(args.standalone),
        poll_interval_ms=max(250, int(args.poll_ms)),
    )
    return run_overlay_app(client, cfg)


if __name__ == "__main__":
    raise SystemExit(run_overlay_cli())
