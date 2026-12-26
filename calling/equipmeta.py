"""HOI4 装备代差、科技解锁与产线/空军/燃油策略提醒分析模块。

纯静态脚本解析（common/units/equipment/*.txt 与 common/technologies/*.txt，带本地缓存）+
纯内存数据比对，绝不做任何引擎注入。
"""
from __future__ import annotations

import glob
import os

from staff_sub import equipmeta_alerts as _EA
from staff_sub import equipmeta_parse as _EP
import session_state as _SS
from pdx_parser import find_game_dir as _pdx_find_game_dir

FUEL_CRITICAL_THRESHOLD = _EA.FUEL_CRITICAL_THRESHOLD
_SURPLUS_PER_DIV = _EA.SURPLUS_PER_DIV
compute_air_gap_alerts = _EA.compute_air_gap_alerts
compute_fuel_zero_alert = _EA.compute_fuel_zero_alert
compute_surplus_lines = _EA.compute_surplus_lines
estimate_retool = _EA.estimate_retool
format_obsolete_alert = _EA.format_obsolete_alert
format_stat_delta = _EA.format_stat_delta
is_fuel_critical = _EA.is_fuel_critical

_CACHE_VERSION = _EP.CACHE_VERSION
_NUM_FIELDS = _EP.NUM_FIELDS
_STAT_LABELS = _EP.STAT_LABELS
_extract_bare_tokens = _EP.extract_bare_tokens
_fallback_family = _EP.fallback_family
_iter_top_blocks = _EP.iter_top_blocks
_parse_all = _EP.parse_all
_strip_comments = _EP.strip_comments
_top_level_kv = _EP.top_level_kv

_MEM_CACHE = {}

# 用于防噪音去重：key = (pid, tag) -> set of (line_index, archetype, cur_eq, upgrade_to)
_SEEN_OBSOLETE = {}
_SS.register_cache("equipmeta._SEEN_OBSOLETE", container=_SEEN_OBSOLETE)


def _game_dir():
    try:
        import mapdata
        if getattr(mapdata, "GAME", None) and os.path.isdir(mapdata.GAME):
            return mapdata.GAME
    except (ImportError, OSError, AttributeError):
        return _pdx_find_game_dir()
    return _pdx_find_game_dir()


def _cache_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "equipmeta.pkl")


def _dir_sig(game_dir: str):
    parts = []
    for sub in (("common", "units", "equipment"), ("common", "technologies")):
        d = os.path.join(game_dir, *sub)
        if os.path.isdir(d):
            fs = sorted(glob.glob(os.path.join(d, "*.txt")))
            parts.append((len(fs), max((int(os.path.getmtime(x)) for x in fs), default=0)))
        else:
            parts.append((0, 0))
    return (game_dir, tuple(parts))


def load(game_dir: str | None = None):
    """加载装备与科技解锁元数据（带内存 + 磁盘缓存）。"""
    gd = game_dir or _game_dir()
    if not gd or not os.path.isdir(gd):
        return {"version": _CACHE_VERSION, "equipments": {}, "tech_to_eq": {}, "eq_to_tech": {}}
    sig = _dir_sig(gd)
    if sig in _MEM_CACHE:
        return _MEM_CACHE[sig]
    cpath = _cache_path()
    import safe_cache
    cached = None
    try:
        if safe_cache.exists(cpath):
            cached = safe_cache.load(cpath)
    except (safe_cache.UnsafePickleError, safe_cache.CacheIntegrityError):
        raise
    except (OSError, ValueError, TypeError, KeyError):
        cached = None
    if (isinstance(cached, dict)
            and cached.get("version") == _CACHE_VERSION
            and isinstance(cached.get("equipments"), dict)):
        same_sig = cached.get("sig") == sig
        recalc_mod = (
            cached.get("source") == "hoi4_recalc"
            and bool(cached.get("mods"))
            and isinstance(cached.get("sig"), (tuple, list))
            and len(cached["sig"]) >= 1
            and os.path.normcase(str(cached["sig"][0])) == os.path.normcase(str(gd))
        )
        if same_sig or recalc_mod:
            _MEM_CACHE[sig] = cached
            return cached
    data = _parse_all(gd)
    data["sig"] = sig
    _MEM_CACHE[sig] = data
    try:
        safe_cache.save(cpath, data, fmt="json")
    except OSError:
        return data
    return data


def equipment_info(eq_key: str, data=None):
    d = data if data is not None else load()
    meta = (d.get("equipments") or {}).get(eq_key)
    if meta:
        return meta
    fam, tier = _fallback_family(eq_key)
    return {
        "key": eq_key,
        "archetype": fam,
        "parent": None,
        "year": None,
        "visual_level": tier if tier >= 0 else None,
        "stats": {},
        "types": [],
    }


def tech_unlocks(tech_key: str, data=None):
    d = data if data is not None else load()
    return list((d.get("tech_to_eq") or {}).get(tech_key) or [])


def _tier_rank(eq_key: str, meta: dict):
    """用于在同 archetype 内排序新旧代次的综合秩元组。"""
    _, num = _fallback_family(eq_key)
    yr = meta.get("year")
    vl = meta.get("visual_level")
    st = meta.get("stats") or {}
    combat = (
        float(st.get("soft_attack") or 0.0)
        + float(st.get("hard_attack") or 0.0)
        + float(st.get("breakthrough") or 0.0)
        + float(st.get("defense") or 0.0)
        + float(st.get("air_attack") or 0.0) * 2.0
        + float(st.get("air_ground_attack") or 0.0) * 2.0
    )
    return (int(yr) if yr is not None else 0, int(vl) if vl is not None else -1, int(num), round(combat, 2))


def _is_descendant(candidate: str, ancestor: str, eq_map: dict) -> bool:
    """检查 candidate 是否沿 parent 链继承自 ancestor。"""
    cur, seen = candidate, set()
    while cur and cur not in seen:
        seen.add(cur)
        m = eq_map.get(cur)
        if not m:
            break
        par = m.get("parent")
        if par == ancestor:
            return True
        cur = par
    return False


def _is_strictly_newer(cur_eq: str, cur_meta: dict, best_eq: str, best_meta: dict, eq_map: dict) -> bool:
    if best_eq == cur_eq:
        return False
    if _is_descendant(best_eq, cur_eq, eq_map):
        return True
    if best_meta.get("year") and cur_meta.get("year") and best_meta["year"] > cur_meta["year"]:
        return True
    if _tier_rank(best_eq, best_meta) > _tier_rank(cur_eq, cur_meta):
        _, c_num = _fallback_family(cur_eq)
        _, b_num = _fallback_family(best_eq)
        c_vl, b_vl = cur_meta.get("visual_level"), best_meta.get("visual_level")
        if (b_vl is not None and c_vl is not None and b_vl > c_vl) or (b_num >= 0 and c_num >= 0 and b_num > c_num):
            return True
    return False


def analyze_production_lines(lines, available_variants, game_dir: str | None = None):
    """逐条分析军工产线是否过时，返回 {line_index: analysis_dict}。"""
    data = load(game_dir)
    eq_map = data.get("equipments") or {}
    avail_names = []
    for v in (available_variants or []):
        nm = v.get("equipment") if isinstance(v, dict) else v
        if nm and str(nm) not in avail_names:
            avail_names.append(str(nm))

    best_by_arch = {}
    for eq in avail_names:
        meta = equipment_info(eq, data)
        arch = meta.get("archetype")
        if not arch:
            continue
        rank = _tier_rank(eq, meta)
        prev = best_by_arch.get(arch)
        if prev is None or rank > prev[0]:
            best_by_arch[arch] = (rank, eq, meta)

    result = {}
    for line in (lines or []):
        idx, cur_eq = line.get("index"), line.get("equipment")
        if idx is None or not cur_eq:
            continue
        cur_meta = equipment_info(cur_eq, data)
        arch = cur_meta.get("archetype")
        info = {
            "line": int(idx), "equipment": cur_eq, "archetype": arch,
            "variant_year": cur_meta.get("year"), "obsolete": False, "upgrade_to": None,
        }
        if line.get("class") != "CMilitaryProductionLine":
            result[int(idx)] = info
            continue
        best = best_by_arch.get(arch) if arch else None
        if best is not None and _is_strictly_newer(cur_eq, cur_meta, best[1], best[2], eq_map):
            _, best_eq, best_meta = best
            loss_pct, payback_days, retool_text = estimate_retool(line, cur_meta, best_meta)
            info.update({
                "obsolete": True, "upgrade_to": best_eq,
                "upgrade_to_year": best_meta.get("year"),
                "upgrade_gain": format_stat_delta(cur_meta, best_meta),
                "retool_efficiency_loss_pct": loss_pct,
                "payback_days": payback_days, "retool_cost": retool_text,
                "factories": int(line.get("factories") or 0),
                "output_per_day": float(line.get("output_per_day") or 0.0),
                "suggested_action": (
                    'upgrade_production(line=%d, equipment="%s") '
                    '(Full: hoi4_set_production_line_equipment(line=%d, equipment="%s"))'
                    % (int(idx), best_eq, int(idx), best_eq)
                ),
            })
        result[int(idx)] = info
    return result


def check_tech_unlocks_obsolete(tech_keys, lines, available_variants, game_dir: str | None = None,
                                require_active_variant: bool = True):
    """科技完成瞬间，检查新解锁装备是否令现有军工产线立刻过时。"""
    data = load(game_dir)
    unlocked = []
    for tk in (tech_keys or []):
        for eq in tech_unlocks(tk, data):
            if eq not in unlocked:
                unlocked.append(eq)
    if not unlocked:
        return []
    merged_avail = list(available_variants or [])
    existing_names = {(v.get("equipment") if isinstance(v, dict) else v) for v in merged_avail}
    if not require_active_variant:
        for eq in unlocked:
            if eq not in existing_names:
                merged_avail.append({"equipment": eq})
                existing_names.add(eq)
    else:
        unlocked = [eq for eq in unlocked if eq in existing_names]
        if not unlocked:
            return []
    analysis = analyze_production_lines(lines, merged_avail, game_dir=game_dir)
    hits = [it for it in analysis.values() if it.get("obsolete") and it.get("upgrade_to") in unlocked]
    hits.sort(key=lambda x: (-float(x.get("output_per_day") or 0.0), int(x["line"])))
    return hits


def clear_obsolete_seen(pid=None, tag=None, line_index=None):
    """清除去重记录（例如换装成功或测试重置时）。"""
    if pid is None and tag is None:
        _SEEN_OBSOLETE.clear()
        return
    key = (pid, str(tag or "").upper())
    if line_index is None:
        _SEEN_OBSOLETE.pop(key, None)
        return
    seen = _SEEN_OBSOLETE.get(key)
    if seen:
        _SEEN_OBSOLETE[key] = {x for x in seen if x[0] != int(line_index)}


def collect_obsolete_alerts(lines, available_variants, pid=None, tag=None,
                            dedupe=True, max_alerts=3, max_payback_days=60,
                            min_ic_per_day=10.0, game_dir: str | None = None):
    """按防噪音规则为 overview.alerts 生成装备代差告警。"""
    analysis = analyze_production_lines(lines, available_variants, game_dir=game_dir)
    all_obs = [v for v in analysis.values() if v.get("obsolete")]
    key = (pid, str(tag or "").upper())
    active_sig = {
        (int(v["line"]), str(v.get("archetype") or ""), str(v["equipment"]), str(v["upgrade_to"]))
        for v in all_obs
    }
    seen = _SEEN_OBSOLETE.setdefault(key, set())
    if seen:
        seen.intersection_update(active_sig)

    eligible, suppressed = [], 0
    for item in all_obs:
        pb = int(item.get("payback_days") or 999)
        if pb >= max_payback_days or (float(item.get("output_per_day") or 0.0) < min_ic_per_day and int(item.get("factories") or 0) < 2):
            continue
        sig = (int(item["line"]), str(item.get("archetype") or ""), str(item["equipment"]), str(item["upgrade_to"]))
        if dedupe and sig in seen:
            suppressed += 1
            continue
        eligible.append((sig, item))

    eligible.sort(
        key=lambda pair: (
            -(float(pair[1].get("output_per_day") or 0.0) * max(1, max_payback_days - int(pair[1].get("payback_days") or 0))),
            int(pair[1]["line"]),
        )
    )
    alerts = []
    for sig, item in eligible[:max_alerts]:
        alerts.append(format_obsolete_alert(item))
        if dedupe:
            seen.add(sig)
    if len(eligible) > max_alerts:
        extra = eligible[max_alerts:]
        extra_desc = ", ".join("line %d(%s→%s)" % (int(it["line"]), it["equipment"], it["upgrade_to"]) for _, it in extra[:5])
        alerts.append(
            "OBSOLETE_LINE(+%d more): 另有 %d 条过时产线可换装（%s），查看 hoi4_production 获取详情"
            % (len(extra), len(extra), extra_desc)
        )
        if dedupe:
            for sig, _ in extra:
                seen.add(sig)
    return alerts, all_obs, suppressed
