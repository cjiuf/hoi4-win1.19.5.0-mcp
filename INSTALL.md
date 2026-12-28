# 安装与挂载（IronCouncil / Windows HOI4 1.19.5.0）

这份文档只讲**怎么把它跑起来**。项目介绍与全量能力见 [`README.md`](README.md)。

---

## 1. 前置条件

| 项 | 要求 |
|---|---|
| 系统 | Windows 10/11 x64 |
| Python | 3.11+（`python --version` 能跑即可） |
| 游戏 | Hearts of Iron IV **1.19.5.0**（Steam），进程名 `hoi4.exe` |
| 权限 | 与游戏**同一个用户**运行；不需要管理员（同用户即可 OpenProcess） |
| 依赖 | `numpy`、`Pillow`（见 `requirements.txt`） |

```powershell
cd <仓库目录>
python -m pip install -r requirements.txt
```

游戏路径默认从 Steam 库自动发现；装在非标准位置就设环境变量：

```powershell
setx HOI4_PATH "D:\SteamLibrary\steamapps\common\Hearts of Iron IV"
```

### 推荐：构建 Rust 原生组件（进程内 DLL 通道 + 多核扫描加速）

```powershell
# 多核只读扫描加速（可选，缺失自动回退 Python/numpy）
powershell -File native/hoi4_fastmem/build_win.ps1

# 进程内极简 2-Hook DLL（输出 tools/win/hoi4_bridge.dll）
# 启用后单人 MCP 可享 0 挂起线程、~27 µs 落令与暂停态 0 偷跑时间，同时支持多国 Arena 对战
powershell -File native/hoi4_bridge/build_win.ps1
```

---

## 2. 目录

```
engine_abi/       L0 声明式 ABI（788 项跨版本符号 / 100% 活跃 RVA 自动重算）、版本门禁、CommandPipeline 与 transport/ (DLL / winject)
game_model/       L1 领域服务（MIO/占领/海军/特别工程/演习/子学说/后勤/战术/空军微操/高级外交/租借/国际市场）与 @operation 注册表
calling/          L1 历史核心内存读写与游戏对象模型（C-L0 -> C-L1 -> C-L2 单向子层）
autopilot/        L2 红点提醒 / turnloop / Standing Orders / 0-Token 快脑执行器
arena/            L3 多国异构 LLM 博弈竞技场（Lockstep / Realtime / Web & OBS 观战台）
mcp_server/       L3 运行时桥接与 Compact 5 工具实现（147 动作 / 32 深查）
mcp/              L4 零依赖 stdio MCP 服务端（251 Full 工具：236 公开 + 15 debug 隐藏）
clausewitz.py     统一入口：python clausewitz.py serve [--compact] / arena / doctor / status
native/           3 个 Rust crate：hoi4_fastmem / hoi4_recalc / hoi4_bridge
research/         PE 逆向工具链 + WINDOWS_1.19.5.md 反汇编笔记 + 回归测试
docs/             策略提示词与技术说明
```

> `calling/objindex.*`、`loc.json.gz`、`evdb_win.*` 与 `research/windows/profile_1.19.5.0.json` 均为本地运行/构建产物（不入库）；
> 首次用到时会自动重建或回退到 `engine_abi/spec/defaults_1.19.5.0.json` 静态基线。

---

## 3. 挂到 MCP 客户端

服务端是**标准 stdio JSON-RPC**，入口统一走 `clausewitz.py`。推荐为单人 MCP 加上 `HOI4_TRANSPORT=auto`（优先走 `hoi4_bridge.dll` 零挂起单帧落令，DLL 未构建时自动回退 `winject`）：

### 3.1 Claude Code

```powershell
# Compact 5 工具模式（推荐长局运营）
claude mcp add hoi4 -e HOI4_TRANSPORT=auto -- python "D:\path\to\IronCouncil\clausewitz.py" serve --compact

# 或 Full 236 公开工具模式
claude mcp add hoi4 -e HOI4_TRANSPORT=auto -- python "D:\path\to\IronCouncil\clausewitz.py" serve
```

或直接写 `%USERPROFILE%\.claude.json`：

```json
{
  "mcpServers": {
    "hoi4": {
      "command": "python",
      "args": ["D:\\path\\to\\IronCouncil\\clausewitz.py", "serve", "--compact"],
      "env": {
        "HOI4_PATH": "D:\\SteamLibrary\\steamapps\\common\\Hearts of Iron IV",
        "HOI4_TRANSPORT": "auto"
      }
    }
  }
}
```

### 3.2 Claude Desktop & 其它客户端

配置文件（如 `%APPDATA%\Claude\claude_desktop_config.json`）内容同上；仓库模板见 `mcp/config/windows-claude-code.json` 与 `mcp/config/windows-generic.json`。改完重启客户端即可。

> `HOI4_TRANSPORT` 可选值：
> - `auto`（推荐）：优先连接 `tools/win/hoi4_bridge.dll`，缺失/不可用时自动回退 `winject`；
> - `dll`：强制走 DLL，失败直接 Fail-Closed 报错；
> - `winject`（未设时的默认回退值）：走原有外部远程注入路径。

---

## 4. 第一次跑：自检顺序

先启动游戏并**读进单机存档**（主菜单里没有国家对象）：

| 步骤 | 调用 | 期望 |
|---|---|---|
| 1 | `hoi4_status` | 返回 `pid` / `image_base` / `version: 1.19.5.0` / `player: GER` |
| 2 | `hoi4_overview` | 返回工厂、师数、警报、生产/建设队列 |
| 3 | `hoi4_research_available` | 返回可研科技列表（首次约 10~30 秒建库） |
| 4 | `hoi4_date` | `source` 应为 `clock`（精确读取 `CGameState+0x468`） |

---

## 5. 使用说明

1. **避免最小化游戏窗口**：HOI4 最小化后模拟时钟会冻结；非最小化的后台/失焦窗口默认已放行（尤其是 `HOI4_TRANSPORT=auto|dll` 走进程内主线程回调，不挂起渲染线程）。
2. **读档后清理空订单**：读档后、解暂停前可执行 `hoi4_purge_orders`，消除历史遗留的 0 师订单（防 `0xB2E62E` 崩溃）。
3. **切档前停止后台微操**：若开启了 `frontd` 后台矛头微操，切档前先调用 `hoi4_clear_front_directive()`。
4. **回退 `winject` 模式注意**：未启用 DLL 时，写命令会经外部线程挂起并短暂解暂停排空，建议串行发令并回读验真。

---

## 6. 常见故障

| 现象 | 原因 / 处理 |
|---|---|
| `hoi4 process not found` | 游戏未启动，或进程名不是 `hoi4.exe`，或与客户端不在同一用户权限级别 |
| `could not determine the played country` | 还在主菜单/载入中，读档完成后再调 |
| `未找到 DLL 文件: .../hoi4_bridge.dll` | 先运行 `native/hoi4_bridge/build_win.ps1`，或改用 `HOI4_TRANSPORT=auto` / `winject` |
| `VirtualAllocEx failed, GetLastError=5` / `299` | 目标游戏进程已退出或重启；重新进入存档后客户端会自动自愈重连 |
| `pause_in_hours` 报 `stalled` | 游戏窗口被最小化导致模拟时钟停摆，还原窗口即可 |
| 工具列表为空 | 客户端未重启，或 `clausewitz.py` 路径未写绝对路径 |

---

## 7. 卸载

不写注册表、不改游戏本体文件。删掉目录并移除 MCP 客户端配置里的 `hoi4` 条目即可。
