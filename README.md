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
  <img src="https://img.shields.io/badge/MCP-Full%20191%20%7C%20Compact%205-c8a04a?style=for-the-badge">
  <img src="https://img.shields.io/badge/Acceleration-Rust%20PyO3%20%2B%20Rayon-a85520?style=for-the-badge">
  <img src="https://img.shields.io/badge/License-MIT-3d6b4a?style=for-the-badge">
</p>

---

## 1. 项目简介

**IronCouncil**（前身 `SiliconOKW`）是一套面向 **Windows Steam 版《钢铁雄心 IV》`1.19.5.0`（`Operation Postern v1.19.5.0.7c6c`）** 的多国异构大模型博弈竞技场与原生 MCP 自动化平台。

本项目通过 **Win32 `ReadProcessMemory` 零停表纯只读采集** 与 **游戏原生 `CCommandQueue` 玩家命令队列发令**，让大模型像真实玩家一样读取战局并发出合规指令：

- **非作弊路径**：所有操作均构造游戏原生 `CCommand` 并通过引擎自身的 `CanExecute` 校验，禁用控制台与键鼠画面点击注入。
- **双模式 MCP 服务端**：支持 **Full 模式（191 个细粒度合规工具；另有 15 个调试/自检工具归入 `debug` 隐藏分组，默认关闭）** 与 **Compact 5 工具极简模式（Schema < 6k 字符，含 92 项 Plan DSL 动作与 32 项按需深查主题）**，零第三方 MCP SDK 依赖。
- **可选 Rust 原生加速**：内置 `native/hoi4_fastmem`（PyO3 + Rayon 多核 Win32 内存扫描与批量读取），缺失时自动无缝回落纯 Python/numpy 路径。
- **多国大模型博弈底座（v2.1 极简 2-Hook Rust DLL）**：
  - **严格单机双时钟驱动**：同一套底座同时支持 **AI vs AI 锁步观海竞技场（`LockstepDriver`）** 与 **人类不暂停实时对抗 LLM 敌国（`RealtimeAsyncDriver`，绝不替人类停表、硬拦截误静音玩家国）**；
  - **进程内极简 2-Hook（`native/hoi4_bridge/`）**：H1 在 `CSession::Update` 帧边界以 `< 50 µs` 单帧原子执行微批命令（0 挂起线程、0 Shellcode，兼容 `observe` 旁观者模式）；H3 按「国家 × 4 大部长」无锁静音原版 AI（保留和谈自动流转）；
  - **公平战争迷雾 + 0-Token 持久策略**：`IntelVisibilityFilter` 按情报渗透度裁剪他国视野并量化兵力/工厂区间；L2 快脑内置 **溢出军工/船坞 3 层自动分配** 与 **空科研槽 3 层自动续研**；
  - **异构大模型 + 秘密外交 + Web/OBS 观战台**：纯标准库直连 OpenAI 兼容 / Anthropic / Gemini / 本地网关，支持 2–6 大国挂载不同模型并互发秘密外交电报，内置零 CDN 本地 Web 与 `?obs=1` 透明 OBS 叠加层。
  - **实机花絮**：[docs/ARENA_STRESS_REPORT.md](docs/ARENA_STRESS_REPORT.md) —— 基于提交 `46e9209` 的一次压测，觉得模型之间的对话（以及 SOV 偷发 `set_game_speed` 拖慢全场）很有意思就挂进来了。

---

## 2. 近期核心能力与待细化项

### 已覆盖的进阶能力
- **陆 / 海战区空间态势“睁眼”（纯只读）**：多连通域陆战战区切分（含盟友借道与隔海本土锚点）、跨帧红/黄/绿泡胜负趋势、铁路与补给瓶颈诊断、目标空域掩护与闲置联队转场建议、包围切口与空防港口雷达（`hoi4_inspect(topic="front_topology")`）、实时海区制海权与舰队活跃态拓扑（`CNavalRegionDominance` / `CDominanceValues`，`hoi4_inspect(topic="naval_topology")`）及战前窗口提醒。
- **陆 / 空 / 海装备变体设计器与编制网格**：基于 PE `1.19.5.0` 原生变体命令（`CCreate/Update/SetObsolete/RenameEquipmentVariantCommand`），支持炮塔槽位校验、科技自适应预设与 `dry_run` 预览；师编制编辑器支持列优先编组布局与独立支援营槽位（`+0xA0/+0xB0`）。
- **三层作战职责分离、防线防卫与跨海突击**：单线程 `frontd` 统筹填线战斗计划与装甲矛头割包（`set_army_role` / `set_spearhead_task`），原生演习（`COrderSetTrainingCommand`）、撤退防线（`COrderNewFallbackCommand`）、区域防卫（新建/增删州/目标开关位掩码）、将领指派（`CSetArmyLeaderCommand`）、空军联队部署（`CDeployAirWingCommand`），以及两栖登陆、空降与海狮联合突击状态机（`arm_paradrop_assault` / `arm_coastal_assault`）。
- **完整中后期机制**：
  - **海军与海战管理**：海军总部、舰队将领指派、交战/修理规则、合并与分编特遣舰队；
  - **情报与密码破译**：情报机构建置/升级、特工招募池与特工任务（`CSetOperativeMissionCommand`）、行动及密码破译读取与 3 项破译命令（`CCryptology`）；
  - **经济 / 军工组织 / 学说 / 工程**：`CResourceManager` 实时资源缺额（接入红点与简报）、军工组织（MIO）政策/工业制造商、全目录占领法、**49 项特别工程与原型奖励**、**1.19.5 子学说与精通度**（`CUnlockSubDoctrineCommand`）；
  - **外交系统**：待决外交队列读取与接受/拒绝（`CIncomingDiplomaticActionActingCommand`）、**26+ 项通用/扩展外交动作**（含阵营/封锁/割地请求/志愿军）及 MOD 决议与脚本本地化宏解析。

### 已实现上游未实现的主要功能

上游 Roadmap 的三项未勾选项均已完成：**Windows 移植**（PE 后端 + 偏移表重新实测）、**Air and navy micro**（上游注明命令已提取但从未实机发射）、**Peace conference automation**（和会诉求程序化提交与收尾）。上游标注为“已提取参数布局但未在游戏内测试”的四块命令区——师编制、空军任务、海军、情报——本仓库同样完成了实机验证与封装。此外新增了上游完全没有的陆海战区拓扑、变体设计器、跨海状态机、1.19.5 子学说/MIO/特别工程/密码破译、MOD 解析与 Compact 极简模式。工具数由上游的 107 增至 **206**（默认 `tools/list` 暴露 191，另 15 个调试/自检工具归入 `debug` 隐藏分组）。

### 仍待细化的边缘项
- **跨海海运增援高层封装**（`CTransportUnitCommand` 偏移已定位，待补高层调用封装；当前夺港后可由前线订单自动海运）
- **秘密行动名称到整型 token 的自动映射**（`create_operation` 当前需传入整型 `operation_id`）
- **部分新底层封装的 Full/Compact 工具面接线**（如防线/区域防卫、密码破译、空军部署与部分 DLC 专属外交交互已具备底层/门面封装与单测，可按需暴露至工具路由）

---

## 3. 核心架构

```text
┌──────────────────────────────────────────────────────────────────────┐
│  MCP Client (Claude Code / Claude Desktop / Cursor / Custom Agent)  │
└─────────────────────────────────┬────────────────────────────────────┘
                                  │ JSON-RPC 2.0 over stdio
┌─────────────────────────────────▼────────────────────────────────────┐
│  clausewitz.py / mcp/server.py                                       │
│    • Full 模式：191 合规工具（+15 debug 隐藏，mcp/tools/ 按域拆分）   │
│    • Compact 模式：5 工具 + mcp_server/compact（92 动作 / 32 深查）  │
└──────────────────┬───────────────────────────────┬───────────────────┘
                   │ 纯只读观测                     │ 原生命令队列发令
┌──────────────────▼────────────────┐ ┌────────────▼───────────────────┐
│  calling/ (核心调用层)             │ │  cmdwin(+cmdwin_sub) & winject │
│    • mem.py / fastmem.py (Rust)   │ │    • W^X 双页隔离 + 精确版本闸  │
│    • game.py + domains/ Mixin     │ │    • 原生 ctor + CanExecute    │
│    • front_topology / doctrine    │ │    • fake_vtable 防跨堆释放     │
│    • designmeta / variant_win     │ │    • post_drained 回读核验      │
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

### 已实现的兜底与工程护栏
- **代码级运营兜底**：内置红点门禁（`autopilot.reddots`，含和会强阻塞、实时资源缺额 `RESOURCE_SHORTAGE` 与本土/盟友登陆失守 `HOSTILE_LANDING` 分级告警）、`Standing Orders v1` 自动驾驶阶段机（`autopilot.orders`）、`housekeep` 常规管家、`rebalance_production` 产能配平与实时效率平滑换线、`upgrade_template_preset` 换编挪厂联动与 `strategic_health` 战略体检，防止模型空转或摆烂。
- **战斗计划与安全防崩**：支持原生 `CompletePlan` / `COrderNewFrontCommand`（`0xD57D90` 敌对连通区匹配）、单条/整军转守（`hoi4_execute_plan(executing=false)`）、按敌国与集团军角色隔离前线、`hoi4_move_divisions(spread=true)` 自动分散撤军、0 师空订单清理（防 `0xB2E62E` 崩溃）、`winject` 双页 W^X 隔离（拆分为 `_winject_{asm,state,win32}`）与跨堆释放防护（`fake_vtable` 0x230 完整 70 槽）。
- **7 重架构棘轮守卫**：全仓已达成 **0 循环依赖环（原 204 节点 SCC 清零）** 与 **0 跨层逆向依赖（严格 L0→L4 单向分层）**，见 [tests/test_architecture_guard.py](tests/test_architecture_guard.py)。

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

# 环境自检
python clausewitz.py doctor

# 游戏读档后纯只读查看当前战局
python clausewitz.py status
```

### 3) 挂载到 MCP 客户端

- **Compact 5 工具极简模式（推荐用于长局运营）**：
  ```powershell
  claude mcp add hoi4 -- python "D:\path\to\SiliconOKW\clausewitz.py" serve --compact
  ```
- **Full 191 工具全量模式**（全部 `hoi4_debug_*` 调试/作弊工具及 10 个自检/逆向工具（`debug` 分组）默认禁用且隐藏；仅限本地逆向调试时可设 `HOI4_MCP_ALLOW_DEBUG=1`，而 `hoi4_debug_eval` 需同时显式设置 `HOI4_MCP_ALLOW_EVAL=1`）：
  ```powershell
  claude mcp add hoi4 -- python "D:\path\to\SiliconOKW\clausewitz.py" serve
  ```
- 更多 JSON 配置模板见 [mcp/config/](mcp/config/)。

### 4) 可选：构建 Rust 原生加速扩展与多国博弈 DLL 底座

```powershell
# 1. 多核只读内存扫描加速（不编译会自动回落 Python/numpy）
powershell -File native/hoi4_fastmem/build_win.ps1

# 2. 多国 AI 对战 / 人类实时对抗所需的极简 2-Hook DLL（输出至 tools/win/hoi4_bridge.dll）
powershell -File native/hoi4_bridge/build_win.ps1
```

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

### 6) 使用前一定要看

1. **保持游戏窗口未最小化**：HOI4 最小化后模拟时钟会冻结，且 D3D 线程挂起恢复存在风险；发令前可先读取窗口状态。
2. **读档后先清理空订单**：读档后、解暂停前执行 `hoi4_purge_orders`，消除历史遗留的 0 师订单（防 `0xB2E62E` 崩溃）。
3. **写命令串行发送并回读核验**：遇 `-32001` 超时不代表失败，先用纯只读工具核验状态再决定是否重试。
4. **切档/重开前先停后台微操**：先调用 `hoi4_clear_front_directive()`，确认 `frontd` 处于 `idle` 状态。

---

## 5. 目录结构

| 路径 | 说明 |
|---|---|
| `clausewitz.py` | 统一入口：`serve`（`--compact`）、`arena`（多国博弈与实时对抗一键启动）、`doctor`、`status`、`brief`、`tools`、`tables`、`shell` |
| `engine_abi/` | L0 声明式 ABI：`spec/abi_spec.json`（530+ 跨版本符号规则）、`defaults_1.19.5.0.json`、版本门禁、能力域熔断、`CommandRunner` 与 `transport/`（单帧微批编译与 `hoi4_bridge.dll` Named Pipe 客户端） |
| `game_model/` | L1 领域服务、多国只读快照（`country_snapshot.py` 含运行态一致性重试）与战争迷雾过滤器（`fog.py`），以及 MIO、占领法、海军、特别工程、演习、子学说等生产服务 |
| `calling/` | L1 核心内存读写与游戏对象模型（`game.py` + 拆解后的 `domains/` Mixin、独立命令封装 `calling/_*.py`、无环子包 `*_sub/` 与 `process/_winject_{asm,state,win32}.py`）、命令表 |
| `autopilot/` | L2 自动驾驶：`reddots/` 红点门禁、`turnloop/` 等待循环、`orders/` Standing Orders、`intent.py` 耐过期战略意图黑板、`standing_policies.py`（溢出产能 & 自动科研 3 层策略）与 `fast_executor.py` 0-Token 快脑落令器 |
| `arena/` | L3 多国博弈竞技场：`agent.py`（一国一主 + H3 静音）、`clocks.py`（`LockstepDriver` / `RealtimeAsyncDriver`）、`providers.py`（异构大模型适配）、`telemetry.py`（国力曲线 & 秘密外交电报箱）、`match.py`、`spectator_web.py` / `spectator_ui.py`（Web/OBS 观战台）与 `cli.py` 一键启动器 |
| `mcp_server/` | L3 运行时桥接（`runtime.py`）与 Compact 5 工具回合引擎（`compact/`：92 动作 / 32 深查；无工具编排器经 `python -m mcp_server.compact.orchestrator` 运行） |
| `mcp/` | L4 零依赖 stdio MCP 服务端 `server.py`（协议内核）+ `tools/` 按域拆分的 206 工具实现与客户端配置模板 |
| `native/` | `hoi4_fastmem`（Rust Win32 扫描扩展）、`hoi4_recalc` v2（跨版本 PE 偏移重算）与 `hoi4_bridge`（极简 2-Hook 进程内单帧微批 & AI 静音 Rust DLL） |
| `research/` | PE `1.19.5.0` 反汇编参考笔记 `WINDOWS_1.19.5.md`、离线反汇编工具链与回归测试 `research/windows/test_*.py` |
| `docs/` | 策略参考提示词 `STRATEGY_PROMPT.md`、定点数/动态变量说明，以及多国大模型实机压测与对话实录 [ARENA_STRESS_REPORT.md](docs/ARENA_STRESS_REPORT.md) |
| `tools/` | 独立分发压缩包构建脚本 `build_bundle.py` 与命令/工具表生成器 `generate_tables.py` |

> **说明**：`engine_abi/`（L0）的 `ABIContext`/`fieldmap_win`/版本门禁/`dispatch_command` 与 `game_model/`（L1）的多项新领域服务已在生产路径使用；存量老命令的 `CommandRunner` 全量迁移与 `@operation` 统一工具路由器仍在渐进推进中。
> `research/windows/profile_1.19.5.0.json` 是 `hoi4_recalc scan` 生成的本地构建产物（约 1.2 MB，随重算变动），已加入 `.gitignore` 不再入库；首次 clone 后自行运行 `hoi4_recalc scan --exe <hoi4.exe> --out research/windows/profile_1.19.5.0.json` 生成，缺失时自动回退到 `engine_abi/spec/defaults_1.19.5.0.json` 的静态基线。

---

## 6. 离线回归测试

在 Windows 环境下无需启动游戏即可运行全量离线回归（590+ 单元测试 + 25 个 legacy 回归脚本）与全部架构/契约门禁：

```powershell
python tests/run_hermetic.py --with-legacy -q
python research/windows/test_offsets_single_source.py
python tests/abi/test_engine_abi.py          # 跨版本 ABI 与 530+ 符号 / 能力域校验
python tests/test_architecture_guard.py      # 7 重架构棘轮：0 循环依赖、0 跨层违规、≤500 行/文件、≤100 行/函数、0 裸 RVA
python tests/test_mcp_schema_contract.py     # Full/Compact 工具契约
```

---

## 7. 许可协议与免责声明

- **上游来源**：本项目 fork 自 [smerss/Clausewitz-MCP](https://github.com/smerss/Clausewitz-MCP)，上游原作者为 **smerss**。上游的进程内存读取架构、`CCommandQueue` 合规发令通道、类/结构体布局还原方法论与 107 个工具是本项目的基础，特此致谢。
- 本项目采用 [MIT License](LICENSE) 开源，已按 MIT 要求保留上游版权署名。
- **安全说明**：MCP 服务端默认关闭全部 `hoi4_debug_*` 调试工具（`hoi4_debug_eval` 需显式双重环境变量解锁）；仓库中不含任何 `.pkl` 文件，离线索引均以纯 JSON / JSON.GZ 形式存储（支持 `HOI4_NO_PICKLE=1` 全局禁 pickle）。
- **免责声明**：本项目仅用于**单机模式下的 AI 自动化研究与技术交流**，不包含《钢铁雄心 IV》游戏本体、DLC 解锁工具或任何受版权保护的游戏原始资源；严禁用于多人联机作弊或任何违反游戏服务条款的用途。使用本项目涉及进程内存读写，请提前备份存档并自行承担相应风险。
