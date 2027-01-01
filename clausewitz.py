#!/usr/bin/env python3
"""Clausewitz-MCP. Single entry point.

    python3 clausewitz.py serve        start the MCP server (stdio)
    python3 clausewitz.py doctor       check the installation
    python3 clausewitz.py status       connect to a running game and summarise it
    python3 clausewitz.py tools        list the MCP tools
    python3 clausewitz.py tables       regenerate calling/tables/*.txt
    python3 clausewitz.py shell        a Python shell with the calling layer loaded
    python3 clausewitz.py arena ...    launch multi-country LLM arena / realtime duel + Web/OBS spectator
    python3 clausewitz.py overlay ...  launch transparent in-game HUD overlay (Arena & MCP)

Use `serve` when adding this to an MCP client; example configurations live in
mcp/config/.
"""
import argparse
import os
import platform
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
CALLING = os.path.join(ROOT, "calling")
MCP = os.path.join(ROOT, "mcp")
sys.path.insert(0, CALLING)


def cmd_serve(args):
    # 2026-12-05 (T8 根治): Windows 上 os.execv 会 spawn 子进程并立刻退出父进程，
    # 导致 MCP 客户端 stdio 管道断开、initialize 握手 30s 超时挂死。
    # 在 Windows 下改为进程内直接启动 mcp/server.py，保持同 PID 透传 stdin/stdout。
    server_py = os.path.join(MCP, "server.py")
    argv_srv = [server_py]
    if getattr(args, "compact", False):
        argv_srv.append("--profile=compact")
    if getattr(args, "overlay", False):
        argv_srv.append("--overlay")
    if sys.platform == "win32":
        if MCP not in sys.path:
            sys.path.insert(0, MCP)
        sys.argv = argv_srv
        import server as _mcp_server
        _mcp_server.main()
        return 0
    cmd = [sys.executable] + argv_srv
    os.execv(sys.executable, cmd)


def cmd_brief(args):
    from game import Game
    from mcp_server.compact import runner as TE
    g = Game()
    res = TE.build_turn_brief(g)
    sys.stdout.write(res["markdown"] + "\n")
    sys.stderr.write("[brief] approx_tokens=%d elapsed=%.3fs\n"
                     % (res["approx_tokens"], res["elapsed_s"]))
    return 0


def cmd_doctor(args):
    ok = True
    print("Clausewitz-MCP installation check")
    print("-" * 52)
    print("  python      : %s" % sys.version.split()[0])
    print("  platform    : %s (%s)" % (platform.system(), platform.machine()))
    if sys.version_info < (3, 8):
        print("  ! Python 3.8+ required"); ok = False

    import config
    game = config.find_game_dir()
    print("  game directory : %s" % (game or "NOT FOUND"))
    if not game:
        print("    -> set the HOI4_PATH environment variable"); ok = False
    else:
        exe = config.binary_path(required=False)
        print("  executable     : %s" % (exe or "none"))
        for sub in ("map/definition.csv", "common/terrain/00_terrain.txt",
                    "common/defines/00_defines.lua", "history/states"):
            p = os.path.join(game, sub)
            mark = "ok " if os.path.exists(p) else "--"
            print("    [%s] %s" % (mark, sub))
            if not os.path.exists(p):
                ok = False

    print("  caches         :")
    for base in ("cmdctors", "cmdfields", "tokens", "mapadj"):
        hit = next(
            (os.path.join(CALLING, base + ext) for ext in (".json", ".json.gz", ".pkl")
             if os.path.exists(os.path.join(CALLING, base + ext))),
            None,
        )
        disp = os.path.basename(hit) if hit else (base + ".json")
        print("    [%s] %-16s %s" % ("ok " if hit else "--", disp,
                                     ("%.1f MB" % (os.path.getsize(hit) / 1e6)) if hit else ""))

    try:
        from mem import find_pid
        pid = find_pid(config.EXE_NAME)
        print("  running game   : %s" % (("pid %d" % pid) if pid else "none (start the game)"))
    except Exception as e:
        print("  running game   : could not check (%s)" % e)

    if platform.system() == "Windows":
        import offsets_win
        print("  windows table  : %s  (%s)" % (offsets_win.VERSION, offsets_win.BUILD_ID))
    print("-" * 52)
    print("RESULT: %s" % ("ready" if ok else "problems found"))
    return 0 if ok else 1


def cmd_status(args):
    from game import Game
    import session
    g = Game()
    g.read_only = True
    info = session.info(g)
    c = g.player()
    s = c.summary() if callable(getattr(c, "summary", None)) else None
    if not isinstance(s, dict):
        s = {}
    civ = s.get("civilian_factories", c.civilian_factories)
    mil = s.get("military_factories", c.military_factories)
    dock = s.get("naval_dockyards", c.naval_dockyards)
    pp = s.get("political_power", c.political_power)
    stab = s.get("stability", c.stability_base)
    ws = s.get("war_support", c.war_support_base)
    print("%s  --  %s (%s)" % (info["date"], info["my_country"], info["my_tag"]))
    print("  factories : %d civilian  %d military  %d dockyards" % (civ, mil, dock))
    print("  political power: %d   stability: %.0f%%   war support: %.0f%%"
          % (pp, float(stab) * 100, float(ws) * 100))
    pc = info.get("player_count")
    pc_txt = "%d" % int(pc) if isinstance(pc, int) else "?"
    print("  multiplayer: %s (%s players)" % (info.get("is_multiplayer"), pc_txt))
    print("  at war: %s   active land combats: %s" % (info["at_war"], info["active_land_combats"]))
    return 0


def cmd_tools(args):
    p = os.path.join(CALLING, "tables", "tools.txt")
    if not os.path.exists(p):
        return cmd_tables(args)
    sys.stdout.write(open(p, encoding="utf-8").read())
    return 0


def cmd_tables(args):
    return subprocess.call([sys.executable,
                            os.path.join(ROOT, "tools", "generate_tables.py")])


def cmd_shell(args):
    import code
    banner = ("Clausewitz shell. `g` is a Game bound to the running process.\n"
              "Try: g.player().summary()   |   import combat; combat.combats(g)")
    env = {}
    try:
        from game import Game
        env["g"] = Game()
        env["g"].read_only = True
    except Exception as e:
        banner = "Could not connect to the game (%s). No `g`; modules are loaded." % e
    for m in ("combat", "doctrine", "session", "mapdata"):
        try:
            env[m] = __import__(m)
        except Exception:
            pass
    try:
        import autopilot as _ap
        from autopilot.turnloop import loop as _tl
        env["autopilot"] = _ap
        env["turnloop"] = _tl
    except Exception:
        pass
    code.interact(banner=banner, local=env)
    return 0


def cmd_arena(args, extra_argv=()):
    from arena.cli import run_arena_cli

    return run_arena_cli(list(extra_argv))


def cmd_overlay(args, extra_argv=()):
    from mcp_server.overlay.launcher import run_overlay_cli

    return run_overlay_cli(list(extra_argv))


COMMANDS = {"serve": cmd_serve, "brief": cmd_brief, "doctor": cmd_doctor, "status": cmd_status,
            "tools": cmd_tools, "tables": cmd_tables, "shell": cmd_shell,
            "arena": cmd_arena, "overlay": cmd_overlay}


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "arena":
        try:
            sys.exit(cmd_arena(None, sys.argv[2:]) or 0)
        except KeyboardInterrupt:
            sys.exit(130)
    if len(sys.argv) >= 2 and sys.argv[1] == "overlay":
        try:
            sys.exit(cmd_overlay(None, sys.argv[2:]) or 0)
        except KeyboardInterrupt:
            sys.exit(130)
    ap = argparse.ArgumentParser(prog="clausewitz", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="doctor", choices=sorted(COMMANDS))
    ap.add_argument("--compact", action="store_true",
                    help="仅用于 serve：启用 compact 档位（暴露 5 个高层聚合工具，Schema ~1.5k tokens）")
    ap.add_argument("--overlay", action="store_true",
                    help="仅用于 serve：随单人 MCP 同步拉起游戏内透明置顶悬浮窗")
    args = ap.parse_args()
    try:
        sys.exit(COMMANDS[args.command](args) or 0)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
