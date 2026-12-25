# 阶段 4A-1 验证留档：案例新建、Excel 两阶段导入与 CDM_UNS 快照只读适配

- 留档时间：2026-12-25（本地，UTC+8）
- 唯一设计依据：`docs/stage4a-case-authoring-and-import-design.md`（v0.1）
- 留档范围：阶段 4A-1 五项核心交付 —— ①`engine/parsers/case_builder.py` ②`engine/exporters/template_exporter.py` ③`engine/parsers/excel_importer.py` ④`engine/adapters/cdm_uns_adapter.py` ⑤`web/api/routers/import_cases.py`（#28–#34，REST 接口 27 → 34）；配套新增 3 个测试文件并扩充 `tests/test_api.py`
- 前置留档：[stage3-verification.md](stage3-verification.md)（阶段 3B + 第三方审计闭环）
- 边界：**未执行 `git commit` / `git push`**（`HEAD` 仍为 `f43fd4b`）；**未改动 `web/ui/`**（属 4A-2）；未改 `profiles/`、`cases/`、`docs/pdf/`、`data/raw/` 与冻结 schema；测试与冒烟全部隔离到 `tmp_path` / `%TEMP%\layout-4a1-smoke`，**项目 `output/` 零写入**

## 1. 结论摘要

| 项目 | 结果 |
| :--- | :--- |
| 后端全量回归 | `pytest` **168 passed in 26.80s**（exit 0；阶段 3 收口基线 107 → 本阶段净增 61 例） |
| 静态检查 | `ruff check engine web scripts tests` **All checks passed**（exit 0） |
| 路由清点 | `app.routes` 业务接口 **27 → 34**（另有 `/api/health`，`/api/*` 合计 35 条）；OpenAPI 实测 **32 条业务路径 / 34 个操作** |
| 真实 `uvicorn` 冒烟 | `127.0.0.1:8765` 真实进程，#28–#34 七个接口全通路 **全部通过**（`HTTP SMOKE OK`），stderr 仅启动日志、**零异常** |
| 冻结资产核对 | 基准 `cases/benchmarks/bm_mfg_wh_01/` **9 份 JSON SHA-256 零变动**（`anchors.json = 6cdf741a…3452`、`s01 layout_2d.json = ec065171…34bb`）；`profiles/schemas/` 仍 **19 份**；`git status` 中 `profiles/`、`cases/`、`docs/pdf/`、`data/raw/` **零改动** |
| 项目 `output/` | `output/workspaces` **不存在**（本阶段无任何写入） |
| 依赖 | **零新增第三方依赖**（仅用既有 `openpyxl 3.1.5` / `Pillow 12.1.1` / `python-multipart` / `PyYAML` / `fastapi`） |

## 2. 交付文件清单（相对仓库根目录）

新增：

| 相对路径 | 说明 |
| :--- | :--- |
| `engine/parsers/case_builder.py` | 新建案例包引擎 + 暂存带自动排布 + 「暂存目录 → 整包契约门禁 → 原子重命名」落盘通道；含 `compose_layout_with_staging` / `CLEARANCE_DEFAULTS` / `RULE_EXPLANATION_DEFAULTS` / `initial_receipt_summary` |
| `engine/exporters/template_exporter.py` | 标准化 6 页签中文 Excel 模板（表头加粗冻结、说明行、枚举下拉、隐藏元数据页签登记示例行号） |
| `engine/parsers/excel_importer.py` | 两阶段 dry-run 预检 + 原子导入，支持 `create_case` / `update_anchors` |
| `engine/adapters/cdm_uns_adapter.py` | `CDM_UNS` 静态快照只读适配器 + `coverageReport`（零网络） |
| `web/api/routers/import_cases.py` | #28–#34 七个 REST 接口 |
| `tests/test_case_builder.py` | 18 例 |
| `tests/test_excel_import.py` | 18 例 |
| `tests/test_cdm_uns_adapter.py` | 16 例 |
| `docs/evidence/stage4a1-verification.md` | 本留档 |

修改：

| 相对路径 | 说明 |
| :--- | :--- |
| `web/api/main.py` | 注册 `import_cases.router`；描述改为「阶段 4A-1：34 个 REST 接口」 |
| `web/api/schemas.py` | 追加 `CreateCaseRequest`（`extra="forbid"`） |
| `tests/test_api.py` | 扩充 4A-1 十个接口级用例（含 34 条路由清点断言） |

> 用户自有改动（**本阶段未触碰、未提交**）：`GEMINI.md`、`docs/README.md`（modified）、`docs/stage4a-case-authoring-and-import-design.md`（untracked）。

## 3. REST 接口清点（27 → 34）

| # | 方法与路径 | 成功码 | 关键守卫 |
| :--- | :--- | :--- | :--- |
| 28 | `POST /api/cases` | 201 | 非法编号 400 `INVALID_PATH_PARAM`；与只读基准/示例或工作区重名 409 `CASE_ALREADY_EXISTS`；`ValueError` → 400 `INVALID_PARAMETER`；契约违规走全局 422；响应只回业务摘要，不外泄绝对路径 |
| 29 | `GET /api/templates/excel` | 200 | `?withSamples=true|false`；`Content-Disposition: attachment`；xlsx MIME |
| 30 | `POST /api/cases/import/excel` | dry-run 200 / create 201 / update 200 | `ExcelImportError` 按 `error_code` 映射 413 / 400；重名 409；非 dry-run 且 `valid=false` → 422 `IMPORT_VALIDATION_FAILED` + issues；`authorityStatusDefault=approved` 被拒 |
| 31 | `POST /api/cases/import/cdm-uns` | 同上 | 手工解析 body（同时支持 `multipart/form-data` 与 JSON；JSON 缺 `snapshot` 键时取去掉控制键后的整包）；非法 JSON / 非法表单体 → 400 `INVALID_SNAPSHOT`（**不落兜底 500**） |
| 32 | `POST /api/cases/{case_id}/assets/floorplan` | 201 | 只读案例 403；> 10 MB 413；仅 png/jpg/jpeg/webp；Pillow 实际解码且**实际格式须与扩展名一致**；边长 ≤ 8192 px；落盘名 `floorplan_<sha256 前 8 位>.<ext>`（不用用户原始文件名） |
| 33 | `GET /api/cases/{case_id}/assets/{filename}` | 200 | 文件名正则 + `resolve()` 双重防穿越，非法 400 `INVALID_PATH_PARAM`、缺失 404 `ASSET_NOT_FOUND` |
| 34 | `DELETE /api/cases/{case_id}` | 200 | 只读 403 `FORBIDDEN_READONLY_BENCHMARK`、不存在 404；清理工作区目录含 `assets/`；**不清 SQLite 回执** |

## 4. 回归与冒烟原始结果

### 4.1 `ruff`

```
$ python -m ruff check engine web scripts tests
All checks passed!
ruff exit=0
```

### 4.2 `pytest`（全量）

```
$ python -m pytest
........................................................................ [ 42%]
........................................................................ [ 85%]
........................                                                 [100%]
168 passed in 26.80s
```

### 4.3 真实 `uvicorn` 冒烟（隔离到 `%TEMP%\layout-4a1-smoke`）

环境变量：`LAYOUT_PROJECT_ROOT=C:\AI\Layout`、`LAYOUT_BENCHMARKS_DIR` / `LAYOUT_EXAMPLES_DIR` 指向仓库只读目录，`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向 `%TEMP%\layout-4a1-smoke\uvicorn-workspaces` 与 `uvicorn-layout.db`；端口 `8765`。驱动脚本：`%TEMP%\layout-4a1-smoke\smoke_http.py`（`httpx`，不入库）。

```
health ready=True pid=42560
health: {'status': 'ok', 'engineVersion': '0.1.0', 'caseCount': 1}
openapi: 业务路径 32 条 / 操作 34 个
template bytes: 14039
create case: {'caseId': 'http-smoke-01', 'caseName': '真实冒烟车间', 'source': 'workspace', 'isReadOnly': False, 'hasWorkspace': True, 'scenarioCount': 1, 'scenarioIds': ['s01_baseline'], 'floorWidthM': 40.0, 'floorLengthM': 24.0, 'evaluationPeriod': 'per_day', 'dataOrigin': 'production'}
excel dry-run summary: {"caseId": "demo-shop-01", ..., "roleCount": 3, "materialCount": 1, "equipmentCount": 2, "flowCount": 2, "ruleCount": 1, "stagedRoleIds": ["role-qa-final"], "errorCount": 0, "warningCount": 1}
excel commit receipt: rcpt-20261225-a0c693682791 unreachable: 0
cdm-uns dry-run coverage: {"manufacturingRoles": 2, ..., "handlingEquipmentProfiles": 1, "materialFlowSpecs": 1, ...}
cdm-uns commit caseId: uns-http-01
floorplan: {'filename': 'floorplan_0e939d9e.png', 'url': '/api/cases/http-smoke-01/assets/floorplan_0e939d9e.png', 'widthPx': 96, 'heightPx': 64, 'sizeBytes': 208}
workspaces after smoke: ['demo-shop-01', 'uns-http-01']
HTTP SMOKE OK
smoke exit=0
--- uvicorn stderr tail ---
INFO:     Started server process [42560]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8765 (Press CTRL+C to quit)
```

实测覆盖：模板下载（xlsx MIME + `PK` 魔数）、新建案例 201 与重名 409、Excel dry-run 零写盘 → 落盘 201 + 初始回执（`unreachable=0`）、CDM_UNS JSON 预检 + multipart 落盘、底图上传 201 → 读回字节一致、只读基准上传 403、工作区案例删除后目录消失。

### 4.4 基准 9 份 JSON SHA-256（零变动）

```
benchmark json count: 9
  anchors.json 6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452
  assumptions.json 5fff2a9d60501471255ad5c02fd7501823ce49198aa3018492f492b484cc7b48
  scenarios/s01_baseline/views/blender_3d.json 3299330b081bf2493fea9f3f045989cb871427e31019398e224e3bab02058b56
  scenarios/s01_baseline/views/heatmap_viz.json 9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779
  scenarios/s01_baseline/views/layout_2d.json ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb
  scenarios/s02_improved/views/heatmap_viz.json 9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779
  scenarios/s02_improved/views/layout_2d.json 7a3ffbc4f940a0253361bb187789cd842bf4e8c865e690a6d28604f81a7fc600
  scenarios/s02_improved/views/solver_opt.json 1142f6832a57b614b333ab02200daaab22d1ba377de5d5a286e2a4837185e391
  scenarios/s03_fault_injection/views/layout_2d.json 50463ff81cdfaae43aa2875e5b075cc7d85d7425908cfb65f6e20f8700781157
schema count: 19
anchors.json OK: True
s01 layout OK: True
output/workspaces exists: False | entries: []
```

### 4.5 工作区与 Git 状态

```
$ git status --porcelain
 M GEMINI.md                       ← 用户自有，本阶段未触碰
 M docs/README.md                  ← 用户自有，本阶段未触碰
 M tests/test_api.py
 M web/api/main.py
 M web/api/schemas.py
?? docs/stage4a-case-authoring-and-import-design.md   ← 用户自有设计文档
?? engine/adapters/cdm_uns_adapter.py
?? engine/exporters/template_exporter.py
?? engine/parsers/case_builder.py
?? engine/parsers/excel_importer.py
?? tests/test_case_builder.py
?? tests/test_cdm_uns_adapter.py
?? tests/test_excel_import.py
?? web/api/routers/import_cases.py

$ git log --oneline -1
f43fd4b fix(ui): 清零第三方审计 2 项 P1 + 4 项 P2 前端问题
```

## 5. 新增测试覆盖要点

- `tests/test_case_builder.py`（18 例）：空白包 5 文件结构与 11 个空锚点集合、契约门禁、重名冲突零暂存残留、非法入参零写盘、三个可选开关（参考设备 / 环形主通道 / 概念性尖峰假设恒为未批准）、`slugify` 确定性、`IdRegistry` 去重、暂存带网格排布与避让、越界 `StagingSpaceError`、`compose_layout_with_staging`、`update_workspace_case_anchors`（保留坐标 + 同步 revision、新增入暂存带、移除清理 placements 与 `flowOverrides`、门禁失败回滚零残留）、`initial_receipt_summary` 成功与降级。
- `tests/test_excel_import.py`（18 例）：模板 6 业务页签 + 隐藏元数据页签、冻结首行、说明行、下拉数量、表头别名归一化；dry-run 严格零写盘、逐行中文报错（行级与契约级分离断言）、空模板与「忽略示例行」失败、原子落盘 5 文件 + 12 项 metrics 回执、失败提交零写盘、重名 dry-run 记 error / 落盘抛 `CaseConflictError`、只读重名拒绝、扩展名 / 体积 / `approved` 守卫、`update_anchors` 保留坐标与既有 assumptions、新增工位一律入暂存带、目标案例不存在在**预检阶段**即报错。
- `tests/test_cdm_uns_adapter.py`（16 例）：集合别名映射与 `coverageReport` 统计、未知集合与多余字段登记、默认值补齐 → `authorityStatus=candidate_not_approved`、字段完整对象保留 `field_verified`、派生流线 `RT-01#step1->step2` 与 `enterprise_extension`、直映流线优先于派生、无法解析对象跳过且不写锚点、**零网络**（打桩 `socket` 断言不得调用）、两阶段预检与落盘、重名冲突、只读重名、`update_anchors` 替换主锚点并保留坐标、非法 JSON / 超限 / 非法 mode / 空快照守卫。
- `tests/test_api.py`（扩充 10 例）：34 条业务路由清点与描述断言、新建案例业务摘要与 409/400/422、只读基准对上传/删除/更新的 403、模板下载、Excel 两阶段与三类守卫、CDM_UNS JSON + multipart + 冲突 + 非法 JSON 400、底图上传/读回/伪装文件/格式不符/不支持扩展名/超限/非法文件名/缺失、删除工作区案例后基准哈希不变。

## 6. 与设计文档的细微偏差 / 待拍板项

实现层决策（均已在代码注释与本留档中显式记录，**未改动任何冻结资产**）：

1. **导入建案默认生成环形主通道**：Excel 6 页签与 CDM_UNS 快照均不含走廊数据，落盘时默认生成距四壁内缩 2.0 m、净宽 3.5 m、限高 4.5 m、4 节点 4 边的环形通道（`include_perimeter_aisle` 可关）。
2. **示例行标记放在隐藏元数据页签** `_模板元数据`，不在业务页签塞额外标记列；「忽略示例行」开关据此实现。
3. **文件守卫映射**：Excel 超 5 MB → 413、扩展名非法 → 400；CDM_UNS 超 5 MB → 413、非法 JSON → 400。
4. **重名策略**：dry-run 记 error issue（零写盘），非 dry-run 抛 `CaseConflictError` → 409。
5. **默认值口径**：层级留空默认 `unspecified`、`workUnit` 默认取 `roleCode`；CDM_UNS 缺 `flowFactor` 默认 1.0 并记入 `defaultedFields`（缺物料 / 设备 / 车次 / 密切度则跳过该对象）。
6. **`update_anchors` 语义**：新增工位一律入暂存带、不采用台账坐标、不做越界校验、不建布局；目标案例既有 `assumptions` 保留（6 页签台账不含假设数据，避免误删）。
7. **落盘后初始评估失败只降级**：返回 `receiptSummary=null` + `evaluationWarnings`，不回滚已落盘案例。
8. **#31 手工解析 body**（同时支持 multipart 与 JSON）；非法 JSON / 非法表单体一律 400 `INVALID_SNAPSHOT`，不落兜底 500。
9. **底图要求 Pillow 实际格式与扩展名一致**（拒绝伪装文件）；落盘名用内容哈希前缀，不使用用户原始文件名。
10. **`DELETE /api/cases/{case_id}` 不清 SQLite 回执**（仅清理工作区目录与 `assets/`）。
11. **本轮补强（相对设计文档的加固）**：`update_anchors` 在**预检阶段**即校验目标案例存在（Excel 与 CDM_UNS 均已加），避免「预检通过、落盘才 404」。
12. **路由 401/403 口径**：只读判定统一复用 `deps.case_dirs` 的 `source != workspace`，错误码 `FORBIDDEN_READONLY_BENCHMARK`。

仍待拍板（与 4A-1 无关，承接自阶段 3）：寻优页候选槽位表 `slot-*` 编号是否做业务视角脱敏（前端，属 4A-2 范围）。

## 7. 未做的事（边界声明）

- 未执行 `git commit` / `git push`；`HEAD` 仍为 `f43fd4b`。
- 未改动 `web/ui/`（4A-2 范围）；未新增第三方依赖。
- 未改动 `profiles/`（19 份 schema）、`cases/benchmarks/bm_mfg_wh_01/`（9 份 JSON）、`docs/pdf/`、`data/raw/`。
- 未写入项目 `output/`；测试用 `tmp_path`、冒烟用 `%TEMP%\layout-4a1-smoke`。
- 未触碰用户自有改动（`GEMINI.md`、`docs/README.md`、设计文档）。
