# -*- coding: utf-8 -*-
"""军工产线与船坞托管子 Mixin。

负责装备分组、过时产线换代、库存汇总、低优轰炸机限厂、过剩产线裁剪、
缺口导向军工再分配，以及真实空闲海军船坞自动分配。
"""
from __future__ import annotations

import re

_DEFAULT_DEPRIORITIZE = ("tac_bomber", "strategic_bomber", "heavy_fighter")
_HEAVY_SHIP_KEYS = ("heavy", "carrier", "battleship", "battlecruiser", "cruiser")


def _dockyard_line_cap(eq_name):
    """返回造船线单线船坞上限（大型舰 5 座，护航/潜艇/驱逐舰 10 座）。"""
    eq_l = str(eq_name or "").lower()
    if any(k in eq_l for k in _HEAVY_SHIP_KEYS):
        return 5
    return 10


def _collect_obsolete_remaining(mil):
    """提取仍处于过时状态的军工产线摘要。"""
    return [
        {
            "line": line["index"],
            "equipment": line.get("equipment"),
            "upgrade_to": line.get("upgrade_to"),
            "upgrade_gain": line.get("upgrade_gain"),
            "payback_days": line.get("payback_days"),
            "suggested_action": line.get("suggested_action"),
        }
        for line in mil
        if line.get("obsolete")
    ]


class ProductionHousekeepMixin:
    """军工产线与海军船坞托管 Mixin。"""

    # 标准和平/无紧急缺口军工配比：约 25% 拨给空军（战斗机+CAS）。
    PROD_RATIO = {"inf": 0.34, "art": 0.21, "armor": 0.20, "air": 0.25}

    @staticmethod
    def _prod_group(equipment):
        """将装备名称映射至步兵/炮兵支援/装甲机动/空军/其他五大产线分组。"""
        eq = (equipment or "").lower()
        if "infantry_equipment" in eq:
            return "inf"
        if "artillery" in eq or "support_equipment" in eq:
            return "art"
        if any(k in eq for k in ("tank", "motorized", "mechanized", "armored_car")):
            return "armor"
        if any(k in eq for k in ("fighter", "cas", "bomber", "naval_bomber")):
            return "air"
        return "other"

    def _eq_family(self, name):
        """拆解装备名与等级后缀，如 'infantry_equipment_2' -> ('infantry_equipment_', 2)。"""
        m = re.match(r"^(.*_)(\d+)$", str(name or ""))
        if m:
            return m.group(1), int(m.group(2))
        return str(name or ""), -1

    def _upgrade_one_line(self, line, info, tag, out):
        """按回本天数阈值处理单条过时军工产线的升级换代。"""
        cur = line.get("equipment") or ""
        target = info.get("upgrade_to")
        if not target or target == cur:
            return
        pb = int(info.get("payback_days") or 999)
        if pb >= 60:
            out["skipped_slow_payback"].append({
                "line": line["index"],
                "from": cur,
                "to": target,
                "payback_days": pb,
                "upgrade_gain": info.get("upgrade_gain"),
            })
            return
        try:
            r = self.set_production_line_equipment(line["index"], target, tag=tag)
        except Exception as e:
            out["errors"].append({"line": line["index"], "from": cur, "to": target, "error": str(e)})
            return
        rec = {
            "line": line["index"],
            "from": cur,
            "to": target,
            "upgrade_gain": info.get("upgrade_gain"),
            "payback_days": pb,
            "retool_cost": info.get("retool_cost"),
            "ok": bool(r.get("ok")),
            "can_execute": r.get("can_execute"),
        }
        if not rec["ok"]:
            rec["error"] = r.get("error")
        out["upgraded"].append(rec)

    def _upgrade_production_lines(self, tag=None):
        """基于 equipmeta 同族代差分析，将回本 < 60 天的过时军工产线换代至最新型号。"""
        out = {"upgraded": [], "skipped_slow_payback": [], "errors": []}
        try:
            lines = self.production_lines(tag, include_obsolete=False)
            avail = self._active_variant_names(tag)
            import equipmeta as _em
            analysis = _em.analyze_production_lines(lines, avail)
        except Exception as e:
            out["errors"].append(str(e))
            return out
        for line in lines:
            if line.get("class") != "CMilitaryProductionLine":
                continue
            info = analysis.get(line["index"])
            if not info or not info.get("obsolete"):
                continue
            self._upgrade_one_line(line, info, tag, out)
        return out

    def _stockpile_counts(self, tag=None):
        """按装备名汇总库存总量（优先直读 totals_by_equipment，回退时严格累加）。"""
        out = {}
        try:
            st = self.equipment_stockpile(tag) or {}
            tots = st.get("totals_by_equipment")
            if isinstance(tots, dict) and tots:
                for k, v in tots.items():
                    if k:
                        out[k] = float(v or 0.0)
                return out
            for row in st.get("stockpile") or []:
                eq = row.get("equipment")
                if eq:
                    out[eq] = out.get(eq, 0.0) + float(row.get("count") or 0.0)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.production._stockpile_counts', _diag_e)
        return out

    def _cap_deprioritized_lines(self, tag, rules):
        """将低优装备（如战术/战略轰炸机、重战）限制为最多 1 座军工，释放产能给主力缺口线。"""
        want = tuple((rules or {}).get("deprioritize_equipment") or _DEFAULT_DEPRIORITIZE)
        out = []
        try:
            for line in self.production_lines(tag):
                if line.get("class") != "CMilitaryProductionLine":
                    continue
                eq = str(line.get("equipment") or "").lower()
                if not any(w in eq for w in want):
                    continue
                before = int(line.get("factories") or 0)
                if before <= 1:
                    continue
                res = self.set_production_amount(line["index"], 1, tag)
                out.append({
                    "line": line["index"],
                    "equipment": line.get("equipment"),
                    "before": before,
                    "after": res.get("after"),
                    "ok": bool(res.get("ok")),
                })
        except Exception as e:
            out.append({"error": str(e)})
        return out

    def _load_production_rules(self, tag=None):
        """读取国家剧本中的生产规则配置，失败时返回空字典。"""
        try:
            import playbooks as _pbk
            return (_pbk.get_playbook(self._c(tag).tag) or {}).get("production_rules") or {}
        except Exception:
            return {}

    def _read_mil_budget(self, tag=None):
        """统一使用引擎 CProductionStatus 校准后的可用/空闲军工，离线桩平滑降级。"""
        ls = self.production_lines(tag)
        ms = [line for line in ls if line.get("class") == "CMilitaryProductionLine"]
        used_l = sum(int(line.get("factories") or 0) for line in ms)
        try:
            if hasattr(self, "factory_allocation"):
                alloc = self.factory_allocation(tag)
                if isinstance(alloc, dict) and alloc.get("source") == "engine_production_status":
                    avail_m = int(alloc.get("military_available") or 0)
                    used_m = int(alloc.get("military_used") or used_l)
                    idle_m = int(alloc.get("military_idle") or 0)
                    return ls, ms, avail_m, used_m, idle_m
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.production._read_mil_budget', _diag_e)
        summ = self.player().summary() if tag in (None, "", "player") else self.country(tag).summary()
        tot_m = int(summ.get("military_factories") or 0)
        return ls, ms, tot_m, used_l, max(0, tot_m - used_l)

    def _trim_surplus_lines(self, tag, lines, mil, total_mil):
        """识别严重过剩产线，并在存在空军/装甲/火炮产线时将多余工厂腾出参与再分配。"""
        surplus_lines = []
        surplus_trimmed = []
        try:
            import equipmeta as _em
            st_tot = (self.equipment_stockpile(tag) or {}).get("totals_by_equipment") or {}
            divs_n = int((self.divisions(tag, limit=1) or {}).get("count") or 0)
            surplus_lines = _em.compute_surplus_lines(lines, st_tot, total_mil, divs_n)
            has_non_surplus = any(
                self._prod_group(line.get("equipment")) in ("air", "armor", "art")
                for line in mil
            )
            if surplus_lines and has_non_surplus:
                for sr in surplus_lines:
                    if int(sr.get("surplus_factories") or 0) < 2:
                        continue
                    rtrim = self.set_production_amount(sr["line"], sr["suggested_factories"], tag)
                    surplus_trimmed.append({
                        "line": sr["line"],
                        "equipment": sr["equipment"],
                        "before": sr["factories"],
                        "after": rtrim.get("after"),
                        "surplus_factories": sr["surplus_factories"],
                        "ok": bool(rtrim.get("ok")),
                    })
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.production._trim_surplus_lines', _diag_e)
        return surplus_lines, surplus_trimmed

    def _ensure_air_production_line(self, tag, mil, idle):
        """当存在空闲军工且尚无空军产线时，自动新建一条可用战斗机/CAS 产线。"""
        if idle <= 0 or any(self._prod_group(line.get("equipment")) == "air" for line in mil):
            return None
        try:
            avail = [
                v["equipment"]
                for v in (self.equipment_stockpile(tag).get("available_variants") or [])
                if v.get("equipment")
            ]
            air = sorted(e for e in avail if "fighter" in e or "cas" in e or "small_plane" in e)
            if not air:
                return None
            res = self.create_production_line(air[-1], tag=tag)
            return {"equipment": air[-1], "ok": bool(res.get("ok")), "error": res.get("error")}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _select_ratio_and_low_stock(self, tag, mil):
        """确定分组主线、目标配比（含步枪过剩切档）以及低库存急缺分组。"""
        groups = {}
        for line in mil:
            g = self._prod_group(line.get("equipment"))
            if g == "other":
                continue
            if g not in groups or int(line.get("factories") or 0) > int(groups[g].get("factories") or 0):
                groups[g] = line
        if not groups:
            groups = {"inf": mil[0]}

        stock = self._stockpile_counts(tag)
        rifles = sum(v for k, v in stock.items() if k and "infantry_equipment" in k.lower())
        rules = self._load_production_rules(tag)
        ratio_map = dict(self.PROD_RATIO)
        rifle_cap = float(rules.get("rifle_stockpile_soft_cap") or 25000)
        if rules and rifles >= rifle_cap:
            ratio_map = dict(rules.get("ratios_rifle_surplus") or ratio_map)

        low = {}
        need = (
            ("inf", ("infantry_equipment",), 3000),
            ("art", ("artillery_equipment", "support_equipment"), 1200),
        )
        for g, keys, floor in need:
            if g not in groups:
                continue
            have = sum(stock.get(k, 0) for k in stock if any(x in k.lower() for x in keys))
            if have < floor:
                low[g] = (have, floor)
        return ratio_map, low

    def _is_line_blocked(self, line, surplus_line_idxs, deprio_want):
        """判断产线是否因本轮刚被裁剪过剩或属低优机型而禁止回流新增工厂。"""
        if int(line.get("index", -1)) in surplus_line_idxs:
            return True
        eq_l = str(line.get("equipment") or "").lower()
        return any(w in eq_l for w in deprio_want)

    def _compute_production_targets(self, mil, total_target, ratio_map, surplus_idxs, deprio_want):
        """按分组权重为全部合资格军工产线计算目标工厂数与当前计数。"""
        target = {}
        for g, ratio in ratio_map.items():
            glines = [
                line for line in mil
                if self._prod_group(line.get("equipment")) == g
                and not self._is_line_blocked(line, surplus_idxs, deprio_want)
            ]
            if not glines:
                continue
            cur = [int(line.get("factories") or 0) for line in glines]
            tot = sum(cur)
            for line, c in zip(glines, cur):
                share = (c / tot) if tot else (1.0 / len(glines))
                target[id(line)] = total_target * ratio * share

        cur_counts = {}
        for line in mil:
            n = int(line.get("factories") or 0)
            cur_counts[id(line)] = n
            target.setdefault(id(line), float(n))
        return target, cur_counts

    def _allocate_idle_factories(
        self, mil, idle, total_target, target, cur_counts, low, surplus_idxs, deprio_want
    ):
        """贪心将空闲军工优先分给急缺/低于目标配比的合资格产线。"""
        alloc_pool = [
            line for line in mil if not self._is_line_blocked(line, surplus_idxs, deprio_want)
        ] or list(mil)

        def shortfall(line):
            base = target[id(line)] - cur_counts[id(line)]
            if low and self._prod_group(line.get("equipment")) in low:
                base += max(1.0, total_target * 0.25)
            return base

        desired = dict(cur_counts)
        left = idle
        while left > 0:
            line = max(alloc_pool, key=shortfall)
            if shortfall(line) <= -0.5:
                non_inf = [
                    x for x in alloc_pool
                    if self._prod_group(x.get("equipment")) in ("air", "armor", "art")
                ]
                if not non_inf:
                    break
                line = max(non_inf, key=shortfall)
            desired[id(line)] = desired[id(line)] + 1
            cur_counts[id(line)] = cur_counts[id(line)] + 1
            left -= 1
        return desired

    def _apply_factory_changes(self, tag, mil, desired):
        """按增量从大到小依次下发军工产线工厂调整命令。"""
        changes = []
        ordered = sorted(
            mil,
            key=lambda x: desired[id(x)] - int(x.get("factories") or 0),
            reverse=True,
        )
        for line in ordered:
            before = int(line.get("factories") or 0)
            want = desired[id(line)]
            if want <= before:
                continue
            res = self.set_production_amount(line["index"], want, tag)
            after = int(res.get("after", before))
            ch_row = {
                "line": line["index"], "group": self._prod_group(line.get("equipment")),
                "equipment": line.get("equipment"), "before": before, "after": after,
                "requested": want, "granted": after - before, "ok": bool(res.get("ok")),
            }
            if res.get("note") or res.get("error"):
                ch_row["note"] = res.get("note") or res.get("error")
            changes.append(ch_row)
        return changes

    def housekeep_production(self, tag=None):
        """换代过时产线、裁剪低优与严重过剩产线，并分配全部空闲军工与空闲船坞。"""
        upgraded = self._upgrade_production_lines(tag)
        rules0 = self._load_production_rules(tag)
        capped_lines = self._cap_deprioritized_lines(tag, rules0)
        lines, mil, total_mil, used, idle = self._read_mil_budget(tag)

        surplus_lines, surplus_trimmed = self._trim_surplus_lines(tag, lines, mil, total_mil)
        if surplus_trimmed:
            lines, mil, total_mil, used, idle = self._read_mil_budget(tag)

        created_line = self._ensure_air_production_line(tag, mil, idle)
        if created_line and created_line.get("equipment"):
            lines, mil, total_mil, used, idle = self._read_mil_budget(tag)

        obsolete_remaining = _collect_obsolete_remaining(mil)
        dockyard_changes = self._housekeep_dockyards(tag)
        surplus_total = sum(int(x.get("surplus_factories") or 0) for x in surplus_lines)

        if idle <= 0:
            return {
                "ok": True, "idle": 0, "total": total_mil, "used": used,
                "changes": [], "dockyard_changes": dockyard_changes,
                "upgraded": upgraded, "created_line": created_line, "capped": capped_lines,
                "surplus_lines": surplus_lines, "surplus_factories": surplus_total,
                "surplus_trimmed": surplus_trimmed, "obsolete_remaining": obsolete_remaining,
                "note": "allocated idle dockyards" if dockyard_changes else "no idle military factories",
            }
        if not mil:
            return {
                "ok": False, "idle": idle, "total": total_mil, "used": used,
                "changes": [], "error": "no military production line", "capped": capped_lines,
            }

        ratio_map, low = self._select_ratio_and_low_stock(tag, mil)
        total_target = max(total_mil, 1)
        surplus_idxs = {int(x["line"]) for x in surplus_lines if "line" in x}
        surplus_idxs.update(int(x["line"]) for x in surplus_trimmed if "line" in x)
        deprio_want = tuple((rules0 or {}).get("deprioritize_equipment") or _DEFAULT_DEPRIORITIZE)

        target, cur_counts = self._compute_production_targets(
            mil, total_target, ratio_map, surplus_idxs, deprio_want
        )
        desired = self._allocate_idle_factories(
            mil, idle, total_target, target, cur_counts, low, surplus_idxs, deprio_want
        )
        changes = self._apply_factory_changes(tag, mil, desired)
        used_after = sum(
            int(line.get("factories") or 0)
            for line in self.production_lines(tag)
            if line.get("class") == "CMilitaryProductionLine"
        )
        return {
            "ok": used_after >= total_mil or used_after > used,
            "idle": idle, "total": total_mil, "used": used, "used_after": used_after,
            "low_stock": sorted(low), "ratio": dict(ratio_map), "capped": capped_lines,
            "upgraded": upgraded, "created_line": created_line,
            "surplus_lines": surplus_lines, "surplus_factories": surplus_total,
            "surplus_trimmed": surplus_trimmed, "obsolete_remaining": obsolete_remaining,
            "dockyard_changes": dockyard_changes, "changes": changes,
        }

    def _housekeep_dockyards(self, tag=None):
        """把真实空闲海军船坞（已扣除修理船坞）自动分配给现有造船线。"""
        changes = []
        try:
            alloc = self.factory_allocation(tag) if hasattr(self, "factory_allocation") else {}
            if not isinstance(alloc, dict) or alloc.get("source") != "engine_production_status":
                return changes
            nav_idle = int(alloc.get("naval_idle") or 0)
            if nav_idle <= 0:
                return changes
            all_lines = self.production_lines(tag) or []
            nav_lines = [line for line in all_lines if line.get("class") == "CNavalProductionLine"]
            for line in nav_lines:
                if nav_idle <= 0:
                    break
                cur_f = int(line.get("factories") or 0)
                room = max(0, _dockyard_line_cap(line.get("equipment")) - cur_f)
                if room <= 0:
                    continue
                add = min(nav_idle, room)
                r = self.set_production_amount(line["index"], cur_f + add, tag, auto_reclaim=False)
                after = int(r.get("after", cur_f))
                granted = max(0, after - cur_f)
                if granted > 0:
                    changes.append({
                        "line": line["index"], "equipment": line.get("equipment"),
                        "before": cur_f, "after": after, "granted": granted,
                        "ok": bool(r.get("ok")),
                    })
                    nav_idle -= granted
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.production._housekeep_dockyards', _diag_e)
        return changes


__all__ = ["ProductionHousekeepMixin"]
