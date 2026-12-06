# MCP 客户端配置示例 / MCP client configuration examples

本目录给出把 **COMSOL MCP** 接入常见 MCP 客户端的即用配置。所有文件都按
**本机实际路径**填写（`python` + 本仓库
`src` 目录），可直接复制使用；换一台机器时只需替换下面 4 个路径。

This directory contains ready-to-use configurations for popular MCP clients.
The files use absolute paths of the development machine, so they work as-is
here. On another machine, replace the four paths listed below.

## 需要替换的 4 个路径 / The four paths to change

| 占位 / What | 本机值 / Value on this machine |
|---|---|
| Python 解释器 / Python executable | `python` |
| 仓库源码目录 / Source `src` dir (PYTHONPATH) | `\\path\to\comsol-mcp\src` |
| 工作目录 / Workspace dir (artifacts, models, logs) | `\\path\to\comsol-mcp\comsol_workspace` |
| COMSOL 安装根目录 / COMSOL install root | `C:\Program Files\COMSOL\COMSOL64` |

安装到独立环境后（见 [`install.ps1`](../install.ps1)）可以去掉 `PYTHONPATH`，
并把 `command` 改成环境里的 `comsol-mcp`（例如
`\\path\to\comsol-mcp\.venv\Scripts\comsol-mcp.exe`）。
After installing the package with [`install.ps1`](../install.ps1) you can drop
`PYTHONPATH` and point `command` at the generated `comsol-mcp` console script
(e.g. `.venv\Scripts\comsol-mcp.exe`).

## 各文件 / Files

| 文件 / File | 客户端 / Client | 放置位置 / Where to put it |
|---|---|---|
| `claude_desktop_config.json` | Claude Desktop (Windows) | `%APPDATA%\Claude\claude_desktop_config.json`（与已有文件合并 / merge into existing） |
| `codex_config.toml` | OpenAI Codex CLI | `%USERPROFILE%\.codex\config.toml`（追加两个表 / append the two tables） |
| `opencode.json` | opencode | 项目根目录 `opencode.json` 或 `%USERPROFILE%\.config\opencode\opencode.json` |
| `mcp.json` | Cursor / Windsurf / Cline 等通用 `mcpServers` 客户端 | 客户端对应的 MCP 配置位置 / client-specific location |

## 启动方式 / Launch command

所有配置最终都执行同一条 stdio 命令 / every config runs the same stdio command:

```powershell
$env:PYTHONPATH = "\\path\to\comsol-mcp\src"
& "python" -m comsol_mcp --transport stdio
```

`env` 里显式写出 `PYTHONPATH` 很重要：多数 MCP 客户端会用干净环境启动子进程，
不会继承你 shell 里的变量。`COMSOL_MCP_WORKDIR` 同理，应指向一个固定目录，
否则产物会落在客户端进程的当前目录。
The explicit `env` entries matter: most MCP clients launch the server in a clean
environment, so `PYTHONPATH` and `COMSOL_MCP_WORKDIR` must be set in the client
config rather than in your shell.

## 验证 / Verify

```powershell
# 1) 服务器自检（不需要 COMSOL 会话） / server self-check (no COMSOL session needed)
$env:PYTHONPATH = "\\path\to\comsol-mcp\src"
& "python" -m comsol_mcp --check

# 2) 重启客户端，让它列出 mcp__comsol__* 工具，然后让 agent 调用：
#    comsol_capabilities  -> 应返回 ok:true 及 274 个工具（数量随仓库增长）
```

## 超时建议 / Timeout guidance

同步求解（`study_solve`）可能超过 MCP 客户端默认的 60 s 调用超时。建议把
工具调用超时设为 600 s，或者使用 `study_solve_async` + `job_status`/
`job_wait` 轮询（推荐，AI agent 更稳）。本目录示例中的 `tool_timeout_sec`
/ `toolCallTimeoutMs` 已按此设置。
Synchronous solves can exceed the default 60 s MCP tool timeout. Raise the
per-call timeout to ~600 s or, preferably, use `study_solve_async` +
`job_status` polling. The examples above already do this.

## 工具集裁剪 / Tool-set profile

默认暴露全部 **274** 个工具（`full`）。客户端上下文有限时，在 `env` 中加：

```json
"COMSOL_MCP_TOOL_PROFILE": "minimal"
```

即可只暴露 **166 个核心工具**（覆盖完整的日常建模→求解→结果→绘图→动画流程）。
也可以用 `COMSOL_MCP_TOOL_ALLOW` / `COMSOL_MCP_TOOL_DENY`（逗号分隔、支持前缀）
自定义白/黑名单，例如 `COMSOL_MCP_TOOL_DENY=java_eval` 关闭任意代码执行工具。
The default `full` profile exposes all 274 tools; set
`COMSOL_MCP_TOOL_PROFILE=minimal` for the 166-tool everyday subset.

## MP4 动画 / MP4 animation

本机已安装 `imageio` + `imageio-ffmpeg`（自带 ffmpeg 7.1 二进制），MP4 动画无需
系统 ffmpeg；GIF 只需要 Pillow。若客户端环境缺少这些包：
`pip install imageio imageio-ffmpeg`。用 `media_tools_status` 查看媒体工具链状态。
`imageio` + `imageio-ffmpeg` are installed here with a bundled ffmpeg; GIF only
needs Pillow.

## 安全提示 / Security

- `java_eval` 会在 COMSOL 进程内执行任意 Python/Java API 代码（这是设计上的
  逃生舱口）。只在你信任的 agent/提示词下使用；不要在共享会话里放开。
  `java_eval` executes arbitrary Python against the live COMSOL Java API — it
  is an intentional escape hatch. Use it only with trusted agents/prompts.
- 不要把许可证密钥、账号密码等写进 MCP 配置；本服务器不需要任何凭证。
  Do not put license keys or credentials into MCP configs; the server needs none.
- DSH 的配置方式见 [`docs/DSH_INTEGRATION.md`](../docs/DSH_INTEGRATION.md)。
  DeepSeek Harness setup is documented in [`docs/DSH_INTEGRATION.md`](../docs/DSH_INTEGRATION.md).
