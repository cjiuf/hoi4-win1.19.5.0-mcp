"""玩家命令层（Windows PE 1.19.5.0 统一走 cmdwin/pecmd 通道）。

本模块保留平台无关字段元数据（`COMMANDS`）与 `CommandLayer` 门面；
所有 Windows PE 实机 vtable / 构造地址均收口在 `engine_abi` 与 `calling/cmdwin_sub`。
"""
from __future__ import annotations
import os

from engine_abi.command import BASE_INIT

__all__ = ["BASE_INIT", "COMMANDS", "CommandLayer"]

# 平台无关命令字段元数据（供 resolver.command_help / send_command 校验字段名与偏移）
COMMANDS = {
    "SetNationalFocus": dict(size=0x30, fields=[(0x24, "<i", "tag"), (0x28, "<Q", "focus_ptr")]),
    "DropCurrentNationalFocus": dict(size=0x28, fields=[(0x24, "<i", "tag")]),
    "BypassNationalFocus": dict(size=0x30, fields=[(0x24, "<i", "tag"), (0x28, "<Q", "focus_ptr")]),
    "SetContinuousFocus": dict(size=0x30, fields=[(0x24, "<i", "tag"), (0x28, "<Q", "focus_ptr")]),
    "DropContinuousFocus": dict(size=0x28, fields=[(0x24, "<i", "tag")]),
    "SetResearch": dict(size=0x38, fields=[
        (0x24, "<i", "tag"), (0x28, "<Q", "tech_ptr"), (0x30, "<i", "slot"), (0x34, "<B", "flag")]),
    "SelectDecision": dict(size=0x30, fields=[(0x24, "<i", "tag"), (0x28, "<Q", "decision_ptr")]),
    "AddIdea": dict(size=0x38, fields=[(0x24, "<i", "tag"), (0x28, "<Q", "idea_ptr"), (0x30, "<B", "flag")]),
    "RemoveIdea": dict(size=0x38, fields=[(0x24, "<i", "tag"), (0x28, "<Q", "idea_ptr"), (0x30, "<B", "flag")]),
    "CReplaceIdea": dict(size=0x38, fields=[(0x24, "<i", "tag"), (0x28, "<Q", "old_ptr"), (0x30, "<Q", "new_ptr")]),
    "AddConstruction": dict(size=0x48, fields=[
        (0x24, "<i", "tag"), (0x28, "<Q", "ref_vptr"), (0x30, "<i", "province"),
        (0x34, "<i", "building_type"), (0x38, "<i", "state"), (0x40, "<i", "level"), (0x44, "<B", "flag")]),
    "RemoveConstruction": dict(size=0x30, fields=[(0x24, "<i", "tag"), (0x2C, "<i", "index")]),
    "SetProductionLineAmount": dict(size=0x30, fields=[(0x24, "<i", "tag"), (0x28, "<i", "line"), (0x2C, "<i", "amount")]),
    "AddProductionLineFactories": dict(size=0x30, fields=[(0x24, "<Q", "line_id"), (0x2C, "<i", "amount")]),
    "RemoveProductionLine": dict(size=0x30, fields=[(0x24, "<i", "tag"), (0x2C, "<i", "line")]),
    "RemoveProductionLineByHandle": dict(size=0x30, fields=[(0x24, "<Q", "line_id")]),
    "SetProductionLine": dict(size=0x38, fields=[(0x24, "<Q", "line_id"), (0x2C, "<Q", "variant_id")]),
    "AddProductionLine": dict(size=0x40, fields=[(0x24, "<i", "tag"), (0x28, "<Q", "arg0"), (0x30, "<Q", "arg1")]),
    "UnlockGrandDoctrine": dict(size=0x38, fields=[(0x28, "<Q", "doctrine_ptr"), (0x30, "<i", "tag")]),
    "CreateDivisionTemplateFrom": dict(size=0x290, fields=[]),
    "CreateConveyor": dict(size=0x30, fields=[(0x24, "<Q", "template_handle"), (0x2C, "<i", "priority")]),
    "CreateConveyorExtended": dict(size=0x40, fields=[
        (0x24, "<Q", "template_handle"), (0x2C, "<i", "priority"),
        (0x30, "<i", "lines"), (0x34, "<i", "state_id"), (0x38, "<i", "flag")]),
    "AddConveyorLine": dict(size=0x30, fields=[(0x24, "<Q", "conveyor_handle"), (0x2C, "<i", "count")]),
    "RemoveConveyorLine": dict(size=0x30, fields=[(0x24, "<Q", "line_handle")]),
    "SetConveyorLocation": dict(size=0x30, fields=[(0x24, "<Q", "conveyor_handle"), (0x2C, "<i", "province_id")]),
    "SetConveyorPriority": dict(size=0x30, fields=[(0x24, "<Q", "conveyor_handle"), (0x2C, "<i", "priority")]),
    "SetConveyorSeries": dict(size=0x30, fields=[(0x24, "<Q", "conveyor_handle"), (0x2C, "<i", "series")]),
    "DeployConveyor": dict(size=0x30, fields=[(0x24, "<Q", "conveyor_handle")]),
    "RemoveConveyor": dict(size=0x30, fields=[(0x24, "<Q", "conveyor_handle")]),
    "SetGameSpeed": dict(size=0x28, fields=[(0x24, "<i", "speed")]),
}


_CALLING_DIR = os.path.dirname(os.path.abspath(__file__))


class CommandLayer:
    def __init__(self, game):
        self.g = game
        self.p = game.p
        self._queue = None

    # ---------------------------------------------------------------- basics
    def new(self, size: int) -> int:
        """从游戏内置 CPdxNewDeleteAllocator 分配命令内存（Windows PE 1.19.5.0）。"""
        import cmdwin
        return cmdwin.alloc(self.g, int(size))

    def post(self, cmd_ptr: int, force: int = 0):
        """将已构造的 CCommand 入队（Windows PE 统一走 cmdwin.enqueue）。"""
        inv = getattr(self.g, "invalidate_read_scope", None)
        if callable(inv):
            inv()
        import cmdwin
        rv = cmdwin.enqueue(self.g, cmd_ptr)
        self.last_error = ""
        return rv

    # ---------------------------------------------- prebuilt command catalogues
    def catalog(self):
        """读取预构建的命令字段表（calling/cmdfields.json）。"""
        if getattr(self, "_auto", None) is None:
            import safe_cache
            cache_p = os.path.join(_CALLING_DIR, "cmdfields.pkl")
            self._auto = safe_cache.load(cache_p) if safe_cache.exists(cache_p) else {}
        return self._auto

    def ctor_catalog(self):
        """读取预构建的命令构造函数表（calling/cmdctors.json）。"""
        if getattr(self, "_ctors", None) is None:
            import safe_cache
            cache_p = os.path.join(_CALLING_DIR, "cmdctors.pkl")
            self._ctors = safe_cache.load(cache_p) if safe_cache.exists(cache_p) else {}
        return self._ctors

    def spec_for(self, name: str):
        """返回静态命令字段描述（优先已校验表，其次预构建 JSON 目录）。"""
        if name in COMMANDS:
            return COMMANDS[name], "verified"
        if len(name) > 8 and name.startswith("C") and name.endswith("Command"):
            short = name[1:-7]
            if short in COMMANDS:
                return COMMANDS[short], "verified(alias)"
        auto = self.catalog()
        key = name if name in auto else ("C" + name + "Command")
        if key not in auto:
            for k in auto:
                if k.lower() == ("c" + name + "command").lower() or k.lower() == name.lower():
                    key = k
                    break
        if key not in auto:
            raise KeyError("unknown command: %s" % name)
        a = auto[key]
        ctors = self.ctor_catalog().get(key)
        fields = []
        if ctors and ctors.get("fields"):
            FMT = {8: "<q", 4: "<i", 2: "<h", 1: "<B"}
            i = 0
            for f in ctors["fields"]:
                off, sz, kind = f["offset"], f["size"], f["kind"]
                if off == 0x24 and kind in ("deref",) and sz == 4:
                    nm = "tag"
                else:
                    nm = "arg%d" % i
                    i += 1
                fields.append((off, FMT.get(sz, "<q"), nm))
        else:
            for off, kind, _n in a["fields"]:
                fmt = {"tag": "<i", "int": "<i", "bool": "<B", "ptr": "<Q", "obj": "<Q"}[kind]
                fields.append((off, fmt, ("tag" if kind == "tag" and off == 0x24
                                          else "f%#x" % off)))
        _sz = a["size"] or 0x80
        if _sz < 0x30:
            _sz = 0x80
        return dict(vt=a["vtable"], size=_sz, type=a["type_id"],
                    fields=fields, auto=True, name=key), "auto"

    def send_raw(self, name: str, fields: dict, force=0):
        """在 Windows PE 白名单门禁下构造并投递任意已验证 CCommand。"""
        import cmdwin
        if not cmdwin.win_safe(name):
            return {"command": name, "ptr": None, "run_result": 0,
                    "blocked": True,
                    "error": "%s is not on the windows verified-command list. "
                             "Its pecmd layout/vtable has never been confirmed "
                             "against the PE build and posting it has killed the "
                             "game before. Add it to cmdwin.WIN_SAFE only after "
                             "the layout is proven." % name}
        named = {k: v for k, v in fields.items()
                 if not (isinstance(k, str) and (k.startswith("0x") or k.isdigit()))}
        offs = {k: v for k, v in fields.items() if k not in named}
        if named or not offs:
            cmd = cmdwin.build_command(self.g, name, named)
        else:
            spec = cmdwin.spec_of(name)
            blob_fields = []
            for k, v in offs.items():
                off = int(str(k), 16) if str(k).startswith("0x") else int(k)
                hit = [f for f in spec["fields"] if f["offset"] == off]
                sz = hit[0]["size"] if hit else 8
                blob_fields.append((off, {8: "<Q", 4: "<i", 2: "<h",
                                          1: "<B"}[sz], int(v)))
            cmd = cmdwin.build_by_vt(self.g, spec["vt"], spec["size"], blob_fields)
        rv = self.post(cmd, force)
        return {"command": name, "ptr": hex(cmd), "run_result": rv & 0xFF,
                "error": getattr(self, "last_error", "")}

    # ------------------------------------------------------- generic builder
    def make(self, name: str, **fields):
        """经由 pecmd/cmdwin 构造 Windows PE 命令对象。"""
        import cmdwin
        return cmdwin.build_command(self.g, name, fields)

    def send(self, name: str, force=0, **fields):
        """构造命令并入队。"""
        ptr = self.make(name, **fields)
        self.post(ptr, force)
        return ptr

    # ---------------------------------------------------------- convenience
    def set_national_focus(self, focus_ptr: int, tag_id: int = None):
        """为本国或指定国家启动国策。"""
        import cmdwin
        tid = self.g.player_tag_id() if tag_id is None else int(tag_id)
        return cmdwin.set_national_focus(self.g, focus_ptr, tid)

