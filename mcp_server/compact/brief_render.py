# -*- coding: utf-8 -*-
"""高密度回合简报 Markdown 渲染器（按业务段拆分，无巨型函数）。"""
from __future__ import annotations

import importlib
import json
import sys

from .state_guards import _fmt_num


def _render_header_and_banners(data):
    """渲染标题、窗口状态、红点门禁、体检看板、自动驾驶摘要、告警与备战提醒。"""
    lines = []
    meta = data["meta"]
    c = data["country"]
    lines.append(
        "# HOI4 回合简报 | %s | %s (%s) | %s"
        % (meta["date"], c.get("name") or meta["tag"], meta["tag"],
           "暂停" if meta.get("paused") else "运行中")
    )
    win = meta.get("window") or {}
    if sys.platform == "win32" and win:
        wstat = "前台" if win.get("focused") else ("最小化" if win.get("minimized") else "非前台(禁止写命令)")
        lines.append("- 窗口: %s | 时钟源: %s" % (wstat, meta.get("date_source") or "?"))

    _extend_optional_section(lines, data.get("red_dots"), "autopilot.reddots", "format_briefing_section")
    _extend_optional_section(lines, data.get("health_board"), "macros", "format_health_board_markdown")
    ap_summary = data.get("autopilot")
    if isinstance(ap_summary, dict) and ap_summary.get("active"):
        _extend_optional_section(lines, ap_summary, "autopilot", "format_briefing_section")

    if data.get("alerts"):
        slim_alerts = [
            (str(a).strip()[:88].rstrip() + "…") if len(str(a).strip()) > 90 else str(a).strip()
            for a in data["alerts"]
        ]
        lines.append("- **告警**: " + " | ".join(slim_alerts))
    else:
        lines.append("- 告警: 无")

    advisories = data.get("advisories") or []
    if advisories:
        _extend_optional_section(lines, advisories, "milestones", "format_advisories_markdown")
    return lines


def _extend_optional_section(lines, payload, mod_name, fn_name):
    """安全调用外部渲染辅助函数并将结果追加到 lines。"""
    if not payload:
        return
    try:
        mod = importlib.import_module(mod_name)
        extra = getattr(mod, fn_name)(payload)
        if extra:
            lines.extend(extra)
    except Exception as exc:
        import diag as _diag
        _diag.warn("compact.brief_render.section", exc, detail=fn_name)


def _render_core_stats(data):
    """渲染国力、工业、陆军、CB 与正当化进度。"""
    lines = []
    c = data["country"]
    fac = data["factories"]
    army = data["army"]
    xp = c.get("experience") or {}

    pp_str = _fmt_num(c.get("political_power"), 0)
    if c.get("political_power_daily") is not None:
        pp_str += "(+%s/日)" % _fmt_num(c.get("political_power_daily"), 2)
    parts = ["PP=%s" % pp_str]
    if c.get("command_power") is not None:
        parts.append("CP=%s" % _fmt_num(c.get("command_power"), 1))
    parts.extend([
        "稳定=%s%%" % _fmt_num((c.get("stability") or 0) * 100, 1),
        "战支=%s%%" % _fmt_num((c.get("war_support") or 0) * 100, 1),
        "人力=%sk" % _fmt_num((c.get("manpower") or 0) / 1000.0, 0),
        "燃油=%sk" % _fmt_num((c.get("fuel") or 0) / 1000.0, 0),
        "XP(陆/海/空)=%s/%s/%s" % (
            _fmt_num(xp.get("army"), 1),
            _fmt_num(xp.get("navy"), 1),
            _fmt_num(xp.get("air"), 1),
        ),
    ])
    lines.append("- **国力**: " + " | ".join(parts))
    lines.append(
        "- **工业**: 民工=%s(在建线=%s) | 军工=%s(闲置=%s) | 船坞=%s | 州=%s"
        % (
            fac.get("civ_total"), fac.get("construction_queue_len"),
            fac.get("mil_total"), fac.get("mil_free"),
            fac.get("dock_total"), data.get("states_count"),
        )
    )
    shortages = data.get("resource_shortages") or {}
    if isinstance(shortages, dict) and shortages:
        ordered_res = sorted(
            (
                (str(k), float(v))
                for k, v in shortages.items()
                if isinstance(v, (int, float)) and float(v) < 0.0
            ),
            key=lambda kv: kv[1],
        )
        if ordered_res:
            s_text = ", ".join("%s %s" % (k, _fmt_num(v, 1)) for k, v in ordered_res[:5])
            lines.append("- **资源缺额**: %s（可用 trade 进口补齐）" % s_text)
    enemies = data["war"].get("enemies") or []
    lines.append(
        "- **陆军**: 总师=%s | 未编师=%s | 战争=%s%s"
        % (
            army.get("total_divisions"),
            army.get("unassigned_divisions"),
            "是" if data["war"].get("at_war") else "否",
            (" 敌国=" + ",".join(enemies)) if enemies else "",
        )
    )
    wgs_b = data.get("wargoals") or []
    if wgs_b:
        wg_items = [
            "%s(%s)" % (x.get("target") or x.get("target_tag"), x.get("wargoal") or "wargoal")
            for x in wgs_b[:6]
        ]
        lines.append("- **宣战理由 (CB)**: %s（注意会过期！）" % ", ".join(wg_items))
    just_b = data.get("justifying") or []
    if just_b:
        j_items = []
        for x in just_b[:4]:
            extra = []
            if x.get("days_left") is not None:
                extra.append("剩%s天" % _fmt_num(x.get("days_left"), 0))
            if x.get("eta_date"):
                extra.append("ETA %s" % x.get("eta_date"))
            j_items.append("%s(%s)" % (x.get("target"), ", ".join(extra)) if extra else str(x.get("target")))
        lines.append("- **正当化中**: %s" % ", ".join(j_items))
    return lines


def _render_focus_and_research(data):
    """渲染国策状态/候选列表与科研槽位/候选科技。"""
    lines = []
    foc = data["focus"]
    if foc.get("current"):
        lines.append("- **国策**: 进行中 `%s` (%s)" % (foc["current"], foc.get("name") or ""))
    else:
        lines.append("- **国策**: **空闲（必须选择）**")
        cands = data.get("selectable_focuses") or []
        cands_total = int(data.get("selectable_focuses_total") or len(cands))
        if cands:
            shown = cands[:18]
            items = [
                ("`%s`(%s)" % (f.get("key"), f.get("name") or "")) if isinstance(f, dict) else ("`%s`" % f)
                for f in shown
            ]
            extra = cands_total - len(shown)
            tail_more = (" … +%d 条" % extra) if extra > 0 else ""
            lines.append("  - 可选国策(%d): %s%s" % (cands_total, ", ".join(items), tail_more))

    slots = data.get("research") or []
    free_slots = sum(1 for s in slots if not s.get("slot_busy"))
    slot_desc = []
    for s in slots:
        if not s.get("slot_busy"):
            slot_desc.append("槽%s:空" % s.get("slot"))
        else:
            nm = s.get("researching") or "<进行中>"
            pct = s.get("percent")
            slot_desc.append("槽%s:%s(%s%%)" % (s.get("slot"), nm, _fmt_num(pct, 0) if pct is not None else "?"))
    lines.append("- **科研**(空槽=%d/%d): %s" % (free_slots, len(slots), " | ".join(slot_desc)))
    if free_slots > 0 and data.get("research_candidates"):
        lines.append("  - 推荐可选科技: " + ", ".join(data["research_candidates"][:20]))
    return lines


def _format_construction_item(x):
    """格式化单条建造队列摘要项。"""
    pct = x.get("percent")
    if pct is None and x.get("progress") is not None:
        pct = float(x["progress"]) * 100.0
    st_part = (
        ("@州%s" % x["state"])
        if x.get("state") is not None
        else (("@省%s" % x["province"]) if x.get("province") is not None else ("#%s" % x.get("index", "?")))
    )
    lv_n = int(x.get("levels") or 1)
    lv_part = ("×%d" % lv_n) if lv_n > 1 else ""
    tail = ["%s厂" % x.get("factories", 0)]
    if pct is not None:
        tail.append("%s%%" % _fmt_num(pct, 0))
    if x.get("days_left") is not None:
        tail.append("剩%s天" % _fmt_num(x.get("days_left"), 1))
    if x.get("stalled"):
        tail.append("停滞")
    elif x.get("status") == "queued" or x.get("waiting_for_cic"):
        tail.append("排队中")
    bld_label = x.get("building") or (
        ("bld#%s" % x["building_type_id"]) if x.get("building_type_id") is not None else "?"
    )
    return "%s%s%s(%s)" % (bld_label, st_part, lv_part, ",".join(tail))


def _render_industry_and_decisions(data):
    """渲染建造队列、生产线与本国可用决议。"""
    lines = []
    cons = data.get("construction") or []
    cons_total = int(data.get("construction_total") or len(cons))
    if cons:
        shown_c = cons[:8]
        c_items = [_format_construction_item(x) for x in shown_c]
        extra_c = cons_total - len(shown_c)
        more_c = (" | … +%d 条" % extra_c) if extra_c > 0 else ""
        lines.append("- **建造队列(%d)**: %s%s" % (cons_total, " | ".join(c_items), more_c))
    else:
        lines.append("- **建造队列**: **空**")

    prod = data.get("production") or []
    prod_total = int(data.get("production_total") or len(prod))
    if prod:
        shown_p = prod[:12]
        p_items = []
        for x in shown_p:
            is_nav = str(x.get("class") or "") == "CNavalProductionLine"
            cls_tag = "[坞]" if is_nav else ""
            fac_s = (
                "%s/%s厂" % (x.get("factories", 0), x["max_dockyards"])
                if (is_nav and x.get("max_dockyards"))
                else "%s厂" % x.get("factories", 0)
            )
            p_items.append("#%s%s:%s(%s)" % (x.get("index"), cls_tag, x.get("equipment") or "?", fac_s))
        extra_p = prod_total - len(shown_p)
        more_p = (" | … +%d 条" % extra_p) if extra_p > 0 else ""
        lines.append("- **生产线(%d)**: %s%s" % (prod_total, " | ".join(p_items), more_p))

    decs = data.get("decisions_mine") or []
    decs_total = int(data.get("decisions_mine_total") or len(decs))
    if decs:
        shown_d = decs[:10]
        d_items = []
        for d in shown_d:
            meta_parts = []
            if d.get("cost_pp") is not None:
                meta_parts.append("%sPP" % _fmt_num(d.get("cost_pp"), 0))
            if d.get("days") is not None:
                meta_parts.append("%s天" % _fmt_num(d.get("days"), 0))
            suffix = ("(" + ",".join(meta_parts) + ")") if meta_parts else ""
            d_items.append("`%s`%s" % (d.get("key"), suffix))
        extra_d = decs_total - len(shown_d)
        more_d = (" … +%d 条" % extra_d) if extra_d > 0 else ""
        lines.append("- **可用决议(本国 %d)**: %s%s" % (decs_total, ", ".join(d_items), more_d))
    return lines


def _render_events_and_war(data):
    """渲染待处理事件、战区态势摘要与活跃地面战斗。"""
    lines = []
    events = data.get("events") or []
    events_total = int(data.get("events_total") or len(events))
    if events:
        lines.append("\n## ⚠️ 待处理事件(%d)（13 天未答将自动选选项 1）" % events_total)
        shown_e = events[:5]
        for ev in shown_e:
            lines.append("- **%s**: %s" % (ev.get("id"), ev.get("title") or ""))
            for opt in (ev.get("options") or [])[:5]:
                app = opt.get("applicable")
                tag_str = "适用" if app is True else ("不适用" if app is False else "未知")
                lines.append("  - 选项 %s [%s]: %s" % (
                    opt.get("index"), tag_str, opt.get("label") or opt.get("name") or ""
                ))
        extra_e = events_total - len(shown_e)
        if extra_e > 0:
            lines.append("- … 另有 %d 个待处理事件（可用 `hoi4_inspect(events)` 查看）" % extra_e)

    front_summary = data.get("front_summary")
    if data["war"].get("at_war") and isinstance(front_summary, dict):
        try:
            import front_topology as _ft
            ft_lines = _ft.format_brief_section(front_summary)
            if ft_lines:
                lines.append("")
                lines.extend(ft_lines)
        except Exception as exc:
            import diag as _diag
            _diag.warn("compact.brief_render.front_topology", exc)

    combats = data["war"].get("combats") or []
    if combats:
        lines.append("\n## 活跃地面战斗 (%d)" % len(combats))
        for cb in combats[:12]:
            us = cb.get("us") or {}
            them = cb.get("them") or {}
            bub = cb.get("bubble")
            bub_tag = (" [%s]" % bub.upper()[0]) if bub in ("green", "yellow", "red") else ""
            if cb.get("stop_attack_hint"):
                bub_tag += "(停攻)"
            lines.append(
                "- 省%s(%s)%s: 我方%s师(org=%s) vs 敌方%s师(org=%s)"
                % (
                    cb.get("province"), cb.get("terrain") or "?", bub_tag,
                    us.get("front", "?"), _fmt_num(us.get("org"), 0),
                    them.get("front", "?"), _fmt_num(them.get("org"), 0),
                )
            )
    return lines


def _render_tail_sections(data):
    """渲染长期战略备忘、上回合回执与补充深查情报。"""
    lines = []
    if data.get("memo"):
        lines.append("\n## 战略备忘 (memo)\n" + str(data["memo"]).strip())
    if data.get("last_receipt"):
        lines.append("\n## 上回合回执\n" + str(data["last_receipt"]).strip())
    if data.get("extra_inspect"):
        lines.append("\n## 本回合补充情报 (inspect)")
        lines.append(
            "```json\n"
            + json.dumps(data["extra_inspect"], ensure_ascii=False, indent=1, default=str)[:4000]
            + "\n```"
        )
    return lines


def _render_brief_markdown(data):
    """将结构化简报渲染成高密度 Markdown（相比等量 JSON 节省 ~35-45% tokens）。"""
    lines = []
    lines.extend(_render_header_and_banners(data))
    lines.extend(_render_core_stats(data))
    lines.extend(_render_focus_and_research(data))
    lines.extend(_render_industry_and_decisions(data))
    lines.extend(_render_events_and_war(data))
    lines.extend(_render_tail_sections(data))
    return "\n".join(lines)
