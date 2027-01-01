# -*- coding: utf-8 -*-
"""事件静态脚本数据库（evdb_win.pkl）加载、构建与本地化查询（info / search / news）。"""
from __future__ import annotations

import os
import subprocess
import sys

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
ew_hook = _mk_facade_hook(("events_win", "calling.events_win"))
from .loc import (
    _extract_event_text_key,
    _lang,
    _lookup_event_loc_fallback,
    ger_inner_circle_slots,
)
from .loc_resolve import resolve_loc_text

_DB = None


def _get_cached_db():
    """读取缓存的事件库，并与双名门面 `events_win` / `calling.events_win` 保持同步。"""
    for mod_key in ("events_win", "calling.events_win"):
        mod = sys.modules.get(mod_key)
        if mod is not None and hasattr(mod, "_DB"):
            val = mod._DB
            if val is not _DB:
                return val
    return _DB


def _set_cached_db(val):
    """同步更新子模块与双名门面的 `_DB` 缓存引用，避免双导入状态分裂。"""
    global _DB
    _DB = val
    for mod_key in ("events_win", "calling.events_win"):
        mod = sys.modules.get(mod_key)
        if mod is not None and hasattr(mod, "_DB"):
            mod._DB = val


def db_path():
    """返回 Windows 事件静态库 `evdb_win.pkl` 的绝对路径。"""
    return os.path.join(C.ROOT, "research", "windows", "evdb_win.pkl")


def build_db(quiet=True):
    """从已安装游戏脚本重新生成事件数据库 pickle。"""
    script = os.path.join(C.ROOT, "research", "windows", "wevdb.py")
    r = subprocess.run(
        [sys.executable, script, "build"],
        cwd=os.path.dirname(script),
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        raise RuntimeError("wevdb build failed: %s" % (r.stderr or r.stdout)[-400:])
    return r.stdout.strip()


def load_db(auto_build=True):
    """加载事件静态数据库，必要时自动构建。"""
    cached = _get_cached_db()
    if cached is not None:
        return cached
    import safe_cache
    path = db_path()
    if not safe_cache.exists(path):
        if not auto_build:
            raise RuntimeError("event db missing: run `python research/windows/wevdb.py build`")
        build_db()
    db = safe_cache.load(path)
    _set_cached_db(db)
    return db


def _localized_event_field(e, field, lg, g=None, root_tag=None, event_id=None,
                           from_tag=None, from_from_tag=None):
    """解析事件的 title 或 desc 字段，含条件键兜底翻译与动态本地化展开。"""
    lookup = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)
    val = e.get(field + "_" + lg) or ""
    if not val:
        # 先尝试条件块 key 的目标语言实时翻译，再回退英文，最后兜底脚本 key 避免空串
        key = _extract_event_text_key(e.get(field))
        if key:
            val = lookup(key, lg)
        if not val:
            val = e.get(field + "_en") or ""
        if not val and key:
            val = lookup(key, "en") or key
    if val and ("$" in val or "[" in val):
        val = resolve_loc_text(val, lang=lg, g=g, root_tag=root_tag, event_id=event_id,
                               from_tag=from_tag, from_from_tag=from_from_tag)
    return val


def _format_option_row(idx, o, lg, g, tag, event_id, from_tag=None, from_from_tag=None):
    """格式化单条事件选项（含兜底翻译与动态占位符展开）。"""
    lookup = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)
    oname = o.get("name_" + lg) or ""
    if not oname and o.get("name"):
        oname = lookup(o["name"], lg) or o.get("name_en") or ""
    if oname and ("$" in oname or "[" in oname):
        oname = resolve_loc_text(oname, lang=lg, g=g, root_tag=tag, event_id=event_id,
                                 from_tag=from_tag, from_from_tag=from_from_tag)
    return {
        "index": idx + 1,
        "name": oname,
        "name_key": o["name"],
        "effects": o["effects"][:24],
        "ai_chance": o["ai_chance"],
        "trigger": o["trigger"],
        "trigger_raw": o.get("trigger_raw") or [],
    }


def _find_event_entry(db, event_id):
    """按精确键或大小写不敏感键查找事件记录。"""
    e = db.get(event_id)
    if e is not None:
        return event_id, e
    target = str(event_id).lower()
    for k, v in db.items():
        if k.lower() == target:
            return k, v
    return event_id, None


def info(event_id, lang="zh", g=None, tag=None, from_tag=None, from_from_tag=None):
    """查询单个事件的本地化标题、描述与全部选项（支持实时 scripted loc 与 `$key$` 展开）。"""
    db = ew_hook("load_db", load_db)()
    lg = _lang(lang)
    event_id, e = _find_event_entry(db, event_id)
    if e is None:
        return {"ok": False, "error": "unknown event id", "event_id": event_id}
    opts_out = [
        _format_option_row(i, o, lg, g, tag, event_id,
                           from_tag=from_tag, from_from_tag=from_from_tag)
        for i, o in enumerate(e["options"])
    ]
    res = {
        "ok": True,
        "event_id": event_id,
        "kind": e["kind"],
        "file": e["file"],
        "title": _localized_event_field(e, "title", lg, g=g, root_tag=tag, event_id=event_id,
                                        from_tag=from_tag, from_from_tag=from_from_tag),
        "desc": _localized_event_field(e, "desc", lg, g=g, root_tag=tag, event_id=event_id,
                                       from_tag=from_tag, from_from_tag=from_from_tag)[:1500],
        "picture": e["picture"],
        "major": e["major"],
        "hidden": e["hidden"],
        "fire_only_once": e["fire_only_once"],
        "options": opts_out,
    }
    if from_tag or from_from_tag:
        res["scope"] = {"root": tag, "from": from_tag, "from_from": from_from_tag}
    if g is not None and "inner_circle" in str(event_id).lower():
        ic = ger_inner_circle_slots(g, lang=lg, tag=tag or "GER")
        if ic:
            res["inner_circle_slots"] = ic
    return res


def search(query, lang="zh", limit=25):
    """按关键字检索事件 ID 与中英文标题。"""
    db = ew_hook("load_db", load_db)()
    lg = _lang(lang)
    q = str(query).lower()
    out = []
    for k in sorted(db):
        e = db[k]
        hay = " ".join([k, e.get("title_" + lg) or "", e.get("title_en") or ""]).lower()
        if q in hay:
            out.append({
                "event_id": k,
                "kind": e["kind"],
                "options": len(e["options"]),
                "title": (e.get("title_" + lg) or e.get("title_en") or "")[:80],
            })
            if len(out) >= limit:
                break
    return {"count": len(out), "results": out}


def news(lang="zh", limit=200):
    """列举数据库中的新闻事件列表。"""
    db = ew_hook("load_db", load_db)()
    lg = _lang(lang)
    out = []
    for k in sorted(db):
        e = db[k]
        if e["kind"] != "news_event":
            continue
        out.append({
            "event_id": k,
            "major": e["major"],
            "title": (e.get("title_" + lg) or e.get("title_en") or "")[:100],
        })
        if len(out) >= limit:
            break
    return {"count": len(out), "news": out}
