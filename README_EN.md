# IronCouncil — Multi-LLM Grand Strategy Arena & Native Windows MCP Platform for Hearts of Iron IV (1.19.5.0)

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
> This repository preserves the upstream attribution under MIT (see [LICENSE](LICENSE)) and adds the Windows PE port, multi-LLM arena, in-process DLL transport, and full-mechanics extensions on top.

<p align="center">
  <b>Native memory observation, legitimate command-queue MCP &amp; multi-LLM grand strategy arena for Windows x64 <code>Hearts of Iron IV 1.19.5.0</code></b><br>
  <sub>Zero-pause Win32 read-only inspection · 2-Hook Rust DLL atomic micro-batches · AI vs AI Lockstep &amp; Human Realtime Arena · Web/OBS Spectator</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/HOI4-1.19.5.0%20(Operation%20Postern)-2b3440?style=for-the-badge">
  <img src="https://img.shields.io/badge/Platform-Windows%20x64%20PE-3d6b4a?style=for-the-badge">
  <img src="https://img.shields.io/badge/MCP-Full%20236%20%7C%20Compact%205-c8a04a?style=for-the-badge">
  <img src="https://img.shields.io/badge/ABI-788%20Auto--Recalc%20(100%25%20RVA)-4b6cb7?style=for-the-badge">
  <img src="https://img.shields.io/badge/Acceleration-Rust%20PyO3%20%2B%20Rayon%20%2B%20DLL-a85520?style=for-the-badge">
  <img src="https://img.shields.io/badge/License-MIT-3d6b4a?style=for-the-badge">
</p>

---

## 1. Overview

**IronCouncil** (formerly `SiliconOKW`) is a native Windows MCP automation and multi-LLM arena platform built for the **Windows Steam build of Hearts of Iron IV `1.19.5.0` (`Operation Postern v1.19.5.0.7c6c`)**.

Using **zero-pause Win32 `ReadProcessMemory` inspection** and the game's native **`CCommandQueue` player command channel**, it lets LLMs observe live war state and issue legitimate player commands:

- **Legitimate command path**: Every write operation builds a genuine engine `CCommand` and passes `CanExecute(this, NULL)` validation — no console cheats and no simulated UI clicks.
- **Dual-mode stdio MCP server**: Supports **Full mode (236 public play tools; 251 total with 15 debug/self-test tools hidden by default)** and **Compact 5-tool mode (compact schema < 6k chars, 147 Plan DSL actions & 32 read-only inspect topics)** with zero third-party MCP SDK dependencies.
- **In-process Rust DLL transport for single-player MCP (`HOI4_TRANSPORT=auto | dll | winject`)**:
  - L0 `CommandPipeline` and `dispatch_command` route directly to `tools/win/hoi4_bridge.dll` via Named Pipe atomic micro-batches: **0 suspended threads, ~27 µs main-thread execution, instant execution while paused (zero clock drift)**, with automatic reconnection on PID change and seamless fallback to `winject` in `auto` mode.
- **Multi-LLM Arena (v2.1 2-Hook Rust DLL)**:
  - **Shared single-player engine**: Supports both **AI vs AI Lockstep Arena (`LockstepDriver`)** and **Human Realtime vs LLM (`RealtimeAsyncDriver`)** with per-country × 4-minister lock-free AI muting (H3), fair fog-of-war filtering (`IntelVisibilityFilter`), secret diplomatic cables, heterogeneous providers (OpenAI-compatible / Anthropic / Gemini), and a local zero-CDN Web/OBS spectator (`?obs=1`).
- **100% Active PE RVA Auto-Recalculation**: `native/hoi4_recalc` + `engine_abi/spec/abi_spec.json` statically resolves **788 cross-version symbols** in ~325 ms (100 anchors, 406 commands including zero-arg `factory`, 66 polymorphic actions, 83 serializer fieldmaps, plus 24 live RTTI pointer rules; `118/118 EXACT` against `hoi4.exe`), enforced by offline regression gates.

---

## 2. Capabilities Overview

- **Read-Only Land/Naval Theatre Topology & Occupation State**: Connected-component front splitting, combat bubble trends, railway/supply diagnostics, sea-zone dominance (`CNavalRegionDominance`), and real occupied-state **resistance / compliance / resistance_target** (`CResistance`).
- **Equipment Variant Designer & Division Template Grid**: Native variant commands (`CCreate/Update/SetObsolete/RenameEquipmentVariantCommand`), tech-adaptive presets, and column-major template editing.
- **Full Economy, Logistics & International Arms Market**:
  - **Production overflow grey-slot reservation** (`reserve_overflow=True` at `+0xE8`);
  - Construction reorder/priority, max repair factories, equipment priority, naval region access, army motorization, **supply hub/railway toggles**, and **state garrison template switching**;
  - **International Market, Lend-Lease & Expeditionary Forces**: Native `CEquipmentStorage` sell/withdraw (`market_sell_equipment`), clear stockpile (`market_clear_stockpile`), automation (`market_set_automation`), engine-priced purchase contracts (`market_purchase_equipment`), **Lend-Lease (`send_lend_lease`)**, and **Expeditionary Forces (`send_expeditionary_force`)**.
- **Land / Air / Naval Micro & Amphibious/Airborne Ops**: Three-tier front isolation (`frontd`), exercise, fallback lines, area defense, leader assignment, **support attack (`support_attack`)**, **merge armies (`merge_armies`)**, **air wing micro** (deploy/transfer/attach/detach/`day_night`/`aggressiveness`/`split`/`delete`), and **naval micro** (HQ, repair/engagement rules, `navy_repair_now`, `set_naval_deployment_target`).
- **Intelligence, Cryptology, Doctrines, Special Projects & Diplomacy**: Agency & operatives, `CCryptology` read/commands, MIOs, **49 Special Projects**, **1.19.5 subdoctrines**, incoming diplomatic queue, **33 polymorphic/advanced diplomatic actions** (including market/license access, peace proposals, spymaster transfers, create faction, foreign manpower), and MOD parsing.

---

## 3. Architecture & Streamlined Safety Model

IronCouncil enforces a strict unidirectional **L0 → L4** four-layer architecture (`engine_abi/` → `game_model/` & legacy `calling/` → `autopilot/` → `mcp_server/` & `arena/` → `mcp/`), guarded by automated ratchets (**0 circular imports, 0 cross-layer violations, ≤ 500 LOC/file, ≤ 100 LOC/func, 100% active RVA auto-recalc coverage**).

Legacy weak-LLM nanny guardrails (such as the UI speed-4 cap, unfocused-window focus locks, hard war-declaration locks, scripted focus/tech locks, and mandatory `suicidal_allocation` refusal) have been removed so capable LLMs retain full strategic autonomy (including 1–5 speed control and background-window execution). Only essential technical and compliance boundaries remain:
- Genuine engine `CCommand` + `CanExecute(this, NULL)` validation;
- Single-player enforcement (real-time multiplayer detection & Fail-Closed in both DLL H1 and call layer);
- Exact PE fingerprint version gate & zero-division order cleanup (`hoi4_purge_orders`);
- 15 debug/RE tools hidden by default (`HOI4_MCP_ALLOW_DEBUG=1`; `hoi4_debug_eval` also requires `HOI4_MCP_ALLOW_EVAL=1`).

---

## 4. Quick Start

```powershell
python -m pip install -r requirements.txt
$env:HOI4_PATH = "D:\SteamLibrary\steamapps\common\Hearts of Iron IV"
python clausewitz.py doctor

# Optional (recommended): build Rust fastmem scanner & in-process 2-Hook DLL
powershell -File native/hoi4_fastmem/build_win.ps1
powershell -File native/hoi4_bridge/build_win.ps1

# Attach to Claude Code (Compact 5-tool mode with automatic DLL acceleration)
claude mcp add hoi4 -e HOI4_TRANSPORT=auto -- python "D:\path\to\IronCouncil\clausewitz.py" serve --compact

# Or Full 236-tool mode
claude mcp add hoi4 -e HOI4_TRANSPORT=auto -- python "D:\path\to\IronCouncil\clausewitz.py" serve

# Optional: launch the transparent always-on-top in-game HUD overlay (or double-click start_overlay.bat)
# Supports both Arena (127.0.0.1:18420) and single-player MCP (127.0.0.1:18421); Hotkeys: F9 hide/show, F10 click-through
python clausewitz.py overlay --standalone
python clausewitz.py serve --compact --overlay
```

`HOI4_TRANSPORT` modes:
- `auto` (recommended): attaches `tools/win/hoi4_bridge.dll` (H1 only, 0 suspended threads, instant paused execution), falling back to `winject` if unavailable;
- `dll`: requires `hoi4_bridge.dll` (Fail-Closed on error);
- `winject` (default when unset): legacy remote-injection transport.

### Multi-LLM Arena Quick Launch

```powershell
$env:ARENA_LOCAL_KEY = "sk-your-key"
python clausewitz.py arena --mode lockstep `
  --countries GER:cn:deepseek-v4.1-flash,SOV:cn:kimi-k3.2-flash,USA:cn:glm-5.3-flash,JAP:cn:minimax-m3.1-flash `
  --base-url http://127.0.0.1:7863/v1 --api-key-env ARENA_LOCAL_KEY `
  --step-days 7 --turns 8 --host-speed 5 --web-port 18420
```

---

## 5. Offline Verification Gates

Run all 9 offline gates (`pyflakes`, 5 Python ABI/architecture/contract/hermetic gates covering 666+ unit tests + 25 legacy scripts, and `cargo test` across all 3 Rust crates) without launching the game:

```powershell
python tests/run_gates.py --all
```

---

## 6. License & Disclaimer

- **Upstream origin**: Forked from [smerss/Clausewitz-MCP](https://github.com/smerss/Clausewitz-MCP) by **smerss**; released under the [MIT License](LICENSE).
- **Disclaimer**: Strictly for **single-player AI automation research and educational purposes**. Contains no game binaries, DLC unlockers, or copyrighted assets, and must never be used for multiplayer cheating. Back up saves before use.
