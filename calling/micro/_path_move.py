# -*- coding: utf-8 -*-
"""陆军移动与停攻发令模块：底层单师发令（_run_move）与批量移动调度（move_divisions）。"""
from __future__ import annotations

import time

from ._path_graph import (
    FLAG_SETS,
    _alloc_errbuf,
    _allowed_tags,
    _land_path,
    _live_province_map,
    _path_hook,
    _pick_safe_relay,
    _reset_errbuf,
    _resolve,
)
from ._path_spread import _check_stacking_limit, _plan_spread_targets


def _ensure_adj(ctx):
    """按需惰性加载陆地邻接表与省份类型，避免未寻路场景触发无谓 IO。"""
    if ctx["adj"] is None:
        import mapdata
        ctx["adj"] = mapdata.build_adjacency()
        _, ctx["ptype"] = mapdata.load_definitions()


def _ensure_owners(g, ctx):
    """按需惰性加载实时逐省控制图与允许通行标签集合。"""
    if ctx["owners"] is None:
        ctx["owners"] = _path_hook("_live_province_map", _live_province_map)(g)
    if ctx["allowed"] is None:
        ctx["allowed"] = _path_hook("_allowed_tags", _allowed_tags)(g)


def _resolve_send_plan(g, before, dst, ctx, use_safe_relay):
    """规划从 before 到 dst 的陆地路径与安全中继点。

    返回 `(planned, send_dst, send_path, relay_used, rem_hops, no_path)`。
    """
    _ensure_adj(ctx)
    if dst in ctx["adj"].get(before, ()):
        return [dst], dst, [dst], False, 0, False
    _ensure_owners(g, ctx)
    land_path_fn = _path_hook("_land_path", _land_path)
    planned = land_path_fn(g, before, dst, ctx["owners"], ctx["allowed"])
    if not planned:
        return None, dst, None, False, 0, True
    send_dst = dst
    send_path = planned
    relay_used = False
    rem_hops = 0
    if use_safe_relay and len(planned) > 1:
        relay_fn = _path_hook("_pick_safe_relay", _pick_safe_relay)
        relay_dst, relay_used, rem_hops = relay_fn(
            before, planned, ctx["owners"], ctx["allowed"], ctx["adj"], ctx["ptype"]
        )
        if relay_used:
            send_dst = relay_dst
            send_path = planned[:planned.index(relay_dst) + 1]
    return planned, send_dst, send_path, relay_used, rem_hops, False


def _run_move_first_hop_fallback(g, d, province, flags, planned):
    """整段移动命令被引擎拒收时，分配全新错误缓冲并退化为前进第一跳。"""
    import unitorders
    try:
        errbuf2 = _path_hook("_alloc_errbuf", _alloc_errbuf)(g)
        _path_hook("_reset_errbuf", _reset_errbuf)(g.p, errbuf2)
        cmd2, err2 = unitorders.build_move(
            g, d, province, flags, path=planned, use_first_hop=True
        )
        if not err2 and cmd2 and g.cmd.post(cmd2) & 0xFF:
            return True, cmd2, planned, None, "first_hop"
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro._path_move._run_move_first_hop_fallback', _diag_e)
    return False, None, planned, "CanExecute refused", None


def _run_move(g, d, province, flags, errbuf, *, owners=None, allowed=None):
    """构造并投递单师移动/进攻命令，返回 `(ok, cmd, path, error, fallback)`。"""
    import unitorders
    before = unitorders.province_of(g, d)
    planned = [province]
    send_dst = province
    send_path = planned
    relay_fb = None
    if before is not None:
        ctx = {"adj": None, "ptype": None, "owners": owners, "allowed": allowed}
        planned, send_dst, send_path, relay_used, _rem, no_path = _resolve_send_plan(
            g, before, province, ctx, flags == FLAG_SETS["move"]
        )
        if no_path:
            return False, None, None, "no legal land path %s -> %s" % (before, province), None
        if relay_used:
            relay_fb = "safe_relay:%d" % send_dst
    cmd, err = unitorders.build_move(g, d, send_dst, flags, path=send_path)
    if err:
        return False, None, planned, err, None
    _path_hook("_reset_errbuf", _reset_errbuf)(g.p, errbuf)
    if g.cmd.post(cmd) & 0xFF:
        return True, cmd, planned, None, relay_fb
    if len(planned) > 1 and send_dst != planned[0]:
        return _run_move_first_hop_fallback(g, d, province, flags, planned)
    return False, None, planned, "CanExecute refused", None


def _should_autofix_halt_target(g, dst, province, cur_path, ctx):
    """显式停攻时，若误传入敌省或当前强攻目标省，自动纠偏为原地停攻。"""
    if province is None:
        return True
    if cur_path and int(cur_path[-1]) == int(dst):
        return True
    _ensure_owners(g, ctx)
    owners, allowed = ctx["owners"], ctx["allowed"]
    return bool(owners and allowed and owners.get(dst) not in allowed)


def _resolve_halt_state(g, d, before, dst, province, explicit_halt_req, cancel_attack, ctx):
    """解析单师是否触发原地停攻、纠偏目标或原地跳过。

    返回 `(dst, is_same_prov_halt, halt_from, skip_idle, cancelled_target)`。
    """
    import unitorders
    try:
        cur_path = unitorders.movement(g, d) or []
    except Exception:
        cur_path = []
    halt_from = None
    if explicit_halt_req and before != dst:
        if _should_autofix_halt_target(g, dst, province, cur_path, ctx):
            halt_from = dst
            dst = before
    if before != dst:
        return dst, False, None, False, None
    want_halt = explicit_halt_req or (cancel_attack is not False and bool(cur_path))
    if not want_halt:
        return dst, False, None, True, None
    cancelled_target = None
    if cur_path:
        cancelled_target = int(cur_path[-1])
    elif halt_from is not None:
        cancelled_target = int(halt_from)
    return dst, True, halt_from, False, cancelled_target


def _post_move_cmd_with_fallback(g, d, cmd, eff_flags, dst, planned, send_dst, errbuf, row):
    """投递单师移动命令；若整段被拒则尝试退化为单跳。返回 True 表示主命令已接受。"""
    import unitorders
    reset_fn = _path_hook("_reset_errbuf", _reset_errbuf)
    reset_fn(g.p, errbuf)
    if g.cmd.post(cmd) & 0xFF:
        return True
    if len(planned) > 1 and send_dst != planned[0]:
        cmd2, err2 = unitorders.build_move(g, d, planned[0], eff_flags)
        if not err2:
            reset_fn(g.p, errbuf)
            if g.cmd.post(cmd2) & 0xFF:
                row.update(
                    ok=True, command=hex(cmd2), sent=True,
                    moved_to_hop=planned[0], final_target=dst,
                    remaining_hops=len(planned) - 1, fallback=True,
                )
                return False
    row.update(
        ok=False, command=hex(cmd), sent=False,
        error="CanExecute refused (Run returned false)",
    )
    return False


def _annotate_move_row(
    row, cmd, post, before, dst, is_same_prov_halt, halt_from,
    planned, send_dst, relay_used, rem_hops,
):
    """补充单师移动结果行的停攻说明、多跳路径与安全中继元信息。"""
    row.update(ok=True, command=hex(cmd), sent=bool(post))
    if is_same_prov_halt:
        if halt_from is not None:
            row["note"] = (
                "halt order sent (resolved to division's current province %d to cancel attack on %d)"
                % (before, halt_from)
            )
        else:
            row["note"] = "halt order sent to cancel active movement/attack"
    if len(planned) > 1:
        row["planned_path"] = planned
        row["hops"] = len(planned)
    if relay_used:
        row["relay_hop"] = send_dst
        row["final_target"] = dst
        row["remaining_hops"] = rem_hops
        row["safe_relay"] = True
        row["safe_relay_reason"] = "avoid_enemy_shortcut"


def _process_single_division_move(g, d, batch, opts, errbuf, ctx):
    """处理单个师的寻路、停攻纠偏、建令与发令，返回该师结果行字典。"""
    import unitorders
    before = unitorders.province_of(g, d)
    target_by_div = batch["target_by_div"]
    province = batch["province"]
    dst = int(target_by_div[d]) if target_by_div is not None else (before if province is None else province)
    row = {"division": hex(d), "from": before, "target": dst}
    if before is None:
        row.update(ok=False, skipped=True, error="stale division pointer (re-query hoi4_divisions)")
        return row

    dst, is_halt, halt_from, skip_idle, cancelled_tgt = _resolve_halt_state(
        g, d, before, dst, province, batch["explicit_halt_req"], opts["cancel_attack"], ctx
    )
    row["target"] = dst
    if skip_idle:
        row.update(ok=True, note="already in the target province")
        return row
    if is_halt:
        row["halted"] = True
        if cancelled_tgt is not None:
            row["cancelled_target"] = cancelled_tgt

    planned, send_dst, send_path, relay_used, rem_hops = [dst], dst, [dst], False, 0
    if not is_halt:
        use_relay = bool(opts["safe_route"] and str(opts["mode"] or "move").lower() == "move")
        planned, send_dst, send_path, relay_used, rem_hops, no_path = _resolve_send_plan(
            g, before, dst, ctx, use_relay
        )
        if no_path:
            row.update(ok=False, error="no legal land path from %s to %s" % (before, dst))
            return row

    eff_flags = FLAG_SETS["move"] if is_halt else batch["flags"]
    cmd, err = unitorders.build_move(g, d, send_dst, eff_flags, path=send_path)
    if err:
        row.update(ok=False, error=err)
        return row
    if opts["post"]:
        accepted = _post_move_cmd_with_fallback(
            g, d, cmd, eff_flags, dst, planned, send_dst, errbuf, row
        )
        if not accepted:
            return row
    _annotate_move_row(
        row, cmd, opts["post"], before, dst, is_halt, halt_from,
        planned, send_dst, relay_used, rem_hops,
    )
    return row


def _poll_move_rows(g, rows, province, wait):
    """发令释放挂载后，轮询等待命令队列消费并回读各师当前省份与移动路径。"""
    import unitorders
    deadline = time.time() + max(0.0, float(wait or 0))
    while True:
        done = True
        for row in rows:
            if not row.get("sent"):
                continue
            d = int(row["division"], 16)
            row_dst = int(row.get("target") or province)
            row["province_now"] = unitorders.province_of(g, d)
            row["path"] = unitorders.movement(g, d)
            row["moving"] = bool(row["path"]) or row.get("province_now") == row_dst
            if not row["moving"]:
                done = False
        if done or time.time() >= deadline:
            break
        time.sleep(0.5)


def _collect_halted_army_ptrs(p, halted_rows):
    """只读提取被停攻师所属的集团军指针集合（小写十六进制字符串）。"""
    import armyops as _ao_h
    og_off = getattr(_ao_h, "CARMY_OG", 0xC0)
    halted_ogs = set()
    for r in halted_rows:
        try:
            d_ptr = int(r["division"], 16)
            og_p = int(p.u64(d_ptr + og_off) or 0)
            if og_p > 0x10000:
                halted_ogs.add(hex(og_p).lower())
        except Exception:
            continue
    return halted_ogs


_EXEC_GROUP_KEYS = (
    "executing", "execution_active", "orders_executing", "battleplan_executing",
)


def _match_executing_groups(groups, halted_ogs):
    """从集团军列表中筛出处于 AI 计划线执行态且属于 halted_ogs 的条目。"""
    out = []
    for grp in (groups or ()):
        if not isinstance(grp, dict):
            continue
        if str(grp.get("ptr") or "").lower() not in halted_ogs:
            continue
        if any(grp.get(k) for k in _EXEC_GROUP_KEYS):
            out.append({
                "ptr": grp.get("ptr"),
                "name": grp.get("name"),
                "divisions": grp.get("divisions"),
            })
    return out


def _find_executing_armies_for_halts(g, p, rows, tag):
    """停攻后纯只读核查被停攻师所属集团军是否仍激活原生 AI 计划线（防二次送死）。"""
    halted_rows = [r for r in rows if r.get("halted") and r.get("ok")]
    if not halted_rows or p is None or not hasattr(p, "u64"):
        return []
    try:
        halted_ogs = _collect_halted_army_ptrs(p, halted_rows)
        if not halted_ogs or not hasattr(g, "order_groups"):
            return []
        og_data = g.order_groups(tag) or {}
        groups = og_data.get("groups") if isinstance(og_data, dict) else og_data
        return _match_executing_groups(groups, halted_ogs)
    except Exception:
        return []


def _build_move_result(rows, province, mode, flags, spread, spread_cap, spread_plan, executing_armies):
    """组装 move_divisions 最终返回字典，附带 AI 计划线告警、分散计划与待生效提示。"""
    sent = [r for r in rows if r.get("sent")]
    moving = sum(1 for r in sent if r.get("moving"))
    out = {
        "ok": all(r.get("ok") for r in rows),
        "province": province,
        "mode": mode,
        "flags": list(flags),
        "spread": bool(spread),
        "ordered": len(rows),
        "accepted": len(sent),
        "moving": moving,
        "divisions": rows,
    }
    if executing_armies:
        out["executing_armies"] = executing_armies
        names_s = ", ".join(str(x.get("name") or x.get("ptr")) for x in executing_armies[:4])
        out["ai_battleplan_warning"] = (
            "已停攻师隶属的集团军 [%s] 仍开启着原版 AI 进攻线执行（executing=true），"
            "游戏原生引擎可能在数日后再次派其撞红泡！建议调用 stop_battleplan(orders_group=...) "
            "或将该军设为 manual 角色彻底止血。" % names_s
        )
    if spread:
        out["max_per_province"] = spread_cap
        out["spread_plan"] = spread_plan
    if sent and not moving:
        out["pending"] = True
        out["note"] = (
            "Run accepted every command. The movement path/province updates on the "
            "next queue tick, which can take 10-30 s at this simulation speed; "
            "re-read hoi4_divisions/hoi4_move_divisions later. If the game is "
            "PAUSED nothing moves."
        )
    return out


def _prepare_move_batch(
    g, divisions, province, orders_group, tag, mode, limit,
    force, spread, max_per_province, cancel_attack,
):
    """校验入参、解析师列表并执行分散规划或单省堆叠上限检查。"""
    explicit_halt_req = (str(mode or "").lower() == "halt") or (cancel_attack is True)
    if province is None:
        if not explicit_halt_req:
            return None, {"ok": False, "error": "province is required"}
    else:
        province = int(province)
    flags = FLAG_SETS.get(mode, FLAG_SETS["move"])
    try:
        divs = _path_hook("_resolve", _resolve)(g, divisions, orders_group, tag)[:limit]
    except ValueError as e:
        return None, {"ok": False, "blocked_by": "invalid_orders_group", "error": str(e)}
    if divisions is None and orders_group is None:
        import divreserve as _dr
        divs, _para = _dr.filter_out(g, divs)
    if not divs:
        return None, {"ok": False, "error": "no divisions to order"}

    target_by_div, spread_plan, spread_cap = None, None, None
    if spread:
        plan_fn = _path_hook("_plan_spread_targets", _plan_spread_targets)
        target_by_div, spread_plan, spread_cap, spread_err = plan_fn(
            g, province, divs, tag=tag, max_per_province=max_per_province, force=force
        )
        if spread_err is not None:
            return None, spread_err
    elif not force and province is not None:
        stk_err = _check_stacking_limit(g, province, divs, tag)
        if stk_err is not None:
            return None, stk_err
    return {
        "province": province,
        "flags": flags,
        "divs": divs,
        "explicit_halt_req": explicit_halt_req,
        "target_by_div": target_by_div,
        "spread_plan": spread_plan,
        "spread_cap": spread_cap,
    }, None


def move_divisions(
    g, divisions=None, province=None, orders_group=None, tag=None,
    mode="move", wait=12.0, limit=60, post=True, force=False,
    spread=False, max_per_province=None, cancel_attack=None,
    safe_route=True,
):
    """命令师向目标省移动/进攻/原地停攻，或以目标省为中心向周边分散部署。

    支持集团军中英文名解析、同省/敌省停攻纠偏、实时逐省控制图寻路、
    多跳穿敌捷径安全中继保护与原生 AI 计划线二次送死诊断。
    """
    batch, err = _prepare_move_batch(
        g, divisions, province, orders_group, tag, mode, limit,
        force, spread, max_per_province, cancel_attack,
    )
    if err is not None:
        return err

    p = g.p
    own = g._inj is None
    if own:
        g.attach()
    rows = []
    ctx = {"adj": None, "ptype": None, "owners": None, "allowed": None}
    opts = {
        "mode": mode,
        "post": post,
        "cancel_attack": cancel_attack,
        "safe_route": safe_route,
    }
    try:
        errbuf = _path_hook("_alloc_errbuf", _alloc_errbuf)(g)
        _path_hook("_reset_errbuf", _reset_errbuf)(p, errbuf)
        for d in batch["divs"]:
            rows.append(_process_single_division_move(g, d, batch, opts, errbuf, ctx))
        if post:
            if own:
                g.detach()
                own = False
            _poll_move_rows(g, rows, batch["province"], wait)
    finally:
        if own:
            g.detach()

    executing_armies = _find_executing_armies_for_halts(g, p, rows, tag)
    return _build_move_result(
        rows, batch["province"], mode, batch["flags"],
        spread, batch["spread_cap"], batch["spread_plan"], executing_armies,
    )
