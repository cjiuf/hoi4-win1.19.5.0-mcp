# -*- coding: utf-8 -*-
"""角色、顾问池、将领/元帅查询、提拔招募及省份指针查询领域 Mixin（门面）。

底层按职责拆解为 2 个无环子模块：
  - `_ml_leaders_read.py`：角色/顾问/将领静态与动态槽读取、扫描过滤及省份指针查询；
  - `_ml_leaders_ops.py`：提拔元帅（`promote_general`）与指挥点招募将领（`recruit_unit_leader`）。
"""
from __future__ import annotations

import struct
import sys

import legality
import offsets as O

from ._ml_leaders_ops import (
    execute_promote_general,
    execute_recruit_unit_leader,
)
from ._ml_leaders_read import (
    extract_char_key_and_name,
    find_army_leader_ptr,
    list_characters,
    lookup_advisor,
    read_advisor_pool,
    read_all_characters,
    read_available_generals,
    read_country_characters,
    read_country_leader_ptrs,
    read_generals,
    read_province_ptr,
    scan_vtable_objects,
)
from ._shared import CH_KEY, CH_NAME, _arr, item_name


class MilitaryLeadersMixin:
    """角色、顾问池、将领/元帅查询、提拔招募及省份指针查询领域 Mixin。"""

    VT_ARMY_LEADER = 0x43D5890   # 11CArmyLeader vtable, 1.19.4.1 (rtti_index.csv)
    VT_ADVISOR = 0x4349AD8       # 8CAdvisor vtable, 1.19.4.1 (rtti.pkl)
    VT_CCHARACTER = 0x4349390    # 10CCharacter vtable, 1.19.4.1 (rtti.pkl)

    G_PROVINCE_MANAGER = 0x459E9F0  # global -> manager singleton (vtable+0x50 = GetProvince(id))
    VT_PROVINCE_MGR = 0x50          # slot offset inside the manager vtable

    CH_ARMY_LEADER = 0xA8   # CArmyLeader*, set for generals and admirals (1.19.5; was 0xC0)
    # 1.19.5 中 CArmyLeader 四维技能位于 +0xF58/+0xF68/+0xF78/+0xF88
    AL_SKILL = 0x28
    AL_ATTACK = 0xF58
    AL_DEFENSE = 0xF68
    AL_PLANNING = 0xF78
    AL_LOGISTICS = 0xF88

    def _extract_char_key_and_name(self, ch: int):
        """读取 CCharacter 的 `(key, name)`，兼容 1.19.x 字段偏移变动。"""
        return extract_char_key_and_name(self, ch)

    def _find_army_leader_ptr(self, ch: int) -> int:
        """在 CCharacter 内部按句柄类型扫描定位 CArmyLeader* 指针。"""
        return find_army_leader_ptr(self, ch)

    def _advisor_pool(self):
        """获取当前进程的 `{character_key: CAdvisor*}` 缓存池。"""
        return read_advisor_pool(self)

    def find_advisor(self, key, tag=None):
        """按角色 key、理念 token 或裸名查找对应 CAdvisor* 指针。"""
        return lookup_advisor(self, key, tag=tag)

    def _find_advisor_ptr(self, ch: int) -> int:
        """保留兼容桩：CAdvisor 不存储在 CCharacter 对象内部。"""
        _ = ch
        return 0

    def province_ptr(self, province_id):
        """纯内存查表获取指定省份 ID 对应的 CProvince* 指针。"""
        return read_province_ptr(self, province_id)

    def _scan_vtable(self, vt_off):
        """按 PID 缓存扫描可写堆中首字匹配 `va(vt_off)` 的全部活对象。"""
        return scan_vtable_objects(self, vt_off)

    def characters(self, tag=None, limit=5000):
        """获取本国全部角色列表（将领、海军上将、顾问与国家领袖）。"""
        return list_characters(self, tag=tag, limit=limit)

    def _character_manager(self):
        """从 ObjectIndex 获取 CCharacterManager 单例指针。"""
        return self.oi.singleton("CCharacterManager")

    def _country_leader_ptrs(self, tag=None):
        """PE 1.19.5.0 上直读 CCountryCharacters+0x70/+0x88 本国全量陆/海军将领指针。"""
        return read_country_leader_ptrs(self, tag=tag)

    def all_characters(self, tag=None):
        """读取本国全部 CCharacter* 指针列表（Windows 直读国家分桶数组）。"""
        return read_all_characters(self, tag=tag)

    def generals(self, tag=None):
        """查询本国陆/海军将领列表、四维技能、军衔与当前可用状态。"""
        return read_generals(self, tag=tag)

    def available_generals(self, tag=None, rank=None):
        """筛选当前可任命的将领，支持按军衔过滤并按四维总和降序排列。"""
        return read_available_generals(self, tag=tag, rank=rank)

    def country_characters(self, tag=None):
        """返回本国全部角色及其是否为军事将领的标记列表。"""
        return read_country_characters(self, tag=tag)

    def promote_general(self, character_key, tag=None):
        """将陆军军长提拔为陆军元帅（消耗指挥点，传递 4713 类型 CArmyLeader 句柄）。"""
        return execute_promote_general(self, character_key, tag=tag)

    def recruit_unit_leader(self, leader_type=0, tag=None, dry_run=False):
        """招募陆/海军军事将领（消耗指挥点），发令前实调 CanExecute 并在发令后验真。"""
        return execute_recruit_unit_leader(
            self, leader_type=leader_type, tag=tag, dry_run=dry_run
        )


__all__ = [
    "MilitaryLeadersMixin",
    "O",
    "legality",
    "struct",
    "sys",
    "CH_KEY",
    "CH_NAME",
    "item_name",
]

# 保留向后兼容的私有重导出，避免静态检查误报未使用导入
_PRIVATE_EXPORTS = (_arr,)
