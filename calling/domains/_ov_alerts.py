# -*- coding: utf-8 -*-
"""全局态势总览轻量告警子模块：按领域拆分内政、经济、陆军、海空、装备与边境检查。"""
from __future__ import annotations

import sys

_XP_ALERT_SPECS = (
    ("army", "陆军", "初始陆军大宗派 / 改师编制 / 设计坦克", "改师编制 / 设计坦克变体（已有主宗派勿覆盖）"),
    ("navy", "海军", "初始海军大宗派 / 改舰船设计", "改舰船设计（已有主宗派勿覆盖）"),
    ("air", "空军", "初始空军大宗派 / 改飞机设计", "改飞机设计（已有主宗派勿覆盖）"),
)

_AIR_NAVY_DEFERRED_MSG = (
    "AIR_NAVY_DEFERRED: 对象索引尚未建立（未启用 fastmem 时首次扫描较慢），"
    "本次跳过空军/海军任务检查 -> 先调 hoi4_air_wings 或 hoi4_inspect(air) "
    "预热索引，下一次 overview 就会带上它们"
)


def _safe_alert_check(fn, *args):
    """隔离单项轻量告警检查的异常，失败时安全降级为空列表以免阻塞总览。"""
    try:
        items = fn(*args)
    except Exception:
        return []
    return list(items) if items else []


# ------------------------------------------------------------------ 内政与科研经验


def _check_focus_idle(cur):
    """检查国策槽是否空置。"""
    if not cur:
        return ["FOCUS_IDLE: 国策槽空置（用 hoi4_selectable_focuses 取候选）"]
    return []


def _check_research_idle(g, tag, slots=None):
    """检查是否存在未安排项目的空置科研槽。"""
    rows = slots if slots is not None else g.research_slots(tag)
    empty = [s["slot"] for s in rows if not s.get("slot_busy")]
    if not empty:
        return []
    return [
        "RESEARCH_IDLE: %d 个科研槽空置 (slot %s)"
        % (len(empty), ", ".join(map(str, empty)))
    ]


def _check_political_power(summary):
    """检查政治点数偏高（>=160）及逼近上限（>=1000，上限 2000）提醒。"""
    pp = summary.get("political_power") or 0
    alerts = []
    if pp >= 160:
        alerts.append("PP_HIGH: 政治点数 %d，可切换法案/任命顾问或点决议" % pp)
    if pp >= 1000:
        alerts.append(
            "PP_CAPPING: 政治点数 %d（>=1000，上限 2000，再攒就浪费 "
            "-> 切法案 / 雇佣军官团顾问 / 点决议）" % pp
        )
    return alerts


def _read_active_doctrines(g, tag):
    """读取各军种当前已激活的大宗派映射；不支持或读取失败时降级为空字典。"""
    if not hasattr(g, "active_grand_doctrines"):
        return {}
    try:
        res = g.active_grand_doctrines(tag) or {}
        return res.get("by_service") or {}
    except Exception:
        return {}


def _check_xp_ready(g, tag, summary):
    """检查陆海空经验是否达到 100 消费阈值，并结合已激活大宗派生成防覆盖提示。"""
    xp = summary.get("experience") or {}
    active_docs = _read_active_doctrines(g, tag)
    alerts = []
    for svc, label, spend_no_doc, spend_has_doc in _XP_ALERT_SPECS:
        val = xp.get(svc)
        if val is not None and val >= 100:
            spend = spend_has_doc if active_docs.get(svc) else spend_no_doc
            alerts.append(
                "XP_READY(%s): %s经验 %.1f（>=100，可花在%s）"
                % (svc, label, val, spend)
            )
    return alerts


# ------------------------------------------------------------------ 建造与工厂产能


def _check_construction(g, tag, summary, cons=None):
    """检查建造队列为空、建造停滞（剔除消费品占用后）或队列偏短告警。"""
    cons_rows = cons if cons is not None else g.construction_queue(tag)
    q = len(cons_rows)
    civ = summary.get("civilian_factories") or 0
    if q == 0:
        return [
            "CIV_FACTORY_IDLE: 建造队列为空，%d 座民工全部闲置 "
            "-> hoi4_add_construction(building='arms_factory'|"
            "'industrial_complex', state=...)" % civ
        ]
    # 1.19.5 单行进度读数偶发滞后，以投入建造的民工总数作为唯一可靠信号。
    assigned = sum(int(row.get("factories") or 0) for row in cons_rows)
    idle = int(civ) - assigned
    from _resource_balance import is_cg_bound_construction
    cg_bound = is_cg_bound_construction(cons_rows, int(civ))
    if assigned == 0 or (not cg_bound and idle >= max(10, int(civ) // 2)):
        return [
            "CONSTRUCTION_STALLED: 队列 %d 项，但只有 %d/%d 座民工投入建造"
            "（其余含消费品工厂，不能计入闲置）-> 检查队列里的州是否还能造，"
            "并用 hoi4_state_detail 核对真实进度" % (q, assigned, civ)
        ]
    if q < 6:
        return ["CONSTRUCTION_LOW: 建造队列仅 %d 项，民工即将闲置" % q]
    return []


def _resolve_factory_counts(g, tag, summary, lines, fcounts):
    """优先复用调用方传入的权威工厂计数，否则现算统一工厂口径。"""
    if isinstance(fcounts, dict):
        return fcounts
    return g._factory_counts(tag, summary, lines)


def _check_mil_factory_idle(fc):
    """检查是否有至少 2 座军工厂闲置未分配。"""
    mil_free = int(fc.get("mil_free") or 0)
    if mil_free < 2:
        return []
    return [
        "MIL_FACTORY_IDLE: %d 座军工厂闲置未分配"
        " -> set_production / create_production_line"
        "（Full: hoi4_set_production_amount / hoi4_add_production_line）"
        % mil_free
    ]


def _check_dockyard_idle(fc):
    """检查是否有至少 2 座船坞闲置未分配。"""
    dock = int(fc.get("dock_total") or 0)
    dock_free = int(fc.get("dock_free") or 0)
    if not (dock and dock_free >= 2):
        return []
    return [
        "DOCKYARD_IDLE: %d/%d 座船坞闲置未分配"
        " -> set_production(line=..., amount=...)"
        "（Full: hoi4_set_production_amount）"
        % (dock_free, dock)
    ]


# ------------------------------------------------------------------ 陆军编组与战线


def _check_unassigned_divisions(g, tag):
    """检查是否存在未编入集团军的散编师。"""
    count = len(g.unassigned_divisions(tag))
    if not count:
        return []
    return ["UNASSIGNED_DIVS: %d 个师未编入集团军" % count]


def _empty_front_ids_for_group(g, aw, order_group):
    """提取单个集团军下所有已画线但未挂载任何师（assigned=0）的前线命令 ID。"""
    found = []
    try:
        for order in aw.orders(g, order_group):
            # armyops_win.orders() 返回 assigned_divisions，同时兼容旧字段 assigned。
            if order.get("type") == 2 and not int(
                order.get("assigned_divisions") or order.get("assigned") or 0
            ):
                found.append(order.get("id"))
    except Exception:
        return found
    return found


def _check_front_no_divisions(g):
    """检查是否存在已画线但一个师都未挂载的前线命令（仅 Windows）。"""
    if sys.platform != "win32":
        return []
    import armyops_win as aw
    empty_fronts = []
    for og in aw.armies(g):
        empty_fronts.extend(_empty_front_ids_for_group(g, aw, og))
    if not empty_fronts:
        return []
    return [
        "FRONT_NO_DIVISIONS: %d 条前线命令 assigned=0"
        "（线画了但一个师都没挂上去）"
        " -> hoi4_assign_divisions(mode='even')"
        % len(empty_fronts)
    ]


def _occupied_division_provinces(g, tag):
    """采集本国当前师团驻扎的省份 ID 集合，读取失败时降级为空集合。"""
    provs = set()
    try:
        for div in g.divisions(tag, limit=400).get("divisions") or []:
            pptr = int(div.get("province_ptr") or "0x0", 16)
            if pptr:
                provs.add(g.p.i32(pptr + 0xA4))
    except Exception:
        return set()
    return provs


def _enemy_border_provinces(g, aw, enemy_tag, my_tag):
    """查询与指定交战国接壤的边境省份集合；异常时返回空集合以跳过该敌国。"""
    try:
        segs = aw.fronts_towards(g, enemy_tag, my_tag)
    except Exception:
        return set()
    border = set()
    for seg in segs:
        border.update(seg.get("border_provinces") or [])
    return border


def _check_border_undefended(g, tag):
    """检查交战状态下的每个敌国方向是否存在无任何驻军的裸边境。"""
    enemies = (g.wars(tag) or {}).get("enemies") or []
    if not enemies:
        return []
    import armyops_win as aw
    my_tag = g._c(tag).tag
    my_provs = _occupied_division_provinces(g, tag)
    undef = []
    for enemy in enemies:
        border = _enemy_border_provinces(g, aw, enemy, my_tag)
        if border and not (border & my_provs):
            undef.append({"enemy": enemy, "border_provinces": len(border)})
    if not undef:
        return []
    summary_txt = ", ".join(
        "%s(%d 省)" % (x["enemy"], x["border_provinces"]) for x in undef
    )
    return [
        "BORDER_UNDEFENDED: 交战国方向边境一个师都没有 —— %s"
        " -> hoi4_deploy_to_border(target_tag=...)" % summary_txt
    ]


# ------------------------------------------------------------------ 空军与海军任务


def _ensure_object_index_ready(g):
    """确认对象索引就绪；启用 Rust fastmem 时自动快速预热，否则保持延迟跳过。"""
    if getattr(g, "_oi", None) is not None:
        return True
    try:
        import fastmem as fm
        if getattr(fm, "AVAILABLE", False):
            _ = g.oi
            return getattr(g, "_oi", None) is not None
    except Exception:
        return False
    return False


def _format_air_no_mission_alert(all_wings):
    """统计可执行战略任务的空军联队空置情况（排除不接战略任务的运输机并附注数量）。"""
    wings = [w for w in all_wings if (w.get("type") or "") != "transport_plane"]
    if not wings:
        return []
    # 1.19.5 PE 实测：+0xA4 为在空出击运行计数而非任务开关，仅依据 mission 判定空置。
    idle = [w for w in wings if not w.get("mission")]
    if not idle:
        return []
    planes = sum(int(w.get("planes") or 0) for w in wings)
    tr_wings = [w for w in all_wings if (w.get("type") or "") == "transport_plane"]
    tr_planes = sum(int(w.get("planes") or 0) for w in tr_wings)
    tr_note = (
        "；另有 %d 个运输机联队（%d 架）不计（运输机不接战略任务）"
        % (len(tr_wings), tr_planes)
        if tr_wings
        else ""
    )
    return [
        "AIR_NO_MISSION: %d/%d 个可执行战略任务的空军联队（共 %d 架）"
        "没有任务%s -> hoi4_air_mission(wing_ptr='fighters', "
        "mission_mask=1) 或 hoi4_attach_air_wings"
        % (len(idle), len(wings), planes, tr_note)
    ]


def _check_air_missions(g):
    """读取空军联队快照并生成无任务告警，返回 (alerts, wings_cache)。"""
    all_wings = []
    try:
        all_wings = g._air_snapshot() or []
        return _format_air_no_mission_alert(all_wings), all_wings
    except Exception:
        return [], all_wings


def _format_navy_no_mission_alert(fleets):
    """统计非预备作战特遣舰队的无任务数量（排除预备舰队及已挂队列任务者）。"""
    tfs = [
        (f, t)
        for f in fleets
        if not f.get("is_reserve")
        for t in (f.get("task_forces") or [])
        if not t.get("is_reserve") and int(t.get("mission") or 0) != 8
    ]
    if not tfs:
        return []
    idle = [
        (f, t)
        for f, t in tfs
        if not (t.get("effective_mission") or t.get("mission") or t.get("queued_mission"))
    ]
    if not idle:
        return []
    return [
        "NAVY_NO_MISSION: %d/%d 个特遣舰队没有任务 "
        "-> hoi4_naval_mission(fleet_ptr, tf_ptr, mission, regions)"
        % (len(idle), len(tfs))
    ]


def _check_navy_missions(g):
    """读取海军舰队快照并生成无任务告警，返回 (alerts, fleets_cache)。"""
    fleets = []
    try:
        fleets = g._navy_snapshot() or []
        return _format_navy_no_mission_alert(fleets), fleets
    except Exception:
        return [], fleets


def _collect_air_navy_alerts(g):
    """统一执行海空任务检查，并在对象索引未就绪时返回延迟提示与空缓存。"""
    if not _ensure_object_index_ready(g):
        return [_AIR_NAVY_DEFERRED_MSG], [], []
    air_alerts, wings_cache = _check_air_missions(g)
    navy_alerts, fleets_cache = _check_navy_missions(g)
    return air_alerts + navy_alerts, wings_cache, fleets_cache


# ------------------------------------------------------------------ 装备、燃油与战略体检


def _check_obsolete_equipment(g, tag, lines):
    """检查产线装备代差，按去重与 60 天回本期规则最多返回 3 条升级告警。"""
    import equipmeta as em
    avail_v = g._active_variant_names(tag)
    pid = getattr(getattr(g, "p", None), "pid", None)
    tag_s = g._c(tag).tag
    obs_alerts, _, _ = em.collect_obsolete_alerts(
        lines, avail_v, pid=pid, tag=tag_s,
        dedupe=True, max_alerts=3, max_payback_days=60,
    )
    return list(obs_alerts)


def _check_surplus_lines(g, tag, summary, lines):
    """检查装备库存严重过剩仍占大量军工的产线，最多返回 2 条告警。"""
    import equipmeta as em
    st_tot = (g.equipment_stockpile(tag) or {}).get("totals_by_equipment") or {}
    total_mil = int(summary.get("military_factories") or 0)
    divs_n = int((g.divisions(tag, limit=1) or {}).get("count") or 0)
    return [
        sr["alert"]
        for sr in em.compute_surplus_lines(lines, st_tot, total_mil, divs_n)[:2]
    ]


def _check_air_gap(wings_cache, lines):
    """检查在编空军联队机型与军工产线之间的缺口，最多返回 2 条告警。"""
    if not wings_cache:
        return []
    import equipmeta as em
    return list(em.compute_air_gap_alerts(wings_cache, lines)[:2])


def _check_fuel_zero(summary, wings_cache, fleets_cache):
    """检查海空力量运行期间的燃油归零风险。"""
    import equipmeta as em
    fz = em.compute_fuel_zero_alert(summary.get("fuel"), wings_cache, fleets_cache)
    return [fz] if fz else []


def _check_strategic_health(g, tag, existing_count, hb_out=None):
    """读取老手战略体检看板，回填 hb_out 并提取高危红灯（总告警数达 14 后停止追加）。"""
    added = []
    try:
        from runtime_sub.c2_hooks import require_service
        mc = require_service("macros")
        hb = mc.strategic_health_board(g, tag=tag) or {}
        if isinstance(hb_out, dict):
            hb_out["value"] = hb
        for hal in hb.get("alerts") or []:
            if hal.get("severity") != "high":
                continue
            added.append(
                "%s: %s (%s)" % (hal.get("code"), hal.get("title"), hal.get("action") or "")
            )
            if existing_count + len(added) >= 14:
                break
    except Exception:
        return added
    return added


# ------------------------------------------------------------------ 统一调度入口


def collect_light_alerts(
    g,
    tag,
    summary,
    lines,
    cur,
    _cons=None,
    _slots=None,
    _fcounts=None,
    _hb_out=None,
):
    """汇总 hoi4_overview 使用的轻量告警，仅消费已读数据以免触发耗时候选排行。"""
    out = []
    pre_checks = (
        (_check_focus_idle, (cur,)),
        (_check_research_idle, (g, tag, _slots)),
        (_check_political_power, (summary,)),
        (_check_xp_ready, (g, tag, summary)),
        (_check_construction, (g, tag, summary, _cons)),
        (_check_unassigned_divisions, (g, tag)),
    )
    for fn, args in pre_checks:
        out.extend(_safe_alert_check(fn, *args))

    fc = _resolve_factory_counts(g, tag, summary, lines, _fcounts)
    mid_checks = (
        (_check_mil_factory_idle, (fc,)),
        (_check_dockyard_idle, (fc,)),
        (_check_front_no_divisions, (g,)),
    )
    for fn, args in mid_checks:
        out.extend(_safe_alert_check(fn, *args))

    air_navy_alerts, wings_cache, fleets_cache = _collect_air_navy_alerts(g)
    out.extend(air_navy_alerts)

    post_checks = (
        (_check_obsolete_equipment, (g, tag, lines)),
        (_check_surplus_lines, (g, tag, summary, lines)),
        (_check_air_gap, (wings_cache, lines)),
        (_check_fuel_zero, (summary, wings_cache, fleets_cache)),
    )
    for fn, args in post_checks:
        out.extend(_safe_alert_check(fn, *args))

    out.extend(_check_strategic_health(g, tag, len(out), _hb_out))
    out.extend(_safe_alert_check(_check_border_undefended, g, tag))
    return out
