# -*- coding: utf-8 -*-
"""产线变体身份读取与换装回读比对子 Mixin（拆分自 `_eco_line_ops.py`）。"""
from __future__ import annotations

import offsets as O

from ._shared import EV_TYPE_ID, ML_VARIANT, item_name

_READ_ERRORS = (OSError, AttributeError, KeyError, TypeError, ValueError, IndexError)


class EconomyVariantIdentityMixin:
    """只读回读产线挂载的 `CEquipmentVariant` 身份并做请求匹配。"""

    def _line_variant_identity(self, line_ptr):
        """回读 `CEquipmentVariant` 身份；任何字段读取失败均降级为 None。"""
        ident = {
            "ptr": None,
            "equipment": None,
            "variant_name": None,
            "handle": None,
            "obsolete": None,
        }
        p = self.p
        try:
            v = p.u64(line_ptr + ML_VARIANT)
        except _READ_ERRORS:
            return ident
        if not v:
            return ident
        ident["ptr"] = int(v)
        try:
            ident["equipment"] = self._eq_by_id.get(p.i32(v + EV_TYPE_ID))
        except _READ_ERRORS:
            pass
        if hasattr(O, "VARIANT_NAME"):
            try:
                ident["variant_name"] = item_name(p, v + O.VARIANT_NAME) or None
            except _READ_ERRORS:
                pass
        try:
            h = self.handle_of(v)
            if isinstance(h, dict) and h.get("type") is not None and h.get("id") is not None:
                ident["handle"] = [int(h["type"]), int(h["id"])]
        except _READ_ERRORS:
            pass
        if hasattr(O, "VARIANT_OBSOLETE"):
            try:
                ident["obsolete"] = bool(p.u8(v + O.VARIANT_OBSOLETE))
            except _READ_ERRORS:
                pass
        return ident

    @staticmethod
    def _variant_request_match(ident, req_ptr, req_handle, req_name, strong_only=False):
        """按 指针 > 句柄 > 自定义变体名 > archetype key 比较请求与回读身份。"""
        try:
            if req_ptr and ident.get("ptr") and int(ident["ptr"]) == int(req_ptr):
                return "variant_ptr"
        except _READ_ERRORS:
            pass
        try:
            rh = req_handle or {}
            ih = ident.get("handle")
            if ih and rh.get("type") is not None and rh.get("id") is not None:
                if int(ih[0]) == int(rh["type"]) and int(ih[1]) == int(rh["id"]):
                    return "variant_handle"
        except _READ_ERRORS:
            pass
        if strong_only:
            return None
        want = str(req_name or "").strip().lower()
        if not want:
            return None
        vn = ident.get("variant_name")
        if vn and str(vn).strip().lower() == want:
            return "variant_name"
        eq = ident.get("equipment")
        if eq and str(eq).strip().lower() == want:
            return "equipment_key"
        return None

    def _poll_variant_readback(self, line, var, vh, equipment, strong_only=False):
        """短轮询回读产线变体，吸收命令队列 / UpdateFactories 的结算延迟。"""
        ident = self._line_variant_identity(line)
        matched = self._variant_request_match(
            ident, var, vh, equipment, strong_only=strong_only
        )
        for _attempt in range(4):
            if matched:
                break
            self._settle(0.20)
            ident = self._line_variant_identity(line)
            matched = self._variant_request_match(
                ident, var, vh, equipment, strong_only=strong_only
            )
        return ident, matched


__all__ = ["EconomyVariantIdentityMixin"]
