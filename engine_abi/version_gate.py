# -*- coding: utf-8 -*-
"""Windows PE 活体进程精确版本门禁（L0 底座，供 cmdwin 与 win_pipeline 单向共享）。"""
from __future__ import annotations

import importlib.util
import os
import sys
from typing import Any, Dict, Optional

_ALLOW_OVERRIDE_ENV = "HOI4_ALLOW_UNVERIFIED_VERSION"
_OVERRIDE_WARNED = set()
_LIVE_PROC_TYPES: list[type] = []
_CALLING_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "calling")


def register_live_proc_type(cls: type) -> None:
    """由上层平台内存实现（如 `calling.mem.Proc`）注册活体进程类型，保持 L0 零反向依赖。"""
    if isinstance(cls, type) and cls not in _LIVE_PROC_TYPES:
        _LIVE_PROC_TYPES.append(cls)


def _wp_attr(name: str, default: Any) -> Any:
    """透传测试在 win_pipeline 门面模块上做的猴补丁（避免门面与底座状态分裂）。"""
    wp = sys.modules.get("win_pipeline") or sys.modules.get("calling.win_pipeline")
    if wp is not None and hasattr(wp, name):
        return getattr(wp, name)
    return default


def _load_profile_module() -> Any:
    """安全加载项目内置 calling/profile.py，避免裸 `import profile` 命中标准库 Lib/profile.py。"""
    existing = sys.modules.get("profile")
    if existing is not None and hasattr(existing, "verify_live_process"):
        return existing
    if _CALLING_DIR not in sys.path:
        sys.path.insert(0, _CALLING_DIR)
    prof_path = os.path.join(_CALLING_DIR, "profile.py")
    spec = importlib.util.spec_from_file_location("profile", prof_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载项目内置 profile 模块: {prof_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["profile"] = mod
    spec.loader.exec_module(mod)
    return mod


class VersionMismatchError(RuntimeError):
    """运行中 hoi4.exe PE 指纹与已加载 profile 不一致时抛出的安全拦截异常。"""

    def __init__(self, message: str, verify_result: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.verify_result = dict(verify_result or {})


def _env_override_enabled() -> bool:
    env_name = _wp_attr("_ALLOW_OVERRIDE_ENV", _ALLOW_OVERRIDE_ENV)
    val = os.environ.get(env_name, "").strip().lower()
    return val in ("1", "true", "yes", "on")


def _extract_proc(game_or_proc: Any) -> Any:
    if hasattr(game_or_proc, "p") and getattr(game_or_proc, "p", None) is not None:
        return game_or_proc.p
    return game_or_proc


def is_live_proc(proc: Any) -> bool:
    """判断对象是否为真实活体进程句柄（区别于离线单测里的轻量 FakeProc）。"""
    if proc is None:
        return False
    if getattr(proc, "_enforce_version_gate", False):
        return True
    if getattr(proc, "be", None) is not None:
        return True
    if getattr(proc, "_is_live_proc_type", False):
        return True
    if _LIVE_PROC_TYPES and isinstance(proc, tuple(_LIVE_PROC_TYPES)):
        return True
    return False


def clear_version_cache(game_or_proc: Any = None) -> None:
    """清除指定对象上的版本核验缓存（用于重连或单元测试重置）。"""
    if game_or_proc is None:
        _OVERRIDE_WARNED.clear()
        return
    for target in (game_or_proc, _extract_proc(game_or_proc)):
        if target is None:
            continue
        try:
            if hasattr(target, "_version_check_cache"):
                delattr(target, "_version_check_cache")
        except (AttributeError, TypeError):
            continue


def _format_mismatch_message(res: Dict[str, Any]) -> str:
    status = res.get("status", "unknown")
    live = res.get("live") or {}
    prof = res.get("profile") or {}
    parts = [
        "PE 版本安全门禁拦截写入：verify_live_process 返回 status=%r（要求 'exact'）" % status
    ]
    if live:
        parts.append("live=%s" % live)
    if prof:
        parts.append("profile=%s" % prof)
    if res.get("error"):
        parts.append("detail=%s" % res["error"])
    parts.append(
        "只读工具仍可继续使用；请先运行 hoi4_recalc 为当前 hoi4.exe 生成匹配 profile，"
        "或仅在明确知情且自担风险时设置环境变量 %s=1 覆盖。" % _ALLOW_OVERRIDE_ENV
    )
    return " | ".join(parts)


def ensure_live_version(
    game_or_proc: Any,
    *,
    force: bool = False,
    allow_override: bool = True,
    only_if_live: bool = False,
    check_pe: Optional[bool] = None,
) -> Dict[str, Any]:
    """校验活体 `hoi4.exe` PE 指纹是否与当前加载 Profile 精确匹配（fail-closed）。"""
    if check_pe is None:
        check_pe = (sys.platform == "win32")
    if not check_pe:
        return {"ok": True, "status": "non_win32_skipped"}

    proc = _extract_proc(game_or_proc)
    live_check = _wp_attr("is_live_proc", is_live_proc)
    if only_if_live and not live_check(proc):
        return {"ok": True, "status": "offline_mock_skipped"}

    if force:
        return {"ok": True, "status": "forced", "override": True}

    override_check = _wp_attr("_env_override_enabled", _env_override_enabled)
    if allow_override and override_check():
        warn_key = (getattr(proc, "pid", None), getattr(proc, "base", None))
        if warn_key not in _OVERRIDE_WARNED:
            _OVERRIDE_WARNED.add(warn_key)
            env_name = _wp_attr("_ALLOW_OVERRIDE_ENV", _ALLOW_OVERRIDE_ENV)
            try:
                sys.stderr.write(
                    "[win_pipeline] WARNING: %s=1 已启用，跳过 PE 精确版本门禁 (pid=%r)\n"
                    % (env_name, warn_key[0])
                )
            except OSError:
                return {"ok": True, "status": "env_override", "override": True}
        return {"ok": True, "status": "env_override", "override": True}

    if proc is None:
        res = {"ok": False, "status": "no_proc", "error": "missing proc handle"}
        raise VersionMismatchError(_format_mismatch_message(res), verify_result=res)

    pid = getattr(proc, "pid", None)
    base = getattr(proc, "base", None)
    cache_key = (pid, base) if (isinstance(pid, int) and pid > 0 and isinstance(base, int) and base > 0) else None
    cache = getattr(proc, "_version_check_cache", None)
    if cache_key is not None and isinstance(cache, dict) and cache_key in cache:
        return cache[cache_key]

    _prof = _load_profile_module()
    res = _prof.verify_live_process(proc)
    if res.get("ok") and res.get("status") == "exact":
        if cache_key is not None:
            try:
                proc._version_check_cache = {cache_key: res}
            except (AttributeError, TypeError):
                return res
        return res

    raise VersionMismatchError(_format_mismatch_message(res), verify_result=res)
