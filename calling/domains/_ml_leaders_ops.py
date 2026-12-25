# -*- coding: utf-8 -*-
"""将领提拔元帅与指挥点招募军事将领写操作模块（拆分自 military_leaders.py）。"""
from __future__ import annotations

import sys

import legality

from ._shared import CH_KEY, item_name

# 提拔与招募命令相关对象偏移与句柄常量
_PROMOTE_CH_LEADER_OFF = 0xC0
_PROMOTE_RANK_OFF = 0xD7C
_ARMY_LEADER_HANDLE_TYPE = 4713
_LEADER_KEY_OFF = 0x20
_LEADER_NAME_OFF = 0x40

_RANK_LABELS = {
    0: "already a field marshal",
    1: "a corps commander",
    2: "an admiral",
}

# 公开招募类型参数到 (角色名, 引擎 CCreateUnitLeaderCommand +0x2C 枚举, 规范数字类型) 的映射
_RECRUIT_STR_MAP = {
    "general": ("corps_commander", 1, 0),
    "corps_commander": ("corps_commander", 1, 0),
    "field_marshal": ("field_marshal", 0, 1),
    "marshal": ("field_marshal", 0, 1),
    "admiral": ("admiral", 2, 2),
    "navy_leader": ("admiral", 2, 2),
}

_RECRUIT_INT_MAP = {
    0: ("corps_commander", 1),
    1: ("field_marshal", 0),
    2: ("admiral", 2),
}


def execute_promote_general(game, character_key, tag=None):
    """提拔军长为陆军元帅（消耗指挥点，传递 CArmyLeader 4713 类型句柄）。"""
    p = game.p
    ch = _find_character_by_key(game, character_key, tag)
    if ch is None:
        raise KeyError("no such character: %s" % character_key)
    lp = p.u64(ch + _PROMOTE_CH_LEADER_OFF)
    if not lp:
        return {
            "ok": False,
            "error": "%s is not an army leader (no CArmyLeader)" % character_key,
        }
    h = game.handle_of(lp)
    if h["type"] != _ARMY_LEADER_HANDLE_TYPE:
        return {
            "ok": False,
            "error": "beklenen CArmyLeader handle'i (4713), gelen %d" % h["type"],
        }
    rank = p.i32(lp + _PROMOTE_RANK_OFF)
    if rank != 1:
        return {
            "ok": False,
            "rank": rank,
            "error": "only a CORPS COMMANDER can be promoted to field marshal; %s %s"
            % (character_key, _RANK_LABELS.get(rank, "rank %d" % rank)),
        }
    packed = (h["id"] << 32) | (h["type"] & 0xFFFFFFFF)
    res = game.send_command("CPromoteUnitLeaderCommand", {"arg0": packed}, tag)
    return _attach_promote_verification(p, lp, rank, res)


def _find_character_by_key(game, character_key, tag):
    """在本国角色列表中按精确脚本键查找 CCharacter* 指针。"""
    p = game.p
    for ch in game.all_characters(tag):
        if item_name(p, ch + CH_KEY) == character_key:
            return ch
    return None


def _attach_promote_verification(p, lp: int, rank: int, res):
    """提拔发令后回读军衔字段，补充 rank_before / rank_after / promoted / note。"""
    try:
        new_rank = p.i32(lp + _PROMOTE_RANK_OFF)
    except Exception:
        new_rank = None
    if isinstance(res, dict):
        res["rank_before"] = rank
        res["rank_after"] = new_rank
        res["promoted"] = new_rank == 0
        if new_rank == rank:
            res["note"] = (
                "Rank did not change, the game refused. The most likely reason "
                "is insufficient command power, which it rejects silently."
            )
    return res


def _parse_recruit_leader_type(leader_type):
    """解析公开招募类型参数，返回 `(role, engine_type, pub_type, error_dict)`。"""
    if isinstance(leader_type, str):
        key_s = leader_type.strip().lower()
        if key_s in _RECRUIT_STR_MAP:
            role, engine_type, pub_type = _RECRUIT_STR_MAP[key_s]
            return role, engine_type, pub_type, None
        if key_s.isdigit() and int(key_s) in _RECRUIT_INT_MAP:
            pub_type = int(key_s)
            role, engine_type = _RECRUIT_INT_MAP[pub_type]
            return role, engine_type, pub_type, None
        return None, None, None, {
            "ok": False,
            "blocked_by": "invalid_leader_type",
            "error": (
                "unknown leader_type %r (expected 0/general, 1/field_marshal, 2/admiral)"
                % (leader_type,)
            ),
        }
    pub_type = int(leader_type)
    if pub_type not in _RECRUIT_INT_MAP:
        return None, None, None, {
            "ok": False,
            "blocked_by": "invalid_leader_type",
            "error": (
                "leader_type must be 0 (general), 1 (field_marshal), or 2 (admiral), got %r"
                % (leader_type,)
            ),
        }
    role, engine_type = _RECRUIT_INT_MAP[pub_type]
    return role, engine_type, pub_type, None


def _read_country_power(c):
    """容错读取国家当前指挥点（CP）与政治点（PP）。"""
    try:
        cp = c.command_power
    except Exception:
        cp = None
    try:
        pp = round(float(c.political_power), 2)
    except Exception:
        pp = None
    return cp, pp


def _snapshot_recruit_before(game, c):
    """采样招募前的 CP/PP、将领指针集合与角色指针集合，用于发令后验真。"""
    cp_before, pp_before = _read_country_power(c)
    try:
        lp0 = game._country_leader_ptrs(c.tag) if sys.platform == "win32" else {}
        leaders_before = set(lp0.get("army") or []) | set(lp0.get("navy") or [])
    except Exception:
        leaders_before = set()
    try:
        chars_before = set(game.all_characters(c.tag))
    except Exception:
        chars_before = set()
    return {
        "cp": cp_before,
        "pp": pp_before,
        "leaders": leaders_before,
        "chars": chars_before,
    }


def _probe_recruit_can_execute(game, spec: dict, cmd: int):
    """在 Windows 上调用 `CCreateUnitLeaderCommand::CanExecute` 进行只读预检。"""
    try:
        can_exec_rva = spec.get("can_execute")
        if can_exec_rva:
            raw = game.call(
                game.p.base + int(can_exec_rva),
                (cmd, 0),
                absolute=True,
                force=True,
            )
            return bool(raw & 0xFF)
    except Exception:
        return None
    return None


def _free_recruit_cmd(game, cmdwin_mod, cmd: int) -> None:
    """在命令未入队（dry_run / CanExecute 拒签 / 投递未入队）时释放远程命令堆对象。"""
    free_fn = getattr(cmdwin_mod, "free", None)
    if callable(free_fn) and cmd:
        try:
            free_fn(game, cmd)
        except Exception:
            return


def _dispatch_recruit_win(game, c, role, engine_type, pub_type, snap, dry_run):
    """Windows PE 招募通道：构造命令、预检 CanExecute，处理 dry_run/拒绝或投递。"""
    import cmdwin

    spec = cmdwin.spec_of("CCreateUnitLeaderCommand")
    cmd = cmdwin.build_command(
        game,
        "CCreateUnitLeaderCommand",
        {"tag": int(c.tag_id), "leader_type": int(engine_type)},
    )
    can_exec = _probe_recruit_can_execute(game, spec, cmd)
    cp_before, pp_before = snap["cp"], snap["pp"]
    if dry_run:
        _free_recruit_cmd(game, cmdwin, cmd)
        return None, can_exec, {
            "ok": bool(can_exec is not False),
            "dry_run": True,
            "can_execute": can_exec,
            "leader_type": pub_type,
            "role": role,
            "engine_type_code": engine_type,
            "command_power_before": cp_before,
            "pp_before": pp_before,
            "cmd": hex(cmd),
        }
    if can_exec is False:
        _free_recruit_cmd(game, cmdwin, cmd)
        return None, False, {
            "ok": False,
            "verified": False,
            "blocked_by": "can_execute_refused",
            "can_execute": False,
            "leader_type": pub_type,
            "role": role,
            "engine_type_code": engine_type,
            "command_power_before": cp_before,
            "pp_before": pp_before,
            "cmd": hex(cmd),
            "error": (
                "engine CanExecute refused CCreateUnitLeaderCommand "
                "(command_power=%s; recruiting a leader requires sufficient command power)"
                % cp_before
            ),
        }
    try:
        res = cmdwin.post_drained(game, cmd, seconds=1.5)
    except Exception:
        _free_recruit_cmd(game, cmdwin, cmd)
        raise
    res = dict(res) if isinstance(res, dict) else {"raw": res}
    if not res.get("posted"):
        _free_recruit_cmd(game, cmdwin, cmd)
    res["cmd"] = hex(cmd)
    game._settle(0.2)
    return res, can_exec, None


def _dispatch_recruit_other(game, c, tag, role, engine_type, pub_type, dry_run):
    """非 Windows 平台的招募命令分派路径。"""
    if dry_run:
        return None, None, {
            "ok": True,
            "dry_run": True,
            "leader_type": pub_type,
            "role": role,
            "engine_type_code": engine_type,
        }
    res = game.send_command(
        "CCreateUnitLeaderCommand",
        {"tag": int(c.tag_id), "leader_type": int(engine_type)},
        tag,
    )
    game._settle(0.35)
    return res, None, None


def _empty_detected_leader():
    """返回空的新招募将领探查结果模板。"""
    return {
        "new_ptr": None,
        "new_char_ptr": None,
        "leader_key": None,
        "leader_name": None,
        "new_rank": None,
        "new_stats": None,
    }


def _read_army_leader_rank_stats(game, leader_ptr: int):
    """读取新招募陆军将领的军衔与四维属性，读取失败时返回 `(None, None)`。"""
    p = game.p
    try:
        rank = legality.RANKS.get(p.i32(leader_ptr + legality.AL_RANK))
        stats = {
            "attack": p.i32(leader_ptr + game.AL_ATTACK),
            "defense": p.i32(leader_ptr + game.AL_DEFENSE),
            "planning": p.i32(leader_ptr + game.AL_PLANNING),
            "logistics": p.i32(leader_ptr + game.AL_LOGISTICS),
        }
        return rank, stats
    except Exception:
        return None, None


def _detect_new_leader_win(game, c, leaders_before: set):
    """Windows 下通过 `CCountryCharacters+0x70/+0x88` 差集捕获新招募将领。"""
    info = _empty_detected_leader()
    if sys.platform != "win32":
        return info
    try:
        lp1 = game._country_leader_ptrs(c.tag)
        new_army = [x for x in (lp1.get("army") or []) if x not in leaders_before]
        new_navy = [x for x in (lp1.get("navy") or []) if x not in leaders_before]
    except Exception:
        return info
    if new_army:
        new_ptr = new_army[-1]
        key = item_name(game.p, new_ptr + _LEADER_KEY_OFF) or None
        rank, stats = _read_army_leader_rank_stats(game, new_ptr)
        info.update(
            new_ptr=new_ptr,
            leader_key=key,
            leader_name=item_name(game.p, new_ptr + _LEADER_NAME_OFF) or key,
            new_rank=rank,
            new_stats=stats,
        )
    elif new_navy:
        new_ptr = new_navy[-1]
        key = item_name(game.p, new_ptr + _LEADER_KEY_OFF) or None
        info.update(
            new_ptr=new_ptr,
            leader_key=key,
            leader_name=item_name(game.p, new_ptr + _LEADER_NAME_OFF) or key,
            new_rank="admiral",
        )
    return info


def _read_char_leader_rank(game, char_ptr: int):
    """尝试从新角色对象读取关联将领指针与军衔，异常时尽量保留已读指针。"""
    new_ptr = None
    try:
        lp = game.p.u64(char_ptr + game.CH_ARMY_LEADER)
        if lp:
            new_ptr = lp
            return new_ptr, legality.RANKS.get(game.p.i32(lp + legality.AL_RANK))
    except Exception:
        return new_ptr, None
    return None, None


def _detect_new_leader_from_chars(game, c, chars_before: set):
    """将领指针差集未命中时，回退对比 `all_characters` 差集提取新角色与将领信息。"""
    info = _empty_detected_leader()
    try:
        new_list = [ch for ch in game.all_characters(c.tag) if ch not in chars_before]
    except Exception:
        return info
    if not new_list:
        return info
    new_char_ptr = new_list[-1]
    try:
        leader_key = item_name(game.p, new_char_ptr + CH_KEY) or None
    except Exception:
        leader_key = None
    try:
        k2, nm2 = game._extract_char_key_and_name(new_char_ptr)
        leader_key = leader_key or k2
        leader_name = nm2 or leader_key
    except Exception:
        leader_name = leader_key
    new_ptr, new_rank = _read_char_leader_rank(game, new_char_ptr)
    info.update(
        new_ptr=new_ptr,
        new_char_ptr=new_char_ptr,
        leader_key=leader_key,
        leader_name=leader_name,
        new_rank=new_rank,
    )
    return info


def _calc_spent(before_val, after_val):
    """计算发令前后资源消耗差额（若任一侧不可读返回 None）。"""
    if before_val is None or after_val is None:
        return None
    return round(max(0.0, float(before_val) - float(after_val)), 2)


def execute_recruit_unit_leader(game, leader_type=0, tag=None, dry_run=False):
    """招募陆/海军军事将领（消耗指挥点），发令前预检 CanExecute，发令后强验真。"""
    role, engine_type, pub_type, err = _parse_recruit_leader_type(leader_type)
    if err is not None:
        return err
    c = game._c(tag)
    snap = _snapshot_recruit_before(game, c)
    if sys.platform == "win32":
        res, can_exec, early = _dispatch_recruit_win(
            game, c, role, engine_type, pub_type, snap, dry_run
        )
    else:
        res, can_exec, early = _dispatch_recruit_other(
            game, c, tag, role, engine_type, pub_type, dry_run
        )
    if early is not None:
        return early

    cp_after, pp_after = _read_country_power(c)
    cp_spent = _calc_spent(snap["cp"], cp_after)
    pp_spent = _calc_spent(snap["pp"], pp_after)

    det = _detect_new_leader_win(game, c, snap["leaders"])
    if det["new_ptr"] is None:
        det = _detect_new_leader_from_chars(game, c, snap["chars"])

    out = dict(res) if isinstance(res, dict) else {"raw": res}
    verified = bool(
        det["new_ptr"] is not None
        or det["new_char_ptr"] is not None
        or (cp_spent is not None and cp_spent > 0.0)
        or (pp_spent is not None and pp_spent > 0.0)
    )
    out.update({
        "ok": verified,
        "verified": verified,
        "can_execute": can_exec,
        "leader_type": pub_type,
        "role": role,
        "engine_type_code": engine_type,
        "command_power_before": snap["cp"],
        "command_power_after": cp_after,
        "command_power_spent": cp_spent,
        "pp_before": snap["pp"],
        "pp_after": pp_after,
        "pp_spent": pp_spent,
        "leader_ptr": hex(det["new_ptr"]) if det["new_ptr"] else None,
        "character_ptr": hex(det["new_char_ptr"]) if det["new_char_ptr"] else None,
        "leader_key": det["leader_key"],
        "leader_name": det["leader_name"],
        "leader_rank": det["new_rank"],
        "stats": det["new_stats"],
    })
    if not verified:
        out["blocked_by"] = out.get("blocked_by") or "no_effect_observed"
        out["error"] = (
            "command posted but neither character count nor command_power changed "
            "(command_power=%s)" % cp_after
        )
    return out
