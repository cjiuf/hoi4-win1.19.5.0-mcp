# SiliconOKW (`hoi4-win1.19.5.0-mcp`) 架构与开发约束

本文件是本仓库的**硬性开发规范**（供 Claude Code / Cursor / Codex 及人类开发者共同遵守）。任何修改在提交前必须通过文末的自动化验收门禁，严禁为了「快速跑通」绕过约束或把临时胶水写进生产代码。

---

## 1. 目标四层架构与依赖边界

本项目正从旧的单体 `calling/` 向 **L0 → L1 → L2 → L3 严格单向四层架构** 收敛。依赖只允许从高层指向低层，**严禁逆向 import**：

| 层级 | 目录 | 职责边界 | 允许依赖 |
| --- | --- | --- | --- |
| **L0** | `engine_abi/` | 声明式 PE 偏移规格（`spec/`）、版本门禁、`CommandRunner`、能力域 Fail-Closed 熔断、RTTI 探针 | 仅标准库 + 本层（**禁止反向 import `calling/`**） |
| **L1** | `game_model/` | 领域对象读写、无状态领域服务、统一 `@operation` 注册表 | L0 |
| **L2** | `autopilot/` | 红点门禁（`reddots/`）、回合循环（`turnloop/`）、Standing Orders 状态机（`orders/`） | L0、L1 |
| **L3** | `mcp_server/` | MCP JSON-RPC 协议内核、Full/Compact 双模式路由、安全门禁与超时看门狗 | L0、L1、L2 |
| **历史冻结区（L1）** | `calling/` | 历史存量实现；**只允许修 bug 与向外拆迁，禁止继续膨胀**（通过 `autopilot_hooks` / `frontd.register_game_factory` 实现依赖倒置，当前 **0 环、0 跨层违规**） | 禁止新增反向依赖 `autopilot/`、`mcp_server/`、`mcp/` |
| **历史协议入口壳（L4）** | `mcp/` | 现有 MCP stdio 入口与 Full 工具壳；**保持单文件 ≤ 500 行，禁止新增业务逻辑** | 允许向 `mcp_server/`（含 `runtime.py`）薄壳转发，禁止直连 `autopilot/` 内部实现 |

---

## 2. 七条不可突破的硬红线

1. **禁止继续往 `Game` MRO 叠加新领域 Mixin 或实例缓存**
   - `calling/game.py::Game` 已多继承 16 个基类，既不得新增第 17 个顶层基类，也不得借子 Mixin 继承往 `Game` MRO 叠新领域方法（仅允许拆分既有巨型 Mixin）。
   - 新增领域能力写成独立组合服务（显式接收 `mem` / `abi` / `session` 参数）；新缓存统一登记到 `SessionState`，禁止往 `Game` 实例散落新的 `self._xxx_cache` 字段。
2. **禁止新增裸 PE RVA 十六进制字面量，禁止只往 `defaults_*.json` 塞死地址**
   - 业务代码一律禁止硬编码 `0x100000..0x38A3000` 范围的偏移常量。
   - **凡版本敏感的 PE RVA / vtable / 命令地址，必须同时在 `engine_abi/spec/abi_spec.json` 声明自动重算规则（RTTI / 锚点 / 命令 / Fieldmap），并在 `defaults_1.19.5.0.json` 补齐 `_provenance` 来源注记**，确保跨版本可由 `hoi4_recalc` + `ABIContext` 自动重算。
3. **禁止新增 `sys.path.insert` / `sys.path.append`**
   - 严禁在生产模块顶部通过修改 `sys.path` 来做裸名导入（如 `from game import Game`）。
   - 新代码一律使用自仓库根目录起的显式绝对导入（如 `from engine_abi.command import dispatch_command`）。
4. **禁止新增 `_facade.py` 透传壳或 `sys.modules[__name__]` 替换魔法**
   - 不再为了迁就旧测试的 `monkeypatch` 在生产代码里写动态符号拦截器（`*_hook`）或替换模块对象。
   - 新测试一律通过参数注入 `tests/fakes.py` 中的 fake backend，不得把测试债转嫁给生产代码。
5. **禁止新增静默吞异常（`except ...: pass`）**
   - 禁止裸 `except:`，也禁止 `except Exception: pass` 把偏移失效、空指针、属性名拼错静默吞掉。
   - 必须捕获具体异常（如 `OSError`、`KeyError`、`ValueError`）；确需兜底容错时，必须通过 `diag` 记录结构化诊断信息或返回显式错误字段。
6. **禁止新增大文件、大函数与循环依赖**
   - 新文件严格 **≤ 500 行**；新函数严格 **≤ 100 行且控制流分支 ≤ 18**。
   - 严禁新增任何模块间循环依赖（含 3+ 节点强连通分量 SCC 与子包内部相对导入环），存量环只允许缩小、禁止扩大。
7. **禁止在模块 import 期执行平台硬锁或进程探测**
   - 不得在顶层 import 时直接访问 Win32 API、打开 `hoi4.exe` 或在非 Windows 下直接抛 `NotImplementedError` 阻断离线导入。
   - 平台相关后端必须延迟到运行时工厂函数实例化，保证纯逻辑/契约/守卫单测在无游戏进程下可直接运行。

---

## 3. 新功能与重构的落位规则（区分现状与目标轨）

- **新增游戏写命令**（如 `CTransportUnitCommand`、DLC 外交）：
  1. 先在 `engine_abi/spec/abi_spec.json` 补齐命令绑定并在 `defaults_1.19.5.0.json` 写明 `_provenance`；
  2. L0 `engine_abi.command.CommandRunner` / `dispatch_command` 已在多条新写命令（如演习、MIO、海军总部、子学说等）投入生产使用，新增写命令应优先复用其 `dry_run` → `alloc` → `CanExecute(cmd, NULL)` → `attach_fake_vtable` → `post_drained` → 回读验真流水线；未入队分支必须释放远程 `cmd` 与临时堆缓冲，已入队严禁释放以防 UAF；
  3. 严禁复制旧 `*_win.py` 里的手写 `alloc / write / post` 样板代码。
- **新增 MCP 工具 / Compact 动作 / 深查主题**：
  - **现状提醒**：`game_model/` 已落地 MIO、占领法、海军、演习、特别工程、子学说等 L1 领域服务，但 `game_model._registry` 的 `@operation(...)` 统一路由器目前**尚未接入** `mcp/server.py` 与 `mcp_server/compact/`。在完成统一注册表接线之前，**严禁只写 `@operation(...)` 而不注册到现行入口**（否则新工具在双模式下均不可见）。
  - **现行落位**：核心业务逻辑下沉到 `game_model/` 或独立领域服务模块，薄转发分别挂入 Compact（`mcp_server/compact/actions/` + `action_specs.json` 或 `inspect_topics.py`）和/或 Full（`mcp/tools/`），禁止在两处复制同一份业务实现。
- **修改存量巨型文件或函数**：
  - 遵循「童子军原则」：顺手把触及的分支拆出纯函数辅助模块，并在收紧指标后执行 `python tests/test_architecture_guard.py --update-baseline` 锁定成果。

---

## 4. HOI4 Windows 注入与安全红线

- **合规发令**：所有游戏内写操作必须构造引擎原生 `CCommand` 并通过 `CanExecute(this, NULL)` 前置校验；严禁走控制台作弊指令或键鼠画面点击注入。
- **内存安全**：注入执行必须保持 `winject` W^X 双页隔离、`fake_vtable` 防跨堆释放及线程挂起日志（`resume_orphans`）；写命令串行发送并回读状态核验。
- **权限与序列化安全**：
  - 默认隐藏并拦截全部 15 个调试/自检/逆向工具：5 个 `hoi4_debug_*` + 10 个 `mcp/server.py::DEBUG_TOOL_NAMES`（仅 `HOI4_MCP_ALLOW_DEBUG=1` 启用，`hoi4_debug_eval` 需同时设 `HOI4_MCP_ALLOW_EVAL=1`）；
  - 严禁向仓库提交 `.pkl` 文件或在运行时引入新的 `pickle.load` 依赖，离线索引一律使用 JSON / JSON.GZ。
- **本地与运行期产物不入库**：`research/windows/profile_1.19.5.0.json`、`tools/win/hoi4_recalc.exe` 及运行期生成的 `calling/decisions_meta.json`、`calling/equipmeta.json`、`calling/loc.json.gz` 等保持在 `.gitignore` 中，不要提交。

---

## 5. 开发工作流与提交前必跑验收

在动手改代码前，先确认：
1. 该改动属于 L0–L3 哪一层？是否已有可复用的 `engine_abi` / `game_model` / `tests/fakes.py` 基础设施？
2. 改动是否会新增 `calling/` 依赖、`Game` Mixin、`sys.path.insert/append` 或静默 `except: pass`？

每次改动完成后，按顺序执行以下离线门禁，**全部通过后才能提交**：

```powershell
# 1. 架构棘轮守卫（文件/函数规模、含相对导入的 Tarjan SCC 循环依赖、跨层违例、裸 RVA、sys.path、静默吞异常）
python tests/test_architecture_guard.py

# 2. 偏移单一真源校验
python research/windows/test_offsets_single_source.py

# 3. 跨版本 ABI 与 Profile v2 解析校验
python tests/abi/test_engine_abi.py

# 4. Full / Compact MCP 工具契约校验
python tests/test_mcp_schema_contract.py

# 5. 全量离线回归测试
python tests/run_hermetic.py --with-legacy -q
```

> 同时建议对改动文件运行 `pyflakes` 保持零警告。仅当你**主动消除了存量债务**或**升级了守卫检测精度**时，才允许运行 `python tests/test_architecture_guard.py --update-baseline` 更新 `tests/arch_baseline.json`；任何因代码膨胀导致基线放宽的更新都必须拒绝。
