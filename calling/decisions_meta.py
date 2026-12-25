"""Static metadata for HOI4 decisions, parsed from `common/decisions/*.txt`.

The live `CDecision` object only gives us the script key.  Everything a player
actually needs in order to judge a decision -- its political-power cost, how long
it runs, whether it is one-shot, and a readable slice of its `available` trigger
-- lives in the script files, so it is parsed once here and cached.

The parser is brace-aware: a decision is a `key = { ... }` block that contains at
least one decision marker (`available`, `visible`, `complete_effect`,
`activation`, `days_remove`, `fire_only_once`, `targets`, `days_mission_timeout`)
and is not a category definition.  The enclosing block name is recorded as the
category, which is what the in-game decision tab groups by.

2026-12-08 (第三阶段战报第四节 Bug#1 MOD 侧): 此前**只解析 vanilla**
`<game_dir>/common/decisions`，因此 MOD 决议在 `decision_meta()` 里一律落
`meta_source="not in script files"`，既拿不到 cost/visible/available，也无法参与
`decisions(which="visible")` 的合并视图求值。实机证据（GER 1939.09.14，8 个 MOD 启用）：
  * mod 3252560242「决议化更多铁路和补给中心」-> `main_dec_001`（无 visible/available
    块 => 恒可点，脚本侧判定 vis+avail）
  * mod 3668472774「Force AI to leave faction」-> `NR_zhenyin_open` / `NR_zhenyin_close`
    / `NR_zy1` / `NR_zy2` / `NR_zy3`，以及带 `target_trigger` + `state_target = yes`
    的**定向**决议 `NR_zy_choose`
现在按 `assets.active_dlc_mods()`（Launcher `dlc_load.json`）解析每个启用 MOD 的
`path` 字段，并按 Paradox VFS 覆盖顺序（vanilla < MOD，后者覆盖前者）合并。

No game calls.
"""
from __future__ import annotations

import os
import re

import config

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "decisions_meta.pkl")
# 2026-12-08: bump 到 3 —— 新增 MOD 归属、完整触发器 `visible_full`/`available_full` 与 MOD 指纹校验。
SCHEMA = 3

MARKERS = ("available", "visible", "complete_effect", "activation",
           "days_remove", "fire_only_once", "targets", "days_mission_timeout",
           "remove_effect", "cancel_effect", "is_good", "target_trigger",
           "state_target", "target_root_trigger", "target_array")

#: 2026-12-08: 定向决议（CDecisionStatus+0x0D0 / CTargetedDecision）的脚本判据。
_TARGET_MARKERS = frozenset((
    "target_trigger", "targets", "state_target", "target_array", "target_root_trigger",
))

TOKEN_RE = re.compile(r"[A-Za-z0-9_.\-]+")


def _strip_comments(text):
    return re.sub(r"#[^\n]*", "", text)


def _walk(text):
    """Yield (key, body, ancestors) for every `name = { ... }` block."""
    i, n = 0, len(text)
    stack = []            # [(name, body_start)]
    while i < n:
        ch = text[i]
        if ch == "{":
            # the name is the last token before this brace
            j = i - 1
            while j >= 0 and text[j] in " \t\r\n=":
                j -= 1
            k = j
            while k >= 0 and (text[k].isalnum() or text[k] in "_.-"):
                k -= 1
            name = text[k + 1:j + 1]
            stack.append((name, i + 1))
            i += 1
            continue
        if ch == "}":
            if stack:
                name, start = stack.pop()
                yield name, text[start:i], [s[0] for s in stack]
            i += 1
            continue
        i += 1


def _num(body, key):
    m = re.search(r"\b%s\s*=\s*(-?\d+)" % key, body)
    return int(m.group(1)) if m else None


def _flag(body, key):
    m = re.search(r"\b%s\s*=\s*(yes|no|true|false)" % key, body, re.I)
    if not m:
        return None
    return m.group(1).lower() in ("yes", "true")


def _block(body, key):
    m = re.search(r"\b%s\s*=\s*\{" % key, body)
    if not m:
        return None
    i = m.end()
    depth, start = 1, i
    while i < len(body) and depth:
        if body[i] == "{":
            depth += 1
        elif body[i] == "}":
            depth -= 1
        i += 1
    return body[start:i - 1] if depth == 0 else None


def _collapsed_block(body, key):
    b = _block(body, key)
    if b is None:
        return None
    return " ".join(b.split())


def _truncate_snippet(text, width=180):
    if text is None:
        return None
    return text[:width] + ("..." if len(text) > width else "")


def _snippet(body, key, width=180):
    return _truncate_snippet(_collapsed_block(body, key), width=width)


def _top_level_markers(body):
    """body 顶层（不含任何嵌套子块）出现的 marker 集合。

    2026-12-08: 旧实现用 `re.search(marker, body)` 在**整段 body** 里找标记，于是
    `economy_decisions = { infra = { cost = 25 ... } }` 这种**类别容器**因为内部子块
    带了 cost/visible 而被误判成一条决议，凭空往 decisions_meta 里塞进
    `economy_decisions` / `main_decision_categories_001` / `NR_ZY` 这类假条目，
    进而污染 decisions(which="visible") 的合并视图。
    真正的决议标记必须出现在它自己的顶层。
    """
    depth = 0
    spans = []
    start = 0
    for i, ch in enumerate(body):
        if ch == "{":
            if depth == 0:
                spans.append(body[start:i])
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth <= 0:
                depth = 0
                start = i + 1
    if depth == 0:
        spans.append(body[start:])
    top = " ".join(spans)
    low = top.lower()
    return {mk for mk in MARKERS if re.search(r"\b%s\s*=" % mk, low)}


def _parse_file(path, out, source="vanilla", mod_name=None):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = _strip_comments(f.read())
    except OSError:
        return
    for key, body, ancestors in _walk(text):
        if not key or not key[0].isalpha():
            continue
        # 2026-12-08: 只认**顶层**标记；类别容器 / 外层包装块因此被正确排除。
        own = _top_level_markers(body)
        if not own:
            continue
        # a category definition is `x = { icon = ... }` with no decision markers
        if "category" in key.lower() and "available" not in own:
            continue
        avail_full = _collapsed_block(body, "available") if "available" in own else None
        vis_full = _collapsed_block(body, "visible") if "visible" in own else None
        act_full = _collapsed_block(body, "activation") if "activation" in own else None
        rec = {
            "key": key,
            "category": ancestors[-1] if ancestors else None,
            "cost_pp": _num(body, "cost"),
            "days_remove": _num(body, "days_remove"),
            "days_mission_timeout": _num(body, "days_mission_timeout"),
            "days_re_enable": _num(body, "days_re_enable"),
            "fire_only_once": _flag(body, "fire_only_once"),
            "is_good": _flag(body, "is_good"),
            "has_available": "available" in own,
            "has_visible": "visible" in own,
            "has_activation": "activation" in own,
            "available": _truncate_snippet(avail_full),
            "visible": _truncate_snippet(vis_full),
            "activation": _truncate_snippet(act_full),
            # 2026-12-08: 定向决议标记 —— targeted 池（CDecisionStatus+0x0D0）的判据。
            # 脚本侧交叉验证：+0x0D0 的 116/116 条都命中这里至少一个键。
            "targeted": bool(own & _TARGET_MARKERS),
            "file": os.path.basename(path),
            # 2026-12-08: 来源标注，让 decision_meta() 能说清"这条决议来自哪个 MOD"
            "source": source,
            "mod_name": mod_name,
        }
        if vis_full and len(vis_full) > 180:
            rec["visible_full"] = vis_full
        if avail_full and len(avail_full) > 180:
            rec["available_full"] = avail_full
        info = out.setdefault(key, {})
        info.clear()
        info.update(rec)


# ------------------------------------------------------------------ MOD 支持
def _read_mod_descriptor(desc_path):
    """解析 `.mod` 描述符的 `path=` / `name=`（Paradox 文本格式，值可带引号）。"""
    try:
        with open(desc_path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return None, None
    m_path = re.search(r'^\s*path\s*=\s*(?:"([^"\r\n]+)"|([^\s#\r\n]+))', txt, re.M)
    m_name = re.search(r'^\s*name\s*=\s*(?:"([^"\r\n]+)"|([^#\r\n]+))', txt, re.M)
    path = (m_path.group(1) or m_path.group(2)).strip() if m_path else None
    name = (m_name.group(1) or m_name.group(2)).strip() if m_name else os.path.basename(desc_path)
    if path:
        path = path.replace("\\", "/")
    return path, name


def enabled_mods():
    """当前启用的 MOD 列表 `[(root_path, name), ...]`，按 dlc_load 顺序。

    2026-12-08: 复用 `assets.active_dlc_mods()` 读 Launcher `dlc_load.json` 的
    `enabled_mods`（形如 `mod/ugc_3252560242.mod`），再从 `<user_dir>/mod/` 解析
    描述符拿 `path`（workshop 实际目录）与 `name`。
    任何一环失败都返回空列表 —— 退化成"只解析 vanilla"，绝不抛异常。
    """
    try:
        import assets as _assets
    except Exception:
        return []
    try:
        descriptors = _assets.active_dlc_mods()
    except Exception:
        return []
    if not descriptors:
        return []
    try:
        ud = config.user_dir()
    except Exception:
        return []
    if not ud:
        return []
    out = []
    for desc in descriptors:
        rel = str(desc or "").strip()
        if not rel:
            continue
        cand = os.path.join(ud, rel.replace("/", os.sep))
        if not os.path.isfile(cand):
            # dlc_load 里偶尔写绝对路径
            cand = rel
            if not os.path.isfile(cand):
                continue
        root, name = _read_mod_descriptor(cand)
        if not root:
            continue
        if not os.path.isabs(root):
            rel_root = os.path.join(ud, root.replace("/", os.sep))
            if os.path.isdir(rel_root):
                root = rel_root.replace("\\", "/")
        if not os.path.isdir(root):
            continue
        out.append((root, name))
    return out


def build(force=False, include_mods=True):
    roots = []
    try:
        gd = config.game_dir()
    except Exception:
        gd = None
    if gd:
        roots.append((os.path.join(gd, "common", "decisions"), "vanilla", None))
    mods = []
    if include_mods:
        for root, name in enabled_mods():
            d = os.path.join(root, "common", "decisions")
            if os.path.isdir(d):
                roots.append((d, "mod", name))
                mods.append({"name": name, "root": root})
    out = {}
    n = 0
    # 2026-12-08: 按 VFS 覆盖顺序解析 —— vanilla 先、MOD 后，同名 key 后者覆盖前者，
    # 与 Paradox "后加载的 MOD 覆盖前者" 一致。
    for root, source, mod_name in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, _dirnames, files in os.walk(root):
            # categories/ describes the tabs, not the decisions themselves
            if os.path.basename(dirpath).lower() == "categories":
                continue
            for fn in sorted(files):
                if fn.lower().endswith(".txt"):
                    _parse_file(os.path.join(dirpath, fn), out,
                                source=source, mod_name=mod_name)
                    n += 1
    n_vanilla = sum(1 for v in out.values() if v.get("source") == "vanilla")
    data = {"schema": SCHEMA, "files": n, "count": len(out), "decisions": out,
            "mods": mods, "vanilla_count": n_vanilla,
            "mod_count": len(out) - n_vanilla}
    try:
        import safe_cache
        safe_cache.save(CACHE, data, fmt="json")
    except OSError:
        pass
    return data


_MEM = None


def _current_decision_mods_sig():
    """返回当前启用且含 `common/decisions` 目录的 MOD 规范化签名，用于缓存失效判定。"""
    sig = []
    for root, name in enabled_mods():
        if os.path.isdir(os.path.join(root, "common", "decisions")):
            sig.append((os.path.normcase(os.path.abspath(root)), str(name or "")))
    return sig


def _cached_mods_sig(cached):
    sig = []
    for item in (cached.get("mods") or ()):
        if isinstance(item, dict) and item.get("root"):
            sig.append((
                os.path.normcase(os.path.abspath(str(item["root"]))),
                str(item.get("name") or ""),
            ))
    return sig


def load(force=False):
    global _MEM
    import safe_cache
    cur_mods = _current_decision_mods_sig()
    if not force and _MEM is not None:
        if _cached_mods_sig(_MEM) != cur_mods:
            _MEM = None
    if not force and _MEM is None and safe_cache.exists(CACHE):
        try:
            cached = safe_cache.load(CACHE)
            if (
                isinstance(cached, dict)
                and cached.get("schema") == SCHEMA
                and _cached_mods_sig(cached) == cur_mods
            ):
                _MEM = cached
        except (safe_cache.UnsafePickleError, safe_cache.CacheIntegrityError):
            raise
        except Exception:
            _MEM = None
    if force or _MEM is None:
        _MEM = build(force)
    return _MEM


def get(key):
    return load()["decisions"].get(key)


def mods_summary():
    """本次解析纳入的 MOD 与决议归属摘要（供诊断与测试断言）。"""
    try:
        data = load()
    except Exception:
        return {"mods": [], "vanilla_count": 0, "mod_count": 0, "total": 0}
    by_mod = {}
    for k, v in (data.get("decisions") or {}).items():
        if v.get("source") == "mod":
            by_mod.setdefault(v.get("mod_name") or "?", []).append(k)
    return {
        "mods": data.get("mods") or [],
        "vanilla_count": data.get("vanilla_count", 0),
        "mod_count": data.get("mod_count", 0),
        "total": data.get("count", 0),
        "decisions_by_mod": {k: sorted(v) for k, v in sorted(by_mod.items())},
    }
