"""集团军角色（line_holder / spearhead / manual）与矛头任务持久化管理辅助模块。"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import session_state as _SS

ARMY_ROLES = ("line_holder", "spearhead", "manual")
PROTECTED_ROLES = frozenset(("spearhead", "manual"))
SPEARHEAD_MODES = ("encircle", "breakthrough")


def pid_of(g) -> int:
    try:
        return g.p.pid
    except (AttributeError, TypeError):
        return 0


def date_raw_safe(g) -> Optional[int]:
    if g is None:
        return None
    if hasattr(g, "date_raw"):
        try:
            v = g.date_raw()
            return int(v) if v is not None else None
        except (OSError, TypeError, ValueError, RuntimeError):
            v = None
    if hasattr(g, "date"):
        try:
            d = g.date() or {}
            if isinstance(d, dict) and d.get("raw") is not None:
                return int(d["raw"])
        except (OSError, TypeError, ValueError, RuntimeError):
            return None
    return None


def tag_of(g, tag=None) -> str:
    if tag:
        return str(tag).upper()
    if g is not None:
        try:
            t = g.player_tag()
            if t:
                return str(t).upper()
        except (OSError, AttributeError, RuntimeError):
            return "PLAYER"
    return "PLAYER"


def norm_ptr_hex(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, int):
        return hex(val) if val > 0 else None
    s = str(val).strip()
    if not s:
        return None
    try:
        iv = int(s, 16) if s.lower().startswith("0x") else int(s)
        return hex(iv) if iv > 0 else None
    except ValueError:
        return None


def load_roles_state(path: str) -> Dict[str, Any]:
    """读取持久化角色与矛头任务 JSON；不存在或损坏时返回空结构。"""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                data.setdefault("roles", {})
                data.setdefault("spearhead_tasks", {})
                return data
        except (OSError, ValueError, TypeError):
            return {"roles": {}, "spearhead_tasks": {}}
    return {"roles": {}, "spearhead_tasks": {}}


def save_roles_state(state: Dict[str, Any], path: str) -> None:
    """原子持久化角色与矛头任务状态文件。"""
    _SS.ensure_parent(path)
    tmp = path + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _parse_group_spec(orders_group: Any) -> Tuple[Optional[str], Optional[List[int]], Optional[str]]:
    want_ptr = norm_ptr_hex(orders_group)
    want_handle: Optional[List[int]] = None
    want_name: Optional[str] = None
    if isinstance(orders_group, (list, tuple)) and len(orders_group) == 2:
        try:
            want_handle = [int(orders_group[0]), int(orders_group[1])]
        except (TypeError, ValueError):
            want_handle = None
    elif isinstance(orders_group, str) and want_ptr is None:
        s = orders_group.strip()
        if s.startswith("h:") and s.count(":") == 2:
            parts = s.split(":")
            try:
                want_handle = [int(parts[1]), int(parts[2])]
            except ValueError:
                want_name = s
        else:
            want_name = s
    return want_ptr, want_handle, want_name


def _match_live_group(
    groups: List[Dict[str, Any]],
    want_ptr: Optional[str],
    want_handle: Optional[List[int]],
    want_name: Optional[str],
) -> Optional[Dict[str, Any]]:
    for grp in groups:
        if grp.get("is_army_group"):
            continue
        gp = norm_ptr_hex(grp.get("ptr"))
        gh = grp.get("handle")
        gname = str(grp.get("name") or "")
        if want_ptr and gp and gp.lower() == want_ptr.lower():
            return grp
        if want_handle and isinstance(gh, (list, tuple)) and len(gh) == 2:
            if [int(gh[0]), int(gh[1])] == want_handle:
                return grp
        if want_name and gname and gname.lower() == want_name.lower():
            return grp
    return None


def group_identity(g, orders_group: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """将指针 / hex / handle / 名称解析为稳定集团军标识（兼容真机与离线 mock）。"""
    want_ptr, want_handle, want_name = _parse_group_spec(orders_group)
    groups: List[Dict[str, Any]] = []
    if g is not None and hasattr(g, "order_groups"):
        try:
            res = g.order_groups(tag)
            groups = list((res or {}).get("groups") or ())
        except Exception:
            groups = []

    matched = _match_live_group(groups, want_ptr, want_handle, want_name)
    if matched is not None:
        gp = norm_ptr_hex(matched.get("ptr"))
        gh = matched.get("handle")
        has_hdl = isinstance(gh, (list, tuple)) and len(gh) == 2
        key = "h:%d:%d" % (int(gh[0]), int(gh[1])) if has_hdl else (gp or str(matched.get("name") or orders_group))
        return {
            "key": key,
            "ptr": gp,
            "ptr_int": int(gp, 16) if gp else None,
            "handle": [int(gh[0]), int(gh[1])] if has_hdl else None,
            "name": str(matched.get("name") or ""),
            "divisions": int(matched.get("divisions") or 0),
            "resolved": True,
        }

    key = "h:%d:%d" % (want_handle[0], want_handle[1]) if want_handle else (want_ptr or str(orders_group or "").strip())
    return {
        "key": key,
        "ptr": want_ptr,
        "ptr_int": int(want_ptr, 16) if want_ptr else None,
        "handle": want_handle,
        "name": want_name or "",
        "divisions": None,
        "resolved": False,
    }


def match_role_entry(
    entries: Dict[str, Dict[str, Any]],
    ident: Dict[str, Any],
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    if not entries:
        return None, None
    key = ident.get("key")
    if key and key in entries:
        return key, entries[key]
    ptr_l = (ident.get("ptr") or "").lower()
    hdl = ident.get("handle")
    nm_l = (ident.get("name") or "").lower()
    for k, rec in entries.items():
        if not isinstance(rec, dict):
            continue
        if hdl and rec.get("handle") == hdl:
            return k, rec
        if ptr_l and (str(rec.get("ptr") or "").lower() == ptr_l or k.lower() == ptr_l):
            return k, rec
        if nm_l and rec.get("name") and str(rec.get("name")).lower() == nm_l:
            return k, rec
    return None, None


def _collect_live_sets(live_armies: List[Dict[str, Any]]):
    live_keys, live_ptrs, live_handles, live_names = set(), set(), set(), set()
    for grp in live_armies:
        gp = norm_ptr_hex(grp.get("ptr"))
        gh = grp.get("handle")
        gn = str(grp.get("name") or "").strip().lower()
        if gp:
            live_ptrs.add(gp.lower())
            live_keys.add(gp.lower())
        if isinstance(gh, (list, tuple)) and len(gh) == 2:
            try:
                ht = (int(gh[0]), int(gh[1]))
                live_handles.add(ht)
                live_keys.add("h:%d:%d" % ht)
            except (TypeError, ValueError):
                ht = None
        if gn:
            live_names.add(gn)
    return live_keys, live_ptrs, live_handles, live_names


def _entry_exists(k, rec, live_sets, cur_pid, cur_date) -> bool:
    if not isinstance(rec, dict):
        return False
    live_keys, live_ptrs, live_handles, live_names = live_sets
    if str(k or "").lower() in live_keys:
        return True
    hdl = rec.get("handle")
    if isinstance(hdl, (list, tuple)) and len(hdl) == 2:
        try:
            if (int(hdl[0]), int(hdl[1])) in live_handles:
                return True
        except (TypeError, ValueError):
            hdl = None
    rp = norm_ptr_hex(rec.get("ptr"))
    if rp and rp.lower() in live_ptrs:
        return True
    saved_pid = rec.get("pid")
    saved_date = rec.get("date_raw")
    cross_session = bool(
        (saved_pid and cur_pid and int(saved_pid) != int(cur_pid))
        or (saved_date is not None and cur_date is not None and int(cur_date) < int(saved_date) - 24 * 14)
    )
    if not cross_session and not hdl:
        rn = str(rec.get("name") or "").strip().lower()
        if rn and rn in live_names:
            return True
    return False


def prune_stale_entries(
    g,
    tag: Optional[str] = None,
    *,
    path: str,
    loader: Callable[[Optional[str]], Dict[str, Any]],
    saver: Callable[[Dict[str, Any], Optional[str]], None],
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """跨存档/重启后自动校验并清理当前活档已不存在的孤儿角色与矛头任务。"""
    if g is None or not hasattr(g, "order_groups"):
        return {"pruned_roles": [], "pruned_tasks": []}
    me = tag_of(g, tag)
    st = loader(state_path)
    tag_roles = (st.get("roles") or {}).get(me) or {}
    tag_tasks = (st.get("spearhead_tasks") or {}).get(me) or {}
    if not tag_roles and not tag_tasks:
        return {"pruned_roles": [], "pruned_tasks": []}
    try:
        raw_groups = list((g.order_groups(me) or {}).get("groups") or ())
    except Exception:
        return {"pruned_roles": [], "pruned_tasks": []}
    live_armies = [grp for grp in raw_groups if isinstance(grp, dict) and not grp.get("is_army_group")]
    if not live_armies:
        return {"pruned_roles": [], "pruned_tasks": []}

    live_sets = _collect_live_sets(live_armies)
    cur_pid, cur_date = pid_of(g) or None, date_raw_safe(g)
    pruned_roles = [k for k, rec in list(tag_roles.items()) if not _entry_exists(k, rec, live_sets, cur_pid, cur_date)]
    pruned_tasks = [k for k, rec in list(tag_tasks.items()) if not _entry_exists(k, rec, live_sets, cur_pid, cur_date)]
    if pruned_roles or pruned_tasks:
        for k in pruned_roles:
            tag_roles.pop(k, None)
        for k in pruned_tasks:
            tag_tasks.pop(k, None)
        saver(st, state_path)
    return {"pruned_roles": pruned_roles, "pruned_tasks": pruned_tasks}


def set_army_role(
    g,
    orders_group: Any,
    role: str,
    tag: Optional[str] = None,
    *,
    path: str,
    loader: Callable[[Optional[str]], Dict[str, Any]],
    saver: Callable[[Dict[str, Any], Optional[str]], None],
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """为指定集团军设置角色标签（line_holder / spearhead / manual）并原子持久化。"""
    role_norm = str(role or "").strip().lower()
    if role_norm not in ARMY_ROLES:
        return {"ok": False, "error": "role must be one of %s, got %r" % (ARMY_ROLES, role)}
    me = tag_of(g, tag)
    ident = group_identity(g, orders_group, tag=me)
    if not ident["key"]:
        return {"ok": False, "error": "orders_group is required"}

    st = loader(state_path)
    tag_roles = st["roles"].setdefault(me, {})
    old_k, old_rec = match_role_entry(tag_roles, ident)
    if old_k and old_k != ident["key"]:
        tag_roles.pop(old_k, None)

    prev_role = (old_rec or {}).get("role", "line_holder")
    tag_roles[ident["key"]] = {
        "key": ident["key"],
        "role": role_norm,
        "ptr": ident["ptr"],
        "handle": ident["handle"],
        "name": ident["name"],
        "pid": pid_of(g) or None,
        "date_raw": date_raw_safe(g),
        "updated_at": round(time.time(), 2),
    }

    cleared_task = False
    if role_norm != "spearhead":
        tag_tasks = st["spearhead_tasks"].setdefault(me, {})
        tk, _ = match_role_entry(tag_tasks, ident)
        if tk and tk in tag_tasks:
            tag_tasks[tk]["active"] = False
            tag_tasks[tk]["updated_at"] = round(time.time(), 2)
            cleared_task = True

    saver(st, state_path)
    return {
        "ok": True,
        "tag": me,
        "army_key": ident["key"],
        "orders_group": ident["ptr"] or ident["key"],
        "name": ident["name"],
        "handle": ident["handle"],
        "previous_role": prev_role,
        "role": role_norm,
        "protected_from_line_fill": role_norm in PROTECTED_ROLES,
        "spearhead_task_deactivated": cleared_task,
        "stored_at": path,
    }


def set_spearhead_task(
    g,
    orders_group: Any,
    target_enemy: str,
    target_provinces: Optional[Iterable[int]] = None,
    *,
    mode: str = "encircle",
    max_tiles: int = 3,
    tag: Optional[str] = None,
    path: str,
    loader: Callable[[Optional[str]], Dict[str, Any]],
    saver: Callable[[Dict[str, Any], Optional[str]], None],
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """为指定集团军配置矛头突破/割包任务，并自动锁定为 `spearhead` 角色防填线干扰。"""
    enemy_u = str(target_enemy or "").strip().upper()
    if not enemy_u:
        return {"ok": False, "error": "target_enemy is required"}
    mode_norm = str(mode or "encircle").strip().lower()
    if mode_norm not in SPEARHEAD_MODES:
        return {"ok": False, "error": "mode must be one of %s, got %r" % (SPEARHEAD_MODES, mode)}
    max_t = max(1, min(4, int(max_tiles or 3)))
    provs: List[int] = []
    for p_id in (target_provinces or ()):
        try:
            iv = int(p_id)
            if iv > 0 and iv not in provs:
                provs.append(iv)
        except (TypeError, ValueError):
            continue

    me = tag_of(g, tag)
    role_res = set_army_role(
        g, orders_group, "spearhead", tag=me,
        path=path, loader=loader, saver=saver, state_path=state_path,
    )
    if not role_res.get("ok"):
        return role_res

    st = loader(state_path)
    tag_tasks = st["spearhead_tasks"].setdefault(me, {})
    ident = group_identity(g, orders_group, tag=me)
    old_k, _ = match_role_entry(tag_tasks, ident)
    if old_k and old_k != ident["key"]:
        tag_tasks.pop(old_k, None)

    task = {
        "key": ident["key"],
        "ptr": ident["ptr"],
        "handle": ident["handle"],
        "name": ident["name"],
        "target_enemy": enemy_u,
        "target_provinces": provs,
        "mode": mode_norm,
        "max_tiles": max_t,
        "active": True,
        "pid": pid_of(g) or None,
        "date_raw": date_raw_safe(g),
        "updated_at": round(time.time(), 2),
    }
    tag_tasks[ident["key"]] = task
    saver(st, state_path)
    return {"ok": True, "tag": me, "role": "spearhead", "task": task, "stored_at": path}


def clear_spearhead_task(
    g=None,
    orders_group: Any = None,
    *,
    reset_role: bool = False,
    tag: Optional[str] = None,
    loader: Callable[[Optional[str]], Dict[str, Any]],
    saver: Callable[[Dict[str, Any], Optional[str]], None],
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """清除指定集团军（或该国全部）矛头任务；可选同步恢复角色为 `line_holder`。"""
    me = tag_of(g, tag)
    st = loader(state_path)
    tag_tasks = st["spearhead_tasks"].setdefault(me, {})
    tag_roles = st["roles"].setdefault(me, {})
    cleared: List[str] = []

    if orders_group is None:
        for k in list(tag_tasks.keys()):
            cleared.append(k)
            tag_tasks.pop(k, None)
            if reset_role and k in tag_roles and tag_roles[k].get("role") == "spearhead":
                tag_roles[k]["role"] = "line_holder"
                tag_roles[k]["updated_at"] = round(time.time(), 2)
    else:
        ident = group_identity(g, orders_group, tag=me)
        tk, _ = match_role_entry(tag_tasks, ident)
        if tk and tk in tag_tasks:
            cleared.append(tk)
            tag_tasks.pop(tk, None)
        if reset_role:
            rk, rrec = match_role_entry(tag_roles, ident)
            if rk and rrec and rrec.get("role") == "spearhead":
                rrec["role"] = "line_holder"
                rrec["updated_at"] = round(time.time(), 2)

    saver(st, state_path)
    remaining = len([t for t in tag_tasks.values() if isinstance(t, dict) and t.get("active", True)])
    return {
        "ok": True,
        "tag": me,
        "cleared": cleared,
        "reset_role": bool(reset_role),
        "remaining_tasks": remaining,
    }
