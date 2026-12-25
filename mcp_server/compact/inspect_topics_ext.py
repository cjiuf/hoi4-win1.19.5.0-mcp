# -*- coding: utf-8 -*-
"""受限逃生舱（hoi4_inspect）纯 L1 扩展主题与纯数据摘要辅助（零 calling/ 依赖，零环）。"""
from __future__ import annotations

from game_model import army_training as _at
from game_model import mio as _mio
from game_model import mio_assign as _ma
from game_model import subdoctrines as _sd


def compact_staff_report(ind, arm, foc):
    """将三大参谋建议压缩为高密度决策摘要（~1 KB，相比原始 8.5 KB 节省 ~85%）。"""
    out = {"compact": True}
    if isinstance(ind, dict):
        prod = ind.get("production") or {}
        cons = ind.get("construction") or {}
        out["industry"] = {
            "at_war": ind.get("at_war"),
            "problems": ind.get("problems") or [],
            "mil_idle": prod.get("mil_idle"),
            "production_proposal": (prod.get("proposal") or [])[:4],
            "construction": {
                "civ_gap": cons.get("civ_gap"),
                "mil_gap": cons.get("mil_gap"),
                "queue_len": cons.get("queue_len"),
                "want": cons.get("want"),
                "skip": cons.get("skip"),
                "top_items": [
                    {"state": x.get("state"), "building": x.get("building"), "slots_free": x.get("slots_free")}
                    for x in (cons.get("items") or [])[:4]
                ],
            },
        }
    else:
        out["industry"] = ind
    if isinstance(arm, dict):
        out["army"] = {
            "divisions": arm.get("divisions"),
            "in_training": arm.get("in_training"),
            "cap": arm.get("cap"),
            "binding": arm.get("binding"),
            "problems": arm.get("problems") or [],
            "actions_summary": [
                {"action": a.get("action"), "count": a.get("count")}
                for a in (arm.get("actions") or [])[:4]
                if isinstance(a, dict)
            ],
        }
    else:
        out["army"] = arm
    if isinstance(foc, dict):
        out["focus"] = {
            "running": foc.get("running"),
            "action": foc.get("action"),
            "problems": foc.get("problems") or [],
        }
    else:
        out["focus"] = foc
    return out


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _t_mio(g, q, tag):
    out = _mio.list_mios(
        g, tag,
        include_traits=bool(q.get("include_traits", True)),
        include_policies=bool(q.get("include_policies", True)),
        filter_text=q.get("filter"),
    )
    if isinstance(out, dict):
        pl = _safe(lambda: _ma.list_production_manufacturers(g, tag), None)
        if isinstance(pl, dict):
            out["production_lines"] = pl.get("lines") or []
    return out


def _t_subdoctrines(g, q, tag):
    out = _sd.subdoctrine_status(g, tag=tag)
    if isinstance(out, dict) and bool(q.get("include_catalog", True) or q.get("all") or q.get("full")):
        svc = q.get("service") or q.get("filter")
        out["catalog"] = _safe(lambda: _sd.list_subdoctrines(g, service=svc, tag=tag), None)
    return out


def enrich_armies_training(g, tag, out_arm):
    """为 `armies` 深查主题附带各集团军的演习与 Shift-演习状态。"""
    tr = _safe(lambda: _at.get_training_status(g, tag=tag), None)
    if isinstance(tr, dict) and tr.get("ok"):
        out_arm["training"] = tr.get("groups") or []
    return out_arm


EXT_TOPIC_HANDLERS = {
    "mio": _t_mio,
    "subdoctrines": _t_subdoctrines,
}
