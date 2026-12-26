"""2026-11-18 工具修复项的离线行为回归测试。

运行方式：python research/windows/test_regressions_20261118.py

无需运行中的游戏进程：全部测试仅读取游戏静态文件或通过离线内存桩真实调用
目标模块逻辑验证输入->输出与副作用。
"""
import os
import struct
import sys
import types
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
CALLING = os.path.join(ROOT, "calling")
for _p in (CALLING, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

FAILS = []


def check(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("   " + detail if detail else ""))
    if not cond:
        FAILS.append(name)


# ---------------------------------------------------------------- naval regions
def test_naval_regions():
    print("\n[naval regions]  hoi4_naval_regions / hoi4_naval_mission(region_names=)")
    import navalregions as NR
    data = NR.load()
    regions = data["regions"]
    check("catalogue parses every strategic region", len(regions) == 304,
          "got %d" % len(regions))
    check("North Sea is id 16", NR.lookup("North Sea") == 16,
          "got %r" % (NR.lookup("North Sea"),))
    check("lookup is case-insensitive", NR.lookup("north sea") == 16)
    check("lookup accepts a raw id", NR.lookup("16") == 16 and NR.lookup(16) == 16)
    check("lookup rejects garbage", NR.lookup("no such sea") is None)
    rec = regions[16]
    check("region carries a display name", rec["name"] == "North Sea", rec["name"])
    check("region carries naval terrain", rec["naval_terrain"] == "water_shallow_sea")
    check("region carries a province count", rec["provinces"] > 0)
    # catalogue() must never claim usability when the live table is not readable
    rows = NR.catalogue(None)
    check("usable_now is null without the live table",
          all(r["usable_now"] is None for r in rows))
    rows = NR.catalogue([16, 42])
    by = {r["id"]: r for r in rows}
    check("usable_now reflects the live id set",
          by[16]["usable_now"] is True and by[9]["usable_now"] is False)


# --------------------------------------------------------------- focus details
def test_focus_detail():
    print("\n[focus detail]  prerequisites parsed from script, not from memory")
    import focusplan
    f = focusplan.load()["focuses"]
    check("focus cache rebuilt with the new schema", focusplan.SCHEMA == 2)
    ans = f.get("GER_anschluss")
    check("GER_anschluss exists", bool(ans))
    check("anschluss prerequisite is an OR of the two opening focuses",
          ans["prereq_groups"] == [["GER_reorganize_the_wehrmacht",
                                    "GER_heed_von_neuraths_concerns"]],
          repr(ans["prereq_groups"]))
    reo = f.get("GER_reorganize_the_wehrmacht")
    check("reorganize/neurath are mutually exclusive",
          set(reo["mutex"]) == {"GER_heed_von_neuraths_concerns"}, repr(reo["mutex"]))
    wf = f.get("GER_war_with_france")
    check("war_with_france accepts around_maginot OR operation_weserubung",
          wf["prereq_groups"] == [["GER_around_maginot", "GER_operation_weserubung"]],
          repr(wf["prereq_groups"]))
    check("every parsed key is a non-empty string (no binary garbage)",
          all(isinstance(k, str) and k and k.isascii()
              for rec in f.values() for g in rec.get("prereq_groups") or [] for k in g))


# --------------------------------------------------------- research occupancy
def test_research_occupancy():
    print("\n[research]  a busy slot is never reported as empty")
    import game
    import housekeep
    from autopilot.turnloop import snapshot as tl_snap
    from domains import _res_start as res_start
    from domains import _res_db as res_db
    from domains._shared import CO_TECH_STATUS

    # 1) 真实调用 fill_all_research_slots：slot_busy=True 但 researching=None（冷启动）绝不能判为空槽
    slots_all_busy = [
        {"slot": 0, "slot_busy": True, "slot_done": False, "researching": None},
        {"slot": 1, "slot_busy": True, "slot_done": False, "researching": "infantry_weapons"},
    ]
    slots_one_free = [
        {"slot": 0, "slot_busy": True, "slot_done": False, "researching": None},
        {"slot": 1, "slot_busy": True, "slot_done": False, "researching": "infantry_weapons"},
        {"slot": 2, "slot_busy": False, "slot_done": False, "researching": None},
    ]
    g_fill = object.__new__(game.Game)
    g_fill._load_tech_db = lambda wait_s=0.0: None
    g_fill.research_slots = lambda tag=None: list(slots_all_busy)
    res_busy = g_fill.fill_all_research_slots(tag="GER")
    # 含 1 个真正空闲槽 (slot 2) 时，empty_before 仅含 [2] 而排除冷忙槽 0
    g_fill.research_slots = lambda tag=None: list(slots_one_free)
    g_fill._check_foreground_guard = lambda: ("foreground", "not in foreground", {})
    res_one = g_fill.fill_all_research_slots(tag="GER")
    check(
        "fill_all_research_slots uses slot_busy",
        res_busy.get("ok") is True
        and res_busy.get("empty_before") == []
        and res_busy.get("filled") == 0
        and res_one.get("empty_before") == [2],
        "" if (res_busy.get("ok") and res_one.get("empty_before") == [2]) else ("busy=%r one=%r" % (res_busy, res_one)),
    )

    # 2) & 3) 真实调用 start_research：按 slot_busy 挑空闲槽（跳过 slot_busy=True 且 researching=None 的 0 号槽），
    # 并且当冷名称表回读 researching=None 但 slot_busy=True 时判定为成功
    g_sr = object.__new__(game.Game)
    g_sr._load_tech_db = lambda wait_s=0.0: None
    g_sr._tech_by_name = {"basic_machine_tools": 0x90000}
    g_sr._c = lambda tag=None: types.SimpleNamespace(ptr=0x10000, tag="GER", tag_id=1)
    g_sr._settle = lambda s=0.0: None

    # 2a) 全槽忙碌（含冷忙槽 0）-> 必须拒绝 no_free_slot
    g_sr.research_slots = lambda tag=None: list(slots_all_busy)
    sr_full = g_sr.start_research("basic_machine_tools", tag="GER")

    # 2b) 槽 0 冷忙、槽 1 空闲 -> 必须挑槽 1；回读槽 1 为 slot_busy=True & researching=None（冷表）-> 必须 ok=True
    picked_slots = []
    sr_read_seq = [
        [
            {"slot": 0, "slot_busy": True, "slot_done": False, "researching": None},
            {"slot": 1, "slot_busy": False, "slot_done": False, "researching": None},
        ],
        [
            {"slot": 0, "slot_busy": True, "slot_done": False, "researching": None},
            {"slot": 1, "slot_busy": True, "slot_done": False, "researching": None},
        ],
        [
            {"slot": 0, "slot_busy": True, "slot_done": False, "researching": None},
            {"slot": 1, "slot_busy": True, "slot_done": False, "researching": None},
        ],
    ]
    g_sr.research_slots = lambda tag=None: sr_read_seq.pop(0) if sr_read_seq else [
        {"slot": 0, "slot_busy": True, "slot_done": False, "researching": None},
        {"slot": 1, "slot_busy": True, "slot_done": False, "researching": None},
    ]

    def _fake_dispatch(_g, tech_name, tmpl, slot, tag_id):
        picked_slots.append(slot)
        return {"can_execute": True, "posted": 1, "drained": True}, None

    with mock.patch.object(res_start, "_check_pre_slot_already_done", return_value=(set(), None, None)), \
         mock.patch.object(res_start, "_check_tech_static_guards", return_value=None), \
         mock.patch.object(res_start, "_dispatch_set_research_cmd", side_effect=_fake_dispatch):
        sr_cold_ok = g_sr.start_research("basic_machine_tools", tag="GER")

    check(
        "start_research picks a free slot by slot_busy",
        sr_full.get("ok") is False
        and sr_full.get("blocked_by") == "no_free_slot"
        and picked_slots == [1],
        "picked=%r" % (picked_slots,),
    )
    check(
        "start_research accepts a cold name table as success",
        sr_cold_ok.get("ok") is True
        and sr_cold_ok.get("slot") == 1
        and sr_cold_ok.get("slot_busy") is True
        and sr_cold_ok.get("researching") is None,
        "ok=%s slot=%s researching=%r" % (sr_cold_ok.get("ok"), sr_cold_ok.get("slot"), sr_cold_ok.get("researching")),
    )

    # 4) 真实调用 _load_tech_db(wait_s=...)：wait_s=0 不阻塞；wait_s>0 等待扫描落地后建表完成
    g_db = object.__new__(game.Game)
    g_db._tech_by_name = None
    g_db._tech_by_id = None
    g_db._tech_ids_from_disk = lambda: None
    g_db._save_tech_ids = lambda byid: None
    g_db._kick_tech_scan = lambda: True
    g_db._c = lambda tag=None: types.SimpleNamespace(ptr=0x10000, tag="GER", tag_id=1)

    scan_box = {"hits": None, "rescans": 0}
    g_db._win_vt_cache = lambda cls: scan_box["hits"] if cls == "CTechnologyTemplate" else None

    def _fake_win_scan(cls, use_cache=True):
        scan_box["rescans"] += 1
        scan_box["hits"] = [0xA0000]
        return [0xA0000]

    g_db.win_scan_class = _fake_win_scan
    ts_ptr = 0x20000
    t_arr_ptr = 0x21000
    t_obj_ptr = 0x22000
    g_db.p = types.SimpleNamespace(
        pid=987654,
        u64=lambda addr: {
            0x10000 + CO_TECH_STATUS: ts_ptr,
            ts_ptr + 0x88: t_arr_ptr,
        }.get(addr, 0),
        i32=lambda addr: {
            0xA0000 + 0x38: 12,
            0xA0000 + 0x3C: 77,
            ts_ptr + 0x88 + 0x0C: 1,
            t_obj_ptr + 0x08: 77,
        }.get(addr, 0),
        read=lambda addr, n: struct.pack("<Q", t_obj_ptr) if addr == t_arr_ptr and n == 8 else b"\x00" * n,
    )
    # 先测试 wait_s=0.0 不触发等待，表保持未就绪
    g_db._load_tech_db(wait_s=0.0)
    cold_before_wait = (g_db._tech_by_name is None and scan_box["rescans"] == 0)
    # 再测试 wait_s=5.0 阻塞等待直至扫描落地并填充 _tech_by_name / _tech_by_id
    with mock.patch.object(res_db, "item_name", return_value="infantry_weapons"):
        g_db._load_tech_db(wait_s=5.0)
    check(
        "_load_tech_db can block until the scan lands",
        cold_before_wait
        and scan_box["rescans"] == 1
        and g_db._tech_by_name == {"infantry_weapons": 0xA0000}
        and g_db._tech_by_id == {77: "infantry_weapons"},
        "cold=%s rescans=%d by_name=%r by_id=%r"
        % (cold_before_wait, scan_box["rescans"], g_db._tech_by_name, g_db._tech_by_id),
    )

    # 5) 真实调用 autopilot.turnloop.snapshot.snapshot 校验 research_free 严格按 slot_busy 计数
    g_snap = types.SimpleNamespace(
        date=lambda: {"text": "1936.01.01.12", "raw": 100},
        player_tag=lambda: "GER",
        research_slots=lambda tag=None: list(slots_one_free),
    )
    snap_fn = tl_snap.snapshot if hasattr(tl_snap, "snapshot") else tl_snap
    snap_res = snap_fn(g_snap, signals=("research",))
    check(
        "snapshot counts research slots by slot_busy",
        snap_res.get("research_free") == 1
        and snap_res.get("research") == ("<busy:0>", "infantry_weapons", None),
        "research_free=%r research=%r" % (snap_res.get("research_free"), snap_res.get("research")),
    )

    # 6) 真实调用 housekeep（_empty_research_slots / candidates / alerts）与 _light_alerts 按 slot_busy 识别空槽
    hk_empty = housekeep.HousekeepMixin._empty_research_slots(slots_one_free)
    g_hk = object.__new__(game.Game)
    g_hk.selectable_focuses = lambda tag=None: {"recommended": "GER_rhineland", "selectable": []}
    g_hk.current_focus = lambda tag=None: {"key": "GER_rhineland"}
    g_hk.available_research = lambda tag=None: ["basic_machine_tools"]
    g_hk._state_priority = lambda tag=None: []
    g_hk.production_lines = lambda tag=None: []
    g_hk.decisions = lambda tag=None, which="visible", rich=False: []
    g_hk.recommended_ideas = lambda tag=None: {"ideas": []}
    g_hk._breakout_tactics_guide = lambda tag=None: {}
    g_hk.politics = lambda tag=None: {"political_power": 50}
    g_hk.construction_queue = lambda tag=None: [{}] * 6
    g_hk.unassigned_divisions = lambda tag=None: []
    g_hk.factory_allocation = lambda tag=None: {"source": "engine_production_status", "military_idle": 0}

    g_hk.research_slots = lambda tag=None: list(slots_all_busy)
    alerts_when_busy = g_hk.alerts("GER")
    light_when_busy = g_hk._light_alerts("GER", {"political_power": 50}, [], {"key": "GER_rhineland"}, _cons=[{}] * 6, _slots=slots_all_busy)
    g_hk.research_slots = lambda tag=None: list(slots_one_free)
    cands_when_free = g_hk.candidates("GER")
    alerts_when_free = g_hk.alerts("GER")
    light_when_free = g_hk._light_alerts("GER", {"political_power": 50}, [], {"key": "GER_rhineland"}, _cons=[{}] * 6, _slots=slots_one_free)
    check(
        "housekeep counts research slots by slot_busy",
        hk_empty == [2]
        and cands_when_free.get("empty_research_slots") == [2]
        and not any("RESEARCH_IDLE" in a for a in alerts_when_busy)
        and any("RESEARCH_IDLE" in a and "slot 2" in a for a in alerts_when_free)
        and not any("RESEARCH_IDLE" in a for a in light_when_busy)
        and any("RESEARCH_IDLE" in a and "slot 2" in a for a in light_when_free),
        "hk_empty=%r cands=%r" % (hk_empty, cands_when_free.get("empty_research_slots")),
    )


# ------------------------------------------------------------ army groups (PE)
def test_army_group_constants():
    print("\n[army group]  the PE constructor is pinned to the decoded address")
    import armyops_win as AW
    check("ctor RVA", AW.FN_ARMY_GROUP_CTOR == 0x18C6840, hex(AW.FN_ARMY_GROUP_CTOR))
    check("vtable RVA", AW.ARMY_GROUP_VT == 0x2A846E0, hex(AW.ARMY_GROUP_VT))
    check("command size covers the ctor's last store (this+0x78)",
          AW.ARMY_GROUP_SIZE >= 0x80)
    # The ctor must really write that vtable: look for the RIP-relative LEA whose
    # target is ARMY_GROUP_VT inside the first 0x40 bytes of the function.
    import config
    exe = config.binary_path(required=False)
    if exe and os.path.exists(exe):
        data = open(exe, "rb").read()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        nsec = struct.unpack_from("<H", data, pe + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe + 20)[0]
        opt = pe + 24
        sec = opt + opt_size
        ok, why = False, "section not found"
        for i in range(nsec):
            off = sec + i * 40
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", data, off + 8)
            if vaddr <= AW.FN_ARMY_GROUP_CTOR < vaddr + max(vsize, rsize):
                foff = raddr + (AW.FN_ARMY_GROUP_CTOR - vaddr)
                body = data[foff:foff + 0x40]
                ok, why = False, "no LEA to the vtable in the prologue"
                for j in range(len(body) - 7):
                    if body[j] == 0x48 and body[j + 1] == 0x8D and body[j + 2] == 0x05:
                        disp = struct.unpack_from("<i", body, j + 3)[0]
                        target = AW.FN_ARMY_GROUP_CTOR + j + 7 + disp
                        if target == AW.ARMY_GROUP_VT:
                            ok, why = True, "LEA at +0x%x" % j
                            break
                break
        check("ctor prologue really loads the army-group vtable", ok, why)
    else:
        print("  SKIP  ctor prologue PE check (hoi4.exe not installed on this host)")
    check("create_army_group refuses an empty list without touching the game",
          AW.create_army_group(None, [])[:2] == (False, "no armies to group"))


def test_create_template_cost():
    """CCreateDivisionTemplateCommand: the gate is the XP price, not a wall."""
    print("\n[create template]  CanExecute = 0x1C2DBF0, price helper = 0x1C2BD70")
    import config

    exe = config.binary_path(required=False)
    if exe and os.path.exists(exe):
        data = open(exe, "rb").read()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        nsec = struct.unpack_from("<H", data, pe + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe + 20)[0]
        sec = pe + 24 + opt_size
        body = None
        for i in range(nsec):
            off = sec + i * 40
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", data, off + 8)
            if vaddr <= 0x1C2DBF0 < vaddr + max(vsize, rsize):
                foff = raddr + (0x1C2DBF0 - vaddr)
                body = data[foff:foff + 0xC0]
                break
        check("CanExecute body is mapped in .text", body is not None)

        found_call = False
        if body:
            for j in range(len(body) - 5):
                if body[j] == 0xE8:
                    rel = struct.unpack_from("<i", body, j + 1)[0]
                    if 0x1C2DBF0 + j + 5 + rel == 0x1C2BD70:
                        found_call = True
                        break
        check("CanExecute calls the price helper 0x1C2BD70", found_call)

        # the comparison itself: cmp qword [rsp+0x40], rax ; jl -> return false
        gate = b"\x48\x39\x44\x24\x40"
        check("CanExecute compares army XP against the price",
              body is not None and gate in body)
    else:
        print("  SKIP  create-template PE byte checks (hoi4.exe not installed on this host)")

    import game as G
    check("Game exposes _pe_create_template_cost", hasattr(G.Game, "_pe_create_template_cost"))
    check("Game exposes _pe_army_xp", hasattr(G.Game, "_pe_army_xp"))
    check("PE_CREATE_CANEXE still points at the verified slot",
          G.Game.PE_CREATE_CANEXE == 0x1C2DBF0)

    # 行为断言 1：真实调用 duplicate_division_template，XP 不足且 CanExecute 拒绝时回报 blocked_by="army_xp"
    g_dup = object.__new__(G.Game)
    g_dup.p = types.SimpleNamespace(base=0x140000000, write=lambda addr, raw: None)
    g_dup._c = lambda tag=None: types.SimpleNamespace(tag="GER", tag_id=1)
    g_dup.division_templates = lambda tag=None: [{"name": "Infanterie", "ptr": "0x50000"}]
    g_dup._pe_alloc_create_template_cmd = lambda cw, c, ref: (0x600000, None)
    g_dup._pe_create_template_cost = lambda cmd: 6500000   # 65.0 XP
    g_dup._pe_army_xp = lambda tag: 1200000                # 12.0 XP
    g_dup.call = lambda addr, args, **kw: 0                # CanExecute -> False
    dup_res = g_dup.duplicate_division_template("Infanterie", tag="GER", new_name="Infanterie II")
    check(
        "the cost gate is reported as blocked_by=army_xp",
        dup_res.get("ok") is False
        and dup_res.get("blocked_by") == "army_xp"
        and "65.0" in str(dup_res.get("error") or "")
        and "12.0" in str(dup_res.get("error") or ""),
        "blocked_by=%r" % (dup_res.get("blocked_by"),),
    )

    # 行为断言 2：真实调用 templedit._pe_edit_template，验证回读按压缩后槽位多重集合比对
    # 计划后槽位带空占位 ["infantry", "", "infantry", "artillery_brigade", ""]，
    # 引擎落盘重排为紧凑列表 ["artillery_brigade", "infantry", "infantry"]，必须判 ok=True；
    # 若实际缺失一个营，则必须判 ok=False。
    import cmdwin
    import offsets_win as _OW
    import templedit

    tpl_ptr = 0x70000
    g_te = types.SimpleNamespace(
        p=types.SimpleNamespace(
            base=0x140000000,
            u64=lambda addr: (0x140000000 + _OW.TPL_REF_VT) if addr == tpl_ptr else 0x123456,
        ),
        _c=lambda tag=None: types.SimpleNamespace(tag="GER", tag_id=1),
        call=lambda addr, args, **kw: 1,
    )
    arr_before = {
        "line": {"names": ["infantry", "", "infantry", ""]},
        "support": {"names": ["engineer"]},
        "regimental_support": {"names": []},
    }
    arr_after_reordered = {
        "line": {"names": ["artillery_brigade", "infantry", "infantry"]},
        "support": {"names": ["engineer"]},
        "regimental_support": {"names": []},
    }
    arr_after_mismatch = {
        "line": {"names": ["infantry", "infantry"]},
        "support": {"names": ["engineer"]},
        "regimental_support": {"names": []},
    }
    plan_line_info = {"after": ["infantry", "", "infantry", "artillery_brigade", ""]}
    with mock.patch.object(templedit, "_pe_template_arrays", side_effect=[arr_before, arr_after_reordered]), \
         mock.patch.object(templedit, "_pe_plan", side_effect=[([1, 2, 3], plan_line_info), (None, None)]), \
         mock.patch.object(templedit, "_pe_build", return_value=0x800000), \
         mock.patch.object(templedit, "_pe_cost", return_value=500000), \
         mock.patch.object(templedit, "_pe_army_xp", return_value=2000000), \
         mock.patch.object(cmdwin, "post_drained", return_value={"posted": 1, "drained": True}):
        te_ok_res = templedit._pe_edit_template(
            g_te, tpl_ptr, {"infantry": 2, "artillery_brigade": 1}, False, None, tag="GER"
        )
    with mock.patch.object(templedit, "_pe_template_arrays", side_effect=[arr_before, arr_after_mismatch]), \
         mock.patch.object(templedit, "_pe_plan", side_effect=[([1, 2, 3], plan_line_info), (None, None)]), \
         mock.patch.object(templedit, "_pe_build", return_value=0x800000), \
         mock.patch.object(templedit, "_pe_cost", return_value=500000), \
         mock.patch.object(templedit, "_pe_army_xp", return_value=2000000), \
         mock.patch.object(cmdwin, "post_drained", return_value={"posted": 1, "drained": True}):
        te_bad_res = templedit._pe_edit_template(
            g_te, tpl_ptr, {"infantry": 2, "artillery_brigade": 1}, False, None, tag="GER"
        )
    check(
        "template edit compares compacted slot lists",
        te_ok_res.get("ok") is True
        and te_ok_res.get("line_match") is True
        and te_bad_res.get("ok") is False
        and te_bad_res.get("line_match") is False,
        "ok_match=%s bad_match=%s" % (te_ok_res.get("line_match"), te_bad_res.get("line_match")),
    )

    # 行为断言 3：校验 MCP Schema 暴露 new_name 且调用 _dup_template 真正透传 new_name
    _mcp_dir = os.path.join(ROOT, "mcp")
    if _mcp_dir not in sys.path:
        sys.path.insert(0, _mcp_dir)
    import server as _mcp_srv

    _dup_props = next(
        t["inputSchema"]["properties"] for t in _mcp_srv.TOOLS
        if t["name"] == "hoi4_duplicate_division_template"
    )
    _dup_forwarded = []
    _fake_dup_g = types.SimpleNamespace(
        duplicate_division_template=lambda src, tag, new_name, dry_run=False: (
            _dup_forwarded.append((src, tag, new_name, dry_run)) or {"ok": True, "target": new_name}
        )
    )
    with mock.patch.object(_mcp_srv, "game", return_value=_fake_dup_g):
        _dup_tool_res = _mcp_srv._dup_template({
            "source_name": "Infanterie",
            "new_name": "Panzer IV Corps",
            "tag": "GER",
            "dry_run": True,
        })
    check(
        "duplicate_division_template exposes new_name",
        "new_name" in _dup_props
        and _dup_forwarded == [("Infanterie", "GER", "Panzer IV Corps", True)]
        and _dup_tool_res.get("target") == "Panzer IV Corps",
        "props=%r fwd=%r res=%r" % (list(_dup_props), _dup_forwarded, _dup_tool_res),
    )


def test_event_option_scope():
    """+0x38 of CSelectEventOptionCommand is a CEventScope, not a string."""
    print("\n[event option]  the command must be built through its factory")
    import events_win as EW
    check("factory pinned at 0xA590D0", EW.SEL_CTOR == 0xA590D0)
    check("CanExecute pinned at 0x15D66C0", EW.SEL_CANEXEC == 0x15D66C0)
    check("Execute pinned at 0x15D53E0", EW.SEL_EXECUTE == 0x15D53E0)

    # 行为断言：真实调用 events_win.make_select_option 校验工厂调用、虚表验证、+0x38 作用域未覆写及 4 个标量字段
    class _EvtMem:
        def __init__(self, base=0x140000000):
            self.base = base
            self._buf = {}
            self.writes = []

        def write(self, addr, data):
            addr = int(addr)
            raw = bytes(data)
            self.writes.append((addr, raw))
            for i, b in enumerate(raw):
                self._buf[addr + i] = b

        def read(self, addr, size):
            addr = int(addr)
            return bytes(self._buf.get(addr + i, 0) for i in range(int(size)))

        def u64(self, addr):
            return struct.unpack("<Q", self.read(addr, 8))[0]

        def i32(self, addr):
            return struct.unpack("<i", self.read(addr, 4))[0]

    ev_p = _EvtMem()
    cmd_addr = 0x800000
    evt_ptr = 0x900000
    evt_handle = 0x1122334455667788
    scope_sentinel = struct.pack("<Q", ev_p.base + EW.SCOPE_VT) + (b"\xA5" * (EW.SEL_SCOPE_SIZE - 8))
    ev_p.write(evt_ptr + 0x08, struct.pack("<Q", evt_handle))
    ev_p.writes.clear()

    factory_calls = []

    def _fake_factory_call(addr, args, **kw):
        factory_calls.append((addr, args, kw))
        # 模拟引擎原生工厂分配命令对象并安装 SEL_VT 与内联 CEventScope (+0x38)
        ev_p.write(cmd_addr, struct.pack("<Q", ev_p.base + EW.SEL_VT))
        ev_p.write(cmd_addr + EW.SEL_SCOPE_OFF, scope_sentinel)
        ev_p.writes.clear()
        return cmd_addr

    g_ev = types.SimpleNamespace(p=ev_p, call=_fake_factory_call)
    built_cmd = EW.make_select_option(g_ev, slot_id=17, event_ptr=evt_ptr, index=2, option_name="germany.1.b")

    # 校验工厂返回错误虚表时必须抛 RuntimeError
    ev_p_bad = _EvtMem()
    ev_p_bad.write(cmd_addr, struct.pack("<Q", 0xDEADBEEF))
    g_ev_bad = types.SimpleNamespace(p=ev_p_bad, call=lambda addr, args, **kw: cmd_addr)
    bad_vt_err = None
    try:
        EW.make_select_option(g_ev_bad, slot_id=1, event_ptr=evt_ptr, index=1)
    except RuntimeError as exc:
        bad_vt_err = str(exc)

    scope_range_touched = any(
        not (a + len(d) <= cmd_addr + EW.SEL_SCOPE_OFF or a >= cmd_addr + EW.SEL_SCOPE_OFF + EW.SEL_SCOPE_SIZE)
        for a, d in ev_p.writes
    )
    check(
        "builds through the factory",
        built_cmd == cmd_addr
        and len(factory_calls) == 1
        and factory_calls[0][0] == ev_p.base + EW.SEL_CTOR
        and factory_calls[0][1] == (),
        repr(factory_calls),
    )
    check(
        "verifies the returned vtable",
        bad_vt_err is not None and "expected" in bad_vt_err,
        repr(bad_vt_err),
    )
    check(
        "no longer writes a string over +0x38",
        not scope_range_touched
        and ev_p.read(cmd_addr + EW.SEL_SCOPE_OFF, EW.SEL_SCOPE_SIZE) == scope_sentinel,
        "touched=%s" % scope_range_touched,
    )
    check("sets the scalar field + 0x28", ev_p.i32(cmd_addr + 0x28) == 17, repr(ev_p.i32(cmd_addr + 0x28)))
    check("sets the scalar field + 0x2C", ev_p.u64(cmd_addr + 0x2C) == evt_handle, hex(ev_p.u64(cmd_addr + 0x2C)))
    check("sets the scalar field + 0x34", ev_p.i32(cmd_addr + 0x34) == 2, repr(ev_p.i32(cmd_addr + 0x34)))
    check("sets the scalar field + 0xE8", ev_p.i32(cmd_addr + 0xE8) == 1, repr(ev_p.i32(cmd_addr + 0xE8)))

    # 行为断言：真实调用 events_win.select_option 校验默认 write=False 只读预览，
    # 以及 write=True 路径按 pending_after 核验目标事件是否真正消除
    import engine_abi.pipeline as _ep

    pending_row = {"slot": 5, "event_id": "germany.1", "event_ptr": hex(evt_ptr), "owner_tag": "GER", "scope": None}
    opts_ok = [{"index": 1, "applicable": True, "trigger": "", "name_key": "germany.1.a"}]
    pipe_runs = []

    class _FakePipe:
        def __init__(self, g, only_if_live=True, **kw):
            pass

        def run(self, **kw):
            pipe_runs.append(kw)
            return types.SimpleNamespace(
                posted=True, drained=True, extra={"post_result": {"posted": True, "drained": True}}
            )

    with mock.patch.object(EW, "pending", return_value=[pending_row]), \
         mock.patch.object(EW, "applicable_options", return_value=opts_ok), \
         mock.patch.object(EW, "info", return_value={"options": opts_ok}), \
         mock.patch.object(EW, "make_select_option", return_value=cmd_addr), \
         mock.patch.object(EW, "can_execute", return_value=True), \
         mock.patch.object(_ep, "CommandPipeline", _FakePipe):
        res_ro = EW.select_option(g_ev, event_id="germany.1")

    check(
        "select_option takes write=",
        res_ro.get("ok") is True and res_ro.get("write_disabled") is True and len(pipe_runs) == 0,
        "write_disabled=%s pipe_runs=%d" % (res_ro.get("write_disabled"), len(pipe_runs)),
    )

    # write=True：先验证事件成功消掉（ok=True, pending_after=0），再验证事件仍在队中（ok=False, pending_after=1）
    with mock.patch.object(EW, "pending", side_effect=[[pending_row], [pending_row], []]), \
         mock.patch.object(EW, "applicable_options", return_value=opts_ok), \
         mock.patch.object(EW, "info", return_value={"options": opts_ok}), \
         mock.patch.object(EW, "make_select_option", return_value=cmd_addr), \
         mock.patch.object(EW, "can_execute", return_value=True), \
         mock.patch.object(_ep, "CommandPipeline", _FakePipe):
        res_wr_gone = EW.select_option(g_ev, index=1, event_id="germany.1", write=True)

    with mock.patch.object(EW, "pending", side_effect=[[pending_row], [pending_row], [pending_row]]), \
         mock.patch.object(EW, "applicable_options", return_value=opts_ok), \
         mock.patch.object(EW, "info", return_value={"options": opts_ok}), \
         mock.patch.object(EW, "make_select_option", return_value=cmd_addr), \
         mock.patch.object(EW, "can_execute", return_value=True), \
         mock.patch.object(_ep, "CommandPipeline", _FakePipe):
        res_wr_stuck = EW.select_option(g_ev, index=1, event_id="germany.1", write=True)

    check(
        "write path verifies the pending event went away",
        res_wr_gone.get("ok") is True
        and res_wr_gone.get("pending_before") == 1
        and res_wr_gone.get("pending_after") == 0
        and res_wr_gone.get("event_still_pending") is False
        and res_wr_stuck.get("ok") is False
        and res_wr_stuck.get("pending_after") == 1
        and res_wr_stuck.get("event_still_pending") is True
        and "still in the pending list" in str(res_wr_stuck.get("error") or ""),
        "gone_ok=%s stuck_ok=%s" % (res_wr_gone.get("ok"), res_wr_stuck.get("ok")),
    )

    # the CEventScope vtable the factory installs at +0x38
    import config
    exe = config.binary_path(required=False)
    if exe and os.path.exists(exe):
        data = open(exe, "rb").read()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        nsec = struct.unpack_from("<H", data, pe + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe + 20)[0]
        sec = pe + 24 + opt_size
        body2 = None
        for i in range(nsec):
            off = sec + i * 40
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", data, off + 8)
            if vaddr <= 0x57BEE0 < vaddr + max(vsize, rsize):
                foff = raddr + (0x57BEE0 - vaddr)
                body2 = data[foff:foff + 0x20]
                break
        ok = False
        if body2:
            for j in range(len(body2) - 7):
                if body2[j] == 0x48 and body2[j + 1] == 0x8D and body2[j + 2] == 0x05:
                    disp = struct.unpack_from("<i", body2, j + 3)[0]
                    if 0x57BEE0 + j + 7 + disp == 0x2852168:
                        ok = True
                        break
        check("0x57BEE0 really loads the CEventScope vtable 0x2852168", ok)
    else:
        print("  SKIP  CEventScope vtable PE check (hoi4.exe not installed on this host)")


def test_production_line_specs():
    print("\n[production lines]  hoi4_add_production_line / hoi4_remove_production_line")
    import cmdwin
    import pedis

    add = cmdwin.spec_of("CAddProductionLineCommand")
    check("CAddProductionLineCommand vtable = 0x2A0FBC8 (was a stale 0x4413A48)",
          add["vt"] == 0x2A0FBC8, hex(add["vt"]))
    check("... ctor = 0x11CD270, the only `new(0x40)` + vtable store site",
          add["ctor"] == 0x11CD270, hex(add["ctor"]))
    check("... size = 0x40", add["size"] == 0x40, hex(add["size"]))
    check("... FOUR arguments (tag, variant, mio, stack bool)", add["args"] == 4,
          str(add["args"]))
    got = {f["offset"]: (f["size"], f["arg"]) for f in add["fields"]}
    check("... +0x28 is the i32 country tag from arg1", got.get(0x28) == (4, 1),
          repr(got.get(0x28)))
    check("... +0x2C is the variant handle from arg2", got.get(0x2C) == (8, 2),
          repr(got.get(0x2C)))
    check("... +0x34 is the MIO handle from arg3", got.get(0x34) == (8, 3),
          repr(got.get(0x34)))
    check("... +0x3C is the move-to-top bool from arg4 (contiguous index!)",
          got.get(0x3C) == (1, 4), repr(got.get(0x3C)))
    check("CAddProductionLineCommand is on the windows whitelist",
          cmdwin.win_safe("CAddProductionLineCommand"))
    # build_command walks range(1, n+1) and appends whatever each index holds, so
    # a hole in the mapping shifts every later argument by one and pads a 0 into
    # the stack bool.  That is how the first version put the flag in slot 6.
    idxs = sorted(cmdwin.ARGSPEC["CAddProductionLineCommand"].values())
    check("... ARGSPEC indices are contiguous 1..4 (no hole before the stack arg)",
          idxs == [1, 2, 3, 4], repr(idxs))

    rm = cmdwin.spec_of("CRemoveProductionLineCommand")
    check("CRemoveProductionLineCommand vtable = 0x2A10048", rm["vt"] == 0x2A10048,
          hex(rm["vt"]))
    check("... ctor = 0x11D0210", rm["ctor"] == 0x11D0210, hex(rm["ctor"]))
    check("... takes exactly ONE argument", rm["args"] == 1, str(rm["args"]))
    check("... and stores it at +0x28 (no country tag, no index)",
          [(f["offset"], f["size"]) for f in rm["fields"]] == [(0x28, 8)],
          repr([(hex(f["offset"]), f["size"]) for f in rm["fields"]]))
    check("CRemoveProductionLineCommand is on the windows whitelist",
          cmdwin.win_safe("CRemoveProductionLineCommand"))

    # the ctors really are the functions that stamp those vtables
    for ctor, vt, label in ((add["ctor"], add["vt"], "0x11CD270"),
                            (rm["ctor"], rm["vt"], "0x11D0210")):
        body = pedis.read(ctor, 0x80)
        ok = False
        for j in range(len(body) - 7):
            if body[j] == 0x48 and body[j + 1] == 0x8D \
                    and body[j + 2] in (0x05, 0x0D, 0x15, 0x1D):
                disp = struct.unpack_from("<i", body, j + 3)[0]
                if ctor + j + 7 + disp == vt:
                    ok = True
                    break
        check("%s really loads vtable %#x" % (label, vt), ok)

    # vtable slot +0x48 is CanExecute -- same slot as CSelectEventOptionCommand
    for vt, fn, label in ((add["vt"], 0x11EDB10, "CAddProductionLineCommand"),
                          (rm["vt"], 0x11F18B0, "CRemoveProductionLineCommand")):
        slot = pedis.u64(vt + 0x48) - pedis.IMAGE_BASE
        check("%s vtable+0x48 = CanExecute %#x" % (label, fn), slot == fn, hex(slot))

    # and CanExecute's very first test is `cmp dword [rcx+0x28], edi ; jg`
    body = pedis.read(0x11EDB10, 0x30)
    check("add CanExecute reads +0x28 as an i32 before anything else",
          b"\x39\x79\x28" in body, body[:12].hex())
    check('... and its failure string is "Invalid Target"',
          pedis.cstr(0x2A13FB8) == "Invalid Target", repr(pedis.cstr(0x2A13FB8)))


def main():
    test_naval_regions()
    test_focus_detail()
    test_research_occupancy()
    test_army_group_constants()
    test_create_template_cost()
    test_event_option_scope()
    test_production_line_specs()
    print("\n%s  (%d failure%s)" % ("ALL PASS" if not FAILS else "FAILURES: " + ", ".join(FAILS),
                                    len(FAILS), "" if len(FAILS) == 1 else "s"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
