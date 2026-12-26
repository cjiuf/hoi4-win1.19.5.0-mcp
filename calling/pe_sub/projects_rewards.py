"""特别工程原型奖励（Prototype Rewards）只读解析与 token 校验辅助模块。

PE 1.19.5.0 反汇编（`CPrototypeRewardOptionCommand::can_execute = 0x1F6BC10`,
`execute = 0x1F6B540`, `proj_find_reward = 0x4B4B00`, `proj_find_reward_opt = 0x4B4BA0`）
与活档实证：
  - `CProject + 0x20` -> `CProjectDefinition*`
  - `CProject + 0x60` -> 关联实验设施句柄（非零且 `fac+0x54 != 0` 时方可选择奖励）
  - `CProject + 0x1BC` -> 完成标志 byte（1=已完成）
  - `CProjectDefinition + 0x358` -> `CPdxArray<{CPrototypeReward*, ...}>`（`stride=0x10`, `count=+0x364`）
  - `CPrototypeReward + 0x08` -> `i32 reward_id` (token ID)
  - `CPrototypeReward + 0xC0` -> MSVC `std::string` 脚本键名
  - `CPrototypeReward + 0x108` -> `CPdxArray<SRewardOption>`（`stride=0x270`, `count=+0x114`）
  - `SRewardOption + 0x08` -> `i32 option_token_id`（`CPrototypeRewardOptionCommand + 0x34`）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

INVALID_REWARD_TOKEN = 0x4C17
PROJ_DEF_OFF = 0x20
PROJ_FAC_HANDLE_OFF = 0x60
PROJ_COMPLETED_BYTE_OFF = 0x1BC
DEF_REWARDS_ARR_OFF = 0x358
REWARD_ENTRY_STRIDE = 0x10
REWARD_ID_OFF = 0x08
REWARD_KEY_OFF = 0xC0
REWARD_OPTS_ARR_OFF = 0x108
OPT_ENTRY_STRIDE = 0x270
OPT_TOKEN_ID_OFF = 0x08


def _heap_ptr(addr: int) -> bool:
    return 0x10000 < int(addr or 0) < 0x7F0000000000


def _read_msvc_str(p: Any, addr: int) -> str:
    try:
        n = int(p.u64(addr + 0x10))
        cap = int(p.u64(addr + 0x18))
        if not (0 < n <= cap < 256 and cap >= 15):
            return ""
        raw = p.read(addr, n) if cap <= 15 else p.read(int(p.u64(addr)), n)
        return raw.decode("utf-8", "replace")
    except Exception:
        return ""


def read_project_prototype_rewards(p: Any, project_ptr: int) -> Dict[str, Any]:
    """0 注入读取指定 `CProject` 实例关联的全部原型奖励定义及选项 `token_id`。"""
    if p is None or not _heap_ptr(project_ptr):
        return {"facility_handle": 0, "completed": False, "rewards": []}
    try:
        fac_h = int(p.u64(project_ptr + PROJ_FAC_HANDLE_OFF) or 0)
        completed = bool(p.read(project_ptr + PROJ_COMPLETED_BYTE_OFF, 1)[0])
        tpl = int(p.u64(project_ptr + PROJ_DEF_OFF) or 0)
    except Exception:
        return {"facility_handle": 0, "completed": False, "rewards": []}

    rewards: List[Dict[str, Any]] = []
    if _heap_ptr(tpl):
        try:
            r_data = int(p.u64(tpl + DEF_REWARDS_ARR_OFF) or 0)
            r_cnt = int(p.i32(tpl + DEF_REWARDS_ARR_OFF + 0x0C))
            if _heap_ptr(r_data) and 0 < r_cnt <= 64:
                for i in range(r_cnt):
                    rp = int(p.u64(r_data + i * REWARD_ENTRY_STRIDE) or 0)
                    if not _heap_ptr(rp):
                        continue
                    rid = int(p.i32(rp + REWARD_ID_OFF))
                    rkey = _read_msvc_str(p, rp + REWARD_KEY_OFF)
                    o_data = int(p.u64(rp + REWARD_OPTS_ARR_OFF) or 0)
                    o_cnt = int(p.i32(rp + REWARD_OPTS_ARR_OFF + 0x0C))
                    opts: List[int] = []
                    if _heap_ptr(o_data) and 0 < o_cnt <= 16:
                        for oi in range(o_cnt):
                            opts.append(int(p.i32(o_data + oi * OPT_ENTRY_STRIDE + OPT_TOKEN_ID_OFF)))
                    rewards.append({
                        "reward_id": rid,
                        "key": rkey or None,
                        "option_token_ids": opts,
                    })
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            rewards = []
    return {
        "facility_handle": [fac_h & 0xFFFFFFFF, (fac_h >> 32) & 0xFFFFFFFF] if fac_h else None,
        "completed": completed,
        "rewards": rewards,
    }


def resolve_option_token_id(
    reward_id: int,
    option_token_id: Optional[int],
    option_index: Optional[int] = None,
    rewards: Optional[List[Dict[str, Any]]] = None,
) -> Optional[int]:
    """解析 `CPrototypeRewardOptionCommand+0x34` 的真实 `option_token_id`。

    若显式传入 `option_token_id`（非 None 且非无效 token），优先直接使用；
    若仅传旧字段 `option_index`：当数值像 token（>= 100）时视作 token ID 兼容，
    否则结合 `rewards` 列表按索引映射到真实 `option_token_id`。
    """
    cand = option_token_id if option_token_id is not None else option_index
    if cand is None:
        if rewards:
            for rw in rewards:
                if int(rw.get("reward_id") or 0) == int(reward_id):
                    opts = rw.get("option_token_ids") or []
                    if opts:
                        return int(opts[0])
        return None
    val = int(cand)
    if val == INVALID_REWARD_TOKEN:
        return None
    if option_token_id is not None or val >= 100:
        return val
    if rewards and val >= 0:
        for rw in rewards:
            if int(rw.get("reward_id") or 0) == int(reward_id):
                opts = rw.get("option_token_ids") or []
                if 0 <= val < len(opts):
                    return int(opts[val])
                return None
    return None


def find_project_ptr_by_handle(
    p: Any,
    ps_ptr: int,
    pool_off: int,
    items_off: int,
    item_stride: int,
    item_handle_off: int,
    packed_handle: int,
) -> int:
    """在 `CProgramStatus -> CProjectPool` 数组中按打包句柄查找对应 `CProject*`。"""
    if p is None or not _heap_ptr(ps_ptr) or not packed_handle:
        return 0
    try:
        pool = int(p.u64(ps_ptr + pool_off) or 0)
        if not _heap_ptr(pool):
            return 0
        p_data = int(p.u64(pool + items_off) or 0)
        p_cap = int(p.i32(pool + items_off + 8))
        p_cnt = int(p.i32(pool + items_off + 0x0C))
        if not (_heap_ptr(p_data) and 0 < p_cnt <= max(p_cap, p_cnt) <= 512):
            return 0
        for i in range(p_cnt):
            ip = p_data + i * item_stride
            if int(p.u64(ip + item_handle_off) or 0) == int(packed_handle):
                return ip
    except (OSError, ValueError, TypeError):
        return 0
    return 0


def enrich_project_entry(p: Any, project_ptr: int, entry: Dict[str, Any]) -> Dict[str, Any]:
    """为工程条目附加原型奖励定义与完成状态（0 注入只读，不破坏已有字段）。"""
    info = read_project_prototype_rewards(p, project_ptr)
    if info.get("completed"):
        entry["completed"] = True
    if info.get("facility_handle"):
        entry["facility_handle"] = info["facility_handle"]
    if info.get("rewards"):
        entry["prototype_rewards"] = info["rewards"]
    return entry


def lookup_rewards_for_project(
    g: Any,
    co_ptr: int,
    packed_handle: int,
    co_ps_off: int,
    ps_pool_off: int,
    pool_items_off: int,
    item_stride: int,
    item_handle_off: int,
) -> List[Dict[str, Any]]:
    """根据国家指针与工程句柄安全读取该工程的原型奖励列表（离线或失败时返回空表）。"""
    p = getattr(g, "p", None)
    if p is None or not co_ptr:
        return []
    try:
        ps = int(p.u64(co_ptr + co_ps_off) or 0)
    except (OSError, ValueError, TypeError):
        return []
    proj_ptr = find_project_ptr_by_handle(
        p, ps, ps_pool_off, pool_items_off, item_stride, item_handle_off, packed_handle,
    )
    if not proj_ptr:
        return []
    return list(read_project_prototype_rewards(p, proj_ptr).get("rewards") or ())
