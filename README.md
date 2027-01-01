# IronCouncil — Hearts of Iron IV (1.19.5.0) 多国大模型博弈竞技场与 Windows 原生 MCP 平台

<p align="center">
  <b>简体中文</b> · <a href="README_EN.md">English</a>
</p>

> [!IMPORTANT]
> **项目说明**
> - 本仓库大部分代码靠 **vibe coding** 完成。
> - **德国史实线已经过充分验证**。

> [!NOTE]
> **上游来源与致谢**
>
> 本项目 fork 自 [smerss/Clausewitz-MCP](https://github.com/smerss/Clausewitz-MCP)（原作者 **smerss**）。
>
> 上游完成了全部核心工作：进程内存读取架构、`CCommandQueue` 合规发令通道、类/结构体布局还原方法论、107 个 MCP 工具与 Linux 全部偏移表。**上游的架构设计与逆向方法论是本项目能存在的基础**，特此致谢。
>
> 本仓库在 MIT 下保留上游署名（见 [LICENSE](LICENSE)），并在其之上完成 Windows PE 移植与功能扩展。

<p align="center">
  <b>面向 Windows x64 <code>Hearts of Iron IV 1.19.5.0</code> 的原生内存观测、合规指令 MCP 与多国大模型博弈竞技场平台</b><br>
  <sub>Win32 纯只读实时采集 · 极简 2-Hook Rust DLL 单帧微批 · AI vs AI 锁步观海 &amp; 人类不暂停实时对抗 · Web/OBS 观战台</sub>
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

## 1. 项目简介

**IronCouncil**（前身 `SiliconOKW`）是一套面向 **Windows Steam 版《钢铁雄心 IV》`1.19.5.0`（`Operation Postern v1.19.5.0.7c6c`）** 的多国异构大模型博弈竞技场与原生 MCP 自动化平台。

本项目通过 **Win32 `ReadProcessMemory` 零停表纯只读采集** 与 **游戏原生 `CCommandQueue` 玩家命令队列发令**，让大模型像真实玩家一样读取战局并发出合规指令：

- **非作弊路径**：所有写操作均构造游戏原生 `CCommand` 并通过引擎自身的 `CanExecute(this, NULL)` 校验，不走控制台作弊与键鼠画面点击。
- **双模式 MCP 服务端**：支持 **Full 模式（236 个公开合规工具；总计 251 工具，其中 15 个调试/自检工具归入 `debug` 隐藏分组默认关闭）** 与 **Compact 5 工具极简模式（Schema < 6k 字符，含 147 项 Plan DSL 动作与 32 项按需深查主题）**，零第三方 MCP SDK 依赖。
- **单人 MCP 同样直通 `hoi4_bridge.dll`（L0 `CommandPipeline` 统一传输层）**：
  - 支持 `HOI4_TRANSPORT=auto | dll | winject` 三态热切（默认保留 `winject` 兼容）；
  - 启用 `HOI4_TRANSPORT=auto` 或 `dll` 后，单人 MCP 的 `CommandPipeline` / `dispatch_command` 同样走进程内 H1 主线程帧边界原子微批：**0 次线程挂起、~27 µs 亚毫秒主线程落令、暂停态下当帧生效 0 偷跑时间**，并自动在进程重连/换 PID 时重建连接（单人模式默认 `enable_h3=False`，不干扰原版 AI）。
- **多国大模型博弈底座（v2.1 极简 2-Hook Rust DLL）**：
  - **严格单机双时钟驱动**：同一套底座同时支持 **AI vs AI 锁步观海竞技场（`LockstepDriver`）** 与 **人类不暂停实时对抗 LLM 敌国（`RealtimeAsyncDriver`，绝不替人类停表、硬拦截误静音玩家国）**；
  - **进程内极简 2-Hook（`native/hoi4_bridge/`）**：H1 在 `CSession::Update` 帧边界原子执行微批命令（兼容 `observe` 旁观者模式，实时检测联机 Fail-Closed）；H3 按「国家 × 4 大部长」无锁静音原版 AI（保留和谈自动流转）；
  - **公平战争迷雾 + 0-Token 持久策略**：`IntelVisibilityFilter` 按情报渗透度裁剪他国视野；L2 快脑内置 **溢出军工/船坞 3 层自动分配** 与 **空科研槽 3 层自动续研**；
  - **异构大模型 + 秘密外交 + Web/OBS 观战台 + 游戏内透明置顶悬浮窗**：纯标准库直连 OpenAI 兼容 / Anthropic / Gemini / 本地网关，支持 2–6 大国挂载不同模型并互发秘密外交电报，内置零 CDN 本地 Web 与 `?obs=1` 透明 OBS 叠加层，以及统一支持 Arena & 单人 MCP 的进程外 Win32 透明悬浮窗（`start_overlay.bat` / `clausewitz.py overlay`）。
  - **实机花絮**：[docs/ARENA_STRESS_REPORT.md](docs/ARENA_STRESS_REPORT.md) —— 基于提交 `46e9209` 的一次压测，记录了多模型间外交密电与博弈实录。
- **跨版本 100% 活跃 RVA 自动重算**：Rust 离线工具 `native/hoi4_recalc` 结合 `engine_abi/spec/abi_spec.json`，在 **~325 ms** 内自动求解 **788 项跨版本符号**（100 项静态锚点 + 406 项命令含无参 `factory` + 66 项多态外交动作 + 83 项序列化字段 + 24 项活体 RTTI 探测，实机 `118/118 EXACT`），并由离线门禁锁死 100% 活跃 PE RVA 覆盖率。

---

## 2. 核心能力总览

### 全领域实机验证能力
- **陆 / 海战区空间态势“睁眼”（纯只读）**：多连通域陆战战区切分（含盟友借道与隔海本土锚点）、跨帧红/黄/绿泡胜负趋势、铁路与补给瓶颈诊断、目标空域掩护与闲置联队转场建议、包围切口与空防港口雷达（`hoi4_inspect(topic="front_topology")`）、实时海区制海权与舰队活跃态拓扑（`CNavalRegionDominance` / `CDominanceValues`，`hoi4_inspect(topic="naval_topology")`）及占领州真实抵抗度 / 顺从度 / 抵抗目标读取（`CResistance`）。
- **陆 / 空 / 海装备变体设计器与编制网格**：原生变体命令（`CCreate/Update/SetObsolete/RenameEquipmentVariantCommand`），支持炮塔槽位校验、科技自适应预设与 `dry_run` 预览；师编制编辑器支持列优先编组布局与独立支援营槽位（`+0xA0/+0xB0`）。
- **完整经济、生产、后勤与国际军火市场**：
  - **产线溢出灰格预占位**（`reserve_overflow=True` 写 `+0xE8` 需求厂数，新建军工/船坞自动顺流填槽）；
  - **后勤与设施微操**：建造队列重排/优先、最大维修厂上限、装备补给优先级、战略海域通行权限（允许/避开/禁入）、集团军摩托化补给等级、**补给枢纽/铁路建设与开关设置**、**占领区驻防编制切换**；
  - **国际军火市场与租借法案**：原生 `CEquipmentStorage` 挂售/撤回装备（`market_sell_equipment`）、清空待售库存（`market_clear_stockpile`）、自动审批开关（`market_set_automation`）、引擎原生合同定价采购（`market_purchase_equipment`）、**租借法案（一次性/月供/产能占比 `send_lend_lease`）**与**远征军派遣（`send_expeditionary_force`）**。
- **陆 / 海 / 空三军原生微操与跨海突击**：
  - **陆军与作战计划**：三层职责分离（`frontd` + `set_army_role` / `set_spearhead_task`）、原生演习、撤退防线、区域防卫、将领指派、**支援进攻（`support_attack`）**、**合并集团军（`merge_armies`）**、以及两栖登陆、空降与海狮联合突击状态机；
  - **空军联队微操**：联队部署、转场/任务指派、挂靠/解绑集团军（`detach_air_wings`）、**昼夜出击模式（`set_air_wing_day_night`）**、**激进度档位（`set_air_wing_aggressiveness`）**、**联队拆分（`split_air_wing`）**、**解散联队（`delete_air_wings`）**；
  - **海军管理**：海军总部、舰队将领指派、交战/修理规则、合并与分编特遣舰队、**立即返港修理（`navy_repair_now`）**与**船坞新建舰艇部署目标（`set_naval_deployment_target`）**。
- **情报、密码破译、学说、工程与全量外交**：
  - 情报机构建置/升级、特工招募与任务、秘密行动及 `CCryptology` 实时读取与 3 项破译命令；
  - 军工组织（MIO）政策/工业制造商、全目录占领法、**49 项特别工程与原型奖励**、**1.19.5 子学说与精通度**；
  - 待决外交队列接受/拒绝、**33 项通用/扩展多态外交动作**（含市场准入、生产许可、和谈提案、阵营操作、4 项间谍主管移交、创建阵营、请求外国人力、志愿军与割地控制请求）及 MOD 决议/本地化宏解析。

### 已实现上游未实现的主要功能

上游 Roadmap 的三项未勾选项均已完成：**Windows 移植**（PE 后端 + 跨版本自动重算）、**Air and navy micro**、**Peace conference automation**。工具数由上游的 107 增至 **251**（默认 `tools/list` 暴露 **236**，另 15 个调试/自检工具归入 `debug` 隐藏分组），Compact 模式动作扩展至 **147** 项。

---

## 3. 核心架构（严格 L0 → L4 单向四层）

```text
┌─────────────────────────────────────────────────────────────────────────┐
│  MCP Client / Arena CLI (Claude / Cursor / OpenAI / Anthropic / Gemini) │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │ JSON-RPC 2.0 (stdio) / Arena CLI
┌───────────────────────────────────▼─────────────────────────────────────┐
│  L4 mcp/ & L3 mcp_server/ / arena/                                      │
│    • Full 模式：236 公开合规工具（+15 debug 隐藏）                        │
│    • Compact 模式：5 工具（147 Plan DSL 动作 / 32 按需深查主题）          │
│    • Arena：多国异构模型锁步观海 / 人类实时对抗 / Web & OBS 观战台        │
└──────────────────┬──────────────────────────────────┬───────────────────┘
                   │ 纯只读观测 (L1/L2)                │ L0 统一发令管道
┌──────────────────▼───────────────┐ ┌────────────────▼───────────────────┐
│  L1 game_model/ & calling/       │ │  L0 engine_abi/ (CommandPipeline)  │
│  L2 autopilot/                   │ │    • 788 项声明式跨版本 ABI 解析    │
│    • fastmem (Rust PyO3+Rayon)   │ │    • PE 精确版本门禁 + 能力域熔断   │
│    • 领域服务 + @operation 注册  │ │    • 传输双通道热切：               │
│    • 战争迷雾 / 多国快照         │ │      [DLL] hoi4_bridge H1 单帧微批 │
│    • 红点提醒 / Standing Orders  │ │      [回退] winject W^X 远程注入   │
└──────────────────┬───────────────┘ └────────────────┬───────────────────┘
                   │ ReadProcessMemory                │ CSession::Update / FN_POST
┌──────────────────▼──────────────────────────────────▼───────────────────┐
│  hoi4.exe  (Hearts of Iron IV 1.19.5.0 Windows x64 PE)                  │
└─────────────────────────────────────────────────────────────────────────┘
```

### 精简后的运行护栏与架构底线
本项目已移除早期针对弱 LLM 设计的硬性保姆限制（如 UI 4 速硬封顶、后台失焦前台焦点锁、宣战强开关、国策/科技剧本锁与 `suicidal` 强制拒执），模型可完全自主决策（1–5 速全档位自由调控，预警字段作为信息参考而非硬阻塞），仅保留必要的技术与合规底线：
- **合规发令与联机保护**：所有写操作经原生 `CCommand` + `CanExecute(this, NULL)`；DLL H1 与调用层双重检测联机态并 Fail-Closed。
- **进程与内存防崩**：精确 PE 版本指纹门禁、0 师空订单清理（`hoi4_purge_orders` 防 `0xB2E62E` 崩溃）、`hoi4_bridge.dll` 已入队所有权保护防 UAF/Double-Free（`winject` 回退路径保留 W^X 双页隔离与 `0xC0`/`0x280` `fake_vtable`）。
- **权限隔离与架构棘轮**：15 个 debug/自检/eval 工具默认隐藏（`HOI4_MCP_ALLOW_DEBUG=1` / `HOI4_MCP_ALLOW_EVAL=1`）；全仓严格执行 **0 循环依赖、0 跨层逆向依赖、单文件 ≤ 500 行、单函数 ≤ 100 行、100% 活跃 RVA 自动重算覆盖**。

---

## 4. 快速开始

详细安装与排障请参见 [INSTALL.md](INSTALL.md)。

### 1) 环境要求
- Windows 10 / 11 x64
- Python 3.11+
- Steam 版 Hearts of Iron IV **`1.19.5.0`**（进程名 `hoi4.exe`）
- 与游戏运行在同一 Windows 用户权限级别（同级无需管理员）

### 2) 安装依赖与自检

```powershell
python -m pip install -r requirements.txt

# 游戏未安装在默认 Steam 目录时指定环境变量
$env:HOI4_PATH = "D:\SteamLibrary\steamapps\common\Hearts of Iron IV"

# 环境自检与纯只读状态查看
python clausewitz.py doctor
python clausewitz.py status
```

### 3) 推荐：构建 Rust 原生加速扩展与进程内 DLL 通道

```powershell
# 1. 多核只读内存扫描加速（不编译会自动回落 Python/numpy）
powershell -File native/hoi4_fastmem/build_win.ps1

# 2. 进程内极简 2-Hook DLL（输出至 tools/win/hoi4_bridge.dll）
#    同时为单人 MCP（0 挂起 + 暂停态当帧落令）与多国 AI 博弈提供统一高速底座
powershell -File native/hoi4_bridge/build_win.ps1
```

### 4) 挂载到 MCP 客户端（支持 DLL 零挂起模式）

- **Compact 5 工具极简模式（推荐长局运营；设 `HOI4_TRANSPORT=auto` 优先走 DLL，未编译 DLL 自动回退 `winject`）**：
  ```powershell
  claude mcp add hoi4 -e HOI4_TRANSPORT=auto -- python "D:\path\to\IronCouncil\clausewitz.py" serve --compact
  ```
- **Full 236 公开工具全量模式**（15 个 debug/自检工具默认隐藏；本地逆向调试可设 `HOI4_MCP_ALLOW_DEBUG=1`，`hoi4_debug_eval` 需同时设 `HOI4_MCP_ALLOW_EVAL=1`）：
  ```powershell
  claude mcp add hoi4 -e HOI4_TRANSPORT=auto -- python "D:\path\to\IronCouncil\clausewitz.py" serve
  ```
- `HOI4_TRANSPORT` 取值说明：
  - `auto`（推荐）：优先自动附着 `tools/win/hoi4_bridge.dll`（仅开 H1，0 挂起线程、~27 µs 落令、暂停态 0 偷跑时间），DLL 缺失或不可用时透明回退 `winject`；
  - `dll`：强制走 `hoi4_bridge.dll`（不可用时 Fail-Closed 报错）；
  - `winject`（未设置时的兼容默认值）：使用外部远程注入通道。
- 更多 JSON 配置模板见 [mcp/config/](mcp/config/)。

### 5) 一键启动多国大模型对战 / 人类实时对抗 + Web/OBS 观战台

游戏进入单机存档（AI 观海可切 `observe` 旁观者模式，人类对抗保持自己主控国即可）后，通过统一入口一条命令启动：

```powershell
# 探测本地 OpenAI 兼容网关可用模型
$env:ARENA_LOCAL_KEY = "sk-your-key"
python clausewitz.py arena --list-models --base-url http://127.0.0.1:7863/v1 --api-key-env ARENA_LOCAL_KEY

# 模式 A：4 大国真实异构大模型锁步观海（自动开启 Web 观战台 http://127.0.0.1:18420/ 与 ?obs=1）
python clausewitz.py arena --mode lockstep `
  --countries GER:cn:deepseek-v4.1-flash,SOV:cn:kimi-k3.2-flash,USA:cn:glm-5.3-flash,JAP:cn:minimax-m3.1-flash `
  --base-url http://127.0.0.1:7863/v1 --api-key-env ARENA_LOCAL_KEY `
  --step-days 7 --turns 8 --host-speed 5 --web-port 18420

# 模式 B：人类不暂停实时对抗 LLM 敌国（绝不停表、自动保护玩家国 GER 不被静音，Ctrl+C 优雅卸载）
python clausewitz.py arena --mode realtime `
  --countries SOV:cn:kimi-k3.2-flash --observer GER `
  --base-url http://127.0.0.1:7863/v1 --api-key-env ARENA_LOCAL_KEY --web-port 18420

# 模式 C：零费用启发式 4 国试跑（无需 API Key）
python clausewitz.py arena --mode lockstep --countries GER,SOV,USA,JAP --provider heuristic --turns 4
```

> 支持混合多协议写法：`TAG`（沿用默认模型）、`TAG:model_id`（自定义模型）与 `TAG@provider:model_id`（如 `SOV@anthropic:claude-4-sonnet`）。

### 6) 游戏内透明置顶悬浮窗（统一支持 Arena & 单人 MCP）

直接双击仓库根目录的 `start_overlay.bat`，或在命令行拉起（自动探测 Arena `127.0.0.1:18420` 与单人 MCP `127.0.0.1:18421`）：

```powershell
# 独立启动悬浮窗（--standalone 允许未开游戏时预览）
python clausewitz.py overlay --standalone

# 启动 Arena 或单人 MCP 时自动伴随拉起悬浮窗
python clausewitz.py arena --mode realtime --countries SOV --observer GER --overlay
python clausewitz.py serve --compact --overlay
```

- **默认热键**：`F9` 显示/隐藏悬浮窗，`F10` 切换鼠标穿透锁定（锁定态下点击直接穿透至游戏画面）。
- **交互控制**：支持暂停/继续、1–5 档调速、Arena 人机外交密电直发、单人 MCP 实时红点与工具调用流查看。

### 7) 使用建议

1. **避免最小化游戏窗口**：HOI4 窗口最小化会冻结引擎模拟时钟；非最小化的失焦后台窗口默认已完全放行（尤其在 `HOI4_TRANSPORT=auto|dll` 下 0 挂起线程、可放心后台运行）。
2. **读档后清理空订单**：读档后、解暂停前可执行 `hoi4_purge_orders`，清理历史遗留的 0 师空订单（防 `0xB2E62E` 崩溃）。
3. **切档/重开前停后台微操**：若开启了 `frontd` 后台矛头微操，切档前先调用 `hoi4_clear_front_directive()`。

---

## 5. 目录结构

| 路径 | 说明 |
|---|---|
| `clausewitz.py` | 统一入口：`serve`（`--compact` / `--overlay`）、`arena`（`--overlay` 多国博弈与实时对抗一键启动）、`overlay`（游戏内透明悬浮窗）、`doctor`、`status`、`brief`、`tools`、`tables`、`shell` |
| `engine_abi/` | L0 声明式 ABI：`spec/abi_spec.json`（788 项跨版本符号规则，100% 活跃 PE RVA 自动重算）、`defaults_1.19.5.0.json`、版本门禁、能力域熔断、`CommandPipeline`/`CommandRunner` 与 `transport/`（单帧微批编译、`DllBridgeCommandBackend`、`AdaptiveTransportBackend`） |
| `game_model/` | L1 领域服务与 `@operation` 统一注册表：覆盖 MIO、占领法、海军、特别工程、演习、子学说、后勤、战术、空军联队微操、高级外交、远征军、租借法案与国际军火市场，以及多国只读快照与战争迷雾 |
| `calling/` | L1 历史存量核心内存读写与游戏对象模型（内部严格执行 `C-L0 → C-L1 → C-L2` 单向子层，按主题归入子包） |
| `autopilot/` | L2 自动驾驶：`reddots/` 红点提醒、`turnloop/` 等待循环、`orders/` Standing Orders、`intent.py` 耐过期战略意图黑板、`standing_policies.py` 与 `fast_executor.py` 0-Token 快脑落令器 |
| `arena/` | L3 多国博弈竞技场：`agent.py`（一国一主 + H3 静音）、`clocks.py`（`LockstepDriver` / `RealtimeAsyncDriver`）、`providers.py`、`telemetry.py`、`match.py`、`spectator_web.py` / `spectator_ui.py` 与 `cli.py` |
| `mcp_server/` | L3 运行时桥接（`runtime.py`）、Compact 5 工具回合引擎（`compact/`：147 动作 / 32 深查）与进程外 Win32 透明置顶悬浮窗（`overlay/`） |
| `mcp/` | L4 零依赖 stdio MCP 服务端 `server.py` + `tools/` 按域拆分的 251 工具（236 公开 + 15 隐藏 debug）与客户端配置模板 |
| `native/` | 3 个 Rust 原生 crate：`hoi4_fastmem`（多核扫描）、`hoi4_recalc` v2（跨版本 PE 偏移重算，118/118 实机对账）与 `hoi4_bridge`（极简 2-Hook 进程内单帧微批 & AI 静音 DLL） |
| `research/` | PE `1.19.5.0` 反汇编参考笔记 `WINDOWS_1.19.5.md`、离线反汇编工具链与回归测试 |
| `docs/` | 策略参考提示词 `STRATEGY_PROMPT.md`、定点数/动态变量说明及压测实录 [ARENA_STRESS_REPORT.md](docs/ARENA_STRESS_REPORT.md) |
| `tools/` | 独立分发压缩包构建脚本 `build_bundle.py` 与命令/工具表生成器 `generate_tables.py` |

> `research/windows/profile_1.19.5.0.json` 与 `tools/win/hoi4_recalc.exe` 为本地构建产物（在 `.gitignore` 中）；缺失时自动回退到 `engine_abi/spec/defaults_1.19.5.0.json` 的静态基线。

---

## 6. 一键离线验收门禁

无需启动游戏即可一次性串联运行全仓 9 项门禁（`pyflakes` + 5 项 Python 离线门禁 + 666+ 单元测试 + 25 legacy 脚本 + 全部 3 个 Rust crate 的 `cargo test`）：

```powershell
# 一键全量验收（推荐）
python tests/run_gates.py --all

# 或仅运行全部 Python 门禁
python tests/run_gates.py --with-pyflakes
```

---

## 7. 许可协议与免责声明

- **上游来源**：本项目 fork 自 [smerss/Clausewitz-MCP](https://github.com/smerss/Clausewitz-MCP)，上游原作者为 **smerss**。上游的进程内存读取架构、`CCommandQueue` 合规发令通道、类/结构体布局还原方法论与 107 个工具是本项目的基础，特此致谢。
- 本项目采用 [MIT License](LICENSE) 开源，已按 MIT 要求保留上游版权署名。
- **权限说明**：MCP 服务端默认隐藏全部 15 个 debug/自检工具（`hoi4_debug_eval` 需显式双重环境变量解锁）；仓库不含任何 `.pkl` 文件，离线索引均采用纯 JSON / JSON.GZ。
- **免责声明**：本项目仅用于**单机模式下的 AI 自动化研究与技术交流**，不包含《钢铁雄心 IV》游戏本体、DLC 解锁工具或任何受版权保护的游戏原始资源；严禁用于多人联机作弊或任何违反游戏服务条款的用途。使用本项目涉及进程内存读写，请提前备份存档并自行承担相应风险。
