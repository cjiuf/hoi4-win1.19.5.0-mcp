# -*- coding: utf-8 -*-
"""公共 Paradox/Clausewitz 脚本文本轻量解析器与安装目录定位。

统一收敛原先散落在 designmeta / equipmeta / front_topology / advisors /
statemeta / intel_win 中的多份重复注释剥离、花括号配对、块遍历与路径查找实现。
"""
from __future__ import annotations

import os
import re
from typing import Dict, Iterator, List, Optional, Tuple

_RE_BLOCK_OPEN = re.compile(r"([A-Za-z0-9_.\-]+)\s*=\s*\{")
_RE_SCALAR_ASSIGN = re.compile(
    r"([A-Za-z0-9_.\-]+)\s*(==|!=|>=|<=|[=<>])\s*(?:\"([^\"]*)\"|([^\s\{\}]+))"
)
_RE_MACRO_DEF = re.compile(r"(@[A-Za-z0-9_.\-]+)\s*=\s*([-+]?[0-9]*\.?[0-9]+)")


def find_game_dir(
    override: Optional[str] = None,
    *,
    game_dir: Optional[str] = None,
) -> Optional[str]:
    """统一查找本地 HOI4 安装目录。

    优先级：显式参数（不静默回退宿主目录） -> `config.game_dir(required=False)`
    -> 环境变量（`HOI4_PATH` / `HOI4_GAME_DIR`）。
    """
    explicit = override if override is not None else game_dir
    if explicit is not None:
        return explicit if (explicit and os.path.isdir(explicit)) else None
    try:
        import config
        gd = config.game_dir(required=False)
        if gd and os.path.isdir(gd):
            return gd
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('pdx_parser.find_game_dir', _diag_e)
    for env_key in ("HOI4_PATH", "HOI4_GAME_DIR"):
        val = os.environ.get(env_key)
        if val and os.path.isdir(val):
            return val
    return None


def _strip_line_comment(line: str) -> str:
    """剥离单行中位于双引号字符串之外的 `#` 注释。"""
    if "#" not in line:
        return line
    in_quote = False
    esc = False
    for idx, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_quote:
            esc = True
            continue
        if ch == '"':
            in_quote = not in_quote
        elif ch == "#" and not in_quote:
            return line[:idx]
    return line


def strip_comments(text: str, *, compact: bool = False) -> str:
    """剥离 Paradox 脚本 `#` 注释（感知双引号字符串，不截断引号内 `#`）。

    - `compact=False`：保留行结构与前导缩进（适合依赖缩进的正则解析）。
    - `compact=True`：逐行裁剪空白并去掉空行（适合装备/模块块扫描）。
    """
    lines = text.splitlines(keepends=not compact)
    out: List[str] = []
    for raw in lines:
        if compact:
            s = _strip_line_comment(raw).strip()
            if s:
                out.append(s)
        else:
            nl = ""
            if raw.endswith("\r\n"):
                body, nl = raw[:-2], "\r\n"
            elif raw.endswith("\n"):
                body, nl = raw[:-1], "\n"
            else:
                body = raw
            out.append(_strip_line_comment(body) + nl)
    return "\n".join(out) if compact else "".join(out)


def skip_braces(text: str, start: int) -> Tuple[int, bool]:
    """从 `{` 后的 `start` 位置扫描至配对 `}` 之后（忽略双引号内大括号），返回 `(end_pos, closed)`。"""
    n = len(text)
    depth = 1
    j = start
    in_quote = False
    esc = False
    while j < n and depth > 0:
        ch = text[j]
        if esc:
            esc = False
        elif ch == "\\" and in_quote:
            esc = True
        elif ch == '"':
            in_quote = not in_quote
        elif not in_quote:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
        j += 1
    return j, depth == 0


def iter_named_blocks(text: str, key: str) -> Iterator[str]:
    """遍历文本中所有配对大括号的 `key = { ... }` 内部内容（支持嵌套子块）。"""
    pat = re.compile(r"\b%s\s*=\s*\{" % re.escape(key))
    pos = 0
    while True:
        m = pat.search(text, pos)
        if not m:
            break
        end_pos, closed = skip_braces(text, m.end())
        if closed:
            yield text[m.end():end_pos - 1]
        pos = end_pos


def iter_container_blocks(
    body: str, container_key: str, *, first_only: bool = False
) -> Iterator[Tuple[str, str]]:
    """遍历 `container_key = { k1 = { ... } k2 = { ... } }` 内部的一级命名子块。"""
    n = len(body)
    pat = re.compile(r"\b%s\s*=\s*\{" % re.escape(container_key))
    for m in pat.finditer(body):
        pos = m.end()
        depth = 1
        while pos < n and depth > 0:
            ch = body[pos]
            if ch == "}":
                depth -= 1
                pos += 1
                continue
            if ch.isspace():
                pos += 1
                continue
            if depth == 1:
                if ch == "@":
                    nl = body.find("\n", pos)
                    pos = n if nl < 0 else nl + 1
                    continue
                km = _RE_BLOCK_OPEN.match(body, pos)
                if km:
                    end_pos, _ = skip_braces(body, km.end())
                    yield km.group(1), body[km.end():end_pos - 1]
                    pos = end_pos
                    continue
            if ch == "{":
                depth += 1
            pos += 1
        if first_only:
            break


def _skip_unknown_token(block: str, i: int) -> int:
    """跳过块内无法识别的游离 token 或匿名子块，防止扫描器死循环。"""
    n = len(block)
    if block[i] == "{":
        end_pos, _ = skip_braces(block, i + 1)
        return end_pos
    j = i
    while j < n and not block[j].isspace() and block[j] not in "{}":
        j += 1
    return max(i + 1, j)


def parse_block_items(block: str) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """扫描块内顶层标量赋值与命名子块，保持原始出现顺序。

    返回 `(scalars, subblocks)`：
    - `scalars`: `[(key, val), ...]`（非 `=` 运算符保留后缀如 `key<`）
    - `subblocks`: `[(key, inner_text), ...]`
    """
    scalars: List[Tuple[str, str]] = []
    subblocks: List[Tuple[str, str]] = []
    n = len(block)
    i = 0
    while i < n:
        ch = block[i]
        if ch.isspace() or ch in ("}", ";"):
            i += 1
            continue
        if ch == "@":
            mm = _RE_MACRO_DEF.match(block, i)
            if mm:
                i = mm.end()
            else:
                nl = block.find("\n", i)
                i = n if nl < 0 else nl + 1
            continue
        bm = _RE_BLOCK_OPEN.match(block, i)
        if bm:
            end_pos, _ = skip_braces(block, bm.end())
            subblocks.append((bm.group(1), block[bm.end():end_pos - 1]))
            i = end_pos
            continue
        sm = _RE_SCALAR_ASSIGN.match(block, i)
        if sm:
            op = sm.group(2)
            val = sm.group(3) if sm.group(3) is not None else sm.group(4)
            scalars.append((sm.group(1) if op == "=" else f"{sm.group(1)}{op}", val))
            i = sm.end()
            continue
        i = _skip_unknown_token(block, i)
    return scalars, subblocks


def to_float(val: str, macros: Optional[Dict[str, float]] = None) -> Optional[float]:
    """将脚本字面量或 `@macro` 数值解析为 float。"""
    if not val:
        return None
    if val.startswith("@") and macros and val in macros:
        return macros[val]
    try:
        return float(val)
    except ValueError:
        return None


def extract_macros(clean: str) -> Dict[str, float]:
    """提取文件级 `@name = number` 常量宏映射。"""
    macros: Dict[str, float] = {}
    for m in _RE_MACRO_DEF.finditer(clean):
        try:
            macros[m.group(1)] = float(m.group(2))
        except ValueError:
            pass
    return macros


def parse_float_map(inner: str, macros: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    """解析块内所有数值型标量键值对。"""
    out: Dict[str, float] = {}
    scalars, _ = parse_block_items(inner)
    for k, v in scalars:
        val = to_float(v, macros)
        if val is not None:
            out[k] = val
    return out


def parse_token_list(inner: str) -> List[str]:
    """解析无嵌套、无赋值的简单词元列表。"""
    if "{" in inner or "=" in inner:
        return []
    return [tok.strip('"') for tok in inner.split() if tok.strip('"')]


def iter_top_blocks(text: str) -> List[Tuple[str, str]]:
    """解析顶层所有 `key = { ... }` 命名块，返回 `(key, body)` 列表。"""
    _, subblocks = parse_block_items(text)
    return subblocks
