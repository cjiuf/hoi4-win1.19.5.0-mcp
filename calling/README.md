# calling/

Everything that touches the running game. `mcp/` is a shell over this. If you wanted a
different front end, a bot, a dashboard, an overlay, this is the part you'd import.

```python
import sys; sys.path.insert(0, "calling")
from game import Game
import combat

g = Game()
g.read_only = True                  # pure reads, no thread stops

print(g.player().summary())
for c in combat.combats(g):
    print(c["province"], c["us"]["tags"], "vs", c["them"]["tags"], "->", c["verdict"])
```

## Two access paths with very different costs

Reading goes through `process_vm_readv`. The game never notices, and everything
analytical is built on it.

Calling a function inside the process is how actions happen: build a command object, post
it to `CCommandQueue`. That means ptrace-stopping all 28 threads, hijacking the main
thread's registers, and putting them back. Safe once. Fatal in a loop.

`Game.read_only = True` is the guard. With it set, an injected call raises instead of
running. Every loop in this project runs under it and only lifts it to post a batch of
orders inside a single attach.

## Module map

| | |
|---|---|
| `config.py` | path and platform resolution, the only place that knows about install locations |
| `process/linux.py` | raw read/write and the ptrace call machinery |
| `process/windows.py`, `process/winject.py` | `ReadProcessMemory`/`WriteProcessMemory` and the thread-hijack call path (split into `_winject_asm.py`, `_winject_state.py`, `_winject_win32.py`) |
| `offsets.py`, `offsets_win.py` | the offset tables, one file per build; `offsets.py` picks one for the platform |
| `mem.py`, `call.py` | portable wrappers over the backend: typed reads, string decoding, scanning |
| `api.py` | the `HOI4` handle: countries, dates, modifiers, console, the verified-call guard |
| `game.py`, `domains/` | the macro model as mixins (decomposed into focused helpers `_eb_*`, `_foc_*`, `_ov_*`, `_sv_*`, `_ml_*`) |
| `calling/_*.py` | standalone PE 1.19.5.0 services (`_naval_topology`, `_defense_orders`, `_air_deploy`, `_army_leader`, `_incoming_diplo`, `_diplo_extended`, `_intel_mission`, `_resource_balance`, `_templedit_grid`, `_projects_rewards`) |
| `*_sub/` packages | split implementations behind thin facades (`housekeep`, `events_win`, `diplomacy`, `peacewin`, `front_topology`, `macros`, `variant_win`, `airops_win`, `paradrop_sm`, `combat`, `designmeta`, `mapdata`, `cmdwin`, `armyops_win`, `legality`); shared `session_state.make_facade_hook` keeps monkey-patches on the facade working |
| `autopilot_hooks.py`, `read_scope.py`, `predicates.py`, `decisions_filter.py`, `full_loc.py` | acyclic L1 leaf/DI helpers eliminating reverse L1→L2/L3 imports and circular dependencies |
| `pdx_parser.py` | shared Paradox script parser and game-dir lookup |
| `commands.py` | building and posting player commands, all 358 of them |
| `pecmd.py`, `cmdwin.py` | Windows command layer: recover every `C*Command` constructor from the PE, then build and post through it |
| `objindex.py`, `rtti.py`, `rtti_win.py`, `fieldmap.py` | class discovery: RTTI walk (Itanium and MSVC), plus field names pulled from the game's serializers |
| `mapdata.py` | province graph, terrain, river crossings, state to province map |
| `combat.py` | battles read from the game's own damage output |
| `doctrine.py` | tactical constants and the encirclement search |
| `micro/`, `frontd.py`, `spearhead` | per-division micro (right-click moves, front tick, armor spearheads) |
| `../autopilot/` | red-dot gates, turnloop (sleep until something needs a decision), Standing Orders |
| `armyops.py`, `unitorders.py`, `diplomacy.py`, `legality.py` | orders, movement, diplomacy, player legality rules |
| `savereader.py` | `HOI4bin` save parsing, for comparing countries across a campaign |

## tables/

Plain text, generated from the code and the caches. Don't hand-edit them:

```bash
python3 clausewitz.py tables
```

| file | contents |
|---|---|
| `functions.txt` | verified call addresses. Anything not listed is refused by `api.call()` |
| `offsets.txt` | struct field offsets, grouped by module |
| `commands.txt` | all 358 player commands: constructor, vtable, argument layout |
| `handles.txt` | handle type numbers. Getting one wrong crashes the game |
| `terrain.txt` | terrain, stacking, river, fort, entrenchment and supply constants |
| `tools.txt` | the MCP tool list |

These are generated from the source tree and are **build-specific**: the numbers in them
are for Hearts of Iron IV **1.19.2 / 1.19.4.1.99a5 on Linux** and **1.19.5.0 on Windows**
(generated via `python clausewitz.py tables` -> `tools/generate_tables.py`). After a patch, regenerate them with the scanners in
[`../research/`](../research/).

## Caches

The `*.pkl` files next to the modules are derived data: command tables, the token table,
the province adjacency graph, river crossings. Delete any of them and they rebuild.
`objindex.pkl` is the exception at 53 MB, so it isn't committed and regenerates on first
use.
