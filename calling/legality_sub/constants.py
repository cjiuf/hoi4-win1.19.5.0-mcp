# -*- coding: utf-8 -*-
"""玩家合法性校验常量与内存偏移定义（偏移单一真源取自 `calling/offsets.py`）。"""
from __future__ import annotations

import config
import offsets as _O

GAME = config.game_dir(required=False)

AL_RANK = _O.LEADER_AL_RANK                 # 1.19.5 将领军衔字段偏移
RANKS = {0: "field_marshal", 1: "corps_commander", 2: "navy_leader"}
CO_POLITICS = _O.CO_POLITICS
PO_RULING_SUB = _O.PO_RULING_SUB
PARTY_IDEOLOGY_TOKEN = _O.LEADER_PARTY_IDEOLOGY_TOKEN
PARTY_IDEO_GROUP = _O.LEADER_PARTY_IDEO_GROUP          # CPoliticalParty -> CIdeologyGroup* (PE)
IDEO_GROUP_KEY = _O.LEADER_IDEO_GROUP_KEY              # CIdeologyGroup -> std::string 键 (PE)

# 已接入零注入精确探测的 DLC：明确不在 active_dlcs 中时 `has_dlc` 确定返回 False
KNOWN_PROBED_DLCS = frozenset({"La Resistance", "Gotterdammerung"})

# 角色定义块内的合法将领角色键（保持原扫描顺序）
LEADER_ROLES = ("field_marshal", "corps_commander", "navy_leader")
