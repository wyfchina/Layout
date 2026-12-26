# 阶段 4C-1 验证留档：后端 DXF 矢量直读、求交打断与 REST 接口

- 依据设计：`docs/stage4c-cad-dxf-import-design.md`（v0.2 定版）
- 实施范围：`pyproject.toml`、`engine/parsers/dxf_importer.py`、`web/api/routers/dxf_import.py`、
  `web/api/routers/advanced_solvers.py`、`web/api/main.py`、`tests/test_dxf_importer.py`、`tests/test_api.py`
- 留档时间：2026-12-26（本地 UTC+8）
- 结论：全量回归 `248 passed`（含复审收尾补丁 +1）、`ruff` 全绿、隔离冒烟 `#35/#38/#39/#40` 全通路通过；
  只读基准 9 份 JSON 指纹未变、项目 `output/` 零写入；**未执行 git commit / git push**。

## 1. 交付清单（相对仓库根 `C:\AI\Layout`）

| 相对路径 | 状态 | 说明 |
| --- | --- | --- |
| `pyproject.toml` | 修改 | `[project.optional-dependencies]` 新增 `cad = ["ezdxf>=1.3"]` |
| `engine/parsers/dxf_importer.py` | 新增（2454 行） | DXF 直读引擎：门禁、只读模型空间、刚体保真变换、厂房/障碍/走廊映射、planar noding、圆弧策略、块与文字提示、ID 生成、`replace_mapped` 合并、可选 Pillow 底图渲染、预检/落盘两阶段 |
| `web/api/routers/dxf_import.py` | 新增（191 行） | `#38` 导入 / `#39` 资产读取 / `#40` 映射配置列表 |
| `web/api/routers/advanced_solvers.py` | 修改 | `#35` 响应体新增 `dxfImport: probe_dxf()`（不新增路由） |
| `web/api/main.py` | 修改 | 注册 `dxf_import.router`，描述改为「阶段 4C-1：40 个 REST 接口，全部计算复用阶段 1 确定性引擎。」 |
| `tests/test_dxf_importer.py` | 新增（1013 行） | 43 条引擎回归（全部 `tmp_path` 隔离） |
| `tests/test_api.py` | 修改（1996 行） | 新增 5 条 4C-1 接口用例；路由清点断言 `37 → 40`（含 `/api/health` 41） |
| `docs/evidence/stage4c1-verification.md` | 新增 | 本留档 |

依赖实测版本：`ezdxf 1.4.5`（本轮新装）、`Pillow 12.1.1`、`numpy 2.4.3`、`openpyxl 3.1.5`；
Python `C:\Users\吴一帆\AppData\Local\Programs\Python\Python312\python.exe`（3.12.0），`PYTHONPATH=C:\AI\Layout`。

## 2. 回归原始输出

```
$ python -m pytest -o addopts="" -q
........................................................................ [ 29%]
........................................................................ [ 58%]
........................................................................ [ 87%]
................................                                         [100%]
248 passed in 37.86s

$ python -m ruff check engine web scripts tests
All checks passed!
```

分项：`tests/test_api.py -k "dxf"` 单跑 `5 passed, 36 deselected in 3.26s`（含收尾补丁新增的基准同名 409 用例）。
用例增量：阶段 4B 封版时 `200` 条 → 本轮 `248` 条（引擎 +43、接口 +5，路由清点用例为改断言）。

## 3. 路由清点

```
business= 40 with_health= 41
description= 阶段 4C-1：40 个 REST 接口，全部计算复用阶段 1 确定性引擎。
  new: /api/cases/{case_id}/scenarios/{scenario_id}/import/dxf
  new: /api/cases/{case_id}/assets/dxf/{filename}
  new: /api/cases/{case_id}/import/dxf/mappings
```

`#35 GET /api/solvers/capabilities` 未新增路由，仅在响应体追加 `dxfImport`
（`{available, version, reason}`；缺包时 `reason = "EZDXF_NOT_INSTALLED"`）。
`#33 GET /api/cases/{case_id}/assets/{filename}` 未改动。

## 4. 隔离冒烟读数（临时 uvicorn `127.0.0.1:8011`，`%TEMP%\layout-4c1-smoke`）

启动参数：`LAYOUT_WORKSPACES_DIR=%TEMP%\layout-4c1-smoke\workspaces`、
`LAYOUT_DB_PATH=%TEMP%\layout-4c1-smoke\layout.db`；结束后进程已停、端口 8011 释放、临时目录已删除。

| 接口 | 实测读数 |
| --- | --- |
| `/api/health` | `200`，`{"status":"ok","engineVersion":"0.1.0","caseCount":1}` |
| `#35` | `dxfImport = {"available": true, "version": "1.4.5", "reason": null}` |
| `#38` 图层清单 | `200`，`mode=layers`，`insunits=4 / Millimeters`，模型空间实体 `4`，图层 `AISLE(LINE×2) / FLOOR(LWPOLYLINE×1) / WALL(LWPOLYLINE×1)` |
| `#38` 预检 | `200`，`valid=true`，`errorCount=0`，`warningCount=1`（`STATION_OVERLAPS_NEW_OBSTACLE`）；`floorBoundary` 40×30 m、`obstacleCount=1`、`nodeCount=5`、`edgeCount=4`、`splitIntersectionCount=1`、`bboxM=[0,0,40,30]`；`evaluationPreview` 含 `receipt / inputHashes / warnings` |
| `#38` `.dwg` | `400 INVALID_FILE` |
| `#38` 落盘 | `201`，`newScenarioId=smoke-4c1-01`，`authorityStatus=candidate_not_approved`，`temporalGroup=projected_suggestion`，`importSource=dxf`，资产 `dxf_348fb28c.dxf` + `dxf_mapping_bcceab37.json` |
| `#38` 重名 | `409 SCENARIO_ALREADY_EXISTS` |
| `#39` 读回 | DXF `200 application/dxf`（15842 字节）；映射 `200 application/json`（`layerCount=3`，`sourceDxfSha256=348fb28c…07b03b`） |
| `#39` 门禁 | 非法文件名 `400 INVALID_PATH_PARAM`；合法但缺失 `404 ASSET_NOT_FOUND` |
| `#40` | `200`，`mappings=[{filename: dxf_mapping_bcceab37.json, url: /api/cases/bm_mfg_wh_01/assets/dxf/dxf_mapping_bcceab37.json, layerCount: 3, sizeBytes: 918, sha256: b9d6b330…488056f6, createdAt: 2026-12-26T11:13:20+08:00}]` |

预检与落盘回执哈希一致（`layout2dViewSha256 = 69b602898b6f2b9dafc057978942193b960a92d1300e27f8c8c235090d9961b7`、
`anchorSha256 = 6cdf741a…603452`、`assumptionsSha256 = 5fff2a9d…4cc7b48`），
说明「预检即所得、落盘无二次改写」。

落盘工作区文件树（仅工作区，源案例零写入）：

```
bm_mfg_wh_01/anchors.json
bm_mfg_wh_01/assets/dxf_348fb28c.dxf
bm_mfg_wh_01/assets/dxf_mapping_bcceab37.json
bm_mfg_wh_01/assumptions.json
bm_mfg_wh_01/case.yaml
bm_mfg_wh_01/scenarios/smoke-4c1-01/scenario.yaml
bm_mfg_wh_01/scenarios/smoke-4c1-01/views/blender_3d.json
bm_mfg_wh_01/scenarios/smoke-4c1-01/views/heatmap_viz.json
bm_mfg_wh_01/scenarios/smoke-4c1-01/views/layout_2d.json
```

## 5. 只读基准 9 份 JSON SHA-256 核对（冒烟前后一致）

| 相对路径（`cases/benchmarks/bm_mfg_wh_01/`） | SHA-256 |
| --- | --- |
| `anchors.json` | `6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452` |
| `assumptions.json` | `5fff2a9d60501471255ad5c02fd7501823ce49198aa3018492f492b484cc7b48` |
| `scenarios/s01_baseline/views/blender_3d.json` | `3299330b081bf2493fea9f3f045989cb871427e31019398e224e3bab02058b56` |
| `scenarios/s01_baseline/views/heatmap_viz.json` | `9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779` |
| `scenarios/s01_baseline/views/layout_2d.json` | `ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb` |
| `scenarios/s02_improved/views/heatmap_viz.json` | `9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779` |
| `scenarios/s02_improved/views/layout_2d.json` | `7a3ffbc4f940a0253361bb187789cd842bf4e8c865e690a6d28604f81a7fc600` |
| `scenarios/s02_improved/views/solver_opt.json` | `1142f6832a57b614b333ab02200daaab22d1ba377de5d5a286e2a4837185e391` |
| `scenarios/s03_fault_injection/views/layout_2d.json` | `50463ff81cdfaae43aa2875e5b075cc7d85d7425908cfb65f6e20f8700781157` |

## 6. 零污染声明

- 冒烟脚本在启动前后各取一次基准 9 份 JSON 指纹与项目 `output/` 全量快照（相对路径 + 字节数 + mtime），
  结果 `benchmark 9 JSON unchanged = true`、`project output/ unchanged = true`（`output/` 共 23 项未变）。
- 全部测试使用 `tmp_path`；冒烟工作区与 SQLite 指向 `%TEMP%\layout-4c1-smoke`，项目 `output/` 零写入。
- 未修改 `web/ui/`（4C-1 范围）、`profiles/`（19 份 Schema）、`cases/benchmarks/bm_mfg_wh_01/`（9 份 JSON）、
  `docs/pdf/`、`data/raw/`、`docs/hex/`，未改动既有阶段 1–4B 计算逻辑与 `#33`。
- 仓库根临时探查脚本 `.tmp_probe_ezdxf.py` / `.tmp_probe_ezdxf2.py` / `.tmp_probe_ezdxf3.py` 已删除；
  临时冒烟目录 `%TEMP%\layout-4c1-smoke` 已删除，uvicorn 进程（pid 22204）已停止。
- **未执行 `git commit` / `git push`**；工作区改动待独立复审。

## 7. 实现口径、偏差与本轮修复

1. **落盘身份字段**：草稿 `scenario.yaml` 除设计 §6.2 列出的字段外，额外写 `dataOrigin: "simulation"`，
   与 `#37` Hexaly 回传同口径，属一致性取舍，待复审确认。
2. **`originLabel` 与多边形绕向**：合并后 `coordinateSystem.originLabel` 取映射表 `origin.label`（人填原点说明）；
   新生成多边形统一规整为逆时针（CCW）。设计文档未逐字规定，属本轮实现口径，待复审确认。
3. **底图渲染依赖**：`cad` extra 按指令只含 `ezdxf>=1.3`，而 `renderFloorplanPng` 依赖 Pillow；
   缺 Pillow 时返回结构化 `503 RENDER_ENGINE_UNAVAILABLE`，不静默降级。
4. **本轮修复的缺陷（实现侧）**：映射表结构校验失败时，`dryRun=false` 原先会直接返回 `200` 预览体而不落盘，
   但未抛 `422`；已补齐为与几何阶段同一门禁（`errorCount > 0` → `422 IMPORT_VALIDATION_FAILED`、零写入），
   并由 `tests/test_api.py::test_dxf_import_error_branches` 覆盖。
5. **有意修改的断言**：`tests/test_api.py` 的路由清点用例由 `test_business_route_count_is_37`（37 / 38）
   改为 `test_business_route_count_is_40`（40 / 41），并同步 `app.description` 结尾断言，
   属本轮指令明确要求，非静默改断言。
6. **测试体例说明**：`413 FILE_TOO_LARGE` 用真实 `20 MB + 1` 字节上传；
   `422 ENTITY_LIMIT_EXCEEDED` 用模块常量 `MAX_MODELSPACE_ENTITIES` 打桩（真实生成 50,000+ 实体过重）；
   `503 DXF_ENGINE_UNAVAILABLE` 对 `web.api.routers.dxf_import.probe_dxf` 打桩。
7. **映射复用告警**：直接上传 `#40` 保存过的映射配置（含 `sourceDxfSha256`）时，
   若与当前 DXF 指纹不一致则记 `SOURCE_HASH_MISMATCH` 警告，不阻断。

## 8. 待复审项

- 第 7 节第 1、2 条的实现口径是否需回写设计文档 `docs/stage4c-cad-dxf-import-design.md`。
- 工作区另有 4C 设计阶段遗留的未提交文档改动（`GEMINI.md`、`docs/README.md`，仅新增 4C 设计文档索引条目）
  与 4C-2 前端补丁（`web/ui/**`、`docs/evidence/stage4c2-*`），均非本轮 4C-1 触碰，一并待复审。

## 9. 复审极小收尾补丁记录（2026-12-26，复审后追加）

后端 2 处 1 行改动 + 1 条单测（另在 `#40` 用例补 1 条字段断言）：

1. `engine/parsers/dxf_importer.py` 的 `_persist()`：冲突判定由 `if target_dir.exists():` 改为
   `if target_dir.exists() or target_id in case.scenarios:`。
   阻断与只读基准同名情景（如 `s01_baseline`）的落盘冲突；判定位于任何 `mkdir` / 案例文件复制 / 资产写入之前，
   接口返回 `409 SCENARIO_ALREADY_EXISTS`，工作区零新增文件。
2. `web/api/routers/dxf_import.py` 的 `list_dxf_mappings()`：每项记录补 `"mapping": doc.get("mapping")`，
   保留 `url` / `sizeBytes` / `sha256` / `createdAt` / `layerCount` 等既有字段，对齐设计 §7。
3. `tests/test_api.py`：新增 `test_dxf_import_rejects_benchmark_scenario_id`
   （`newScenarioId="s01_baseline"` + `dryRun=false` → 断言 `409 SCENARIO_ALREADY_EXISTS`、
   工作区案例目录整体不存在、基准 9 份 JSON 指纹不变）；
   并在既有 `#40` 用例中补断言 `entries[0]["mapping"] == _dxf_mapping()`。

回归复跑：`248 passed in 37.86s`（`247 → 248`）、`ruff check engine web scripts tests` 全绿；
路由清点仍为业务 40 / 含 health 41；**未执行 git commit / git push**。

已知取舍：冲突提示文案沿用原句「工作区已存在同名情景：{target_id}」（按「仅 1 行改动」约束未改文案），
错误码仍为 `SCENARIO_ALREADY_EXISTS`；若需在文案上区分「与只读基准同名」，可另行追加一行。

## 10. CRLF 与中文编码解码修复记录（2026-12-26，4C-2 复审后追加）

问题来源：4C-2 隔离实测发现，由 `ezdxf.saveas` 在 Windows 写出的 **CRLF 换行** DXF 经后端
`engine/parsers/dxf_importer.py::_read_document()`（`ezdxf.read(io.StringIO(text))`）解析为空：
`dxfversion = AC1009`（R12）、模型空间 **0 实体**、`$INSUNITS = 6 / Meters`；同一文件用 `ezdxf.readfile` 读出
`AC1024` / 11 实体 / `insunits = 4`，转 LF 后走后端同一路径即正常。

修复（仅后端 1 个函数，`_read_document(payload: bytes)`）：

1. **解码顺序**：`utf-8-sig` → `gb18030` → `cp1252`（`errors="replace"`），兼容 UTF-8 BOM 与
   Windows 中文 AutoCAD / 浩辰 / 中望导出的 ANSI_936 中文图层名。
2. **换行归一化**：交给 `ezdxf.read(io.StringIO(text))` 之前统一
   `text = text.replace("\r\n", "\n").replace("\r", "\n")`。
3. 二进制 DXF 门禁（`payload[:18].lower().startswith(b"autocad binary dxf")` → `400 INVALID_FILE`）
   与 `ezdxf` 缺包 `503 DXF_ENGINE_UNAVAILABLE`、解析失败 `400 INVALID_FILE` 分支均未改动。

修复前后对照（同一夹具，内存生成后分别构造 LF / CRLF / UTF-8 BOM / GB18030）：

| 载荷 | 修复前 | 修复后 |
| --- | --- | --- |
| LF | `AC1024` / `insunits=4` / 实体齐全 | 不变 |
| CRLF | `AC1009` / `insunits=6` / **0 实体** | `AC1024` / `insunits=4` / 实体齐全（与 LF 逐项一致） |
| UTF-8 BOM | `DXFStructureError: Invalid group code "﻿  0"`（→ `400 INVALID_FILE`） | `AC1024` / `insunits=4` / 图层名准确 |
| GB18030（ANSI_936 中文图层） | `cp1252` 兜底导致图层名乱码（`Ç½Ìå` / `Í¨µÀ`） | `AC1024` / `insunits=4` / 图层名 `墙体`、`通道` 准确 |

新增回归用例（`tests/test_dxf_importer.py`）：

- `test_windows_crlf_dxf_matches_lf_version`：显式把 LF 夹具转成 CRLF，断言 `dxfversion` 与 LF 版一致且 `!= AC1009`、
  `$INSUNITS == 4`、模型空间实体类型与图层序列逐项一致，并通过 `import_dxf` 断言 `mode=layers`、
  `insunits / insunitsName / modelspaceEntityCount / layerStats` 与 LF 版完全相同。
- `test_bom_and_gb18030_chinese_layers_decode_exactly`：对 UTF-8 BOM 与 GB18030 两种载荷断言中文图层名
  `墙体` / `通道` 精确出现在 `layerStats`（无乱码）、`insunits == 4`、`modelspaceEntityCount == 2`。

回归复跑：`python -m pytest -o addopts="" -q` → `250 passed in 41.38s`（`248 → 250`）；
`python -m ruff check engine web scripts tests` → `All checks passed!`；路由清点不变（业务 40 / 含 health 41）；
前端未受影响（4C-2 已于 `bc42381` 提交）；本节随本笔 `fix(stage4c-1)` 补丁一并提交，**未执行 `git push`**。

同步回写：`docs/stage4c-cad-dxf-import-design.md` §5 补「文本解码与换行归一化」「原点说明与多边形绕向」两行、
§6.2 第 7 条补 `dataOrigin = "simulation"`、§11 补记 `FloorLayer` 位于 `web/ui/src/components/canvasScene.tsx`；
`docs/README.md` 证据索引加入 `stage4c1-verification.md`、`stage4c-verification.md` 与 `stage4c-shots/`。

