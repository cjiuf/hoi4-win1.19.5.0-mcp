"""内政决议、政治理念/法案、推荐理念及顾问聘用领域 Mixin。"""
from __future__ import annotations

import re
import sys

from ._shared import (
    CO_DECISIONS,
    CO_POLITICS,
    DECISION_NAME,
    DS_ACTIVE,
    DS_ALL,
    DS_RUNNING,
    DS_VISIBLE,
    IDEA_NAME,
    PL_ACTIVE_IDEAS,
    PL_ALL_IDEAS,
    PL_PARTIES,
    _arr,
    _count,
    item_name,
    read_scoped,
)

class PoliticsMixin:
    """内政决议、政治理念/法案、推荐理念及顾问聘用领域 Mixin。"""

    # (need_ws, need_war, strict_gt, non_autocratic_needs_war)
    # 2026-11-27 (D-24 根治): 对齐 HOI4 1.19.5 common/ideas/_economic.txt 与 _manpower.txt
    # 真实脚本：war_economy 等使用严格大于 `has_war_support > 0.5`（0.500 不通过，必须 > 0.50），
    # 且非 fascism/communism 国家还需 has_war = yes。解析逻辑兼容旧 2 元组子类 mock。
    _LAW_GATE = {
        "free_trade": (0.0, False, False, False),
        "export_focus": (0.0, False, False, False),
        "limited_exports": (0.0, False, False, False),
        "civilian_economy": (0.0, False, False, False),
        "low_economic_mobilisation": (0.15, False, True, False),
        "partial_economic_mobilisation": (0.25, False, True, False),
        "war_economy": (0.50, False, True, True),
        "extensive_conscription": (0.20, False, False, False),
        "autarkic_economy": (0.50, False, True, False),
        "service_by_requirement": (0.60, True, True, False),
        "closed_economy": (0.0, True, False, False),
        "tot_economic_mobilisation": (0.80, True, True, False),
        "totaler_krieg_economy": (0.80, False, True, False),
        "all_adults_serve": (0.70, True, True, False),
        "all_men_serve": (0.80, True, True, False),
        "scraping_the_barrel": (0.85, True, True, False),
        "total_mobilization": (0.80, True, True, False),
    }

    @staticmethod
    def _unpack_law_gate(gate):
        """兼容 2/3/4 元组 _LAW_GATE，返回 (need_ws, need_war, strict_gt, non_auto_war)。"""
        n = len(gate)
        need_ws = float(gate[0])
        need_war = bool(gate[1])
        strict_gt = bool(gate[2]) if n >= 3 else False
        non_auto_war = bool(gate[3]) if n >= 4 else False
        return need_ws, need_war, strict_gt, non_auto_war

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
            i, d = m.end(), 1
            n = len(txt)
            while d and i < n:
                ch = txt[i]
                if ch == "{":
                    d += 1
                elif ch == "}":
                    d -= 1
                i += 1
            body = txt[m.end():i - 1]
            ma = re.search(r"\bavailable\s*=\s*\{", body)
            if not ma:
                return None
            j, da = ma.end(), 1
            nb = len(body)
            while da and j < nb:
                ch = body[j]
                if ch == "{":
                    da += 1
                elif ch == "}":
                    da -= 1
                j += 1
            raw = re.sub(r"#[^\n]*", "", body[ma.end():j - 1])
            clean = " ".join(raw.split())
            return clean[:240] if clean else None
        return None

    # Law hierarchy. `recommended_ideas` used to advertise ANY law of the same
    # category that was not active -- including civilian_economy while the country
    # was already on partial_economic_mobilisation. An agent that followed the
    # recommendation downgraded the country's economy.
    _LAW_RANK = {
        "undisturbed_isolation": 0, "isolation": 1,
        "civilian_economy": 2, "low_economic_mobilisation": 3,
        "partial_economic_mobilisation": 4, "war_economy": 5,
        "autarkic_economy": 5, "tot_economic_mobilisation": 6,
        "totaler_krieg_economy": 7,
        "disarmed_nation": 0, "volunteer_only": 1, "limited_conscription": 2,
        "extensive_conscription": 3, "service_by_requirement": 4,
        "all_adults_serve": 5, "all_men_serve": 5, "scraping_the_barrel": 6,
    }

    def _decision_name(self, d):
        return item_name(self.p, d + DECISION_NAME)

    @read_scoped(
        "decisions",
        key_fn=lambda self, tag=None, which="visible", rich=True: (self._rs_tag_key(tag), str(which), bool(rich)),
    )
    def decisions(self, tag=None, which="visible", rich=True):
        """Decisions, optionally with everything a player needs to judge one.

        2026-11-19: this used to return `{key, ptr}` and nothing else, so the
        tool was unusable — "GER_plan_z" tells you nothing about what it costs,
        whether it is a debug decision, or when it can be taken.  The script key
        is still the identity, but the row now carries the localised title, the
        category, the political-power cost, the run time and a readable slice of
        the `available` trigger (parsed from common/decisions, see
        decisions_meta.py).  `ptr` stays for hoi4_select_decision.

        2026-11-22 (P1-4): `which` now means what it says.
          * "visible"  — the country's visible tab        (CDecisionStatus+0x88)
          * "takeable" — everything the engine lists as candidate (+0xD0)
          * "active"   — decisions CURRENTLY IN PROGRESS   (+0x148)
          * "all"      — every definition                  (+0x10)
        Before this, "active" pointed at +0xD0, which is the candidate list: it
        returned 100+ rows at a point where nothing was running, and the UI's own
        "active" tab was empty.  +0x148 holds {vtable, CDecision*, ...} records;
        measured live, HOL/BEL/TUR/POR all carry `seize_some_trains_woo`
        (days_remove 180) there and GER carries nothing.
        """
        c = self._c(tag)
        me = c.tag
        ds = self.p.u64(c.ptr + CO_DECISIONS)
        if which == "active":
            rows = []
            known_tags = self._known_country_tags()
            for item in self._running_decisions(ds):
                nm = item["key"]
                row = {"key": nm, "ptr": item["ptr"], "running": True}
                if rich:
                    row.update(self.decision_meta(nm))
                    vt = self._decision_tag_scope(row.get("visible"),
                                                  row.get("available"),
                                                  key=nm, known_tags=known_tags)
                    row["visible_tag"] = vt
                    row["mine"] = (vt is None or vt == me)
                rows.append(row)
            return rows
        off = {"all": DS_ALL, "takeable": DS_ACTIVE,
               "visible": DS_VISIBLE}[which]
        known_tags = self._known_country_tags() if rich else None
        out = []
        for d in _arr(self.p, ds, off):
            nm = self._decision_name(d)
            if not nm:
                continue
            row = {"key": nm, "ptr": d}
            if rich:
                row.update(self.decision_meta(nm))
                vt = self._decision_tag_scope(row.get("visible"), row.get("available"),
                                              key=nm, known_tags=known_tags)
                row["visible_tag"] = vt
                # CDecisionStatus+0x88 is NOT strictly "this country's tab": the
                # engine also lists decisions that belong to another tag (their
                # `visible` block starts with `tag = ENG`, or key starts with `JAP_`/`SIA_`).
                row["mine"] = (vt is None or vt == me)
            out.append(row)
        if rich and which == "visible":
            out.sort(key=lambda r: (not r.get("mine"), r["key"]))
        return out

    def _running_decisions(self, ds):
        """Decisions in progress for one country (CDecisionStatus+0x148).

        The records are {vtable, CDecision*, ...} with a stride wider than 8, and
        the exact stride has not been disassembled; instead of guessing it, the
        block is scanned 8 bytes at a time for pointers that resolve to a decision
        name.  That is stride-independent and skips the vtable/padding words.
        """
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
        """The country a decision is scoped to, looking at triggers and TAG_ key prefix."""
        for vis in triggers:
            if not vis:
                continue
            m = re.search(r"\b(?:original_tag|tag)\s*=\s*([A-Z]{3})\b", vis)
            if m:
                return m.group(1)
        # 2026-11-23 (C-6): 如 JAP_sue_for_peace_nuke_mission / SIA_standing_our_ground_mission
        # 在 visible/available 里没写 tag=XXX，但 key 前缀本身是明确的他国 3 字母 TAG；
        # 仅当该前缀属于真实国家 TAG 集合（自动排除 MTG/AAT/BBA/NSB/DLC 等）时归属该国。
        if key:
            km = re.match(r"^([A-Z]{3})_", str(key))
            if km:
                pref = km.group(1)
                if known_tags and pref in known_tags:
                    return pref
        return None

    @staticmethod
    def _decision_visible_tag(vis):
        """The country a decision's `visible` trigger is scoped to, if any."""
        if not vis:
            return None
        m = re.search(r"\b(?:original_tag|tag)\s*=\s*([A-Z]{3})\b", vis)
        return m.group(1) if m else None

    def decision_meta(self, key):
        """Static metadata for one decision key (title / cost / trigger slice)."""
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
            "visible": m.get("visible"),
            "meta_source": "common/decisions" if m else "not in script files",
        }

    def decision_definitions(self):
        """key -> CDecision* from the game's own CDecisionDatabase (4187 entries)."""
        if getattr(self, "_dec_defs", None) is not None:
            return self._dec_defs
        p = self.p
        db = self.oi.singleton("CDecisionDatabase")
        out = {}
        for it in _arr(p, db, 0x28):
            nm = item_name(p, it + DECISION_NAME)
            if nm:
                out[nm] = it
        self._dec_defs = out
        return out

    def select_decision(self, key, tag=None):
        """Take a decision and PROVE it ran.

        2026-11-22 (P1-2): this used to return `ok` = the command's own return
        code, so a decision the engine refused (GER_plan_z, whose `visible` needs a
        focus that was never completed) came back as `ok:true, error:""` with
        nothing done.  "Visible" is not "available".  A decision only counts as
        taken when something observable changes: political power moves, or the
        decision shows up in the country's in-progress list (+0x148).  Otherwise
        the call fails and says why.
        """
        c = self._c(tag)
        target = None
        source = None
        for which in ("visible", "takeable", "all"):
            for d in self.decisions(c.tag, which, rich=False):
                if d["key"] == key:
                    target = d["ptr"]; source = which; break
            if target:
                break
        if not target:
            # Generic decisions (improved_worker_conditions, infrastructure_building_slot,
            # ...) are in the database but not in the country's "visible" array until a
            # category becomes visible. The command takes the definition pointer.
            target = self.decision_definitions().get(key)
            source = "database"
        if not target:
            raise KeyError("decision not found: %s" % key)
        pp0 = c.political_power
        try:
            running0 = {r["key"] for r in self.decisions(c.tag, "active", rich=False)}
        except Exception:
            running0 = set()
        with self:
            cmd = self.cmd.make("SelectDecision", tag=c.tag_id, decision_ptr=target)
            # CCommand::Run: CanExecute -> Post(queue, cmd, 1), the click path.
            rv = self._run_cmd(cmd)
        ran = bool(rv & 0xFF)
        for _ in range(8):
            self._settle(0.35)
            pp1 = c.political_power
            if pp1 != pp0:
                return {"ok": True, "decision": key, "source": source, "ran": ran,
                        "verified_by": "political_power",
                        "political_power_before": pp0, "political_power_after": pp1}
            try:
                running1 = {r["key"] for r in self.decisions(c.tag, "active", rich=False)}
            except Exception:
                running1 = running0
            if key in running1:
                return {"ok": True, "decision": key, "source": source, "ran": ran,
                        "verified_by": "active_list",
                        "political_power_before": pp0, "political_power_after": pp1}
        meta = self.decision_meta(key) or {}
        why = []
        if meta.get("available"):
            why.append("its `available` trigger is: %s" % meta["available"][:220])
        return {"ok": False, "decision": key, "source": source, "ran": ran,
                "verified_by": None,
                "error": ("the engine did not run it: political power, the in-progress "
                          "list and the decision itself are all unchanged after ~3 s. "
                          "A decision can be VISIBLE and still not takeable -- check "
                          "hoi4_decision_detail(key).available. " + " ".join(why)).strip(),
                "political_power_before": pp0,
                "political_power_after": c.political_power}

    def decision_detail(self, key, tag=None):
        p = self.p
        for which in ("visible", "active", "all"):
            for d in self.decisions(tag, which, rich=False):
                if d["key"] == key:
                    out = {"key": key, "list": which, "ptr": hex(d["ptr"])}
                    out.update(self.decision_meta(key))
                    out["fields"] = self.browse_object(d["ptr"], 0x80)["fields"][:16]
                    return out
        raise KeyError("no such decision: %s" % key)

    def _idea_entries(self, tag=None, which="all"):
        """Country idea instances: key, pointer, and the law-category object at +0xAA0.

        PL_ALL_IDEAS and PL_ACTIVE_IDEAS point at per-country CIdea instances. They are
        the correct operands for CReplaceIdeaCommand; CIdeaDatabase entries are only
        definitions and are not accepted as a law replacement operand.
        """
        p = self.p
        c = self._c(tag)
        pol = p.u64(c.ptr + CO_POLITICS)
        off = PL_ALL_IDEAS if which == "all" else PL_ACTIVE_IDEAS
        out = []
        for i in _arr(p, pol, off):
            nm = item_name(p, i + IDEA_NAME)
            if nm:
                out.append({"key": nm, "ptr": i, "category": p.u64(i + 0xAA0)})
        return out

    # 常见内阁角色槽位上限（HOI4 1.19 标准内阁布局）
    _ADVISOR_SLOT_MAX = {
        "political_advisor": 3,
        "high_command": 3,
        "army_chief": 1,
        "navy_chief": 1,
        "air_chief": 1,
        "theorist": 1,
    }

    def country_variables(self, tag=None):
        """零注入读取本国 CVariables 脚本变量哈希表（返回 {var_lower: float_value}）。

        PE 1.19.5.0 实证（2026-12-06）：
          `cvar = *(CCountry + 0x218)`，哈希桶 `tbl = *(cvar + 0x18)`，容量 `mask + 1`，
          单桶步长 `0x30`：`+0x08` 为小写变量名 `std::string`，`+0x28` 为 `int64 fixed(1e5)`。
          例如 `ger_ascended_advisor_1 = 6.0` (Hess)、`ger_ascending_advisor = 1.0` (Todt)。
        """
        import offsets as _O
        import struct as _st
        p = getattr(self, "p", None)
        if p is None or not hasattr(p, "u64"):
            return {}
        try:
            c = self._c(tag)
            cvar = p.u64(c.ptr + getattr(_O, "CO_VARIABLES", 0x218))
            if not cvar or cvar < 0x10000:
                return {}
            tbl = p.u64(cvar + getattr(_O, "CVAR_TABLE", 0x18))
            mask = int(p.i32(cvar + getattr(_O, "CVAR_MASK", 0x24)) or 0)
            if not tbl or tbl < 0x10000 or not (0 < mask <= 65535):
                return {}
            stride = int(getattr(_O, "CVAR_STRIDE", 0x30))
            key_off = int(getattr(_O, "CVAR_KEY_OFF", 0x08))
            val_off = int(getattr(_O, "CVAR_VAL_OFF", 0x28))
            fixed = float(getattr(_O, "FIXED", 100000) or 100000)
            cap = mask + 1
            raw = p.read(tbl, cap * stride)
            out = {}
            for idx in range(cap):
                base_o = idx * stride
                # +0x04 为占用标记，+0x08..+0x27 为 MSVC std::string (len @ +0x10, cap @ +0x18)
                sz = _st.unpack_from("<Q", raw, base_o + key_off + 0x10)[0]
                scap = _st.unpack_from("<Q", raw, base_o + key_off + 0x18)[0]
                if not (1 <= sz <= scap <= 128):
                    continue
                if scap < 16:
                    s_bytes = raw[base_o + key_off : base_o + key_off + sz]
                else:
                    s_ptr = _st.unpack_from("<Q", raw, base_o + key_off)[0]
                    if not (0x10000 < s_ptr < 0x7F0000000000):
                        continue
                    s_bytes = p.try_read(s_ptr, sz)
                    if not s_bytes or len(s_bytes) != sz:
                        continue
                try:
                    name = s_bytes.decode("ascii")
                except Exception:
                    continue
                if not name or not all(32 < ord(ch) < 127 for ch in name):
                    continue
                val_raw = _st.unpack_from("<q", raw, base_o + val_off)[0]
                out[name.lower()] = round(val_raw / fixed, 5)
            return out
        except Exception:
            return {}

    def active_character_advisors(self, tag=None):
        """零注入读取当前已雇佣的角色型内阁顾问（CCountryCharacters + 0x58）。

        2026-12-06 (#6 根治): HOI4 1.19 中角色型顾问（如隆美尔/伦德施泰特/舍尔纳/雷德尔/曼施泰因/贝克）
        并不进入 `CPoliticalStatus.active_ideas`，而是保存在 `CCountryCharacters + 0x58`
        (`CPdxArray<CAdvisor*>`) 中；每个 `CAdvisor` 的 `+0x30` 为 `idea_token`，`+0x80` 为 `slot`。
        """
        import offsets as _O
        p = getattr(self, "p", None)
        if p is None or not hasattr(p, "u64"):
            return {"active": [], "slots": {}, "source": "unavailable"}
        try:
            c = self._c(tag)
            cc = p.u64(c.ptr + getattr(_O, "CO_CHARACTERS", 0xFF0))
            if not cc or cc < 0x10000:
                return {"active": [], "slots": {}, "source": "unavailable"}
            arr_off = getattr(_O, "CC_ACTIVE_ADVISORS", 0x58)
            tok_off = getattr(_O, "ADV_TOKEN", 0x30)
            slot_off = getattr(_O, "ADV_SLOT", 0x80)
            char_off = getattr(_O, "ADV_CHARACTER", 0x10)
            rows = []
            by_slot = {}
            for adv in _arr(p, cc, arr_off):
                if not adv or adv < 0x10000:
                    continue
                tok = item_name(p, adv + tok_off) or ""
                sl = item_name(p, adv + slot_off) or ""
                ch_ptr = 0
                try:
                    ch_ptr = int(p.u64(adv + char_off) or 0)
                except Exception:
                    ch_ptr = 0
                if not tok and not sl:
                    continue
                rec = {
                    "idea_token": tok,
                    "slot": sl,
                    "character_ptr": hex(ch_ptr) if ch_ptr else None,
                    "ptr": hex(adv),
                }
                rows.append(rec)
                if sl:
                    by_slot.setdefault(sl, []).append(tok)
            # 2026-12-07 (P2 根治): 德国 1.19 核心圈三人组（bormann / goring / todt / goebbels /
            # himmler / speer / hess 等带 `visible = { always = no }` 的核心圈角色）在引擎内由独立核心圈
            # 槽位承载，不占用常规 3/3 `political_advisor` 槽位；将其单独隔离计入 `inner_circle_active`，
            # 避免已雇 3 位核心圈 + 2 位常规顾问时误判 `political_advisor` 满槽（实际为 2/3，仍可雇第 3 位）。
            inner_circle_tokens = set()
            if str(c.tag or "").upper() == "GER":
                inner_circle_tokens.update({
                    "martin_bormann", "ger_hermann_goring", "todt", "fritz_todt",
                    "joseph_goebbels", "heinrich_himmler", "albert_speer", "rudolf_hess",
                })
                try:
                    import advisors as _adv_ic
                    for _ar_ic in (_adv_ic.load_advisors("GER") or ()):
                        if _ar_ic.get("slot") == "political_advisor":
                            _vb_ic = str(_ar_ic.get("visible_block") or "").lower()
                            if re.search(r"\balways\s*=\s*no\b", _vb_ic):
                                _tk_ic = str(_ar_ic.get("idea_token") or "").lower()
                                _ck_ic = str(_ar_ic.get("character") or "").lower()
                                if _tk_ic:
                                    inner_circle_tokens.add(_tk_ic)
                                if _ck_ic:
                                    inner_circle_tokens.add(_ck_ic)
                except Exception:
                    pass

            slots_summary = {}
            for sl_name, cap in self._ADVISOR_SLOT_MAX.items():
                members = list(by_slot.get(sl_name, []))
                ic_members = []
                if sl_name == "political_advisor" and inner_circle_tokens:
                    reg_members = []
                    for m_tok in members:
                        if str(m_tok).lower() in inner_circle_tokens:
                            ic_members.append(m_tok)
                        else:
                            reg_members.append(m_tok)
                    members = reg_members
                entry_sl = {
                    "used": len(members),
                    "max": cap,
                    "full": len(members) >= cap,
                    "active": members,
                }
                if ic_members:
                    entry_sl["inner_circle_active"] = ic_members
                    entry_sl["inner_circle_isolated"] = True
                slots_summary[sl_name] = entry_sl
            for sl_name, members in by_slot.items():
                if sl_name not in slots_summary:
                    slots_summary[sl_name] = {
                        "used": len(members),
                        "max": None,
                        "full": False,
                        "active": members,
                    }
            return {"active": rows, "slots": slots_summary, "source": "memory_zero_inject"}
        except Exception:
            return {"active": [], "slots": {}, "source": "unavailable"}

    def politics(self, tag=None):
        p = self.p
        c = self._c(tag)
        pol = p.u64(c.ptr + CO_POLITICS)
        active = self._idea_entries(tag, "active")
        ruling_ideo = None
        try:
            import legality as _leg
            ruling_ideo = _leg.ruling_ideology(self, c.tag)
        except Exception:
            ruling_ideo = None
        return {
            "political_power": c.political_power,
            "ruling_party_popularity": c.ruling_party_popularity,
            "ruling_ideology": ruling_ideo,
            "active_ideas": [a["key"] for a in active],
            "active_idea_ptrs": active,
            "available_idea_count": _count(p, pol, PL_ALL_IDEAS),
            "party_count": _count(p, pol, PL_PARTIES),
        }

    def available_ideas(self, tag=None, filter_text=""):
        out = []
        for e in self._idea_entries(tag, "all"):
            if not filter_text or filter_text.lower() in e["key"].lower():
                out.append(e)
        return out

    def _rejected_session_key(self, tag=None):
        """生成 `(pid, TAG)` 会话键与当前游戏日号，用于会话级记忆已被 CanExecute 拒绝的法案/顾问与满槽。"""
        pid = getattr(getattr(self, "p", None), "pid", None)
        my_tag = str(tag or "").upper()
        day_b = None
        try:
            d = self.date()
            if isinstance(d, dict) and d.get("raw") is not None:
                day_b = int(d["raw"]) // 24
        except Exception:
            day_b = None
        return (pid, my_tag), day_b

    def _record_engine_rejected_idea(self, key, tag=None, *, ttl_days=30, ws=None, at_war=None, slot=None):
        """记录被引擎 CanExecute 明确拒绝的法案/顾问键（会话级 30 天内有效，状态变化自动失效）。

        2026-12-06: 此前按单日 day_bucket 清零导致隔天即复活虚报 `available=True`，
        连带阻断 `PP_CAP` 的 `no_clear_spend` 免死锁。现改为按 `(pid, tag)` 记录游戏日号与
        前置状态指纹（war_support / at_war），在 30 天内且状态未实质改善时持续标记不可用。
        """
        if not key:
            return
        skey, day_b = self._rejected_session_key(tag)
        cache = getattr(self, "_engine_rejected_ideas", None)
        if cache is None:
            cache = self._engine_rejected_ideas = {}
        if len(cache) > 16:
            for old_k in list(cache.keys())[:-8]:
                cache.pop(old_k, None)
        bucket = cache.setdefault(skey, {})
        bucket[str(key).lower()] = {
            "day": day_b,
            "ttl": int(ttl_days),
            "ws": round(float(ws), 2) if ws is not None else None,
            "at_war": bool(at_war) if at_war is not None else None,
            "slot": str(slot).lower() if slot else None,
        }

    def _record_engine_slot_full(self, slot, tag=None, *, active_fp=None, ttl_days=30):
        """当无额外未核验门控且 PP 足够的顾问被 CanExecute 拒绝时，标记该槽位在当前内阁指纹下已实质满槽。"""
        if not slot:
            return
        skey, day_b = self._rejected_session_key(tag)
        scache = getattr(self, "_engine_full_slots", None)
        if scache is None:
            scache = self._engine_full_slots = {}
        scache.setdefault(skey, {})[str(slot).lower()] = {
            "day": day_b,
            "ttl": int(ttl_days),
            "active_fp": tuple(sorted(active_fp)) if active_fp is not None else None,
        }

    def _is_engine_slot_full(self, slot, tag=None, *, active_fp=None):
        if not slot:
            return False
        scache = getattr(self, "_engine_full_slots", None)
        if not scache:
            return False
        skey, day_b = self._rejected_session_key(tag)
        rec = (scache.get(skey) or {}).get(str(slot).lower())
        if not rec:
            return False
        if day_b is not None and rec.get("day") is not None:
            if day_b < rec["day"] or (day_b - rec["day"]) > int(rec.get("ttl") or 30):
                return False
        saved_fp = rec.get("active_fp")
        if saved_fp is not None and active_fp is not None:
            if tuple(sorted(active_fp)) != saved_fp:
                return False
        return True

    def _is_engine_rejected_today(self, *keys, tag=None, ws=None, at_war=None):
        cache = getattr(self, "_engine_rejected_ideas", None)
        if not cache:
            return False
        skey, day_b = self._rejected_session_key(tag)
        bucket = cache.get(skey)
        if not bucket:
            return False
        for k in keys:
            if not k:
                continue
            rec = bucket.get(str(k).lower())
            if not rec:
                continue
            if day_b is not None and rec.get("day") is not None:
                if day_b < rec["day"] or (day_b - rec["day"]) > int(rec.get("ttl") or 30):
                    continue
            # 若战支显著上升（>= +0.05）或从未开战转为开战，自动失效允许重评
            if ws is not None and rec.get("ws") is not None and float(ws) >= float(rec["ws"]) + 0.05:
                continue
            if at_war is not None and rec.get("at_war") is False and bool(at_war) is True:
                continue
            return True
        return False

    def idea_catalog(self, tag=None, slot=None, filter_text="", include_advisors=True,
                     limit=120, advisors_first=False):
        """统一返回当前国家的法案 / 工业设计商 / 顾问完整目录（纯只读 0 注入）。

        每条记录统一携带 `(key, kind, slot, cost, active, available, mutually_exclusive_with)`，
        让 Standing Orders 编译器与 `hoi4_inspect(idea_catalog / advisors)` 可以在声明期做存在性、
        槽位冲突、脚本触发器与 PP 费用校验。
        """
        import advisors as _adv

        c = self._c(tag)
        my_tag = c.tag
        try:
            pol = self.politics(my_tag) or {}
        except Exception:
            pol = {}
        active_set = set(pol.get("active_ideas") or ())
        live_all = {}
        try:
            for e in self._idea_entries(my_tag, "all") or ():
                if e.get("key"):
                    live_all[e["key"]] = e
        except Exception:
            live_all = {}

        static_cat = _adv.load_ideas_catalog()
        slot_flt = str(slot or "").strip().lower()
        txt_flt = str(filter_text or "").strip().lower()

        rows = []
        seen = set()

        # 预先统计非 country 槽位当前活跃 idea（用于标注工业商/设计商等槽位占用）
        active_by_slot = {}
        for ak in active_set:
            ameta = static_cat.get(ak) or {}
            asl = ameta.get("slot")
            if asl and asl != "country":
                active_by_slot.setdefault(asl, []).append(ak)

        # 1) 合并本国 live ideas 与静态法案/工业槽位元数据
        candidate_keys = list(live_all.keys())
        for k in active_set:
            if k not in live_all:
                candidate_keys.append(k)
        # 无 live ideas（如离线测试）时仍纳入核心法案表
        if not candidate_keys:
            for k, meta in static_cat.items():
                if meta.get("is_law"):
                    candidate_keys.append(k)

        # 2026-11-26 (A3 性能优化): 循环外单次读取 summary、at_war、active_character_advisors 与 legality._state
        try:
            _sum_cache = c.summary()
        except Exception:
            _sum_cache = None
        _at_war_cache = None
        try:
            import combat as _cb_ic
            _at_war_cache = bool(_cb_ic.at_war(self, my_tag))
        except Exception:
            try:
                _at_war_cache = bool((self.wars(my_tag) or {}).get("at_war"))
            except Exception:
                _at_war_cache = False

        char_adv_info = {"active": [], "slots": {}, "source": "unavailable"}
        if include_advisors:
            try:
                char_adv_info = self.active_character_advisors(my_tag) or char_adv_info
            except Exception:
                char_adv_info = {"active": [], "slots": {}, "source": "unavailable"}

        tag_pref_low = my_tag.lower() + "_"
        active_char_tokens = {
            (str(x.get("idea_token") or "").lower(), str(x.get("slot") or "").lower())
            for x in (char_adv_info.get("active") or ())
        }
        active_char_tokens_any = {
            str(x.get("idea_token") or "").lower()
            for x in (char_adv_info.get("active") or ())
            if x.get("idea_token")
        }
        # 供 legality._eval_tristate 求值 `<CHAR> = { is_hired_as_advisor = yes|no }`
        active_adv_names = None
        if char_adv_info.get("source") == "memory_zero_inject":
            active_adv_names = set()
            for tok_l in active_char_tokens_any:
                active_adv_names.add(tok_l)
                if tok_l.startswith(tag_pref_low):
                    active_adv_names.add(tok_l[len(tag_pref_low):])
                else:
                    active_adv_names.add(tag_pref_low + tok_l)
            for ak in active_set:
                active_adv_names.add(str(ak).lower())

        active_dlcs = None
        if hasattr(self, "_active_dlcs"):
            try:
                active_dlcs = set(self._active_dlcs(my_tag) or ())
            except Exception:
                active_dlcs = None

        adv_rows = []
        if include_advisors:
            try:
                adv_rows = _adv.load_advisors(my_tag) or []
            except Exception:
                adv_rows = []

        # 单次构建 legality._state（保持 A3 单次调用性能契约）
        need_leg = bool(adv_rows) or any(
            (static_cat.get(k) or {}).get("visible_block")
            or (static_cat.get(k) or {}).get("available_block")
            for k in candidate_keys
            if k not in self._LAW_GATE
        )
        _leg = None
        _leg_st = None
        if need_leg:
            try:
                import legality as _leg_mod
                _leg = _leg_mod
                _leg_st = _leg._state(self, my_tag)
                if isinstance(_leg_st, dict):
                    if _leg_st.get("government") is None and pol.get("ruling_ideology"):
                        _leg_st["government"] = pol.get("ruling_ideology")
                    if _leg_st.get("active_ideas") is None:
                        _leg_st["active_ideas"] = set(active_set)
                    if _leg_st.get("active_advisors") is None and active_adv_names is not None:
                        _leg_st["active_advisors"] = set(active_adv_names)
                    if _leg_st.get("active_dlcs") is None and active_dlcs is not None:
                        _leg_st["active_dlcs"] = set(active_dlcs)
            except Exception:
                _leg = None
                _leg_st = None

        def _eval_blocks(obj_meta, bnames=("visible_block", "available_block")):
            """统一用 legality 三值引擎求值脚本块，返回 (ok_bool, blk_reason, unverified_list)。"""
            if _leg is None or _leg_st is None:
                return True, None, []
            eval_tri = getattr(_leg, "_eval_tristate", None)
            unver = []
            for bname in bnames:
                blk_txt = obj_meta.get(bname)
                if not blk_txt:
                    continue
                unk = []
                if callable(eval_tri):
                    tri = eval_tri(blk_txt, _leg_st, unk)
                    if tri is False:
                        return False, "%s unmet" % bname, unver
                    if tri is None and unk:
                        unver.extend(unk)
                        if any("has_country_flag" in str(u) for u in unk):
                            return (
                                False,
                                "%s requires unverified flag (%s)"
                                % (bname, ", ".join(str(u) for u in unk[:2])),
                                unver,
                            )
                else:
                    res_ev = _leg._eval(blk_txt, _leg_st, unk)
                    if not res_ev and not unk:
                        return False, "%s unmet" % bname, unver
                    if unk:
                        unver.extend(unk)
                        if any("has_country_flag" in str(u) for u in unk):
                            return (
                                False,
                                "%s requires unverified flag (%s)"
                                % (bname, ", ".join(str(u) for u in unk[:2])),
                                unver,
                            )
            return True, None, unver

        for k in candidate_keys:
            if k in seen:
                continue
            meta = static_cat.get(k) or {}
            sl = meta.get("slot") or "unknown"
            # 跳过纯国家精神（country）与隐藏理念（hidden_ideas，如 JAP_army_faction_tier_*），
            # 除非显式按槽位请求或处于 active 状态
            if sl in ("country", "hidden_ideas") and slot_flt != sl and k not in active_set:
                continue
            if slot_flt and sl.lower() != slot_flt:
                continue
            if txt_flt and txt_flt not in k.lower() and txt_flt not in sl.lower():
                continue
            seen.add(k)
            is_law = bool(meta.get("is_law") or k in self._LAW_GATE)
            cost = int(meta.get("cost")) if meta.get("cost") is not None else 150
            is_act = k in active_set
            gate_reason = None
            unver_idea = []
            if not is_act:
                if is_law:
                    gate_reason = self._idea_block_reason(
                        k, c, my_tag, summary=_sum_cache, at_war=_at_war_cache,
                        ideology=pol.get("ruling_ideology"),
                    )
                    # 非 _LAW_GATE 中的特殊法案（如 autarkic_economy_improved / special_economic_zones
                    # / disarmed_nation / volunteer_only）同样校验脚本 visible/available 与 PP 费用
                    if gate_reason is None and k not in self._LAW_GATE:
                        ok_l, blk_l, unver_idea = _eval_blocks(meta)
                        if not ok_l:
                            gate_reason = blk_l
                    if gate_reason is None and cost > 0:
                        _pp_v = None
                        if isinstance(_sum_cache, dict) and _sum_cache.get("political_power") is not None:
                            _pp_v = float(_sum_cache.get("political_power"))
                        elif pol.get("political_power") is not None:
                            _pp_v = float(pol.get("political_power"))
                        if _pp_v is not None and _pp_v < float(cost):
                            gate_reason = "costs %d political power (have %d)" % (cost, int(_pp_v))
                else:
                    ok_id, blk_id, unver_idea = _eval_blocks(meta)
                    if not ok_id:
                        gate_reason = blk_id
                if gate_reason is None and self._is_engine_rejected_today(
                    k, tag=my_tag,
                    ws=(_sum_cache.get("war_support") if isinstance(_sum_cache, dict) else None),
                    at_war=_at_war_cache,
                ):
                    gate_reason = "CanExecute refused earlier in this session"
            rec_id = {
                "key": k,
                "kind": "law" if is_law else "idea",
                "slot": sl,
                "cost": cost,
                "active": is_act,
                "available": is_act or (gate_reason is None),
                "block_reason": gate_reason,
                "mutually_exclusive_with": list(meta.get("mutually_exclusive_with") or ()),
            }
            if sl != "country" and sl in active_by_slot:
                occ = [x for x in active_by_slot[sl] if x != k]
                if occ:
                    rec_id["slot_occupied_by"] = sorted(occ)
            if unver_idea:
                rec_id["trigger_unverified"] = True
                rec_id["unverified_triggers"] = list(dict.fromkeys(str(u) for u in unver_idea))[:4]
            if not is_act and self._is_engine_rejected_today(
                k, tag=my_tag,
                ws=(_sum_cache.get("war_support") if isinstance(_sum_cache, dict) else None),
                at_war=_at_war_cache,
            ):
                rec_id["engine_rejected_today"] = True
            rows.append(rec_id)

        # 2) 合并本国顾问角色表（common/characters）+ 零注入活跃角色顾问槽位（#6 根治）
        if include_advisors and adv_rows:
            slot_info_map = char_adv_info.get("slots") or {}
            # 2026-12-06: 多 DLC `instance` 预选 —— 若某角色同时存在无 DLC 与 DLC 版本
            # （如 GER_ernst_thalmann 区分 Gotterdammerung），过滤掉 `instance_allowed_block`
            # 确定不满足的旧版本，确保生效实例不被抢占。
            filtered_advs = []
            for a in adv_rows:
                inst_blk = a.get("instance_allowed_block")
                if inst_blk and _leg is not None and _leg_st is not None:
                    ok_inst, _, _ = _eval_blocks({"instance_allowed_block": inst_blk}, ("instance_allowed_block",))
                    if not ok_inst:
                        continue
                filtered_advs.append(a)

            for a in filtered_advs:
                ck = a.get("character") or ""
                tok = a.get("idea_token") or ck
                sl = a.get("slot") or "political_advisor"
                if slot_flt and sl.lower() != slot_flt:
                    continue
                if txt_flt and txt_flt not in ck.lower() and txt_flt not in tok.lower() and txt_flt not in sl.lower():
                    continue
                if ck in seen:
                    continue
                seen.add(ck)
                cost = int(a.get("cost")) if a.get("cost") is not None else 150
                ck_low, tok_low, sl_low = ck.lower(), tok.lower(), sl.lower()
                ck_short = ck_low[len(tag_pref_low):] if ck_low.startswith(tag_pref_low) else ck_low
                is_active = (
                    (ck in active_set)
                    or (tok in active_set)
                    or ((tok_low, sl_low) in active_char_tokens)
                    or ((ck_low, sl_low) in active_char_tokens)
                    or ((ck_short, sl_low) in active_char_tokens)
                    or (tok_low in active_char_tokens_any and not sl_low)
                )
                avail_ok = True
                blk = None
                slot_full = False
                unverified_trigs = []
                # 若同槽已满（或已被引擎 CanExecute 实证满槽，且本人不在职），直接判不可雇佣
                sl_meta = slot_info_map.get(sl)
                _sl_active_fp = (sl_meta.get("active") or ()) if isinstance(sl_meta, dict) else ()
                if not is_active and sl_meta and sl_meta.get("full"):
                    avail_ok = False
                    slot_full = True
                    blk = "slot %s is full (%d/%d: %s)" % (
                        sl,
                        int(sl_meta.get("used") or 0),
                        int(sl_meta.get("max") or 0),
                        ", ".join(sl_meta.get("active") or ()),
                    )
                elif not is_active and self._is_engine_slot_full(sl, tag=my_tag, active_fp=_sl_active_fp):
                    avail_ok = False
                    slot_full = True
                    blk = "slot %s refused by CanExecute earlier (effectively full)" % sl
                if avail_ok and not is_active:
                    try:
                        ok_ev, blk_ev, unver_ev = _eval_blocks(a, ("visible_block", "available_block"))
                        unverified_trigs.extend(unver_ev)
                        if not ok_ev:
                            avail_ok = False
                            blk = blk_ev
                    except Exception:
                        pass
                if avail_ok and not is_active and self._is_engine_rejected_today(ck, tok, tag=my_tag):
                    avail_ok = False
                    blk = "CanExecute refused earlier in this session"
                rec_adv = {
                    "key": ck,
                    "idea_token": tok,
                    "kind": "advisor",
                    "slot": sl,
                    "cost": cost,
                    "active": is_active,
                    "available": is_active or avail_ok,
                    "slot_full": slot_full,
                    "block_reason": blk,
                    "traits": list(a.get("traits") or ()),
                    "mutually_exclusive_with": list(a.get("mutually_exclusive_with") or ()),
                }
                if unverified_trigs:
                    rec_adv["trigger_unverified"] = True
                    rec_adv["unverified_triggers"] = list(dict.fromkeys(str(u) for u in unverified_trigs))[:4]
                if not is_active and self._is_engine_rejected_today(ck, tok, tag=my_tag):
                    rec_adv["engine_rejected_today"] = True
                rows.append(rec_adv)

        if advisors_first:
            # 供 hoi4_inspect(topic='advisors') 使用：顾问优先且“可雇未在职 > 在职 > 不可雇”，
            # 防止排序靠后的 political_advisor 被大量 law 或不可雇角色挤出截断窗口。
            def _adv_sort_key(r):
                k_ord = 0 if r["kind"] == "advisor" else (1 if r["kind"] == "law" else 2)
                if r["available"] and not r["active"]:
                    st_ord = 0
                elif r["active"]:
                    st_ord = 1
                else:
                    st_ord = 2
                return (k_ord, st_ord, r["slot"], r["key"])
            rows.sort(key=_adv_sort_key)
        else:
            rows.sort(key=lambda r: (0 if r["kind"] == "law" else (1 if r["kind"] == "advisor" else 2),
                                     r["slot"], r["key"]))
        lim = max(1, int(limit or 120))
        items_out = rows[:lim]
        out_cat = {
            "tag": my_tag,
            "political_power": pol.get("political_power", getattr(c, "political_power", None)),
            "active_ideas": sorted(active_set),
            "total": len(rows),
            "returned": len(items_out),
            "limit": lim,
            "truncated": len(rows) > len(items_out),
            "prefilter_note": (
                "character advisor occupancy is live zero-inject from CCountryCharacters+0x58; "
                "law/advisor `available` checks strict `>` war_support, war/ideology, NOR/IF-ELSE triggers, "
                "mutual advisor exclusions (`is_hired_as_advisor`), DLC instance selection, and slot capacity, "
                "while country-flag triggers remain authoritatively verified by CanExecute."
            ),
            "items": items_out,
        }
        if char_adv_info.get("source") == "memory_zero_inject":
            out_cat["advisor_slots"] = char_adv_info.get("slots")
            out_cat["active_character_advisors"] = [
                {"idea_token": x["idea_token"], "slot": x["slot"]}
                for x in (char_adv_info.get("active") or ())
            ]
        return out_cat

    def _find_idea(self, key, tag=None):
        for e in self._idea_entries(tag, "all"):
            if e["key"] == key:
                return e
        return None

    def _active_idea_in_category(self, category, tag=None):
        if not category:
            return None
        for e in self._idea_entries(tag, "active"):
            if e["category"] == category:
                return e
        return None

    def _replace_cmd(self, old, new, tag=None):
        c = self._c(tag)
        return self.cmd.make("CReplaceIdea", tag=c.tag_id,
                             old_ptr=old["ptr"], new_ptr=new["ptr"])

    def _free_cmd(self, cmd_ptr):
        """Return a command object to the game's heap.

        `cmd.make()` allocates with the game's operator new. A command that is
        only used for a dry-run CanExecute is never posted, so the game never
        frees it. Leaking one per probe used to add ~500 MB of game memory per
        hoi4_overview call, which OOM-killed the whole box (the MCP child hit
        7.8 GB and the attached game died with it).
        """
        if not cmd_ptr:
            return
        try:
            self.free(cmd_ptr)
        except Exception:
            pass

    def _replace_can_execute(self, old, new, tag=None):
        """Windows PE 下交由 replace_idea 内部 cmdwin 门禁核验。"""
        return False

    def replace_idea(self, key, tag=None):
        """Replace the current law in the same category, using the game's own command."""
        c = self._c(tag)
        new = self._find_idea(key, tag)
        if not new:
            raise KeyError("idea not found: %s" % key)
        old = self._active_idea_in_category(new["category"], tag)
        if not old:
            raise KeyError("no active idea in category for: %s" % key)
        before = c.political_power
        # 2026-11-22 (P1-3): work out WHY it would be refused before we post, so a
        # silent failure can be explained.  Live case: war_economy came back
        # run:true / error:"" / active:false while the real reason was PP -30
        # against a 150 PP law -- the caller could only guess.
        why = self._idea_block_reason(key, c, tag)
        with self:
            cmd = self._replace_cmd(old, new, tag)
            rv = self._run_cmd(cmd)
        # The law change lands on a later tick: poll instead of one 0.25s nap.
        active = set()
        for _ in range(10):
            self._settle(0.3)
            active = set(self.politics(c.tag)["active_ideas"])
            if key in active:
                break
        out = {"ok": key in active, "idea": key, "old": old["key"],
               "method": "replace", "run": bool(rv & 0xFF),
               "error": getattr(self, "_last_cmd_error", ""),
               "pp_before": before, "pp_after": c.political_power,
               "active": key in active}
        if key not in active:
            _ws_rej = None
            try:
                _ws_rej = (c.summary() or {}).get("war_support")
            except Exception:
                _ws_rej = None
            self._record_engine_rejected_idea(key, tag=c.tag, ws=_ws_rej)
            snip = None
            if not why:
                snip = self._law_available_snippet(key)
            out["reason"] = why or (
                "the engine refused the law change (CanExecute said no; script available: {%s})" % snip
                if snip else
                "the engine refused the law change (CanExecute said no; nothing else changed)"
            )
            if snip:
                out["available_trigger"] = snip
        return out

    def _idea_block_reason(self, key, c, tag=None, summary=None, at_war=None, ideology=None):
        """Best-effort explanation of why a law change would be refused."""
        reasons = []
        try:
            s = summary if isinstance(summary, dict) else c.summary()
            pp = int(s.get("political_power") or 0)
            ws = float(s.get("war_support") or 0)
        except Exception:
            return None
        gate = self._LAW_GATE.get(key)
        if gate:
            need_ws, need_war, strict_gt, non_auto_war = self._unpack_law_gate(gate)
            effective_need_war = need_war
            if non_auto_war and not effective_need_war:
                ideo = ideology
                if ideo is None:
                    try:
                        import legality as _leg_ig
                        ideo = _leg_ig.ruling_ideology(self, tag or c.tag)
                    except Exception:
                        ideo = None
                if ideo and str(ideo).lower() not in ("fascism", "communism"):
                    effective_need_war = True
            if effective_need_war:
                if at_war is None:
                    try:
                        import combat as _cb_br
                        at_war = bool(_cb_br.at_war(self, tag or c.tag))
                    except Exception:
                        try:
                            at_war = bool(self.wars(tag or c.tag).get("at_war"))
                        except Exception:
                            at_war = False
                if not at_war:
                    reasons.append(
                        "needs a war (non-fascist/communist requires has_war=yes)"
                        if (non_auto_war and not need_war) else
                        "needs a war (this law is war-only)"
                    )
            if strict_gt and need_ws > 0:
                if ws <= need_ws + 1e-6:
                    reasons.append("needs war_support > %.2f (strictly greater; have %.2f)" % (need_ws, ws))
            elif ws < need_ws:
                reasons.append("needs war_support >= %.2f (have %.2f)" % (need_ws, ws))
            if pp < 150:
                reasons.append("costs 150 political power (have %d)" % pp)
        return "; ".join(reasons) or None

    def can_replace_idea(self, key, tag=None):
        new = self._find_idea(key, tag)
        if not new:
            return {"id": key, "legal": False, "error": "idea not found"}
        old = self._active_idea_in_category(new["category"], tag)
        if not old:
            return {"id": key, "legal": False, "error": "no active idea in category"}
        with self:
            ok = self._replace_can_execute(old, new, tag)
        return {"id": key, "legal": ok, "current": old["key"],
                "method": "replace", "ptr": new["ptr"]}

    def recommended_ideas(self, tag=None, force=False):
        """Law candidates, pre-filtered IN PYTHON -- zero game calls, zero ptrace.

        `hoi4_overview` used to probe every candidate law with a real
        `CReplaceIdeaCommand::CanExecute` injection (~15 command allocations per
        cold call, dozens of stop/start cycles on the main thread).  That was the
        "overview takes several seconds" complaint AND the biggest source of
        `free(): invalid pointer`: every probe allocated a command in the game's
        heap.  The list below is now built from memory reads only:

          * free_trade / export_focus / limited_exports / partial_economic_mobilisation
            are always advertised when they are not the active law;
          * war_economy / extensive_conscription need war_support >= 0.50 or a war;
          * the late-war tiers additionally require a war and higher war support.

        `legal` is therefore a PRE-FILTER verdict, not a verdict from the game.
        The authoritative check is the single CanExecute that CCommand::Run does
        when the law is actually changed; a refusal shows up as ok=false there.
        """
        c = self._c(tag)
        active = {a["key"] for a in self._idea_entries(tag, "active")}
        summary = c.summary()
        ws = float(summary.get("war_support") or 0.0)
        try:
            import combat
            at_war = bool(combat.at_war(self, c.tag))
        except Exception:
            at_war = False
        order = ["free_trade", "export_focus", "limited_exports", "autarkic_economy",
                 "closed_economy", "civilian_economy", "low_economic_mobilisation",
                 "partial_economic_mobilisation", "war_economy",
                 "tot_economic_mobilisation", "totaler_krieg_economy",
                 "extensive_conscription", "service_by_requirement", "all_adults_serve",
                 "scraping_the_barrel", "all_men_serve", "total_mobilization"]
        have = {i["key"]: i for i in self._idea_entries(tag, "all")}
        out, blocked = [], []
        for k in order:
            if k not in have or k in active:
                continue
            new = have[k]
            old = self._active_idea_in_category(new["category"], tag)
            if not old:
                continue
            cur_rank = self._LAW_RANK.get(old["key"])
            new_rank = self._LAW_RANK.get(k)
            if cur_rank is not None and new_rank is not None and new_rank <= cur_rank:
                blocked.append({"id": k, "why": "would downgrade the current law %s"
                                                % old["key"]})
                continue
            gate_raw = self._LAW_GATE.get(k, (0.50, False, True, False))
            need_ws, need_war, strict_gt, non_auto_war = self._unpack_law_gate(gate_raw)
            if non_auto_war and not need_war:
                try:
                    import legality as _leg_ri
                    _ideo_ri = _leg_ri.ruling_ideology(self, c.tag)
                    if _ideo_ri and str(_ideo_ri).lower() not in ("fascism", "communism"):
                        need_war = True
                except Exception:
                    pass
            if need_war and not at_war:
                blocked.append({"id": k, "why": "needs a war"})
                continue
            if strict_gt and need_ws > 0:
                if ws <= need_ws + 1e-6:
                    blocked.append({"id": k, "why": "needs war_support > %.2f (strictly greater; have %.2f)"
                                                    % (need_ws, ws)})
                    continue
            elif ws < need_ws:
                blocked.append({"id": k, "why": "needs war_support >= %.2f (have %.2f)"
                                                   % (need_ws, ws)})
                continue
            out.append({"id": k, "ptr": new["ptr"], "cost_pp": 150,
                        "affordable": c.political_power >= 150,
                        "legal": True, "current": old["key"],
                        "method": "replace", "prefilter": True})
        return {"political_power": c.political_power, "ideas": out,
                "blocked": blocked, "war_support": ws, "at_war": at_war,
                "cached": False, "source": "python_prefilter"}

    def idea_definitions(self):
        """CIdeaDatabase definition pointers (the global idea/law/advisor definitions)."""
        if getattr(self, "_idea_defs", None) is not None:
            return self._idea_defs
        db = self.oi.singleton("CIdeaDatabase")
        out = {}
        if db:
            for x in _arr(self.p, db, 0x68):
                k = item_name(self.p, x + IDEA_NAME)
                if k:
                    out[k] = x
        self._idea_defs = out
        return out

    def add_idea(self, key, tag=None):
        """Apply an idea through the same command a politics-tab click uses.

        Laws and mutually-exclusive advisors are CReplaceIdeaCommand: the country
        already owns one idea in that category, so AddIdea would fail the category
        check. National spirits are CAddIdeaCommand. The branch is chosen from the
        country's own idea list, not guessed from the key.
        """
        c = self._c(tag)
        active = {a["key"] for a in self._idea_entries(tag, "active")}
        if key in active:
            return {"ok": True, "idea": key, "method": "already_active",
                    "run": True, "active": True,
                    "pp_before": c.political_power, "pp_after": c.political_power}
        new = self._find_idea(key, tag)
        if new and new["category"] and self._active_idea_in_category(new["category"], tag):
            return self.replace_idea(key, tag)

        # National spirits / first advisor in an empty category: CAddIdeaCommand.
        ptr = self.idea_definitions().get(key) or (new["ptr"] if new else None)
        if not ptr:
            # V2-04: advisors are not CIdeas at all — route them to CAddAdvisorCommand.
            try:
                hired = self.hire_advisor(key, tag)
            except Exception as e:
                hired = {"ok": False, "attempted": False, "error": repr(e)}
            if hired.get("attempted"):
                return hired
            raise KeyError("idea not found: %s" % key)
        before = c.political_power
        with self:
            cmd = self.cmd.make("AddIdea", tag=c.tag_id,
                                idea_ptr=ptr, flag=1)
            rv = self._run_cmd(cmd)
        self._settle()
        active2 = set(self.politics(c.tag)["active_ideas"])
        out = {"ok": key in active2, "idea": key, "method": "add",
               "run": bool(rv & 0xFF), "error": getattr(self, "_last_cmd_error", ""),
               "pp_before": before,
               "pp_after": c.political_power, "active": key in active2}
        if key not in active2:
            self._record_engine_rejected_idea(key, tag=c.tag)
            # 2026-11-22 (P1-3): run:true + error:"" + active:false is unreadable
            # on its own.  Say that the engine refused it and why we think so.
            out["reason"] = (self._idea_block_reason(key, c, tag)
                             or "the engine refused the idea (nothing changed; "
                                "national spirits cannot be added this way -- "
                                "advisors go through hoi4_hire_advisor)")
        return out

    def remove_idea(self, key, tag=None):
        p = self.p
        c = self._c(tag)
        pol = p.u64(c.ptr + CO_POLITICS)
        for i in _arr(p, pol, PL_ACTIVE_IDEAS):
            if item_name(p, i + IDEA_NAME) == key:
                with self:
                    self.cmd.send("RemoveIdea", tag=c.tag_id, idea_ptr=i, flag=1)
                self._settle()
                return {"ok": key not in self.politics(c.tag)["active_ideas"], "idea": key}
        raise KeyError("not an active idea: %s" % key)

    def idea_categories(self, tag=None):
        """Idea, law and advisor categories: law slots and advisor roles."""
        p = self.p
        db = self.oi.singleton("CIdeaDatabase")
        out = []
        for c in _arr(p, db, 0x98):
            nm = None
            for o in range(0, 0x200, 8):
                v = item_name(p, c + o)
                if v and v.isprintable() and 2 < len(v) < 48:
                    nm = v
                    break
            out.append(nm)
        return [x for x in out if x]

    def hire_advisor(self, key, tag=None, slot_override=None):
        """Recruit a political advisor / chief of staff / theorist.

        1.19.4.1 CAddAdvisorCommand ctor 0x1CEB5C0, disassembled 2026-11-10:
            mov rax,[rsi+0x8] ; mov [rdi+0x24],rax  -> arg1 = CAdvisor* (handle at +0x08)
            mov r12,[rdx] ; mov rbx,[rdx+8] ...     -> arg2 = std::string* (slot name)
        Then CCommand::Run (CanExecute -> Post) through _run_cmd.
        """
        import advisors as _adv
        c = self._c(tag)
        rows = _adv.load_advisors(c.tag)
        k = (key or "").lower()
        row = None
        for r in rows:
            names = {r["character"].lower(), r["idea_token"].lower(),
                     r["character"].lower().replace(c.tag.lower() + "_", "")}
            if k in names:
                row = r
                break
        if row is None:
            return {"ok": False, "attempted": False,
                    "error": "no advisor named %r for %s" % (key, c.tag)}
        # 2026-11-12: refuse BEFORE injecting when the character's own script
        # trigger is provably unmet. legality._eval already implements the small
        # trigger subset used in common/characters; anything it cannot resolve
        # lands in `unknown` and we fall through to the engine as before.
        try:
            import legality as _leg
            _st = _leg._state(self, c.tag)
            _eval_tri = getattr(_leg, "_eval_tristate", None)
            for _bname in ("visible_block", "available_block"):
                _blk = row.get(_bname)
                if not _blk:
                    continue
                _unk = []
                if callable(_eval_tri):
                    _is_unmet = (_eval_tri(_blk, _st, _unk) is False)
                else:
                    _is_unmet = (not _leg._eval(_blk, _st, _unk) and not _unk)
                if _is_unmet:
                    return {"ok": False, "attempted": False,
                            "advisor": row["character"], "slot": row.get("slot"),
                            "error": "%s condition unmet: {%s}"
                                     % (_bname, " ".join(_blk.split())[:160])}
        except Exception:
            pass
        ch = 0
        for r in (self.characters(c.tag) or {}).get("characters", []):
            ck = (r.get("key") or "").lower()
            if ck == row["character"].lower() or ck.endswith(
                    row["character"].lower().replace(c.tag.lower() + "_", "")):
                ch = int(r["ptr"], 16)
                break
        if not ch and sys.platform != "win32":
            # 2026-11-16: only the Linux path needs the CCharacter pointer here.
            # The PE path asks `character_handle()` for a packed handle, and
            # `self.characters()` is truncated (67 of ~200 entries: it stops at
            # "hermann_goring"), so every advisor after H was refused with
            # "CCharacter not found" while 2000 PP sat at the cap.
            return {"ok": False, "attempted": True,
                    "error": "CCharacter for %s not found" % row["character"]}
        # CanExecute does __dynamic_cast(resolved_handle, CReferenceObject,
        # CCharacter) — the argument is the PERSON, not the CAdvisor. Confirmed by
        # reading the typeinfo at 0x43493e8 ("10CCharacter") and 0x44d8fa0
        # ("16CReferenceObject") that 0x1CEBC00 passes to __dynamic_cast.
        adv = ch

        slot = slot_override if slot_override is not None else (row.get("slot") or "")

        if sys.platform == "win32":
            # The PE build has neither g.malloc nor the Linux ctor VA, but cmdwin
            # knows CAddAdvisorCommand's real ctor — (this, handleptr, std::string*)
            # at 0x11D2B40 — so the hire goes through the same command queue a
            # politics-tab click uses. Success is read back from the live idea list,
            # not from the post return value: the hire lands on a game tick.
            token = (row.get("idea_token") or "").lower()
            cost = int(row.get("cost") or 0)
            try:
                pp0 = int(self.player().summary().get("political_power") or 0)
            except Exception:
                pp0 = 0
            pp1 = pp0
            if cost and pp0 < cost:
                return {"ok": False, "attempted": False, "advisor": row["character"],
                        "slot": slot, "cost": cost, "political_power": pp0,
                        "error": "not enough political power: have %d, need %d"
                                 % (pp0, cost)}
            r = None
            import cmdwin as _cw
            try:
                _h = self.character_handle(row["character"], c.tag)
                _packed = (_h["id"] << 32) | (_h["type"] & 0xFFFFFFFF)
                # 2026-11-15: PE disassembly (cmdwin.make_add_advisor) proved
                #   vtable 0x2A11A88, size 0x50, packed handle at +0x28,
                #   slot std::string at +0x30. pecmd's "ctor" 0x11D2F00 is the
                #   deleting destructor (vtable slot 0) -- NEVER call it. The
                #   old +0x24 offset was Linux's; CanExecute (0x11ECC20) reads
                #   +0x28, which is why the command posted but never applied.
                #   The built object is byte-identical to the real ctor's output.
                can0 = _cw.can_add_advisor(self, _packed, slot)
                if can0 is False:
                    self._record_engine_rejected_idea(row["character"], tag=c.tag, slot=slot)
                    self._record_engine_rejected_idea(token, tag=c.tag, slot=slot)
                    # 若本人未在职、PP 足够且脚本触发器全部确定满足（无 unknown），
                    # 引擎 CanExecute 仍拒绝说明该槽位在引擎端实质已满（如德国核心圈占槽）。
                    try:
                        _eff_cost = cost if cost else 150
                        if pp0 >= _eff_cost and slot:
                            _adv_info = self.active_character_advisors(c.tag) or {}
                            _sl_m = (_adv_info.get("slots") or {}).get(slot) or {}
                            _sl_act = list(_sl_m.get("active") or ())
                            _is_me_act = any(
                                str(x).lower() in (row["character"].lower(), token)
                                for x in _sl_act
                            )
                            if not _is_me_act:
                                import legality as _leg_sf
                                _st_sf = _leg_sf._state(self, c.tag)
                                _u_sf = []
                                _ok_sf = True
                                for _bn in ("visible_block", "available_block"):
                                    _bt = row.get(_bn)
                                    if _bt and _leg_sf._eval_tristate(_bt, _st_sf, _u_sf) is not True:
                                        _ok_sf = False
                                        break
                                if _ok_sf and not _u_sf:
                                    self._record_engine_slot_full(slot, tag=c.tag, active_fp=_sl_act)
                    except Exception:
                        pass
                    return {"ok": False, "attempted": True, "advisor": row["character"],
                            "idea_token": token, "slot": slot, "cost": cost,
                            "political_power": pp0, "can_execute": 0,
                            "error": ("the game's own CAddAdvisorCommand::CanExecute "
                                      "rejects this hire (slot %r): the character is "
                                      "already hired, that slot is full, its script "
                                      "trigger is unmet, or the cost cannot be paid. "
                                      "Pick another advisor." % slot)}
                _cmd = _cw.make_add_advisor(self, _packed, slot)
                # A paused game never drains the queue: post with a brief clock
                # run, then restore the pause state.
                r = _cw.post_drained(self, _cmd)
                r["handle"] = hex(_packed)
            except Exception as _e:
                return {"ok": False, "attempted": True, "advisor": row["character"],
                        "slot": slot, "error": "could not build CAddAdvisorCommand: %s" % _e}
            # Read-back: advisors do NOT appear in active_ideas (they live in a
            # separate character-slot list), so the reliable proof is the
            # CanExecute flip: 1 (hireable) -> 0 (already hired) after Execute.
            can1 = _cw.can_add_advisor(self, _packed, slot)
            try:
                pp1 = int(self.player().summary().get("political_power") or 0)
            except Exception:
                pp1 = pp0
            # 2026-11-19 (measured): `cost` is None for every advisor that has no
            # explicit price in the script, so `bool(cost and pp1 < pp0)` reported
            # pp_spent=False while the hire really charged 148 PP (154 -> 6).
            # Derive the charge from the PP ledger instead of from `cost`.
            _delta = int(pp1) - int(pp0)
            pp_spent_amount = -_delta if _delta < 0 else 0
            pp_spent = bool(pp_spent_amount > 0)
            # 2026-11-21 (P1-3): the 2026-11-20 playtest saw `cost: 100` but only
            # 93 PP gone and called the tool inconsistent.  `cost` is the scripted
            # price; `pp_spent_amount` is the OBSERVED balance drop, and the drain
            # runs the clock for a few game days, so the PP earned meanwhile
            # shrinks the drop.  Say that instead of leaving two numbers to argue.
            pp_delta_note = None
            if cost and pp_spent_amount and abs(int(cost) - int(pp_spent_amount)) >= 1:
                pp_delta_note = (
                    "cost is the scripted price (%d) while pp_spent_amount is the "
                    "observed balance drop (%d): the command drain runs the clock "
                    "for a few game days, so political power earned in the meantime "
                    "reduces the visible drop."
                    % (int(cost), int(pp_spent_amount)))
            applied = bool((can0 is True and can1 is False) or pp_spent)
            err = ""
            if not applied:
                err = ("CAddAdvisorCommand was queued (rv=%s) but the hire did not "
                       "land: CanExecute is still %s and PP went %d -> %d. The game "
                       "may have been held by a popup (drained=%s). Check the "
                       "available/visible trigger; a slot holds three advisors."
                       % (r.get("posted"), can1, pp0, pp1, r.get("drained")))
            return {"ok": applied, "attempted": True, "advisor": row["character"],
                    "idea_token": token, "slot": slot,
                    "cost": cost if cost else (pp_spent_amount or None),
                    "political_power_before": pp0, "political_power_after": pp1,
                    "can_execute_before": can0, "can_execute_after": can1,
                    "pp_spent": pp_spent, "pp_spent_amount": pp_spent_amount,
                    "pp_delta_note": pp_delta_note,
                    "drained": r.get("drained"),
                    "rv": r.get("posted"), "error": err}
        raise NotImplementedError("hire_advisor requires Windows PE 1.19.5.0")
