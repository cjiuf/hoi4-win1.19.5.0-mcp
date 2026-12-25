# -*- coding: utf-8 -*-
"""决议池读取、已执行历史与三池合并可见视图子 Mixin（拆分自 `_pol_decisions.py`）。"""
from __future__ import annotations

from ._shared import DECISION_VTS, DS_ACTIVE, DS_ALL, DS_RUNNING, DS_TAKEN, DS_VISIBLE, _arr


def _eval_takeable_row(row, taken, leg, leg_st):
    """求值单条决议行的 fire_only_once 与 visible 触发器；返回 True 表示保留。"""
    k = row["key"]
    if row.get("fire_only_once") and k in taken:
        row["blocked_by"] = "fire_only_once_already_taken"
        return False
    unverified = []
    if leg is not None and leg_st is not None:
        vis_txt = row.get("visible_full") or row.get("visible")
        if vis_txt:
            truncated = str(vis_txt).endswith("...")
            unk = []
            try:
                tri = leg._eval_tristate(vis_txt, leg_st, unk)
            except Exception:
                tri = None
            if tri is False:
                if not truncated:
                    return False
                unverified.append("truncated visible snippet")
            elif tri is None:
                unverified.extend(unk or ["unverified visible trigger"])
    else:
        unverified.append("legality evaluator unavailable")
    if unverified:
        row["trigger_unverified"] = True
        row["unverified_triggers"] = list(dict.fromkeys(str(u) for u in unverified))[:4]
    return True


class PoliticsDecisionPoolsMixin:
    """决议池读取与合并视图辅助 Mixin。"""

    def _decision_rows(self, ds, off, rich=True, me=None, which=None):
        """读一个 CDecisionStatus 偏移处的 CPdxArray<CDecision*> 并组装成行。"""
        known_tags = self._known_country_tags() if rich else None
        out = []
        for d in _arr(self.p, ds, off):
            nm = self._decision_name(d)
            if not nm:
                continue
            row = {"key": nm, "ptr": d}
            if which:
                row["list"] = which
            if rich:
                row.update(self.decision_meta(nm))
                vt = self._decision_tag_scope(
                    row.get("visible"), row.get("available"),
                    key=nm, known_tags=known_tags,
                )
                row["visible_tag"] = vt
                row["mine"] = (vt is None or vt == me)
            out.append(row)
        return out

    def _taken_decisions(self, ds, rich=True, me=None):
        """读取已执行决议（CDecisionStatus+0x058；元素是 CDecisionCooldown*）。

        实测 cooldown 记录的 CDecision* 位于 +0x08；其余槽位做 vtable 校验兜底，
        并兼容离线替身直接把 CDecision* 放在池里的旧布局。
        """
        p = self.p
        out, seen = [], set()
        try:
            data = p.u64(ds + DS_TAKEN)
            size = p.i32(ds + DS_TAKEN + 12)
        except Exception:
            return out
        if not data or not (0 < size <= 512):
            return out
        vt_dec = DECISION_VTS
        for i in range(size):
            try:
                cd = p.u64(data + i * 8)
            except Exception:
                break
            if not cd or cd in seen:
                continue
            dec = None
            for off in (0x08, 0x10, 0x18, 0x20):
                try:
                    v = p.u64(cd + off)
                except Exception:
                    break
                if not v:
                    continue
                if self._is_decision_ptr(v, vt_dec):
                    dec = v
                    break
            if dec is None:
                if self._is_decision_ptr(cd, vt_dec):
                    dec = cd
                else:
                    continue
            if dec in seen:
                continue
            nm = self._decision_name(dec)
            if not nm:
                continue
            seen.add(dec)
            row = {"key": nm, "ptr": dec, "taken": True, "cooldown_ptr": cd}
            if rich:
                row.update(self.decision_meta(nm))
            out.append(row)
        return out

    def _is_decision_ptr(self, v, vt_dec=None):
        """判断 v 是否指向 CDecision / CTimedDecision / CTargetedDecision 对象。"""
        p = self.p
        if not (0x10000 < v < 0x7F0000000000):
            return False
        if vt_dec:
            try:
                rva = p.u64(v) - p.base
            except Exception:
                rva = None
            if rva is not None:
                if rva in vt_dec:
                    return True
                if p.base and 0 < rva < 0x10000000:
                    return False
        try:
            return bool(self._decision_name(v))
        except Exception:
            return False

    def _decisions_takeable(self, ds, rich=True, me=None):
        """屏幕可点决议合并视图：mission + ordinary + targeted 求值后的存活集。"""
        rows = []
        seen = set()
        for which, off in (
            ("missions", DS_VISIBLE),
            ("ordinary", DS_ALL),
            ("targeted", DS_ACTIVE),
        ):
            for row in self._decision_rows(ds, off, rich=True, me=me, which=which):
                k = row.get("key")
                if not k or k in seen:
                    continue
                seen.add(k)
                rows.append(row)
        if not rows:
            return []
        taken = set()
        try:
            taken = {r["key"] for r in self._taken_decisions(ds, rich=False)}
        except Exception:
            taken = set()
        leg = None
        leg_st = None
        try:
            import legality as _leg_d

            leg = _leg_d
            leg_st = _leg_d._state(self, me)
        except Exception:
            leg, leg_st = None, None
        out = []
        for row in rows:
            if _eval_takeable_row(row, taken, leg, leg_st):
                out.append(row)
        if rich:
            out.sort(key=lambda r: (not r.get("mine"), r.get("category") or "", r["key"]))
            return out
        return [{"key": r["key"], "ptr": r["ptr"], "list": r.get("list")} for r in out]

    def _running_decisions(self, ds):
        """读取进行中的决议（CDecisionStatus+0x148，按 8 字节步长扫描指针）。"""
        p = self.p
        out, seen = [], set()
        try:
            data = p.u64(ds + DS_RUNNING)
            size = p.i32(ds + DS_RUNNING + 12)
        except Exception:
            return out
        if not data or not (0 < size <= 512):
            return out
        for off in range(0, size * 0x20, 8):
            try:
                v = p.u64(data + off)
            except Exception:
                break
            if not v or v in seen:
                continue
            nm = self._decision_name(v)
            if nm:
                seen.add(v)
                out.append({"key": nm, "ptr": v})
        return out


__all__ = ["PoliticsDecisionPoolsMixin"]
