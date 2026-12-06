# COMSOL MCP 用户指南 / User Guide

本指南面向**第一次使用**的人：从安装、让 AI 建立第一个 COMSOL 模型，到求解、
结果评估、绘图、动画、报告和模型库使用的完整流程。所有示例都使用真实工具名
和真实参数；返回示例只展示字段结构（数值随模型变化，标注 `...` 的是实际数值）。

This guide walks a first-time user from installation to a complete COMSOL
workflow: build a model, solve it, evaluate results, plot, animate, report and
reuse application-library models. Tool names and arguments are real; response
snippets show the JSON structure with `...` where the value is model-dependent.

> 工具完整清单：[`TOOL_REFERENCE.md`](TOOL_REFERENCE.md)。
> 架构说明：[`ARCHITECTURE.md`](ARCHITECTURE.md)。
> DSH 接入细节：[`DSH_INTEGRATION.md`](DSH_INTEGRATION.md)。

## 1. 安装并自检 / Install and self-check

```powershell
# 在仓库根目录 / from the repository root
powershell -ExecutionPolicy Bypass -File .\install.ps1

# 或者从源码直接运行（无需安装）/ or run straight from the source tree
$env:PYTHONPATH = "\\path\to\comsol-mcp\src"
& "python" -m comsol_mcp --check
```

`--check` 输出 JSON，关键字段：

```json
{"ok": true, "version": "1.0.0", "tool_count": 274,
 "settings": {"workdir": "...\\comsol_workspace", "comsol_root": "...\\COMSOL64"},
 "catalogs": {"physics_interfaces": 949, "physics_feature_types": 7343, ...}}
```

这一步**不需要 COMSOL 许可证**，也不需要启动 COMSOL。

## 2. 第一次对话 / Your first conversation

把 COMSOL MCP 配到 DSH / Claude Desktop / Codex / opencode（配置见
[`config/`](../config/)），然后直接对 AI 说：

> 帮我用 COMSOL 建一个 3D 稳态传热模型：0.1×0.05×0.02 m 的钢块，底面 400 K，
> 其余表面对流散热（h=10 W/(m²·K)，环境 293.15 K），求解并告诉我最高温度，
> 再画一张温度云图。

Agent 通常会自动完成下面这条链（你也可以手动逐步调用）：

```text
session_start                       # 第一次：启动 comsolmphserver 并连接（~10-60 s）
model_create(dimension=3)           # 新建模型 + comp1 + geom1
parameter_set(values={"L":"0.1[m]","W":"0.05[m]","H":"0.02[m]",
                      "T0":"293.15[K]","Tb":"400[K]","h":"10[W/(m^2*K)]"})
geom_primitive(kind="Block", size=["L","W","H"], pos=["0","0","0"], tag="blk1")
mat_add(name="Steel AISI 4340", all_domains=true)     # 或 mat_create 手动物性
phys_add(type="HeatTransfer", tag="ht")
phys_add_bc(interface="ht", bc="temperature", selection=[1], properties={"T0":"Tb"})
phys_add_bc(interface="ht", bc="convection", selection=[2,3,4,5,6],
            properties={"h":"h","Text":"T0"})
mesh_create_sequence(auto_size=4); mesh_run()
study_stationary(study="std1")
result_minmax(expressions=["T"], kind="volume")
plot_quick(expr="T", plot_type="surface3d", title="Temperature (K)")
model_save(path="\\\\path\\to\\comsol-mcp\\comsol_workspace\\models\\heat_block.mph")
```

## 3. 示例 A：3D 稳态传热（逐步讲解）/ Steady-state heat transfer

### 3.1 会话与会话状态

```json
// session_status()
{"ok": true, "state": "disconnected", "connected": false, "version": null}
```

```json
// session_start(cores=4)
{"ok": true, "connected": true, "version": "6.4", "mode": "client-server",
 "port": 54321, "modules": ["Heat Transfer Module", "..."]}
```

* 会话是**进程级**的：同一 MCP 服务器进程内所有工具共享一个 COMSOL 会话。
* `session_start` 第一次会启动 `comsolmphserver`（带 `-graphics`，图片/动画
  导出需要），冷启动约 10–60 s。
* 已有服务时用 `session_connect(port=2036)` 连接；出现异常用
  `session_restart`；彻底卡死用 `session_kill` 再 `session_start`。

### 3.2 建模与参数

```json
// model_create(name="HeatBlock", dimension=3)
{"ok": true, "model": "HeatBlock", "component": "comp1", "geometry": "geom1", "dimension": 3}
```

```json
// parameter_set(values={"L":"0.1[m]","W":"0.05[m]","H":"0.02[m]","Tb":"400[K]",
//                       "T0":"293.15[K]","h":"10[W/(m^2*K)]"})
{"ok": true, "count": 6, "parameters": {"L": "0.1[m]", "W": "0.05[m]", "H": "0.02[m]", ...}}
```

几何与实体选择（重要：COMSOL 的边界/域**编号**要先查）：

```json
// geom_primitive(kind="Block", size=["L","W","H"], tag="blk1")
{"ok": true, "tag": "blk1", "size": ["L", "W", "H"], "n_domains": 1, "n_boundaries": 6}

// geom_entity_info(entity_dim=2, filter_bbox=[null,null,null,null,"-0.001","0.001"])
{"ok": true, "entities": [{"entity": 1, "dim": 2, "bbox": [0,0.1,0,0.05,0,0], "area": 0.005}]}
```

> 技巧：用 `geom_entity_info` 的 `filter_bbox` 按坐标找面（例如
> `[null,null,null,null,-0.001,0.001]` 找 z≈0 的底面），再传给
> `phys_add_bc(selection=[...])` 或 `selection_create`。不要手猜实体编号。

材料（官方材料库 3,141 种材料 / 19 个库，可离线检索）：

```json
// mat_add(name="Steel AISI 4340", all_domains=true)
{"ok": true, "tag": "mat1", "label": "Steel AISI 4340",
 "library": "Built-in", "properties": {"density": "7850[kg/m^3]",
 "thermalconductivity": "44.5[W/(m*K)]", "heatcapacity": "475[J/(kg*K)]", ...}}
```

没有匹配材料时用 `mat_create` 显式给物性（支持各向异性张量、多物性组），或用
`mat_library_search(query="copper")` / `mat_library_info(name="Copper")` 先查。

### 3.3 物理场与边界条件

```json
// phys_add(type="HeatTransfer", tag="ht")
{"ok": true, "interface": "ht", "type": "HeatTransfer", "dimension": 3, "features": 2}

// phys_add_bc(interface="ht", bc="temperature", selection=[1],
//             properties={"T0": "Tb"})
{"ok": true, "tag": "temp1", "interface": "ht", "type": "TemperatureBoundary",
 "selection": [1], "properties": {"T0": "Tb"}}

// phys_add_bc(interface="ht", bc="convection", selection=[2,3,4,5,6],
//             properties={"h": "h", "Text": "T0"})
{"ok": true, "tag": "hf1", "type": "HeatFluxBoundary",
 "properties": {"HeatFluxType": "ConvectiveHeatFlux", "h": "h", "Text": "T0"}}
```

常用 BC 别名（`phys_add_bc` 内置，类型/属性名已验证）：

| 物理场 | 别名 / alias |
|---|---|
| HeatTransfer | `temperature`、`heat_flux`、`convection`、`radiation`、`heat_source`、`initial`、`insulation` |
| SolidMechanics | `fixed`、`prescribed_displacement`、`roller`、`boundary_load`、`body_load`、`initial` |
| LaminarFlow | `inlet`、`outlet`、`wall`、`symmetry`、`volume_force`、`initial` |
| Electrostatics | `ground`、`electric_potential`、`surface_charge`、`space_charge`、`zero_charge` |
| PressureAcoustics | `sound_hard`、`sound_soft`、`normal_velocity`、`impedance`、`pressure` |
| ElectromagneticWavesFrequencyDomain | `pec`、`pmc`、`port`、`scattering` |
| DilutedSpecies | `concentration`、`inflow`、`outflow`、`no_flux`、`reactions` |

未知类型/属性会返回 `ok:false` + `hint`，并列出可用值或相近建议——这是发现
COMSOL 属性名的正常方式，不会污染模型。

多物理场耦合（热-结构、热-流、电磁热等）：

```json
// multiphysics_add(type="ThermalExpansion", tag="te1")
{"ok": true, "tag": "te1", "type": "ThermalExpansion", "physics": ["ht", "solid"]}
```

### 3.4 网格

```json
// mesh_create_sequence(geometry="geom1", auto_size=4)
{"ok": true, "mesh": "mesh1", "auto_size": 4}
// mesh_run()
{"ok": true, "ran": true, "n_elem": 12034, "n_vertex": 2357,
 "min_quality": 0.41, "mean_quality": 0.83, "is_complete": true}
```

* `mesh_auto_size(size=1..9)`（1 极细 … 9 极粗）、`mesh_set_size(hmax="0.01")`
  自定义尺寸、`mesh_boundary_layers(...)` 边界层、`mesh_mapped/mesh_sweep`。
* `mesh_stats` / `mesh_quality` 检查质量；`mesh_element_counts` 按实体统计单元。

### 3.5 求解

```json
// study_stationary(study="std1")
{"ok": true, "study": "std1", "elapsed_s": 2.4,
 "solution_tags": ["sol1"], "new_datasets": ["dset1"],
 "solution_stats": [{"tag": "sol1", "type": "Stationary", "dofs": 2317}]}
```

* 长算例用 `study_solve_async(study="std1")` → 立即返回 `job_id`，再用
  `job_status(job_id)` / `job_wait(job_id, timeout_s=...)` 轮询，避免 MCP 调用超时。
* 其他类型：`study_transient(times="range(0,0.5,5)")`、
  `study_eigenfrequency(neigs=6)`、`study_frequency(frequencies="range(100,100,1000)")`、
  `study_parametric(pname="k", plist=["1","5","10"])`。
* `study_log` / `study_list` / `solution_list` 查看计时、消息与解。

## 4. 示例 B：瞬态传热 + 动画 / Transient + animation

```text
parameter_set(values={"q0":"5[W/m^2]"})
phys_add_bc(interface="ht", bc="heat_flux", selection=[2], properties={"q0_input":"q0"})
study_transient(times="range(0,0.5,10)", generate_plots=true)   # 0..10 s
anim_quick(expression="T", plot_type="surface3d", formats=["gif","mp4"],
           fps=10, max_frames=20, title="Temperature evolution")
```

`anim_quick` 返回：

```json
{"ok": true, "plotgroup": "pg1", "expression": "T", "frames": 20,
 "range": [293.15, 372.4],
 "gif": {"path": "...\\artifacts\\Model\\2026..._anim\\heat.gif", "size": 412331,
         "frames": 20, "duration_s": 2.0, "valid": true}}
```

动画工具组（无需外部播放器）：

| 需求 | 工具 |
|---|---|
| 一步出 GIF/MP4 | `anim_quick` |
| 从已有 plot group 出动画（固定色标） | `anim_create` |
| COMSOL 原生 movie / PNG 序列 | `anim_export` / `anim_export_frames` |
| 格式转换/拼接/缩放/加标题/预览 | `anim_convert` / `anim_combine` / `anim_resize` / `anim_add_title` / `anim_preview` |
| 帧合成（不启动 COMSOL） | `media_frames_to_gif` / `media_frames_to_mp4` / `media_info` |
| 在聊天里直接看图像/动画帧 | `visual_view_image` / `visual_view_animation` |

> MP4 需要 `imageio` + `imageio-ffmpeg`（本机已安装，自带 ffmpeg 7.1 二进制，
> 无需系统 ffmpeg）；GIF 只需要 Pillow。缺失时 `media_tools_status` 会报告，
> 会报告缺失，`anim_quick` 回退 GIF；GIF 只需要 Pillow。

## 5. 示例 C：结果评估、绘图与导出 / Results, plots, export

```text
# 标量评估 / scalar evaluations
result_minmax(expressions=["T"])                          -> 最大/最小温度
result_integrate(expressions=["T"], kind="volume")        -> 体积分
result_average(expressions=["T"], kind="volume")          -> 平均温度
result_eval_point(expressions=["T"], coords=[[0.05,0.025,0.01]])
result_eval_global(expressions=["Tb", "2*Tb"])            -> 全局表达式
result_eval_all_solutions(expressions=["T"])              -> 所有时间/参数点

# 绘图 / plots
plot_quick(expr="T", plot_type="surface3d", colortable="ThermalLight")
plot_quick(expr="u,v,w", plot_type="arrow_surface", title="Heat flux")
plot_export_image(plotgroup="pg1", path=".../T.png", width=1600, height=1200)

# 数据导出 / data export
result_export_data(expressions=["T","ht.ntflux"], filename=".../surface.csv")
export_model_file(path=".../heat_block.mph")
export_model_java(path=".../heat_block.java")

# 报告 / report
report_create(tag="rpt1", format="docx", title="Heat block report")
report_add_section(report="rpt1", section_type="Section", heading="Results")
report_add_content(report="rpt1", section="sec1", content_type="PlotGroup", noderef="pg1")
report_generate(report="rpt1", path=".../report.docx")
```

结果工具速查 / evaluation tool map：

| COMSOL 类型 | 工具/别名 |
|---|---|
| EvalGlobal | `result_eval_global` / `result_evaluate(eval_type="global")` |
| IntVolume/IntSurface/IntLine | `result_integrate(kind="volume"/"surface"/"line")` |
| AvVolume/AvSurface/AvLine | `result_average(kind=...)` |
| Max/Min Volume/Surface/Line | `result_minmax(kind=..., mode="both")` |
| StdDev* | `result_stddev(kind=...)` |
| Measure* | `result_measure(kind="volume"/"surface"/"line"/"distance")` |
| MassProperties | `result_mass_properties` |
| EvalPoint / Interp | `result_eval_point` / `result_eval_global` |
| Eval（全域节点） | `result_eval_volume` |
| CutPlane/CutLine 采样 | `dataset_create(type="CutPlane")` + `result_eval_surface` / `result_eval_line` |
| Data 导出 | `result_export_data`（CSV/TXT，带单位注释头） |

## 6. 示例 D：直接使用官方模型库 / Application library

官方 COMSOL 6.4 应用库共 **2,081 个模型**，已离线建立索引：

```json
// library_search(query="heat transfer", quick_only=true, limit=5)
{"ok": true, "count": 5, "models": [
  {"id": "Heat_Transfer_Module/Tutorials,_Conduction/heat_conduction_in_slab",
   "title": "Heat Conduction in a Slab", "physics": ["HeatTransfer"],
   "studies": ["Stationary"], "dimension": "3D", "time_s": 3.2, "size_mb": 1.1}]}

// library_load(id_or_path="Heat_Transfer_Module/Tutorials,_Conduction/heat_conduction_in_slab")
{"ok": true, "model": "heat_conduction_in_slab", "path": "...\\applications\\..."}

// library_run(id_or_path="...", quick_only=true)  # 加载+求解+保存到工作区
```

`library_categories` / `library_stats` 浏览模块与统计；`library_describe` 看
物理场、研究类型、文档与预计耗时。`quick_only=true`（默认）只返回预计
<60 s 的模型，适合交互式使用。

## 7. 与 AI Agent 配合的技巧 / Working with an AI agent

1. **先问能力**：让 agent 先调 `comsol_capabilities`（服务器/目录/会话状态），
   不确定流程时调 `docs_workflow(goal="laminar flow in a channel")`，它会给出
   有序的工具序列和指南名。
2. **先查类型**：`catalog_physics_interfaces` / `catalog_physics_features` /
   `catalog_geometry_features` / `catalog_mesh_features` / `catalog_study_features`
   返回 COMSOL 6.4 的合法类型字符串，避免无效类型。
3. **属性名用 live 内省**：`tree_properties(path)` / `phys_properties(...)` /
   `mat_properties(...)` 读取真实属性名，再 `tree_set_property` /
   `phys_set_property` 修改；拼错时错误信息会列出可用属性。
4. **实体选择**：`geom_entity_info` 查编号 → `selection_create` 建命名选择 →
   物理场/材料直接引用 `named="sel1"`，比硬编码编号更稳。
5. **长任务**：一律优先 `study_solve_async` + `job_status`/`job_wait`；
   `job_cancel` 是协作式取消（单个 COMSOL 求解不可打断），终极手段 `session_kill`。
6. **失败是结构化 JSON**：`{"ok": false, "code": "...", "message": "...",
   "hint": "..."}`；把 `hint` 当作下一步指令（例如提示改用哪个工具）。
7. **单位**：表达式必须带单位，如 `"400[K]"`、`"1e4[W/m^2]"`、`"range(0,0.1,1)"`；
   几何长度默认用模型单位（通常 m）。
8. **逃生舱口**：`tree_*` 能操作任何模型树节点；`java_eval` 可直接执行
   Java/Python API 代码（安全风险见 README）。优先用领域工具，最后才用逃生口；
   共享环境用 `COMSOL_MCP_ALLOW_EVAL=0` 或 `COMSOL_MCP_TOOL_DENY=java_eval` 关闭它，
   客户端上下文紧张时用 `COMSOL_MCP_TOOL_PROFILE=minimal`（166 个常用工具）。
9. **保存现场**：`model_save`、`model_snapshot`；批量实验前先保存基线模型。

DSH 中的提示词示例（工具会被自动调用，`mcp__comsol__` 前缀由客户端添加）：

```text
用 COMSOL 做一个 2D 微通道层流：通道 2 mm × 20 mm，水，入口速度 0.1 m/s，
出口压力 0，求解后给我速度场云图和沿中心线的压力曲线，存成 PNG 和 CSV。

加载 COMSOL 示例库里的 heat_conduction_in_slab，求解并导出一张温度云图。

把我的模型改成 q0 = 1e3、5e3、1e4 W/m^2 三个工况，输出每个工况的最高温度到 CSV。
```

## 8. 工作区与产物 / Workspace and artifacts

```
\\path\to\comsol-mcp\comsol_workspace\
├── artifacts\<model>\<timestamp>_<operation>\   # PNG/GIF/MP4/CSV/报告
├── models\                                      # 保存的 .mph
├── .scratch\                                    # 快照/临时文件
└── logs\comsol_mcp.log                          # 服务器日志
```

所有导出工具都返回**绝对路径**；图片工具返回 `size/width/height/valid`
等可供 agent 自检的字段。多模型并存时用 `model` 参数指定（默认当前模型）。

## 9. 环境变量 / Environment variables

| 变量 / Variable | 默认 / Default | 说明 |
|---|---|---|
| `COMSOL_MCP_COMSOL_ROOT` | 自动探测 | COMSOL 安装根目录，如 `C:\Program Files\COMSOL\COMSOL64` |
| `COMSOL_MCP_VERSION` | 最新安装 | 指定 COMSOL 版本，如 `6.4` |
| `COMSOL_MCP_CORES` | 0（全部） | 求解核数 |
| `COMSOL_MCP_SESSION_MODE` | `client-server` | `client-server`（独立 comsolmphserver）或 `stand-alone` |
| `COMSOL_MCP_SERVER_PORT` | 0（随机） | COMSOL server 端口 |
| `COMSOL_MCP_CONNECT_HOST` | `localhost` | 连接主机 |
| `COMSOL_MCP_AUTOSTART` | `1` | 第一次调用 COMSOL 工具时自动启动 |
| `COMSOL_MCP_KEEP_ALIVE` | `1` | MCP 退出后保留 COMSOL 进程 |
| `COMSOL_MCP_START_TIMEOUT` | 180 | 等待 COMSOL 启动秒数 |
| `COMSOL_MCP_SOLVE_TIMEOUT` | 0（无限制） | 同步求解超时 |
| `COMSOL_MCP_WORKDIR` | `<cwd>\comsol_workspace` | 工作区根目录 |
| `COMSOL_MCP_ARTIFACT_ROOT` / `MODEL_ROOT` | 工作区子目录 | 产物 / 模型目录 |
| `COMSOL_MCP_LOG_LEVEL` / `LOG_FILE` | `INFO` / `<workdir>\logs\...` | 日志 |
| `COMSOL_MCP_MAX_OUTPUT_ITEMS` | 400 | 返回列表上限（防止撑爆上下文） |
| `COMSOL_MCP_TOOL_PROFILE` | `full` | `full`（274 工具）/ `minimal`（166 工具，省上下文）/ `custom` |
| `COMSOL_MCP_TOOL_ALLOW` / `COMSOL_MCP_TOOL_DENY` | 空 | 逗号分隔的工具名/前缀白/黑名单，例如 `COMSOL_MCP_TOOL_DENY=java_eval` |
| `COMSOL_MCP_ALLOW_EVAL` | `1` | 设为 `0` 禁用 `java_eval`（共享环境推荐） |
| `COMSOL_MCP_DOC_ROOT` | 自动探测 | 离线 COMSOL HTML 文档根目录 |
| `COMSOL_MCP_FFMPEG` | 自动探测 | ffmpeg 路径（MP4） |
| `COMSOL_MCP_CONFIG` | 空 | JSON 配置文件路径（与 env 合并） |

也可以用一个 JSON 配置文件代替环境变量：

```json
{"workdir": "D:/comsol_workspace", "cores": 8, "session_mode": "client-server",
 "default_plot_dpi": 150, "animation_fps": 12}
```

然后设置 `COMSOL_MCP_CONFIG=C:\path\to\settings.json`。

## 10. 故障排查 / Troubleshooting

| 现象 | 原因与处理 |
|---|---|
| `COMSOL installation not found` | 设置 `COMSOL_MCP_COMSOL_ROOT=C:\Program Files\COMSOL\COMSOL64`（或实际安装路径）；`health_check` 可诊断。 |
| 启动时报 license 错误 | COMSOL 许可证服务不可达 / 全部模块未授权；先直接打开 COMSOL Desktop 验证许可证，再检查 `session_status` 返回的 `modules`。 |
| `JPype` / JVM 相关错误 | 确认 `jpype1` 与 Python 版本匹配（Python 3.13 → jpype1 ≥1.5），且没有同时加载多个 JVM；重启 MCP 服务器进程（不是 COMSOL）。 |
| 动画 MP4 失败 | 本机已安装 `imageio` + `imageio-ffmpeg`（自带 ffmpeg 7.1，MP4 直接可用）；如缺失则 `pip install imageio imageio-ffmpeg`；`media_tools_status` 查看状态，失败会回退 GIF。 |
| 模型树里中文字段名 | COMSOL 按 Windows 语言本地化显示标签；**tag/类型名仍是英文**，工具按 tag 寻址，因此正常工作。 |
| 图/动画中文乱码 | 导出图片里的中文标题依赖 COMSOL 字体；建议图表标题用英文，或用 `anim_add_title` 叠字（Pillow）。 |
| 调用超时/无响应 | 长求解改用 `study_solve_async` + `job_status`；确认 COMSOL 没有卡死（`session_status`），必要时 `session_restart` / `session_kill`。 |
| 端口被占用 / 已有客户端 | COMSOL server 只允许一个客户端：不要同时运行两个驱动 COMSOL 的进程；用 `session_connect(port=...)` 复用已有 server 或设置固定 `COMSOL_MCP_SERVER_PORT`。 |
| 客户端看不到工具 | 检查 MCP 客户端配置的 `command`/`PYTHONPATH`；用 `python -m comsol_mcp --check` 先验证；重启客户端。DSH 见 [`DSH_INTEGRATION.md`](DSH_INTEGRATION.md)。 |

## 11. 最佳实践清单 / Best-practice checklist

- [ ] 建模前先 `session_status`，未连接则 `session_start`；结束时如需释放资源
      用 `session_stop`（或保留 COMSOL 供下次复用）。
- [ ] 参数集中在 `parameter_set`，不要把数值散落在几何/物理场表达式里。
- [ ] 用 `catalog_*` 查合法类型、用 `tree_properties`/`phys_properties` 查属性名。
- [ ] 实体选择用 `geom_entity_info` + `selection_create`，避免手写编号。
- [ ] 长求解用异步 job；每次求解后检查 `warnings`/`errors` 与 `solution_stats`。
- [ ] 产物用绝对路径保存到工作区；报告/图片/动画在返回的 `valid` 字段上自检。
- [ ] 大改动前 `model_snapshot` 或 `model_save`；批量实验结束存 `.mph`。
- [ ] 只用可信 agent 调用 `java_eval`；共享会话中限制其使用。
