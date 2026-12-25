# SiliconOKW — Native Windows MCP Automation Toolkit for Hearts of Iron IV (1.19.5.0)

<p align="center">
  <a href="README.md">简体中文</a> · <b>English</b>
</p>

> [!IMPORTANT]
> **Project Status & Disclaimer**
> - Most of the code in this repository was written via **vibe coding**.
> - **The historical Germany path has been thoroughly verified.**

> [!NOTE]
> **Upstream origin & credits**
>
> This project is a fork of [smerss/Clausewitz-MCP](https://github.com/smerss/Clausewitz-MCP) (original author: **smerss**).
>
> All of the core work was done upstream: the process-memory read architecture, the `CCommandQueue` legitimate-command channel, the class/struct layout recovery methodology, the 107 MCP tools and every Linux offset table. **The upstream architecture and reverse-engineering methodology are the foundation this project stands on** — thanks to the original author.
>
> This repository preserves the upstream attribution under MIT (see [LICENSE](LICENSE)) and adds the Windows PE port plus feature extensions on top.

<p align="center">
  <b>Native memory observation & legitimate command-queue automation for Windows x64 <code>Hearts of Iron IV 1.19.5.0</code></b><br>
  <sub>Zero-pause Win32 read-only inspection · Native <code>CCommandQueue</code> player commands · Dual-mode MCP (Full 191 play tools + 15 hidden debug / Compact 5 tools)</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/HOI4-1.19.5.0%20(Operation%20Postern)-2b3440?style=for-the-badge">
  <img src="https://img.shields.io/badge/Platform-Windows%20x64%20PE-3d6b4a?style=for-the-badge">
  <img src="https://img.shields.io/badge/MCP-Full%20191%20%7C%20Compact%205-c8a04a?style=for-the-badge">
  <img src="https://img.shields.io/badge/Acceleration-Rust%20PyO3%20%2B%20Rayon-a85520?style=for-the-badge">
  <img src="https://img.shields.io/badge/License-MIT-3d6b4a?style=for-the-badge">
</p>

---

## 1. Overview

**SiliconOKW** is an MCP automation and reverse-engineering toolkit built for the **Windows Steam build of Hearts of Iron IV `1.19.5.0` (`Operation Postern v1.19.5.0.7c6c`)**.

Using **zero-pause Win32 `ReadProcessMemory` inspection** and the game's own **`CCommandQueue` player command channel**, it lets LLMs read live war state and issue legitimate player actions:

- **Not a cheat tool**: Every action constructs a genuine engine `CCommand` subclass and passes through the game's own `CanExecute` validation — no console commands, no raw memory value edits, and no mouse/keyboard UI click injection.
- **Dual-mode stdio MCP server**: Supports both **Full mode (191 granular play tools; 15 debug/self-test tools live in a hidden `debug` group, off by default)** and **Compact 5-tool mode (compact schema < 6k chars, 92 Plan DSL actions & 32 read-only inspect topics)** with zero third-party MCP SDK dependencies.
- **Optional Rust native acceleration**: Includes `native/hoi4_fastmem` (PyO3 + Rayon multi-threaded Win32 memory scanner & batch reader) with seamless fallback to pure Python/numpy when absent.

---

## 2. Highlights & Remaining Edge Items

### Newly Completed Capabilities
- **Read-Only Land & Naval Theatre Topology**: Connected-component front splitting (including allied territory & maritime homeland anchors), cross-frame green/yellow/red combat bubble trends, railway & supply bottleneck diagnostics, air-region coverage & idle wing transfers (`hoi4_inspect(topic="front_topology")`), live sea-zone dominance & fleet activity topology (`CNavalRegionDominance` / `CDominanceValues`, `hoi4_inspect(topic="naval_topology")`), and pre-war window advisories.
- **Equipment Variant Designer & Template Grid**: Native PE `1.19.5.0` variant commands (`CCreate/Update/SetObsolete/RenameEquipmentVariantCommand`) with turret slot validation, tech-adaptive blueprint presets, and `dry_run` preview; column-major division template placement with regimental support slots (`+0xA0/+0xB0`).
- **Three-Tier Front Isolation, Defense Orders & Amphibious/Airborne Ops**: Single-threaded `frontd` separating `line_holder` battleplans from `spearhead` micro, native exercise (`COrderSetTrainingCommand`), fallback lines (`COrderNewFallbackCommand`), area defense (create/edit states/target bitmask), army leader assignment (`CSetArmyLeaderCommand`), air wing deployment (`CDeployAirWingCommand`), plus `naval_invasion`, `arm_paradrop_assault`, and `arm_coastal_assault` state machines.
- **Full Mid/Late-Game Mechanics**:
  - **Naval Management**: Naval HQ, fleet leaders, engagement & repair policies, task force merge/detach;
  - **Intelligence & Cryptology**: Agency creation/upgrades, operative recruit pools & missions (`CSetOperativeMissionCommand`), operations, plus live `CCryptology` reading and 3 decryption commands (`calling/_crypto_win.py`);
  - **Economy, MIO, Doctrines & Special Projects**: Live `CResourceManager` resource shortages (wired into red dots & turn brief), Military Industrial Organization (MIO) policies & manufacturers, full-directory occupation laws, **49 Special Projects & prototype rewards**, and **1.19.5 subdoctrines & mastery** (`CUnlockSubDoctrineCommand`);
  - **Diplomacy & MOD Support**: Incoming diplomatic action queue (accept/decline via `CIncomingDiplomaticActionActingCommand`), **26+ generic/extended diplomatic actions** (factions, blockades, state control, volunteers), and MOD decision/scripted-localization parsing.

### What upstream left unimplemented, now done

All three unchecked items on the upstream Roadmap are complete: the **Windows port** (PE backend plus offset tables re-measured against `hoi4.exe`), **Air and navy micro** (upstream notes the commands were extracted but never fired in anger), and **Peace conference automation** (programmatic demand submission and conference close). The four command areas upstream flags as "parameter layouts extracted but never tested in-game" — division templates, air missions, navy and intelligence — are likewise implemented and live-verified here. On top of that come land/naval theatre topology, the variant designer, amphibious state machines, 1.19.5 subdoctrines/MIO/special projects/cryptology, MOD parsing and the Compact mode, none of which exist upstream. The tool count went from 107 to **206** (191 exposed by default `tools/list`, plus 15 debug/self-test tools in the hidden `debug` group).

### Remaining Edge Items
- **High-level wrapper for sea transport reinforcement** (`CTransportUnitCommand` RVAs are verified in `offsets_win.py`; post-landing reinforcement currently relies on front-line automatic sea transit)
- **Automatic string-key-to-token resolution for `create_operation`** (currently accepts integer `operation_id`)
- **MCP Full/Compact routing for a few newly encapsulated low-level services** (fallback/area-defense orders, cryptology commands, air deployment and a few DLC-specific diplomatic actions already have L1/facade wrappers and unit tests, ready to wire into tool routes as needed)

---

## 3. Architecture

```text
┌──────────────────────────────────────────────────────────────────────┐
│  MCP Client (Claude Code / Claude Desktop / Cursor / Custom Agent)  │
└─────────────────────────────────┬────────────────────────────────────┘
                                  │ JSON-RPC 2.0 over stdio
┌─────────────────────────────────▼────────────────────────────────────┐
│  clausewitz.py / mcp/server.py                                       │
│    • Full mode:    191 play tools (+15 hidden debug, mcp/tools/)     │
│    • Compact mode: 5 tools + mcp_server/compact (92 act / 32 topics) │
└──────────────────┬───────────────────────────────┬───────────────────┘
                   │ Pure read-only inspection     │ Native command queue
┌──────────────────▼────────────────┐ ┌────────────▼───────────────────┐
│  calling/ (Core Call Layer)       │ │  cmdwin(+cmdwin_sub) & winject │
│    • mem.py / fastmem.py (Rust)   │ │    • Dual-page W^X + PE gate   │
│    • game.py + domains/ mixins    │ │    • Native ctor + CanExecute  │
│    • front_topology / doctrine    │ │    • fake_vtable CRT guard     │
│    • designmeta / variant_win     │ │    • post_drained verification │
│    • armyops_win / airops_win     │ │                                │
│    • intel_win / projects_win     │ │                                │
│    • paradrop_sm / divreserve     │ │                                │
│    • macros / micro / frontd      │ │                                │
└──────────────────┬────────────────┘ └────────────┬───────────────────┘
                   │ ReadProcessMemory              │ CCommandQueue::Post
┌──────────────────▼───────────────────────────────▼───────────────────┐
│  hoi4.exe  (Hearts of Iron IV 1.19.5.0 Windows x64 PE)              │
└──────────────────────────────────────────────────────────────────────┘
```

### Code-Enforced Guardrails & Safety Nets
- **Anti-blunder macro guardrails**: Alert/red-dot gates (`autopilot.reddots`, including hard peace-conference blocking, live `RESOURCE_SHORTAGE`, and tiered `HOSTILE_LANDING` homeland/ally breach alerts), `Standing Orders v1` phase autopilot (`autopilot.orders`), automated `housekeep`, `rebalance_production` with live efficiency smooth-transition protection, `upgrade_template_preset`, and `strategic_health` diagnostics.
- **Battle-plan & crash protection**: Native `CompletePlan` / `COrderNewFrontCommand` (`0xD57D90` connected enemy-area matching), single-arrow or whole-army halt (`hoi4_execute_plan(executing=false)`), per-enemy & per-role front isolation, `hoi4_move_divisions(spread=true)` BFS anti-stacking retreat, zero-division order cleanup (preventing `0xB2E62E` crashes), dual-page W^X injection (`_winject_{asm,state,win32}`), and `fake_vtable` (full 70-slot `0x230`) cross-heap CRT free protection.
- **7-Ratchet Architecture Guard**: **0 circular dependency cycles** (down from a 204-node SCC) and **0 layer violations** (strict L0→L4 unidirectional layering); see [tests/test_architecture_guard.py](tests/test_architecture_guard.py).

---

## 4. Quick Start

See [INSTALL.md](INSTALL.md) for detailed setup & troubleshooting (in Chinese).

### 1) Requirements
- Windows 10 / 11 x64
- Python 3.11+
- Steam version of Hearts of Iron IV **`1.19.5.0`** (`hoi4.exe`)
- Run the MCP server under the **same Windows integrity level** as the game (no admin required if neither is elevated)

### 2) Install & Check

```powershell
python -m pip install -r requirements.txt

# Set HOI4_PATH if the game is installed outside standard Steam libraries
$env:HOI4_PATH = "D:\SteamLibrary\steamapps\common\Hearts of Iron IV"

# Environment check
python clausewitz.py doctor

# Pure read-only status summary (after loading a save in-game)
python clausewitz.py status
```

### 3) Attach to an MCP Client

- **Compact 5-tool mode (recommended for campaigns)**:
  ```powershell
  claude mcp add hoi4 -- python "D:\path\to\SiliconOKW\clausewitz.py" serve --compact
  ```
- **Full 191-tool mode** (all `hoi4_debug_*` cheat/debug tools plus 10 self-test/RE tools (`debug` group) are disabled and hidden by default; set `HOI4_MCP_ALLOW_DEBUG=1` for local RE debugging, and `hoi4_debug_eval` additionally requires `HOI4_MCP_ALLOW_EVAL=1`):
  ```powershell
  claude mcp add hoi4 -- python "D:\path\to\SiliconOKW\clausewitz.py" serve
  ```
- More JSON templates are available in [mcp/config/](mcp/config/).

### 4) Optional: Build the Rust Memory Scanner Extension

```powershell
powershell -File native/hoi4_fastmem/build_win.ps1
```

Precompiled `calling/hoi4_fastmem.pyd` is bundled in GitHub Releases; without it, `calling/fastmem.py` automatically falls back to pure Python/numpy.

### 5) Must-Read Before Using

1. **Keep the game window unminimized**: Minimizing HOI4 freezes the simulation clock and makes D3D thread suspend/resume risky; check window status before issuing commands.
2. **Purge empty orders after loading a save**: Run `hoi4_purge_orders` after loading a save and before unpausing to clear leftover 0-division orders (prevents `0xB2E62E` crashes).
3. **Send write commands serially and verify by reading back**: A `-32001` timeout does not necessarily mean the command failed — verify live state with a read-only tool before retrying.
4. **Stop background front micro before reloading or switching saves**: Call `hoi4_clear_front_directive()` first and confirm `frontd` is `idle`.

---

## 5. Repository Layout

| Path | Description |
|---|---|
| `clausewitz.py` | Unified CLI entry point: `serve` (`--compact`), `doctor`, `status`, `brief`, `tools`, `tables`, `shell` |
| `engine_abi/` | L0 declarative ABI: `spec/abi_spec.json` (530+ cross-version symbol rules), `defaults_1.19.5.0.json`, version gate, fail-closed capability gates & `CommandRunner`/`dispatch_command` (in production across new write commands) |
| `game_model/` | L1 domain services & `@operation` registry: production services for MIO, occupation laws, naval HQ/fleets, special projects metadata, army training & 1.19.5 subdoctrines (tool routing remains in `mcp/tools/` & `mcp_server/compact`) |
| `calling/` | L1 core Win32 memory layer & game object model (`game.py` + decomposed `domains/` mixins, standalone `calling/_*.py` wrappers, acyclic `*_sub/` packages & `process/_winject_{asm,state,win32}.py`), command tables |
| `autopilot/` | L2 autopilot: `reddots/` gates, `turnloop/`, `orders/` Standing Orders (self-registers into L1 `autopilot_hooks` with zero reverse imports) |
| `mcp_server/` | L3 runtime bridge (`runtime.py`) & Compact 5-tool mode (`compact/`: 92 actions / 32 inspect topics; standalone orchestrator via `python -m mcp_server.compact.orchestrator`) |
| `mcp/` | L4 zero-dependency stdio MCP server (`server.py` protocol core) + per-domain `tools/` package (206 tools) and client config templates |
| `native/` | `hoi4_fastmem` (Rust Win32 parallel scanner) and `hoi4_recalc` v2 (cross-version PE recalculation: `scan` / `diff --old --new` / `assets`) |
| `research/` | PE `1.19.5.0` disassembly notes (`WINDOWS_1.19.5.md`), offline RE helpers & regression tests (`research/windows/test_*.py`) |
| `docs/` | Strategy prompt reference (`STRATEGY_PROMPT.md`) and fixed-point / dynamic variable notes |
| `tools/` | Standalone release bundle builder (`build_bundle.py`) and table generator (`generate_tables.py`) |

> **Note**: in `engine_abi/` (L0), `ABIContext`/`fieldmap_win`/the version gate/`dispatch_command` and several `game_model/` (L1) domain services are active in production; full migration of legacy commands onto `CommandRunner` and wiring the unified `@operation` router remain incremental follow-ups.
> `research/windows/profile_1.19.5.0.json` is a local build artifact produced by `hoi4_recalc scan` (~1.2 MB, changes on every recalculation) and is no longer tracked in git (listed in `.gitignore`). After a fresh clone, generate it with `hoi4_recalc scan --exe <hoi4.exe> --out research/windows/profile_1.19.5.0.json`; when absent, the code falls back to the static baseline in `engine_abi/spec/defaults_1.19.5.0.json`.

---

## 6. Offline Regression Tests

Run the full offline test suite (590+ unit tests + 25 legacy scripts) and all architecture/contract gates on Windows without launching the game:

```powershell
python tests/run_hermetic.py --with-legacy -q
python research/windows/test_offsets_single_source.py
python tests/abi/test_engine_abi.py          # cross-version ABI & 530+ symbols / capability gates
python tests/test_architecture_guard.py      # 7 ratchets: 0 cycles, 0 layer violations, <=500 LOC/file, <=100 LOC/func, 0 raw RVAs
python tests/test_mcp_schema_contract.py     # Full/Compact tool contract
```

---

## 7. License & Disclaimer

- **Upstream origin**: This project is a fork of [smerss/Clausewitz-MCP](https://github.com/smerss/Clausewitz-MCP); the upstream author is **smerss**. The upstream process-memory read architecture, `CCommandQueue` legitimate-command channel, class/struct layout recovery methodology and 107 tools are the foundation of this project — thanks to the original author.
- Released under the [MIT License](LICENSE), with upstream copyright attribution preserved as MIT requires.
- **Security Note**: All `hoi4_debug_*` tools are disabled by default (`hoi4_debug_eval` requires both `HOI4_MCP_ALLOW_DEBUG=1` and `HOI4_MCP_ALLOW_EVAL=1`). No `*.pkl` files are tracked in the repository; all offline indexes use pure JSON / JSON.GZ (`HOI4_NO_PICKLE=1` supported).
- **Disclaimer**: This project is intended strictly for **single-player AI automation research and educational purposes**. It does not include any Hearts of Iron IV game binaries, DLC unlockers, or copyrighted game assets, and must **never** be used for multiplayer cheating or any violation of the game's Terms of Service. Because it interacts with live process memory, please back up your saves and use at your own risk.
