# -*- coding: utf-8 -*-
"""Windows PE 版《钢铁雄心 IV》偏移常量真源（数据驱动加载 + 跨版本自动重算）。

所有 1.19.5.0 静态回退常量均收口于 ``engine_abi/spec/defaults_1.19.5.0.json``；
模块导入时会自动通过 ``engine_abi.resolver.ABIContext`` 结合
``research/windows/profile_<ver>.json`` 与 ``engine_abi/spec/abi_spec.json``
动态覆盖 370+ 跨版本符号（Anchors / 全量 RTTI VTables / Commands & Actions /
Serializer Fieldmaps），离线或缺失 profile 时自动回退至 JSON 基线表。
"""
import importlib.util as _importlib_util
import json as _json
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_ROOT_DIR = _os.path.dirname(_HERE)
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)
if _ROOT_DIR not in _sys.path:
    _sys.path.insert(0, _ROOT_DIR)

_DEFAULTS_PATH = _os.path.join(_ROOT_DIR, "engine_abi", "spec", "defaults_1.19.5.0.json")


def _load_local_profile():
    """安全加载项目内置 calling/profile.py，避免命中 Python 标准库 Lib/profile.py。"""
    existing = _sys.modules.get("profile")
    if existing is not None and hasattr(existing, "load"):
        return existing
    prof_path = _os.path.join(_HERE, "profile.py")
    spec = _importlib_util.spec_from_file_location("profile", prof_path)
    if spec is None or spec.loader is None:
        return None
    mod = _importlib_util.module_from_spec(spec)
    _sys.modules["profile"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_static_defaults(target_globals: dict) -> None:
    """加载 1.19.5.0 JSON 静态基线常量并还原精确 Python 类型。"""
    with open(_DEFAULTS_PATH, encoding="utf-8") as _fh:
        data = _json.load(_fh)
    target_globals.update(data.get("scalars") or {})
    for k, v in (data.get("tuples") or {}).items():
        target_globals[k] = tuple(v)
    for k, v in (data.get("lists") or {}).items():
        target_globals[k] = list(v)
    for k, v in (data.get("dicts") or {}).items():
        target_globals[k] = dict(v)
    for k, v in (data.get("int_key_dicts") or {}).items():
        target_globals[k] = {int(dk): dv for dk, dv in v.items()}


def _apply_profile_overlay(target_globals: dict) -> None:
    """应用 engine_abi v2 声明式求解器覆盖全部可自动重算符号。"""
    _prof = _load_local_profile()
    if _prof is None:
        return
    from engine_abi.fieldmap_win import TokenTable as _TokTbl
    from engine_abi.resolver import ABIContext as _ABICtx

    loaded = _prof.load() or {}
    pe_info = loaded.get("pe") or {}
    if pe_info.get("build_id"):
        target_globals["BUILD_ID"] = pe_info["build_id"]
    if pe_info.get("image_base"):
        target_globals["PE_IMAGE_BASE"] = int(pe_info["image_base"])
    if pe_info.get("size_of_image"):
        target_globals["PE_SIZE_OF_IMAGE"] = int(pe_info["size_of_image"])

    tok_path = _os.path.join(_HERE, "tokens.json.gz")
    abi_ctx = _ABICtx(profile=loaded, tokens=_TokTbl.load_gz(tok_path))
    single_vt_keys = {"VT_MIL_LINE", "VT_NAV_LINE"}
    for key, val in abi_ctx.resolved.items():
        if key not in target_globals:
            continue
        if key in single_vt_keys and isinstance(val, tuple) and val:
            target_globals[key] = val[0]
        else:
            target_globals[key] = val

    target_globals["ALLOC_OFF"] = target_globals["G_DEFAULT_ALLOC"]
    target_globals["CO_POLITICS"] = target_globals["CO_POLITICAL_STATUS"]
    air_vts = target_globals.get("AIR_VT_WING")
    if isinstance(air_vts, tuple) and len(air_vts) >= 2:
        target_globals["AIR_VT_WING_MAIN"], target_globals["AIR_VT_WING_SECONDARY"] = air_vts[0], air_vts[1]
    fleet_vts = target_globals.get("NAVAL_FLEET_VTS")
    if isinstance(fleet_vts, tuple) and fleet_vts:
        target_globals["NAVAL_FLEET_VT"] = fleet_vts[0]
    tf_vts = target_globals.get("NAVAL_TASKFORCE_VTS")
    if isinstance(tf_vts, tuple) and tf_vts:
        target_globals["NAVAL_TASKFORCE_VT"] = tf_vts[0]


_load_static_defaults(globals())
try:
    _apply_profile_overlay(globals())
except Exception:
    pass
