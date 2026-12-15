# -*- coding: utf-8 -*-
"""Windows PE 序列化器（Serializer）字段偏移与 Token 词表解析器。

职责：
  1. 彻底取代残留 Linux ELF 硬编码地址的 `calling/fieldmap.py`；
  2. 支持从静态 `calling/tokens.json.gz` 或运行中 PE 镜像的 0x48 步长节点链自动构建
     `TokenTable`（token_id <-> Paradox 字段名）；
  3. 结合 `hoi4_recalc` v2 产出的 `profile["fieldmaps"]`，提供按 Paradox 存档字段名
     跨版本查询结构体偏移的统一 API：`resolve_fieldmap(profile, tokens, class_name)`。
"""
from __future__ import annotations

import gzip
import json
import os
import struct
from typing import Any, Callable, Dict, List, Optional, Tuple

_RECORD_STRIDE = 0x48
_ID_SLOT = 0x08
_STRPTR_SLOT = 0x10
_LEN_SLOT = 0x1C
_NAME_SLOT = 0x30


class TokenTable:
    """Paradox 引擎 LexerToken 双向映射表（token_id <-> key）。"""

    def __init__(self, id_to_name: Optional[Dict[int, str]] = None):
        self._id2name: Dict[int, str] = {}
        self._name2id: Dict[str, int] = {}
        for k, v in (id_to_name or {}).items():
            ik = int(k)
            sv = str(v)
            self._id2name[ik] = sv
            self._name2id.setdefault(sv, ik)

    def __len__(self) -> int:
        return len(self._id2name)

    def name_of(self, token_id: int) -> Optional[str]:
        return self._id2name.get(int(token_id))

    def id_of(self, name: str) -> Optional[int]:
        return self._name2id.get(str(name))

    def items(self):
        return self._id2name.items()

    @classmethod
    def load_gz(cls, path: str) -> "TokenTable":
        """从 `calling/tokens.json.gz`（safe_cache idict 格式或普通 dict）加载。"""
        if not path or not os.path.isfile(path):
            return cls()
        with gzip.open(path, "rb") as fh:
            raw = json.loads(fh.read().decode("utf-8"))
        if isinstance(raw, dict) and raw.get("__t__") == "idict" and isinstance(raw.get("v"), dict):
            raw = raw["v"]
        elif isinstance(raw, dict) and isinstance(raw.get("tokens"), dict):
            raw = raw["tokens"]
        if not isinstance(raw, dict):
            return cls()
        return cls({int(k): str(v) for k, v in raw.items() if str(k).isdigit()})


def _find_sentinel_chain(blob: bytes) -> Tuple[Optional[int], List[int]]:
    """用 0x48 步长重复哨兵指针定位运行时 Token 节点数组索引。"""
    import numpy as np

    n = (len(blob) // 8) * 8
    if n < _RECORD_STRIDE * 64:
        return None, []
    q64 = np.frombuffer(blob[:n], dtype=np.uint64)
    step = _RECORD_STRIDE // 8
    same = q64[:-step] == q64[step:]
    hits = np.nonzero(same)[0]
    if not len(hits):
        return None, []
    vals, counts = np.unique(q64[hits], return_counts=True)
    mask = (vals > 0x10000) & (counts >= 50)
    vals, counts = vals[mask], counts[mask]
    if not len(vals):
        return None, []
    order = np.argsort(-counts)
    best_val: Optional[int] = None
    best_idxs: List[int] = []
    for cand in vals[order[:8]].tolist():
        idxs = np.nonzero(q64 == np.uint64(cand))[0]
        if len(idxs) > len(best_idxs):
            best_val = int(cand)
            best_idxs = idxs.tolist()
    return best_val, best_idxs


def extract_tokens_from_image(
    blob: bytes,
    image_base: int,
    heap_read: Optional[Callable[[int, int], bytes]] = None,
) -> TokenTable:
    """从运行中 PE 镜像内存快照提取全量 Token 表（无需任何硬编码全局地址）。"""
    _, idxs = _find_sentinel_chain(blob)
    if not idxs:
        return TokenTable()
    n = len(blob)
    out: Dict[int, str] = {}
    for i in idxs:
        off = i * 8
        if off + _RECORD_STRIDE > n:
            continue
        tok_id = struct.unpack_from("<Q", blob, off + _ID_SLOT)[0]
        ln = struct.unpack_from("<I", blob, off + _LEN_SLOT)[0]
        if not (0 < tok_id < 0x30000 and 1 <= ln <= 96):
            continue
        strptr = struct.unpack_from("<Q", blob, off + _STRPTR_SLOT)[0]
        rva = strptr - image_base
        raw = b""
        if rva == off + _NAME_SLOT:
            raw = blob[off + _NAME_SLOT : off + _NAME_SLOT + ln]
        elif 0 < rva < n - ln:
            raw = blob[rva : rva + ln]
        elif heap_read is not None:
            try:
                raw = heap_read(strptr, min(ln, 128))
            except Exception:
                continue
        text = raw.split(b"\x00", 1)[0]
        if len(text) == ln - 1:
            out[int(tok_id)] = text.decode("latin-1", "replace")
    return TokenTable(out)


def resolve_fieldmap(
    profile: Optional[Dict[str, Any]],
    tokens: TokenTable,
    class_name: str,
) -> Dict[str, Dict[str, Any]]:
    """将 `profile["fieldmaps"][class_name]` 按 Paradox 字段名解码为 `{name: {offset, kind, token_id}}`。"""
    if not profile:
        return {}
    entries = (profile.get("fieldmaps") or {}).get(class_name) or []
    out: Dict[str, Dict[str, Any]] = {}
    for item in entries:
        tid = int(item.get("token_id") or 0)
        off = int(item.get("offset") or 0)
        kind = str(item.get("kind") or "i64")
        name = tokens.name_of(tid)
        if name:
            out.setdefault(name, {"offset": off, "kind": kind, "token_id": tid})
    return out


def resolve_fieldmap_by_offset(
    profile: Optional[Dict[str, Any]],
    tokens: TokenTable,
    class_name: str,
) -> Dict[int, Tuple[str, str]]:
    """兼容旧 `calling/fieldmap.py` 的返回形态：`{offset: (field_name, kind)}`。"""
    named = resolve_fieldmap(profile, tokens, class_name)
    return {int(v["offset"]): (k, str(v["kind"])) for k, v in named.items()}
