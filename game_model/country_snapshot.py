# -*- coding: utf-8 -*-
"""L1 多国泛化只读快照采集与运行态一致性重试（不绑定 player_tag，零 calling/ 依赖）。"""
from __future__ import annotations

import struct
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

from game_model._abi_offsets import load_scalars, resolve_country

T = TypeVar("T")
_READ_ERRORS = (OSError, ValueError, TypeError, OverflowError, struct.error, KeyError, IndexError)


def read_consistent(
    reader: Callable[[], T],
    *,
    retries: int = 3,
    retry_delay_s: float = 0.005,
    signature_fn: Optional[Callable[[T], Any]] = None,
) -> T:
    """运行态外部只读一致性包装器：遇并发容器扩容异常或前后校验漂移自动重试。"""
    attempts = max(1, int(retries))
    last_err: Optional[Exception] = None
    for attempt in range(attempts):
        try:
            first = reader()
            if signature_fn is None:
                return first
            sig1 = signature_fn(first)
            second = reader()
            if signature_fn(second) == sig1:
                return second
            last_err = RuntimeError("snapshot_signature_drift")
        except _READ_ERRORS as exc:
            last_err = exc
        if attempt + 1 < attempts and retry_delay_s > 0:
            time.sleep(retry_delay_s)
    if last_err is not None:
        raise last_err
    return reader()


def _safe_call(fn: Any, *args: Any, default: Any = None, **kwargs: Any) -> Any:
    if not callable(fn):
        return default
    try:
        return fn(*args, **kwargs)
    except _READ_ERRORS:
        return default


def _read_player_tag_optional(game: Any) -> str:
    """安全读取当前人类玩家国；在 observe 旁观者模式下返回空串（无人类玩家国）。"""
    pt_fn = getattr(game, "player_tag", None)
    if not callable(pt_fn):
        return ""
    try:
        return str(pt_fn() or "").strip().upper()
    except (RuntimeError, ValueError, KeyError, OSError):
        return ""


def _read_country_date(game: Any) -> Tuple[Optional[int], str]:
    raw = _safe_call(getattr(game, "date_raw", None), default=None)
    date_obj = _safe_call(getattr(game, "date", None), default=None)
    text = ""
    if isinstance(date_obj, dict):
        text = str(date_obj.get("text") or "")
        if raw is None and date_obj.get("raw") is not None:
            raw = int(date_obj["raw"])
    elif isinstance(date_obj, str):
        text = date_obj
    return (int(raw) if raw is not None else None), text


def _read_incoming_diplo_direct(game: Any, country_ptr: int, tag: str) -> List[Dict[str, Any]]:
    """优先调用 `game.incoming_diplomatic_actions(tag)`，否则按 ABI 偏移纯只读直读队列。"""
    fn = getattr(game, "incoming_diplomatic_actions", None)
    if callable(fn):
        res = _safe_call(fn, tag, default=None)
        if isinstance(res, dict) and isinstance(res.get("actions"), list):
            return list(res["actions"])
        if isinstance(res, list):
            return list(res)

    proc = getattr(game, "p", None)
    if proc is None or not country_ptr:
        return []
    sc = load_scalars(game)
    q_off = sc.get("CO_INCOMING_DIPLO_QUEUE")
    if not q_off:
        return []
    try:
        q_ptr = struct.unpack("<Q", proc.read(int(country_ptr) + int(q_off), 8))[0]
        if not q_ptr:
            return []
        data_off = int(sc.get("DIPLO_INCOMING_Q_DATA", 0x08))
        cap_off = int(sc.get("DIPLO_INCOMING_Q_CAP", 0x10))
        arr_data = struct.unpack("<Q", proc.read(q_ptr + data_off, 8))[0]
        _, cnt = struct.unpack("<ii", proc.read(q_ptr + cap_off, 8))
        if not arr_data or cnt <= 0 or cnt > 256:
            return []
        h_off = int(sc.get("DIPLO_INCOMING_ITEM_HANDLE", 0x08))
        a_off = int(sc.get("DIPLO_INCOMING_ITEM_ACTION", 0x18))
        s_off = int(sc.get("DIPLO_ACTION_SENDER", 0x18))
        r_off = int(sc.get("DIPLO_ACTION_RECIPIENT", 0x1C))
        ptrs = struct.unpack(f"<{cnt}Q", proc.read(arr_data, 8 * cnt))
        items: List[Dict[str, Any]] = []
        for item_ptr in ptrs:
            if not item_ptr:
                continue
            handle = struct.unpack("<Q", proc.read(item_ptr + h_off, 8))[0]
            act_ptr = struct.unpack("<Q", proc.read(item_ptr + a_off, 8))[0]
            sender_id = struct.unpack("<i", proc.read(act_ptr + s_off, 4))[0] if act_ptr else 0
            recip_id = struct.unpack("<i", proc.read(act_ptr + r_off, 4))[0] if act_ptr else 0
            items.append({
                "handle": hex(handle),
                "handle_int": handle,
                "sender_id": sender_id,
                "recipient_id": recip_id,
            })
        return items
    except _READ_ERRORS:
        return []


def _read_pending_events_for_tag(game: Any, tag: str, tag_id: int) -> List[Dict[str, Any]]:
    """读取属于指定国家的待决事件列表（兼容自定义 `pending_events(only_player=False)` 钩子）。"""
    fn = getattr(game, "pending_events", None)
    if not callable(fn):
        return []
    rows = _safe_call(fn, only_player=False, default=[])
    if not isinstance(rows, list):
        return []
    matched: List[Dict[str, Any]] = []
    for ev in rows:
        if not isinstance(ev, dict):
            continue
        ev_tag = str(ev.get("owner_tag") or "").upper()
        ev_tid = ev.get("owner_tag_id")
        if ev_tag == tag or (ev_tid is not None and int(ev_tid) == int(tag_id)):
            matched.append(ev)
    return matched


def _summarize_economy(game: Any, co: Any, tag: str, include_queues: bool) -> Dict[str, Any]:
    ov = _safe_call(getattr(co, "summary", None), default=None)
    if not isinstance(ov, dict):
        ov = _safe_call(getattr(game, "country_summary", None), tag, default=None)
    if not isinstance(ov, dict):
        raw_ov = _safe_call(getattr(game, "overview", None), tag, default={}) or {}
        if isinstance(raw_ov, dict) and isinstance(raw_ov.get("country"), dict):
            ov = raw_ov["country"]
        else:
            ov = raw_ov if isinstance(raw_ov, dict) else {}
    bq = _safe_call(getattr(game, "construction_queue", None), tag, default=[]) if include_queues else []
    prod = _safe_call(getattr(game, "production_lines", None), tag, default=[]) if include_queues else []
    alloc = _safe_call(getattr(game, "factory_allocation", None), tag, default={}) or {}
    slots = _safe_call(getattr(game, "research_slots", None), tag, default=[]) or []
    empty_res = sum(1 for s in slots if isinstance(s, dict) and not s.get("slot_busy"))
    return {
        "political_power": ov.get("political_power", ov.get("pp")),
        "stability": ov.get("stability"),
        "war_support": ov.get("war_support"),
        "manpower": ov.get("manpower"),
        "fuel": ov.get("fuel"),
        "civilian_factories": ov.get("civilian_factories", ov.get("cic")),
        "military_factories": ov.get("military_factories", ov.get("mic")),
        "dockyards": ov.get("dockyards", ov.get("naval_dockyards", ov.get("nav"))),
        "military_idle": alloc.get("military_idle") if isinstance(alloc, dict) else None,
        "naval_idle": alloc.get("naval_idle") if isinstance(alloc, dict) else None,
        "empty_research_slots": empty_res if slots else None,
        "construction_queue_len": len(bq) if isinstance(bq, list) else 0,
        "construction_queue_head": list(bq[:8]) if isinstance(bq, list) else [],
        "production_lines_len": len(prod) if isinstance(prod, list) else 0,
    }


def _extract_divisions_count(raw_divs: Any) -> int:
    if isinstance(raw_divs, list):
        return len(raw_divs)
    if isinstance(raw_divs, dict):
        for key in ("total", "count", "total_divisions"):
            if raw_divs.get(key) is not None:
                return int(raw_divs[key])
        inner = raw_divs.get("divisions")
        if isinstance(inner, list):
            return len(inner)
    return 0


def _extract_war_enemies(raw_wars: Any) -> Tuple[bool, List[str]]:
    enemies: List[str] = []
    at_war_flag: Optional[bool] = None
    items: Any = raw_wars
    if isinstance(raw_wars, dict):
        if "at_war" in raw_wars:
            at_war_flag = bool(raw_wars.get("at_war"))
        items = raw_wars.get("enemies") or raw_wars.get("wars") or []
    if isinstance(items, (list, tuple, set)):
        for w in items:
            if isinstance(w, str):
                enemies.append(w.upper())
            elif isinstance(w, dict):
                et = w.get("enemy") or w.get("target") or w.get("tag")
                if et:
                    enemies.append(str(et).upper())
    dedup = sorted(set(enemies))
    return (bool(at_war_flag) if at_war_flag is not None else bool(dedup)), dedup


def _summarize_military(game: Any, tag: str) -> Dict[str, Any]:
    states = _safe_call(getattr(game, "states", None), tag, default=[]) or []
    raw_divs = _safe_call(getattr(game, "divisions", None), tag, default=[])
    raw_wars = _safe_call(getattr(game, "wars", None), tag, default=[])
    at_war, enemies = _extract_war_enemies(raw_wars)
    return {
        "states_count": len(states) if isinstance(states, list) else 0,
        "divisions_count": _extract_divisions_count(raw_divs),
        "enemies": enemies,
        "at_war": at_war,
    }


def collect_country_snapshot(
    game: Any,
    tag: str,
    *,
    include_queues: bool = True,
    include_diplomacy: bool = True,
    realtime_safe: bool = False,
) -> Dict[str, Any]:
    """纯只读采集任意指定国家的结构化快照（支持锁步暂停态与实时运行态一致性重试）。"""
    def _do_collect() -> Dict[str, Any]:
        co, norm_tag = resolve_country(game, tag)
        date_raw, date_text = _read_country_date(game)
        player_tag = _read_player_tag_optional(game)
        country_ptr = int(getattr(co, "ptr", 0) or 0)
        tag_id = int(getattr(co, "tag_id", 0) or 0)

        focus = _safe_call(getattr(game, "current_focus", None), norm_tag, default=None)
        econ = _summarize_economy(game, co, norm_tag, include_queues)
        mil = _summarize_military(game, norm_tag)
        incoming = _read_incoming_diplo_direct(game, country_ptr, norm_tag) if include_diplomacy else []
        events = _read_pending_events_for_tag(game, norm_tag, tag_id) if include_diplomacy else []

        return {
            "tag": norm_tag,
            "tag_id": tag_id,
            "country_ptr": country_ptr,
            "is_player": (norm_tag == player_tag and bool(player_tag)),
            "date_raw": date_raw,
            "date": date_text,
            "current_focus": focus,
            "economy": econ,
            "military": mil,
            "incoming_diplomacy": incoming,
            "pending_events": events,
        }

    if not realtime_safe:
        return _do_collect()
    # 5 速不暂停下游戏每 ~25ms 即推进 1 小时，date_raw 单调增长属正常现象；
    # 一致性签名应锁定结构不变量，同时仍由 read_consistent 捕获并发容器扩容导致的读异常。
    return read_consistent(
        _do_collect,
        retries=3,
        signature_fn=lambda s: (
            s["tag_id"],
            s["military"]["states_count"],
            s["economy"]["construction_queue_len"],
        ),
    )


def collect_multi_country_snapshot(
    game: Any,
    tags: Sequence[str],
    *,
    include_queues: bool = True,
    include_diplomacy: bool = True,
    realtime_safe: bool = False,
) -> Dict[str, Any]:
    """批量采集多国统一时刻快照（供 L3 锁步/实时双时钟驱动复用）。"""
    date_raw, date_text = _read_country_date(game)
    countries: Dict[str, Dict[str, Any]] = {}
    for raw_tag in tags:
        norm = str(raw_tag).strip().upper()
        if not norm or norm in countries:
            continue
        countries[norm] = collect_country_snapshot(
            game,
            norm,
            include_queues=include_queues,
            include_diplomacy=include_diplomacy,
            realtime_safe=realtime_safe,
        )
    return {
        "date_raw": date_raw,
        "date": date_text,
        "tags": list(countries.keys()),
        "countries": countries,
    }
