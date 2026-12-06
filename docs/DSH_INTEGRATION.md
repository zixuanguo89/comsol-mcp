# 在 DeepSeek Harness (DSH) 中接入 COMSOL MCP / DSH Integration

本文记录 **本机 DeepSeek Harness Desktop** 接入 COMSOL MCP 的完整过程、精确改动、
验证证据和回滚方法。目标读者是要复现或维护这套集成的用户/agent。

This document records how the COMSOL MCP server was integrated into the local
DeepSeek Harness Desktop profile: the exact change, verification evidence,
rollback and troubleshooting.

## 1. 结论 / TL;DR

| 项目 / Item | 值 / Value |
|---|---|
| DSH 版本 / DSH version | `@deepseek-ai/dsh` 0.2.2-rc.5（Desktop 打包版 / packaged Desktop） |
| Profile | `DSH_PROFILE=desktop`，目录 / dir `C:\Users\<you>\.dsh\profiles\desktop` |
| 改动的文件 / File changed | `C:\Users\<you>\.dsh\profiles\desktop\cordis.patch.yml` |
| 备份 / Backup | `cordis.patch.yml.comsol-mcp-backup-20261206`（同目录 / same dir） |
| 接入机制 / Mechanism | profile 用户补丁层插入一条 `@deepseek-ai/dsh-mcp-client`（stdio） |
| 服务器名 / serverName | `comsol` → 模型看到的工具名 / tools exposed as `mcp__comsol__<tool>` |
| 启动命令 / Launch | `python -m comsol_mcp --transport stdio` |
| 是否需要重启 / Restart | **通常需要**（重启 DeepSeek Harness）；本次 Desktop 运行中保存补丁后**已热生效**（见 §5） |
| 当前状态 / Status | 已验证可用 / verified working：资源列表 + 工具调用均成功 |

## 2. DSH 的 MCP 接入机制 / How DSH mounts MCP servers

DSH 通过 **配置即插件** 的方式接入 MCP 服务器：`@deepseek-ai/dsh-mcp-client`
是随 DSH 安装包一起分发的插件（`@deepseek-ai/dsh` 的依赖之一），每个实例连接
一台 MCP 服务器，并把它的工具注册为 `mcp__<serverName>__<tool>`。

DSH 的 profile 由若干"补丁层"叠加而成（见 `cordis.patch.yml` 顶部注释）：

```
dsh-base bundle patch → dsh-web-app bundle patch → 用户 cordis.patch.yml → --patch 覆盖层
```

用户的 `cordis.patch.yml` 是一个 **YAML 顶层数组**，支持三类条目：

* `- id: <现有行 id>`：覆盖/禁用已存在的插件行（`config` 整体替换，不深合并）；
* `- insert: [rows]`：向当前列表追加插件行（本方案使用的形式）；
* `!!js` 表达式：允许在配置值里使用 Loader 表达式（本方案不需要）。

`mcp-client` 的配置契约（来自安装包内 `@deepseek-ai/dsh-mcp-client` 的
`Config` schema 与 README）：

| 字段 / Field | 含义 / Meaning |
|---|---|
| `serverName` | 工具名命名空间，`[A-Za-z0-9_-]{1,32}`，同一作用域唯一 |
| `transport` | `stdio` 或 `streamable-http` |
| `command` / `args` / `env` / `cwd` | stdio 子进程可执行文件、参数、**额外环境变量**、工作目录 |
| `toolCallTimeoutMs` | 单次工具调用超时，默认 60 s |
| `startupTimeoutMs` | 连接 + 首次 tools/list 的总预算 |
| `failOnStartupError` | 首次连接失败时是否让插件激活失败（默认 false） |
| `reconnect.*` | 断线自动重连退避策略 |

注意：stdio 子进程的环境 **不是** 你的 shell 环境。MCP 客户端只继承一小组安全
变量（`PATH`、`APPDATA`、`USERPROFILE`…），并剔除名称含
`KEY/PASSWORD/SECRET/TOKEN` 及全部 `DSH_*` 的变量，然后合并 `env`。所以
`PYTHONPATH`、`COMSOL_MCP_*` 必须显式写进 `env`（本方案已写）。

## 3. 精确改动 / Exact diff

### 3.1 备份

编辑前已复制原文件：

```powershell
Copy-Item "C:\Users\<you>\.dsh\profiles\desktop\cordis.patch.yml" `
          "C:\Users\<you>\.dsh\profiles\desktop\cordis.patch.yml.comsol-mcp-backup-20261206"
```

原文件 5 个条目（`ui-settings-general`、`ui-chat`、`ui-settings`、
`ui-settings-account`、`agent-default-model`）全部保留，未做修改；追加 1 条
`insert` 后文件共 6 个补丁条目。

### 3.2 追加的补丁块（文件末尾）

```yaml
# ── COMSOL Multiphysics MCP server (stdio) ──────────────────────────────────
# Added by the COMSOL MCP packaging task. One `dsh-mcp-client` instance exposes
# every COMSOL tool to the model as `mcp__comsol__<tool>` (e.g.
# `mcp__comsol__geom_primitive`). Delete this insert block to disable the server,
# or set `disabled: true` on the row to keep it configured but unmounted.
# Tools start a local COMSOL server on demand (COMSOL_MCP_AUTOSTART=1).
- insert:
    - id: mcp-comsol
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: comsol
        transport: stdio
        command: 'python'
        args: ['-m', 'comsol_mcp', '--transport', 'stdio']
        cwd: '\\path\to\comsol-mcp'
        env:
          PYTHONPATH: '\\path\to\comsol-mcp\src'
          PYTHONIOENCODING: 'utf-8'
          COMSOL_MCP_WORKDIR: '\\path\to\comsol-mcp\comsol_workspace'
          COMSOL_MCP_COMSOL_ROOT: 'C:\Program Files\COMSOL\COMSOL64'
          COMSOL_MCP_AUTOSTART: '1'
          COMSOL_MCP_LOG_LEVEL: 'INFO'
        toolCallTimeoutMs: 600000
        startupTimeoutMs: 180000
        failOnStartupError: false
        reconnect:
          enabled: true
          initialDelayMs: 1000
          maxDelayMs: 30000
          maxAttempts: 10
```

### 3.3 为什么这样写 / Why these choices

* **直接 `python.exe` 而不是 `.cmd` 启动器**：MCP stdio 传输用
  `cross-spawn(..., shell:false)` 直接创建进程，exe 是最可靠的；批处理
  launcher 依赖 Windows 命令行解析，容易在含空格路径上出问题。
* **`cwd` 指向仓库根**：MCP 子进程的默认工作目录不可控；显式 `cwd` +
  `COMSOL_MCP_WORKDIR` 让产物固定落在仓库的 `comsol_workspace\`
  （`artifacts/`、`models/`、`logs/`）。
* **`toolCallTimeoutMs: 600000`**：`study_solve` 这类同步求解可能超过默认
  60 s；更推荐 agent 用 `study_solve_async` + `job_status` 轮询，但兜底超时
  仍设大一些。
* **`startupTimeoutMs: 180000`**：stdio 连接前客户端会先起一个临时探测进程；
  Python 首次 import（mcp / mph / jpype + 目录 JSON）约 3–5 s，180 s 预算足量。
* **`failOnStartupError: false`**：即使 Python 路径或 COMSOL 配置临时出问题，
  也不应该让整个 DSH Host 启动失败；错误会以 `mcp-client(comsol): ...`
  警告形式记录，工具不出现在会话里。
* **显式 `COMSOL_MCP_COMSOL_ROOT`**：MPh 自动探测在本机返回的是
  `C:\Program Files\COMSOL`，显式给出 `...\COMSOL64` 避免歧义。

## 4. 安装与前置条件 / Prerequisites

1. Python 3.13（本机 `python`），且已安装
   `mcp>=2.0.0`、`mph>=1.3.1`、`jpype1>=1.5.0`、`numpy`、`Pillow`。可用
   `install.ps1` 安装/校验。
2. 仓库位于 `\\path\to\comsol-mcp`（`src\comsol_mcp` 存在）。
3. 先用命令行验证服务器本体：

   ```powershell
   $env:PYTHONPATH = "\\path\to\comsol-mcp\src"
   & "python" -m comsol_mcp --check
   ```

   成功时 stdout 是 JSON：`{"ok": true, "tool_count": 274, ...}`（数量随仓库增长）。
当前仓库最终工具数为 **274**（`full`）；`minimal` 档为 166 个。
4. COMSOL 6.4 已安装（真正调用 COMSOL 工具时才需要；`--check` 不需要许可证）。

## 5. 生效方式 / When does it take effect

* Profile 补丁在 **DSH Host 组装 profile 时** 读取，因此最保险的做法是：
  **完全退出 DeepSeek Harness（托盘退出）→ 重新启动 → 打开一个新会话**。
* 本次实测：保存 `cordis.patch.yml` 后，**当前运行中的 Desktop Host 直接热加载
  了新的 MCP 服务器**（无需重启）：会话里立刻出现 `comsol` MCP 资源服务器和
  `mcp__comsol__*` 工具。这与 DSH 的 Loader/HMR 行为一致，但不要依赖热加载作为
  常态——正式交付以"重启后验证"为准。
* 新会话不需要重启 Host（连接是 Host 级的，跨会话共享）；如果工具暂时没出现，
  等待首次异步工具发现完成，或**重启 Host**。
* 工具/资源不会出现在"当前已经开始的对话"之外的历史里；打开新会话即可看到。
* ⚠️ **模块快照**：DSH 里的 COMSOL MCP 子进程是 **Host 启动那一刻** 的模块快照。
  仓库之后新增/修改的工具（例如最后新增的 `catalog_plot_features`，使工具总数从
  273 变为 **274**）以及服务器 instructions 的更新，需要**重启 DSH**
  （或让 MCP 客户端重连）才会出现在工具列表里。当前正在运行的 Host 仍按旧的
  273 工具快照工作——这是预期行为，不是配置错误。重启后用
  `mcp__comsol__comsol_capabilities` 可确认 `tool_count: 274`。

## 6. 验证证据 / Verification evidence

所有验证都在 **不启动 COMSOL 求解** 的前提下完成（`--check`、
`comsol_capabilities` 只读缓存状态）。

### 6.1 YAML 与结构校验

```text
YAML OK; top-level type: list len: 6
insert patches: 1
comsol row found: True
config keys: ['args','command','cwd','env','failOnStartupError','reconnect',
              'serverName','startupTimeoutMs','toolCallTimeoutMs','transport']
serverName: comsol transport: stdio
env keys: ['COMSOL_MCP_AUTOSTART','COMSOL_MCP_COMSOL_ROOT','COMSOL_MCP_LOG_LEVEL',
           'COMSOL_MCP_WORKDIR','PYTHONIOENCODING','PYTHONPATH']
ORIGINAL ENTRIES PRESERVED
```

### 6.2 通过 DSH 实际读取 MCP 资源

`list_mcp_resources(server="comsol")` 返回：

```json
{"resources": [
  {"name": "COMSOL session status", "uri": "comsol://status"},
  {"name": "Loaded models", "uri": "comsol://models"},
  {"name": "Type catalog summary", "uri": "comsol://catalogs/summary"},
  {"name": "Workspace paths", "uri": "comsol://workspace"}
], "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "comsol-mcp", "version": "1.0.0"}}}
```

`list_mcp_resource_templates(server="comsol")` 返回
`comsol://model/{name}/tree`、`comsol://model/{name}/parameters` 两个模板。

### 6.3 通过 DSH 实际调用 MCP 工具

`mcp__comsol__comsol_capabilities` 返回（节选）：

```json
{"ok": true,
 "server": {"name": "comsol-mcp", "version": "1.0.0", "tool_count": 274},
 "session": {"ok": true, "state": "disconnected", "connected": false,
             "comsol_root": "C:\\Program Files\\COMSOL\\COMSOL64",
             "workdir": "\\\\path\\to\\comsol-mcp\\comsol_workspace"},
 "catalogs": {"physics_interfaces": 949, "physics_feature_types": 7343, ...}}
```

说明：DSH → stdio 子进程 → COMSOL MCP 服务器的整条链路已打通；COMSOL 尚未
连接（`state: disconnected`，符合预期，第一次调用 COMSOL 工具时才会自动启动）。

### 6.4 工具命名

模型看到的工具名形如：

```
mcp__comsol__geom_primitive
mcp__comsol__session_start
mcp__comsol__study_solve_async
mcp__comsol__anim_quick
```

即 `mcp__comsol__` + 本仓库 `docs/TOOL_REFERENCE.md` 中的原始工具名。

## 7. 回滚 / 禁用 / Disable

任选其一，然后重启 DSH：

1. 恢复备份（最彻底）：

   ```powershell
   Copy-Item "C:\Users\<you>\.dsh\profiles\desktop\cordis.patch.yml.comsol-mcp-backup-20261206" `
             "C:\Users\<you>\.dsh\profiles\desktop\cordis.patch.yml" -Force
   ```

2. 删除文件末尾 `- insert:` 开始的整个 COMSOL 块（保留前面 6 个条目）。
3. 或在 `mcp-comsol` 行上加 `disabled: true`（配置保留、不挂载）：

   ```yaml
   - insert:
       - id: mcp-comsol
         disabled: true
         name: '@deepseek-ai/dsh-mcp-client'
         config: { ... }
   ```

注意：用 `plugin_manager set_plugin` 无法禁用/启用这条行（它不是 bundle 行），
请直接改 profile 补丁。

## 8. 故障排查 / Troubleshooting

| 现象 / Symptom | 处理 / Action |
|---|---|
| 会话里没有 `mcp__comsol__*` 工具 | 完全重启 DeepSeek Harness；新开一个会话；确认 `cordis.patch.yml` 仍包含 §3.2 的块且 YAML 合法（`python -c "import yaml;yaml.safe_load(open(...))"`）。 |
| MCP 客户端日志出现 `mcp-client(comsol): initial connection failed` | 手工执行 §4 的命令验证 `--check`；检查 `command` 的 Python 路径是否存在、`env.PYTHONPATH` 是否指向仓库 `src`。 |
| 工具出现但调用都超时 | 首次调用若触发 COMSOL 启动（`COMSOL_MCP_AUTOSTART=1`），冷启动最长约 1–2 分钟；`startupTimeoutMs`/`toolCallTimeoutMs` 已放大。若 COMSOL 卡死用 `session_kill` + `session_restart`。 |
| 提示另一个客户端已连接 COMSOL | COMSOL server 只允许一个客户端；不要同时运行两个 DSH 实例或另一个驱动 COMSOL 的进程。用 `session_status` 确认。 |
| 中文 Windows 上标签是中文 | 正常现象，COMSOL 按系统语言本地化；工具按 tag（程序标识）寻址。 |
| DSH 升级后失效 | 升级一般保留用户 profile；若 profile 被重置，把 §3.2 的块重新追加到 `cordis.patch.yml` 即可。 |

## 9. 安全提示 / Security

* `comsol_mcp` 进程以当前用户权限运行，可读写工作区与导出目录；MCP 客户端
  （DSH）对工具调用有权限控制，但 `java_eval` 是**任意代码执行**逃生舱口，
  只应在受信任的 agent/会话中开放。
* **可选的加固方式**（在 `cordis.patch.yml` 的 `env` 中增加，然后重启 DSH）：

  ```yaml
  env:
    # 只暴露 166 个常用工具（省上下文、缩小攻击面）
    COMSOL_MCP_TOOL_PROFILE: 'minimal'
    # 或保持 full 但禁用任意代码执行：
    COMSOL_MCP_ALLOW_EVAL: '0'
    # 或按工具名/前缀过滤：
    COMSOL_MCP_TOOL_DENY: 'java_eval,session_kill'
  ```

  当前配置为 `full`（274 工具，`java_eval` 可用），以最大化能力。
* `cordis.patch.yml` 里不要写任何密钥；本服务器不需要凭证。DSH 会剔除
  名称含 TOKEN/SECRET 等的环境变量，`env` 中也不要放密钥。
* 不要把 MCP 服务器以 `--transport http` 暴露到公网；默认只用 stdio。

## 10. 相关文件 / Related files

| 文件 / File | 说明 |
|---|---|
| `C:\Users\<you>\.dsh\profiles\desktop\cordis.patch.yml` | DSH profile 用户补丁层（本次修改处） |
| `C:\Users\<you>\.dsh\profiles\desktop\cordis.patch.yml.comsol-mcp-backup-20261206` | 修改前备份 |
| [`config/README.md`](../config/README.md) | Claude / Codex / opencode / 通用 MCP 配置 |
| [`docs/USER_GUIDE.md`](USER_GUIDE.md) | 使用指南（含 DSH 中如何让 agent 建模） |
| [`docs/TOOL_REFERENCE.md`](TOOL_REFERENCE.md) | 全部工具与参数 |
| [`install.ps1`](../install.ps1) | 安装器（venv/系统 Python + 自检） |
