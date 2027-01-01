# -*- coding: utf-8 -*-
"""活跃陆战读取、胜负研判、跨帧红/黄/绿泡趋势评估、进攻方判定与牵制邻省查询。"""
from __future__ import annotations

import sys

from combat_sub import constants as C
from session_state import make_facade_hook as _mk_facade_hook
cb_hook = _mk_facade_hook(("combat", "calling.combat"))
from combat_sub.country_map import _country_id_map


def _num(d, key, cast=float):
    """安全提取字典数值字段，缺失或为 falsy 时返回对应类型的 0。"""
    v = d.get(key)
    return cast(v) if v else cast(0)


def _divs(g, combatant, off):
    """读取 CLandCombatant 指定数组偏移中的全部有效 CArmy* 指针。"""
    if not combatant or off is None:
        return []
    from domains._shared import _arr

    p = g.p
    try:
        return [
            d for d in _arr(p, combatant, off)
            if p.i32(d + C.A_HANDLE) in C._VALID_ARMY_HANDLE_TYPES
        ]
    except Exception:
        return []


def _sum_killed(p, divs):
    """安全累加参战师阵亡人数（过滤异常越界值）。"""
    killed = 0
    for d in divs:
        try:
            kv = int(p.i32(d + C.A_KILLED))
            if 0 <= kv <= 10_000_000:
                killed += kv
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('combat_sub.battles._sum_killed', _diag_e)
    return killed


def _side(g, combatant, tagof):
    """汇总单方（攻方或守方）参战师数量、组织度、血量、伤亡与伤害速率。"""
    p = g.p
    damage_rates = cb_hook("DAMAGE_RATES", C.DAMAGE_RATES)
    if not combatant:
        return {
            "tags": [], "front": 0, "reserves": None, "retreating": None,
            "in_combat": None, "org": 0.0, "hp": 0.0, "killed": 0,
            "damage_rates_known": damage_rates,
            "org_damage_taken_rate": None, "str_damage_taken_rate": None,
            "air_org_damage": None, "avg_org": 0.0,
            "_front_divs": [], "_reserve_divs": [], "_all": [],
        }
    divs_fn = cb_hook("_divs", _divs)
    cb_front = cb_hook("CB_FRONT", C.CB_FRONT)
    cb_reserves = cb_hook("CB_RESERVES", C.CB_RESERVES)
    cb_retreat = cb_hook("CB_RETREAT", C.CB_RETREAT)
    cb_all = cb_hook("CB_ALL", C.CB_ALL)

    front = divs_fn(g, combatant, cb_front)
    res = divs_fn(g, combatant, cb_reserves)
    ret = divs_fn(g, combatant, cb_retreat)
    every = divs_fn(g, combatant, cb_all)

    # 合并前线 + 预备队并去重；兼容仅填了 CB_ALL 的极端桩对象
    allv, seen_d = [], set()
    for d in (front + res) or every:
        if d not in seen_d:
            seen_d.add(d)
            allv.append(d)

    org = sum(C._fx(p, d + C.A_ORG) for d in allv)
    hp = sum(C._fx(p, d + C.A_STR) for d in allv)
    return {
        "tags": sorted({tagof.get(p.i32(d + C.A_TAG)) for d in allv} - {None}),
        "front": len(front),
        "reserves": len(res) if cb_reserves is not None else None,
        "retreating": len(ret) if cb_retreat is not None else None,
        "in_combat": len(every) if cb_all is not None else None,
        "org": round(org, 1),
        "hp": round(hp, 1),
        "killed": _sum_killed(p, allv),
        "damage_rates_known": damage_rates,
        "org_damage_taken_rate": round(C._fx(p, combatant + C.CB_GROUND_ORG), 3) if damage_rates else None,
        "str_damage_taken_rate": round(C._fx(p, combatant + C.CB_GROUND_STR), 3) if damage_rates else None,
        "air_org_damage": round(C._fx(p, combatant + C.CB_AIR_ORG), 3) if damage_rates else None,
        "avg_org": round(org / len(allv), 1) if allv else 0.0,
        "_front_divs": front,
        "_reserve_divs": res,
        "_all": allv,
    }


def _combats_array_valid_win(p, gs, gs_combats_off):
    """Windows 下校验 CGameState+GS_COMBATS 的 CPdxArray 头；0 战斗时直接短路。"""
    try:
        data = p.u64(gs + gs_combats_off)
        cap = p.i32(gs + gs_combats_off + 8)
        size = p.i32(gs + gs_combats_off + 12)
        if size == 0:
            return False
        if not (0 < size <= cap <= 4096) or not data:
            return False
        return True
    except Exception:
        return False


def _attach_combat_trend(g, rec, us, them, mine, cur_date_raw, pid):
    """为单场战斗记录补充进攻方判定与跨帧红/黄/绿泡趋势（并在 verdict 未知时补全胜负）。"""
    is_atk = cb_hook("we_attack", we_attack)(g, rec) if mine else None
    side_sig = (
        tuple(sorted(str(t) for t in (us.get("tags") or ()))),
        tuple(sorted(str(t) for t in (them.get("tags") or ()))),
    )
    sample = {
        "date_raw": cur_date_raw,
        "our_org": _num(us, "org", float),
        "their_org": _num(them, "org", float),
        "our_hp": _num(us, "hp", float),
        "their_hp": _num(them, "hp", float),
        "our_killed": _num(us, "killed", int),
        "their_killed": _num(them, "killed", int),
    }
    tr = cb_hook("record_combat_trend", record_combat_trend)(
        pid, rec.get("province"), side_sig, sample, is_we_attack=is_atk
    )
    rec["we_attack"] = is_atk
    rec["bubble"] = tr["bubble"]
    rec["stop_attack_hint"] = tr["stop_attack_hint"]
    rec["trend"] = tr
    if rec.get("verdict") == "unknown" and tr["bubble"] in ("green", "yellow", "red"):
        rec["verdict"] = {"green": "winning", "yellow": "even", "red": "losing"}[tr["bubble"]]
        rec["org_edge"] = tr["org_edge"]
        rec["verdict_source"] = "trend_delta"
        rec.pop("why_unknown", None)


def _build_combat_record(g, p, c, me, only_mine, tagof, cur_date_raw, pid):
    """解码单场 CLandCombat 为结构化战报并合并跨帧趋势。"""
    from domains._shared import item_name

    side_fn = cb_hook("_side", _side)
    try:
        a = side_fn(g, p.u64(c + C.LC_SIDE_A), tagof)
        b = side_fn(g, p.u64(c + C.LC_SIDE_B), tagof)
    except Exception:
        return None
    if not a["_all"] and not b["_all"]:
        return None
    mine = me in a["tags"] or me in b["tags"]
    if only_mine and not mine:
        return None
    # 非我方参战的战斗中，us/them 分别对应 side_a/side_b
    us, them = (a, b) if me in a["tags"] else (b, a)
    pr = p.u64(c + C.LC_PROVINCE)
    tt = p.u64(c + C.LC_TERRAIN)
    rec = {
        "combat_ptr": hex(c),
        "province": p.i32(pr + C.PROV_ID) if pr else None,
        "terrain": item_name(p, tt + C.TERRAIN_NAME) if tt else None,
        "we_are_in_it": mine,
        ("us" if mine else "side_a"): {k: v for k, v in us.items() if not k.startswith("_")},
        ("them" if mine else "side_b"): {k: v for k, v in them.items() if not k.startswith("_")},
    }
    rec.update(cb_hook("verdict", verdict)(us, them))
    rec["_us"], rec["_them"] = us, them
    _attach_combat_trend(g, rec, us, them, mine, cur_date_raw, pid)
    return rec


def combats(g, only_mine=True, me=None):
    """读取全部活跃陆战并附带胜负与跨帧趋势预测（零注入纯只读）。"""
    from domains._shared import _arr

    p = g.p
    g_gs_off = cb_hook("G_GAMESTATE", C.G_GAMESTATE)
    gs_combats_off = cb_hook("GS_COMBATS", C.GS_COMBATS)
    gs = p.u64(p.base + g_gs_off)
    if sys.platform == "win32" and not _combats_array_valid_win(p, gs, gs_combats_off):
        return []
    combat_ptrs = _arr(p, gs, gs_combats_off)
    if not combat_ptrs:
        return []
    me = me or g.player_tag()
    tagof = cb_hook("_country_id_map", _country_id_map)(g)
    cur_date_raw = cb_hook("_current_date_raw", _current_date_raw)(g)
    pid = getattr(p, "pid", None)
    out = []
    for c in combat_ptrs:
        rec = _build_combat_record(g, p, c, me, only_mine, tagof, cur_date_raw, pid)
        if rec is not None:
            out.append(rec)
    return out


def _unknown_verdict(width_sat, why):
    """构造伤害速率缺失或样本不足时的 unknown 胜负判定结果。"""
    return {
        "ticks_until_we_break": None, "ticks_until_they_break": None,
        "org_edge": None, "hp_edge": None,
        "width_saturated": width_sat, "verdict": "unknown", "why_unknown": why,
    }


def verdict(
    us, them, margin=1.25, our_rate=None, their_rate=None,
    samples=None, min_samples=1, decisive_within=None,
):
    """基于组织度消耗速率预测哪一方先崩溃（缺少速率或样本不足时诚实返回 unknown）。"""
    min_rate = cb_hook("MIN_RATE", C.MIN_RATE)
    our_loss_raw = our_rate if our_rate is not None else us["org_damage_taken_rate"]
    their_loss_raw = their_rate if their_rate is not None else them["org_damage_taken_rate"]
    width_sat = None if us.get("reserves") is None else us["reserves"] > 0
    if our_loss_raw is None or their_loss_raw is None:
        return _unknown_verdict(
            width_sat,
            "damage-rate field not located on this build (PE 1.19.5); use activity[].killed_delta",
        )
    if our_loss_raw < min_rate or their_loss_raw < min_rate or (samples is not None and samples < min_samples):
        why = (
            "damage rate too low (no combat data yet)"
            if min(our_loss_raw, their_loss_raw) < min_rate
            else "not enough samples (%s)" % samples
        )
        return _unknown_verdict(width_sat, why)
    ttb_us = us["org"] / max(our_loss_raw, 1e-6)
    ttb_them = them["org"] / max(their_loss_raw, 1e-6)
    edge = ttb_us / ttb_them if ttb_them > 0 else float("inf")
    our_hp_ticks = us["hp"] / max(us["str_damage_taken_rate"], 1e-6)
    their_hp_ticks = them["hp"] / max(them["str_damage_taken_rate"], 1e-6)
    if edge >= margin:
        v = "winning"
    elif edge <= 1.0 / margin:
        v = "losing"
    else:
        v = "even"
    if decisive_within and ttb_us > decisive_within and ttb_them > decisive_within:
        v = "stalemate"
    return {
        "ticks_until_we_break": round(ttb_us, 1),
        "ticks_until_they_break": round(ttb_them, 1),
        "org_edge": round(edge, 2),
        "hp_edge": round((our_hp_ticks / their_hp_ticks) if their_hp_ticks else float("inf"), 2),
        "width_saturated": width_sat,
        "verdict": v,
    }


def _current_date_raw(g):
    """纯只读获取当前游戏小时时间戳（无时钟源时返回 None）。"""
    fn = getattr(g, "date_raw", None)
    if callable(fn):
        try:
            v = fn()
            if v is not None:
                return int(v)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('combat_sub.battles._current_date_raw', _diag_e)
    fn_d = getattr(g, "date", None)
    if callable(fn_d):
        try:
            d = fn_d() or {}
            if isinstance(d, dict) and d.get("raw") is not None:
                return int(d["raw"])
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('combat_sub.battles._current_date_raw', _diag_e)
    return None


def _empty_trend_result(hist, is_we_attack, reason="first_sample_or_paused", dt_hours=0):
    """构造跨帧趋势初始/无变化时的标准 init 返回结构。"""
    return {
        "bubble": "init", "dt_hours": dt_hours, "samples": len(hist) if hist else 0,
        "our_org_loss_per_day": None, "their_org_loss_per_day": None,
        "est_days_we_break": None, "est_days_they_break": None,
        "org_edge": None, "our_killed_delta": 0, "their_killed_delta": 0,
        "we_attack": is_we_attack, "stop_attack_hint": False, "reason": reason,
    }


def _ratio_to_bubble(ratio, green_edge, red_edge):
    """根据攻防优势比映射绿/红/黄泡泡。"""
    if ratio >= green_edge:
        return "green"
    if ratio <= red_edge:
        return "red"
    return "yellow"


def _classify_trend_bubble(
    our_loss_day, their_loss_day, est_we, est_they,
    our_hp_drop, their_hp_drop, our_k_delta, their_k_delta,
    green_edge, red_edge,
):
    """基于日均组织度损耗或伤亡/血量增量分类泡泡颜色、优势比与依据。"""
    eps = C.TREND_EPS_ORG_PER_DAY
    if our_loss_day >= eps and their_loss_day >= eps:
        org_edge = round(min(99.0, est_we / est_they), 2) if (est_they is not None and est_they > 0) else 99.0
        return _ratio_to_bubble(org_edge, green_edge, red_edge), org_edge, "org_rate_delta"
    if their_loss_day >= eps:
        return "green", 99.0, "enemy_org_falling_only"
    if our_loss_day >= eps:
        return "red", 0.0, "our_org_falling_only"

    # 双方 org 均未净下降（例如增援拉高总量）时，按伤亡/HP 消耗比判定；零消耗则诚实标 init
    our_sig = our_k_delta + our_hp_drop * 10.0
    their_sig = their_k_delta + their_hp_drop * 10.0
    if max(our_sig, their_sig) >= 1.0:
        ratio = (their_sig + 1e-6) / (our_sig + 1e-6)
        return _ratio_to_bubble(ratio, green_edge, red_edge), round(min(99.0, ratio), 2), "casualty_hp_delta"
    return "init", None, "no_measurable_loss"


def evaluate_combat_trend(
    hist, *, is_we_attack=None, green_edge=C.TREND_GREEN_EDGE, red_edge=C.TREND_RED_EDGE,
):
    """基于同一场战斗最近 <=3 次跨帧样本评估红/黄/绿/init 泡泡趋势（纯函数，0 副作用）。"""
    if not hist or len(hist) < 2:
        return _empty_trend_result(hist, is_we_attack)
    first, cur = hist[0], hist[-1]
    t0, t1 = first.get("date_raw"), cur.get("date_raw")
    if t0 is None or t1 is None:
        return _empty_trend_result(hist, is_we_attack, reason="no_clock")
    dt_hours = int(t1) - int(t0)
    if dt_hours < 1:
        return _empty_trend_result(hist, is_we_attack, reason="paused_or_same_hour", dt_hours=dt_hours)

    dt_days = dt_hours / 24.0
    our_org_now = max(0.0, _num(cur, "our_org", float))
    their_org_now = max(0.0, _num(cur, "their_org", float))
    our_loss_day = round(max(0.0, _num(first, "our_org", float) - our_org_now) / dt_days, 2)
    their_loss_day = round(max(0.0, _num(first, "their_org", float) - their_org_now) / dt_days, 2)

    our_hp_drop = max(0.0, _num(first, "our_hp", float) - _num(cur, "our_hp", float))
    their_hp_drop = max(0.0, _num(first, "their_hp", float) - _num(cur, "their_hp", float))
    our_k_delta = max(0, _num(cur, "our_killed", int) - _num(first, "our_killed", int))
    their_k_delta = max(0, _num(cur, "their_killed", int) - _num(first, "their_killed", int))

    eps = C.TREND_EPS_ORG_PER_DAY
    est_we = round(our_org_now / our_loss_day, 2) if our_loss_day >= eps else None
    est_they = round(their_org_now / their_loss_day, 2) if their_loss_day >= eps else None

    bubble, org_edge, reason = _classify_trend_bubble(
        our_loss_day, their_loss_day, est_we, est_they,
        our_hp_drop, their_hp_drop, our_k_delta, their_k_delta,
        green_edge, red_edge,
    )
    return {
        "bubble": bubble, "dt_hours": dt_hours, "samples": len(hist),
        "our_org_loss_per_day": our_loss_day, "their_org_loss_per_day": their_loss_day,
        "est_days_we_break": est_we, "est_days_they_break": est_they,
        "org_edge": org_edge, "our_killed_delta": our_k_delta, "their_killed_delta": their_k_delta,
        "we_attack": is_we_attack,
        "stop_attack_hint": bool(bubble == "red" and is_we_attack is True),
        "reason": reason,
    }


def _clean_trend_sample(sample, cur_raw):
    """规范化单帧趋势样本字段。"""
    return {
        "date_raw": cur_raw,
        "our_org": _num(sample, "our_org", float),
        "their_org": _num(sample, "their_org", float),
        "our_hp": _num(sample, "our_hp", float),
        "their_hp": _num(sample, "their_hp", float),
        "our_killed": _num(sample, "our_killed", int),
        "their_killed": _num(sample, "their_killed", int),
    }


def record_combat_trend(pid, province_id, side_sig, sample, *, is_we_attack=None, store=None):
    """记录单场战斗样本并计算跨帧红/黄/绿/init 泡泡状态（支持同小时暂停幂等与读档自动重置）。"""
    st = cb_hook("_COMBAT_TREND_HIST", C._COMBAT_TREND_HIST) if store is None else store
    eval_fn = cb_hook("evaluate_combat_trend", evaluate_combat_trend)
    cur_raw = sample.get("date_raw")
    if cur_raw is None:
        return eval_fn([sample], is_we_attack=is_we_attack)
    cur_raw = int(cur_raw)
    clean_sample = _clean_trend_sample(sample, cur_raw)
    key = (pid, int(province_id) if province_id is not None else -1, side_sig)
    hist = list(st.get(key) or ())
    if hist:
        last_raw = int(hist[-1]["date_raw"])
        if cur_raw < last_raw or (cur_raw - last_raw) > C.TREND_MAX_GAP_HOURS:
            hist = [clean_sample]
        elif cur_raw == last_raw:
            hist[-1] = clean_sample
        else:
            hist.append(clean_sample)
            if len(hist) > C.TREND_MAX_SAMPLES:
                hist = hist[-C.TREND_MAX_SAMPLES:]
    else:
        hist = [clean_sample]
    if key not in st and len(st) >= 512:
        try:
            st.pop(next(iter(st)))
        except StopIteration:
            pass
    st[key] = hist
    return eval_fn(hist, is_we_attack=is_we_attack)


def report(g):
    """返回去除内部指针字段后的可读活跃战斗摘要。"""
    return [
        {k: v for k, v in c.items() if not k.startswith("_")}
        for c in cb_hook("combats", combats)(g)
    ]


def we_attack(g, rec):
    """判定我方是否为进攻方：若我方任一参战师当前不在交战省份内，则我方为进攻方。"""
    p = g.p
    prov = rec.get("province")
    for d in rec["_us"]["_all"]:
        pr = p.u64(d + C.ATTACK_PROV)
        if pr and p.i32(pr + C.PROV_ID) != prov:
            return True
    return False


def neighbours_of(g, province_id, enemy_tags):
    """返回与交战省份陆路相邻且由敌国控制的省份列表（用于牵制进攻目标选取）。"""
    import mapdata

    owners = mapdata.live_province_map(g)
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    out = []
    for n in adj.get(province_id, ()):
        if ptype.get(n) == "land" and owners.get(n) in enemy_tags:
            out.append(n)
    return sorted(out)
