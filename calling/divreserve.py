"""陆战自动调度器的伞兵豁免与集团军角色隔离（line_holder / spearhead / manual）。

角色表持久化与孤儿裁剪逻辑已下沉至 `land_sub/divreserve_roles.py`，本模块保留全部公开 API、
常量及伞兵/受保护师查询判定，且不引入对 `game` / `armyops` 的顶层导入以防循环依赖。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from land_sub import divreserve_roles as _DR
import session_state as _SS

# CDivision / COrderInstance 偏移布局（PE 1.19.5.0 已验证）
CDIV_ORDER = 0x20          # 当前执行的 COrderInstance*
CDIV_TEMPLATE = 0x3B8      # CDivisionTemplate*
ORDER_TYPE = 0x30          # 4 == paradrop
DT_NAME = 0x20
CO_ARMIES = 0x290
ORDER_PARADROP = 4

PARA_NAME_KEYS = ("paratroop", "parachut", "fallschirm", "伞", "空降")
ARMY_ROLES = _DR.ARMY_ROLES
PROTECTED_ROLES = _DR.PROTECTED_ROLES
SPEARHEAD_MODES = _DR.SPEARHEAD_MODES

ARMY_ROLES_PATH = _SS.state_path("army_roles.json")

_TMPL_CACHE = {}           # (pid, template_ptr) -> bool
_TMPL_NAME = {}            # (pid, template_ptr) -> str
_SS.register_cache("divreserve._TMPL_CACHE", container=_TMPL_CACHE)
_SS.register_cache("divreserve._TMPL_NAME", container=_TMPL_NAME)

_pid = _DR.pid_of
_date_raw_safe = _DR.date_raw_safe
_tag_of = _DR.tag_of
_norm_ptr_hex = _DR.norm_ptr_hex
_group_identity = _DR.group_identity
_match_role_entry = _DR.match_role_entry


def _roles_path(path: Optional[str] = None) -> str:
    return path or ARMY_ROLES_PATH


def _load_roles_state(path: Optional[str] = None) -> Dict[str, Any]:
    return _DR.load_roles_state(_roles_path(path))


def _save_roles_state(state: Dict[str, Any], path: Optional[str] = None) -> None:
    _DR.save_roles_state(state, _roles_path(path))


def set_army_role(
    g,
    orders_group: Any,
    role: str,
    tag: Optional[str] = None,
    *,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """为指定集团军设置角色标签（line_holder / spearhead / manual）并原子持久化。"""
    return _DR.set_army_role(
        g, orders_group, role, tag=tag,
        path=_roles_path(state_path),
        loader=_load_roles_state,
        saver=_save_roles_state,
        state_path=state_path,
    )


def prune_stale_entries(
    g,
    tag: Optional[str] = None,
    *,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """跨存档/重启后自动校验并清理当前活档已不存在的孤儿角色与矛头任务。"""
    return _DR.prune_stale_entries(
        g, tag=tag,
        path=_roles_path(state_path),
        loader=_load_roles_state,
        saver=_save_roles_state,
        state_path=state_path,
    )


def get_army_roles(
    g=None,
    tag: Optional[str] = None,
    *,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """纯只读查询指定国家的全部集团军角色标签与矛头任务（传入活 game 时自动清理旧档孤儿）。"""
    me = _tag_of(g, tag)
    pruned = (
        prune_stale_entries(g, tag=me, state_path=state_path)
        if g is not None
        else {"pruned_roles": [], "pruned_tasks": []}
    )
    st = _load_roles_state(state_path)
    roles_map = dict((st.get("roles") or {}).get(me) or {})
    tasks_map = dict((st.get("spearhead_tasks") or {}).get(me) or {})
    active_tasks = [t for t in tasks_map.values() if isinstance(t, dict) and t.get("active", True)]
    out = {
        "ok": True,
        "tag": me,
        "roles": roles_map,
        "spearhead_tasks": active_tasks,
        "stored_at": _roles_path(state_path),
    }
    if pruned.get("pruned_roles") or pruned.get("pruned_tasks"):
        out["pruned_stale"] = pruned
    return out


def army_role_of(
    g,
    og_ptr: Any,
    tag: Optional[str] = None,
    *,
    state_path: Optional[str] = None,
) -> str:
    """查询单个集团军当前角色（未登记一律返回 'line_holder'）。"""
    me = _tag_of(g, tag)
    st = _load_roles_state(state_path)
    tag_roles = (st.get("roles") or {}).get(me) or {}
    if not tag_roles:
        return "line_holder"
    ident = _group_identity(g, og_ptr, tag=me)
    _, rec = _match_role_entry(tag_roles, ident)
    if rec and rec.get("role") in ARMY_ROLES:
        return str(rec["role"])
    return "line_holder"


def set_spearhead_task(
    g,
    orders_group: Any,
    target_enemy: str,
    target_provinces: Optional[Iterable[int]] = None,
    *,
    mode: str = "encircle",
    max_tiles: int = 3,
    tag: Optional[str] = None,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """为指定集团军配置矛头突破/割包任务，并自动锁定为 `spearhead` 角色防填线干扰。"""
    return _DR.set_spearhead_task(
        g, orders_group, target_enemy, target_provinces,
        mode=mode, max_tiles=max_tiles, tag=tag,
        path=_roles_path(state_path),
        loader=_load_roles_state,
        saver=_save_roles_state,
        state_path=state_path,
    )


def clear_spearhead_task(
    g=None,
    orders_group: Any = None,
    *,
    reset_role: bool = False,
    tag: Optional[str] = None,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """清除指定集团军（或该国全部）矛头任务；可选同步恢复角色为 `line_holder`。"""
    return _DR.clear_spearhead_task(
        g=g, orders_group=orders_group, reset_role=reset_role, tag=tag,
        loader=_load_roles_state, saver=_save_roles_state, state_path=state_path,
    )


def get_spearhead_tasks(
    g=None,
    tag: Optional[str] = None,
    *,
    active_only: bool = True,
    target_enemy: Optional[str] = None,
    state_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """纯只读返回指定国家的矛头任务列表（传入活 game 时自动剔除跨档孤儿任务）。"""
    me = _tag_of(g, tag)
    if g is not None:
        prune_stale_entries(g, tag=me, state_path=state_path)
    st = _load_roles_state(state_path)
    tag_tasks = (st.get("spearhead_tasks") or {}).get(me) or {}
    ef = str(target_enemy).upper() if target_enemy else None
    out: List[Dict[str, Any]] = []
    for rec in tag_tasks.values():
        if not isinstance(rec, dict):
            continue
        if active_only and not rec.get("active", True):
            continue
        if ef and str(rec.get("target_enemy") or "").upper() != ef:
            continue
        out.append(dict(rec))
    return out


# ------------------------------------------------------------------ 伞兵 & 角色保护判定
def template_name(g, tmpl_ptr) -> str:
    """读取 CDivisionTemplate* 编制名，按 (pid, pointer) 缓存。"""
    if not tmpl_ptr:
        return ""
    key = (_pid(g), int(tmpl_ptr))
    if key in _TMPL_NAME:
        return _TMPL_NAME[key]
    try:
        from domains._shared import item_name
        name = item_name(g.p, int(tmpl_ptr) + DT_NAME) or ""
    except Exception:
        name = ""
    _TMPL_NAME[key] = name
    return name


def is_para_template(g, tmpl_ptr) -> bool:
    """判断编制是否为伞兵编制（带缓存）。"""
    if not tmpl_ptr:
        return False
    key = (_pid(g), int(tmpl_ptr))
    if key in _TMPL_CACHE:
        return _TMPL_CACHE[key]
    val = any(k in template_name(g, tmpl_ptr).lower() for k in PARA_NAME_KEYS)
    _TMPL_CACHE[key] = val
    return val


def order_type(g, div_ptr):
    """读取师当前正在执行的指令类型（空闲返回 None）。"""
    try:
        o = g.p.u64(div_ptr + CDIV_ORDER)
        return g.p.i32(o + ORDER_TYPE) if o else None
    except Exception:
        return None


_UNSET = object()


def is_paradrop_division(g, div_ptr, *, tmpl=None, order_type_val=_UNSET):
    """返回单个师指针的 `(reserved, reason)` 判定。"""
    if tmpl is None:
        try:
            tmpl = g.p.u64(div_ptr + CDIV_TEMPLATE)
        except Exception:
            tmpl = 0
    if is_para_template(g, tmpl):
        return True, "template:%s" % template_name(g, tmpl)
    ot = order_type(g, div_ptr) if order_type_val is _UNSET else order_type_val
    if ot == ORDER_PARADROP:
        return True, "order:paradrop"
    return False, None


def army_is_paradrop(g, og):
    """返回整支 COrdersGroup 的伞兵保护判定 `(reserved, reason)`。"""
    import armyops
    try:
        orders = armyops.orders_of(g, og)
    except Exception:
        orders = ()
    for o in orders:
        if int(o.get("type") or 0) == ORDER_PARADROP:
            return True, "order:%s" % o.get("id")
    try:
        divs = armyops.group_divisions(g, og) or []
    except Exception:
        divs = []
    if divs and all(is_paradrop_division(g, d)[0] for d in divs):
        return True, "all-paratroopers"
    return False, None


def is_protected_army(
    g,
    og,
    tag: Optional[str] = None,
    *,
    state_path: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """判断整支集团军是否受自动填线/编组保护（spearhead / manual / 伞兵军）。"""
    role = army_role_of(g, og, tag=tag, state_path=state_path)
    if role in PROTECTED_ROLES:
        return True, "role:%s" % role
    try:
        is_p, why = army_is_paradrop(g, og)
        if is_p:
            return True, why
    except Exception:
        return False, None
    return False, None


def _group_div_ptrs(g, grp: Dict[str, Any], og_int: int, armyops_mod) -> List[int]:
    if isinstance(grp.get("division_ptrs"), (list, tuple)):
        return [int(x, 16) if isinstance(x, str) else int(x) for x in grp["division_ptrs"]]
    try:
        return list(armyops_mod.group_divisions(g, og_int) or ())
    except Exception:
        return []


def protected_division_ptrs(
    g,
    tag: Optional[str] = None,
    *,
    roles: Iterable[str] = ("spearhead", "manual"),
    state_path: Optional[str] = None,
) -> Dict[int, Dict[str, Any]]:
    """纯只读返回属于受保护角色（spearhead/manual）集团军的全部师指针元数据映射。"""
    want_roles = {str(r).lower() for r in (roles or ())}
    if not want_roles:
        return {}
    me = _tag_of(g, tag)
    tag_roles = (_load_roles_state(state_path).get("roles") or {}).get(me) or {}
    if not any(isinstance(rec, dict) and str(rec.get("role") or "").lower() in want_roles for rec in tag_roles.values()):
        return {}

    groups: List[Dict[str, Any]] = []
    if g is not None and hasattr(g, "order_groups"):
        try:
            groups = list((g.order_groups(me) or {}).get("groups") or ())
        except Exception:
            groups = []

    out: Dict[int, Dict[str, Any]] = {}
    import armyops
    for grp in groups:
        if grp.get("is_army_group"):
            continue
        gp = _norm_ptr_hex(grp.get("ptr"))
        if not gp:
            continue
        og_int = int(gp, 16)
        gh = grp.get("handle")
        has_hdl = isinstance(gh, (list, tuple)) and len(gh) == 2
        ident = {
            "key": "h:%d:%d" % (int(gh[0]), int(gh[1])) if has_hdl else gp,
            "ptr": gp,
            "ptr_int": og_int,
            "handle": list(gh) if has_hdl else None,
            "name": str(grp.get("name") or ""),
        }
        rk, rrec = _match_role_entry(tag_roles, ident)
        role_val = str((rrec or {}).get("role") or "line_holder").lower()
        if not rrec or role_val not in want_roles:
            continue
        for d in _group_div_ptrs(g, grp, og_int, armyops):
            out[int(d)] = {
                "role": role_val,
                "reason": "role:%s" % role_val,
                "army_ptr": og_int,
                "army_key": rk or ident["key"],
            }
    return out


def _province(g, d):
    try:
        import unitorders
        return unitorders.province_of(g, d)
    except Exception:
        return None


def scan(g, tag=None):
    """枚举 `tag`（默认玩家）的全部师及其保护豁免状态。"""
    from domains._shared import _arr
    p = g.p
    c = g._c(tag)
    out = []
    role_map = protected_division_ptrs(g, tag=c.tag)
    try:
        arr = _arr(p, c.ptr, CO_ARMIES)
    except Exception:
        return out
    for d in arr:
        try:
            reserved_flag, why = is_paradrop_division(g, d)
            army_role = "line_holder"
            if int(d) in role_map:
                rm = role_map[int(d)]
                army_role = rm["role"]
                if not reserved_flag:
                    reserved_flag, why = True, rm["reason"]
            out.append({
                "division": hex(d),
                "province": _province(g, d),
                "template": template_name(g, p.u64(d + CDIV_TEMPLATE)),
                "order_type": order_type(g, d),
                "army_role": army_role,
                "reserved": reserved_flag,
                "reason": why,
            })
        except Exception:
            continue
    return out


def reserved(g, tag=None):
    rows = [r for r in scan(g, tag) if r["reserved"]]
    return {"count": len(rows), "divisions": rows}


def filter_out(g, divs, explicit=None, *, tag=None, include_army_roles=True):
    """把 `divs` 分为 `(kept, skipped)`；`explicit` 为显式豁免的师指针集合。"""
    explicit_set = {int(x) for x in (explicit or ())}
    role_map = protected_division_ptrs(g, tag=tag) if include_army_roles else {}
    kept, skipped = [], []
    for d in divs:
        try:
            di = int(d)
            if di in explicit_set:
                skipped.append({"division": hex(di), "reason": "explicit"})
                continue
            if di in role_map:
                skipped.append({"division": hex(di), "reason": role_map[di]["reason"]})
                continue
            reserved_flag, why = is_paradrop_division(g, di)
        except Exception:
            reserved_flag, why = False, None
        if reserved_flag:
            skipped.append({"division": hex(int(d)), "reason": why})
        else:
            kept.append(d)
    return kept, skipped
