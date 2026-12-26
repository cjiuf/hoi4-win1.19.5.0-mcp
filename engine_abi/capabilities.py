# -*- coding: utf-8 -*-
"""Tier-0 / Tier-1 Fail-Closed 能力注册与熔断门禁。

设计目标：
  - 将全系统划分为 Tier-0 核心游玩环（6 域）与 Tier-1 扩展机制环（6+ 域，预留 mio/transport 等）；
  - 启动或版本切换（如 1.19.5 -> 1.20.2）时按域校验必需的 anchors / rtti / commands / fields；
  - 某个扩展域在新版本漂移时自动熔断禁用并给出精确缺失清单，绝不拖死核心游玩或静默写坏内存。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple


class CapabilityUnavailable(RuntimeError):
    """所请求的能力域在当前游戏版本未通过 ABI 校验时抛出的受控异常。"""

    def __init__(self, capability: str, missing: List[str], tier: int = 1):
        self.capability = capability
        self.missing = list(missing)
        self.tier = int(tier)
        super().__init__(
            f"能力域 '{capability}' (Tier-{tier}) 在当前版本已熔断，缺失符号: {', '.join(missing[:8])}"
        )


@dataclass(frozen=True)
class CapabilitySpec:
    """单个能力域的最小依赖声明。"""

    name: str
    tier: int  # 0 = 核心游玩环, 1 = 扩展机制环
    description: str
    required_anchors: Tuple[str, ...] = ()
    required_rtti: Tuple[str, ...] = ()
    required_commands: Tuple[str, ...] = ()
    required_actions: Tuple[str, ...] = ()
    required_fields: Tuple[str, ...] = ()


@dataclass
class CapabilityReport:
    """单个能力域的校验结论。"""

    name: str
    tier: int
    available: bool
    missing: List[str] = field(default_factory=list)
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "tier": self.tier,
            "available": self.available,
            "missing": list(self.missing),
            "description": self.description,
        }


# 默认 12 大能力域 + 未来预留扩展槽位（mio / transport）
DEFAULT_CAPABILITY_SPECS: Tuple[CapabilitySpec, ...] = (
    # --- Tier-0 核心游玩环 ---
    CapabilitySpec(
        name="session",
        tier=0,
        description="时钟、速度、暂停与基础命令通道",
        required_anchors=("G_GAMESTATE", "G_IDLER", "IDLER_PAUSED", "FN_POST", "OP_NEW"),
        required_commands=("CSetGameSpeedCommand",),
    ),
    CapabilitySpec(
        name="economy",
        tier=0,
        description="产线、建造队列与贸易",
        required_anchors=("CO_PRODUCTION_STATUS", "VT_MIL_LINE", "VT_BUILDING_LINE"),
        required_commands=("CAddConstructionCommand", "CAddProductionLineCommand", "CSetProductionLineCommand"),
    ),
    CapabilitySpec(
        name="politics_research",
        tier=0,
        description="国策、科研、学说、顾问、决议与事件弹窗",
        required_anchors=("CO_TECHNOLOGY_STATUS", "CO_POLITICAL_STATUS", "CO_FOCUS_TREE"),
        required_commands=("CSetNationalFocusCommand", "CSetResearchCommand", "CAddAdvisorCommand"),
    ),
    CapabilitySpec(
        name="military_land",
        tier=0,
        description="陆军编队、师模板、将领任命、征兵训练与实时陆战",
        required_anchors=("GS_COUNTRIES", "CO_DEPLOYMENT_STATUS"),
        required_rtti=("CArmy", "CUnit"),
        required_commands=("CUpdateDivisionTemplateCommand", "CSetArmyLeaderCommand"),
    ),
    CapabilitySpec(
        name="battleplan",
        tier=0,
        description="前线订单、进攻线、防御线、区域防卫与执行控制",
        required_rtti=("COrderGroupCommand",),
        required_commands=(
            "COrderNewFrontCommand",
            "COrderDeleteCommand",
            "COrderNewFallbackCommand",
            "CCreateAreaDefenseCommand",
            "CEditAreaDefenseStateCommand",
            "CSetAreaDefenseSettingCommand",
        ),
    ),
    CapabilitySpec(
        name="diplomacy_core",
        tier=0,
        description="宣战与正当化借口",
        required_anchors=("VT_DIPLO_CMD", "FN_DIPLO_VALIDATE"),
        required_actions=("CDeclareWarAction", "CGenerateWarGoalAction"),
    ),
    # --- Tier-1 扩展机制环 ---
    CapabilitySpec(
        name="variant_designer",
        tier=1,
        description="陆/空/海装备变体设计器",
        required_rtti=("CEquipmentVariant",),
        required_commands=("CCreateEquipmentVariantCommand", "CUpdateEquipmentVariantCommand"),
    ),
    CapabilitySpec(
        name="air_navy",
        tier=1,
        description="空军联队新建/任务/转场与海军舰队任务",
        required_anchors=("VT_AIRWING", "VT_FLEET", "VT_TASKFORCE"),
        required_rtti=("CEquipmentVariantPool",),
        required_commands=("CStratAirSetMissionCommand", "CDeployAirWingCommand", "CNavalMissionSetTypeCommand"),
    ),
    CapabilitySpec(
        name="assault_amphibious",
        tier=1,
        description="两栖登陆与空降突击",
        required_commands=("COrderSetInvasionSourceCommand", "CAddNavalInvasionTargetCommand"),
    ),
    CapabilitySpec(
        name="intelligence",
        tier=1,
        description="情报机构、升级、特工与秘密行动",
        required_rtti=("CIntelligenceAgency", "COperativeLeader"),
        required_commands=("CIntelligenceAgencyCreationCommand", "CIntelligenceAgencyUpgradeCommand"),
    ),
    CapabilitySpec(
        name="special_projects",
        tier=1,
        description="实验设施、科学家与特别工程",
        required_rtti=("CScientist",),
        required_commands=("CRecruitScientistCommand", "CStartProjectCommand"),
    ),
    CapabilitySpec(
        name="diplomacy_extended",
        tier=1,
        description="26 项通用多态外交动作、待决来件响应、控州/志愿军与和会自动化",
        required_anchors=("PEACE_DONE_VT", "PEACE_PASS_VT"),
        required_commands=("CIncomingDiplomaticActionActingCommand",),
        required_actions=(
            "CImproveRelationAction",
            "CNonAggressionPactAction",
            "CMilitaryAccessAction",
            "CJoinFactionAction",
            "CNavalBlockadeAction",
            "CAskForStateControlAction",
            "CSendVolunteerAction",
        ),
    ),
    # --- 未来预留扩展插槽（按需点亮） ---
    CapabilitySpec(
        name="sea_transport",
        tier=1,
        description="跨海海运增援高层封装（预留槽位）",
        required_commands=("CTransportUnitCommand",),
    ),
    CapabilitySpec(
        name="mio",
        tier=1,
        description="军工机构（MIO）特质队列、政策与产线制造机构分配",
        required_anchors=("MIO_VT_TRAIT_REF",),
        required_rtti=("COrganisation", "CPolicy"),
        required_commands=(
            "CAddIndustrialOrgTraitToQueueCommand",
            "CAttachPolicyToIndustrialOrgCommand",
            "CSetIndustrialManufacturerCommand",
        ),
    ),
    CapabilitySpec(
        name="occupation_laws",
        tier=1,
        description="占领区默认/目标国/单州驻军法案",
        required_rtti=("CCountryOccupationStatus", "COccupationLaw"),
        required_commands=(
            "CSetDefaultCountryOccupationPolicyCommand",
            "CSetOccupationPolicyCommand",
            "CSetStateOverrideOccupationPolicyCommand",
        ),
    ),
    CapabilitySpec(
        name="navy_extended",
        tier=1,
        description="海军指挥部挂将、舰队交战/维修/自动补充、合并与分离维修",
        required_rtti=("CNavyLeader", "CCustomizableBuildingItem"),
        required_commands=(
            "CAssignAdmiralToNavyHeadquarter",
            "CRemoveAdmiralFromNavyHeadquarter",
            "CSetFleetLeaderCommand",
            "CSetNavyEngagementCommand",
            "CNavyRepairModeCommand",
        ),
    ),
    CapabilitySpec(
        name="subdoctrines",
        tier=1,
        description="1.19.5 子学说与轨道精通",
        required_rtti=("CSubDoctrineTemplate",),
        required_commands=("CUnlockSubDoctrineCommand",),
    ),
    CapabilitySpec(
        name="naval_topology",
        tier=1,
        description="实时海区制海权（CNavalRegionDominance/CDominanceValues）与轻量海军局势拓扑图",
        required_anchors=("VT_FLEET", "VT_TASKFORCE"),
        required_rtti=("CStrategicRegion", "CNavalRegionDominance", "CDominanceValues"),
    ),
    CapabilitySpec(
        name="dll_bridge_ai",
        tier=1,
        description="进程内极薄 Rust DLL 主线程安全点（H1）与 AI 四大部长静音（H2/H3）底座",
        required_anchors=(
            "FN_SESSION_UPDATE",
            "SESSION_EXEC_BUSY_FLAG",
            "SESSION_SP_BYPASS",
            "SESSION_MACHINE_ID",
            "FN_COUNTRY_AI_GET_COUNTRY",
            "FN_COUNTRY_AI_IS_DISABLED",
            "FN_AI_DISPATCH_MODULES",
        ),
        required_rtti=(
            "CCountryAI",
            "CAICore",
            "CAIMilitaryMinister",
            "CAIInteriorMinister",
            "CAIPoliticalMinister",
            "CAIForeignMinister",
        ),
    ),
)


class CapabilityRegistry:
    """基于当前 Profile 与覆盖表评估各能力域是否可用。"""

    def __init__(self, specs: Iterable[CapabilitySpec] = DEFAULT_CAPABILITY_SPECS):
        self._specs: Dict[str, CapabilitySpec] = {s.name: s for s in specs}
        self._reports: Dict[str, CapabilityReport] = {}

    def register(self, spec: CapabilitySpec) -> None:
        """动态注册新扩展能力域（供未来 MIO / DLC 模块接入）。"""
        self._specs[spec.name] = spec

    def evaluate(
        self,
        profile: Optional[Dict[str, Any]],
        resolved_fields: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, CapabilityReport]:
        prof = profile or {}
        anchors = prof.get("anchors") or {}
        vtables = prof.get("vtables") or {}
        commands = prof.get("commands") or {}
        actions = prof.get("actions") or {}
        fields = resolved_fields or {}

        reports: Dict[str, CapabilityReport] = {}
        for name, spec in self._specs.items():
            missing = _check_spec_missing(spec, anchors, vtables, commands, actions, fields)
            reports[name] = CapabilityReport(
                name=name,
                tier=spec.tier,
                available=(len(missing) == 0),
                missing=missing,
                description=spec.description,
            )
        self._reports = reports
        return reports

    def is_available(self, name: str) -> bool:
        rep = self._reports.get(name)
        return True if rep is None else rep.available

    def require(self, name: str) -> None:
        rep = self._reports.get(name)
        if rep is not None and not rep.available:
            raise CapabilityUnavailable(rep.name, rep.missing, rep.tier)

    def summary(self) -> Dict[str, Any]:
        t0 = [r for r in self._reports.values() if r.tier == 0]
        t1 = [r for r in self._reports.values() if r.tier == 1]
        return {
            "tier0_ready": sum(1 for r in t0 if r.available),
            "tier0_total": len(t0),
            "tier1_ready": sum(1 for r in t1 if r.available),
            "tier1_total": len(t1),
            "degraded": [r.name for r in self._reports.values() if not r.available],
            "capabilities": {k: v.to_dict() for k, v in self._reports.items()},
        }


def _anchor_ok(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    return entry.get("value") is not None or bool(entry.get("values"))


def _check_spec_missing(
    spec: CapabilitySpec,
    anchors: Dict[str, Any],
    vtables: Dict[str, Any],
    commands: Dict[str, Any],
    actions: Dict[str, Any],
    fields: Dict[str, Any],
) -> List[str]:
    missing: List[str] = []
    for k in spec.required_anchors:
        if not _anchor_ok(anchors.get(k)) and fields.get(k) is None:
            missing.append(f"anchor:{k}")
    for cls in spec.required_rtti:
        if not vtables.get(cls):
            missing.append(f"rtti:{cls}")
    for cls in spec.required_commands:
        c = commands.get(cls)
        if not isinstance(c, dict) or not c.get("vt") or not c.get("size"):
            missing.append(f"cmd:{cls}")
    for cls in spec.required_actions:
        a = actions.get(cls)
        if not isinstance(a, dict) or not a.get("vt") or not a.get("ctor"):
            missing.append(f"action:{cls}")
    for f in spec.required_fields:
        if fields.get(f) is None:
            missing.append(f"field:{f}")
    return missing
