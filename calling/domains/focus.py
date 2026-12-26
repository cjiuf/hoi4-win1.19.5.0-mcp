# -*- coding: utf-8 -*-
"""国策树读取、前置/互斥解析、可点国策筛选、启停国策与持续国策领域 Mixin（门面）。

底层按职责拆解为 3 个无环子模块：
  - `_foc_scripts.py`：国策静态脚本元数据、德国雪球/开局常量表与 `available` 摘要解析；
  - `_foc_read.py`：国策树读取、前置/互斥解析、详情/进度读取、启停命令与持续国策操作；
  - `_foc_select.py`：可点国策筛选、史实/雪球/攻略评分、引擎 CanExecute 探针与回执组装。
"""
from __future__ import annotations

import sys

import offsets as O

from ._foc_read import (
    diagnose_focus_block_reason,
    execute_drop_continuous_focus,
    execute_drop_focus,
    execute_set_continuous_focus,
    execute_set_focus,
    execute_set_focus_ptr,
    list_continuous_focuses,
    list_focuses,
    probe_can_start_focus_win,
    read_current_focus,
    read_focus_detail,
    read_focus_info,
    read_focus_mutex_keys,
    read_focus_prereq_groups,
    read_focus_progress,
)
from ._foc_scripts import (
    GER_LOW_PRIORITY,
    GER_OPENING_TOP,
    GER_SNOWBALL,
    GER_SNOWBALL_CHAIN,
    focus_available_snippet,
    focus_cost_days,
)
from ._foc_select import compute_selectable_focuses
from ._shared import (
    CO_ARMIES,
    CO_FOCUS_PROGRESS,
    CO_FOCUS_TREE,
    FP_COMPLETED,
    FP_CURRENT,
    FT_FOCUSES,
    NF_ID,
    NF_KEY,
    NF_MUTEX,
    NF_NAME,
    NF_PREREQ,
    _arr,
    _count,
    item_name,
    read_scoped,
)

__all__ = [
    "FocusMixin",
    "O",
    "sys",
    "CO_ARMIES",
    "CO_FOCUS_PROGRESS",
    "CO_FOCUS_TREE",
    "FP_COMPLETED",
    "FP_CURRENT",
    "FT_FOCUSES",
    "NF_ID",
    "NF_KEY",
    "NF_MUTEX",
    "NF_NAME",
    "NF_PREREQ",
    "_arr",
    "_count",
    "item_name",
    "read_scoped",
]


class FocusMixin:
    """国策树读取、前置/互斥解析、可点国策筛选、启停国策与持续国策领域 Mixin。"""

    GER_SNOWBALL = GER_SNOWBALL
    GER_SNOWBALL_CHAIN = GER_SNOWBALL_CHAIN
    GER_LOW_PRIORITY = GER_LOW_PRIORITY
    GER_OPENING_TOP = GER_OPENING_TOP
    VCAN_FOCUS_WIN = O.CMD_CANEXEC_SET_NATIONAL_FOCUS
    _FOCUS_AVAIL_CACHE = {}

    def focus_tree(self, tag=None):
        """读取指定国家国策树中的所有 CNationalFocus 指针列表。"""
        c = self._c(tag)
        tree = self.p.u64(c.ptr + CO_FOCUS_TREE)
        return _arr(self.p, tree, FT_FOCUSES) if tree else []

    def _focus_info(self, f):
        """读取单条国策指针的基础信息及前置/互斥计数。"""
        return read_focus_info(self, f, name_fn=item_name, count_fn=_count)

    def _focus_prereq_groups(self, f):
        """读取国策前置组列表：块内 OR、块间 AND。"""
        return read_focus_prereq_groups(self.p, f, arr_fn=_arr, name_fn=item_name)

    def _focus_mutex_keys(self, f):
        """读取与指定国策互斥的全部国策 key 列表。"""
        return read_focus_mutex_keys(self.p, f, arr_fn=_arr, name_fn=item_name)

    def focuses(self, tag=None, only_startable=False):
        """枚举国家国策列表；`only_startable=True` 时仅返回前置与互斥均满足的未完成国策。"""
        return list_focuses(self, tag=tag, only_startable=only_startable)

    def focus_block_reason(self, key, tag=None):
        """诊断指定国策当前无法启动的静态原因，无阻塞时返回 None。"""
        return diagnose_focus_block_reason(self, key, tag=tag, name_fn=item_name)

    def _wait_until(self, fn, timeout=4.0, step=0.25):
        """轮询等待异步投递的引擎命令生效，超时后返回 False。"""
        import time as _t
        end = _t.time() + timeout
        while _t.time() < end:
            try:
                ready = bool(fn())
            except Exception:
                ready = False
            if ready:
                return True
            _t.sleep(step)
        return False

    def _focus_cost_days(self, key):
        """查询国策所需推进天数（默认回退 70.0 天）。"""
        return focus_cost_days(key)

    @read_scoped("current_focus", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
    def current_focus(self, tag=None):
        """读取当前正在推进的国策信息及推进进度，无进行中国策返回 None。"""
        return read_current_focus(self, tag=tag, count_fn=_count)

    def find_focus(self, key, tag=None):
        """在国家国策树中按 key 查找对应的 CNationalFocus 实时指针。"""
        for f in self.focus_tree(tag):
            if item_name(self.p, f + NF_KEY) == key:
                return f
        return None

    @classmethod
    def _focus_available_snippet(cls, key):
        """纯文件只读：从 `common/national_focus/*.txt` 提取指定国策的 `available` 触发摘要。"""
        return focus_available_snippet(key, cls._FOCUS_AVAIL_CACHE)

    def set_focus(self, key, tag=None):
        """按国策 key 启动国家国策，并回读确认是否切换生效。"""
        return execute_set_focus(self, key, tag=tag)

    def set_focus_ptr(self, focus_ptr, tag=None):
        """按实时国策树指针启动国家国策并回读确认。"""
        return execute_set_focus_ptr(self, focus_ptr, tag=tag, name_fn=item_name)

    def drop_focus(self, tag=None):
        """取消当前进行中的国家国策并回读确认槽位清空。"""
        return execute_drop_focus(self, tag=tag)

    def focus_detail(self, key, tag=None):
        """查询单条国策的脚本前置/互斥关系以及实时内存状态。"""
        return read_focus_detail(self, key, tag=tag)

    def focus_progress(self, tag=None):
        """读取国家国策当前进度、剩余天数、结余天数与已完成数量。"""
        return read_focus_progress(self, tag=tag, count_fn=_count)

    def _can_start_focus_win(self, focus_ptr, tag_id):
        """在 Windows PE 上干跑引擎 CanExecute 判定国策可否启动；探针失败返回 None。"""
        return probe_can_start_focus_win(self, focus_ptr, tag_id)

    def _can_start_focus_cmd(self, focus_ptr, tag_id):
        """调用 Windows PE CSetNationalFocusCommand::CanExecute 判定国策当前是否可启动。"""
        return self._can_start_focus_win(focus_ptr, tag_id)

    def selectable_focuses(self, tag=None, allow_civil_war=True, use_playbook=False):
        """筛选并排序当前可点国策（默认不屏蔽非历史/内战路线，传 use_playbook=True 可启用史实剧本加权）。"""
        return compute_selectable_focuses(
            self,
            tag=tag,
            allow_civil_war=allow_civil_war,
            arr_fn=_arr,
            name_fn=item_name,
            use_playbook=use_playbook,
        )

    def completed_focuses(self, tag=None):
        """读取国家已完成国策的 key 列表。"""
        p = self.p
        prog = p.u64(self._c(tag).ptr + CO_FOCUS_PROGRESS)
        if not prog:
            return []
        return [item_name(p, f + NF_KEY) for f in _arr(p, prog, FP_COMPLETED)]

    def continuous_focuses(self, tag=None):
        """读取全局 CContinuousNationalFocus 目录并返回持续国策列表。"""
        return list_continuous_focuses(self, name_fn=item_name)

    def set_continuous_focus(self, key, tag=None):
        """尝试切换持续国策，并如实返回引擎队列与 CanExecute 结果。"""
        return execute_set_continuous_focus(self, key, tag=tag)

    def drop_continuous_focus(self, tag=None):
        """取消当前持续国策并返回引擎投递结果。"""
        return execute_drop_continuous_focus(self, tag=tag)
