# -*- coding: utf-8 -*-
"""悬浮窗文本内容格式化辅助（纯逻辑无 GUI 依赖，便于跨平台离线单测）。"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple


def _fmt_pct(val: Any) -> str:
    if val is None:
        return "--"
    try:
        return f"{float(val) * 100:.0f}%"
    except (TypeError, ValueError):
        return str(val)


def _fmt_num(val: Any) -> str:
    if val is None:
        return "--"
    try:
        num = float(val)
    except (TypeError, ValueError):
        return str(val)
    if abs(num) >= 1_000_000:
        return f"{num / 1_000_000:.2f}M"
    if abs(num) >= 1_000:
        return f"{num / 1_000:.1f}K"
    return f"{num:.0f}"


def tabs_for_source(source: str) -> Tuple[Tuple[str, str], ...]:
    """返回不同数据源对应的标签页 `(key, 标题)` 列表。"""
    if source == "arena":
        return (
            ("overview", "态势"),
            ("thoughts", "思维链"),
            ("diplomacy", "密电"),
            ("executions", "落令"),
        )
    if source == "mcp":
        return (
            ("overview", "总览"),
            ("calls", "调用流"),
        )
    return (("overview", "待机"),)


def format_tab_body(view: Dict[str, Any], tab_key: str) -> str:
    """将规整后的 HUD 视图模型渲染为高密度暗黑控制台文本。"""
    source = str(view.get("source") or "offline")
    if not view.get("connected") or source == "offline":
        return (
            "未检测到活跃数据源。\n\n"
            "• 多国竞技场：python clausewitz.py arena --overlay ...\n"
            "  （默认监听 127.0.0.1:18420）\n"
            "• 单人 MCP：  python clausewitz.py serve --overlay\n"
            "  （默认监听 127.0.0.1:18421）\n\n"
            "提示：按 F9 随时显隐，按 F10 切换鼠标穿透/交互。"
        )
    if source == "arena":
        return _format_arena_tab(view, tab_key)
    return _format_mcp_tab(view, tab_key)


def _format_arena_tab(view: Dict[str, Any], tab_key: str) -> str:
    if tab_key == "thoughts":
        items = list(reversed(view.get("thoughts") or []))
        if not items:
            return "暂无大模型思维链记录，等待下一轮慢脑思考..."
        lines: List[str] = []
        for it in items[:10]:
            flag = "OK" if it.get("ok") else "ERR"
            ms = it.get("think_ms")
            ms_txt = f"{ms:.0f}ms" if isinstance(ms, (int, float)) else "--"
            body = it.get("thought_summary") or it.get("error") or "(无摘要)"
            lines.append(f"[{it.get('tag')}] {it.get('date') or ''} · {flag} · {ms_txt}")
            lines.append(f"  {body}")
        return "\n".join(lines)

    if tab_key == "diplomacy":
        cables = list(reversed(view.get("diplomacy") or []))
        if not cables:
            return "暂无秘密外交电报。可在下方选择目标国直接发报！"
        lines = []
        for c in cables[:12]:
            mark = "★" if c.get("human") else "•"
            lines.append(f"{mark} {c.get('from')} -> {c.get('to')}  ({c.get('date') or ''})")
            lines.append(f"  {c.get('content')}")
        return "\n".join(lines)

    if tab_key == "executions":
        rows = list(reversed(view.get("executions") or []))
        if not rows:
            return "暂无快脑 H1 落令记录。"
        lines = []
        for r in rows[:14]:
            us = r.get("elapsed_us")
            us_txt = f" {us}us" if us is not None else ""
            reason = f" ({r.get('reason')})" if r.get("reason") else ""
            lines.append(f"[{r.get('tag')}] {r.get('kind')} -> {r.get('status')}{us_txt}{reason}")
        return "\n".join(lines)

    # 默认: overview 态势表
    rows = view.get("countries") or []
    if not rows:
        return "正在等待首帧多国快照..."
    lines = ["国家   角色/大脑         民/军/船   师数  战态"]
    lines.append("─" * 48)
    for r in rows:
        fac = f"{r['civ']}/{r['mic']}/{r['dockyards']}"
        war = "交战" if r.get("at_war") else "和平"
        lbl = str(r.get("label") or r["tag"])[:14]
        lines.append(f"{r['tag']:<5} {lbl:<16} {fac:<10} {r['divisions']:<5} {war}")
    latest_cables = view.get("diplomacy") or []
    if latest_cables:
        c = latest_cables[-1]
        lines.append("")
        lines.append(f"最新密电: {c.get('from')}->{c.get('to')}: {str(c.get('content') or '')[:46]}")
    return "\n".join(lines)


def _format_mcp_tab(view: Dict[str, Any], tab_key: str) -> str:
    if tab_key == "calls":
        calls = list(reversed(view.get("mcp_calls") or []))
        if not calls:
            return "尚无 MCP 工具调用记录。"
        lines: List[str] = []
        for c in calls[:14]:
            mark = "✓" if c.get("ok") else "✗"
            ms_val = float(c.get("elapsed_ms") or 0.0)
            lines.append(f"{mark} {c.get('tool')} ({ms_val:.0f}ms)")
            if c.get("summary"):
                lines.append(f"  {c.get('summary')}")
        return "\n".join(lines)

    c = view.get("mcp_country") or {}
    lines = [
        f"通道: {view.get('transport_label', '--')}   状态: {view.get('status', '--')}",
    ]
    if view.get("running_call"):
        rs_val = float(view.get("running_s") or 0.0)
        lines.append(f"执行中: {view['running_call']} ({rs_val:.1f}s)")
    if c:
        lines.append(
            f"国家: {c.get('tag') or '--'}   工坊(民/军/船): "
            f"{c.get('civ', 0)}/{c.get('mic', 0)}/{c.get('dockyards', 0)}"
        )
        lines.append(
            f"PP: {_fmt_num(c.get('pp'))}   稳定: {_fmt_pct(c.get('stability'))}   "
            f"战支: {_fmt_pct(c.get('war_support'))}   人力: {_fmt_num(c.get('manpower'))}"
        )
    else:
        lines.append("等待接入运行中的 hoi4.exe ...")
    rds = view.get("mcp_reddots") or []
    lines.append("")
    if not rds:
        lines.append("红点待办: 无阻塞项 ✓")
    else:
        lines.append(f"红点待办 ({len(rds)}):")
        for rd in rds[:8]:
            sev = "!" if str(rd.get("severity") or "").lower() in ("strict", "block", "blocking") else "•"
            lines.append(f"  {sev} [{rd.get('code')}] {rd.get('message')}")
    return "\n".join(lines)
