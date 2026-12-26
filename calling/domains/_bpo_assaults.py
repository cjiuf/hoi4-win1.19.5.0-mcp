# -*- coding: utf-8 -*-
"""伞降、两栖登陆订单与海空联合突袭状态机子 Mixin（拆分自 battleplan_orders.py）。"""
from __future__ import annotations


def _resolve_og_arg(g, orders_group, tag):
    """将字符串形式的集团军标识解析为整数指针，失败时返回标准拒绝字典。"""
    if isinstance(orders_group, str) and hasattr(g, "_resolve_orders_group"):
        og_i, og_err, og_cands = g._resolve_orders_group(orders_group, tag=tag)
        if not og_i:
            out_e = {"ok": False, "blocked_by": "invalid_orders_group", "error": og_err}
            if og_cands:
                out_e["available_order_groups"] = og_cands[:20]
            return None, out_e
        return og_i, None
    return orders_group, None


def _normalize_assault_result(res):
    """将底层返回的二元组/三元组统一规整为标准结果字典。"""
    if not isinstance(res, tuple):
        return res
    if len(res) == 3:
        ok, err, info = res
        out = dict(info or {})
        out["ok"] = bool(ok)
        out["error"] = err or ""
        return out
    ok, err = res
    return {"ok": bool(ok), "error": err or ""}


class BattleplanAssaultsMixin:
    """伞降、两栖登陆订单与海空联合突袭状态机子 Mixin。"""

    def paradrop_targets(
        self,
        orders_group=None,
        source_province=None,
        limit=2000,
        target_tag=None,
        tag=None,
        max_range_km=None,
    ):
        """纯只读枚举伞降可达目标陆地省（0 注入，PE 1.19.5.0 原生实现）。"""
        import armyops

        return armyops.paradrop_targets(
            self,
            orders_group=orders_group,
            source_province=source_province,
            limit=limit,
            target_tag=target_tag,
            tag=tag,
            max_range_km=max_range_km,
        )

    def paradrop(
        self,
        orders_group,
        source_province=None,
        target_province=0,
        divisions=None,
        order_id=0,
        confirm=False,
        wait=8.0,
        dry_run=False,
        replace_existing=False,
        allow_duplicate=False,
        tag=None,
    ):
        """创建/更新并可选激活伞降订单（type-4，PE 1.19.5.0 双命令原生实现）。"""
        orders_group, err_res = _resolve_og_arg(self, orders_group, tag)
        if err_res is not None:
            return err_res
        import armyops

        res = armyops.paradrop(
            self,
            orders_group,
            source_province,
            target_province,
            divisions=divisions,
            order_id=order_id,
            confirm=confirm,
            wait=wait,
            dry_run=dry_run,
            replace_existing=replace_existing,
            allow_duplicate=allow_duplicate,
        )
        return _normalize_assault_result(res)

    # ------------------------------------------------------- P2.2 空降突袭状态机
    def arm_paradrop_assault(
        self,
        orders_group,
        target_province,
        target_enemy,
        source_province=None,
        air_region=None,
        min_air_superiority=0.70,
        min_transport_planes=50,
        auto_transfer_transport=False,
        tag=None,
        dry_run=False,
    ):
        """授权筹备空降突袭任务，进入 ARMED 状态由 turnloop 自动在开战+制空就绪同帧触发并强制停表。"""
        from runtime_sub.c2_hooks import require_service
        _psm = require_service("paradrop_sm")

        return _psm.arm_paradrop_assault(
            self,
            orders_group,
            target_province,
            target_enemy,
            source_province=source_province,
            air_region=air_region,
            min_air_superiority=min_air_superiority,
            min_transport_planes=min_transport_planes,
            auto_transfer_transport=auto_transfer_transport,
            tag=tag,
            dry_run=dry_run,
        )

    def disarm_paradrop_assault(self, reason="manual_disarm", tag=None):
        """取消当前待命的空降突袭状态机任务。"""
        from runtime_sub.c2_hooks import require_service
        _psm = require_service("paradrop_sm")

        return _psm.disarm_paradrop_assault(self, tag=tag, reason=reason)

    def paradrop_assault_status(self, tag=None):
        """纯只读查询当前空降突袭状态机状态与实时就绪度。"""
        from runtime_sub.c2_hooks import require_service
        _psm = require_service("paradrop_sm")

        return _psm.paradrop_assault_status(self, tag=tag)

    # ------------------------------------------------------- P3.1 两栖登陆与海狮联合突击状态机
    def naval_invasion_targets(
        self, source_province=None, target_tag=None, tag=None, limit=80
    ):
        """纯只读 0 注入枚举己方沿海港口与目标沿海登陆滩头省。"""
        import armyops

        return armyops.naval_invasion_targets(
            self,
            source_province=source_province,
            target_tag=target_tag,
            tag=tag,
            limit=limit,
        )

    def naval_invasion(
        self,
        orders_group,
        source_province,
        target_province,
        divisions=None,
        order_id=0,
        confirm=False,
        wait=8.0,
        dry_run=False,
        replace_existing=False,
        allow_duplicate=False,
        verify_can_execute=False,
        tag=None,
    ):
        """创建/更新并可选激活两栖登陆订单（type-3，PE 1.19.5.0 双命令原生实现）。"""
        orders_group, err_res = _resolve_og_arg(self, orders_group, tag)
        if err_res is not None:
            return err_res
        import armyops

        res = armyops.naval_invasion(
            self,
            orders_group,
            source_province,
            target_province,
            divisions=divisions,
            order_id=order_id,
            confirm=confirm,
            wait=wait,
            dry_run=dry_run,
            replace_existing=replace_existing,
            allow_duplicate=allow_duplicate,
            verify_can_execute=verify_can_execute,
        )
        return _normalize_assault_result(res)

    def arm_coastal_assault(
        self,
        naval_orders_group,
        naval_source_province,
        naval_target_province,
        target_enemy,
        naval_order_id=0,
        sea_regions=None,
        min_naval_supremacy=0.50,
        paradrop_orders_group=None,
        paradrop_source_province=None,
        paradrop_target_province=None,
        air_region=None,
        min_air_superiority=0.70,
        min_transport_planes=50,
        tag=None,
        dry_run=False,
    ):
        """授权筹备海狮联合突击（两栖登陆 + 可选空降协同），就绪同帧并发触发并强制停表。"""
        from runtime_sub.c2_hooks import require_service
        _psm = require_service("paradrop_sm")

        return _psm.arm_coastal_assault(
            self,
            naval_orders_group=naval_orders_group,
            naval_source_province=naval_source_province,
            naval_target_province=naval_target_province,
            target_enemy=target_enemy,
            naval_order_id=naval_order_id,
            sea_regions=sea_regions,
            min_naval_supremacy=min_naval_supremacy,
            paradrop_orders_group=paradrop_orders_group,
            paradrop_source_province=paradrop_source_province,
            paradrop_target_province=paradrop_target_province,
            air_region=air_region,
            min_air_superiority=min_air_superiority,
            min_transport_planes=min_transport_planes,
            tag=tag,
            dry_run=dry_run,
        )

    def disarm_coastal_assault(self, reason="manual_disarm", tag=None):
        """取消当前待命的海狮联合突击状态机任务。"""
        from runtime_sub.c2_hooks import require_service
        _psm = require_service("paradrop_sm")

        return _psm.disarm_coastal_assault(self, tag=tag, reason=reason)

    def coastal_assault_status(self, tag=None):
        """纯只读查询海狮联合突击状态机当前状态与实时就绪度。"""
        from runtime_sub.c2_hooks import require_service
        _psm = require_service("paradrop_sm")

        return _psm.coastal_assault_status(self, tag=tag)
