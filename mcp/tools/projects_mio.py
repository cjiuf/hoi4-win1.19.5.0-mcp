# -*- coding: utf-8 -*-
"""实验设施/特别科研项目写操作、军工机构（MIO）与驻军法案（Occupation Law）Full 工具薄壳。"""
from __future__ import annotations

from game_model import garrison as _gar
from game_model import mio as _mio

from .common import TAG, _INT, _STR, ensure_cmd_backend as _ensure_cmd_backend, game, tool

_BOOL = {"type": "boolean"}
_DRY = dict(_BOOL, description="true=仅预检不注入命令")


# ------------------------------------------------------------------ 特别科研项目与科学家（6）
@tool(
    "hoi4_recruit_scientist",
    "Recruit a scientist character into the country's scientist pool.",
    dict(TAG, character=_STR, dry_run=_DRY),
    ["character"],
)
def _recruit_scientist(a):
    return game().recruit_scientist(a["character"], tag=a.get("tag"), dry_run=bool(a.get("dry_run", False)))


@tool(
    "hoi4_attach_scientist",
    "Attach a recruited scientist to an experimental facility (land/air/naval/nuclear).",
    dict(TAG, facility=_STR, scientist=_STR, flag=_INT, dry_run=_DRY),
    ["facility", "scientist"],
)
def _attach_scientist(a):
    raw_flag = a.get("flag")
    eff_flag = 1 if raw_flag is None else int(raw_flag)
    return game().attach_scientist(
        a["facility"], a["scientist"],
        flag=eff_flag,
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
    )


@tool(
    "hoi4_unattach_scientist",
    "Detach a scientist from an experimental facility.",
    dict(TAG, scientist=_STR, facility=_STR, dry_run=_DRY),
    ["scientist", "facility"],
)
def _unattach_scientist(a):
    return game().unattach_scientist(
        a["scientist"], a["facility"], tag=a.get("tag"), dry_run=bool(a.get("dry_run", False))
    )


@tool(
    "hoi4_start_special_project",
    "Start a special project in the specified experimental facility.",
    dict(TAG, facility=_STR, project=_STR, dry_run=_DRY),
    ["facility", "project"],
)
def _start_special_project(a):
    return game().start_special_project(
        a["facility"], a["project"], tag=a.get("tag"), dry_run=bool(a.get("dry_run", False))
    )


@tool(
    "hoi4_stop_special_project",
    "Stop an ongoing special project.",
    dict(TAG, project=_STR, dry_run=_DRY),
    ["project"],
)
def _stop_special_project(a):
    return game().stop_special_project(a["project"], tag=a.get("tag"), dry_run=bool(a.get("dry_run", False)))


@tool(
    "hoi4_select_prototype_reward",
    "Choose a prototype iteration reward option for a special project (pass option_token_id from reward definitions; option_index kept as legacy alias).",
    dict(TAG, project=_STR, reward_id=_INT, option_token_id=_INT, option_index=_INT, dry_run=_DRY),
    ["project", "reward_id"],
)
def _select_prototype_reward(a):
    tok = a.get("option_token_id")
    idx = a.get("option_index")
    return game().select_prototype_reward(
        a["project"],
        int(a["reward_id"]),
        option_index=int(idx) if idx is not None else 0,
        option_token_id=int(tok) if tok is not None else None,
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
    )


# ------------------------------------------------------------------ 军工机构 MIO（8）
@tool(
    "hoi4_mios",
    "List Military Industrial Organizations (MIO) with points, size, funds, traits, queue and policies.",
    dict(TAG, filter=_STR, include_traits=_BOOL, include_policies=_BOOL),
)
def _mios(a):
    return _mio.list_mios(
        game(),
        a.get("tag"),
        include_traits=bool(a.get("include_traits", True)),
        include_policies=bool(a.get("include_policies", True)),
        filter_text=a.get("filter"),
    )


@tool(
    "hoi4_mio_queue_trait",
    "Add an MIO trait to the organisation queue (engine auto-spends available trait points).",
    dict(TAG, org=_STR, trait=_STR, dry_run=_DRY),
    ["org", "trait"],
)
def _mio_queue_trait(a):
    return _mio.add_trait_to_queue(
        game(), a["org"], a["trait"], a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )


@tool(
    "hoi4_mio_remove_trait",
    "Remove a trait from the MIO queue.",
    dict(TAG, org=_STR, trait=_STR, dry_run=_DRY),
    ["org", "trait"],
)
def _mio_remove_trait(a):
    return _mio.remove_trait_from_queue(
        game(), a["org"], a["trait"], a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )


@tool(
    "hoi4_mio_move_trait",
    "Move a queued trait to a 0-based position in the MIO queue.",
    dict(TAG, org=_STR, trait=_STR, position=_INT, dry_run=_DRY),
    ["org", "trait", "position"],
)
def _mio_move_trait(a):
    return _mio.move_trait_in_queue(
        game(), a["org"], a["trait"], int(a["position"]), a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )


@tool(
    "hoi4_mio_attach_policy",
    "Attach an allowed policy (mio_policy_* key or token_id) to an MIO.",
    dict(TAG, org=_STR, policy=_STR, dry_run=_DRY),
    ["org", "policy"],
)
def _mio_attach_policy(a):
    return _mio.attach_policy(
        game(), a["org"], a["policy"], a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )


@tool(
    "hoi4_mio_set_auto_update",
    "Enable or disable automatic design updates for an MIO.",
    dict(TAG, org=_STR, enabled=_BOOL, dry_run=_DRY),
    ["org", "enabled"],
)
def _mio_set_auto_update(a):
    return _mio.set_auto_update(
        game(), a["org"], bool(a["enabled"]), a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )


@tool(
    "hoi4_mio_production_lines",
    "List military production lines and their currently assigned MIO manufacturer handles.",
    dict(TAG),
)
def _mio_prod_lines(a):
    from game_model import mio_assign as _ma
    return _ma.list_production_manufacturers(game(), a.get("tag"))


@tool(
    "hoi4_mio_set_manufacturer",
    "Assign (or clear with mio='none') an MIO manufacturer to a military production line (index, handle, or equipment key).",
    dict(TAG, line=_STR, mio=_STR, dry_run=_DRY),
    ["line", "mio"],
)
def _mio_set_manufacturer(a):
    from game_model import mio_assign as _ma
    return _ma.set_production_manufacturer(
        game(), a["line"], a["mio"], a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )


# ------------------------------------------------------------------ 驻军法案 Occupation Law（4）
@tool(
    "hoi4_occupation_laws",
    "Read the country's current default occupation law and all available occupation laws.",
    TAG,
)
def _occupation_laws(a):
    return _gar.list_occupation_laws(game(), a.get("tag"))


@tool(
    "hoi4_set_occupation_policy",
    "Set the country's default occupation law (e.g. local_police_force_garrison, military_governor_occupation).",
    dict(TAG, law=_STR, dry_run=_DRY),
    ["law"],
)
def _set_occupation_policy(a):
    return _gar.set_default_occupation_policy(
        game(), a["law"], a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )


@tool(
    "hoi4_set_target_occupation_policy",
    "Override the occupation law for a specific occupied country tag (empty law clears override).",
    dict(TAG, target_tag=_STR, law=_STR, dry_run=_DRY),
    ["target_tag", "law"],
)
def _set_target_occupation_policy(a):
    return _gar.set_target_occupation_policy(
        game(), a["target_tag"], a["law"], a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )


@tool(
    "hoi4_set_state_occupation_policy",
    "Override the occupation law for a single state id (empty law clears override).",
    dict(TAG, state_id=_INT, law=_STR, dry_run=_DRY),
    ["state_id", "law"],
)
def _set_state_occupation_policy(a):
    return _gar.set_state_occupation_policy(
        game(), int(a["state_id"]), a["law"], a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=_ensure_cmd_backend(),
    )
