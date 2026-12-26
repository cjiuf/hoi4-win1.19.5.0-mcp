"""核心总览、进程/会话状态、截图、存档比对与通用命令工具（时钟与红点见 core_clock.py）。"""
from __future__ import annotations

import base64
import glob
import os
import sys

import offsets as O

from .common import (
    TAG,
    _BOOL,
    _INT,
    _STR,
    _srv,
    _win_hwnd,
    game,
    register_tools,
    screenshot,
    tool,
)
from .core_clock import register_pause_in_hours, register_tail_clock_tools


def _save_dir():
    """返回 Paradox HOI4 存档目录（Windows Documents / OneDrive，兜底 Linux 路径）。"""
    if sys.platform == "win32":
        home = os.path.expanduser("~")
        for cand in (
            os.path.join(home, "Documents", "Paradox Interactive", "Hearts of Iron IV", "save games"),
            os.path.join(home, "OneDrive", "Documents", "Paradox Interactive", "Hearts of Iron IV", "save games"),
        ):
            if os.path.isdir(cand):
                return cand
        return os.path.join(home, "Documents", "Paradox Interactive", "Hearts of Iron IV", "save games")
    return os.path.expanduser("~/.local/share/Paradox Interactive/Hearts of Iron IV/save games")


register_tools([
    (
        "hoi4_overview",
        "Full macro picture for the player (or a given country): date, alerts (red-dot "
        "summary), industry, political power, stability, war support, manpower, active focus, "
        "research slots, active ideas/laws, production lines, construction queue. "
        "The first thing to call each turn. "
        "`alerts` now also carries AIR_NO_MISSION / NAVY_NO_MISSION / UNASSIGNED_DIVS: "
        "if you see AIR_NO_MISSION the air force is doing NOTHING (every wing at mission 0) "
        "-- call hoi4_air_mission or hoi4_housekeep; if you see NAVY_NO_MISSION every task "
        "force is idle -- call hoi4_naval_mission. These two were ignored in every previous "
        "campaign and the Luftwaffe never flew a single sortie. "
        "Also: hoi4_overview -> hoi4_housekeep at the top of every turn covers air, navy, "
        "research, construction, production, politics, recruitment and divisions at once.",
        TAG, None,
        lambda a: game().overview(a.get("tag")),
    ),
    (
        "hoi4_thresholds",
        "BANKED-RESOURCE ALARMS. Political power (warn at >=1000 -- the cap is 2000, so "
        "everything above that is thrown away) and army / navy / air experience (warn at "
        ">=100 -- one grand-doctrine or air-doctrine step costs about that). Returns the "
        "three XP pools plus `reached`, the list of thresholds currently crossed, and "
        "`spend_hint` for what that pool can actually buy. "
        "The same conditions also show up inside hoi4_overview `alerts` as PP_CAPPING and "
        "XP_READY(<service>), so the per-turn checklist sees them without an extra call.",
        TAG, None,
        lambda a: game().thresholds(a.get("tag")),
    ),
    (
        "hoi4_housekeep",
        "ONE-CLICK RED-DOT CLEANUP: fill every empty research slot, fill the construction "
        "queue to >=6 factories, put idle military factories into the main infantry/artillery/"
        "tank lines, spend overflowing political power on positive decisions, fold "
        "unassigned divisions into an army with a commander, give the air wings a mission "
        "AND attach them to the armies, and give every idle fleet a Patrol mission. "
        "Every sub-step is independent and reports its own result.",
        dict(TAG, target_construction=_INT,
             technologies={"type": "array", "items": _STR, "description": "Preferred research tech ids"}),
        None,
        lambda a: game().housekeep(a.get("tag"), a.get("target_construction"), a.get("technologies") or []),
    ),
])


def _resolve_injections_count(p):
    """统一读取本会话累计注入次数（兼容 Proc.call_count、Backend.call_count 与 winject 进程计数）。"""
    if p is None:
        return None
    cnt = getattr(p, "call_count", None)
    if cnt is not None:
        return int(cnt)
    be = getattr(p, "be", None)
    be_cnt = getattr(be, "call_count", None) if be is not None else None
    if be_cnt is not None:
        return int(be_cnt)
    if sys.platform == "win32":
        pid = getattr(p, "pid", None)
        if pid is not None:
            try:
                from process import winject as _wj
                return int(_wj.call_count(pid))
            except Exception:
                return 0
    return 0


def _fill_status_extras(g, out: dict):
    """安全补齐速度、暂停、窗口、profile/assets 与红点摘要字段。"""
    import diag as _diag
    try:
        sp = g.game_speed()
        out["game_speed"], out["game_speed_ui"] = sp.get("speed"), sp.get("ui_speed")
    except Exception as exc:
        _diag.warn("mcp.core.status.game_speed", exc)
    try:
        import session as _sess
        out["paused"] = _sess.is_paused(g)
    except Exception as exc:
        _diag.warn("mcp.core.status.paused", exc)
    try:
        import windowstate
        out["window"] = windowstate.state(g.p.pid)
    except Exception as exc:
        out["window"] = {"error": repr(exc)}
    if sys.platform == "win32":
        try:
            import profile as _prof
            out["profile"] = _prof.summary()
            out["profile_live"] = _prof.verify_live_process(g.p)
        except Exception as exc:
            out["profile"] = {"error": repr(exc)}
        try:
            import assets as _assets
            out["assets"] = _assets.summary()
        except Exception as exc:
            out["assets"] = {"error": repr(exc)}
    try:
        from mcp_server.runtime import get_reddots
        _rd = get_reddots()
        out["red_dots"] = _rd.summary(g)
    except Exception as exc:
        out["red_dots"] = {"error": repr(exc)}


@tool(
    "hoi4_status",
    "Connection status: process, version, date, country count, "
    "and how many ptrace/thread-hijack injections this session has made. "
    "`date` is the SAME dict hoi4_date returns (both call Game.date()), "
    "so the two can never disagree -- if they look different, the "
    "value changed between the calls, not the code path.",
)
def _status(a):
    g = game()
    by_caller = {}
    try:
        if hasattr(g.p, "injection_breakdown"):
            by_caller = g.p.injection_breakdown(top=12) or {}
        elif sys.platform == "win32":
            from process import winject as _wj
            by_caller = _wj.call_breakdown(getattr(g.p, "pid", None), top=12) or {}
    except Exception:
        by_caller = {}
    out = {
        "pid": g.p.pid,
        "image_base": hex(g.p.base),
        "version": O.VERSION,
        "date": g.date(),
        "player": g.player_tag(),
        "countries": len(g.tags()),
        "injections": _resolve_injections_count(g.p),
        "injections_scope": "current_python_process",
        "injections_by_caller": by_caller,
        "winject_recovery": _srv()._WINJECT_RECOVERY,
    }
    _fill_status_extras(g, out)
    return out


@tool("hoi4_get_country",
      "Summary of one country (factories, political power, stability, war support, manpower...).",
      {"tag": _STR}, ["tag"])
def _get_country(a):
    g = game()
    with g:
        return g.country(a["tag"]).summary()


@tool("hoi4_list_countries", "Country tags; only_majors=true returns a summary of the major powers.",
      {"only_majors": _BOOL, "limit": _INT})
def _list_countries(a):
    g = game()
    if a.get("only_majors"):
        majors = ["GER", "ENG", "SOV", "USA", "JAP", "ITA", "FRA"]
        with g:
            return {t: g.country(t).summary() for t in majors if t in g.tags()}
    tags = g.tags()
    return {"count": len(tags), "tags": tags[:a.get("limit")] if a.get("limit") else tags}


@tool(
    "hoi4_get_modifiers",
    "Every modifier currently active on the country (national spirits, ideas, tech "
    "bonuses). `totals` is the flat sum; `by_source` attributes each modifier to the "
    "national spirit / law that carries it (read from each active CIdea's own modifier "
    "list); `unattributed` lists the ones that come from tech, focus effects, "
    "occupation or difficulty, which are not walked here.",
    TAG,
)
def _mods(a):
    c = game().country(a.get("tag") or game().player_tag())
    tot = c.modifiers()
    try:
        src = c.modifier_sources()
    except Exception as exc:
        return {"totals": tot, "by_source_error": repr(exc)}
    sums, residual = {}, {}
    for k, rows in (src or {}).items():
        try:
            sums[k] = round(sum(float(r.get("value") or 0) for r in rows), 6)
        except Exception:
            continue
    for k, v in tot.items():
        if k not in sums:
            continue
        try:
            d = round(float(v) - sums[k], 6)
        except Exception:
            continue
        if abs(d) > 1e-9:
            residual[k] = d
    return {
        "totals": tot,
        "by_source": src,
        "by_source_sum": sums,
        "residual": residual,
        "unattributed": sorted(k for k in tot if k not in src),
        "partially_attributed": sorted(residual),
        "by_source_only": sorted(k for k in src if k not in tot),
        "note": ("residual = totals - sum(by_source); a non-zero residual is a "
                 "modifier that comes from tech / focus / occupation / "
                 "difficulty, which this reader does not walk."),
    }


register_tools([
    ("hoi4_date", "Current in-game date.", None, None, lambda a: game().date()),
    (
        "hoi4_set_game_speed",
        "Set game speed (0 = UI 1-bar .. 4 = UI 5-bar full speed; pass allow_max_speed=false to cap at UI 4-bar). "
        "Writes CCurrentGameState+0x4BC directly (0-injection, works while paused or backgrounded) and verifies by readback. "
        "When running (unpaused), also samples live clock rate (~2.2s) for "
        "`measured_rate` (days/sec); pass `measure_seconds` (0..20) to override.",
        {"speed": _INT,
         "measure_seconds": {"type": "number",
                             "description": "Optional clock sampling seconds (0 = skip, "
                                            ">0 = sample live days/sec; if paused, briefly "
                                            "unpauses and restores pause)."},
         "allow_max_speed": dict(_BOOL, description="Optional: set false to cap at UI speed 4 (default true)."),
         "use_command": dict(_BOOL, description="Optional: send CSetGameSpeedCommand instead of direct write.")},
        ["speed"],
        lambda a: game().set_game_speed(
            a["speed"], measure_seconds=a.get("measure_seconds"),
            use_command=bool(a.get("use_command", False)),
            allow_max_speed=a.get("allow_max_speed"),
        ),
    ),
])

register_pause_in_hours()


@tool(
    "hoi4_screenshot",
    "Screenshot, for visual confirmation. Does NOT raise or focus the game window by "
    "default, so it never interrupts the player. focus=true brings the window forward. "
    "crop example: '620x30+0+0'. An UNCROPPED shot is downscaled to <=1600 px wide and "
    "<=1.8 MB so the client can always render it; pass crop when you need to read small "
    "text (a crop keeps full resolution).",
    {"crop": _STR, "focus": _BOOL},
)
def _shot(a):
    data = screenshot(a.get("crop"), a.get("focus", False))
    out = {"_image": base64.b64encode(data).decode(), "bytes": len(data)}
    try:
        from PIL import Image as _Im
        import io as _io
        with _Im.open(_io.BytesIO(data)) as _im:
            out["width"], out["height"] = _im.width, _im.height
    except (OSError, ValueError, AttributeError):
        out.setdefault("width", None)
    out["cropped"] = bool(a.get("crop"))
    try:
        import ctypes as _ct
        hwnd = _win_hwnd()
        out["minimized"] = bool(hwnd and _ct.windll.user32.IsIconic(hwnd))
    except Exception:
        out["minimized"] = None
    if out.get("minimized"):
        out["hint"] = ("游戏窗口已最小化：Windows 只能截到窗口矩形，所以拿到的是黑条。"
                       "把 HOI4 恢复（点任务栏）后再截图；focus=true 也会恢复窗口，"
                       "但那会把游戏提到前台，默认不做。")
    elif out.get("bytes", 0) < 2000 and not a.get("crop"):
        out["hint"] = ("截图只有 %d 字节，基本是黑屏：窗口可能被别的程序挡住或刚切走。"
                       % out.get("bytes", 0))
    return out


register_tools([
    (
        "hoi4_full_report",
        "The wide turn-start report: overview + resources + statistics + armies + division "
        "templates + fleets + command power + selectable focuses + faction.",
        TAG, None,
        lambda a: game().full_report(a.get("tag")),
    ),
    (
        "hoi4_country_stats",
        "Country summary plus the live checks that are cheap and exact: factories, PP, "
        "stability, war support, manpower, divisions, at_war, is_major. On the Windows "
        "build the old ~44 trigger statistics (casualties / surrender_progress / "
        "convoy_threat ...) are NOT available -- the field `unavailable` says which, and "
        "`source` says why. A missing field never means zero.",
        dict(TAG, raw=_BOOL), None,
        lambda a: game().country_stats(a.get("tag"), a.get("raw", False)),
    ),
    (
        "hoi4_script_variable",
        "Read ONE dynamic variable by name (e.g. 'command_power', 'manpower_k', "
        "'political_power'). Returns `known` (is the name in the engine's own "
        "registry), `value` when this build has a native reader for it, and "
        "`similar` names when the name does not exist. Call hoi4_dynamic_variables "
        "for the full authoritative list.\n\n"
        "Some names take an @argument and answer 0 WITHOUT it: "
        "'num_equipment_in_armies@infantry_equipment' (equipment held by divisions), "
        "'num_equipment@infantry_equipment' (in the stockpile), "
        "'num_of_civilian_factories_in_cores@GER' (my core states controlled by GER). "
        "An archetype name sums all its variants; an unknown name answers 0, exactly "
        "like the engine.\n\n"
        "via='native' (default) reads pure memory. via='console' additionally falls "
        "back to the developer command `get_var`, which reaches variables that have "
        "no native reader -- but that is a CHEAT path, use it only in tests, and "
        "never for pc_total_score/pc_current_score (they assert outside a peace "
        "conference and kill the process).",
        dict(TAG, name=_STR,
             via=dict(_STR, description="native (default) | console (cheat fallback)")),
        ["name"],
        lambda a: game().script_variable(a["name"], a.get("tag"), a.get("via") or "native"),
    ),
    (
        "hoi4_dynamic_variables",
        "Every dynamic variable the engine's own registry knows (265 names on "
        "1.19.5.0 PE), read live from the static registry at RVA 0x33DF1D0. "
        "`native` = the subset hoi4_script_variable can return a value for. "
        "Use this instead of guessing a name: the registry is authoritative.",
        TAG, None,
        lambda a: game().dynamic_variables(),
    ),
    (
        "hoi4_command_help",
        "Spell out the PARAMETERS of a player command: which offset, which type, which object "
        "it expects and where to get the value. Call this before hoi4_send_command.",
        {"name": _STR}, ["name"],
        lambda a: game().command_help(a["name"]),
    ),
    (
        "hoi4_player_commands",
        "Every action a player can take (370 CCommand classes) with their field layouts. "
        "Executed through hoi4_send_command. Examples: CDiplomaticActionCommand, "
        "COrderNewFrontCommand, CCreateDivisionTemplateCommand, CDeployAirWingCommand...",
        {"filter": _STR}, None,
        lambda a: game().player_commands(a.get("filter", "")),
    ),
    (
        "hoi4_send_command",
        "Send ANY player command via the game's command queue (not a cheat). name: class from "
        "calling/tables/commands.txt or hoi4_player_commands (HOI4_MCP_ALLOW_DEBUG=1). fields: "
        "{'arg0': '<value>', ...} accepting 'focus:', 'tech:', 'idea:', 'decision:', 'country:', "
        "'state:', 'building:', 'equipment:', 'character:', 'template:', 'army:', 'fleet:', "
        "'subunit:', 'wargoal:', 'ptr:0x...' or plain numbers. Inspect fields via "
        "hoi4_command_help (HOI4_MCP_ALLOW_DEBUG=1).",
        dict(TAG, name=_STR, fields={"type": "object"}, force=_BOOL), ["name"],
        lambda a: game().send_command(a["name"], a.get("fields") or {}, a.get("tag"), a.get("force", False)),
    ),
])


@tool(
    "hoi4_handle",
    "The in-game handle ({type,id}) of an object. Army and general commands take handles "
    "rather than pointers. kind: character|division (division accepts index or 0x... ptr).",
    {"kind": _STR, "key": _STR, "tag": _STR}, ["kind", "key"],
)
def _handle(a):
    g = game()
    kind = str(a.get("kind") or "").strip().lower()
    key = a.get("key")
    try:
        if kind == "character":
            return g.character_handle(key, a.get("tag"))
        if kind == "division":
            return g.division_handle(key, a.get("tag"))
        return {"ok": False, "error": "unsupported kind %r (expected 'character' or 'division')" % kind}
    except (ValueError, IndexError, KeyError) as exc:
        return {"ok": False, "kind": kind, "key": key, "error": str(exc)}


register_tools([
    (
        "hoi4_country_subsystems",
        "Every subsystem of a country (research, production, politics, diplomacy, intelligence, "
        "occupation, operations, projects...) with class names and the arrays inside them. The "
        "starting point for exploring an unwrapped mechanic; continue with hoi4_browse_object.",
        TAG, None,
        lambda a: game().country_subsystems(a.get("tag")),
    ),
    (
        "hoi4_list_database",
        "List one of the game's item databases: war_goals, occupation_laws, buildings, "
        "technologies, ideas, decisions, equipment, focuses, character_templates, "
        "scripted_diplomatic_actions.",
        {"which": _STR, "filter": _STR, "limit": _INT}, ["which"],
        lambda a: game().list_database(a["which"], a.get("filter", ""), a.get("limit", 200)),
    ),
    (
        "hoi4_browse_object",
        "ADVANCED: dump the fields of an unknown game object with class names and strings. For "
        "discovering new mechanics.",
        {"ptr": _STR, "span": _INT}, ["ptr"],
        lambda a: game().browse_object(a["ptr"], a.get("span", 0x100)),
    ),
])


@tool(
    "hoi4_save_compare",
    "Compare countries FROM A SAVE FILE, without touching the running game. Parses "
    "ironman/binary saves with the game's own token table. Splits factories into CORE and "
    "OCCUPIED, because factories in occupied states only work in proportion to compliance "
    "and the raw total is misleading. Without save, the newest one is used.",
    {"tags": {"type": "array", "items": _STR, "description": "Karsilastirilacak tag'ler"},
     "save": {"type": "string", "description": "File name (optional)"}},
    ["tags"],
)
def _save_compare(a):
    import savereader
    s_dir = _save_dir()
    if a.get("save"):
        path = a["save"] if os.path.isabs(a["save"]) else os.path.join(s_dir, a["save"])
    else:
        files = sorted(glob.glob(s_dir + "/*.hoi4"), key=os.path.getmtime, reverse=True)
        if not files:
            return {"ok": False, "error": "save not found"}
        path = files[0]
    tokens = savereader.load_tokens()
    if not tokens:
        try:
            savereader.dump_tokens(game())
            tokens = savereader.load_tokens()
        except Exception:
            return {"ok": False, "error": "no token table yet; the game must have been open at least once"}
    return {
        "save": os.path.basename(path),
        "meta": savereader.meta(path, tokens),
        "countries": savereader.compare(path, [t.upper() for t in a["tags"]], tokens),
    }


@tool("hoi4_save_list", "Save files and their metadata (player, ideology, date, version).")
def _save_list(a):
    import savereader
    s_dir = _save_dir()
    tokens = savereader.load_tokens()
    out = []
    for f in sorted(glob.glob(s_dir + "/*.hoi4"), key=os.path.getmtime, reverse=True)[:12]:
        try:
            rec = {"file": os.path.basename(f), "mb": round(os.path.getsize(f) / 1e6, 1)}
            m = savereader.meta(f, tokens)
            if "date" in m:
                rec["date_raw"] = m["date"]
                m["date"] = savereader.decode_date(m["date"], 43800000) or m["date"]
            rec.update(m)
            out.append(rec)
        except Exception as exc:
            out.append({"file": os.path.basename(f), "error": str(exc)})
    return {"count": len(out), "saves": out}


@tool(
    "hoi4_session_info",
    "SESSION SUMMARY. Call this first: which country you are playing (my_tag/my_country), "
    "single or multiplayer (is_multiplayer, player_count, players), whether you are at war, "
    "active land combats, date.",
)
def _session_info(a):
    import session
    return session.info(game())


register_tail_clock_tools()
