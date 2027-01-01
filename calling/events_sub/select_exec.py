# -*- coding: utf-8 -*-
"""事件选项推荐仲裁、安全闸拦截与 `CSelectEventOptionCommand` 管线投递执行。"""
from __future__ import annotations

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
ew_hook = _mk_facade_hook(("events_win", "calling.events_win"))
from .db import info
from .reader import pending
from .select_cmd import (
    can_execute,
    make_select_option,
    option_name_for,
    scope_copy_in,
    scope_copy_out,
)
from .trigger_eval import applicable_options


def _find_pending_row(rows, event_id, slot):
    """按 `event_id` / `slot` 或默认首项从待决队列中定位目标事件记录。"""
    if event_id:
        for r in rows:
            if r.get("event_id") == event_id:
                return r
        return None
    if slot is not None:
        for r in rows:
            if r.get("slot") == slot:
                return r
        return None
    return rows[0]


def _fetch_applicable_options(event_id, tag, lang, g):
    """调用 `applicable_options` 并兼容仅接受 3 参数的旧单测桩。"""
    app_fn = ew_hook("applicable_options", applicable_options)
    try:
        return app_fn(event_id, tag, lang=lang, g=g)
    except TypeError:
        return app_fn(event_id, tag, lang=lang)


def _pick_recommendation(opts, tag_hit, cond_true, any_true, has_unknown, unknown_tag_hits):
    """依据各选项触发器求值结果计算推荐序号、拦截标记与推荐依据。"""
    if tag_hit is not None:
        return tag_hit, False, None, "applicable_positive_tag"
    if cond_true:
        return cond_true[0], False, None, "applicable_conditional"
    if any_true and not has_unknown:
        return any_true[0], False, None, "applicable_unconditional"
    if any_true and has_unknown:
        reason = (
            "other options have unevaluated triggers (applicable=null) while only "
            "unconditional fallback option(s) %s evaluated true -- refusing to blindly "
            "recommend the fallback; inspect option effects and pass explicit index"
            % any_true
        )
        return None, True, reason, None
    if len(unknown_tag_hits) == 1 and any(o.get("applicable") is False for o in opts):
        return unknown_tag_hits[0], False, None, "unique_positive_tag_partial_trigger"
    return None, False, None, None


def _compute_auto_resolve_option(opts):
    """计算引擎 13 天超时后自动结算的本国首个适用选项号（前置项未决则返回 None）。"""
    for o in opts:
        if o.get("applicable") is None:
            return None
        if o.get("applicable") is True:
            return o["index"]
    return None


def _analyze_options(opts):
    """汇总事件选项的推荐仲裁、超时自动选项、作用域未决标记与公开选项列表。"""
    tag_hit = None
    unknown_tag_hits = []
    cond_true = []
    any_true = []
    has_unknown = False
    for o in opts:
        app = o.get("applicable")
        if app is None:
            has_unknown = True
            if o.get("_positive_tag"):
                unknown_tag_hits.append(o["index"])
        elif app is True:
            any_true.append(o["index"])
            if str(o.get("trigger") or "").strip():
                cond_true.append(o["index"])
            if tag_hit is None and o.get("_positive_tag"):
                tag_hit = o["index"]
    rec, blocked, reason, basis = _pick_recommendation(
        opts, tag_hit, cond_true, any_true, has_unknown, unknown_tag_hits,
    )
    opts_public = [{k: v for k, v in o.items() if not str(k).startswith("_")} for o in opts]
    unresolved = bool(opts) and all(o["applicable"] is None for o in opts)
    auto_opt = _compute_auto_resolve_option(opts)
    return {
        "rec": rec,
        "blocked": blocked,
        "reason": reason,
        "basis": basis,
        "auto_opt": auto_opt,
        "unresolved": unresolved,
        "opts_public": opts_public,
    }


def _build_select_result(row, tag, analysis, idx, explicit_index, write):
    """构造 `select_option` 的基础返回结构。"""
    auto_opt = analysis["auto_opt"]
    rec = analysis["rec"]
    out = {
        "ok": True,
        "event_id": row.get("event_id"),
        "slot": row.get("slot"),
        "tag": tag,
        "options": analysis["opts_public"],
        "recommended": rec,
        "recommendation_blocked": analysis["blocked"],
        "auto_resolve_option": auto_opt,
        "chosen": (idx if (explicit_index or rec is not None) else None),
        "unresolved_scope": analysis["unresolved"],
        "write_disabled": not write,
        "note": (
            "answered through CSelectEventOptionCommand"
            if write
            else (
                "read-only; pass write=True to actually answer it. "
                "Unanswered events auto-pick the first applicable option (%s) after 13 days."
                % (auto_opt if auto_opt is not None else "unknown")
            )
        ),
    }
    if analysis["reason"]:
        out["recommendation_reason"] = analysis["reason"]
    if analysis["basis"]:
        out["recommendation_basis"] = analysis["basis"]
    if analysis["unresolved"]:
        out["warning"] = (
            "every option's trigger came back None -- the event's ROOT scope cannot "
            "be resolved for %s. Writing this used to kill hoi4.exe (2/2 on "
            "2026-11-19); leave it to the 13-day timeout." % tag
        )
    return out


def _copy_event_scope(g, cmd, sc, out):
    """投递前复制待决记录的 `CEventScope` 到命令内联作用域，返回原字节供事后还原。"""
    if not sc:
        out["scope_copied"] = False
        return None
    src = int(sc, 16)
    try:
        if src and g.p.u64(src) == g.p.base + C.SCOPE_VT:
            copy_in_fn = ew_hook("scope_copy_in", scope_copy_in)
            orig = scope_copy_in(g, cmd, src) if copy_in_fn is scope_copy_in else copy_in_fn(g, cmd, src)
            out["scope_copied"] = True
            return orig
        out["scope_copied"] = False
        out["scope_warning"] = (
            "pending record's +0x10 is not a CEventScope; "
            "effects that need a scope will not run"
        )
        return None
    except Exception as e:
        out["scope_copied"] = False
        out["scope_error"] = repr(e)
        return None


def _execute_select_write(g, row, cmd, out, unresolved):
    """执行 `write=True` 路径的安全闸校验、作用域复制投递与按 event_id 核验。"""
    if unresolved:
        out["ok"] = False
        out["write_disabled"] = True
        out["blocked_by"] = "unresolved_scope"
        out["error"] = (
            "refusing: no option of %s has an evaluable trigger "
            "(applicable is None for all of them).  The copied "
            "CEventScope is unevaluable and posting it killed "
            "hoi4.exe twice on 2026-11-19." % row.get("event_id")
        )
        return out
    if not out["can_execute"]:
        out["ok"] = False
        out["error"] = "CanExecute refused; nothing was sent"
        return out

    import cmdwin as _cw
    from engine_abi.pipeline import CommandPipeline
    pend_fn = ew_hook("pending", pending)
    copy_out_fn = ew_hook("scope_copy_out", scope_copy_out)
    before = len(pend_fn(g))
    sc = row.get("scope")

    def _pre_scope(_g, _cmd):
        return _copy_event_scope(_g, _cmd, sc, out)

    def _post_scope(_g, _cmd, orig_scope):
        if orig_scope is not None:
            copy_out_fn(_g, _cmd, orig_scope)

    pipe = CommandPipeline(g, only_if_live=True, backend=_cw)
    pres = pipe.run(
        build_fn=lambda _g: cmd,
        vt_rva=C.SEL_VT,
        pre_post_hook=_pre_scope,
        post_cleanup_hook=_post_scope,
        drain=True,
        seconds=2.5,
    )
    out["posted"] = pres.extra.get("post_result", {"posted": pres.posted, "drained": pres.drained})
    after_rows = pend_fn(g)
    out["pending_before"] = before
    out["pending_after"] = len(after_rows)
    out["pending_source"] = "CGameState pending-event array (events_win.pending)"
    # 不可单凭 `after < before` 判断是否消除：若有后续事件紧接着入队，总数可能不变，
    # 旧逻辑曾因此误报 "did not go away"；改为按当前 event_id 精确核验是否仍在队列中。
    eid = row.get("event_id")
    still = [r for r in after_rows if r.get("event_id") == eid]
    out["event_still_pending"] = bool(still)
    out["ok"] = not still
    if not out["ok"]:
        out["error"] = "the command was accepted but this event is still in the pending list"
    return out


def _resolve_select_tag(g, row, tag):
    """解析事件选项评估的目标国家 tag（优先显式参数，其次事件归属国与当前玩家国）。"""
    if tag:
        return str(tag).upper()
    owner_tag = row.get("owner_tag")
    if owner_tag:
        return str(owner_tag).upper()
    if g is not None and hasattr(g, "player_tag"):
        try:
            pt = g.player_tag()
            if pt:
                return str(pt).upper()
        except Exception as _e:
            import diag as _diag
            _diag.warn("events.select_option.player_tag", _e)
    return "GER"


def select_option(g, index=None, event_id=None, slot=None, lang="zh", tag=None, write=False):
    """评估待决事件各选项适用性；默认 `write=False` 仅预览并校验，传入 `write=True` 时安全投递。"""
    rows = ew_hook("pending", pending)(g)
    if not rows:
        return {"ok": False, "error": "no pending event", "write_disabled": True}
    row = _find_pending_row(rows, event_id, slot)
    if row is None:
        return {
            "ok": False,
            "error": "pending event not found",
            "write_disabled": True,
            "pending": [(r.get("slot"), r.get("event_id")) for r in rows],
        }

    tag = _resolve_select_tag(g, row, tag)
    opts = _fetch_applicable_options(row.get("event_id") or "", tag, lang, g)
    analysis = _analyze_options(opts)
    explicit_index = index is not None
    idx = int(index if explicit_index else (analysis["rec"] if analysis["rec"] is not None else 1))
    out = _build_select_result(row, tag, analysis, idx, explicit_index, write)

    if write and not explicit_index and analysis["blocked"]:
        out["ok"] = False
        out["write_disabled"] = True
        out["blocked_by"] = "recommendation_blocked"
        out["error"] = analysis["reason"]
        return out
    try:
        info_fn = ew_hook("info", info)
        name_fn = ew_hook("option_name_for", option_name_for)
        make_fn = ew_hook("make_select_option", make_select_option)
        can_fn = ew_hook("can_execute", can_execute)
        name = name_fn(row.get("event_id"), info_fn(row.get("event_id"), lang=lang), idx)
        cmd = make_fn(g, row["slot"], int(row["event_ptr"], 16), idx, name)
        out["cmd"] = hex(cmd)
        out["can_execute"] = can_fn(g, cmd)
        if write:
            _execute_select_write(g, row, cmd, out, analysis["unresolved"])
    except Exception as e:
        out["ok"] = False
        out["build_error"] = repr(e)
    return out
