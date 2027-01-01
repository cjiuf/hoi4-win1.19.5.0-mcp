# -*- coding: utf-8 -*-
"""科研前台守卫、失败归类、单槽启动科研与全槽自动填满 Mixin。"""
from __future__ import annotations

import os
import sys

_ENV_FAILURE_CODES = frozenset({"foreground", "process_gone", "timeout", "injector_error"})
_FG_ERROR_TOKENS = (
    "not in the foreground", "restoredeviceobjects",
    "window_minimized", "window_hidden", "window is minimized", "window not found",
)
_TIMEOUT_ERROR_TOKENS = ("-32001", "timed out", "timeout")
_PROC_ERROR_TOKENS = (
    "getlasterror=299", "readprocessmemory", "writeprocessmemory",
    "openprocess", "no cingameidler",
)
_PROC_STATE_TOKENS = ("died", "not found", "exited")


def _check_pre_slot_already_done(g, tech_name, slot, tag):
    """在发送科研指令前读取已研集合与目标槽原状态，提前拦截已研究完的科技。"""
    try:
        researched_now = set(g.researched(tag))
    except Exception:
        researched_now = set()
    if tech_name in researched_now:
        return researched_now, None, {
            "ok": False, "tech": tech_name, "slot": slot,
            "blocked_by": "already_researched", "failure_class": "content",
            "error": "%s is already researched" % tech_name,
        }
    prev_slot_state = None
    try:
        pre_slots = g.research_slots(tag)
        if 0 <= slot < len(pre_slots):
            prev_slot_state = pre_slots[slot]
    except Exception:
        prev_slot_state = None
    if prev_slot_state and prev_slot_state.get("slot_done") and prev_slot_state.get("researching") == tech_name:
        return researched_now, prev_slot_state, {
            "ok": False, "tech": tech_name, "slot": slot,
            "blocked_by": "already_researched", "failure_class": "content",
            "error": "%s just finished in slot %d (slot_done=True)" % (tech_name, slot),
        }
    return researched_now, prev_slot_state, None


def _check_dlc_tech_guard(g, tech_name, slot, tag, defs_all, info, researched_now):
    """拦截已启用 DLC 禁用的科技，以及未激活 DLC 互斥科技树中的科技。"""
    active_dlcs = g._active_dlcs(tag=tag)
    dis_dlcs = set(info.get("disabled_by_dlcs") or ())
    if (dis_dlcs & active_dlcs) or ("La Resistance" in active_dlcs and tech_name in g._LAR_DISABLED_TECHS):
        hit_dlcs = sorted(dis_dlcs & active_dlcs) or ["La Resistance"]
        return {
            "ok": False, "tech": tech_name, "slot": slot,
            "blocked_by": "disabled_by_dlc", "failure_class": "content",
            "disabled_by_dlcs": hit_dlcs,
            "error": (
                "%s 在已启用的 DLC (%s) 下被引擎禁用（La Resistance 改由情报机构破译密码），不可研发"
                % (tech_name, ", ".join(hit_dlcs))
            ),
        }
    folder = info.get("folder") or ""
    if not folder:
        return None
    inactive = g._inactive_dlc_folders(defs_all, researched=researched_now, tag=tag)
    if folder not in inactive:
        return None
    alt_name = tech_name[4:] if tech_name.startswith(("bba_", "mtg_")) else None
    alt_valid = bool(alt_name and alt_name in defs_all)
    alt_done = bool(alt_valid and alt_name in researched_now)
    alt_note = (
        "；当前激活树等价科技为 %r（%s）" % (alt_name, "已研究完成" if alt_done else "可直接研发")
        if alt_valid else ""
    )
    return {
        "ok": False, "tech": tech_name, "slot": slot, "folder": folder,
        "blocked_by": "inactive_dlc_folder", "failure_class": "content",
        "equivalent_tech": alt_name if alt_valid else None,
        "equivalent_researched": alt_done,
        "error": "%s 属于本局未激活的 DLC 互斥科技树 (%s)%s" % (tech_name, folder, alt_note),
    }


def _check_tech_static_guards(g, tech_name, slot, tag, researched_now):
    """执行静态科技规则拦截（DLC 禁用、未激活互斥树、XOR 互斥块）。"""
    # 2026-11-19: CSetResearchCommand::CanExecute 不校验脚本 XOR 互斥块，仅 UI 校验；
    # 2026-11-26 (B6): 同时拦截未激活的 DLC 互斥科技树。
    try:
        import techdata as _td

        defs_all = _td.load() or {}
        info = defs_all.get(tech_name) or {}
        dlc_err = _check_dlc_tech_guard(g, tech_name, slot, tag, defs_all, info, researched_now)
        if dlc_err is not None:
            return dlc_err
        xor = info.get("xor") or []
        if xor:
            active = {s["researching"] for s in g.research_slots(tag) if s.get("researching")}
            bad = sorted(set(xor) & (researched_now | active))
            if bad:
                return {
                    "ok": False, "tech": tech_name, "slot": slot,
                    "blocked_by": "mutually_exclusive", "failure_class": "content",
                    "conflicts_with": bad,
                    "error": (
                        "%s is mutually exclusive with %s (XOR block in common/technologies). "
                        "The engine would accept it but a player cannot. Nothing was sent."
                        % (tech_name, ", ".join(bad))
                    ),
                }
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._res_start._check_tech_static_guards', _diag_e)
    return None


def _dispatch_set_research_cmd(g, tech_name, tmpl, slot, tag_id):
    """通过 cmdwin 构造并发送 CSetResearchCommand，统一处理异常与 CanExecute 拒绝。"""
    import cmdwin

    try:
        res = cmdwin.set_research(g, tmpl, slot, tag_id)
    except Exception as exc:
        fcls, fbb = g._classify_research_failure(exc=exc)
        return None, {
            "ok": False, "tech": tech_name, "slot": slot,
            "blocked_by": fbb, "failure_class": fcls, "posted": 0, "error": str(exc),
        }
    if res.get("can_execute") is False:
        return None, {
            "ok": False, "tech": tech_name, "slot": slot,
            "blocked_by": "can_execute_refused", "failure_class": "content",
            "can_execute": False, "posted": 0,
            "error": res.get("error") or "CSetResearchCommand::CanExecute refused",
        }
    return res, None


def _finalize_failed_start(g, tech_name, tag, out):
    """科研指令投递后槽位未确认占住时，补齐精确的 failure_class 与 blocked_by 诊断。"""
    try:
        if tech_name in set(g.researched(tag)):
            out["failure_class"] = "content"
            out["blocked_by"] = "already_researched"
            out["error"] = out.get("error") or ("%s is already researched" % tech_name)
            return out
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._res_start._finalize_failed_start', _diag_e)
    fcls, fbb = g._classify_research_failure(res=out)
    out["failure_class"] = fcls
    out["blocked_by"] = fbb if fbb != "rejected" else "not_occupied"
    return out


def _collect_fill_candidates(g, tag, slots, preferred):
    """收集并清洗 fill_all_research_slots 候选科技（含冷启动二次等待与已研/在研去重）。"""
    try:
        avail, avail_err = g.available_research(tag), None
    except Exception as e:
        avail, avail_err = [], "%s: %s" % (type(e).__name__, e)
    if not avail:
        # 2026-11-21 (P2-12): 冷启动首次无候选时显式等待后台扫描落地再重试一次
        try:
            g._load_tech_db(wait_s=10.0)
            avail, avail_err = g.available_research(tag), None
        except Exception as e:
            avail_err = "%s: %s" % (type(e).__name__, e)
    # 2026-11-22 (复测 5 §3.8): 候选池（含 preferred）先剔除已研全集及槽内正在/刚完成科技
    try:
        already_done = set(g.researched(tag))
    except Exception:
        already_done = set()
    in_slots = {s.get("researching") for s in slots if s.get("researching")}
    exclude_techs = already_done | in_slots
    candidates = [
        x for x in (preferred + [y for y in avail if y not in preferred])
        if x not in exclude_techs
    ]
    return candidates, avail_err


def _try_start_candidate(g, slot, tech, tag):
    """对单个空槽尝试启动一项候选科技，并按真实槽位占用核验结果归类。"""
    exc_caught = None
    try:
        res = g.start_research(tech, slot=slot, tag=tag)
    except Exception as e:
        exc_caught = e
        fcls, fbb = g._classify_research_failure(exc=e)
        res = {"ok": False, "blocked_by": fbb, "failure_class": fcls, "error": str(e)}
    ok = bool(res.get("ok"))
    # 2026-11-22 (复测 5 §3.9): 以目标槽真实占用（slot_busy=True 且 slot_done=False）为准绳
    if ok and ("slot_busy" in res or "slot_done" in res):
        if not res.get("slot_busy") or res.get("slot_done"):
            ok = False
            res = dict(res)
            res["ok"] = False
            res.setdefault("blocked_by", "not_occupied")
            res.setdefault("failure_class", "content")
    if ok:
        r_class, r_code = "ok", None
    else:
        r_class, r_code = res.get("failure_class"), res.get("blocked_by")
        if not r_class or not r_code:
            r_class, r_code = g._classify_research_failure(res=res, exc=exc_caught)
    entry = {
        "slot": slot, "tech": tech, "ok": ok,
        "reason_class": r_class, "blocked_by": r_code, "error": res.get("error"),
    }
    return ok, entry, res


def _fill_slots_loop(g, empty, candidates, tag, max_attempts):
    """逐槽尝试候选列表；内容拒签顺延，环境错误立即中止绝不降级。"""
    attempts, attempted = [], set()
    aborted_reason, aborted_error = None, None
    for slot in list(empty):
        for tech in candidates:
            if tech in attempted:
                continue
            attempted.add(tech)
            ok, entry, res = _try_start_candidate(g, slot, tech, tag)
            attempts.append(entry)
            if ok:
                break
            # 2026-11-22 (P3): 环境错误（前台焦点丢失/进程消失/超时/注入失败）立即中止
            if entry["reason_class"] == "environment":
                aborted_reason = entry["blocked_by"]
                aborted_error = res.get("error") or ("aborted due to %s" % aborted_reason)
                break
            if len(attempts) >= max_attempts:
                break
        if aborted_reason is not None or len(attempts) >= max_attempts:
            break
    return attempts, aborted_reason, aborted_error


class ResearchStartMixin:
    """科研前台守卫、失败归类、单槽启动科研与全槽自动填满 Mixin。"""

    def _check_foreground_guard(self):
        """纯只读检查游戏窗口是否最小化（绝不调用 SetForegroundWindow 抢焦点）。

        默认不再因失焦后台窗口拦截（兼容 DLL 零挂起通道与现代多线程协作）；
        如需旧版前台焦点硬锁，可显式设置 HOI4_REQUIRE_FOREGROUND_FOCUS=1。
        """
        if sys.platform != "win32":
            return None
        proc = getattr(self, "p", None)
        pid = getattr(proc, "pid", None)
        if not pid or not isinstance(pid, int):
            return None
        try:
            import windowstate as _ws

            ws = _ws.state(pid)
        except Exception:
            return None
        # 纯离线 mock 测试对象无真实句柄且找不到该 pid 的窗口，不误拦截
        if ws.get("hwnd") is None:
            if getattr(proc, "h", None):
                return ("foreground", "game window not found for pid %d." % pid, ws)
            return None
        if ws.get("minimized"):
            return (
                "foreground",
                "game window is minimized (pid %d): simulation clock is frozen while minimized. "
                "Restore 'Hearts of Iron IV' and retry." % pid,
                ws,
            )
        require_focus = os.environ.get("HOI4_REQUIRE_FOREGROUND_FOCUS", "0").strip().lower() in (
            "1", "true", "yes", "on"
        )
        if require_focus and ws.get("focused") is False:
            return (
                "foreground",
                "game window is not in the foreground (pid %d) while HOI4_REQUIRE_FOREGROUND_FOCUS=1." % pid,
                ws,
            )
        return None

    @staticmethod
    def _classify_research_failure(res=None, exc=None):
        """区分科研失败类型：('environment', blocked_by) 必须中止，('content', blocked_by) 才可换候选。"""
        if isinstance(res, dict) and res.get("blocked_by"):
            bb = res.get("blocked_by")
            return ("environment", bb) if bb in _ENV_FAILURE_CODES else ("content", str(bb))
        msg = (
            "%s: %s" % (type(exc).__name__, exc)
            if exc is not None
            else (str(res.get("error")) if isinstance(res, dict) and res.get("error") else "")
        )
        low = msg.lower()
        if any(tok in low for tok in _FG_ERROR_TOKENS):
            return ("environment", "foreground")
        if isinstance(exc, TimeoutError) or any(tok in low for tok in _TIMEOUT_ERROR_TOKENS):
            return ("environment", "timeout")
        if (
            isinstance(exc, OSError)
            or any(tok in low for tok in _PROC_ERROR_TOKENS)
            or ("process" in low and any(tok in low for tok in _PROC_STATE_TOKENS))
        ):
            return ("environment", "process_gone")
        if exc is not None and type(exc).__name__ == "CallError":
            return ("environment", "injector_error")
        if "mutually exclusive" in low or "xor" in low:
            return ("content", "mutually_exclusive")
        if "canexecute refused" in low or "can_execute" in low:
            return ("content", "can_execute_refused")
        if "no free research slot" in low:
            return ("content", "no_free_slot")
        if isinstance(exc, KeyError) or "no such technology" in low:
            return ("content", "unknown_tech")
        if isinstance(res, dict) and res.get("can_execute") is False:
            return ("content", "can_execute_refused")
        return ("content", "rejected")

    def start_research(self, tech_name, slot=None, tag=None):
        """在指定（或首个空闲）科研槽位启动一项科技研究，并进行二次回读确认。"""
        self._load_tech_db(wait_s=60)
        c = self._c(tag)
        tmpl = (self._tech_by_name or {}).get(tech_name)
        if not tmpl:
            if getattr(self, "_tech_scan_pending", False):
                raise RuntimeError(
                    "technology table still loading: the CTechnologyTemplate "
                    "RTTI scan takes 20-40 s. Retry in about a minute."
                )
            raise KeyError("no such technology: %s" % tech_name)
        if slot is None:
            slots = self.research_slots(tag)
            # slot_busy 是权威占用标志；冷启动时 researching 可能为 None
            free = [s["slot"] for s in slots if not s.get("slot_busy") or s.get("slot_done")]
            if not free:
                return {"ok": False, "blocked_by": "no_free_slot",
                        "failure_class": "content", "error": "no free research slot"}
            slot = free[0]
        researched_now, prev_slot_state, pre_err = _check_pre_slot_already_done(self, tech_name, slot, tag)
        if pre_err is not None:
            return pre_err
        guard_err = _check_tech_static_guards(self, tech_name, slot, tag, researched_now)
        if guard_err is not None:
            return guard_err
        if sys.platform != "win32":
            raise NotImplementedError("start_research requires Windows PE 1.19.5.0")

        res, cmd_err = _dispatch_set_research_cmd(self, tech_name, tmpl, slot, c.tag_id)
        if cmd_err is not None:
            return cmd_err
        self._settle()

        def _slot_matches(got):
            if not got or not got.get("slot_busy") or got.get("slot_done"):
                return False
            if not (got.get("researching") in (None, tech_name)):
                return False
            prev_ptr = prev_slot_state.get("tech_ptr") if (prev_slot_state and prev_slot_state.get("slot_done")) else None
            return not (prev_ptr and got.get("tech_ptr") == prev_ptr)

        got = self.research_slots(tag)[slot]
        ok = _slot_matches(got)
        if ok:
            self._settle(0.15)
            got = self.research_slots(tag)[slot]
            ok = _slot_matches(got)
        out = {
            "ok": ok, "slot": slot, "researching": got.get("researching"),
            "slot_busy": got.get("slot_busy"), "slot_done": got.get("slot_done"),
            "can_execute": res.get("can_execute"), "posted": res.get("posted"),
            "drained": res.get("drained"), "error": res.get("error"),
        }
        return out if ok else _finalize_failed_start(self, tech_name, tag, out)

    def fill_all_research_slots(self, preferred_techs=None, tag=None, max_attempts=30):
        """填满所有空闲科研槽：优先尝试 preferred_techs，再按可研评分顺延，遇环境错误立即中止。"""
        slots = self.research_slots(tag)
        try:
            self._load_tech_db(wait_s=5.0)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._res_start.fill_all_research_slots', _diag_e)
        # 2026-11-18/19: 占用状态严格以 slot_busy 为准，并纳入刚完成未清槽的 slot_done
        empty = [s["slot"] for s in slots if not s.get("slot_busy")]
        if any(s.get("slot_busy") and s.get("slot_done") for s in slots):
            empty = [s["slot"] for s in slots if not s.get("slot_busy") or s.get("slot_done")]
        empty_before = list(empty)
        preferred = [str(x) for x in (preferred_techs or []) if x]
        if not empty:
            return {"ok": True, "empty_before": [], "empty_after": [],
                    "filled": 0, "slots": slots, "attempts": []}
        # 2026-11-22 (P3 前台守卫): 入口纯只读检查前台，游戏不在前台时零尝试直接拒绝
        fg_guard = self._check_foreground_guard()
        if fg_guard is not None:
            fg_code, fg_err, fg_ws = fg_guard
            return {
                "ok": False, "aborted": True, "blocked_by": fg_code,
                "failure_class": "environment", "error": fg_err, "window": fg_ws,
                "empty_before": empty_before, "empty_after": empty_before,
                "filled": 0, "slots": slots, "attempts": [],
            }
        candidates, avail_err = _collect_fill_candidates(self, tag, slots, preferred)
        if not candidates:
            return {
                "ok": False, "empty_before": empty_before, "empty_after": empty_before,
                "filled": 0, "slots": slots, "attempts": [],
                "available_error": avail_err, "error": avail_err or "no candidate technology to try",
            }
        attempts, aborted_reason, aborted_error = _fill_slots_loop(
            self, empty, candidates, tag, max_attempts
        )
        try:
            after = self.research_slots(tag)
            empty_after = [s["slot"] for s in after if not s.get("slot_busy") or s.get("slot_done")]
        except Exception:
            after, empty_after = slots, list(empty_before)
        out = {
            "ok": (not empty_after) and (aborted_reason is None),
            "empty_before": empty_before, "empty_after": empty_after,
            "filled": max(0, len(empty_before) - len(empty_after)),
            "tech_db_warm": self._tech_by_name is not None,
            "slots": after, "attempts": attempts,
        }
        if aborted_reason is not None:
            out.update(aborted=True, blocked_by=aborted_reason,
                       failure_class="environment", error=aborted_error)
        if avail_err:
            out["available_error"] = avail_err
        return out
