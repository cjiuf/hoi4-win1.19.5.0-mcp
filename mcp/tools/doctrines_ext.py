# -*- coding: utf-8 -*-
"""1.19.5 子学说（Subdoctrine）与精通（Mastery）Full 工具薄壳（2 工具）。"""
from __future__ import annotations

from game_model import subdoctrines as _sd

from .common import TAG, _INT, _STR, ensure_cmd_backend, game, tool

_BOOL = {"type": "boolean"}


@tool(
    "hoi4_subdoctrines",
    "Read active subdoctrines and mastery progress across land/navy/air/special_forces tracks. "
    "Pass include_catalog=true to also list available SUBDOCTRINE_* templates.",
    dict(TAG, service=_STR, include_catalog=_BOOL),
)
def _subdoctrines(a):
    g = game()
    out = _sd.subdoctrine_status(g, tag=a.get("tag"))
    if a.get("include_catalog"):
        out["catalog"] = _sd.list_subdoctrines(g, service=a.get("service"), tag=a.get("tag"))
    return out


@tool(
    "hoi4_unlock_subdoctrine",
    "Unlock a subdoctrine on a specific service track (land/navy/air, track_index 0..3) "
    "via CUnlockSubDoctrineCommand.",
    dict(TAG, service=_STR, track_index=_INT, subdoctrine=_STR, dry_run=_BOOL),
    ["service", "track_index", "subdoctrine"],
)
def _unlock_subdoctrine(a):
    return _sd.unlock_subdoctrine(
        game(),
        a["service"],
        int(a["track_index"]),
        a["subdoctrine"],
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
        backend=ensure_cmd_backend(),
    )
