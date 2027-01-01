# -*- coding: utf-8 -*-
"""L3 一键启动命令行入口（支持多国 AI 锁步观海 & 人类不暂停实时对抗 + Web/OBS 观战台）。

推荐通过仓库统一入口运行：
  # 1. 零成本 4 大国启发式试跑 + 观战台
  python clausewitz.py arena --mode lockstep --countries GER,SOV,USA,JAP --provider heuristic --turns 4

  # 2. 真实 4 大国异构大模型对战（OpenAI 兼容本地网关）
  $env:ARENA_LOCAL_KEY = "sk-xxx"
  python clausewitz.py arena --mode lockstep ^
    --countries GER:cn:deepseek-v4.1-flash,SOV:cn:kimi-k3.2-flash,USA:cn:glm-5.3-flash,JAP:cn:minimax-m3.1-flash ^
    --base-url http://127.0.0.1:7863/v1 --api-key-env ARENA_LOCAL_KEY --turns 8 --host-speed 5

  # 3. 人类不暂停实时对抗 LLM 敌国（Ctrl+C 优雅卸载清场）
  python clausewitz.py arena --mode realtime --countries SOV:cn:kimi-k3.2-flash --observer GER ^
    --base-url http://127.0.0.1:7863/v1 --api-key-env ARENA_LOCAL_KEY
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence

from arena.match import ArenaMatchConfig, ArenaMatchRunner, CountrySlot
from arena.providers import ModelSpec
from arena.spectator_web import SpectatorWebServer
from autopilot.intent import make_intent
from engine_abi.transport.dll_bridge import BridgeClient, attach_dll
from game_model.fog import FogPolicy

_KNOWN_PROVIDERS = frozenset({"openai_compat", "anthropic", "gemini", "heuristic"})

_DEFAULT_PERSONAS: Dict[str, str] = {
    "GER": "你是德意志第三帝国最高统帅部（OKW）。重视装甲与空军产能，合理分配溢出工厂与科研，并通过秘密外交电报维护战略主动。",
    "SOV": "你是苏联最高统帅部（Stavka）。重视纵深工业、陆空产能与科研追赶，在外交博弈中务实争取外援并稳住多线。",
    "USA": "你是美国参谋长联席会议。发挥民主兵工厂优势，统筹军工、造船与海空科研，并通过租借与威慑外交影响战局。",
    "JAP": "你是大日本帝国大本营。在资源约束下精打细算工业与海军/航空科研，并通过多边外交密电争取战略回旋空间。",
    "ENG": "你是大英帝国帝国总参谋部。优先保障海空生命线、雷达与工业科研，协调盟国联合作战。",
    "ITA": "你是意大利最高统帅部。稳健发展地中海海空力量与基础工业，避免过度透支资源。",
}


def _normalize_chat_url(base_url: str) -> str:
    raw = str(base_url or "").strip().rstrip("/")
    if not raw:
        return ""
    if raw.endswith("/chat/completions") or raw.endswith("/messages") or ":generateContent" in raw:
        return raw
    return f"{raw}/chat/completions"


def _normalize_models_url(base_url: str) -> str:
    raw = str(base_url or "").strip().rstrip("/")
    if raw.endswith("/chat/completions"):
        raw = raw[: -len("/chat/completions")]
    return f"{raw}/models"


def parse_country_specs(
    raw_spec: str,
    *,
    default_provider: str = "openai_compat",
    default_model: str = "heuristic-v1",
    base_url: str = "",
    api_key_env: str = "",
    fog_mode: str = "realistic",
    think_interval_days: int = 7,
    max_tokens: int = 2048,
    temperature: float = 0.4,
    fallback_to_heuristic: bool = False,
) -> List[CountrySlot]:
    """解析 `--countries` 规格字符串。

    支持三种写法（逗号分隔）：
      - `GER`：沿用 `--provider` / `--model`
      - `GER:cn:deepseek-v4.1-flash` 或 `GER:gpt-5.4`：沿用 `--provider`，自定义模型 ID
      - `GER@anthropic:claude-4-sonnet`：同时指定独立 provider 与模型 ID
    """
    slots: List[CountrySlot] = []
    chat_url = _normalize_chat_url(base_url)
    for token in str(raw_spec or "").split(","):
        item = token.strip()
        if not item:
            continue
        provider = default_provider
        model_id = default_model
        if "@" in item:
            tag_part, rest = item.split("@", 1)
            if ":" in rest:
                prov_cand, mod_cand = rest.split(":", 1)
                if prov_cand.strip() in _KNOWN_PROVIDERS:
                    provider = prov_cand.strip()
                    model_id = mod_cand.strip() or default_model
                else:
                    model_id = rest.strip()
            else:
                model_id = rest.strip() or default_model
        elif ":" in item:
            tag_part, model_part = item.split(":", 1)
            model_id = model_part.strip() or default_model
        else:
            tag_part = item

        tag = tag_part.strip().upper()
        if not tag:
            continue
        eff_url = chat_url if provider == "openai_compat" else ""
        short_name = model_id.split(":")[-1]
        slots.append(
            CountrySlot(
                tag=tag,
                fog_policy=FogPolicy(mode=fog_mode),
                think_interval_days=max(1, int(think_interval_days)),
                fallback_to_heuristic=bool(fallback_to_heuristic),
                model=ModelSpec(
                    provider=provider,
                    model=model_id,
                    label=f"{tag}·{short_name}",
                    api_key_env=api_key_env,
                    base_url=eff_url,
                    temperature=float(temperature),
                    max_tokens=int(max_tokens),
                    persona=_DEFAULT_PERSONAS.get(tag, ""),
                ),
            )
        )
    if not slots:
        raise ValueError("`--countries` 至少需要指定 1 个国家（例如 GER,SOV）")
    return slots


def probe_gateway_models(
    base_url: str,
    *,
    api_key_env: str = "OPENAI_API_KEY",
    timeout_s: float = 10.0,
) -> List[str]:
    """查询 OpenAI 兼容网关 `/models` 返回的可用模型 ID 列表。"""
    url = _normalize_models_url(base_url)
    headers: Dict[str, str] = {}
    key = os.environ.get(api_key_env, "").strip() if api_key_env else ""
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=max(1.0, float(timeout_s))) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError) as exc:
        raise RuntimeError(f"查询模型列表失败 ({url}): {exc}") from exc
    return [str(m["id"]) for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="clausewitz arena",
        description="SiliconOKW 多国大模型竞技场 & 人类不暂停实时对抗一键启动器",
    )
    ap.add_argument("--mode", choices=("lockstep", "realtime"), default="lockstep", help="运行模式（默认 lockstep）")
    ap.add_argument("--countries", default="GER,SOV,USA,JAP", help="参战受控国列表（支持 TAG、TAG:model 或 TAG@provider:model）")
    ap.add_argument("--observer", default="", help="额外只读观战/人类玩家国列表（逗号分隔，如 GER）")
    ap.add_argument("--provider", choices=sorted(_KNOWN_PROVIDERS), default="openai_compat", help="默认大模型协议（默认 openai_compat）")
    ap.add_argument("--model", default="heuristic-v1", help="未逐国指定时的默认模型 ID")
    ap.add_argument("--base-url", default="", help="OpenAI 兼容网关基址（如 http://127.0.0.1:7863/v1）")
    ap.add_argument("--api-key-env", default="OPENAI_API_KEY", help="存放 API Key 的环境变量名（绝不传明文 Key 入代码）")
    ap.add_argument("--fog", choices=("strict", "realistic", "open"), default="realistic", help="战争迷雾强度（默认 realistic）")
    ap.add_argument("--step-days", type=int, default=7, help="lockstep 每回合推进游戏日数（默认 7）")
    ap.add_argument("--turns", type=int, default=4, help="lockstep 运行回合数（默认 4）")
    ap.add_argument("--think-interval", type=int, default=7, help="realtime 敌国慢脑思考周期（游戏日，默认 7）")
    ap.add_argument("--duration", type=float, default=0.0, help="realtime 持续秒数（0 表示持续运行直至 Ctrl+C）")
    ap.add_argument("--host-speed", type=int, default=0, help="开局由宿主设定的 UI 游戏速度 1..5（0 表示保持现状）")
    ap.add_argument("--web-port", type=int, default=18420, help="本地 Web/OBS 观战台端口（0 随机，-1 关闭）")
    ap.add_argument("--overlay", action="store_true", help="启动进程外 Win32 透明置顶游戏内悬浮窗 HUD")
    ap.add_argument("--log-jsonl", default="", help="可选：保存全过程遥测 JSONL 文件路径")
    ap.add_argument("--max-tokens", type=int, default=2048, help="大模型最大输出 token 数（默认 2048）")
    ap.add_argument("--fallback-heuristic", action="store_true", help="模型调用失败时自动降级启发式大脑")
    ap.add_argument("--dry-run", action="store_true", help="不写游戏内存，仅验证配置、快照与决策链路")
    ap.add_argument("--list-models", action="store_true", help="仅探测并打印 --base-url 网关可用模型列表后退出")
    return ap


def _default_profile_path() -> str:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "research", "windows", "profile_1.19.5.0.json")


def _load_default_profile() -> Dict[str, Any]:
    path = _default_profile_path()
    if not os.path.isfile(path):
        raise FileNotFoundError(f"未找到 ABI Profile: {path}，请先运行 hoi4_recalc scan 生成")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _open_live_game_and_bridge(dry_run: bool):
    """延迟导入运行期依赖，确保模块 import 期零 Win32 / 零进程探测。"""
    from calling import process as proc_mod
    from calling.game import Game

    pid = proc_mod.find_pid("hoi4.exe")
    if not pid:
        raise RuntimeError("未检测到运行中的 hoi4.exe，请先启动单机游戏并读档")
    game = Game(pid)
    bridge = None
    if not dry_run:
        attach_dll(pid)
        bridge = BridgeClient(pid)
    return pid, game, bridge


def _print_turn_summary(rep: Dict[str, Any]) -> None:
    adv = rep.get("advance") or {}
    print(
        f"[Turn {rep.get('turn')}] {rep.get('date_before')} (+{adv.get('delta_hours', 0)}h in {adv.get('elapsed_s', 0)}s) "
        f"| 并行思考 {rep.get('think_wall_ms', 0)}ms",
        flush=True,
    )
    for tag, tr in (rep.get("think_reports") or {}).items():
        if tr.get("ok"):
            print(f"  [{tag}] ({tr.get('think_ms')}ms) {tr.get('thought_summary')}", flush=True)
            for dm in tr.get("diplomatic_messages") or []:
                print(f"    -> 密电 {dm.get('to')}: {dm.get('content')}", flush=True)
        else:
            print(f"  [{tag}] 思考失败: {tr.get('error')}", flush=True)


def _start_spectator_and_overlay(
    runner: ArenaMatchRunner, args: argparse.Namespace
) -> tuple[Optional[SpectatorWebServer], Any]:
    if int(args.web_port) < 0:
        return None, None
    req_port = int(args.web_port)
    web = SpectatorWebServer(
        runner.telemetry,
        host="127.0.0.1",
        port=req_port,
        action_handler=runner.handle_control_action,
    )
    try:
        url = web.start()
    except OSError as exc:
        if req_port == 0:
            print(f"[ARENA] 观战台启动失败，已降级跳过: {exc}", file=sys.stderr, flush=True)
            return None, None
        print(f"[ARENA] 端口 {req_port} 已被占用 ({exc})，自动回退至随机空闲端口", file=sys.stderr, flush=True)
        web = SpectatorWebServer(
            runner.telemetry,
            host="127.0.0.1",
            port=0,
            action_handler=runner.handle_control_action,
        )
        try:
            url = web.start()
        except OSError as exc2:
            print(f"[ARENA] 观战台回退启动失败，已跳过: {exc2}", file=sys.stderr, flush=True)
            return None, None
    print(f"[ARENA] 观战台已启动: {url} (OBS 叠加层: {web.obs_url})", flush=True)
    overlay_proc = None
    if getattr(args, "overlay", False):
        from mcp_server.overlay.launcher import spawn_overlay_process
        overlay_proc = spawn_overlay_process(mode="arena", arena_url=url)
        print(f"[ARENA] 游戏内悬浮窗已拉起 (pid={overlay_proc.pid})", flush=True)
    return web, overlay_proc


def _cleanup_arena_resources(overlay_proc: Any, web: Optional[SpectatorWebServer], runner: Optional[ArenaMatchRunner], bridge: Any, own_bridge: bool) -> None:
    """独立异常隔离清场：确保悬浮窗/Web 失败绝不阻断 H3 解除静音与 DLL 热卸载。"""
    import subprocess
    if overlay_proc is not None and overlay_proc.poll() is None:
        try:
            overlay_proc.terminate()
            overlay_proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                overlay_proc.kill()
                overlay_proc.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"[ARENA] 强制终止悬浮窗失败: {exc}", file=sys.stderr, flush=True)
        except (OSError, ValueError) as exc:
            print(f"[ARENA] 终止悬浮窗异常: {exc}", file=sys.stderr, flush=True)
    if web is not None:
        try:
            web.stop()
        except (OSError, RuntimeError) as exc:
            print(f"[ARENA] 停止观战台异常: {exc}", file=sys.stderr, flush=True)
    if runner is not None and bridge is not None:
        try:
            runner.cleanup()
        except (OSError, RuntimeError) as exc:
            print(f"[ARENA] 对局清场异常: {exc}", file=sys.stderr, flush=True)
    if own_bridge and bridge is not None:
        try:
            sd = bridge.shutdown()
            print(f"[ARENA] 安全热卸载完成: {sd}", flush=True)
        except (OSError, RuntimeError) as exc:
            print(f"[ARENA] DLL 热卸载异常: {exc}", file=sys.stderr, flush=True)


def _run_arena_loop(runner: ArenaMatchRunner, args: argparse.Namespace) -> None:
    if args.mode == "lockstep":
        runner.run_lockstep_campaign(
            turns=max(1, int(args.turns)),
            step_days=max(1, int(args.step_days)),
            on_turn=_print_turn_summary,
        )
        return
    print("[ARENA] 人类不暂停实时对抗已就绪（按 Ctrl+C 安全退出并归还原版 AI）...", flush=True)
    runner.driver.arm_ai_masks()
    deadline = (time.monotonic() + float(args.duration)) if float(args.duration) > 0 else None
    while deadline is None or time.monotonic() < deadline:
        runner.step_realtime_once()
        time.sleep(0.25)


def run_arena_cli(
    argv: Optional[Sequence[str]] = None,
    *,
    game_factory: Optional[Callable[[], Any]] = None,
    bridge_factory: Optional[Callable[[], Any]] = None,
    profile_loader: Optional[Callable[[], Dict[str, Any]]] = None,
    pause_ctrl: Any = None,
    http_post: Any = None,
) -> int:
    """解析参数并运行多国竞技场或人类实时对抗，结束时自动优雅清场与热卸载 DLL。"""
    args = build_arg_parser().parse_args(argv)
    if args.list_models:
        if not args.base_url:
            raise ValueError("`--list-models` 需要同时指定 `--base-url`")
        models = probe_gateway_models(args.base_url, api_key_env=args.api_key_env)
        print(f"可用模型共 {len(models)} 个：")
        for m in models:
            print(f"  - {m}")
        return 0

    slots = parse_country_specs(
        args.countries,
        default_provider=args.provider,
        default_model=args.model,
        base_url=args.base_url,
        api_key_env=args.api_key_env,
        fog_mode=args.fog,
        think_interval_days=args.think_interval,
        max_tokens=args.max_tokens,
        fallback_to_heuristic=args.fallback_heuristic,
    )
    observers = [t.strip().upper() for t in str(args.observer or "").split(",") if t.strip()]
    profile = (profile_loader or _load_default_profile)()

    own_bridge = False
    if game_factory is not None:
        game = game_factory()
        bridge = bridge_factory() if bridge_factory is not None else None
    else:
        _pid, game, bridge = _open_live_game_and_bridge(dry_run=args.dry_run)
        own_bridge = bridge is not None

    cfg = ArenaMatchConfig(
        match_id=f"arena-{args.mode}",
        mode=args.mode,
        slots=slots,
        observer_tags=observers,
        step_days=max(1, int(args.step_days)),
        dry_run=bool(args.dry_run),
        log_jsonl_path=args.log_jsonl or None,
    )

    web: Optional[SpectatorWebServer] = None
    overlay_proc: Any = None
    runner: Optional[ArenaMatchRunner] = None
    with game:
        try:
            if bridge is not None and hasattr(bridge, "handshake") and own_bridge:
                hs = bridge.handshake(profile, enable_h3=True)
                if not hs.get("ok"):
                    raise RuntimeError(f"DLL 握手失败: {hs}")

            runner = ArenaMatchRunner(
                game,
                bridge,
                profile,
                cfg,
                pause_ctrl=pause_ctrl,
                http_post=http_post,
            )
            if args.host_speed and 1 <= int(args.host_speed) <= 5 and bridge is not None:
                runner.executor.execute_one(make_intent(slots[0].tag, "set_game_speed", {"speed": int(args.host_speed)}))
            runner.sync_world_telemetry(realtime_safe=(args.mode == "realtime"))

            web, overlay_proc = _start_spectator_and_overlay(runner, args)
            _run_arena_loop(runner, args)
        finally:
            _cleanup_arena_resources(overlay_proc, web, runner, bridge, own_bridge)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_arena_cli())
