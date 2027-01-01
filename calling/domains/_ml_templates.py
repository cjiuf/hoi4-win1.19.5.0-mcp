# -*- coding: utf-8 -*-
"""陆军师模板读取、编制查询、子营类型与 PE 模板复制子 Mixin（拆分自 military_land.py）。"""
from __future__ import annotations

import struct

import offsets as O

from ._shared import (
    CO_ARMIES,
    CO_DIV_TEMPLATES,
    CO_SUBUNITS,
    CO_THEATRES,
    DT_NAME,
    SU_CATEGORY,
    SU_KEY,
    _arr,
    item_name,
)


def _pe_dup_template_result_base(cmd, source_name, target, dry_run, can, before, cost, xp):
    """构造 PE 复制师模板的公共返回结构（含 XP 询价与改编提示）。"""
    return {
        "ok": False,
        "mode": "pe-create-division-template",
        "cmd": hex(cmd),
        "source": source_name,
        "new_name": target,
        "dry_run": bool(dry_run),
        "can_execute": can,
        "before": before,
        "xp_cost": cost,
        "xp_cost_display": round(cost / 100000.0, 2),
        "army_xp": xp,
        "army_xp_display": round(xp / 100000.0, 2),
        "xp_after_estimate": round(max(0.0, (xp - cost) / 100000.0), 2),
        "hint": (
            "XP 费用由源模板当前营与支援连数量动态决定；如需在复制后改编，"
            "可先对源模板调 hoi4_template_edit(template=%r, ..., dry_run=true) 预估改编差价，"
            "确保总 XP 足够再执行。" % source_name
        ),
    }


def _count_template_subunits(p, templedit, tp, arr_off):
    """统计师模板某一行/支援数组中的非空子营数量分布。"""
    hdr = p.try_read(tp + arr_off, 16)
    if not hdr:
        return {}
    data, _cap, size = struct.unpack("<Qii", hdr)
    acc = {}
    for k in range(min(size, 60)):
        e = p.try_read(data + 8 * k, 8)
        if not e:
            break
        ep = struct.unpack("<Q", e)[0]
        kk = templedit.subunit_name(p, ep)
        if not kk:
            continue  # TNullObject / 空列占位槽
        acc[kk] = acc.get(kk, 0) + 1
    return acc


class MilitaryTemplatesMixin:
    """陆军师模板读取、编制查询、子营类型与 PE 模板复制子 Mixin。"""

    PE_CREATE_CTOR = O.CMD_CTOR_CREATE_TEMPLATE
    PE_CREATE_VT = O.CMD_VT_CREATE_TEMPLATE
    PE_CREATE_CANEXE = O.CMD_CANEXEC_CREATE_TEMPLATE
    PE_CREATE_SIZE = O.CMD_SIZE_CREATE_TEMPLATE

    def armies(self, tag=None):
        """列出国家全部陆军师（CArmy*）指针与 RTTI 类名。"""
        p = self.p
        c = self._c(tag)
        out = []
        for i, a in enumerate(_arr(p, c.ptr, CO_ARMIES)):
            out.append({"index": i, "ptr": hex(a), "class": self.oi.class_of(a)})
        return {"count": len(out), "armies": out}

    def division_templates(self, tag=None):
        """列出国家全部师编制模板的名称与指针。"""
        p = self.p
        c = self._c(tag)
        out = []
        for i, t in enumerate(_arr(p, c.ptr, CO_DIV_TEMPLATES)):
            out.append({"index": i, "name": item_name(p, t + DT_NAME), "ptr": hex(t)})
        return out

    def _template_handle(self, t_ptr):
        """读取 CDivisionTemplate 位于 +0x08 处的打包句柄 {type, id}。"""
        raw = self.p.read(t_ptr + 0x08, 8)
        t, i = struct.unpack("<ii", raw)
        return raw, t, i, (i << 32) | (t & 0xFFFFFFFF)

    def _pe_create_template_cost(self, cmd):
        """调用 PE 引擎函数计算创建师模板所需的陆军经验费用（单位 1/100000 XP）。"""
        import cmdwin

        p = self.p
        buf = cmdwin.alloc(self, 0x40)
        try:
            p.write(buf, b"\0" * 0x40)
            self.call(p.base + O.TPL_FN_CREATE_COST, (cmd, buf), absolute=True, force=True)
            return int(p.u64(buf))
        finally:
            try:
                cmdwin.free(self, buf)
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('domains._ml_templates._pe_create_template_cost', _diag_e)

    def _pe_army_xp(self, tag=None):
        """读取国家当前陆军经验池（引擎 1/100000 定点数单位）。"""
        import templedit

        c = self._c(tag)
        return int(templedit._pe_army_xp(self, int(c.tag_id)))

    def _pe_alloc_create_template_cmd(self, cmdwin, c, src_ref):
        """分配并构造 CCreateDivisionTemplateCommand，校验虚表后返回 `(cmd, err)`。"""
        p = self.p
        cmd = cmdwin.alloc(self, self.PE_CREATE_SIZE)
        p.write(cmd, b"\0" * self.PE_CREATE_SIZE)
        tagbuf = cmdwin.alloc(self, 0x10)
        p.write(tagbuf, struct.pack("<i", int(c.tag_id)) + b"\0" * 12)
        try:
            self.call(
                p.base + self.PE_CREATE_CTOR,
                (cmd, src_ref + 0x18, 0, tagbuf, 0),
                absolute=True,
                force=True,
            )
        except Exception as e:
            try:
                cmdwin.free(self, tagbuf)
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('domains._ml_templates._pe_alloc_create_template_cmd', _diag_e)
            return None, {
                "ok": False,
                "stage": "ctor",
                "cmd": hex(cmd),
                "error": "%s: %s" % (type(e).__name__, e),
            }
        try:
            cmdwin.free(self, tagbuf)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._ml_templates._pe_alloc_create_template_cmd', _diag_e)
        if p.u64(cmd) != p.base + self.PE_CREATE_VT:
            return None, {
                "ok": False,
                "stage": "ctor",
                "cmd": hex(cmd),
                "error": "ctor wrote vptr %#x, expected %#x"
                % (p.u64(cmd), p.base + self.PE_CREATE_VT),
            }
        return cmd, None

    def _pe_duplicate_template(self, source_name, tag=None, new_name=None, dry_run=False):
        """在 Windows PE 构建上基于现有模板深拷贝创建新师模板（支持 dry_run 零消耗询价，D-6）。"""
        import cmdwin

        p = self.p
        c = self._c(tag)
        rows = self.division_templates(c.tag)
        src_ref = next(
            (int(r["ptr"], 16) for i, r in enumerate(rows) if str(source_name) in (str(i), str(r.get("name")))),
            None,
        )
        if src_ref is None:
            return {
                "ok": False,
                "error": "template not found: %s" % source_name,
                "have": [r.get("name") for r in rows],
            }

        before = len(rows)
        target = new_name or (source_name + " Copy")
        cmd, err = self._pe_alloc_create_template_cmd(cmdwin, c, src_ref)
        if err is not None:
            return err

        # 改写内嵌拷贝的名称（MSVC std::string：+0 为 16 字节 SSO/指针联合体，+0x10 长度，+0x18 容量，共 32 字节）
        na = cmd + 0x28 + 0x08
        nb = target.encode("utf-8")
        if len(nb) <= 15:
            p.write(na, nb.ljust(16, b"\0") + struct.pack("<QQ", len(nb), 15))
        else:
            sb = cmdwin.alloc(self, len(nb) + 1)
            p.write(sb, nb + b"\0")
            p.write(na, struct.pack("<QQQQ", sb, 0, len(nb), len(nb)))

        cost = self._pe_create_template_cost(cmd)
        xp = self._pe_army_xp(c.tag)
        can = bool(self.call(p.base + self.PE_CREATE_CANEXE, (cmd, 0), absolute=True, force=True) & 0xFF)
        res = _pe_dup_template_result_base(cmd, source_name, target, dry_run, can, before, cost, xp)
        if not can:
            if cost > xp:
                res["blocked_by"] = "army_xp"
                res["error"] = (
                    "creating this template costs %.1f army XP, you only have %.1f"
                    % (cost / 100000.0, xp / 100000.0)
                )
                res["hint"] = (
                    "army XP comes from national focuses, an army chief with "
                    "experience_gain_army, and combat — hoi4_thresholds shows the pool"
                )
            else:
                res["error"] = (
                    "CCreateDivisionTemplateCommand::CanExecute refused although the XP cost "
                    "is covered (%.1f <= %.1f) — unexpected, report it"
                    % (cost / 100000.0, xp / 100000.0)
                )
            res["after"] = len(self.division_templates(c.tag))
            return res
        if dry_run:
            res["ok"] = True
            res["note"] = "dry_run: validated and quoted XP cost only; no command posted"
            return res

        cmdwin.attach_fake_vtable(self, cmd, self.PE_CREATE_VT)
        posted = cmdwin.post_drained(self, cmd, seconds=2.0)
        self._settle(0.3)
        after = self.division_templates(c.tag)
        res.update({
            "posted": posted,
            "after": len(after),
            "templates": [r.get("name") for r in after],
            "xp_after": self._pe_army_xp(c.tag),
            "ok": len(after) > before,
        })
        if not res["ok"]:
            res["error"] = "no new template appeared after posting"
        return res

    def duplicate_division_template(self, source_name, tag=None, new_name=None, dry_run=False):
        """基于现有师编制模板复制生成新模板（走 PE 安全路径并支持 dry_run 询价）。"""
        return self._pe_duplicate_template(source_name, tag, new_name, dry_run=dry_run)

    def template_composition(self, tag=None, only=None):
        """读取师模板的主力战斗营与支援连真实构成。"""
        import templedit

        p = self.p
        c = self._c(tag)
        out = []
        for i, t in enumerate(_arr(p, c.ptr, CO_DIV_TEMPLATES)):
            name = item_name(p, t + DT_NAME)
            if only is not None and str(only) not in (str(i), str(name)):
                continue
            out.append({
                "index": i,
                "name": name,
                "line": _count_template_subunits(p, templedit, t, 0x68),
                "support": _count_template_subunits(p, templedit, t, 0x88),
                "ptr": hex(t),
            })
        return out

    def subunit_types(self, tag=None, filter_text=""):
        """列出可用子营/支援连类型（国家数组为空时回退实时 CSubUnitDefinition 池）。"""
        p = self.p
        c = self._c(tag)
        flt = filter_text.lower()
        out = []
        for s in _arr(p, c.ptr, CO_SUBUNITS):
            k = item_name(p, s + SU_KEY)
            if k and (not flt or flt in k.lower()):
                out.append({"key": k, "category": item_name(p, s + SU_CATEGORY), "ptr": hex(s)})
        if not out:
            try:
                import templedit
                for k, ptr in sorted(templedit.live_pool(self).items()):
                    if k and (not flt or flt in k.lower()):
                        out.append({"key": k, "category": None, "ptr": hex(ptr), "source": "live_pool"})
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('domains._ml_templates.subunit_types', _diag_e)
        return out

    def theatres(self, tag=None):
        """列出国家的战区（CTheatre*）列表。"""
        p = self.p
        return [
            {"ptr": hex(t), "class": self.oi.class_of(t)}
            for t in _arr(p, self._c(tag).ptr, CO_THEATRES)
        ]
