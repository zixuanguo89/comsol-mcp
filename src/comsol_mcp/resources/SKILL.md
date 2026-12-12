---
name: comsol-compact
description: 使用 COMSOL MCP 的 run_steps 接口进行有限元建模、接管服务器模型、求解、验证和导出。仅在提供该接口时使用。
---
用 COMSOL 6.x 建模时默认自动启动。已知参数直接 run_steps，陌生操作用 discover(names=[...]) 一次查签名，按需 detail。不要先列全目录。
示例 {"steps":[{"tool":"model_create","args":{"dimension":3}},{"tool":"geom_primitive","args":{"kind":"Block","size":["1[cm]","2[cm]","3[cm]"]}},{"tool":"geom_build"},{"tool":"geom_stats"}]}
按决策点分批。先核对几何实体再指定边界。参数带单位。mat_create → phys_add → phys_add_bc → mesh_create_sequence → mesh_build → study_stationary（默认求解）→ result_eval_point → model_save。长期任务用 study_solve_async、job_wait。检查量纲、守恒或解析解。
仅对关键中间值设 show=true。大结果用 fetch_result(page,offset) 或导出文件。invalid 表示未执行，failed 后检查部分修改，只补未完成步骤。
接入已有服务器用 session_connect(port)，按返回列表 model_set_current；手工修改后 model_list 刷新。model_open_gui 仅打开文件副本。修改已有模型前 model_snapshot，另存新路径，勿关闭外部会话。
