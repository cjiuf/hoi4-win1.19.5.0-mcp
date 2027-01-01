# -*- coding: utf-8 -*-
"""集团军/集团军群编组查询、建军、并师与任命将领子 Mixin（拆分自 military_land.py）。"""
from __future__ import annotations

import struct
import sys

import legality

from ._shared import CO_ARMIES, _arr, read_scoped


def _backfill_order_group_members(out):
    """基于真实的 parent_group 链接重算每个集团军群的成员军与师数（避免脏计数）。"""
    kids = {}
    for row in out:
        pg = row.get("parent_group")
        if pg:
            kids.setdefault(pg, []).append(row)
    for row in out:
        if row.get("is_army_group"):
            mine = kids.get(row["ptr"], [])
            row["member_armies"] = len(mine)
            row["member_ptrs"] = [k["ptr"] for k in mine]
            row["divisions"] = sum(int(k.get("divisions") or 0) for k in mine)
            row["members_source"] = "parent_links"


def _parse_og_ptr_literal(s):
    """解析十六进制 0x... 或 >0x10000 十进制集团军指针，返回 `(handled, og_int, err)`。"""
    if s.lower().startswith("0x"):
        try:
            v = int(s, 16)
            return True, (v if v > 0 else 0), ("" if v > 0 else "invalid orders_group pointer %r" % s)
        except ValueError:
            return False, 0, ""
    if s.isdigit():
        v = int(s, 10)
        if v > 0x10000:
            return True, v, ""
    return False, 0, ""


def _match_og_by_name(avail, s):
    """按集团军名称匹配候选列表（精确 -> 忽略大小写 -> 子串 -> 重名时优先普通集团军）。"""
    exact = [r for r in avail if (r.get("name") or "").strip() == s]
    if not exact:
        sl = s.lower()
        exact = [r for r in avail if (r.get("name") or "").strip().lower() == sl]
    if not exact:
        sl = s.lower()
        exact = [r for r in avail if sl in (r.get("name") or "").strip().lower()]
    if len(exact) > 1:
        armies_only = [r for r in exact if not r.get("is_army_group")]
        if len(armies_only) == 1:
            exact = armies_only
    return exact


class MilitaryArmiesMixin:
    """集团军/集团军群编组查询、建军、并师与任命将领子 Mixin。"""

    def _backfill_order_group_leaders(self, co_tag, out):
        """若存在 leader_ptr 非空但 leader 名为空的集团军，按 leader_ptr 反查 generals() 补齐。"""
        missing_ldr = [r for r in out if r.get("leader_ptr") and not r.get("leader")]
        if not missing_ldr or not hasattr(self, "generals"):
            return
        try:
            gens = self.generals(co_tag) or []
            by_lptr = {
                str(g0.get("leader_ptr") or "").lower(): g0
                for g0 in gens
                if isinstance(g0, dict) and g0.get("leader_ptr")
            }
            for r in missing_ldr:
                gm = by_lptr.get(str(r["leader_ptr"]).lower())
                if gm:
                    r["leader"] = gm.get("name") or gm.get("key")
                    if gm.get("key"):
                        r["leader_key"] = gm.get("key")
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._ml_armies._backfill_order_group_leaders', _diag_e)

    @read_scoped("order_groups", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
    def order_groups(self, tag=None):
        """查询国家的集团军与集团军群（COrdersGroup）列表。"""
        import armyops

        p = self.p
        co = self.country(tag) if tag else self.player()
        out, seen = [], set()
        for og in armyops.orders_groups(self, co):
            seen.add(og)
            out.append(armyops.og_info(self, og))
            parent = p.u64(og + armyops.OG_PARENT)
            if parent and parent not in seen:
                seen.add(parent)
                out.append(armyops.og_info(self, parent))
        _backfill_order_group_members(out)
        self._backfill_order_group_leaders(co.tag, out)
        return {"count": len(out), "groups": out}

    @read_scoped("unassigned_divisions", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
    def unassigned_divisions(self, tag=None):
        """查询尚未编入任何集团军的陆军师指针（CArmy*）列表。"""
        co = self.country(tag) if tag else self.player()
        divs = _arr(self.p, co.ptr, CO_ARMIES)
        if not divs:
            return []
        import armyops as _ao
        import fastmem as _fm

        og_off = getattr(_ao, "CARMY_OG", 0xC0)
        batch = _fm.read_batch(self.p, [(d + og_off, 8) for d in divs])
        if batch is not None:
            out = []
            for d, raw in zip(divs, batch):
                if raw is not None and len(raw) == 8:
                    if struct.unpack("<Q", raw)[0] == 0:
                        out.append(d)
                elif self.p.u64(d + og_off) == 0:
                    out.append(d)
            return out
        return [d for d in divs if self.p.u64(d + og_off) == 0]

    def create_army(self, divisions=None, count=None, tag=None):
        """将未编组师或指定师列表编成一支新集团军（对应游戏 UI 的 '+' 按钮）。"""
        import armyops_win as armyops

        def _n():
            try:
                return (self.order_groups(tag) or {}).get("count")
            except Exception:
                return None

        before = _n()
        divs = divisions or self.unassigned_divisions(tag)
        if count:
            divs = divs[:count]
        if not divs:
            return {"ok": False, "error": "no divisions to assign"}
        ok, err = armyops.create_army(self, divs)
        after = _n()
        res = {
            "ok": ok,
            "error": err,
            "divisions": len(divs),
            "armies_before": before,
            "armies_after": after,
        }
        rej = getattr(self, "_last_division_rejected", None)
        if rej:
            res["rejected"] = list(rej[:10])
        return res

    def _fetch_order_group_candidates(self, tag):
        """读取国家当前所有集团军/集团军群作为名称解析候选集。"""
        rows = []
        try:
            og_res = self.order_groups(tag)
            if isinstance(og_res, dict):
                rows = list(og_res.get("groups") or og_res.get("order_groups") or [])
            elif isinstance(og_res, list):
                rows = list(og_res)
        except Exception:
            rows = []
        return [
            {
                "ptr": r.get("ptr"),
                "name": r.get("name"),
                "divisions": r.get("divisions"),
                "is_army_group": bool(r.get("is_army_group")),
            }
            for r in rows
            if isinstance(r, dict) and r.get("ptr")
        ]

    def _resolve_orders_group(self, orders_group, tag=None):
        """将集团军指针（int / '0x...' / 十进制）或名称（如 '第1集团军'）解析为 COrdersGroup* 地址。"""
        if orders_group is None:
            return 0, "orders_group is required", []
        if isinstance(orders_group, int) and not isinstance(orders_group, bool):
            return (int(orders_group), "", []) if orders_group > 0 else (0, "orders_group must be > 0", [])
        s = str(orders_group).strip()
        if not s:
            return 0, "orders_group is required", []

        handled, ptr_val, ptr_err = _parse_og_ptr_literal(s)
        if handled:
            return ptr_val, ptr_err, []

        avail = self._fetch_order_group_candidates(tag)
        exact = _match_og_by_name(avail, s)
        if len(exact) == 1:
            return int(str(exact[0]["ptr"]), 16), "", avail
        if len(exact) > 1:
            return (
                0,
                "ambiguous orders_group name %r matched %d groups; pass explicit hex ptr from candidates"
                % (s, len(exact)),
                exact,
            )
        return (
            0,
            "no orders_group matched %r (pass a hex ptr or army name from inspect topic='armies')" % s,
            avail,
        )

    def _collect_divisions_to_add(self, aw, dr, og, divisions, from_army, count, tag):
        """收集待并入目标集团军的师指针列表，出错时返回 `(None, err_dict)`。"""
        if divisions is not None:
            divs = [int(x, 16) if isinstance(x, str) else int(x) for x in divisions]
        elif from_army is not None:
            src_og, src_err, src_cands = self._resolve_orders_group(from_army, tag=tag)
            if not src_og:
                out_err = {
                    "ok": False,
                    "blocked_by": "invalid_from_army",
                    "error": src_err or "invalid from_army",
                }
                if src_cands:
                    out_err["available_order_groups"] = src_cands[:20]
                return None, out_err
            if src_og == og:
                return None, {"ok": False, "error": "from_army and orders_group are the same army"}
            divs = list(aw.divisions_of(self, src_og))
        else:
            divs = [d for d in self.unassigned_divisions(tag) if not dr.is_paradrop_division(self, d)[0]]
            if count is None:
                room = max(0, 24 - len(aw.divisions_of(self, og)))
                if room > 0:
                    divs = divs[:room]
        if count is not None:
            divs = divs[:max(0, int(count))]
        if not divs:
            return None, {"ok": False, "error": "no eligible divisions to add to army %s" % hex(og)}
        return divs, None

    def _move_added_divisions(self, res, divs, move_to_province, tag, spread, max_per_province):
        """并军成功后按需将转入的师调往指定省份，并将结果写入 `res`。"""
        moved_ptrs = res.get("transferred_divisions") or [hex(d) for d in divs]
        if not moved_ptrs:
            return
        mr = self.move_divisions(
            divisions=moved_ptrs,
            province=int(move_to_province),
            tag=tag,
            spread=bool(spread),
            max_per_province=max_per_province,
        )
        res["move_result"] = {
            "ok": bool(mr.get("ok")),
            "province": mr.get("province"),
            "spread": bool(mr.get("spread")),
            "spread_plan": mr.get("spread_plan"),
            "ordered": mr.get("ordered"),
            "accepted": mr.get("accepted"),
            "moving": mr.get("moving"),
            "blocked_by": mr.get("blocked_by"),
            "error": mr.get("error"),
        }
        res["positions_moved"] = bool((mr.get("accepted") or 0) > 0)
        if res["positions_moved"]:
            res["position_note"] = (
                "transferred %d division(s) and issued move orders toward province %d (spread=%s)"
                % (len(moved_ptrs), int(move_to_province), bool(spread))
            )

    def add_divisions_to_army(
        self,
        orders_group,
        divisions=None,
        count=None,
        from_army=None,
        order_id=None,
        tag=None,
        move_to_province=None,
        spread=True,
        max_per_province=None,
    ):
        """将未编组师或指定源集团军的师并入已存在的集团军（支持名称/指针与并后调防）。"""
        og, og_err, og_cands = self._resolve_orders_group(orders_group, tag=tag)
        if not og:
            out_err = {
                "ok": False,
                "blocked_by": "invalid_orders_group",
                "error": og_err or "orders_group is required",
            }
            if og_cands:
                out_err["available_order_groups"] = og_cands[:20]
            return out_err
        if sys.platform != "win32":
            return {"ok": False, "error": "add_divisions_to_army is currently implemented on Windows PE 1.19.5.0"}
        import armyops_win as _aw
        import divreserve as _dr

        divs, err_dict = self._collect_divisions_to_add(
            _aw, _dr, og, divisions, from_army, count, tag
        )
        if err_dict is not None:
            return err_dict
        res = _aw.add_divisions_to_army(self, og, divs, order_id=order_id)
        if move_to_province is not None and isinstance(res, dict) and res.get("ok"):
            self._move_added_divisions(res, divs, move_to_province, tag, spread, max_per_province)
        return res

    def create_army_group(self, armies=None, tag=None):
        """将多支集团军编组为新的集团军群（元帅指挥层级）。"""
        import armyops_win as AW

        p = self.p
        co = self.country(tag) if tag else None
        mine = [
            og for og in AW.armies(self, co)
            if not p.u8(og + AW.OG_IS_GROUP) and not p.u64(og + AW.OG_PARENT)
        ]
        if armies is None:
            armies = mine
        if len(armies) < 1:
            return {"ok": False, "error": "no armies to group"}
        ok, err, info = AW.create_army_group(self, armies)
        out = {"ok": ok, "error": err, "armies": len(armies)}
        out.update(info or {})
        return out

    def assign_commander(
        self, orders_group, character_key=None, leader_ptr=None, allow_unverified=False
    ):
        """为集团军或集团军群任命将领（严格校验合法性与元帅/将领职级规则）。"""
        import armyops

        if isinstance(orders_group, str):
            orders_group = int(orders_group, 16)
        if isinstance(leader_ptr, str):
            leader_ptr = int(leader_ptr, 16)
        key = character_key
        if leader_ptr is None:
            for gen in self.generals()["generals"]:
                if gen["key"] == character_key or gen["name"] == character_key:
                    leader_ptr = int(gen["leader_ptr"], 16)
                    key = gen["key"]
                    break
            else:
                return {
                    "ok": False,
                    "error": "找不到该将领: %s (先跑 hoi4_available_generals 看可用的 key)" % character_key,
                }
        ok, why = legality.check_commander(self, orders_group, leader_ptr, key, allow_unverified)
        if not ok:
            return {"ok": False, "error": why, "rejected_by": "player_rules"}
        if sys.platform == "win32":
            import _army_leader
            import cmdwin

            res = _army_leader.set_army_leader(
                self, orders_group=orders_group, leader=leader_ptr, cmdwin_mod=cmdwin
            )
            after = res.get("leader_ptr_after") or armyops.og_info(self, orders_group).get("leader_ptr")
            same = bool(res.get("ok")) or (bool(after) and int(after, 16) == int(leader_ptr))
            return {
                "ok": same,
                "leader_ptr": hex(leader_ptr),
                "after": after,
                "error": "" if same else (res.get("error") or "the game did not attach the leader"),
                "can_execute": res.get("can_execute"),
            }
        # 非 Windows 兼容路径：CSetArmyLeaderCommand ctor: (this, CArmyLeader*, COrdersGroup*, u8)
        self.send_command("SetArmyLeader", {"arg0": leader_ptr, "arg1": orders_group, "arg2": 0})
        self._settle(0.5)
        after = armyops.og_info(self, orders_group).get("leader_ptr")
        same = bool(after) and int(after, 16) == int(leader_ptr)
        return {
            "ok": same,
            "leader_ptr": hex(leader_ptr),
            "after": after,
            "error": "" if same else "the game did not attach the leader",
        }
