# -*- coding: utf-8 -*-
"""内政决议与法案门控解析子 Mixin（拆分自 calling/domains/politics.py）。"""
from __future__ import annotations

import re
import sys

from ._shared import (
    CO_DECISIONS,
    DECISION_NAME,
    DS_ACTIVE,
    DS_ALL,
    DS_VISIBLE,
    _arr,
    item_name as _shared_item_name,
    read_scoped,
)
from ._pol_decision_pools import PoliticsDecisionPoolsMixin


def _item_name(p, addr):
    """动态透传门面模块上的 item_name，兼容测试 mock.patch('domains.politics.item_name')。"""
    for mod_name in ("domains.politics", "calling.domains.politics"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            fn = getattr(mod, "item_name", None)
            if fn is not None and fn is not _shared_item_name:
                return fn(p, addr)
    return _shared_item_name(p, addr)


def _extract_braced_block(text, start):
    """从开括号后的 start 位置扫描至配对闭合花括号，返回内部文本。"""
    idx = start
    depth = 1
    total = len(text)
    while depth and idx < total:
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        idx += 1
    return text[start:idx - 1]


class PoliticsDecisionsMixin(PoliticsDecisionPoolsMixin):
    """内政决议读取、执行校验与法案脚本门控辅助 Mixin。"""

    # (need_ws, need_war, strict_gt, non_autocratic_needs_war)
    # 2026-11-27 (D-24 根治): 对齐 HOI4 1.19.5 common/ideas/_economic.txt 与 _manpower.txt
    # 真实脚本：war_economy 等使用严格大于 `has_war_support > 0.5`（0.500 不通过，必须 > 0.50），
    # 且非 fascism/communism 国家还需 has_war = yes。解析逻辑兼容旧 2 元组子类 mock。
    _LAW_GATE = {
        "free_trade": (0.0, False, False, False),
        "export_focus": (0.0, False, False, False),
        "limited_exports": (0.0, False, False, True),
        "civilian_economy": (0.0, False, False, False),
        "low_economic_mobilisation": (0.15, False, True, False),
        "partial_economic_mobilisation": (0.25, False, True, False),
        "war_economy": (0.50, False, True, True),
        "extensive_conscription": (0.20, False, True, True),
        "autarkic_economy": (0.50, False, True, False),
        "service_by_requirement": (0.60, True, True, False),
        "closed_economy": (0.0, True, False, False),
        "tot_economic_mobilisation": (0.80, True, True, False),
        "totaler_krieg_economy": (0.80, True, True, False),
        "all_adults_serve": (0.70, True, True, False),
        "all_men_serve": (0.80, True, True, False),
        "scraping_the_barrel": (0.85, True, True, False),
        "total_mobilization": (0.80, True, True, False),
    }

    #: 需要 `has_war_with_major = yes` 的脚本门禁（比 need_war 更严）。
    _LAWS_NEED_WAR_WITH_MAJOR = frozenset(("totaler_krieg_economy",))

    @staticmethod
    def _unpack_law_gate(gate):
        """兼容 2/3/4 元组 _LAW_GATE，返回 (need_ws, need_war, strict_gt, non_auto_war)。"""
        n = len(gate)
        need_ws = float(gate[0])
        need_war = bool(gate[1])
        strict_gt = bool(gate[2]) if n >= 3 else False
        non_auto_war = bool(gate[3]) if n >= 4 else False
        return need_ws, need_war, strict_gt, non_auto_war

    def _at_war_with_major(self, tag=None):
        """纯只读判定本国是否正与任一主要国家交战；读不到主要国家集合返回 None。"""
        try:
            import combat as _cb

            enemies = {str(t).upper() for t in (_cb.enemy_tags(self, tag) or ())}
        except Exception:
            return None
        if not enemies:
            return False
        majors = set()
        try:
            import diplomacy as _dip

            majors = {str(t).upper() for t in (_dip._quick_majors(self) or ())}
        except Exception:
            try:
                import front_topology as _ft

                majors = {str(t).upper() for t in (_ft._read_major_tags(self) or ())}
            except Exception:
                return None
        if not majors:
            return None
        return bool(enemies & majors)

    @staticmethod
    def _law_available_snippet(key):
        """纯只读从 common/ideas/*.txt 提取指定法案的 available = { ... } 摘要（D-24）。"""
        import glob as _glob
        import os as _os

        try:
            import config as _cfg
            gdir = _cfg.game_dir(required=False)
        except Exception:
            gdir = None
        if not gdir or not key:
            return None
        pat = re.compile(r"\b" + re.escape(str(key)) + r"\s*=\s*\{")
        for path in sorted(_glob.glob(_os.path.join(gdir, "common", "ideas", "*.txt"))):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    txt = fh.read()
            except OSError:
                continue
            m = pat.search(txt)
            if not m:
                continue
            body = _extract_braced_block(txt, m.end())
            ma = re.search(r"\bavailable\s*=\s*\{", body)
            if not ma:
                return None
            raw = re.sub(r"#[^\n]*", "", _extract_braced_block(body, ma.end()))
            clean = " ".join(raw.split())
            return clean[:240] if clean else None
        return None

    def _decision_name(self, d):
        """读取单个 CDecision 对象的脚本键名。"""
        return _item_name(self.p, d + DECISION_NAME)

    def _enrich_decision_row(self, row, me, known_tags):
        """为决议条目补充静态元数据、归属 TAG 及是否为本国决议标志。"""
        nm = row["key"]
        row.update(self.decision_meta(nm))
        vt = self._decision_tag_scope(
            row.get("visible"),
            row.get("available"),
            key=nm,
            known_tags=known_tags,
        )
        row["visible_tag"] = vt
        # CDecisionStatus+0x88 并非严格仅含本国标签页，可能混入他国决议，需以归属 TAG 区分
        row["mine"] = (vt is None or vt == me)

    @read_scoped(
        "decisions",
        key_fn=lambda self, tag=None, which="visible", rich=True: (
            self._rs_tag_key(tag),
            str(which),
            bool(rich),
        ),
    )
    def decisions(self, tag=None, which="visible", rich=True):
        """读取国家决议列表。

        which: visible（mission+ordinary+targeted 合并可见视图）/ ordinary / targeted /
        missions / taken（别名 running，已执行历史）/ active（进行中）/ takeable / all。
        """
        c = self._c(tag)
        me = c.tag
        ds = self.p.u64(c.ptr + CO_DECISIONS)
        if which == "active":
            rows = []
            known_tags = self._known_country_tags()
            for item in self._running_decisions(ds):
                row = {"key": item["key"], "ptr": item["ptr"], "running": True}
                if rich:
                    self._enrich_decision_row(row, me, known_tags)
                rows.append(row)
            return rows
        if which in ("running", "taken"):
            return self._taken_decisions(ds, rich=rich, me=me)
        if which in ("ordinary", "targeted", "missions"):
            off = {"ordinary": DS_ALL, "targeted": DS_ACTIVE, "missions": DS_VISIBLE}[which]
            return self._decision_rows(ds, off, rich=rich, me=me, which=which)
        if which == "visible":
            return self._decisions_takeable(ds, rich=rich, me=me)
        off = {"all": DS_ALL, "takeable": DS_ACTIVE}[which]
        return self._decision_rows(ds, off, rich=rich, me=me, which=which)

    def _known_country_tags(self):
        """当前游戏存在的全部 3 字母国家 TAG 集合（用于识别 JAP_/SIA_ 等外邦决议前缀，避开 MTG/DLC）。"""
        cached = getattr(self, "_known_tags_set", None)
        if cached:
            return cached
        try:
            tags = {str(t).upper() for t in (self.tags() or ()) if t and len(str(t)) == 3}
        except Exception:
            tags = set()
        if tags:
            self._known_tags_set = frozenset(tags)
            return self._known_tags_set
        return frozenset()

    @staticmethod
    def _decision_tag_scope(*triggers, key=None, known_tags=None):
        """综合触发器文本与 TAG_ 键前缀判断决议归属国家 TAG。"""
        for vis in triggers:
            if not vis:
                continue
            m = re.search(r"\b(?:original_tag|tag)\s*=\s*([A-Z]{3})\b", vis)
            if m:
                return m.group(1)
        # 2026-11-23 (C-6): 识别仅在 key 前缀标注他国 TAG 的决议（自动排除 MTG/AAT 等 DLC 前缀）
        if key:
            km = re.match(r"^([A-Z]{3})_", str(key))
            if km:
                pref = km.group(1)
                if known_tags and pref in known_tags:
                    return pref
        return None

    @staticmethod
    def _decision_visible_tag(vis):
        """提取决议 visible 触发器中显式限定的国家 TAG。"""
        if not vis:
            return None
        m = re.search(r"\b(?:original_tag|tag)\s*=\s*([A-Z]{3})\b", vis)
        return m.group(1) if m else None

    def decision_meta(self, key):
        """读取单条决议的静态脚本元数据（标题、类别、PP 费用及触发器摘要）。"""
        try:
            import decisions_meta
            m = decisions_meta.get(key) or {}
        except Exception:
            m = {}
        try:
            import loc
            title = loc.title(key)
        except Exception:
            title = None
        return {
            "title": title,
            "category": m.get("category"),
            "cost_pp": m.get("cost_pp"),
            "days_remove": m.get("days_remove"),
            "days_mission_timeout": m.get("days_mission_timeout"),
            "fire_only_once": m.get("fire_only_once"),
            "is_good": m.get("is_good"),
            "has_available": m.get("has_available"),
            "available": m.get("available"),
            "available_full": m.get("available_full"),
            "visible": m.get("visible"),
            "visible_full": m.get("visible_full"),
            "targeted": bool(m.get("targeted")),
            "source": m.get("source"),
            "mod_name": m.get("mod_name"),
            "meta_source": (
                "mod:%s" % m.get("mod_name") if m.get("source") == "mod"
                else ("common/decisions" if m else "not in script files")
            ),
        }

    def decision_definitions(self):
        """从全局 CDecisionDatabase 读取 key -> CDecision* 映射表并实例缓存。"""
        if getattr(self, "_dec_defs", None) is not None:
            return self._dec_defs
        p = self.p
        db = self.oi.singleton("CDecisionDatabase")
        out = {}
        for it in _arr(p, db, 0x28):
            nm = _item_name(p, it + DECISION_NAME)
            if nm:
                out[nm] = it
        self._dec_defs = out
        return out

    def _resolve_decision_target(self, key, tag):
        """按 missions -> ordinary -> targeted -> database 顺序解析决议指针与来源。"""
        for which in ("missions", "ordinary", "targeted"):
            for d in self.decisions(tag, which, rich=False):
                if d["key"] == key:
                    return d["ptr"], which
        # 通用决议在分类未展开前不在本国列表中，允许回退到全局定义指针
        return self.decision_definitions().get(key), "database"

    def _poll_decision_taken(self, c, key, source, ran, pp0, running0):
        """轮询 PP 变化或进行中决议列表，实证决议是否已被引擎真正执行。"""
        for _ in range(8):
            self._settle(0.35)
            pp1 = c.political_power
            if pp1 != pp0:
                return {
                    "ok": True,
                    "decision": key,
                    "source": source,
                    "ran": ran,
                    "verified_by": "political_power",
                    "political_power_before": pp0,
                    "political_power_after": pp1,
                }
            try:
                running1 = {r["key"] for r in self.decisions(c.tag, "active", rich=False)}
            except Exception:
                running1 = running0
            if key in running1:
                return {
                    "ok": True,
                    "decision": key,
                    "source": source,
                    "ran": ran,
                    "verified_by": "active_list",
                    "political_power_before": pp0,
                    "political_power_after": pp1,
                }
        return None

    def select_decision(self, key, tag=None):
        """点选决议并通过 PP 变化或活跃决议列表实证执行生效（P1-2）。"""
        c = self._c(tag)
        target, source = self._resolve_decision_target(key, c.tag)
        if not target:
            raise KeyError("decision not found: %s" % key)
        pp0 = c.political_power
        try:
            running0 = {r["key"] for r in self.decisions(c.tag, "active", rich=False)}
        except Exception:
            running0 = set()
        with self:
            cmd = self.cmd.make("SelectDecision", tag=c.tag_id, decision_ptr=target)
            rv = self._run_cmd(cmd)
        ran = bool(rv & 0xFF)
        verified = self._poll_decision_taken(c, key, source, ran, pp0, running0)
        if verified is not None:
            return verified
        meta = self.decision_meta(key) or {}
        why = []
        if meta.get("available"):
            why.append("its `available` trigger is: %s" % meta["available"][:220])
        return {
            "ok": False,
            "decision": key,
            "source": source,
            "ran": ran,
            "verified_by": None,
            "error": (
                "the engine did not run it: political power, the in-progress "
                "list and the decision itself are all unchanged after ~3 s. "
                "A decision can be VISIBLE and still not takeable -- check "
                "hoi4_decision_detail(key).available. " + " ".join(why)
            ).strip(),
            "political_power_before": pp0,
            "political_power_after": c.political_power,
        }

    def decision_detail(self, key, tag=None):
        """查看指定决议的来源列表、指针、脚本元数据及内存字段采样。"""
        for which in ("ordinary", "targeted", "missions", "active"):
            for d in self.decisions(tag, which, rich=False):
                if d["key"] == key:
                    out = {"key": key, "list": which, "ptr": hex(d["ptr"])}
                    out.update(self.decision_meta(key))
                    out["fields"] = self.browse_object(d["ptr"], 0x80)["fields"][:16]
                    return out
        raise KeyError("no such decision: %s" % key)


__all__ = ["PoliticsDecisionsMixin"]
