# -*- coding: utf-8 -*-
"""陆军师列表、逐师详情、陆军状态总览与陆战微操委托子 Mixin（拆分自 military_land.py）。"""
from __future__ import annotations

from ._shared import CO_ARMIES, DT_NAME, _arr, item_name, read_scoped

_DIVISION_DETAIL_FIELDS = {
    "organisation",
    "strength",
    "experience",
    "dig_in",
    "dig_in_cap",
    "fuel",
    "max_supply",
    "army_current_supply_ratio",
    "out_of_supply_days",
    "str_damage",
    "org_damage",
    "killed",
}


def _read_detail_batch(p, target_divs, unitorders, armyops):
    """在未 mock unitorders 的常规路径下使用 fastmem 批量读取师详情核心字段。"""
    import fastmem as _fm

    use_batch = (
        bool(target_divs)
        and getattr(unitorders.province_of, "__module__", "") == "unitorders"
        and getattr(unitorders.movement, "__module__", "") == "unitorders"
    )
    if not use_batch:
        return None
    return _fm.read_divisions_batch(
        p,
        target_divs,
        off_prov_ptr=unitorders.CARMY_PROVINCE,
        off_prov_id=unitorders.PROV_ID,
        off_path_ptr=unitorders.CARMY_PATH,
        off_path_len=unitorders.CARMY_PATH_SIZE,
        off_tmpl=0x3B8,
        off_og=armyops.CARMY_OG,
        off_handle=unitorders.CARMY_HANDLE,
    )


class MilitaryDivisionsMixin:
    """陆军师列表、逐师详情、陆军状态总览与陆战微操委托子 Mixin。"""

    def _collect_detail_divisions(self, armyops, tag, order_group):
        """收集待查询详情的陆军师指针列表（含已编入集团军群的师并集）。"""
        if order_group:
            return armyops.group_divisions(self, order_group)
        divs = list(_arr(self.p, self._c(tag).ptr, CO_ARMIES))
        seen = set(divs)
        try:
            for og in (self.order_groups(tag).get("groups") or []):
                gptr = og.get("ptr")
                if isinstance(gptr, str):
                    gptr = int(gptr, 16)
                if not gptr:
                    continue
                try:
                    for d in armyops.group_divisions(self, gptr):
                        if d not in seen:
                            seen.add(d)
                            divs.append(d)
                except Exception:
                    continue
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._ml_divisions._collect_detail_divisions', _diag_e)
        return divs

    def _build_division_detail_row(
        self, i, a, br, unitorders, armyops, get_tmpl_name, get_og_name
    ):
        """构建单条师详情基础字段；指针失效或虚表为空时返回 None。"""
        if br is not None:
            if not a or a < 0x10000 or not br["vtable"]:
                return None
            tmpl, og = br["template"], br["og"]
            return {
                "index": i,
                "ptr": hex(a),
                "handle": br["handle"],
                "province": br["prov"],
                "moving": bool(br["path"]),
                "template": get_tmpl_name(tmpl),
                "army": get_og_name(og),
                "army_ptr": hex(og) if og else None,
            }
        p = self.p
        if not a or a < 0x10000 or not p.u64(a):
            return None
        tmpl = p.u64(a + 0x3B8)
        og = p.u64(a + armyops.CARMY_OG)
        return {
            "index": i,
            "ptr": hex(a),
            "handle": [p.i32(a + 0x18), p.i32(a + 0x1C)],
            "province": unitorders.province_of(self, a),
            "moving": bool(unitorders.movement(self, a)),
            "template": get_tmpl_name(tmpl),
            "army": get_og_name(og),
            "army_ptr": hex(og) if og else None,
        }

    def division_detail(self, tag=None, limit=200, order_group=None):
        """逐师读取组织度、兵力、经验、堑壕、燃油、补给、归属集团军、模板与位置。"""
        import armyops
        import fieldmap
        import unitorders

        p = self.p
        fm = fieldmap.field_map(self, "CArmy")
        divs = self._collect_detail_divisions(armyops, tag, order_group)
        target_divs = divs[:limit]
        batch_rows = _read_detail_batch(p, target_divs, unitorders, armyops)
        tmpl_names = {}
        og_names = {}

        def _tmpl_name(t_ptr):
            if not t_ptr:
                return None
            if t_ptr not in tmpl_names:
                tmpl_names[t_ptr] = item_name(p, t_ptr + DT_NAME)
            return tmpl_names[t_ptr]

        def _og_name(og_ptr):
            if not og_ptr:
                return None
            if og_ptr not in og_names:
                og_names[og_ptr] = p.stdstring(og_ptr + armyops.OG_NAME)
            return og_names[og_ptr]

        out, lost = [], 0
        for i, a in enumerate(target_divs):
            try:
                if batch_rows is not None and batch_rows[i] is None:
                    lost += 1
                    continue
                br = batch_rows[i] if batch_rows is not None else None
                row = self._build_division_detail_row(
                    i, a, br, unitorders, armyops, _tmpl_name, _og_name
                )
                if row is None:
                    lost += 1
                    continue
                row.update(fieldmap.read_fields(self, a, fm, _DIVISION_DETAIL_FIELDS))
                out.append(row)
            except Exception:
                lost += 1
                continue
        res = {"count": len(divs), "divisions": out}
        if lost:
            res["skipped"] = lost
        return res

    @read_scoped(
        "divisions",
        key_fn=lambda self, tag=None, limit=200, deep=False: (
            self._rs_tag_key(tag),
            int(limit),
            bool(deep),
        ),
    )
    def divisions(self, tag=None, limit=200, deep=False):
        """通过 divenum 校验枚举国家陆军师（可选 deep=True 启用 RTTI 深度兜底扫描）。"""
        import divenum
        import fastmem as _fm
        import unitorders as _uo

        p = self.p
        c = self._c(tag)
        me = c.tag
        info = divenum.armies(self, me)
        rows = info["armies"]
        count = info["count"]
        source = info["source"]
        warning = None
        if count <= 0 and deep:
            try:
                hits = divenum.deep_scan(self, me)
            except Exception as e:
                hits = []
                warning = "deep scan failed: %r" % (e,)
            if hits:
                warning = (
                    "CCountry+0x290 is empty but %d CArmy object(s) stand in "
                    "provinces of states %s owns" % (len(hits), me)
                )
                rows, count, source = hits, len(hits), "rtti-scan"

        target_rows = rows[:limit]
        batch_rows = (
            _fm.read_divisions_batch(
                p, target_rows, off_prov_ptr=_uo.CARMY_PROVINCE, off_tmpl=0x3B8
            )
            if target_rows
            else []
        )
        tmpl_names = {}
        out = []
        for i, a in enumerate(target_rows):
            br = batch_rows[i] if i < len(batch_rows) else None
            if br is not None:
                tmpl, prov_ptr = br["template"], br["prov_ptr"]
            else:
                tmpl = p.u64(a + 0x3B8)
                prov_ptr = p.u64(a + _uo.CARMY_PROVINCE)
            if tmpl and tmpl not in tmpl_names:
                tmpl_names[tmpl] = item_name(p, tmpl + DT_NAME)
            tname = tmpl_names.get(tmpl) if tmpl else None
            out.append({
                "index": i,
                "ptr": hex(a),
                "template": tname,
                "province_ptr": hex(prov_ptr),
            })

        res = {
            "tag": me,
            "scope": "player" if tag is None else "country",
            "count": int(count),
            "divisions": out,
            "source": source,
            "country_ptr": hex(info["ptr"]),
            "tag_id": info["tid"],
            "verified": bool(info.get("verified")),
        }
        if warning:
            res["warning"] = warning
        return res

    def army_status(self, tag=None, deep=False):
        """汇总国家已验证师数、集团军编组、未编组师、在训传送带与 divenum 自检结果。"""
        import divenum

        c = self._c(tag)
        me = c.tag
        d = self.divisions(me, limit=1, deep=deep)
        try:
            armies = self.order_groups(me)
        except Exception as e:
            armies = {"count": 0, "groups": [], "error": repr(e)}
        try:
            unassigned = len(self.unassigned_divisions(me))
        except Exception as e:
            unassigned = None
            d.setdefault("warning", "unassigned_divisions failed: %r" % (e,))
        try:
            conveyors = self.conveyors(me)
        except Exception:
            conveyors = []
        res = {
            "tag": me,
            "armies": armies,
            "divisions_count": d["count"],
            "unassigned_divisions": unassigned,
            "conveyors": conveyors,
            "source": d.get("source"),
            "countable": bool(d.get("verified")),
            "country_ptr": d.get("country_ptr"),
            "tag_id": d.get("tag_id"),
            "selftest": divenum.selftest(self, me, deep=deep),
        }
        if d.get("warning"):
            res["warning"] = d["warning"]
        return res

    # ------------------------------------------------------- 陆战微操委托（转发至 movemicro）
    def move_divisions(
        self,
        divisions=None,
        province=None,
        orders_group=None,
        tag=None,
        mode="move",
        wait=12.0,
        limit=60,
        force=False,
        spread=False,
        max_per_province=None,
        cancel_attack=None,
        safe_route=True,
    ):
        """委托 movemicro.move_divisions 下达师级移动/支援/进攻微操指令。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.move_divisions(
            self,
            divisions,
            province,
            orders_group,
            tag,
            mode=mode,
            wait=wait,
            limit=limit,
            force=force,
            spread=spread,
            max_per_province=max_per_province,
            cancel_attack=cancel_attack,
            safe_route=safe_route,
        )

    def deploy_to_border(
        self,
        target_tag,
        orders_group=None,
        include_unassigned=True,
        tag=None,
        protect_borders=None,
        min_other_garrison=0,
        max_divisions=None,
        reserve_divisions=0,
        fill_reserve_hubs=True,
    ):
        """委托 movemicro.deploy_to_border 将陆军师部署至目标国边境线。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.deploy_to_border(
            self,
            target_tag,
            orders_group,
            include_unassigned,
            tag,
            protect_borders=protect_borders,
            min_other_garrison=min_other_garrison,
            max_divisions=max_divisions,
            reserve_divisions=reserve_divisions,
            fill_reserve_hubs=fill_reserve_hubs,
        )

    def attack_country(self, target_tag, mode="balanced", max_attacks=2, tag=None):
        """委托 movemicro.attack_country 对指定敌国发起单步陆战进攻。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.attack_country(self, target_tag, mode, max_attacks, tag)

    def plug_border_gaps(self, target_tag, min_garrison=1, max_gaps=None, dry_run=False):
        """委托 movemicro.plug_border_gaps 填补对目标国边境防线的缺口。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.plug_border_gaps(self, target_tag, min_garrison, max_gaps, dry_run)

    def wartime_status(self):
        """委托 movemicro.wartime_status 读取当前战时前线态势摘要。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.wartime_status(self)

    def wartime_step(self, target_tag=None, max_attacks=2, dry_run=False):
        """委托 movemicro.wartime_step 执行一步战时微操决策。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.wartime_step(self, target_tag, max_attacks, dry_run)

    def set_front_directive(
        self,
        enemy_tag,
        stance="balanced_attack",
        priority_provinces=None,
        priority_states=None,
        min_garrison=1,
        deploy=None,
        tag=None,
        battleplan=True,
        armies=None,
    ):
        """委托 movemicro.set_front_directive 设定对敌前线指令与姿态。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.set_front_directive(
            self,
            enemy_tag,
            stance,
            priority_provinces,
            priority_states,
            min_garrison,
            deploy,
            tag,
            battleplan,
            armies=armies,
        )

    def front_directives(self):
        """委托 movemicro.front_directives 查询当前所有前线指令。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.front_directives(self)

    def clear_front_directive(self, enemy_tag=None):
        """委托 movemicro.clear_front_directive 清除指定或全部前线指令。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.clear_front_directive(enemy_tag)

    def tactical_front_tick(self, enemy_tag=None, force=False, dry_run=False):
        """委托 movemicro.tactical_front_tick 执行一次战术前线微操步进。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        return movemicro.tactical_front_tick(self, enemy_tag, force, dry_run)
