# 现有 COMSOL MCP 调研与本项目定位（Competitive Analysis）

> 结论先行：截至 2026-12，公开的 COMSOL MCP 项目在"能跑通一次简单仿真"层面可用，
> 但在**建模深度、结果/动画全流程、类型覆盖度、稳定性与工程化**上均存在明显缺口。
> 因此本项目**没有基于现有项目二次开发**，而是独立构建了一套覆盖 COMSOL 全工作流的
> MCP 服务器（保留并吸收了社区项目验证过的 MPh + clientapi 技术路线与踩坑经验）。

## 1. 调研的现有项目（GitHub）

| 项目 | 规模/形态 | 主要能力 | 明显缺口 |
|---|---|---|---|
| [wjc9011/COMSOL_Multiphysics_MCP](https://github.com/wjc9011/COMSOL_Multiphysics_MCP) | 100+ 工具，MPh + `src/tools/*`，配套 Neurocomputing 论文 | 会话/模型/参数、少量几何(block/cylinder/sphere)、少量物理场、网格、同步/异步求解、结果求值、PDF 知识库 | 几何仅基础图元；物理场硬编码少数接口；**无可用的图像导出（其 README 把 Visualization Export 列为 Next Steps）**；无动画；属性名硬编码易错；无类型目录；集成测试未完成 |
| [garbage-enzyme/COMSOL_Multiphysics_MCP_6_4_Calibrated](https://github.com/garbage-enzyme/COMSOL_Multiphysics_MCP_6_4_Calibrated) | 上游 fork，极端工程化（安全 lease、证据链、durable jobs） | 面向 COMSOL 6.4 的**窄而稳**接口：会话/模型检查、单点求解、部分声学/PDE、可行任务队列、DSH bridge | 刻意收窄（profiles 默认 core，构造面很小）；面向超表面/波光学研究；无完整几何/材料/网格/绘图/动画；学习与使用成本高 |
| [Zhangyoupeng1996/Codex_MCP_Comsol](https://github.com/Zhangyoupeng1996/Codex_MCP_Comsol) | wjc9011 的衍生物 | 同上 + COMSOL Server 启动脚本、压电悬臂梁示例 | 同上游缺口，无本质增强 |
| [Suzy-Sa/COMSOL-Multiphysics-MCP](https://github.com/Suzy-Sa/COMSOL-Multiphysics-MCP) | wjc9011 变体 | 同上 + 安装/平台排错文档 | 同上 |
| [juijunnarkar/COMSOL_Multiphysics_MCP](https://github.com/juijunnarkar/COMSOL_Multiphysics_MCP) | 新出现的 "physics-aware" 项目（GPL-3.0） | 物理感知的工具封装 | 新项目、覆盖度与稳定性未经验证；GPL 许可对商业集成有限制 |
| CAE-Agent-Hub 等 MCP 集合中的 COMSOL 子目录 | 社区示例 | `mph_session.py` 等会话封装 | 仅会话层示例 |

技术路线共识（所有项目都遇到）：
1. **MPh (Python, JPype) + COMSOL Java API** 是唯一实用的开源自动化路线；需要 COMSOL 许可证。
2. client–server 模式下 `model.java` 实际是 `com.comsol.clientapi.impl.ModelClient`，
   与直连 `com.comsol.model.Model` 存在差异：JPype 重载歧义、`tags()`/`feature()` 访问、
   实体维度、逐格式导出属性名（`pngfilename` 而非 `filename`）等，社区项目普遍踩坑。
3. 一个 COMSOL server 进程同一时刻只接受一个 MCP/客户端连接（`-multi on` 也不改变），
   并行使用必须各自启动独立 server——本项目把这写进了测试框架与文档。

## 2. 本项目的差异（为什么独立重做）

| 维度 | 现有项目 | 本项目 |
|---|---|---|
| 工具规模 | 80~110 | **274**（full profile；另提供 minimal 166 工具档） |
| 几何 | 3~16 个基础操作 | **30 个 geom_* 工具**：35/84/97 个 1D/2D/3D 特征全部可建（primitive/boolean/transform/extrude/revolve/sweep/loft/thicken/midsurface/workplane/fillet/chamfer/import/export/selection/measure/reorder…） |
| 类型发现 | 硬编码少量类型 | **内置 COMSOL 官方类型目录**（从 `data/completion/*.xml` 提取）：932 个物理接口、7343 个物理特征、97 个几何特征、51 个网格特征、81 个求解/研究特征、64 种数据集、33 种派生值、8 种导出、22 种函数…… 通过 `catalog_*` 工具 + 通用 `tree_*` 节点编辑覆盖"未知类型" |
| 物理场 | 4~7 个接口 | 26 个 phys_*/multiphysics_* 工具，实测 8 个接口 + 4 个耦合；BC 别名映射（temperature/heat_flux/convection/radiation/inlet/outlet/fixed/ground/…），错误提示给出可用属性与近似类型 |
| 材料 | 手工属性 | **材料库全量目录**（从 COMSOL 材料库 .mph 离线解析）+ 库材料加载/属性读取/手工材料/选择域赋值 |
| 求解 | station/transient 有限 | **34 个 study/solver/solution 工具**：全部 67 种研究步类型可选，参数扫描/特征频率/频域/灵敏度/优化入口，异步 job + 取消 + 求解日志 |
| 结果 | 少数求值 | **21 个 result_* 工具**：全局/点/线/面/体积积分、平均、极值、质量属性、CutPlane/CutLine 数据集、表格、多解/多时间点、复数、CSV 导出 |
| 绘图/图像 | 基本没有 | **13 个 plot_* 工具**：1D/2D/3D/Polar/Smith 绘图组，Surface/Volume/Slice/Isosurface/Contour/Arrow/Streamline/LineGraph/PointGraph/Deform/Height/Filter/Transparency，PNG/JPEG/BMP/EPS/GLTF 导出（实测 72 项断言） |
| 动画 | 无 | **12 个 anim_* + 4 个 media_* + 2 个 visual_* 工具**：COMSOL 原生 GIF/AVI/WebM、图像序列、逐帧自定义管线、GIF/MP4 合成、首帧预览/胶片条多帧预览（MCP image content） |
| 导出/报告 | 少数 | 网格 STL/Nastran/mphtxt、几何 STL/STEP/IGES、Model Java 源码导出（`model.save(path,"java")` 实测可用）、Touchstone/Plot 导出、**HTML/DOCX 报告生成** |
| 知识/示例 | PDF 检索（需外部模型） | **13 篇内置指南 + 离线 COMSOL 帮助全文检索（5,925 篇文档）+ 2,081 个官方应用库模型浏览器**（搜索/描述/加载/一键求解），并含 41 个精选测试模型 |
| 稳定性 | 各有问题 | 单线程串行 COMSOL 访问、独立 server 进程、会话重启/重连、`session_kill` 恢复、结构化错误 + 求解建议、无模型残留；限流与 artifact 管理 |
| 测试 | 少量/未完成 | 每域 live 测试 + MCP 协议级 e2e + 稳健性测试；真实 COMSOL 6.4 上累计 **1000+ 条断言**（各域报告见 `docs/progress/`，汇总见 `docs/TEST_REPORT.md`） |

## 3. 保留的社区经验（致敬）

* 采用 MPh 1.4 + JPype 1.8 + `clientapi` 的实现路线（社区与 MPh 文档验证）。
* 采纳 `garbage-enzyme` fork 揭示的 clientapi 兼容性要点（`tags()` 迭代、`feature().size()`、
  `physics().create(tag,type,geom)`、`model.java.save(path)`、参数化扫描属性等）。
* COMSOL 6.4 兼容性以本项目真实环境（6.4.0.293，全模块许可证）实测为准。

## 4. 许可与合规

* 本项目 MIT 许可。COMSOL、其模型库、文档、商标归 COMSOL AB 所有；本项目仅通过本地
  安装的 COMSOL 与其 Java API 交互，不分发 COMSOL 软件或其模型数据（索引文件仅含路径
  与元数据）。
