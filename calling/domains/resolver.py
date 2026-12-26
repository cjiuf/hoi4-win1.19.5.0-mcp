"""名称与句柄解析（含 charhandle/divhandle）、通用命令下发、数据库浏览与底层命令封装 Mixin。

核心解析与查询逻辑已下沉至 `_resolver_helpers.py`，本模块仅保留 `ResolverMixin` 薄门面。
"""
from __future__ import annotations

from commands import COMMANDS as _CMDS
from . import _resolver_helpers as _RH

_VERIFIED_NAMES = {"C" + k + "Command" for k in _CMDS}


class ResolverMixin:
    """名称与句柄解析（含 charhandle/divhandle）、通用命令下发、数据库浏览与底层命令封装 Mixin。"""

    DATABASE_ARRAYS = _RH.DATABASE_ARRAYS
    REF_TYPES = _RH.REF_TYPES
    OBJECT_BY_NAMEOFF = _RH.OBJECT_BY_NAMEOFF
    KIND_HELP = _RH.KIND_HELP
    COUNTRY_SUBSYSTEMS = _RH.COUNTRY_SUBSYSTEMS

    def player_commands(self, filter_text="", with_params=True):
        """列出全部玩家命令及其参数布局。"""
        return _RH.player_commands(self, _VERIFIED_NAMES, filter_text=filter_text, with_params=with_params)

    def list_database(self, which: str, filter_text="", limit=200):
        """按名称列出游戏静态数据库条目。"""
        return _RH.list_database(self, which, filter_text=filter_text, limit=limit)

    def browse_object(self, ptr, span=0x100):
        """高级探针：按 8 字节步长转储对象字段并解析类与字符串。"""
        return _RH.browse_object(self, ptr, span=span)

    def country_subsystems(self, tag=None):
        """列出 CCountry 的全部子系统指针及其内部数组。"""
        return _RH.country_subsystems(self, tag=tag)

    def resolve(self, spec, tag=None):
        """将 'kind:value' 引用解析为内存指针或 ID；整数与 0x... 原样返回。"""
        return _RH.resolve_ref(self, spec, tag=tag)

    def send_command(self, name: str, fields: dict = None, tag=None, force=False):
        """通用命令发送入口，支持 'kind:value' 参数解析与未验证偏移保护。"""
        return _RH.send_command(self, name, fields=fields, tag=tag, force=force)

    def command_help(self, name: str):
        """查询玩家命令的参数布局与期望引用格式。"""
        return _RH.command_help(self, name)

    def handle_of(self, ptr):
        """返回对象的 (type, id) 句柄。"""
        return _RH.handle_of(self, ptr)

    def character_handle(self, key, tag=None):
        """解析角色键对应的 CCharacter 句柄。"""
        return _RH.character_handle(self, key, tag=tag)

    def division_handle(self, index_or_ptr, tag=None):
        """解析师对象句柄（支持下标或十六进制/整数指针）。"""
        return _RH.division_handle(self, index_or_ptr, tag=tag)

    def _win_action_classes(self):
        return _RH.win_action_classes()

    def diplomatic_action_classes(self):
        """枚举 CDiplomaticAction 相关动作类。"""
        return self._win_action_classes()

    def _sc(self, name, tag=None, **kw):
        return self.send_command(name, kw, tag)

    def create_division_template(self, tag=None, **kw):
        return self._sc("CCreateDivisionTemplateCommand", tag, **kw)

    def update_division_template(self, tag=None, **kw):
        return self._sc("CUpdateDivisionTemplateCommand", tag, **kw)

    def set_army_template(self, tag=None, **kw):
        return self._sc("CSetArmyTemplateCommand", tag, **kw)

    def queue_unit_action(self, tag=None, **kw):
        return self._sc("CQueueUnitActionCommand", tag, **kw)

    def set_army_leader(self, tag=None, orders_group=None, leader=None, **kw):
        import _army_leader, cmdwin
        return _army_leader.set_army_leader(self, tag=tag, orders_group=orders_group, leader=leader, cmdwin_mod=cmdwin, **kw)

    def learn_trait(self, tag=None, **kw):
        return self._sc("CLearnTraitCommand", tag, **kw)

    def promote_unit_leader(self, tag=None, **kw):
        return self._sc("CPromoteUnitLeaderCommand", tag, **kw)

    def create_unit_leader(self, tag=None, **kw):
        return self._sc("CCreateUnitLeaderCommand", tag, **kw)

    def order_new_front(self, tag=None, **kw):
        return self._sc("COrderNewFrontCommand", tag, **kw)

    def order_new_fallback(self, tag=None, orders_group=None, province_ids=None, **kw):
        import _defense_orders, cmdwin
        return _defense_orders.create_fallback_line(self, orders_group, province_ids or [], tag=tag, cmdwin_mod=cmdwin, **kw)

    def order_execute(self, tag=None, **kw):
        return self._sc("COrderExecuteCommand", tag, **kw)

    def order_delete(self, tag=None, **kw):
        return self._sc("COrderDeleteCommand", tag, **kw)

    def order_delete_all(self, tag=None, **kw):
        return self._sc("COrderDeleteAllCommand", tag, **kw)

    def order_set_path(self, tag=None, **kw):
        return self._sc("COrderSetPathCommand", tag, **kw)

    def order_assign(self, tag=None, **kw):
        return self._sc("COrderAssignCommand", tag, **kw)

    def order_add_complete_plan(self, tag=None, **kw):
        return self._sc("COrderAddNewCompletePlanCommand", tag, **kw)

    def army_group(self, tag=None, **kw):
        return self._sc("CArmyGroupCommand", tag, **kw)

    def deploy_air_wing(self, tag=None, **kw):
        import _air_deploy, cmdwin
        return _air_deploy.deploy_air_wing(self, tag=tag, cmdwin_mod=cmdwin, **kw)

    def air_set_mission(self, tag=None, **kw):
        return self._sc("CStratAirSetMissionCommand", tag, **kw)

    def air_enable_mission(self, tag=None, **kw):
        return self._sc("CStratAirEnableMissionCommand", tag, **kw)

    def create_fleet(self, tag=None, **kw):
        return self._sc("CCreateFleetCommand", tag, **kw)

    def naval_mission_set_type(self, tag=None, **kw):
        return self._sc("CNavalMissionSetTypeCommand", tag, **kw)

    def naval_mission_set_regions(self, tag=None, **kw):
        return self._sc("CNavalMissionSetRegionsCommand", tag, **kw)

    def set_fleet_home_base(self, tag=None, **kw):
        return self._sc("CSetFleetHomeBaseCommand", tag, **kw)

    def diplomatic_action(self, tag=None, **kw):
        return self._sc("CDiplomaticActionCommand", tag, **kw)

    def incoming_diplomatic_action(self, tag=None, handle=None, decision=None, **kw):
        import _incoming_diplo, cmdwin
        if handle is None:
            return _incoming_diplo.list_incoming_diplomatic_actions(self, tag=tag)
        return _incoming_diplo.respond_incoming_diplomatic_action(self, handle, decision, tag=tag, cmdwin_mod=cmdwin, **kw)

    def create_faction(self, tag=None, **kw):
        return self._sc("CCreateFactionCommand", tag, **kw)

    def release_country(self, tag=None, **kw):
        return self._sc("CReleaseCountryCommand", tag, **kw)

    def set_occupation_policy(self, tag=None, **kw):
        return self._sc("CSetOccupationPolicyCommand", tag, **kw)

    def add_advisor(self, tag=None, **kw):
        return self._sc("CAddAdvisorCommand", tag, **kw)

    def remove_advisor(self, tag=None, **kw):
        return self._sc("CRemoveAdvisorCommand", tag, **kw)

    def replace_idea_raw(self, tag=None, **kw):
        return self._sc("CReplaceIdeaCommand", tag, **kw)

    def promote_to_country_leader(self, tag=None, **kw):
        return self._sc("CPromoteToCountryLeaderCommand", tag, **kw)

    def set_industrial_org_task(self, tag=None, **kw):
        return self._sc("CSetIndustrialOrganisationTaskCommand", tag, **kw)

    def set_design_team(self, tag=None, **kw):
        return self._sc("CSetDesignTeamCommand", tag, **kw)

    def recruit_scientist(self, tag=None, **kw):
        return self._sc("CRecruitScientistCommand", tag, **kw)

    def attach_scientist(self, tag=None, **kw):
        return self._sc("CAttachScientistCommand", tag, **kw)

    def start_project(self, tag=None, **kw):
        return self._sc("CStartProjectCommand", tag, **kw)

    def stop_project(self, tag=None, **kw):
        return self._sc("CStopProjectCommand", tag, **kw)

    def create_intelligence_agency(self, tag=None, **kw):
        return self._sc("CIntelligenceAgencyCreationCommand", tag, **kw)

    def recruit_operative(self, tag=None, **kw):
        return self._sc("CRecruitOperativeCommand", tag, **kw)

    def launch_operation(self, tag=None, **kw):
        return self._sc("CLaunchOperationCommand", tag, **kw)

    def add_production_line(self, tag=None, **kw):
        return self._sc("CAddProductionLineCommand", tag, **kw)

    def set_production_priority(self, tag=None, **kw):
        return self._sc("CSetProductionLinePriorityCommand", tag, **kw)

    def update_equipment_variant(self, tag=None, **kw):
        return self._sc("CUpdateEquipmentVariantCommand", tag, **kw)

    def convert_factory(self, tag=None, **kw):
        return self._sc("CConvertFactoryCommand", tag, **kw)

    def set_garrison_template(self, tag=None, **kw):
        return self._sc("CSetCountryGarrisonTemplateCommand", tag, **kw)

    def set_supply_capital_node(self, tag=None, **kw):
        return self._sc("CSetSupplyCapitalNodeCommand", tag, **kw)

    def select_event_option(self, tag=None, **kw):
        return self._sc("CSelectEventOptionCommand", tag, **kw)
