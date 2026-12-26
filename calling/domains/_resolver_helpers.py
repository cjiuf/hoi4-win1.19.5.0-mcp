"""名称/句柄解析、数据库浏览、通用命令分发与 RTTI 动作类枚举辅助模块。"""
from __future__ import annotations

import os
import re
import struct

import offsets as O

from ._shared import (
    BT_KEY, CALLING_DIR, CH_KEY, CO_ARMIES, CO_ARMY_UPGRADES, CO_CONT_FOCUS_PAL,
    CO_COUNTRY_INTEL, CO_DECISIONS, CO_DIPLOMACY, CO_FACTION, CO_FOCUS_PROGRESS,
    CO_FOCUS_TREE, CO_INTEL_AGENCY, CO_OCCUPATION, CO_OPERATIONS, CO_POLITICS,
    CO_PRODUCTION, CO_PROGRAM_STATUS, CO_PROJECT_POOL, CO_RESOURCES,
    CO_TECH_STATUS, DECISION_NAME, ET_ID, ET_NAME, HANDLE_OFFSETS, IDEA_NAME,
    NF_KEY, TT_NAME, _arr, item_name,
)

DATABASE_ARRAYS = {
    "war_goals": ("CWarGoalDatabase", 0x40, None),
    "occupation_laws": ("COccupationLawDatabase", 0x58, None),
    "buildings": ("CBuildingDatabase", O.BLD_DB_ITEMS, BT_KEY),
    "technologies": ("CTechnologyDatabase", 0x48, TT_NAME),
    "ideas": ("CIdeaDatabase", 0x68, IDEA_NAME),
    "decisions": ("CDecisionDatabase", 0x28, DECISION_NAME),
    "equipment": ("CEquipmentDatabase", 0x68, ET_NAME),
    "focuses": ("CNationalFocusDatabase", 0x58, NF_KEY),
    "character_templates": ("CCharacterTemplateDatabase", 0x28, None),
    "scripted_diplomatic_actions": ("CScriptedDiplomaticActionTemplateDatabase", 0x160, None),
}

REF_TYPES = {
    "focus": "Focus key (hoi4_focus_list / hoi4_selectable_focuses)",
    "tech": "Technology name (hoi4_research_available)",
    "idea": "Idea, law or advisor key (hoi4_ideas_available)",
    "decision": "Decision key (hoi4_decisions)",
    "building": "Building key (hoi4_building_types) -> id",
    "equipment": "Equipment name (hoi4_equipment_types) -> id",
    "country": "Country tag (GER/FRA/...) -> tag id",
    "state": "State id",
    "character": "Character key (hoi4_characters / hoi4_generals)",
    "template": "Division template: index or name (hoi4_division_templates)",
    "army": "Army index (hoi4_armies)",
    "fleet": "Fleet index or name (hoi4_fleets)",
    "subunit": "Battalion type key (hoi4_subunit_types)",
    "wargoal": "War goal name (hoi4_list_database war_goals)",
    "occupationlaw": "Occupation law name",
    "int": "A plain integer",
    "ptr": "Ham pointer (0x...)",
    "charhandle": "Character handle (write as i64: i64@<offset>)",
    "divhandle": "Division handle (write as i64)",
}

OBJECT_BY_NAMEOFF = {
    0x08: "CTechnologyTemplate / CEquipmentType / CBuilding (tech: / equipment: / building:)",
    0x10: "CEquipmentType / CSubUnitDefinition (equipment: / subunit:)",
    0x18: "CNationalFocus / CIdea (focus: / idea:)",
    0x20: "CCharacter / CReferencedDivisionTemplate (character: / template:)",
    0xD8: "CFleet (fleet:)",
    0x118: "CDecision (decision:)",
    0x248: "CBuildingTemplate (building:)",
}

KIND_HELP = {
    "handle": "A unit or character HANDLE: 'charhandle:GER_x' or 'divhandle:<index>' "
              "(or get one with hoi4_handle when HOI4_MCP_ALLOW_DEBUG=1; written as an i64)",
    "ptr": "An object pointer: 'focus:', 'tech:', 'idea:', 'decision:', 'template:', "
           "a reference such as 'subunit:', 'fleet:', 'character:' or 'wargoal:'",
    "int": "Integer",
    "bool": "0 / 1",
    "deref": "The object's first int32, usually a CCountryTag. Pass 'country:FRA'",
}

COUNTRY_SUBSYSTEMS = {
    "technology": CO_TECH_STATUS, "production": CO_PRODUCTION,
    "army_upgrades": CO_ARMY_UPGRADES, "diplomacy": CO_DIPLOMACY,
    "politics": CO_POLITICS, "decisions": CO_DECISIONS,
    "intelligence_agency": CO_INTEL_AGENCY, "country_intel": CO_COUNTRY_INTEL,
    "focus_tree": CO_FOCUS_TREE, "focus_progress": CO_FOCUS_PROGRESS,
    "continuous_focus_palette": CO_CONT_FOCUS_PAL, "faction": CO_FACTION,
    "resources": CO_RESOURCES, "occupation": CO_OCCUPATION,
    "operations": CO_OPERATIONS, "project_pool": CO_PROJECT_POOL,
    "program_status": CO_PROGRAM_STATUS,
}


# ------------------------------------------------------------------ 分类引用解析器
def _res_focus(g, c, val):
    f = g.find_focus(val, c.tag)
    if f:
        return f
    for x in g.continuous_focuses(c.tag):
        if x["key"] == val:
            return int(x["ptr"], 16)
    raise KeyError("no such focus: %s" % val)


def _res_tech(g, _c, val):
    g._load_tech_db()
    t = (g._tech_by_name or {}).get(val)
    if not t:
        raise KeyError("no such technology: %s" % val)
    return t


def _res_idea(g, c, val):
    for i in g.available_ideas(c.tag):
        if i["key"] == val:
            return i["ptr"]
    raise KeyError("no such idea: %s" % val)


def _res_decision(g, c, val):
    for which in ("missions", "ordinary", "targeted", "active"):
        for d in g.decisions(c.tag, which, rich=False):
            if d["key"] == val:
                return d["ptr"]
    raise KeyError("no such decision: %s" % val)


def _res_building(g, _c, val):
    g._load_buildings()
    b = g._bld_by_key.get(val)
    if not b:
        raise KeyError("no such building: %s" % val)
    return b["id"]


def _res_equipment(g, _c, val):
    g._load_equipment()
    t = g._eq_by_name.get(val)
    if not t:
        raise KeyError("no such equipment: %s" % val)
    return t if isinstance(t, int) else g.p.i32(t + ET_ID)


def _res_country(g, _c, val):
    g._load_tags()
    v = val.upper()
    if v not in g._tags:
        raise KeyError("no such tag: %s" % v)
    return g._tags.index(v)


def _res_character(g, c, val):
    for ch in g.characters(c.tag, limit=5000)["characters"]:
        if ch["key"] == val or ch["name"] == val:
            return int(ch["ptr"], 16)
    raise KeyError("no such character: %s" % val)


def _res_template(g, c, val):
    tl = g.division_templates(c.tag)
    if val.isdigit():
        return int(tl[int(val)]["ptr"], 16)
    for t in tl:
        if t["name"] == val:
            return int(t["ptr"], 16)
    raise KeyError("no such template: %s" % val)


def _res_fleet(g, c, val):
    fl = g.fleets(c.tag)
    if val.isdigit():
        return int(fl[int(val)]["ptr"], 16)
    for f in fl:
        if f["name"] == val:
            return int(f["ptr"], 16)
    raise KeyError("no such fleet: %s" % val)


def _res_subunit(g, c, val):
    for s in g.subunit_types(c.tag):
        if s["key"] == val:
            return int(s["ptr"], 16)
    raise KeyError("no such battalion: %s" % val)


def _res_db_item(g, kind: str, val: str):
    if kind == "wargoal" and hasattr(g, "_win_wargoal_types_map"):
        wmap = g._win_wargoal_types_map()
        if wmap:
            if val in wmap:
                return wmap[val]
            raise KeyError("no such wargoal: %s (valid: %s)" % (val, ", ".join(sorted(wmap))))
    which = "war_goals" if kind == "wargoal" else "occupation_laws"
    cls, off, _ = g.DATABASE_ARRAYS[which]
    db = g.oi.singleton(cls)
    if db:
        for it in _arr(g.p, db, off):
            for o in range(0, 0x300, 8):
                v2 = item_name(g.p, it + o)
                if v2 and v2.isprintable() and 2 < len(v2) < 48:
                    if v2 == val:
                        return it
                    break
    raise KeyError("no such %s: %s" % (kind, val))


_KIND_RESOLVERS = {
    "int": lambda g, c, val: int(val),
    "ptr": lambda g, c, val: int(val, 0),
    "state": lambda g, c, val: int(val),
    "army": lambda g, c, val: _arr(g.p, c.ptr, CO_ARMIES)[int(val)],
    "focus": _res_focus,
    "tech": _res_tech,
    "idea": _res_idea,
    "decision": _res_decision,
    "building": _res_building,
    "equipment": _res_equipment,
    "country": _res_country,
    "character": _res_character,
    "template": _res_template,
    "fleet": _res_fleet,
    "subunit": _res_subunit,
    "wargoal": lambda g, c, val: _res_db_item(g, "wargoal", val),
    "occupationlaw": lambda g, c, val: _res_db_item(g, "occupationlaw", val),
}


def resolve_ref(g, spec, tag=None):
    """将 'kind:value' 引用解析为内存指针或 ID；整数与 0x... 原样返回。"""
    if isinstance(spec, str) and spec.startswith(("charhandle:", "divhandle:")):
        kind, _, val = spec.partition(":")
        h = g.character_handle(val, tag) if kind == "charhandle" else g.division_handle(val, tag)
        return (h["id"] << 32) | (h["type"] & 0xFFFFFFFF)
    if isinstance(spec, int):
        return spec
    s = str(spec).strip()
    if s.startswith("0x"):
        return int(s, 16)
    if ":" not in s:
        return int(s)
    kind, _, val = s.partition(":")
    fn = _KIND_RESOLVERS.get(kind.lower())
    if fn is None:
        raise KeyError("unknown reference kind: %s (valid: %s)" % (kind.lower(), sorted(g.REF_TYPES)))
    return fn(g, g._c(tag), val)


# ------------------------------------------------------------------ 目录/对象浏览与发令
def player_commands(g, verified_names, filter_text="", with_params=True):
    cat = g.cmd.catalog()
    ctors = g.cmd.ctor_catalog()
    f = filter_text.lower()
    out = {}
    for k, v in sorted(cat.items()):
        if f and f not in k.lower():
            continue
        rec = {
            "size": v.get("size"),
            "type_id": hex(v["type_id"]) if v["type_id"] else None,
            "verified": k in verified_names,
            "has_params": bool(ctors.get(k, {}).get("fields")),
        }
        if with_params:
            try:
                rec["parameters"] = g.command_help(k)["parameters"]
            except Exception:
                rec["parameters"] = []
        out[k] = rec
    return {
        "count": len(out),
        "note": "use hoi4_send_command to fill in the parameters; "
                "values can be given by name, such as 'focus:xxx' / 'tech:xxx' / 'charhandle:xxx'",
        "commands": out,
    }


def list_database(g, which: str, filter_text="", limit=200):
    if which not in g.DATABASE_ARRAYS:
        return {"error": "unknown database", "available": sorted(g.DATABASE_ARRAYS)}
    cls, off, nameoff = g.DATABASE_ARRAYS[which]
    db = g.oi.singleton(cls)
    if not db:
        return {"error": "%s 在内存里找不到（类名可能拼错，或该对象还没创建）" % cls}
    p, out, f = g.p, [], filter_text.lower()
    for it in _arr(p, db, off):
        nm = item_name(p, it + nameoff) if nameoff is not None else None
        if nm is None:
            for o in range(0, 0x300, 8):
                v = item_name(p, it + o)
                if v and v.isprintable() and 2 < len(v) < 48 and not v.startswith("/"):
                    nm = v
                    break
        if nm and (not f or f in nm.lower()):
            out.append(nm)
        if len(out) >= limit:
            break
    return {"database": which, "count": len(out), "items": out}


def browse_object(g, ptr, span=0x100):
    p = g.p
    if isinstance(ptr, str):
        ptr = int(ptr, 16)
    d = p.try_read(ptr, span)
    if not d:
        return {"error": "okunamadi"}
    rows = []
    for i in range(0, len(d) - 8, 8):
        v = struct.unpack_from("<Q", d, i)[0]
        row = {"off": hex(i), "u64": hex(v), "i32": struct.unpack_from("<i", d, i)[0]}
        c = g.oi.class_of(v) if 0x10000 < v < 0x7FFFFFFFFFFF else None
        if c:
            row["class"] = c
        s = item_name(p, ptr + i)
        if s and s.isprintable() and 1 < len(s) < 60:
            row["str"] = s
        rows.append(row)
    return {"ptr": hex(ptr), "class": g.oi.class_of(ptr), "fields": rows}


def country_subsystems(g, tag=None):
    from probe import describe
    p, c = g.p, g._c(tag)
    out, unsupported = {}, []
    for name, off in sorted(g.COUNTRY_SUBSYSTEMS.items()):
        if off is None:
            unsupported.append(name)
            out[name] = {"offset": None, "supported": False, "reason": "offset unverified on this build"}
            continue
        try:
            ptr = p.u64(c.ptr + off)
        except Exception as e:
            out[name] = {"offset": hex(off), "error": repr(e)}
            continue
        if not ptr:
            out[name] = None
            continue
        try:
            arrs = [
                {"offset": r["off"], "size": r["size"], "elem": r["elem"]}
                for r in describe(p, ptr, g.oi, span=0x300) if r["size"]
            ]
        except Exception:
            arrs = []
        out[name] = {"offset": hex(off), "ptr": hex(ptr), "class": g.oi.class_of(ptr), "arrays": arrs[:12]}
    if unsupported:
        out["_unsupported"] = unsupported
    return out


def send_command(g, name: str, fields: dict = None, tag=None, force=False):
    c = g._c(tag)
    f = {k: g.resolve(v, c.tag) for k, v in (fields or {}).items()}
    spec0, _src0 = g.cmd.spec_for(name)
    raw_keys = [k for k in f if "@" in str(k) or str(k).startswith("0x")]
    known_offs = {fl[0] for fl in spec0["fields"]}
    risky = [
        k for k in raw_keys
        if (int(str(k).split("@")[-1], 16) if "0x" in str(k) else -1) not in known_offs
    ]
    if risky and not force:
        return {
            "ok": False, "blocked": True,
            "error": "This command's field layout is unverified; writing to unknown offsets can crash the game: %s" % risky,
            "hint": "Check the parameters with hoi4_command_help (requires HOI4_MCP_ALLOW_DEBUG=1) "
                    "or calling/tables/commands.txt. Pass force=true to try anyway.",
            "known_offsets": [hex(o) for o in sorted(known_offs)],
        }
    for fl in spec0["fields"]:
        if fl[1] != "<Q":
            continue
        val = f.get(fl[2])
        if val and not (0x10000 < val < 0x7FFFFFFFFFFF):
            return {"ok": False, "blocked": True, "error": "field %s is not a valid object pointer: %#x" % (fl[2], val)}
    spec, _src = g.cmd.spec_for(name)
    if any(fl[2] == "tag" for fl in spec["fields"]) and "tag" not in f and "0x24" not in f:
        f["tag"] = c.tag_id
    with g:
        r = g.cmd.send_raw(name, f)
    g._settle()
    return r


def command_help(g, name: str):
    spec, src = g.cmd.spec_for(name)
    key = spec.get("name", name)
    ctors = g.cmd.ctor_catalog().get(key, {})
    bykind = {f["offset"]: f for f in ctors.get("fields", [])}
    auto = g.cmd.catalog().get(key, {})
    nameoffs = {o: n for o, _k, n in auto.get("fields", [])}
    params = []
    for off, fmt, fname in spec["fields"]:
        if fname == "tag":
            params.append({
                "name": "tag", "offset": hex(off), "type": "CCountryTag",
                "note": "filled in automatically (the player's country); use 'country:FRA' for another country",
            })
            continue
        f = bykind.get(off, {})
        kind = "ptr" if f.get("kind", "").startswith("field") else f.get("kind", "")
        hint = g.OBJECT_BY_NAMEOFF.get(nameoffs.get(off, 0))
        params.append({
            "name": fname, "offset": hex(off),
            "bytes": {"<q": 8, "<Q": 8, "<i": 4, "<h": 2, "<B": 1}.get(fmt, 8),
            "kind": kind or ("ptr" if fmt in ("<Q", "<q") else "int"),
            "ctor_arg": f.get("arg"),
            "expects": hint or g.KIND_HELP.get(kind, "number"),
        })
    return {
        "command": key, "source": src, "size": spec.get("size"),
        "parameters": params,
        "usage": "hoi4_send_command(name='%s', fields={'arg0': '<value>', ...})" % key,
        "reference_types": g.REF_TYPES,
    }


def handle_of(g, ptr):
    if isinstance(ptr, str):
        ptr = int(ptr, 16)
    cls = g.oi.class_of(ptr)
    off = HANDLE_OFFSETS.get(cls, 0x08)
    a, b = struct.unpack("<ii", g.p.read(ptr + off, 8))
    return {"class": cls, "type": a, "id": b, "ptr": hex(ptr)}


def character_handle(g, key, tag=None):
    p, want = g.p, str(key).strip()
    low = want.lower()

    def _key(ch):
        k = item_name(p, ch + CH_KEY)
        if not k:
            try:
                k, _nm = g._extract_char_key_and_name(ch)
            except Exception:
                k = None
        return k

    chars = g.all_characters(tag)
    for ch in chars:
        if _key(ch) == want:
            return g.handle_of(ch)
    for ch in chars:
        k = _key(ch)
        if k and k.lower() == low:
            return g.handle_of(ch)
    try:
        pool = list(g.oi.instances("CCharacter"))
    except Exception:
        pool = []
    for ch in pool:
        k = _key(ch)
        if k and (k == want or k.lower() == low):
            return g.handle_of(ch)
    raise KeyError("no such character: %s" % key)


def division_handle(g, index_or_ptr, tag=None):
    divs = _arr(g.p, g._c(tag).ptr, CO_ARMIES)
    is_hex = isinstance(index_or_ptr, str) and index_or_ptr.strip().lower().startswith("0x")
    val = int(index_or_ptr.strip(), 0) if isinstance(index_or_ptr, str) else int(index_or_ptr)
    if is_hex or val >= 0x10000:
        res = g.handle_of(val)
        if val in divs:
            res["index"] = divs.index(val)
        return res
    if not (0 <= val < len(divs)):
        raise IndexError("division index %d out of range (0..%d)" % (val, len(divs) - 1))
    res = g.handle_of(divs[val])
    res["index"] = val
    return res


def win_action_classes():
    import safe_cache
    pkl = os.path.join(CALLING_DIR, "..", "research", "windows", "rtti_win.pkl")
    if not safe_cache.exists(pkl):
        return {
            "ok": False, "source": "pe-rtti",
            "error": "rtti_win cache is missing; run research/windows/rtti_win.py once to regenerate it",
        }
    d = safe_cache.load(pkl)
    seen = {}
    for key, vts in (d.get("classes") or {}).items():
        m = re.match(r"^\.\?AV(.+)@@$", key)
        if not m:
            continue
        name = m.group(1)
        if re.match(r"^C[A-Za-z0-9_]*Action$", name):
            seen.setdefault(name, [hex(v) for v in (vts or [])])
    names = sorted(seen)
    return {
        "ok": True, "source": "pe-rtti", "count": len(names),
        "classes": [{"name": n, "vtables": seen[n]} for n in names],
        "note": "Enumerated from the MSVC TypeDescriptor table. This is a superset of the real "
                "CDiplomaticAction subclasses: the base-class chain was not recovered, so "
                "effect/trigger classes whose name also ends in 'Action' are included.",
    }
