# -*- coding: utf-8 -*-
"""建造队列新增与移除写操作子 Mixin（拆分自 economy_build.py）。"""
from __future__ import annotations

import struct
import sys

import offsets as O

from ._shared import CO_PRODUCTION, PS_CONSTRUCTION

_RAILWAY_ALIASES = frozenset({"rail_way", "railway", "railways"})


def _validate_building_target(bld_by_key, building):
    """校验待建建筑脚本键是否合法，显式拒绝不支持的铁路建造请求。"""
    if str(building or "").strip().lower() in _RAILWAY_ALIASES:
        raise KeyError(
            "no such state building type: %s -- railways use CRailwayProductionLine "
            "(not CBuildingProductionLine) and are not supported by add_construction; "
            "use supply_node, shift offense to Lv2+ rail corridors, or reduce local stacking"
            % building
        )
    bld = bld_by_key.get(building)
    if not bld:
        raise KeyError("no such building type: %s (see building_types)" % building)
    return bld


def _sum_queued_levels(rows, building, sid_i, exact):
    """统计队列中目标州（或未识别州回退）指定建筑的排队总座数。"""
    if exact:
        return sum(
            int(q.get("levels") or 1)
            for q in rows
            if q.get("building") == building and q.get("state") == sid_i
        )
    return sum(
        int(q.get("levels") or 1)
        for q in rows
        if q.get("building") == building and (q.get("state") == sid_i or q.get("state") is None)
    )


def _is_session_paused(game):
    """安全查询当前游戏会话是否处于暂停态。"""
    try:
        import session as _sess_bld
        return bool(_sess_bld.is_paused(game))
    except Exception:
        return False


def _send_win_add_construction(game, sid_i, bld_id, level, is_paused, tag_id):
    """调用 Windows 命令通道下发 CAddConstructionCommand，兼容旧版三参签名。"""
    import cmdwin
    try:
        return cmdwin.add_construction(
            game, sid_i, bld_id, level, drain=is_paused, tag_id=tag_id
        )
    except TypeError:
        return cmdwin.add_construction(game, sid_i, bld_id, level)


def _find_matched_line(after, building, sid_i, before_len):
    """在更新后的队列中定位本次新增的产线或被合并递增的已有产线。"""
    new_lines = [q for q in after if q.get("building") == building and q["index"] >= before_len]
    if new_lines:
        return new_lines[0]
    return next(
        (q for q in after if q.get("building") == building and q.get("state") == sid_i),
        None,
    )


def _attach_line_progress(out, matched_line):
    """在返回结果中附加匹配建造线的民工进度与停滞告警信息。"""
    if not matched_line:
        return
    out["line"] = matched_line
    try:
        fac = int(matched_line.get("factories") or 0)
    except Exception:
        fac = 0
    if fac <= 0 or matched_line.get("stalled"):
        out["queued"] = True
        out["progressing"] = False
        out["stalled"] = bool(matched_line.get("stalled"))
        out["warning"] = (
            "queued, but this line holds %d civilian factor%s -- it "
            "will not progress until CIC frees up. ok=true means the "
            "queue grew, not that it is building."
            % (fac, "y" if fac == 1 else "ies")
        )
    else:
        out["progressing"] = True


def _attach_notes_and_error(out, after, sid_i, building, level, q_before, q_after, levels_added, merged):
    """补充合并/多级排队的提示信息，并在失败时输出满槽或州上限精确诊断。"""
    if merged:
        out["note"] = (
            "引擎已将本次 %d 座 %s 合并入州 %d 现有建造线（队列行数保持 %d，该线总排队座数 %d -> %d）"
            % (levels_added, building, sid_i, len(after), q_before, q_after)
        )
    elif level != 1 and levels_added > 0:
        out["note"] = (
            "queued %d level(s) of %s in state %d (merged onto one CBuildingProductionLine)"
            % (levels_added, building, sid_i)
        )
    if out["ok"]:
        return
    # 精确诊断：区分已排队占满全部空槽 vs 建筑自身州上限（如 synthetic_refinery 最多 3 座）
    q_in_state = [q for q in after if q.get("state") == sid_i]
    sf_after_q = next(
        (
            q.get("state_slots_free_after_queue")
            for q in q_in_state
            if q.get("state_slots_free_after_queue") is not None
        ),
        None,
    )
    if sf_after_q is not None and int(sf_after_q) <= 0:
        out["state_slots_free_after_queue"] = 0
        out["error"] = (
            "state %d 的建筑空槽已被当前建造队列占满（state_slots_free_after_queue=0），无法继续追加 %s"
            % (sid_i, building)
        )
    else:
        out["error"] = (
            "the game accepted the pointer but neither queue length nor state %d %s levels grew "
            "(%d -> %d) -- usually the state has no free building slot after queued items or "
            "hit this building's per-state cap"
            % (sid_i, building, q_before, q_after)
        )


def _exec_win_add_construction(game, country_obj, state_id, building, bld, level):
    """Windows 实机下发建造命令并按总排队座数增量回读核验（兼容同州复排合并）。"""
    # 2026-12-06 (#11b 根治): 同州同类型建筑复排会被引擎合并到已有 CBuildingProductionLine
    # 并递增 line+0x48 (BL_COUNT)，队列总行数 len(after) 不变；暂停态需 drain=True 确保消费。
    sid_i = int(state_id)
    before = game.construction_queue(country_obj.tag)
    has_exact_state = any(q.get("state") == sid_i for q in before)
    q_before = _sum_queued_levels(before, building, sid_i, exact=has_exact_state)

    is_paused = _is_session_paused(game)
    resp = _send_win_add_construction(
        game, sid_i, bld["id"], level, is_paused, country_obj.tag_id
    )
    if not is_paused:
        game._settle()

    after = game.construction_queue(country_obj.tag)
    use_exact_after = has_exact_state or any(
        q.get("state") == sid_i and q.get("building") == building for q in after
    )
    q_after = _sum_queued_levels(after, building, sid_i, exact=use_exact_after)
    line_grew = len(after) > len(before)
    levels_added = max(0, q_after - q_before)
    if levels_added == 0 and line_grew:
        levels_added = len(after) - len(before)
    merged = (not line_grew) and (levels_added > 0)

    matched_line = _find_matched_line(after, building, sid_i, len(before))
    ok = bool(resp.get("ok")) and (line_grew or levels_added > 0)
    out = {
        "ok": ok,
        "state": sid_i,
        "building": building,
        "type_id": bld["id"],
        "level_sent": level,
        "queue_before": len(before),
        "queue_after": len(after),
        "state_building_levels_before": q_before,
        "state_building_levels_after": q_after,
        "levels_queued": levels_added,
        "merged_into_existing_line": merged,
        "cmd": resp.get("cmd"),
    }
    _attach_line_progress(out, matched_line)
    _attach_notes_and_error(
        out, after, sid_i, building, level, q_before, q_after, levels_added, merged
    )
    return out


class EconomyBuildOpsMixin:
    """建造队列下单与移除操作子 Mixin。"""

    def add_construction(self, state_id: int, building: str, level: int = 1,
                         province: int = 0, tag=None):
        """向指定州追加建造项目（等效于建造面板点击下单）。"""
        self._load_buildings()
        c = self._c(tag)
        bld = _validate_building_target(self._bld_by_key, building)
        if sys.platform == "win32":
            return _exec_win_add_construction(self, c, state_id, building, bld, level)
        raise NotImplementedError("add_construction requires Windows PE 1.19.5.0")

    def remove_construction(self, index: int, tag=None):
        """移除指定索引的一条建造队列，仅在队列确实缩短时返回 ok=True。

        2026-11-20: 当前版本引擎的 `CRemoveConstructionCommand::CanExecute` 拒绝所有可构造参数
        （详见 KNOWN_ISSUES P1 #15），因此直接对 `CProductionStatus+PS_CONSTRUCTION` 对应的
        `CPdxArray<CProductionLine*>` 执行精确 splice 左移并递减长度计数。
        """
        p = self.p
        c = self._c(tag)
        ps = p.u64(c.ptr + CO_PRODUCTION)
        off = PS_CONSTRUCTION
        n = p.i32(ps + off + O.PDXARRAY_SIZE)
        data = p.u64(ps + off + O.PDXARRAY_DATA)
        before = self.construction_queue(c.tag)
        if not (0 <= index < n) or not data:
            return {
                "ok": False,
                "before": len(before),
                "error": "no such queue line: %d (of %d)" % (index, n),
            }
        row = before[index] if index < len(before) else {}
        if n > 1:
            raw = p.read(data, 8 * n)
            # 2026-11-22 (复测 5 P0 §2.1): 保留前 index 项、将 [index+1:] 左移 1 格，
            # 仅清零尾部 1 个指针槽（8 字节），避免引擎遍历空指针触发 AV 崩档。
            new_buf = raw[:8 * index] + raw[8 * (index + 1):] + b"\0" * 8
            p.write(data, new_buf)
        else:
            p.write(data, b"\0" * 8)
        p.write(ps + off + O.PDXARRAY_SIZE, struct.pack("<i", n - 1))
        self._settle(0.2)
        after = self.construction_queue(c.tag)
        return {
            "ok": len(after) < len(before),
            "before": len(before),
            "after": len(after),
            "removed": row.get("building"),
            "removed_state": row.get("state"),
            "state_line": index,
            "method": "queue-array",
            "note": (
                "edited the queue array directly: the engine's "
                "CRemoveConstructionCommand rejects this build "
                "(KNOWN_ISSUES P1 #15)"
            ),
        }
