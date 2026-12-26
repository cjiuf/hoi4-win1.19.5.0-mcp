"""海军舰队与空军联队查询、任务下达及空军附着集团军领域 Mixin。

具体读写与控制实现已下沉至 `_air_ops.py` 与 `_navy_ops.py`，本模块仅保留薄门面。
"""
from __future__ import annotations

import sys

from . import _air_ops as _AO
from . import _navy_ops as _NO


class AirNavyMixin:
    """海军舰队与空军联队查询、任务下达及空军附着集团军领域 Mixin。"""

    def fleets(self, tag=None):
        return _NO.read_fleets(self, tag=tag)

    def air_wings(self, tag=None, refresh=False, show_all=False, limit=0):
        return _AO.read_air_wings(self, tag=tag, refresh=refresh, show_all=show_all, limit=limit)

    def set_air_missions(self, tag=None, fighter_mask=1, cas_mask=2):
        return _AO.set_air_missions(self, tag=tag, fighter_mask=fighter_mask, cas_mask=cas_mask)

    def attach_air_wings_to_armies(self, tag=None, refresh_oi=False,
                                   allow_unverified=False, wings=None):
        return _AO.attach_air_wings_to_armies(
            self, tag=tag, refresh_oi=refresh_oi,
            allow_unverified=allow_unverified, wings=wings,
        )

    def air_mission(self, wings="all", mission=0, flag1=None, flag2=None, tag=None):
        return _AO.air_mission(self, wings=wings, mission=mission, flag1=flag1, flag2=flag2, tag=tag)

    def airbases(self, tag=None, only_controlled=True):
        """纯只读列出可用空军基地（州 ID、省 ID、CAirBase 句柄、等级容量与当前停机数）。"""
        if sys.platform != "win32":
            return {"ok": False, "error": "airbases is Windows-only", "airbases": []}
        import airops_win as AW
        me = self._c(tag).tag
        rows = AW.all_airbases(self, me, only_controlled=bool(only_controlled))
        return {"ok": True, "tag": me, "count": len(rows), "airbases": rows}

    def air_transfer(self, wings, target_state=None, target_province=None,
                     to_reserve=False, keep_army=False, region_id=0, mission=0,
                     tag=None, dry_run=False):
        """将指定空军联队转场至目标州/省空军基地（或解散回后备机库）。"""
        if sys.platform != "win32":
            return {"ok": False, "error": "air_transfer is Windows-only"}
        import airops_win as AW
        return AW.transfer_wings(
            self, wings=wings, target_state=target_state,
            target_province=target_province, to_reserve=bool(to_reserve),
            keep_army=bool(keep_army), region_id=int(region_id or 0),
            mission=mission, tag=tag, dry_run=bool(dry_run),
        )

    def naval_mission(self, fleet=None, task_force=None, mission=0, regions=None,
                      remove_regions=None, stand_down=False, tag=None):
        return _NO.naval_mission(
            self, fleet=fleet, task_force=task_force, mission=mission,
            regions=regions, remove_regions=remove_regions,
            stand_down=stand_down, tag=tag,
        )
