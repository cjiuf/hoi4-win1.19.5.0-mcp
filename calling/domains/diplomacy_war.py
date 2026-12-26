"""外交关系、阵营、贸易、战争状态、借口报价/制造、宣战与情报/工程门面领域 Mixin。"""
from __future__ import annotations

from . import _dw_declare as _dwd
from . import _dw_relations as _dwr
from . import _dw_wargoal as _dww


class DiplomacyWarMixin:
    """外交关系、阵营、贸易、战争状态、借口报价/制造与宣战领域 Mixin（薄委派层）。"""

    WIN_CO_DIPLO_STATUS = 0xF88
    WIN_DIPLO_RELATIONS_OFF = 0x08
    FACTION_VT_RVA = 0x4353758      # NFactions::CFaction vtable, 1.19.4.1

    def relations(self, tag=None, limit=60):
        """Relation records with other countries (array index = country index)."""
        return _dwr.relations(self, tag=tag, limit=limit)

    def _faction_objects(self):
        return _dwr.faction_objects(self)

    def _faction_ptr(self, tag=None):
        return _dwr.faction_ptr(self, tag=tag)

    def faction(self, tag=None):
        return _dwr.faction(self, tag=tag)

    def faction_members(self, tag=None):
        return _dwr.faction_members(self, tag=tag)

    def create_trade(self, partner, resource, amount=None, factories=None, tag=None, dry_run=False):
        return _dwr.create_trade(
            self, partner, resource, amount=amount, factories=factories, tag=tag, dry_run=dry_run
        )

    def trade_routes(self, tag=None, limit=40, world=False):
        return _dwr.trade_routes(self, tag=tag, limit=limit, world=world)

    def wars(self, tag=None):
        return _dwr.wars(self, tag=tag)

    def diplomatic_action_info(self):
        return _dwr.diplomatic_action_info(self)

    def wargoal_types(self):
        import diplomacy
        return sorted(diplomacy.wargoal_types(self))

    def _pick_target_state_id(self, target_tag):
        return _dww.pick_target_state_id(self, target_tag)

    def ensure_wargoal_state_array(self, activity, state_id=None):
        return _dww.ensure_wargoal_state_array(self, activity, state_id=state_id)

    def _win_wargoal_types_map(self):
        return _dww.win_wargoal_types_map(self)

    def _resolve_wargoal_type(self, wargoal, target_tag=None):
        return _dww.resolve_wargoal_type(self, wargoal, target_tag=target_tag)

    def justify_wargoal(self, target_tag, wargoal="take_state", states=None,
                        dry_run=False, force=False, tag=None):
        return _dww.justify_wargoal(
            self, target_tag, wargoal=wargoal, states=states,
            dry_run=dry_run, force=force, tag=tag,
        )

    def wargoal_quote(self, target_tag, wargoal="take_state", states=None, tag=None):
        return _dww.wargoal_quote(self, target_tag, wargoal=wargoal, states=states, tag=tag)

    def justifying(self):
        import diplomacy
        return diplomacy.justifying(self)

    def diplomatic_actions(self):
        import diplomacy
        cat = diplomacy.action_catalog()
        raw = diplomacy._load_action_cache()
        allmap = (raw or {}).get("_all") or {}
        return {"sendable": sorted(k for k in cat if k != "_all"), "all_classes": sorted(allmap)}

    def send_diplomatic_action(self, action_class, target_tag, dry_run=False):
        return {
            "ok": False,
            "blocked_by": "unsupported_platform",
            "platform": "win32",
            "unsupported_on_windows": True,
            "alternatives": ["hoi4_justify_wargoal", "hoi4_declare_war"],
            "error": (
                "diplomatic action objects are built through the Linux call path "
                "(setregs is missing on the PE backend); only hoi4_justify_wargoal / "
                "hoi4_declare_war have native Windows channels."
            ),
            "action": action_class,
            "target": target_tag,
        }

    def declare_war(self, target_tag, dry_run=False, force=False, override_checks=False,
                    ack_co_belligerents=False, confirm_escalation=False):
        return _dwd.declare_war(
            self, target_tag, dry_run=dry_run, force=force,
            override_checks=override_checks,
            ack_co_belligerents=ack_co_belligerents,
            confirm_escalation=confirm_escalation,
        )

    @staticmethod
    def diplomatic_actions_catalog():
        """纯只读列出全部 19 项通用多态外交动作规格（0 注入）。"""
        import cmdwin
        return cmdwin.diplomatic_actions_catalog()

    def diplomatic_action(self, action, target_tag, tag=None, dry_run=False,
                          force=True, verify_can_execute=False):
        return _dwd.diplomatic_action(
            self, action, target_tag, tag=tag, dry_run=dry_run,
            force=force, verify_can_execute=verify_can_execute,
        )

    # ------------------------------------------------------- P3.2 情报机构（La Résistance）
    def agency_status(self, tag=None):
        import intel_win
        return intel_win.agency_status(self, tag=tag)

    def agency_upgrade_catalog(self, tag=None):
        import intel_win
        return intel_win.agency_upgrade_catalog(self, tag=tag)

    def create_intelligence_agency(self, tag=None, dry_run=False):
        import intel_win
        return intel_win.create_intelligence_agency(self, tag=tag, dry_run=dry_run)

    def cancel_agency_creation(self, tag=None, dry_run=False):
        import intel_win
        return intel_win.cancel_agency_creation(self, tag=tag, dry_run=dry_run)

    def upgrade_intelligence_agency(self, upgrade_key, tag=None, queue=False,
                                    queue_index=0, dry_run=False):
        import intel_win
        return intel_win.upgrade_intelligence_agency(
            self, upgrade_key, tag=tag, queue=queue, queue_index=queue_index, dry_run=dry_run
        )

    def recruit_operative(self, operative_handle, tag=None, dry_run=False):
        import intel_win
        return intel_win.recruit_operative(self, operative_handle, tag=tag, dry_run=dry_run)

    def become_spymaster(self, tag=None, dry_run=False):
        import intel_win
        return intel_win.become_spymaster(self, tag=tag, dry_run=dry_run)

    def create_operation(self, operation_id, target_tag, operative_handles=None,
                         auto_commence=False, auto_repeat=False, tag=None, dry_run=False):
        import intel_win
        return intel_win.create_operation(
            self, operation_id, target_tag,
            operative_handles=operative_handles,
            auto_commence=auto_commence, auto_repeat=auto_repeat,
            tag=tag, dry_run=dry_run,
        )

    def launch_operation(self, operation_handle, tag=None, dry_run=False):
        import intel_win
        return intel_win.launch_operation(self, operation_handle, tag=tag, dry_run=dry_run)

    def set_operative_mission(self, operative_handles, mission, target_tag=None,
                              target_state=None, tag=None, dry_run=False):
        import intel_win
        return intel_win.set_operative_mission(
            self, operative_handles, mission,
            target_tag=target_tag, target_state=target_state,
            tag=tag, dry_run=dry_run,
        )

    # ------------------------------------------------------- P3.3 实验设施与特别工程
    def special_projects_status(self, tag=None, project_limit=64):
        import projects_win
        return projects_win.special_projects_status(self, tag=tag, project_limit=project_limit)

    def recruit_scientist(self, character_handle, tag=None, dry_run=False):
        import projects_win
        return projects_win.recruit_scientist(self, character_handle, tag=tag, dry_run=dry_run)

    def attach_scientist(self, facility_handle, scientist_handle, flag=0,
                         tag=None, dry_run=False):
        import projects_win
        return projects_win.attach_scientist(
            self, facility_handle, scientist_handle, flag=flag, tag=tag, dry_run=dry_run
        )

    def unattach_scientist(self, scientist_handle, facility_handle,
                           tag=None, dry_run=False):
        import projects_win
        return projects_win.unattach_scientist(
            self, scientist_handle, facility_handle, tag=tag, dry_run=dry_run
        )

    def start_special_project(self, facility_handle, project_handle,
                              tag=None, dry_run=False):
        import projects_win
        return projects_win.start_special_project(
            self, facility_handle, project_handle, tag=tag, dry_run=dry_run
        )

    def stop_special_project(self, project_instance_handle, tag=None, dry_run=False):
        import projects_win
        return projects_win.stop_special_project(
            self, project_instance_handle, tag=tag, dry_run=dry_run
        )

    def select_prototype_reward(self, project_instance_handle, reward_id, option_index=0,
                                tag=None, dry_run=False, option_token_id=None):
        import projects_win
        return projects_win.select_prototype_reward(
            self, project_instance_handle, reward_id, option_index=option_index,
            tag=tag, dry_run=dry_run, option_token_id=option_token_id,
        )
