# -*- coding: utf-8 -*-
"""L3 运行时访问桥接：向 L4 `mcp/` 协议入口壳统一暴露 L2 `autopilot` 与 L3 `compact` 能力。"""
from __future__ import annotations


def get_autopilot():
    """返回并注册 L2 `autopilot` 包，确保 Game 门面与 housekeep 的 L1 钩子就绪。"""
    import autopilot as _ap
    return _ap


def get_reddots():
    """返回权威红点引擎模块（`autopilot.reddots.engine`）。"""
    from autopilot.reddots import engine as _rd
    return _rd


def get_turnloop():
    """返回权威等待循环模块（`autopilot.turnloop.loop`）。"""
    from autopilot.turnloop import loop as _tl
    return _tl


def get_turnengine():
    """返回权威 Compact 回合引擎模块（`mcp_server.compact.runner`）。"""
    from mcp_server.compact import runner as _te
    return _te


def get_transport_status(mode: str | None = None):
    """返回当前单人 MCP 命令传输通道状态（`winject` / `dll` / `auto` 及 DLL 连接快照）。"""
    from engine_abi.transport import describe_transport_status
    return describe_transport_status(mode)


_MCP_TELEMETRY = None
_MCP_TELEMETRY_SRV = None
_MCP_OVERLAY_PROC = None
_ATEXIT_REGISTERED = False


def stop_mcp_telemetry() -> None:
    """停止单人 MCP 本地遥测台并终止由本进程拉起的悬浮窗子进程。"""
    global _MCP_TELEMETRY_SRV, _MCP_OVERLAY_PROC
    import subprocess
    import sys

    proc = _MCP_OVERLAY_PROC
    _MCP_OVERLAY_PROC = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"[mcp-overlay] 强制终止悬浮窗异常: {exc}", file=sys.stderr)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"[mcp-overlay] 退出清理子进程异常: {exc}", file=sys.stderr)
    srv = _MCP_TELEMETRY_SRV
    _MCP_TELEMETRY_SRV = None
    if srv is not None:
        try:
            srv.stop()
        except (OSError, RuntimeError) as exc:
            print(f"[mcp-telemetry] 停止遥测服务异常: {exc}", file=sys.stderr)


def _ensure_cleanup_hook() -> None:
    global _ATEXIT_REGISTERED
    if not _ATEXIT_REGISTERED:
        import atexit
        atexit.register(stop_mcp_telemetry)
        _ATEXIT_REGISTERED = True


def _resolve_telemetry_port(port: int | None) -> int:
    import os
    from mcp_server.overlay.mcp_telemetry import DEFAULT_MCP_TELEMETRY_PORT
    if port is not None:
        return int(port)
    raw_port = os.environ.get("HOI4_MCP_TELEMETRY_PORT", str(DEFAULT_MCP_TELEMETRY_PORT)).strip()
    try:
        return int(raw_port)
    except ValueError:
        return DEFAULT_MCP_TELEMETRY_PORT


def start_mcp_telemetry(
    game_getter,
    *,
    busy_check=None,
    call_info_getter=None,
    profile: str = "full",
    port: int | None = None,
    launch_overlay: bool = False,
):
    """幂等启动单人 MCP 轻量本地遥测台（默认 127.0.0.1:18421，端口 < 0 禁用，端口冲突优雅降级）。"""
    global _MCP_TELEMETRY, _MCP_TELEMETRY_SRV, _MCP_OVERLAY_PROC
    import os
    import sys
    from mcp_server.overlay.mcp_telemetry import McpTelemetry, McpTelemetryServer

    resolved_port = _resolve_telemetry_port(port)
    if resolved_port < 0:
        return None
    if _MCP_TELEMETRY is None:
        _MCP_TELEMETRY = McpTelemetry(profile=profile)
    else:
        _MCP_TELEMETRY.set_profile(profile)
    if _MCP_TELEMETRY_SRV is None:
        srv = McpTelemetryServer(
            _MCP_TELEMETRY,
            game_getter=game_getter,
            busy_check=busy_check,
            call_info_getter=call_info_getter,
            port=resolved_port,
        )
        try:
            url = srv.start()
        except OSError as exc:
            print(f"[mcp-telemetry] 端口 127.0.0.1:{resolved_port} 不可用，已降级跳过遥测台: {exc}", file=sys.stderr)
            return None
        _MCP_TELEMETRY_SRV = srv
        _ensure_cleanup_hook()
    else:
        url = _MCP_TELEMETRY_SRV.url
    want_overlay = bool(launch_overlay) or os.environ.get("HOI4_MCP_OVERLAY", "0").strip().lower() in (
        "1", "true", "yes", "on"
    )
    if want_overlay and (_MCP_OVERLAY_PROC is None or _MCP_OVERLAY_PROC.poll() is not None):
        from mcp_server.overlay.launcher import spawn_overlay_process
        _MCP_OVERLAY_PROC = spawn_overlay_process(mode="mcp", mcp_url=url)
        _ensure_cleanup_hook()
    return url


def record_mcp_tool_call(
    tool_name: str,
    *,
    ok: bool,
    elapsed_ms: float,
    result=None,
    error: str | None = None,
) -> None:
    """记录最近一次单人 MCP 工具执行结果供悬浮窗展示（未启动遥测时零开销返回）。"""
    if _MCP_TELEMETRY is not None:
        _MCP_TELEMETRY.record_call(
            tool_name,
            ok=ok,
            elapsed_ms=elapsed_ms,
            result=result,
            error=error,
        )
