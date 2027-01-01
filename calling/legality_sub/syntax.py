# -*- coding: utf-8 -*-
"""Paradox 触发器脚本的词法切分与大括号配对扫描工具。"""
from __future__ import annotations

import re

from session_state import make_facade_hook as _mk_facade_hook
leg_hook = _mk_facade_hook(("legality", "calling.legality"))
_TOK = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\{|"(?:[^"\\]|\\.)*"|[^\s{}]+)')


def _scan_brace_end(text, start):
    """从左花括号之后的 `start` 位置扫描，返回匹配右花括号之后的下标。"""
    i = start
    depth = 1
    n = len(text)
    while depth and i < n:
        ch = text[i]
        depth += 1 if ch == "{" else (-1 if ch == "}" else 0)
        i += 1
    return i


def _parse_top_items(text):
    """将 Paradox 触发器块拆分为顶层 `(key, val, is_block)` 有序列表。"""
    tok_re = leg_hook("_TOK", _TOK)
    out = []
    i = 0
    n = len(text)
    while i < n:
        m = tok_re.search(text, i)
        if not m:
            break
        key, val = m.group(1), m.group(2)
        if val == "{":
            end = _scan_brace_end(text, m.end())
            out.append((key, text[m.end():end - 1], True))
            i = end
        else:
            out.append((key, val, False))
            i = m.end()
    return out


def _split_top(text):
    """将复合触发器块切分为顶层 `key = value` 原始片段列表（供 OR / NOT 使用）。"""
    tok_re = leg_hook("_TOK", _TOK)
    out = []
    i = 0
    n = len(text)
    while i < n:
        m = tok_re.search(text, i)
        if not m:
            break
        if m.group(2) == "{":
            end = _scan_brace_end(text, m.end())
            out.append(text[m.start():end])
            i = end
        else:
            out.append(text[m.start():m.end()])
            i = m.end()
    return out


def _unquote(val):
    """剥离字符串值首尾成对双引号。"""
    s = str(val or "").strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s
