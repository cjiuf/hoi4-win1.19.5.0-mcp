# -*- coding: utf-8 -*-
"""cmdwin 常量表、命令参数规格、19 项多态外交目录与 profile 动态同步。"""
from __future__ import annotations

import sys

import offsets_win as _OW

# ------------------------------------------------------------- 核心命令常量
FN_POST = _OW.CMD_FN_POST
IDLER_VT_SESSION = _OW.CMD_IDLER_VT_SESSION
IDLER_VT_TAG = _OW.CMD_IDLER_VT_TAG
CTOR_SET_NATIONAL_FOCUS = _OW.CMD_CTOR_SET_NATIONAL_FOCUS
VT_SET_NATIONAL_FOCUS = _OW.CMD_VT_SET_NATIONAL_FOCUS
CTOR_DROP_NATIONAL_FOCUS = _OW.CMD_CTOR_DROP_NATIONAL_FOCUS
VT_DROP_NATIONAL_FOCUS = _OW.CMD_VT_DROP_NATIONAL_FOCUS
SIZE_DROP_NATIONAL_FOCUS = _OW.CMD_SIZE_DROP_NATIONAL_FOCUS
CTOR_SET_RESEARCH = _OW.CMD_CTOR_SET_RESEARCH
VT_SET_RESEARCH = _OW.CMD_VT_SET_RESEARCH
CANEXEC_SET_RESEARCH = _OW.CMD_CANEXEC_SET_RESEARCH
CTOR_ADD_CONSTRUCTION = _OW.CMD_CTOR_ADD_CONSTRUCTION
VT_ADD_CONSTRUCTION = _OW.CMD_VT_ADD_CONSTRUCTION
VT_BUILDING_REF = _OW.CMD_VT_BUILDING_REF
OP_NEW = _OW.CMD_OP_NEW
OP_DELETE = _OW.CMD_OP_DELETE
FN_NOOP_DTOR = _OW.CMD_FN_NOOP_DTOR

VT_ADD_ADVISOR = _OW.CMD_VT_ADD_ADVISOR
ADD_ADVISOR_SIZE = _OW.CMD_ADD_ADVISOR_SIZE
CTOR_ADD_ADVISOR = _OW.CMD_CTOR_ADD_ADVISOR
CANEXEC_ADD_ADVISOR = _OW.CMD_CANEXEC_ADD_ADVISOR

VT_UNLOCK_DOCTRINE = _OW.CMD_VT_UNLOCK_DOCTRINE
UNLOCK_DOCTRINE_SIZE = _OW.CMD_UNLOCK_DOCTRINE_SIZE
CTOR_UNLOCK_DOCTRINE = _OW.CMD_CTOR_UNLOCK_DOCTRINE
CANEXEC_UNLOCK_DOCTRINE = _OW.CMD_CANEXEC_UNLOCK_DOCTRINE

VT_REMOVE_CONVEYOR_LINE = _OW.CMD_VT_REMOVE_CONVEYOR_LINE
CTOR_REMOVE_CONVEYOR_LINE = _OW.CMD_CTOR_REMOVE_CONVEYOR_LINE
CANEXEC_REMOVE_CONVEYOR_LINE = _OW.CMD_CANEXEC_REMOVE_CONVEYOR_LINE
SIZE_REMOVE_CONVEYOR_LINE = _OW.CMD_SIZE_REMOVE_CONVEYOR_LINE
VT_REMOVE_CONVEYOR = _OW.CMD_VT_REMOVE_CONVEYOR
CTOR_REMOVE_CONVEYOR = _OW.CMD_CTOR_REMOVE_CONVEYOR
CANEXEC_REMOVE_CONVEYOR = _OW.CMD_CANEXEC_REMOVE_CONVEYOR
SIZE_REMOVE_CONVEYOR = _OW.CMD_SIZE_REMOVE_CONVEYOR

VT_SET_PROD_LINE = _OW.CMD_VT_SET_PROD_LINE
CTOR_SET_PROD_LINE = _OW.CMD_CTOR_SET_PROD_LINE
CANEXEC_SET_PROD_LINE = _OW.CMD_CANEXEC_SET_PROD_LINE
SIZE_SET_PROD_LINE = _OW.CMD_SIZE_SET_PROD_LINE

CTOR_DECLARE_WAR = _OW.CMD_CTOR_DECLARE_WAR
VT_DECLARE_WAR = _OW.CMD_VT_DECLARE_WAR
VT_DIPLO_CMD = _OW.CMD_VT_DIPLO_CMD
FN_DIPLO_VALIDATE = _OW.CMD_FN_DIPLO_VALIDATE
SCOPE_MAGIC = _OW.CMD_SCOPE_MAGIC
DECLARE_WAR_FLAG_OFF = _OW.CMD_DECLARE_WAR_FLAG_OFF

VT_GENERATE_WARGOAL = _OW.CMD_VT_GENERATE_WARGOAL
CTOR_GENERATE_WARGOAL_DEFAULT = _OW.CMD_CTOR_GENERATE_WARGOAL_DEFAULT
GENERATE_WARGOAL_SIZE = _OW.CMD_GENERATE_WARGOAL_SIZE

VT_SET_GAME_SPEED = _OW.CMD_VT_SET_GAME_SPEED
CTOR_SET_GAME_SPEED = _OW.CMD_CTOR_SET_GAME_SPEED
SIZE_SET_GAME_SPEED = _OW.CMD_SIZE_SET_GAME_SPEED
CANEXEC_SET_GAME_SPEED = _OW.CMD_CANEXEC_SET_GAME_SPEED
VT_INCREASE_GAME_SPEED = _OW.CMD_VT_INCREASE_GAME_SPEED

# 工具层默认放开全部 5 档合法速度（0..4 对应 UI 1..5 速）；如需旧版 UI 4 速硬上限，设 HOI4_CLAMP_MAX_SPEED=1
import os as _os
MAX_TOOL_ENGINE_SPEED = 3 if _os.environ.get("HOI4_CLAMP_MAX_SPEED", "0").strip().lower() in ("1", "true", "yes", "on") else 4
_DEFAULT_SPEED_SECONDS = (2.0, 0.5, 0.2, 0.1, 0.0)

# --------------------------------------------------------- 通用多态外交动作表
_DIPLO_ROWS = (
    ("improve_relation", "CImproveRelationAction", "DIPLO_ACT_IMPROVE_RELATION", "改善双边关系"),
    ("non_aggression_pact", "CNonAggressionPactAction", "DIPLO_ACT_NON_AGGRESSION", "签订互不侵犯条约"),
    ("military_access", "CMilitaryAccessAction", "DIPLO_ACT_MIL_ACCESS", "请求军事通行权"),
    ("offer_military_access", "COfferMilitaryAccessAction", "DIPLO_ACT_OFFER_MIL_ACCESS", "授予军事通行权"),
    ("guarantee", "CGuaranteeAction", "DIPLO_ACT_GUARANTEE", "保障独立"),
    ("docking_rights", "CDockingRightsAction", "DIPLO_ACT_DOCKING_RIGHTS", "请求海军停靠权"),
    ("offer_docking_rights", "COfferDockingRightsAction", "DIPLO_ACT_OFFER_DOCKING_RIGHTS", "授予海军停靠权"),
    ("air_base_access", "CAirBaseAccessAction", "DIPLO_ACT_AIR_BASE_ACCESS", "请求空军基地使用权"),
    ("offer_air_base_access", "COfferAirBaseAccessAction", "DIPLO_ACT_OFFER_AIR_BASE_ACCESS", "授予空军基地使用权"),
    ("call_ally", "CCallAllyAction", "DIPLO_ACT_CALL_ALLY", "呼叫盟友参战"),
    ("join_ally", "CJoinAllyAction", "DIPLO_ACT_JOIN_ALLY", "主动加入盟友战争"),
    ("embargo", "CEmbargoAction", "DIPLO_ACT_EMBARGO", "实施贸易禁运"),
    ("send_attache", "CSendAttacheAction", "DIPLO_ACT_SEND_ATTACHE", "派遣军事顾问/武官"),
    ("recall_volunteers", "CRecallVolunteerAction", "DIPLO_ACT_RECALL_VOLUNTEERS", "召回志愿军"),
    ("boost_party_popularity", "CBoostPartyPopularityAction", "DIPLO_ACT_BOOST_POPULARITY", "意识形态宣传/提升政党支持率"),
    ("increase_autonomy", "CIncreaseAutonomyAction", "DIPLO_ACT_INCREASE_AUTONOMY", "提高自治度"),
    ("reduce_autonomy", "CReduceAutonomyAction", "DIPLO_ACT_REDUCE_AUTONOMY", "降低傀儡自治度/吞并附庸"),
    ("request_puppet_forces", "CRequestPuppetForcesAction", "DIPLO_ACT_REQUEST_PUPPET_FORCES", "征调傀儡国部队"),
    ("return_expeditionary_forces", "CReturnAllExpeditionaryForcesAction", "DIPLO_ACT_RETURN_EXPEDITIONARY", "归还全部远征军"),
    ("join_faction", "CJoinFactionAction", "DIPLO_ACT_JOIN_FACTION", "申请加入目标阵营"),
    ("offer_join_faction", "COfferJoinFactionAction", "DIPLO_ACT_OFFER_JOIN_FACTION", "邀请目标国加入己方阵营"),
    ("leave_faction", "CLeaveFactionAction", "DIPLO_ACT_LEAVE_FACTION", "离开当前阵营"),
    ("assume_faction_leadership", "CAssumeFactionLeadershipAction", "DIPLO_ACT_ASSUME_FACTION_LEAD", "接管阵营领导权"),
    ("kick_from_faction", "CKickFromFactionAction", "DIPLO_ACT_KICK_FACTION", "将目标国踢出阵营"),
    ("dismantle_faction", "CDismantleFactionAction", "DIPLO_ACT_DISMANTLE_FACTION", "解散当前阵营"),
    ("naval_blockade", "CNavalBlockadeAction", "DIPLO_ACT_NAVAL_BLOCKADE", "实施海上封锁"),
    ("request_market_access", "CRequestMarketAccessRightsAction", "DIPLO_ACT_MARKET_ACCESS", "请求国际军火市场准入"),
    ("request_license_access", "CRequestAccessToLicenseProductionAction", "DIPLO_ACT_LICENSE_ACCESS", "请求生产许可证准入"),
    ("peace_proposal", "CPeaceProposalAction", "DIPLO_ACT_PEACE_PROPOSAL", "发起和平建议/有条件停战"),
    ("transfer_spymaster", "CTransferSpyMasterAction", "DIPLO_ACT_TRANSFER_SPYMASTER", "移交阵营间谍大师"),
    ("transfer_head_of_operations", "CTransferHeadOfOperationsAction", "DIPLO_ACT_TRANSFER_OPS_HEAD", "移交阵营情报行动主管"),
    ("transfer_head_of_cryptology", "CTransferHeadOfCryptologyAction", "DIPLO_ACT_TRANSFER_CRYPTO_HEAD", "移交阵营密码主管"),
    ("transfer_head_of_counter_intel", "CTransferHeadOfCounterIntelAction", "DIPLO_ACT_TRANSFER_CI_HEAD", "移交阵营反间谍主管"),
)

DIPLO_ACTION_SPECS = {
    key: {
        "class": cls_name,
        "vt": getattr(_OW, f"{prefix}_VT"),
        "ctor": getattr(_OW, f"{prefix}_CTOR"),
        "size": getattr(_OW, f"{prefix}_SIZE"),
        "desc": desc,
    }
    for key, cls_name, prefix, desc in _DIPLO_ROWS
}

# --------------------------------------------------------- 通用命令构造元数据
ARG_TAGPTR = "tagptr"
ARG_PTR = "ptr"
ARG_INT = "int"
ARG_HANDLEPTR = "handleptr"
ARG_STRING = "string"

ARGSPEC = {
    "CSetNationalFocusCommand": {"tag": 1, "focus_ptr": 2},
    "CDropCurrentNationalFocusCommand": {"tag": 1},
    "CSetContinuousFocusCommand": {"tag": 1, "focus_ptr": 2},
    "CDropContinuousFocusCommand": {"tag": 1},
    "CSetResearchCommand": {"tag": 1, "tech_ptr": 2, "slot": 3, "flag": 4},
    "CSelectDecisionCommand": {"tag": 1, "decision_ptr": 2},
    "CAddIdeaCommand": {"tag": 1, "idea_ptr": 2},
    "CRemoveIdeaCommand": {"tag": 1, "idea_ptr": 2},
    "CReplaceIdeaCommand": {"tag": 1, "old_ptr": 2, "new_ptr": 3},
    "CRemoveConstructionCommand": {"tag": 1, "index": 2},
    "CCreateConveyorCommand": {"template_handle": 1, "priority": 2},
    "CCreateConveyorExtendedCommand": {"template_handle": 1, "priority": 2, "lines": 3, "state_id": 4},
    "CSetConveyorLocationCommand": {"conveyor_handle": 1, "province_id": 2},
    "CSetConveyorPriorityCommand": {"conveyor_handle": 1, "priority": 2},
    "CSetConveyorSeriesCommand": {"conveyor_handle": 1, "series": 2},
    "CAddConveyorLineCommand": {"conveyor_handle": 1, "count": 2},
    "CRemoveConveyorLineCommand": {"line_handle": 1},
    "CDeployConveyorCommand": {"conveyor_handle": 1},
    "CRemoveConveyorCommand": {"conveyor_handle": 1},
    "CSetProductionLineAmountToProduceCommand": {"line": 1, "amount": 2},
    "CSetProductionLineCommand": {"line": 1, "variant": 2},
    "CAddProductionLineFactoriesCommand": {"line_id": 1, "amount": 2},
    "CAddProductionLineCommand": {"tag": 1, "variant_handle": 2, "mio_handle": 3, "move_to_front": 4},
    "CRemoveProductionLineCommand": {"line_handle": 1},
    "CSetArmyLeaderCommand": {"arg0": 1, "arg1": 2, "arg2": 3},
    "CCreateUnitLeaderCommand": {"tag": 1, "leader_type": 2},
    "CUpdateDivisionTemplateCommand": {"arg0": 1, "arg1": 2},
    "CUnlockGrandDoctrineCommand": {"tag": 1, "doctrine_ptr": 2},
    "CSetGameSpeedCommand": {"speed": 1},
}

ARG_KIND = {
    "CSetNationalFocusCommand": {1: ARG_TAGPTR, 2: ARG_PTR},
    "CDropCurrentNationalFocusCommand": {1: ARG_TAGPTR},
    "CSetContinuousFocusCommand": {1: ARG_TAGPTR, 2: ARG_PTR},
    "CDropContinuousFocusCommand": {1: ARG_TAGPTR},
    "CSetResearchCommand": {1: ARG_TAGPTR, 2: ARG_PTR, 3: ARG_INT, 4: ARG_INT},
    "CSelectDecisionCommand": {1: ARG_TAGPTR, 2: ARG_PTR},
    "CAddIdeaCommand": {1: ARG_TAGPTR, 2: ARG_PTR},
    "CRemoveIdeaCommand": {1: ARG_TAGPTR, 2: ARG_PTR},
    "CReplaceIdeaCommand": {1: ARG_TAGPTR, 2: ARG_PTR, 3: ARG_PTR},
    "CRemoveConstructionCommand": {1: ARG_TAGPTR, 2: ARG_INT},
    "CCreateConveyorCommand": {1: ARG_HANDLEPTR, 2: ARG_INT},
    "CCreateConveyorExtendedCommand": {1: ARG_HANDLEPTR, 2: ARG_INT, 3: ARG_INT, 4: ARG_INT},
    "CSetConveyorLocationCommand": {1: ARG_HANDLEPTR, 2: ARG_INT},
    "CSetConveyorPriorityCommand": {1: ARG_HANDLEPTR, 2: ARG_INT},
    "CSetConveyorSeriesCommand": {1: ARG_HANDLEPTR, 2: ARG_INT},
    "CAddConveyorLineCommand": {1: ARG_HANDLEPTR, 2: ARG_INT},
    "CRemoveConveyorLineCommand": {1: ARG_HANDLEPTR},
    "CDeployConveyorCommand": {1: ARG_HANDLEPTR},
    "CRemoveConveyorCommand": {1: ARG_HANDLEPTR},
    "CSetProductionLineAmountToProduceCommand": {1: ARG_HANDLEPTR, 2: ARG_INT},
    "CSetProductionLineCommand": {1: ARG_HANDLEPTR, 2: ARG_HANDLEPTR},
    "CAddProductionLineFactoriesCommand": {1: ARG_HANDLEPTR, 2: ARG_INT},
    "CAddProductionLineCommand": {1: ARG_TAGPTR, 2: ARG_HANDLEPTR, 3: ARG_HANDLEPTR, 4: ARG_INT},
    "CRemoveProductionLineCommand": {1: ARG_HANDLEPTR},
    "CCreateUnitLeaderCommand": {1: ARG_TAGPTR, 2: ARG_INT},
    "CUnlockGrandDoctrineCommand": {1: ARG_TAGPTR, 2: ARG_PTR},
    "CSetGameSpeedCommand": {1: ARG_INT},
}

SPEC_PATCH = {
    "CAddProductionLineCommand": dict(
        args=4,
        fields=[
            {"offset": 0x28, "size": 4, "arg": 1, "kind": "deref"},
            {"offset": 0x2C, "size": 8, "arg": 2, "kind": "handle"},
            {"offset": 0x34, "size": 8, "arg": 3, "kind": "handle"},
            {"offset": 0x3C, "size": 1, "arg": 4, "kind": "bool"},
        ],
    ),
    "CRemoveProductionLineCommand": dict(
        args=1,
        fields=[{"offset": 0x28, "size": 8, "arg": 1, "kind": "handle"}],
    ),
    "CSetProductionLineCommand": dict(
        vt=VT_SET_PROD_LINE, ctor=CTOR_SET_PROD_LINE, size=SIZE_SET_PROD_LINE, args=2,
        fields=[
            {"offset": 0x28, "size": 8, "arg": 1, "kind": "handle"},
            {"offset": 0x30, "size": 8, "arg": 2, "kind": "handle"},
        ],
    ),
    "CSetGameSpeedCommand": dict(
        vt=VT_SET_GAME_SPEED, ctor=CTOR_SET_GAME_SPEED, size=SIZE_SET_GAME_SPEED, args=1,
        fields=[{"offset": 0x28, "size": 4, "arg": 1, "kind": "int"}],
    ),
    "CRemoveConveyorLineCommand": dict(
        vt=VT_REMOVE_CONVEYOR_LINE, ctor=CTOR_REMOVE_CONVEYOR_LINE, size=SIZE_REMOVE_CONVEYOR_LINE, args=1,
        fields=[{"offset": 0x28, "size": 8, "arg": 1, "kind": "handle"}],
    ),
    "CRemoveConveyorCommand": dict(
        vt=VT_REMOVE_CONVEYOR, ctor=CTOR_REMOVE_CONVEYOR, size=SIZE_REMOVE_CONVEYOR, args=1,
        fields=[{"offset": 0x28, "size": 8, "arg": 1, "kind": "handle"}],
    ),
}

WIN_SAFE = {
    "CSetNationalFocusCommand", "CDropCurrentNationalFocusCommand",
    "CSetContinuousFocusCommand", "CDropContinuousFocusCommand",
    "CSetResearchCommand", "CSelectDecisionCommand",
    "CAddIdeaCommand", "CRemoveIdeaCommand", "CReplaceIdeaCommand",
    "CRemoveConstructionCommand",
    "CCreateConveyorCommand", "CCreateConveyorExtendedCommand",
    "CSetConveyorLocationCommand", "CSetConveyorPriorityCommand",
    "CSetConveyorSeriesCommand", "CAddConveyorLineCommand",
    "CRemoveConveyorLineCommand", "CDeployConveyorCommand", "CRemoveConveyorCommand",
    "CSetProductionLineAmountToProduceCommand", "CSetProductionLineCommand",
    "CAddProductionLineFactoriesCommand", "CAddProductionLineCommand",
    "CRemoveProductionLineCommand",
    "CSetArmyLeaderCommand", "CCreateUnitLeaderCommand",
    "CAddAdvisorCommand", "CUnlockGrandDoctrineCommand",
    "CGenerateWarGoalAction",
    "CAttachAirWingToArmyCommand", "CStratAirSetMissionCommand", "CStratAirTransferCommand",
    "CUpdateDivisionTemplateCommand",
    "CNavalMissionSetTypeCommand", "CNavalMissionAddRegionCommand", "CNavalMissionRemoveRegionCommand",
    "CSetGameSpeedCommand",
}

_ANCHOR_OVERLAY = (
    ("FN_POST", "FN_POST"), ("OP_NEW", "OP_NEW"), ("FN_NOOP_DTOR", "FN_NOOP_DTOR"),
    ("VT_BUILDING_REF", "VT_BUILDING_REF"), ("VT_DECLARE_WAR", "VT_DECLARE_WAR"),
    ("VT_DIPLO_CMD", "VT_DIPLO_CMD"), ("FN_DIPLO_VALIDATE", "FN_DIPLO_VALIDATE"),
    ("VT_GENERATE_WARGOAL", "VT_GENERATE_WARGOAL"),
)
_CMD_OVERLAY = (
    ("VT_SET_NATIONAL_FOCUS", "CSetNationalFocusCommand", "vt"),
    ("CTOR_SET_NATIONAL_FOCUS", "CSetNationalFocusCommand", "ctor"),
    ("VT_DROP_NATIONAL_FOCUS", "CDropCurrentNationalFocusCommand", "vt"),
    ("CTOR_DROP_NATIONAL_FOCUS", "CDropCurrentNationalFocusCommand", "ctor"),
    ("SIZE_DROP_NATIONAL_FOCUS", "CDropCurrentNationalFocusCommand", "size"),
    ("VT_SET_RESEARCH", "CSetResearchCommand", "vt"),
    ("CTOR_SET_RESEARCH", "CSetResearchCommand", "ctor"),
    ("CANEXEC_SET_RESEARCH", "CSetResearchCommand", "can_execute"),
    ("VT_ADD_CONSTRUCTION", "CAddConstructionCommand", "vt"),
    ("CTOR_ADD_CONSTRUCTION", "CAddConstructionCommand", "ctor"),
    ("VT_ADD_ADVISOR", "CAddAdvisorCommand", "vt"),
    ("ADD_ADVISOR_SIZE", "CAddAdvisorCommand", "size"),
    ("CTOR_ADD_ADVISOR", "CAddAdvisorCommand", "ctor"),
    ("CANEXEC_ADD_ADVISOR", "CAddAdvisorCommand", "can_execute"),
    ("VT_UNLOCK_DOCTRINE", "CUnlockGrandDoctrineCommand", "vt"),
    ("UNLOCK_DOCTRINE_SIZE", "CUnlockGrandDoctrineCommand", "size"),
    ("CTOR_UNLOCK_DOCTRINE", "CUnlockGrandDoctrineCommand", "ctor"),
    ("CANEXEC_UNLOCK_DOCTRINE", "CUnlockGrandDoctrineCommand", "can_execute"),
    ("VT_SET_GAME_SPEED", "CSetGameSpeedCommand", "vt"),
    ("CTOR_SET_GAME_SPEED", "CSetGameSpeedCommand", "ctor"),
    ("SIZE_SET_GAME_SPEED", "CSetGameSpeedCommand", "size"),
    ("CANEXEC_SET_GAME_SPEED", "CSetGameSpeedCommand", "can_execute"),
    ("VT_INCREASE_GAME_SPEED", "CIncreaseGameSpeedCommand", "vt"),
    ("VT_SET_PROD_LINE", "CSetProductionLineCommand", "vt"),
    ("CTOR_SET_PROD_LINE", "CSetProductionLineCommand", "ctor"),
    ("CANEXEC_SET_PROD_LINE", "CSetProductionLineCommand", "can_execute"),
    ("SIZE_SET_PROD_LINE", "CSetProductionLineCommand", "size"),
    ("VT_REMOVE_CONVEYOR_LINE", "CRemoveConveyorLineCommand", "vt"),
    ("CTOR_REMOVE_CONVEYOR_LINE", "CRemoveConveyorLineCommand", "ctor"),
    ("CANEXEC_REMOVE_CONVEYOR_LINE", "CRemoveConveyorLineCommand", "can_execute"),
    ("SIZE_REMOVE_CONVEYOR_LINE", "CRemoveConveyorLineCommand", "size"),
    ("VT_REMOVE_CONVEYOR", "CRemoveConveyorCommand", "vt"),
    ("CTOR_REMOVE_CONVEYOR", "CRemoveConveyorCommand", "ctor"),
    ("CANEXEC_REMOVE_CONVEYOR", "CRemoveConveyorCommand", "can_execute"),
    ("SIZE_REMOVE_CONVEYOR", "CRemoveConveyorCommand", "size"),
)


def _apply_profile() -> None:
    """从 calling/profile.py 同步最新 PE 版本的命令地址并回写到 cmdwin 门面。"""
    try:
        import profile as _prof
        loaded = _prof.load()
        if not loaded:
            return
        g = globals()
        for sym, anc in _ANCHOR_OVERLAY:
            g[sym] = _prof.anchor(anc, g[sym])
        for sym, cls_name, field in _CMD_OVERLAY:
            g[sym] = _prof.command_field(cls_name, field, g[sym])
        SPEC_PATCH["CSetProductionLineCommand"].update(
            vt=g["VT_SET_PROD_LINE"], ctor=g["CTOR_SET_PROD_LINE"], size=g["SIZE_SET_PROD_LINE"],
        )
        SPEC_PATCH["CSetGameSpeedCommand"].update(
            vt=g["VT_SET_GAME_SPEED"], ctor=g["CTOR_SET_GAME_SPEED"], size=g["SIZE_SET_GAME_SPEED"],
        )
        SPEC_PATCH["CRemoveConveyorLineCommand"].update(
            vt=g["VT_REMOVE_CONVEYOR_LINE"], ctor=g["CTOR_REMOVE_CONVEYOR_LINE"], size=g["SIZE_REMOVE_CONVEYOR_LINE"],
        )
        SPEC_PATCH["CRemoveConveyorCommand"].update(
            vt=g["VT_REMOVE_CONVEYOR"], ctor=g["CTOR_REMOVE_CONVEYOR"], size=g["SIZE_REMOVE_CONVEYOR"],
        )
        actions = loaded.get("actions") or {}
        for key, cls_name, _, _ in _DIPLO_ROWS:
            act = actions.get(cls_name)
            if isinstance(act, dict) and key in DIPLO_ACTION_SPECS:
                if act.get("vt"):
                    DIPLO_ACTION_SPECS[key]["vt"] = int(act["vt"])
                if act.get("ctor"):
                    DIPLO_ACTION_SPECS[key]["ctor"] = int(act["ctor"])
                if act.get("size"):
                    DIPLO_ACTION_SPECS[key]["size"] = int(act["size"])
        for mod_key in ("cmdwin", "calling.cmdwin"):
            facade = sys.modules.get(mod_key)
            if facade is not None:
                for sym, _ in _ANCHOR_OVERLAY:
                    setattr(facade, sym, g[sym])
                for sym, _, _ in _CMD_OVERLAY:
                    setattr(facade, sym, g[sym])
    except Exception as _e:
        import diag as _diag
        _diag.warn("cmdwin.apply_profile", _e)


_apply_profile()
