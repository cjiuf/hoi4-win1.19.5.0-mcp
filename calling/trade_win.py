"""Windows PE 1.19.5.0 资源贸易读写与 CCreateTradeCommand 发令模块。

纯只读账本扫描、卖方推荐与资源指针收集已下沉至 `pe_sub/trade_read.py`，
本模块保留全部偏移常量、`_RES_PTR_CACHE`、`create_trade` 发令流水线与完整向后兼容导出。
"""
from __future__ import annotations

import time as _time

from pe_sub import trade_read as _TR
import offsets_win as _OW
import session_state as _SS

COUNTRY_RESOURCES = _TR.COUNTRY_RESOURCES
TRADE_BOOK = _TR.TRADE_BOOK
TRADE_BOOK_CAP = _TR.TRADE_BOOK_CAP
TRADE_BOOK_SIZE = _TR.TRADE_BOOK_SIZE
SLOT_STRIDE = _TR.SLOT_STRIDE
EX_PARTNER = _TR.EX_PARTNER
EX_RESOURCE = _TR.EX_RESOURCE
EX_AMOUNT = _TR.EX_AMOUNT
EX_SIZE = _TR.EX_SIZE
RES_INDEX = _TR.RES_INDEX
FIXED = _TR.FIXED
RESOURCE_NAMES = _TR.RESOURCE_NAMES
_COMMON_EXPORTERS = _TR.COMMON_EXPORTERS
_RES_ALIASES = _TR.RES_ALIASES

VT_CREATE_TRADE = _OW.TRADE_VT_CREATE
SIZE_CREATE_TRADE = _OW.TRADE_SIZE_CREATE
CANEXEC_CREATE_TRADE = _OW.TRADE_CANEXEC_CREATE

resource_name = _TR.resource_name
_book = _TR.book_of
_entries = _TR.entries_of
tag_id_map = _TR.tag_id_map
country_trades = _TR.country_trades
world_trades = _TR.world_trades
_resources_domestic = _TR.resources_domestic
suggest_exporters = _TR.suggest_exporters

_RES_PTR_CACHE = {}
_SS.register_cache("trade_win._RES_PTR_CACHE", container=_RES_PTR_CACHE)


def resource_pointers(g, force=False):
    """返回 {resource_name: CStrategicResource*}（按 pid 缓存，优先 O(1) 从贸易账本收集）。"""
    return _TR.collect_resource_pointers(g, _RES_PTR_CACHE, force=force)


def _proc_alive(p) -> bool:
    """检测目标进程是否仍在运行，防止进程退出后误把不可读内存当成 amount_after=0.0。"""
    if p is None:
        return False
    base = int(getattr(p, "base", 0) or 0)
    if base <= 0:
        return True
    try:
        hdr = p.read(base, 4)
        return bool(hdr) and len(hdr) >= 2
    except Exception:
        return False


def _current_import_amount_checked(g, exporter_ptr, importer_tag_id, ridx):
    """返回 `(amount, alive)`：进程死亡或不可读时明确返回 `(None, False)`。"""
    p = g.p
    try:
        res = p.u64(exporter_ptr + COUNTRY_RESOURCES)
    except Exception:
        return (None, False) if not _proc_alive(p) else (None, True)
    if not res:
        return (None, False) if not _proc_alive(p) else (0.0, True)
    for slot, partner, amt, _e in _entries(p, exporter_ptr):
        if slot == ridx and partner == importer_tag_id:
            return round(amt, 2), True
    return (None, False) if not _proc_alive(p) else (0.0, True)


def _current_import_amount(g, exporter_ptr, importer_tag_id, ridx):
    amt, alive = _current_import_amount_checked(g, exporter_ptr, importer_tag_id, ridx)
    return 0.0 if (not alive or amt is None) else amt


def _validate_trade_inputs(g, exporter_tag, resource, amount, importer_tag):
    rkey = _RES_ALIASES.get(str(resource or "").strip().lower())
    if not rkey:
        return None, {
            "ok": False,
            "error": "unknown resource %r (expected one of: %s)" % (resource, ", ".join(RESOURCE_NAMES)),
        }
    try:
        amt = int(amount)
    except Exception:
        return None, {"ok": False, "error": "amount must be an integer >= 0 (e.g. 8, 16, or 0 to cancel)"}
    if amt < 0:
        return None, {"ok": False, "error": "amount must be >= 0 (pass 0 to cancel an existing trade)"}

    imp = g._c(importer_tag)
    exp = g._c(str(exporter_tag).upper())
    if imp.tag_id == exp.tag_id:
        return None, {"ok": False, "error": "cannot trade with yourself (%s)" % imp.tag}

    if amt > 0:
        try:
            import combat as _cb
            enemies = {str(x).upper() for x in (_cb.enemy_tags(g, imp.tag) or ())}
        except Exception:
            enemies = set()
        if str(exp.tag).upper() in enemies:
            return None, {
                "ok": False, "blocked_by": "at_war",
                "importer": imp.tag, "exporter": exp.tag,
                "resource": rkey, "amount_requested": amt,
                "suggested_exporters": suggest_exporters(g, rkey, imp.tag, limit=3),
                "error": "cannot import %s from %s: %s is currently at war with %s"
                         % (rkey, exp.tag, imp.tag, exp.tag),
            }
    return (rkey, amt, imp, exp), None


def _exporter_surplus(g, exp_tag: str, rkey: str):
    try:
        eres = _resources_domestic(g, exp_tag)
        if isinstance(eres, dict) and rkey in eres and eres[rkey] is not None:
            return round(float(eres[rkey]), 2)
    except Exception:
        return None
    return None


def _poll_trade_readback(g, exp_ptr, imp_tag_id, ridx, before_amt, amt):
    after_amt, alive = before_amt, True
    deadline = _time.time() + 2.0
    while True:
        cur_amt, alive = _current_import_amount_checked(g, exp_ptr, imp_tag_id, ridx)
        if not alive:
            return None, False
        if cur_amt is not None:
            after_amt = cur_amt
            if abs(after_amt - amt) < 0.01 or abs(after_amt - before_amt) >= 0.01:
                return after_amt, True
        if _time.time() >= deadline:
            return after_amt, True
        _time.sleep(0.08)


def _trade_exited_response(imp_tag, exp_tag, rkey, amt, before_amt, posted=None):
    out = {
        "ok": False, "alive": False, "blocked_by": "process_exited",
        "importer": imp_tag, "exporter": exp_tag, "resource": rkey,
        "amount_requested": amt, "amount_before": before_amt, "amount_after": None,
    }
    if posted is None:
        out["error"] = "hoi4.exe process is not readable before trade command"
    else:
        out.update(
            verified=False, posted=posted, can_execute=True,
            error="hoi4.exe process exited or crashed during CCreateTradeCommand (%s <- %s, %s: %.1f -> %d); amount_after is unavailable (not 0.0)"
                  % (imp_tag, exp_tag, rkey, before_amt, amt),
        )
    return out


def create_trade(g, exporter_tag, resource, amount, importer_tag=None, dry_run=False):
    """通过引擎原生 CCreateTradeCommand 建立/调整/取消资源进口贸易。"""
    import cmdwin
    from engine_abi.pipeline import CommandPipeline

    parsed, err = _validate_trade_inputs(g, exporter_tag, resource, amount, importer_tag)
    if err is not None:
        return err
    rkey, amt, imp, exp = parsed

    ridx = RESOURCE_NAMES.index(rkey) + 1
    rptr = resource_pointers(g).get(rkey)
    if not rptr:
        return {"ok": False, "error": "could not resolve CStrategicResource* for %s" % rkey}

    before_amt, alive0 = _current_import_amount_checked(g, exp.ptr, imp.tag_id, ridx)
    if not alive0 or before_amt is None:
        return _trade_exited_response(imp.tag, exp.tag, rkey, amt, None)

    exporter_surplus = _exporter_surplus(g, exp.tag, rkey)
    if (not dry_run) and abs(before_amt - amt) < 0.01:
        out_idem = {
            "ok": True, "verified": True, "posted": False, "already_at_target": True,
            "can_execute": True, "importer": imp.tag, "exporter": exp.tag,
            "resource": rkey, "amount_requested": amt, "amount_before": before_amt,
            "amount_after": before_amt, "civ_factories_cost_est": (amt + 7) // 8 if amt > 0 else 0,
        }
        if exporter_surplus is not None:
            out_idem["exporter_resource_surplus"] = exporter_surplus
        return out_idem

    def _trade_done():
        cur, ok_alive = _current_import_amount_checked(g, exp.ptr, imp.tag_id, ridx)
        if not ok_alive:
            return True
        return cur is not None and (abs(cur - amt) < 0.01 or abs(cur - before_amt) >= 0.01)

    res = CommandPipeline(g, only_if_live=True, backend=cmdwin).run(
        build_fn=lambda _g: cmdwin.build_by_vt(_g, VT_CREATE_TRADE, SIZE_CREATE_TRADE, [
            (0x28, "<i", int(imp.tag_id)), (0x2C, "<i", int(exp.tag_id)),
            (0x30, "<Q", int(rptr)), (0x38, "<i", amt),
        ]),
        vt_rva=VT_CREATE_TRADE, can_exec_rva=CANEXEC_CREATE_TRADE,
        drain=True, seconds=1.5, done_fn=_trade_done, dry_run=dry_run,
    )
    if dry_run:
        out_dry = {
            "ok": bool(res.can_execute), "dry_run": True, "can_execute": bool(res.can_execute),
            "importer": imp.tag, "exporter": exp.tag, "resource": rkey,
            "amount_requested": amt, "amount_before": before_amt, "resource_ptr": hex(rptr),
        }
        if exporter_surplus is not None:
            out_dry["exporter_resource_surplus"] = exporter_surplus
        return out_dry
    if res.can_execute is False:
        return {
            "ok": False, "blocked_by": "can_execute_refused", "can_execute": False,
            "importer": imp.tag, "exporter": exp.tag, "resource": rkey,
            "amount_requested": amt, "amount_before": before_amt,
            "error": "CCreateTradeCommand::CanExecute refused (%s <- %s, %s=%d)" % (imp.tag, exp.tag, rkey, amt),
        }

    posted = bool(res.posted)
    after_amt, alive = _poll_trade_readback(g, exp.ptr, imp.tag_id, ridx, before_amt, amt) if posted else (before_amt, True)
    if not alive:
        return _trade_exited_response(imp.tag, exp.tag, rkey, amt, before_amt, posted=posted)

    verified = posted and after_amt is not None and (
        abs(after_amt - amt) < 0.01
        or (amt > 0 and after_amt > before_amt)
        or (amt == 0 and after_amt == 0.0)
    )
    out = {
        "ok": bool(verified), "alive": True, "verified": bool(verified),
        "posted": posted, "can_execute": True, "importer": imp.tag,
        "exporter": exp.tag, "resource": rkey, "amount_requested": amt,
        "amount_before": before_amt, "amount_after": after_amt,
        "civ_factories_cost_est": (amt + 7) // 8 if amt > 0 else 0,
    }
    if exporter_surplus is not None:
        out["exporter_resource_surplus"] = exporter_surplus
    if not verified:
        out["error"] = (
            "trade command posted but %s export book to %s for %s stayed %.1f -> %.1f "
            "(target %d; exporter may lack exportable surplus, be embargoed/at war, or game paused)"
            % (exp.tag, imp.tag, rkey, before_amt, after_amt, amt)
        )
    return out
