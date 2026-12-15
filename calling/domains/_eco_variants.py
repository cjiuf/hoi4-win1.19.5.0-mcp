# -*- coding: utf-8 -*-
"""装备变体查询、已解锁模块与陆海空装备设计器委托子 Mixin（拆分自 economy.py）。"""
from __future__ import annotations


class EconomyVariantsMixin:
    """装备变体只读查询与陆海空装备设计器操作子 Mixin。"""

    def equipment_variants(
        self,
        tag=None,
        category=None,
        include_obsolete: bool = False,
        include_blank_chassis: bool = True,
    ):
        """纯只读列出国家现役/全部可设计装备变体（底盘、模块、升级、过时状态，0 注入）。"""
        import variant_win as _vw

        return _vw.equipment_variants(
            self,
            tag=tag,
            category=category,
            include_obsolete=bool(include_obsolete),
            include_blank_chassis=bool(include_blank_chassis),
        )

    def unlocked_modules(self, tag=None, archetype=None, chassis=None):
        """纯只读查询国家指定底盘/原型在各槽位已解锁的合法模块列表（0 注入）。"""
        import variant_win as _vw

        return _vw.unlocked_modules(self, tag=tag, archetype=archetype, chassis=chassis)

    def design_equipment_preset(
        self,
        preset: str,
        *,
        name=None,
        auto_produce: bool = False,
        mark_old_obsolete: bool = False,
        dry_run: bool = True,
        probe_can_execute: bool = False,
        tag=None,
    ):
        """一键套用老手蓝图预设并按国家已研科技自适应降级裁剪。"""
        import variant_win as _vw

        return _vw.design_equipment_preset(
            self,
            preset=preset,
            name=name,
            auto_produce=bool(auto_produce),
            mark_old_obsolete=bool(mark_old_obsolete),
            dry_run=bool(dry_run),
            probe_can_execute=bool(probe_can_execute),
            tag=tag,
        )

    def design_equipment(
        self,
        chassis: str,
        name: str,
        modules: dict,
        *,
        upgrades=None,
        mark_old_obsolete: bool = False,
        auto_produce: bool = False,
        dry_run: bool = True,
        probe_can_execute: bool = False,
        tag=None,
    ):
        """自由定制并创建装备变体（支持陆/空/海任意可设计底盘）。"""
        import variant_win as _vw

        return _vw.design_equipment(
            self,
            chassis=chassis,
            name=name,
            modules=modules,
            upgrades=upgrades,
            mark_old_obsolete=bool(mark_old_obsolete),
            auto_produce=bool(auto_produce),
            dry_run=bool(dry_run),
            probe_can_execute=bool(probe_can_execute),
            tag=tag,
        )

    def set_variant_obsolete(
        self,
        variant,
        obsolete: bool = True,
        *,
        tag=None,
        dry_run: bool = False,
    ):
        """标记指定装备变体为过时或恢复启用。"""
        import variant_win as _vw

        return _vw.set_variant_obsolete(
            self,
            variant=variant,
            obsolete=bool(obsolete),
            tag=tag,
            dry_run=bool(dry_run),
        )

    def rename_equipment_variant(
        self,
        variant,
        new_name: str,
        *,
        tag=None,
        dry_run: bool = False,
    ):
        """重命名指定装备变体。"""
        import variant_win as _vw

        return _vw.rename_equipment_variant(
            self,
            variant=variant,
            new_name=new_name,
            tag=tag,
            dry_run=bool(dry_run),
        )


__all__ = ["EconomyVariantsMixin"]
