# COMSOL 精简模式

在本项目根目录双击 Enable-Compact.cmd，看到 Compact enabled 后重新连接 Codex 中的 COMSOL MCP。脚本需要 Python 3.11+，使用原配置里的解释器做注册测试。它在原配置旁备份文件，只调整 COMSOL 环境中的 PYTHONPATH、工具模式及未设置的自动快照选项，保留工作目录和 java_eval 禁用设置。若需回退，运行以下命令。配置发生其他改动后脚本会拒绝覆盖。

```powershell
python scripts/use_compact.py --restore
```

也可以直接在启动环境设置 COMSOL_MCP_TOOL_PROFILE=compact。原有 full、minimal、custom 和直接调用老工具名的脚本继续沿用旧配置。compact 允许调用完整目录中符合 TOOL_ALLOW 和 TOOL_DENY 的操作，范围通常大于 minimal。项目提供的 Codex 模板禁用 java_eval。批处理内的单个操作不会各自触发一次客户端审批，请核对整批参数。只在可信本地环境中使用。

## 操作

- discover 用 names 一次查询多个签名，或用 query 搜索英文关键词。detail=true 返回完整参数定义。
- run_steps 串行执行 1 到 48 步。check_only=true 仅检查工具名、字段和参数类型，不验证物理正确性。只有末步、标记 show 的步骤以及保存、快照和异步求解等重要结果默认返回。
- fetch_result 以 page 和 offset 分页读 JSON。进程内保留最近 16 份，合计上限 1600 万字符。超过单份上限时改用文件导出。重连会丢失缓存。
- visual_view_image 和 visual_view_animation 直接预览文件。

以下示例先建立几何并查询顶面。拿到实体编号后再设置边界并求解，完整两批示例见 tests/live/e2e_compact.py。

```json
{"steps":[
  {"tool":"model_create","args":{"dimension":3}},
  {"tool":"geom_primitive","args":{"kind":"Block","size":["0.1[m]","0.05[m]","0.02[m]"]}},
  {"tool":"geom_build"},
  {"tool":"geom_entity_info","args":{"entity_dim":2,"filter_bbox":[null,null,null,null,0.02,0.02],"tol":1e-6}}
]}
```

invalid 从 1 计数，整批尚未执行。failed 表示运行中断，已完成步骤保留，失败步骤可能部分生效。先核对模型再续跑。COMSOL_MCP_SNAPSHOT_BEFORE_MUTATE=1 会在 compact 中的 *_remove、geom_delete_feature 和 solution_clear 操作前保存快照，备份失败则停止。其他覆盖修改需主动 model_snapshot。不会自动回滚。

## 连接已有模型

在新连接第一次建模前调用 session_connect，传入正在运行的 COMSOL Multiphysics Server 端口。仅能接管该客户端可见的模型。用 model_set_current 选定目标，人工修改后用 model_list 刷新。切换服务器前先保存。model_open_gui 打开磁盘文件，不能保证与内存实时双向同步。

## 验证

```powershell
$env:PYTHONPATH = "src"
$env:COMSOL_MCP_TOOL_DENY = "java_eval"
python scripts/measure_tools.py
python -m pytest tests/unit
python tests/live/e2e_compact.py
```

最后一项需要可用的 COMSOL 许可。测试使用独立服务，按几何位置选边界，验证稳态导热中心温度 295.15 K，最后关闭测试服务。清单字节数只反映序列化体积，实际费用取决于客户端的按需加载、缓存策略和模型推理量。
