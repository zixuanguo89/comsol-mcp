# COMSOL MCP 工具参考 / Tool Reference

> 自动生成 / generated: 2026-12-09 15:26:53 +0800
> 工具总数 / total tools: **275**
> 生成器 / generator: `python scripts/gen_tool_reference.py`
> 机器可读 / JSON: [`tool_reference.json`](tool_reference.json)

所有工具均为同步调用，返回紧凑 JSON 字符串（`ok:true/false`，耗时 `elapsed_ms`）。参数名后带 `*` 为必填；`None` 表示可省略。

All tools are synchronous and return a compact JSON string (`ok: true/false` plus `elapsed_ms`). `*` marks a required argument.

**用法 / Usage**：每个工具对应一次 MCP `tools/call`。在 DSH / Claude 等客户端中工具名带服务器前缀，例如 `mcp__comsol__geom_primitive`；参数按下方“主要参数”传入。成功返回 `{"ok": true, ...}`，失败返回 `{"ok": false, "code": ..., "message": ..., "hint": ...}`——把 `hint` 当作下一步提示。典型调用：

```json
{"name": "geom_primitive", "arguments": {"kind": "Block", "size": ["0.1", "0.05", "0.02"], "tag": "blk1"}}
```

Tip: call `comsol_capabilities` first, and `docs_workflow(goal=...)` when unsure about a modelling sequence.

## 领域总览 / Domains

| # | 领域 / Domain | 工具数 / Tools | 代表工具 / Examples |
|---|---|---:|---|
| 1 | 会话与模型 Session & model | 22 | `comsol_capabilities`, `health_check`, `model_clone`, `model_create` … |
| 2 | 参数、变量、函数与选择 Parameters & selections | 15 | `function_create`, `function_list`, `function_remove`, `parameter_descriptions` … |
| 3 | 几何 Geometry | 30 | `geom_add`, `geom_bbox`, `geom_boolean`, `geom_build` … |
| 4 | 材料 Materials | 14 | `mat_add`, `mat_assign`, `mat_create`, `mat_get_selection` … |
| 5 | 物理场 Physics | 19 | `phys_add`, `phys_add_bc`, `phys_add_feature`, `phys_feature_types` … |
| 6 | 多物理场 Multiphysics | 7 | `multiphysics_add`, `multiphysics_add_feature`, `multiphysics_get_features`, `multiphysics_list` … |
| 7 | 网格 Mesh | 22 | `mesh_add_feature`, `mesh_auto_size`, `mesh_boundary_layers`, `mesh_build` … |
| 8 | 求解 Study & solver | 34 | `solution_info`, `solution_list`, `solution_remove`, `solution_select` … |
| 9 | 结果 Results | 27 | `dataset_create`, `dataset_info`, `dataset_list`, `dataset_remove` … |
| 10 | 绘图与可视化 Plots & visualization | 16 | `plot_add_feature`, `plot_attach_dataset`, `plot_export_image`, `plot_export_plot_data` … |
| 11 | 动画与媒体 Animation & media | 16 | `anim_add_title`, `anim_combine`, `anim_convert`, `anim_create` … |
| 12 | 导出 Export | 9 | `export_geometry`, `export_list`, `export_mesh`, `export_model_file` … |
| 13 | 报告 Report | 5 | `report_add_content`, `report_add_section`, `report_create`, `report_generate` … |
| 14 | 知识库 Knowledge | 4 | `docs_get`, `docs_list`, `docs_search`, `docs_workflow` |
| 15 | 模型库 Model library | 7 | `library_categories`, `library_describe`, `library_list`, `library_load` … |
| 16 | 通用模型树 Model tree | 16 | `tree_children`, `tree_create`, `tree_dump`, `tree_find` … |
| 17 | 后台任务 Jobs | 4 | `job_cancel`, `job_list`, `job_status`, `job_wait` |
| 18 | 类型目录 Type catalogs | 7 | `catalog_geometry_features`, `catalog_mesh_features`, `catalog_physics_features`, `catalog_physics_interfaces` … |
| 19 | 原生 Java 通道 Escape hatch | 1 | `java_eval` |

## 1. 会话与模型 Session & model

共 22 个工具 / 22 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `comsol_capabilities` | Server capabilities: session state, licensed modules, catalogs, settings. | — |
| `health_check` | Check Python packages, COMSOL installation, license and workspace readiness. | — |
| `model_clone` | Clone a model under a new name (saved/loaded through a temporary file). | `model: str\|None`=None `new_name: str\|None`=None |
| `model_create` | Create a new empty COMSOL model with a component and a geometry sequence. | `name: str\|None`=None `dimension: int`=3 `component: str`="comp1" `geometry: str`="geom1" `axisymmetric: bool`=false |
| `model_describe` | Describe a model: components, physics, materials, meshes, studies, results. | `model: str\|None`=None |
| `model_list` | List all models currently loaded in COMSOL and mark the current one. | — |
| `model_load` | Load a .mph model file into COMSOL. | `path*: str` `name: str\|None`=None |
| `model_open_gui` | Open a model in the COMSOL Desktop GUI (interactive inspection/editing). | `model: str\|None`=None `path: str\|None`=None |
| `model_parameters_dump` | Return all model parameters as {name: expression} plus evaluated values. | `model: str\|None`=None |
| `model_problems` | List model problems/warnings reported by COMSOL (physics, mesh, solver). | `model: str\|None`=None |
| `model_remove` | Remove a model from COMSOL memory (does not delete files on disk). | `model: str\|None`=None |
| `model_rename` | Rename a loaded model. | `model: str\|None`=None `new_name: str`="" |
| `model_save` | Save a model to an .mph file. | `model: str\|None`=None `path: str\|None`=None `versioned: bool`=false `tag: str\|None`=None |
| `model_set_current` | Select the current model (used by tools that omit the ``model`` argument). | `model: str\|None`=None |
| `model_snapshot` | Save an internal snapshot of a model (used before risky changes). | `model: str\|None`=None `tag: str\|None`=None |
| `server_info` | Return server version, settings paths and workspace layout. | — |
| `session_connect` | Connect to an already running COMSOL server (``comsolmphserver``). | `port*: int` `host: str\|None`=None |
| `session_kill` | Force-kill the managed COMSOL server process (escape hatch). | — |
| `session_restart` | Restart the COMSOL server process and reconnect (recovery / clean state). | `cores: int\|None`=None `version: str\|None`=None |
| `session_start` | Start COMSOL and connect (client-server mode by default). | `cores: int\|None`=None `version: str\|None`=None `port: int\|None`=None `standalone: bool`=false |
| `session_status` | Return COMSOL session state, version, licensed modules and loaded models. | — |
| `session_stop` | Disconnect the client and shut down the managed COMSOL server. | — |

## 2. 参数、变量、函数与选择 Parameters & selections

共 15 个工具 / 15 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `function_create` | Create a global function (analytic, interpolation, step, ramp, ...). | `name*: str` `function_type: str`="Analytic" `expression: str\|None`=None `args: str\|None`=None `filename: str\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `function_list` | List global functions with their types and expressions. | `model: str\|None`=None |
| `function_remove` | Remove a global function by tag/name. | `name*: str` `model: str\|None`=None |
| `parameter_descriptions` | Return the description text of every parameter. | `model: str\|None`=None |
| `parameter_get` | Get a global parameter expression (or its evaluated numeric value). | `name*: str` `evaluate: bool`=false `model: str\|None`=None |
| `parameter_list` | List all global parameters as a name鈫抏xpression mapping. | `evaluate: bool`=false `model: str\|None`=None |
| `parameter_remove` | Remove one or more global parameters. | `names*: list[str]` `model: str\|None`=None |
| `parameter_set` | Define or update global model parameters. | `values*: dict` `descriptions: object\|None`=None `model: str\|None`=None |
| `selection_create` | Create a named selection on a component (usable by any physics feature). | `name*: str` `entity_dim*: int` `geometry: str`="geom1" `kind: str`="Explicit" `entities: list[int]\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `selection_get` | Show the entities contained in a named selection. | `name*: str` `model: str\|None`=None |
| `selection_list` | List named selections of every component. | `model: str\|None`=None |
| `selection_remove` | Remove a named selection. | `name*: str` `model: str\|None`=None |
| `variable_list` | List global variables. | `model: str\|None`=None |
| `variable_remove` | Remove a global variable. | `name*: str` `model: str\|None`=None |
| `variable_set` | Define a global variable expression (``name = expression``). | `name*: str` `expression*: str` `selection: list[int]\|None`=None `model: str\|None`=None |

## 3. 几何 Geometry

共 30 个工具 / 30 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `geom_add` | Create any geometry feature (type from the geometry catalog). | `feature_type*: str` `tag: str\|None`=None `label: str\|None`=None `properties: dict\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_bbox` | Return the bounding box of the geometry (or of selected objects). | `geometry: str`="geom1" `objects: list[str]\|None`=None `model: str\|None`=None |
| `geom_boolean` | Combine geometric objects with a Boolean operation. | `operation*: str` `input: list[str]\|None`=None `subtract: list[str]\|None`=None `formula: str\|None`=None `keep: bool\|None`=None `intbnd: bool\|None`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_build` | Build a geometry sequence (all features or up to one feature). | `geometry: str`="geom1" `upto: str\|None`=None `model: str\|None`=None |
| `geom_chamfer` | Bevel corners/edges with a chamfer (2D vertices or 3D edges). | `entities: any`=None `objects: list[str]\|None`=None `distance: any`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_create` | Create a new geometry sequence for a component. | `geometry: str`="geom1" `component: str\|None`=None `dimension: any`=3 `axisymmetric: bool`=false `model: str\|None`=None |
| `geom_delete_feature` | Delete a feature from a geometry sequence. | `tag*: str` `geometry: str`="geom1" `model: str\|None`=None |
| `geom_entity_info` | Enumerate geometry entities with bbox, center and measure (area/volume/length). | `entity_dim: int`=2 `filter_bbox: list[any]\|None`=None `condition: str`="inside" `tol: float`=1e-09 `limit: int`=100 `geometry: str`="geom1" `model: str\|None`=None |
| `geom_export` | Export geometry objects to a CAD/mesh file (STL, STEP, IGES, DXF, ACIS...). | `export_type: str`="stl" `path: str\|None`=None `objects: list[str]\|None`=None `geometry: str`="geom1" `model: str\|None`=None |
| `geom_extrude` | Extrude 2D work-plane objects (or planar faces) into 3D. | `distance: any`=1.0 `input_objects: list[str]\|None`=None `scale: any`=None `twist: any`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_fillet` | Round corners/edges with a fillet (2D vertices or 3D edges). | `entities: any`=None `objects: list[str]\|None`=None `radius: any`=0.1 `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_get_properties` | Return all properties of a geometry feature (with value types). | `tag*: str` `include_allowed: bool`=false `geometry: str`="geom1" `model: str\|None`=None |
| `geom_import` | Import a CAD or mesh file into the geometry sequence (STEP/IGES/DXF/STL...). | `filename*: str` `tag: str\|None`=None `label: str\|None`=None `properties: dict\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_list` | List the geometry sequences of all components with their settings. | `model: str\|None`=None |
| `geom_loft` | Loft between a list of profile faces/edges/points. | `profiles: list[str]\|None`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_measure` | Measure volume/area/length/bbox of selected entities on the finalized geometry. | `entity_dim: int`=3 `entities: list[int]\|None`=None `geometry: str`="geom1" `model: str\|None`=None |
| `geom_midsurface` | Extract the midsurface of thin solid objects (3D). | `objects: list[str]\|None`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_primitive` | Create a primitive geometry object with ergonomic aliases. | `kind*: str` `size: any`=None `pos: any`=None `r: any`=None `h: any`=None `axis: any`=None `rot: any`=None `rmin: any`=None `rmaj: any`=None `semiaxes: any`=None `turns: any`=None `points: any`=None `connames: any`=None `properties: dict\|None`=None … (+6) |
| `geom_rename_feature` | Change a feature's display label and/or its tag. | `tag*: str` `label: str\|None`=None `new_tag: str\|None`=None `geometry: str`="geom1" `model: str\|None`=None |
| `geom_reorder_feature` | Move a feature to a new position in the geometry build order. | `tag*: str` `index*: int` `geometry: str`="geom1" `model: str\|None`=None |
| `geom_revolve` | Revolve 2D work-plane objects into 3D. | `angle: float`=360.0 `input_objects: list[str]\|None`=None `pos: any`=None `axis: any`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_run_feature` | Build the geometry up to and including one feature. | `tag*: str` `geometry: str`="geom1" `model: str\|None`=None |
| `geom_selection_actions` | Create a geometry-sequence selection feature and return matched entity numbers. | `selection_type*: str` `tag: str\|None`=None `entity_dim: int`=2 `entities: object\|None`=None `xmin: any`=None `xmax: any`=None `ymin: any`=None `ymax: any`=None `zmin: any`=None `zmax: any`=None `condition: str\|None`=None `pos: any`=None `r: any`=None `axis: any`=None … (+11) |
| `geom_set_properties` | Set properties on a geometry feature (expressions may include units). | `tag*: str` `properties*: dict` `build: bool`=false `geometry: str`="geom1" `model: str\|None`=None |
| `geom_stats` | Summarize a geometry: space dimension, entity counts, bbox, objects. | `geometry: str`="geom1" `model: str\|None`=None |
| `geom_sweep` | Sweep faces/edges/points along a spine curve. | `entities: any`=None `entity_dim: int`=2 `spine: any`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |
| `geom_thicken` | Thicken surfaces/boundaries into a solid shell (3D) or 2D thicken. | `objects: list[str]\|None`=None `entities: any`=None `entity_dim: int\|None`=None `thickness: any`=None `offset: str\|None`=None `upthick: any`=None `downthick: any`=None `keep: bool\|None`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None … (+1) |
| `geom_transform` | Move, copy, rotate, scale, mirror, array or rigidly transform objects. | `operation*: str` `objects: list[str]\|None`=None `displ: any`=None `pos: any`=None `axis: any`=None `rot: any`=None `factor: any`=None `size: any`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None … (+1) |
| `geom_validate` | Check a geometry sequence for problems (optionally rebuild first). | `geometry: str`="geom1" `build: bool`=false `model: str\|None`=None |
| `geom_workplane` | Create a work plane (and optionally 2D features inside it). | `quickplane: str`="xy" `quickx: any`=None `quicky: any`=None `quickz: any`=None `planetype: str\|None`=None `features: list[dict]\|None`=None `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `build: bool`=true `geometry: str`="geom1" `component: str\|None`=None `model: str\|None`=None |

## 4. 材料 Materials

共 14 个工具 / 14 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `mat_add` | Add (copy) a material from a COMSOL material library to a component. | `name*: str` `library: str\|None`=None `component: str`="comp1" `selection: list[int]\|None`=None `named: str\|None`=None `all_domains: bool`=false `unlink: bool`=true `label: str\|None`=None `tag: str\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `mat_assign` | Assign a material to domains (explicit numbers, named selection or all). | `tag*: str` `entities: list[int]\|None`=None `named: str\|None`=None `all_domains: bool`=false `component: str`="comp1" `model: str\|None`=None |
| `mat_create` | Create a manual material with explicit properties (no library needed). | `name*: str` `properties: dict\|None`=None `groups: dict\|None`=None `material_type: str`="Common" `component: str`="comp1" `selection: list[int]\|None`=None `named: str\|None`=None `all_domains: bool`=false `tag: str\|None`=None `label: str\|None`=None `model: str\|None`=None |
| `mat_get_selection` | Read the domain selection of a material. | `tag*: str` `component: str`="comp1" `model: str\|None`=None |
| `mat_import_xml` | Import materials from a COMSOL material XML file (.xml) into the model. | `path*: str` `tags: list[str]\|None`=None `component: str`="comp1" `model: str\|None`=None |
| `mat_library_categories` | List material-library categories (GUI folders) with material counts. | `library: str\|None`=None `limit: int`=500 |
| `mat_library_info` | Show full offline catalog data for one library material. | `name*: str` `library: str\|None`=None |
| `mat_library_list` | List material libraries, or the materials of one library. | `library: str\|None`=None `category: str\|None`=None `query: str\|None`=None `limit: int`=100 `offset: int`=0 |
| `mat_library_search` | Search COMSOL material libraries by name/tag/category. | `query*: str` `library: str\|None`=None `category: str\|None`=None `property: str\|None`=None `limit: int`=30 |
| `mat_list` | List the materials of a component (and optionally global materials). | `component: str`="comp1" `include_global: bool`=true `model: str\|None`=None |
| `mat_properties` | Read all property groups and property values of a material. | `tag*: str` `component: str`="comp1" `group: str\|None`=None `include_descriptions: bool`=true `model: str\|None`=None |
| `mat_remove` | Remove a material from a component (or from global definitions). | `tag*: str` `component: str`="comp1" `model: str\|None`=None |
| `mat_rename` | Rename a material's display label and/or change its tag. | `tag*: str` `label: str\|None`=None `new_tag: str\|None`=None `component: str`="comp1" `model: str\|None`=None |
| `mat_set_property` | Set one material property (a COMSOL expression with units). | `tag*: str` `property*: str` `value*: any` `group: str`="def" `index: int\|None`=None `component: str`="comp1" `model: str\|None`=None |

## 5. 物理场 Physics

共 19 个工具 / 19 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `phys_add` | Add a physics interface or multiphysics interface to a component. | `type*: str` `tag: str\|None`=None `label: str\|None`=None `geom: str\|None`=None `component: str\|None`=None `extra_dims: list[str]\|None`=None `model: str\|None`=None |
| `phys_add_bc` | Create a boundary/domain condition through a friendly alias. | `interface*: str` `bc*: str` `selection: any`=None `named_selection: str\|None`=None `all_entities: bool`=false `properties: dict\|None`=None `tag: str\|None`=None `label: str\|None`=None `entity_dim: int\|None`=None `model: str\|None`=None |
| `phys_add_feature` | Create a physics feature (boundary condition, domain setting, ...). | `interface*: str` `feature_type*: str` `tag: str\|None`=None `label: str\|None`=None `entity_dim: int\|None`=None `selection: any`=None `named_selection: str\|None`=None `all_entities: bool`=false `properties: dict\|None`=None `parent: str\|None`=None `model: str\|None`=None |
| `phys_feature_types` | List the feature types COMSOL allows inside a physics interface. | `interface*: str` `dimension: any`=None `query: str\|None`=None `limit: int`=500 |
| `phys_features` | Return the nested feature tree of a physics interface. | `interface*: str` `include_properties: bool`=false `model: str\|None`=None |
| `phys_get_selection` | Show the entity dimension and selected entities of a physics feature. | `interface*: str` `feature*: str` `model: str\|None`=None |
| `phys_info` | Show one physics interface: type, label, geometry, dimension, features, dependent-variable fields, interface-level property groups and BC aliases. | `interface*: str` `model: str\|None`=None |
| `phys_interface_properties` | List interface-level property groups and their properties. | `interface*: str` `include_values: bool`=true `model: str\|None`=None |
| `phys_interfaces_catalog` | Search the catalog of physics interface types available in COMSOL 6.4. | `dimension: any`=None `query: str\|None`=None `limit: int`=200 |
| `phys_list` | List every physics interface in the model. | `model: str\|None`=None |
| `phys_list_features` | Return a flat list of all physics features (including sub-features). | `interface*: str` `include_properties: bool`=false `model: str\|None`=None |
| `phys_properties` | Return all properties of a physics feature (values bounded). | `interface*: str` `feature*: str` `model: str\|None`=None |
| `phys_remove` | Remove a physics interface (and all its features) from the model. | `interface*: str` `model: str\|None`=None |
| `phys_remove_feature` | Remove a physics feature (COMSOL default/required features cannot be removed). | `interface*: str` `feature*: str` `model: str\|None`=None |
| `phys_rename` | Rename a physics interface (display label and/or programmatic tag). | `interface*: str` `new_label: str\|None`=None `new_tag: str\|None`=None `model: str\|None`=None |
| `phys_set_interface_property` | Set one interface-level property (inside a Physics.prop() group). | `interface*: str` `name*: str` `value*: any` `group: str\|None`=None `model: str\|None`=None |
| `phys_set_property` | Set one property on a physics feature (e.g. T0 of a temperature BC). | `interface*: str` `feature*: str` `name*: str` `value*: any` `model: str\|None`=None |
| `phys_set_selection` | Assign entities (or a named selection / all entities) to a feature. | `interface*: str` `feature*: str` `entities: any`=None `named: str\|None`=None `all_entities: bool`=false `model: str\|None`=None |
| `phys_toggle_feature` | Enable/disable a physics feature (None = flip its current state). | `interface*: str` `feature*: str` `active: bool\|None`=None `model: str\|None`=None |

## 6. 多物理场 Multiphysics

共 7 个工具 / 7 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `multiphysics_add` | Add a multiphysics coupling between existing physics interfaces. | `type*: str` `tag: str\|None`=None `label: str\|None`=None `geom: str\|None`=None `entity_dim: int\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `multiphysics_add_feature` | Create a sub-feature inside a multiphysics coupling. | `coupling*: str` `feature_type*: str` `tag: str\|None`=None `label: str\|None`=None `entity_dim: int\|None`=None `model: str\|None`=None |
| `multiphysics_get_features` | List multiphysics couplings with their sub-features. | `coupling: str\|None`=None `include_properties: bool`=false `model: str\|None`=None |
| `multiphysics_list` | List multiphysics couplings (e.g. ThermalExpansion, NonIsothermalFlow). | `model: str\|None`=None |
| `multiphysics_properties` | Return all properties of a multiphysics coupling (values bounded). | `coupling*: str` `model: str\|None`=None |
| `multiphysics_remove` | Remove a multiphysics coupling. | `coupling*: str` `model: str\|None`=None |
| `multiphysics_set_property` | Set one property on a multiphysics coupling. | `coupling*: str` `name*: str` `value*: any` `model: str\|None`=None |

## 7. 网格 Mesh

共 22 个工具 / 22 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `mesh_add_feature` | Create a mesh feature of any COMSOL type (generic escape hatch). | `feature_type*: str` `mesh: str\|None`=None `tag: str\|None`=None `properties: dict\|None`=None `selection: list[int]\|None`=None `named: str\|None`=None `all_entities: bool`=false `entity_dim: int\|None`=None `parent: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_auto_size` | Use a COMSOL predefined mesh size (1 = extremely fine ... 9 = extremely coarse). | `size: int`=5 `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_boundary_layers` | Add boundary layers (prism elements) on selected boundaries. | `layers: int`=3 `stretching: float`=1.2 `thickness: str\|None`=None `thickness_type: str`="first" `domains: list[int]\|None`=None `boundaries: list[int]\|None`=None `named: str\|None`=None `all_domains: bool`=true `all_boundaries: bool`=true `properties: dict\|None`=None `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_build` | Build (or rebuild) the mesh — alias of ``mesh_run``. | `mesh: str\|None`=None `feature: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_clear` | Clear the built mesh data (keep the sequence and its features). | `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_create_sequence` | Create a mesh sequence on a geometry. | `geometry: str\|None`=None `tag: str\|None`=None `component: str\|None`=None `auto_size: int\|None`=None `automatic: bool\|None`=None `model: str\|None`=None |
| `mesh_element_counts` | Element counts per geometric entity (domains for tets, boundaries for tris). | `mesh: str\|None`=None `types: list[str]\|None`=None `max_entities: int`=200 `component: str\|None`=None `model: str\|None`=None |
| `mesh_export` | Export the built mesh to a file (STL, NASTRAN, 3MF, PLY, native, ...). | `path: str\|None`=None `format: str`="stl" `stl_format: str\|None`="binary" `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_features` | List the features (and child features) of a mesh sequence. | `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_free_tet` | Create (or configure) a FreeTet feature and select domains to mesh. | `properties: dict\|None`=None `selection: list[int]\|None`=None `named: str\|None`=None `all_domains: bool`=true `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_free_tri` | Create (or configure) a FreeTri feature (2D domains, or 3D boundaries). | `properties: dict\|None`=None `selection: list[int]\|None`=None `named: str\|None`=None `all_entities: bool`=true `entity_dim: int\|None`=None `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_import` | Import a mesh into a mesh sequence (COMSOL ``Import`` mesh feature). | `mesh: str\|None`=None `source: str\|None`=None `properties: dict\|None`=None `tag: str\|None`=None `selection: list[int]\|None`=None `named: str\|None`=None `all_entities: bool`=false `entity_dim: int\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_list` | List mesh sequences with their geometry, features and element counts. | `component: str\|None`=None `model: str\|None`=None |
| `mesh_mapped` | Create a mapped mesh feature (quadrilateral/hexahedral surfaces). | `properties: dict\|None`=None `selection: list[int]\|None`=None `named: str\|None`=None `all_entities: bool`=true `entity_dim: int\|None`=None `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_quality` | Mesh quality: min/mean quality and a quality-distribution histogram. | `mesh: str\|None`=None `bins: int`=10 `mesh_type: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_remove` | Remove an entire mesh sequence from its component. | `mesh*: str` `component: str\|None`=None `model: str\|None`=None |
| `mesh_remove_feature` | Remove one mesh feature (and its child features) from a sequence. | `mesh: str\|None`=None `feature: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_run` | Build the mesh sequence (shortcut for the COMSOL "Build All"). | `mesh: str\|None`=None `feature: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_set_property` | Set properties on an existing mesh feature (e.g. FreeTet method, BL layers). | `mesh: str\|None`=None `feature: str\|None`=None `property: str\|None`=None `value: any`=None `properties: dict\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_set_size` | Set explicit mesh size properties (hmax, hmin, growth rate, ...). | `hmax: str\|None`=None `hmin: str\|None`=None `hgrad: str\|None`=None `hcurve: str\|None`=None `hnarrow: str\|None`=None `hauto: int\|None`=None `mesh: str\|None`=None `feature: str\|None`=None `selection: list[int]\|None`=None `named: str\|None`=None `all_entities: bool`=false `entity_dim: int\|None`=None `user_controlled: bool`=true `component: str\|None`=None … (+1) |
| `mesh_stats` | Mesh statistics: element/vertex counts, quality, type flags, volume. | `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |
| `mesh_sweep` | Create a swept mesh feature (hexahedral/prism elements along a sweep path). | `properties: dict\|None`=None `domains: list[int]\|None`=None `named: str\|None`=None `source_faces: list[int]\|None`=None `target_faces: list[int]\|None`=None `all_domains: bool`=true `mesh: str\|None`=None `component: str\|None`=None `model: str\|None`=None |

## 8. 求解 Study & solver

共 34 个工具 / 34 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `solution_info` | Detailed information about one stored solution. | `solution: str\|None`=None `model: str\|None`=None |
| `solution_list` | List stored solutions with type, DoFs, solution counts, datasets, messages. | `model: str\|None`=None |
| `solution_remove` | Remove a stored solution (solver sequence) from the model. | `solution*: str` `model: str\|None`=None |
| `solution_select` | Point a result dataset at a stored solution (dataset "solution" property). | `solution*: str` `dataset: str\|None`=None `model: str\|None`=None |
| `solver_configure` | Generic solver-configuration access: list features, add one, set properties. | `sequence: str\|None`=None `feature: str\|None`=None `properties: dict\|None`=None `add_feature_type: str\|None`=None `add_tag: str\|None`=None `parent: str\|None`=None `model: str\|None`=None |
| `solver_feature_add` | Add a solver-configuration feature to a solver sequence. | `feature_type*: str` `sequence: str\|None`=None `tag: str\|None`=None `parent: str\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `solver_feature_list` | List the solver-configuration feature tree of a solver sequence. | `sequence: str\|None`=None `parent: str\|None`=None `depth: int`=2 `model: str\|None`=None |
| `solver_feature_properties` | Show type, messages and properties of a solver-configuration feature. | `feature*: str` `sequence: str\|None`=None `include_properties: bool`=true `model: str\|None`=None |
| `solver_feature_remove` | Remove a solver-configuration feature (COMSOL 6.4 limitation). | `feature*: str` `sequence: str\|None`=None `model: str\|None`=None |
| `solver_feature_set` | Set properties of a solver-configuration feature. | `feature*: str` `properties*: dict` `sequence: str\|None`=None `model: str\|None`=None |
| `solver_run` | Run a solver sequence (runAll / runFrom / runFromTo). | `sequence: str\|None`=None `mode: str`="all" `from_feature: str\|None`=None `to_feature: str\|None`=None `generate_plots: bool`=false `model: str\|None`=None |
| `solver_sequence_create` | Create a solver sequence for a study (automatic or explicit/manual). | `study: str\|None`=None `mode: str`="auto" `sequence_tag: str\|None`=None `sequence_type: str`="all" `solver_feature_types: list[str]\|None`=None `attach: bool`=true `model: str\|None`=None |
| `solver_sequence_list` | List the solver sequences ("Solver Configurations") of the model. | `model: str\|None`=None |
| `solver_sequence_remove` | Remove a solver sequence (solution object) from the model. | `sequence*: str` `model: str\|None`=None |
| `study_add_step` | Add a study step to an existing study (any COMSOL 6.4 study-step type). | `study*: str` `step_type*: str` `tag: str\|None`=None `label: str\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `study_add_sweep` | Add a sweep study step (parametric / material / batch / sensitivity / ...). | `pname*: str\|list[str]` `plist*: any` `punit: str\|list[str]\|None`=None `sweep_type: str`="Parametric" `study: str\|None`=None `step_tag: str\|None`=None `properties: dict\|None`=None `add_solver_step: bool`=true `solver_step_type: str`="Stationary" `solver_step_properties: dict\|None`=None `model: str\|None`=None |
| `study_create` | Create an empty study, optionally with study steps. | `study: str\|None`=None `steps: list[dict]\|None`=None `label: str\|None`=None `model: str\|None`=None |
| `study_duplicate` | Duplicate a study node (best effort - unsupported by COMSOL 6.4 API). | `study*: str` `new_tag: str\|None`=None `model: str\|None`=None |
| `study_eigenfrequency` | Create an Eigenfrequency study (n eigenvalues) and (by default) solve it. | `neigs: int`=6 `shift: str\|None`=None `eigmethod: str\|None`=None `study: str\|None`=None `properties: dict\|None`=None `solve: bool`=true `generate_plots: bool`=false `label: str\|None`=None `model: str\|None`=None |
| `study_enable_physics` | Enable/disable physics interfaces for a study step ("Solve for" list). | `study*: str` `step: str\|None`=None `physics: list[str]\|None`=None `enabled: bool`=true `model: str\|None`=None |
| `study_frequency` | Create a Frequency-domain (harmonic) study and (by default) solve it. | `frequencies: str\|list[str]`="range(10,10,100)" `punit: str\|None`=None `study: str\|None`=None `properties: dict\|None`=None `solve: bool`=true `generate_plots: bool`=false `label: str\|None`=None `model: str\|None`=None |
| `study_list` | List every study in a model with its steps, options, solutions and timings. | `model: str\|None`=None |
| `study_log` | Computation timing / solver messages / solution statistics for a study. | `study: str\|None`=None `model: str\|None`=None |
| `study_parametric` | Create a parameter sweep study (Parametric step + solver) and solve it. | `pname*: str\|list[str]` `plist*: any` `punit: str\|list[str]\|None`=None `sweep_type: str`="Parametric" `study: str\|None`=None `solver_step_type: str`="Stationary" `solver_step_properties: dict\|None`=None `solve: bool`=true `generate_plots: bool`=false `label: str\|None`=None `model: str\|None`=None |
| `study_properties` | Detailed description of one study: steps, options, solutions, timings. | `study: str\|None`=None `model: str\|None`=None |
| `study_remove` | Remove a study from the model tree (its solver sequences are kept). | `study*: str` `model: str\|None`=None |
| `study_set_options` | Configure study-level output options (default plots, convergence, storage). | `study: str\|None`=None `gen_plots: bool\|None`=None `gen_conv: bool\|None`=None `store_solution: bool\|None`=None `store_complete_history: bool\|None`=None `gen_intermediate_plots: bool\|None`=None `plot_undefined_values: bool\|None`=None `model: str\|None`=None |
| `study_set_property` | Set properties on a study step (time list, frequencies, eigenvalues, ...). | `study*: str` `step*: str` `properties*: dict` `model: str\|None`=None |
| `study_solve` | Solve a study synchronously and report timings, solutions and messages. | `study: str\|None`=None `generate_plots: bool`=false `run_no_gen: bool`=false `model: str\|None`=None |
| `study_solve_async` | Start a background solve job and return immediately with a ``job_id``. | `study: str\|None`=None `studies: list[str]\|None`=None `generate_plots: bool`=false `save_model: bool`=true `model: str\|None`=None |
| `study_solve_wait` | Wait for a background solve job (see study_solve_async) and return it. | `job_id*: str` `timeout_s: float`=120.0 |
| `study_stationary` | Create a Stationary study and (by default) solve it immediately. | `study: str\|None`=None `properties: dict\|None`=None `solve: bool`=true `generate_plots: bool`=false `label: str\|None`=None `model: str\|None`=None |
| `study_steps` | List the steps of a study with their type, active state and key properties. | `study: str\|None`=None `include_properties: bool`=true `property_names: list[str]\|None`=None `include_all_properties: bool`=false `model: str\|None`=None |
| `study_transient` | Create a time-dependent study with a time list and (by default) solve it. | `times: str`="range(0,0.1,1)" `study: str\|None`=None `properties: dict\|None`=None `solve: bool`=true `generate_plots: bool`=false `label: str\|None`=None `model: str\|None`=None |

## 9. 结果 Results

共 27 个工具 / 27 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `dataset_create` | Create a result dataset (data source for plots/evaluations/exports). | `type*: str` `tag: str\|None`=None `source: str\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `dataset_info` | Describe one dataset: type, label, source solution, and all properties. | `tag*: str` `include_properties: bool`=true `model: str\|None`=None |
| `dataset_list` | List all result datasets (tag, label, COMSOL type, source dataset/solution). | `model: str\|None`=None |
| `dataset_remove` | Remove a result dataset by tag (does not affect the solution data). | `tag*: str` `model: str\|None`=None |
| `dataset_set_property` | Set one property on an existing dataset (generic escape hatch). | `tag*: str` `name*: str` `value*: any` `model: str\|None`=None |
| `result_available_expressions` | Check which candidate expressions are valid, with their physical units. | `candidates*: list[str]` `dataset: str\|None`=None `coords: list[list[float]]\|None`=None `model: str\|None`=None |
| `result_average` | Average expressions over domains, boundaries or edges. | `expressions*: list[str]` `kind: str`="volume" `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `solnum: any`=None `table: str\|None`=None `model: str\|None`=None |
| `result_create` | Create a raw derived-value feature (advanced; low-level escape hatch). | `type*: str` `tag: str\|None`=None `dataset: str\|None`=None `expressions: list[str]\|None`=None `entities: any`=None `named_selection: str\|None`=None `solnum: any`=None `table: str\|None`=None `properties: dict\|None`=None `run: bool`=false `model: str\|None`=None |
| `result_eval_all_solutions` | Evaluate an expression for every solution/time in a dataset. | `expressions*: list[str]` `eval_type: str`="average" `kind: str`="volume" `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `model: str\|None`=None |
| `result_eval_global` | Evaluate GLOBAL-scope expressions (parameters, global variables). | `expressions*: list[str]` `dataset: str\|None`=None `solnum: any`=None `table: str\|None`=None `model: str\|None`=None |
| `result_eval_line` | Evaluate on a line: pointwise along a CutLine dataset or line integrals. | `expressions*: list[str]` `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `kind: str`="average" `solnum: any`=None `max_points: int`=200 `model: str\|None`=None |
| `result_eval_point` | Evaluate expressions at arbitrary coordinates (or at geometry points). | `expressions*: list[str]` `coords: list[list[float]]\|None`=None `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `solnum: any`=None `model: str\|None`=None |
| `result_eval_surface` | Evaluate a field on a surface/cut-plane dataset (pointwise values on it). | `expressions*: list[str]` `dataset*: str` `solnum: any`=None `max_points: int`=200 `model: str\|None`=None |
| `result_eval_volume` | Evaluate a field on all mesh nodes of a solution dataset (pointwise). | `expressions*: list[str]` `dataset: str\|None`=None `max_points: int`=200 `solnum: any`=None `model: str\|None`=None |
| `result_evaluate` | Generic result evaluation with an explicit evaluation type. | `eval_type*: str` `expressions: list[str]\|None`=None `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `coords: list[list[float]]\|None`=None `solnum: any`=None `table: str\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `result_export_data` | Export expression data to a CSV/TXT file (COMSOL Data export). | `expressions*: list[str]` `dataset: str\|None`=None `filename: str\|None`=None `coords: list[list[float]]\|None`=None `solnum: any`=None `model: str\|None`=None |
| `result_integrate` | Integrate expressions over domains, boundaries or edges. | `expressions*: list[str]` `kind: str`="volume" `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `solnum: any`=None `table: str\|None`=None `model: str\|None`=None |
| `result_mass_properties` | Volume, mass (and center-of-mass unit) of selected domains. | `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `expressions: list[str]\|None`=None `solnum: any`=None `table: str\|None`=None `model: str\|None`=None |
| `result_measure` | Measure volume / area / line length / distance between two points. | `kind: str`="volume" `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `solnum: any`=None `table: str\|None`=None `model: str\|None`=None |
| `result_minmax` | Maximum and/or minimum of expressions over domains/boundaries/edges. | `expressions*: list[str]` `kind: str`="volume" `mode: str`="both" `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `solnum: any`=None `model: str\|None`=None |
| `result_numerical_list` | List derived-value ("Numerical") evaluation features in the model. | `model: str\|None`=None |
| `result_remove` | Remove an evaluation/table/export/dataset node by tag. | `tag*: str` `kind: str`="numerical" `model: str\|None`=None |
| `result_solution_values` | Return solution/time/parameter values behind result datasets. | `dataset: str\|None`=None `model: str\|None`=None |
| `result_stddev` | Standard deviation of expressions over domains/boundaries/edges. | `expressions*: list[str]` `kind: str`="volume" `dataset: str\|None`=None `entities: any`=None `named_selection: str\|None`=None `solnum: any`=None `model: str\|None`=None |
| `result_table_create` | Create a result table, optionally with column headers and numeric rows. | `tag: str\|None`=None `headers: list[str]\|None`=None `rows: list[list[float]]\|None`=None `model: str\|None`=None |
| `result_table_read` | Read a result table: column headers, real (and imaginary) rows. | `tag: str\|None`=None `max_rows: int`=100 `model: str\|None`=None |
| `table_list` | List result tables (tag, label, rows, columns). | `model: str\|None`=None |

## 10. 绘图与可视化 Plots & visualization

共 16 个工具 / 16 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `plot_add_feature` | Add a plot feature (or an attribute) to a plot group. | `plotgroup*: str` `feature_type*: str` `tag: str\|None`=None `parent: str\|None`=None `expr: str\|None`=None `properties: dict\|None`=None `label: str\|None`=None `model: str\|None`=None |
| `plot_attach_dataset` | Point an existing plot group at another dataset. | `plotgroup*: str` `dataset*: str` `model: str\|None`=None |
| `plot_export_image` | Render plot group(s) and export image file(s), validated with Pillow. | `plotgroup: str\|None`=None `path: str\|None`=None `width: int\|None`=None `height: int\|None`=None `unit: str`="px" `dpi: int\|None`=None `imagetype: str`="png" `size: str\|None`=None `background: str\|None`=None `antialias: str\|None`=None `plotgroups: list[str]\|None`=None `model: str\|None`=None |
| `plot_export_plot_data` | Export the raw rendered data vectors of a plot feature to CSV. | `plotgroup*: str` `feature: str\|None`=None `path: str\|None`=None `max_points: int`=20000 `model: str\|None`=None |
| `plot_features` | List the plot features (and their attributes) of one plot group. | `plotgroup*: str` `model: str\|None`=None |
| `plot_group_create` | Create an empty plot group at the results root. | `plotgroup_type: str`="PlotGroup3D" `tag: str\|None`=None `dataset: str\|None`=None `title: str\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `plot_list` | List the plot groups (result features) in a model. | `model: str\|None`=None |
| `plot_properties` | Read all properties of a plot group or plot feature (JSON). | `plotgroup*: str` `feature: str\|None`=None `model: str\|None`=None |
| `plot_quick` | One-call plot: create group + feature, render, export a validated image. | `expr*: str` `plot_type: str`="surface" `dataset: str\|None`=None `title: str\|None`=None `colortable: str\|None`=None `width: int`=1200 `height: int`=900 `imagetype: str`="png" `path: str\|None`=None `plotgroup: str\|None`=None `model: str\|None`=None |
| `plot_remove` | Remove a plot group entirely, or one plot feature/attribute. | `plotgroup*: str` `feature: str\|None`=None `model: str\|None`=None |
| `plot_run` | Render a plot group (or a single plot feature) and report timing. | `plotgroup*: str` `feature: str\|None`=None `model: str\|None`=None |
| `plot_set_properties` | Set properties on a plot group or on one of its plot features. | `plotgroup*: str` `properties*: dict` `feature: str\|None`=None `model: str\|None`=None |
| `plot_set_selection` | Restrict a plot feature to specific geometry entities. | `plotgroup*: str` `feature*: str` `entities: list[int]\|None`=None `named: str\|None`=None `all_entities: bool`=false `model: str\|None`=None |
| `plot_types` | List valid plot group types, plot feature types and quick-plot aliases. | — |
| `visual_view_animation` | Display sampled frames of a COMSOL animation (GIF/MP4/AVI/WebM) as a filmstrip. | `path*: str` `frames: int`=6 `max_width: int`=900 |
| `visual_view_image` | Display an exported COMSOL image inline (PNG/JPEG/BMP/GIF/WebP). | `path*: str` `max_width: int`=1400 |

## 11. 动画与媒体 Animation & media

共 16 个工具 / 16 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `anim_add_title` | Add a title bar/overlay to every frame of an existing GIF or video. | `source*: str` `title*: str` `output: str\|None`=None `position: str`="top" `font_size: int\|None`=None `fps: float\|None`=None |
| `anim_combine` | Concatenate several animations (or frame sets) into one GIF/MP4. | `inputs*: list[str]` `output: str\|None`=None `fps: float\|None`=None `max_width: int\|None`=None |
| `anim_convert` | Convert an animation between formats (e.g. GIF -> MP4 or MP4 -> GIF). | `source*: str` `output*: str` `fps: float\|None`=None `max_frames: int\|None`=None |
| `anim_create` | Render a simulation animation from an existing plot group (custom pipeline). | `plotgroup*: str` `formats: list[str]\|None`=None `fps: int`=10 `width: int`=640 `height: int`=480 `mode: str`="auto" `times: list[float]\|None`=None `solnums: list[int]\|None`=None `max_frames: int\|None`=None `range_mode: str`="common" `color_range: list[float]\|None`=None `colortable: str\|None`=None `title: str\|None`=None `loop: int`=0 … (+5) |
| `anim_export` | Export a COMSOL-native animation of a plot group (movie or image sequence). | `plotgroup*: str` `format: str`="gif" `output: str\|None`=None `kind: str`="movie" `fps: int`=10 `maxframes: int`=25 `width: int`=640 `height: int`=480 `size: str`="manual" `sweeptype: str\|None`=None `solnumtype: str\|None`=None `solnum: list[int]\|None`=None `looplevel: list[int]\|None`=None `framesel: str\|None`=None … (+8) |
| `anim_export_frames` | Export a numbered PNG image sequence from a COMSOL plot group (native imageseq). | `plotgroup*: str` `directory: str\|None`=None `base: str\|None`=None `maxframes: int`=25 `width: int`=640 `height: int`=480 `solnumtype: str\|None`=None `solnum: list[int]\|None`=None `sweeptype: str\|None`=None `tag: str\|None`=None `model: str\|None`=None |
| `anim_extract_frames` | Extract frames from a GIF/video into numbered PNG files. | `source*: str` `directory: str\|None`=None `prefix: str`="frame" `max_frames: int\|None`=None |
| `anim_list` | List animation export features and plot groups that can be animated. | `model: str\|None`=None |
| `anim_preview` | Extract a preview image of an animation (first frame and/or contact sheet). | `source*: str` `output: str\|None`=None `contact_sheet: bool`=false `columns: int`=4 `max_frames: int`=24 |
| `anim_quick` | One-call animation: plot an expression over time/solutions and write GIF/MP4. | `expression*: str` `plot_type: str`="surface2d" `dataset: str\|None`=None `formats: list[str]\|None`=None `fps: int`=10 `width: int`=640 `height: int`=480 `mode: str`="auto" `times: list[float]\|None`=None `solnums: list[int]\|None`=None `max_frames: int\|None`=None `range_mode: str`="common" `color_range: list[float]\|None`=None `colortable: str\|None`=None … (+5) |
| `anim_remove` | Remove a COMSOL Animation export feature from the results tree. | `tag*: str` `model: str\|None`=None |
| `anim_resize` | Resize an animation (GIF/video) — proportional or exact dimensions. | `source*: str` `output: str\|None`=None `width: int\|None`=None `height: int\|None`=None `fps: float\|None`=None |
| `media_frames_to_gif` | Compose PNG/JPG image frames into an animated GIF (Pillow; no COMSOL needed). | `frames*: list[str]` `output: str\|None`=None `fps: int`=10 `loop: int`=0 `optimize: bool`=true `title: str\|None`=None `title_position: str`="top" `title_font_size: int\|None`=None `max_width: int\|None`=None `max_frames: int\|None`=None `hold_last_s: float`=0.0 |
| `media_frames_to_mp4` | Compose PNG/JPG image frames into an H.264 MP4 (imageio + imageio-ffmpeg). | `frames*: list[str]` `output: str\|None`=None `fps: int`=10 `quality: int`=8 `title: str\|None`=None `title_position: str`="top" `max_width: int\|None`=None `max_frames: int\|None`=None `hold_last_s: float`=0.0 |
| `media_info` | Probe an animation or image: frame count, duration, fps, dimensions, size. | `path*: str` |
| `media_tools_status` | Report media tooling availability: Pillow, imageio, imageio-ffmpeg, ffmpeg. | — |

## 12. 导出 Export

共 9 个工具 / 9 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `export_geometry` | Export a finalized geometry to STL, STEP, IGES, Parasolid, ACIS or native. | `type: str`="stl" `tag: str`="geom1" `path: str\|None`=None `component: str`="comp1" `selection: list[int]\|None`=None `model: str\|None`=None |
| `export_list` | List result export features and available mesh/geometry export tools. | `model: str\|None`=None |
| `export_mesh` | Export a mesh to a file (STL, Nastran, 3MF, PLY, COMSOL native). | `tag: str`="mesh1" `type: str`="stl" `path: str\|None`=None `component: str\|None`=None `selection: list[int]\|None`=None `stl_format: str\|None`=None `model: str\|None`=None |
| `export_model_file` | Save the model as a COMSOL ``.mph`` file and report the written size. | `path: str\|None`=None `model: str\|None`=None |
| `export_model_java` | Export the model as a COMSOL Java model file (``.java`` source). | `path: str\|None`=None `model: str\|None`=None |
| `export_plot` | Create (optionally run) a result ``Plot`` export feature. | `tag: str`="plot1" `plotgroup: str\|None`=None `path: str\|None`=None `properties: dict\|None`=None `run: bool`=true `model: str\|None`=None |
| `export_remove` | Remove a result export feature (Image/Plot/Touchstone/...). | `tag*: str` `model: str\|None`=None |
| `export_touchstone` | Create (optionally run) a ``Touchstone`` (S-parameter) export feature. | `tag: str`="touch1" `path: str\|None`=None `plotgroup: str\|None`=None `properties: dict\|None`=None `run: bool`=true `model: str\|None`=None |
| `export_types` | List file-export formats supported by COMSOL 6.4 (mesh, geometry, model). | — |

## 13. 报告 Report

共 5 个工具 / 5 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `report_add_content` | Add a content node (plot, mesh, table, text, ...) inside a Section. | `report: str`="rpt1" `section: str`="sec1" `content_type: str`="PlotGroup" `tag: str\|None`=None `noderef: str\|None`=None `text: str\|None`=None `properties: dict\|None`=None `model: str\|None`=None |
| `report_add_section` | Add a top-level report section node (Section/TitlePage/TableOfContents). | `report: str`="rpt1" `section_type: str`="Section" `heading: str\|None`=None `tag: str\|None`=None `model: str\|None`=None |
| `report_create` | Create a report feature and configure its output template/format. | `tag: str`="rpt1" `report_type: str`="Report" `template: str\|None`="default" `format: str`="html" `title: str\|None`=None `model: str\|None`=None |
| `report_generate` | Write the report to an HTML or DOCX file and verify it on disk. | `report: str`="rpt1" `path: str\|None`=None `format: str\|None`=None `model: str\|None`=None |
| `report_list` | List report features (Report/Presentation/Template) in the model. | `model: str\|None`=None |

## 14. 知识库 Knowledge

共 4 个工具 / 4 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `docs_get` | Return one curated COMSOL guide as Markdown text. | `name*: str` |
| `docs_list` | List the curated COMSOL guides bundled with this server. | — |
| `docs_search` | Search the knowledge base: curated guides and/or the installed COMSOL docs. | `query*: str` `scope: str`="guides" `limit: int`=10 |
| `docs_workflow` | Recommend an ordered MCP tool sequence and guides for a modelling goal. | `goal: str\|None`=None |

## 15. 模型库 Model library

共 7 个工具 / 7 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `library_categories` | Module and category counts for the installed COMSOL model library. | — |
| `library_describe` | Full metadata for one library model: physics, studies, documentation, cost. | `id_or_path*: str` |
| `library_list` | Browse installed COMSOL example models grouped by module. | `module: str\|None`=None `dimension: str\|None`=None `category: str\|None`=None `limit: int`=50 `offset: int`=0 |
| `library_load` | Load an installed COMSOL example model (.mph) into the running session. | `id_or_path*: str` `name: str\|None`=None |
| `library_run` | Load a library model, solve it, and save a solved copy to the workspace. | `id_or_path*: str` `study: str\|None`=None `save_path: str\|None`=None `name: str\|None`=None |
| `library_search` | Search the installed COMSOL model library (keyword + physics/study filters). | `query: str\|None`=None `physics: str\|None`=None `study_type: str\|None`=None `quick_only: bool`=true `module: str\|None`=None `dimension: str\|None`=None `limit: int`=50 |
| `library_stats` | Statistics of the installed model library: model counts, dimensions, study types. | — |

## 16. 通用模型树 Model tree

共 16 个工具 / 16 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `tree_children` | List the child nodes of a model-tree node (groups, features, properties). | `path: str`="" `model: str\|None`=None |
| `tree_create` | Create a child feature under a container node (generic escape hatch). | `path*: str` `feature_type*: str` `tag: str\|None`=None `label: str\|None`=None `extra_args: list[any]\|None`=None `model: str\|None`=None |
| `tree_dump` | Dump a bounded JSON tree of part of the model tree. | `root: str`="" `max_depth: int`=2 `include_properties: bool`=false `model: str\|None`=None |
| `tree_find` | Search the model tree for nodes whose label or tag matches a regex. | `pattern*: str` `root: str`="" `max_depth: int`=6 `model: str\|None`=None |
| `tree_get_property` | Read one property from a node. | `path*: str` `name*: str` `model: str\|None`=None |
| `tree_info` | Show a node's tag, label, feature type, active state and selection. | `path: str`="" `model: str\|None`=None `include_properties: bool`=false `include_children: bool`=false |
| `tree_properties` | Return all settable property names and values of a node. | `path*: str` `model: str\|None`=None |
| `tree_remove` | Remove a feature node from the model tree. | `path*: str` `model: str\|None`=None |
| `tree_rename` | Rename a node (display label, not tag). | `path*: str` `new_label*: str` `model: str\|None`=None |
| `tree_retag` | Change a node's tag (programmatic identifier). | `path*: str` `new_tag*: str` `model: str\|None`=None |
| `tree_run` | Execute the node's run action (build geometry, generate mesh, run study, ...). | `path*: str` `model: str\|None`=None |
| `tree_selection_get` | Show the entities / named selection assigned to a node. | `path*: str` `model: str\|None`=None |
| `tree_selection_set` | Assign entities to a node's selection. | `path*: str` `entities: list[int]\|str\|None`=None `model: str\|None`=None |
| `tree_set_properties` | Set multiple properties on one node in a single call. | `path*: str` `properties*: dict` `model: str\|None`=None |
| `tree_set_property` | Set one property on a node. | `path*: str` `name*: str` `value*: any` `model: str\|None`=None |
| `tree_toggle` | Enable/disable a feature node (None = flip). | `path*: str` `active: bool\|None`=None `model: str\|None`=None |

## 17. 后台任务 Jobs

共 4 个工具 / 4 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `job_cancel` | Request cancellation of a background job. | `job_id*: str` |
| `job_list` | List background jobs (solves, animations, batch evaluations). | `status: str\|None`=None `limit: int`=20 |
| `job_status` | Return the status / progress of a background job. | `job_id*: str` `include_result: bool`=false |
| `job_wait` | Wait up to ``timeout_s`` seconds for a job to finish, then return its status. | `job_id*: str` `timeout_s: float`=60.0 |

## 18. 类型目录 Type catalogs

共 7 个工具 / 7 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `catalog_geometry_features` | List geometry feature types available for a dimension (primitives, booleans, transforms, ...). | `dimension: str`="3" `query: str\|None`=None |
| `catalog_mesh_features` | List mesh feature types available for a dimension (FreeTet, Sweep, Size, BndLayer, ...). | `dimension: str`="3" `query: str\|None`=None |
| `catalog_physics_features` | List the feature types (boundary/domain conditions) allowed in a physics interface. | `interface*: str` `dimension: str\|None`=None `query: str\|None`=None |
| `catalog_physics_interfaces` | List COMSOL physics interface types (932 available in COMSOL 6.4). | `dimension: str\|None`=None `query: str\|None`=None `limit: int`=200 |
| `catalog_plot_features` | List plot feature types (121 in COMSOL 6.4) and attribute features. | `query: str\|None`=None `kind: str\|None`=None |
| `catalog_study_features` | List study step and study feature types (Stationary, Transient, Eigenfrequency, ...). | `query: str\|None`=None |
| `catalog_types` | List a registry of result/mesh/solver types. | `category*: str` |

## 19. 原生 Java 通道 Escape hatch

共 1 个工具 / 1 tools.

| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |
|---|---|---|
| `java_eval` | Execute Python code against the live COMSOL Java API (escape hatch). | `code*: str` `model: str\|None`=None `timeout_s: float`=120.0 |

---

完整 JSON Schema（含 `output_schema`）：[`tool_reference.json`](tool_reference.json)。  
Full JSON Schemas (including `output_schema`): [`tool_reference.json`](tool_reference.json).

