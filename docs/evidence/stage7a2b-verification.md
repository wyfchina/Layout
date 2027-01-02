# 阶段 7A-2b 验证证据：update_anchors 全案配置替换事务 + 完整目录清单哈希 + previewToken + 共享写锁 + 单 worker 门禁

- 范围：新增 `engine/parsers/workspace_manifest.py`、`engine/parsers/case_lock.py`、
  `tests/test_7a2b_update_transaction.py`；修改 `engine/parsers/case_builder.py`、
  `engine/parsers/excel_importer.py`、`web/api/main.py`、`web/api/deps.py`、
  `web/api/routers/{import_cases,scenarios,optimize,advanced_solvers,dxf_import,logistics_simio}.py`、
  `tests/test_excel_import.py`
- 结论：代码实施完成，专项测试、全量回归、ruff、静态核对与隔离 HTTP 冒烟全部通过；
  独立复审结论为「业务实现可放行」，唯一测试环境可移植性问题已修正并复验（见 §10）；
  按用户确认实施最小加固后**提交并推送 `origin/main`**（见 §11）
- 复审基线：`HEAD = a671a88`（7A-2a，父 `f4be4b8` = 7A-1，均未 push）；本轮改动全部在工作树
- 行号说明：本文所有行号取自**当前工作树**，后续任何编辑都会使其偏移，复核时请以符号名定位

## 1. 实现总览

### 1.1 无歧义完整目录清单哈希（`engine/parsers/workspace_manifest.py`，新增）

- `build_workspace_manifest(case_dir)`（:66）递归遍历案例目录**全部条目**，返回
  `{"schema": "layout-workspace-manifest-v1", "dirs": [...], "files": [{"path","size","sha256"}, ...]}`：
  - `dirs` 含**空子目录**，相对路径统一正斜杠，严格字典序升序；
  - `files` 按 `path` 严格字典序升序，逐文件记录字节长度与 SHA-256（1 MiB 分块读盘）。
- 门禁**不跳过、不降级**，命中即抛 `WorkspaceIntegrityError`（:35，`error_code = WORKSPACE_INTEGRITY_ERROR`，:29）：
  案例根自身是符号链接 / 不存在或非目录 / 解析失败；任一条目是符号链接（:113）；
  `resolve()` 越出案例目录边界（:126）；既非普通文件也非目录（:140）；
  任何读盘 `OSError`（`scandir` :104、文件读取 :60、路径解析 :121）。
- `compute_workspace_case_version(case_dir)`（:155）= 清单对象经
  `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`（`_stable_json` :150）
  序列化后的总 SHA-256，即 `targetCaseVersion`。
- `compute_preview_token(...)`（:161）= 五键稳定 JSON 的总 SHA-256：
  `targetCaseId` + `targetCaseVersion` + 上传 `.xlsx` 原始字节 SHA-256 + `ignoreSampleRows` + `authorityStatusDefault`。

### 1.2 共享写锁（`engine/parsers/case_lock.py`，新增）

- `canonical_case_key(case_dir)`（:34）= `os.path.normcase(str(Path(dir).resolve()))`
  （Windows 归一大小写，避免同一目录因大小写差异拿到两把锁；目录不存在时同样可解析）。
- `workspace_case_write_lock(case_dir, *, blocking=True)`（:49）：进程内按规范路径注册的
  `threading.RLock`（**可重入**，路由层与引擎层嵌套获取不自锁），`yield` 是否拿到锁；
  `blocking=False` 立即返回，供并发自检与测试使用。
- 跨进程互斥由 `web/api/main.py` 的 lifespan 排他锁兜底（见 §1.5）。

### 1.3 引擎层事务

- `write_case_package`（`case_builder.py`）：冲突检查 → 暂存 → 校验 → 落盘整体包进
  `with workspace_case_write_lock(target)`（:650）。
- `update_workspace_case_anchors` 拆为公有 wrapper（存在性检查 + 加锁后委派，:783）与
  `_update_workspace_case_anchors_locked`（事务本体，:795）；新增 `case_meta_updates` /
  `period_conversion_updates`：暂存阶段从 `target/case.yaml` 读**最新**值，只覆盖显式提供的键，
  换算参数逐键合并进既有 `periodConversion` 后写回暂存 `case.yaml`；未提供的列一律保留。
- `excel_importer.import_excel` 拆为公有 wrapper（:1398，新增 `preview_token` 形参）与
  `_import_excel_core`（:1484）。`mode="update_anchors"` 的提交路径顺序：
  1. token 缺失 / 空白 → `PreviewTokenRequiredError`（:1455，零写盘）；
  2. 目标 `case.yaml` 不存在 → 沿用 core 既有「目标不存在」错误路径（:1461，零写盘）；
  3. 进入 `workspace_case_write_lock(target_dir)`（:1466）→ 重算目录清单与期望 token，
     失配即 `PreviewStaleError`（:1475）→ 锁内调 core（:1481）。
  - 预检（`dry_run=True`）严格只读，返回 `targetCaseVersion` / `previewToken`（:1441–:1453；
    目标不存在时不发放 token）。
- `staleHint`（:1636）同时提示「历史治理签认转 stale」与「Simio 校准 `isStale=true`」。

### 1.4 路由层

- `deps.py` 新增 `workspace_write_lock(case_id, settings)`（:102）路由级依赖；
  `optimize.py` 新增 `adopt_workspace_write_lock(job_id, settings)`（:148，按 job 行解析出的 `caseId` 取同一把锁）。
- 16 条路由挂 `dependencies=[Depends(...)]`，3 条走引擎层锁，合计 **19 个工作区写盘入口**（见 §2）。
- `#30` 新增 `previewToken: str | None = Form(default=None)`（`import_cases.py:232`，向后兼容），
  并映射四个新错误码（:257–:264）。

### 1.5 单 worker 门禁（`web/api/main.py` lifespan）

- `assert_single_worker_config()`（:51）：读 `WEB_CONCURRENCY` / `UVICORN_WORKERS`（:45），
  `> 1` 或非整数即抛中文 `RuntimeError` 拒绝启动。
- `acquire_workspaces_process_lock(workspaces_dir)`（:116）：以
  `sha256(str(workspaces_dir.resolve()))[:16]` 在 `tempfile.gettempdir()` 建锁文件（:72，
  **不污染 `output/`**），非阻塞 OS 排他锁（Windows `msvcrt.locking` / POSIX `fcntl.flock`，:78）；
  进程内引用计数 `_PROCESS_LOCKS`（:48）使同进程多个 lifespan 不互斥；
  `release_workspaces_process_lock`（:136）优雅释放。
- `lifespan`（:149）优先取 `app.dependency_overrides[get_settings]`，否则 `get_settings()`
  （保证测试隔离、且不与运行中的开发服务器抢同一 `workspaces_dir` 锁）；`app = FastAPI(..., lifespan=lifespan)`（:172）。
- **路由数仍为 52**（本轮未增删路由）。

### 1.6 禁静默切周期

- `_assert_period_unchanged(...)`（`excel_importer.py:1365`）在 core 内 `parse_project` 之后重读**最新**
  `case.yaml` 核对 `evaluationPeriod`（调用点 :1548）：预检以 error issue 暴露
  （`code = PERIOD_SWITCH_NOT_ALLOWED_IN_EXCEL_UPDATE`），提交抛 `PeriodSwitchNotAllowedError`。
- `_period_switch_message`（:1352）三段式中文提示：现状 → 必须走**专用切周期治理流程** → 可执行的下一步。
- 台账「评价周期」**留空视为未企图切周期**（更新模式从不写入 `evaluationPeriod`），不触发门禁；
  显式填写且与案例不一致才阻断。
- `_explicit_case_meta_updates`（:1333）只取 Excel **显式填写**的口径 / 日历列；旧模板缺列或留空一律不更新。

### 1.7 旧回执保留与治理 / Simio 三方失效闭环

- 更新事务只替换案例目录配置，**不覆盖历史回执**：SQLite receipts 行数不变、旧回执 `payload` 逐字节未变，
  新回执另起编号（实测行数 N → N+1，新编号 ≠ 旧编号）。
- 更新后三方联动失效：#27 治理签认转 `stale`、#10 `isStale=True`、#23 Simio `calibration.isStale=True`。

## 2. 19 条工作区写盘路由的锁接入（当前工作树行号）

路由级（16 条，`dependencies=[Depends(...)]`）：

| # | 方法 | 路径 | 依赖 | 路由定义 | 锁挂载行 |
| --- | --- | --- | --- | --- | --- |
| 1 | POST | `/api/cases/{case_id}/assets/floorplan` | `workspace_write_lock` | `import_cases.py:342` | `:346` |
| 2 | DELETE | `/api/cases/{case_id}` | `workspace_write_lock` | `import_cases.py:437` | `:440` |
| 3 | POST | `/api/cases/{case_id}/scenarios/{scenario_id}/clone` | `workspace_write_lock` | `scenarios.py:374` | `:378` |
| 4 | DELETE | `/api/cases/{case_id}/scenarios/{scenario_id}` | `workspace_write_lock` | `scenarios.py:446` | `:449` |
| 5 | PUT | `.../views/layout_2d` | `workspace_write_lock` | `scenarios.py:532` | `:535` |
| 6 | PUT | `.../views/heatmap_viz` | `workspace_write_lock` | `scenarios.py:570` | `:573` |
| 7 | POST | `.../elements/station` | `workspace_write_lock` | `scenarios.py:601` | `:604` |
| 8 | POST | `.../elements/flow` | `workspace_write_lock` | `scenarios.py:679` | `:682` |
| 9 | DELETE | `.../elements/station/{role_id}` | `workspace_write_lock` | `scenarios.py:724` | `:727` |
| 10 | DELETE | `.../elements/flow/{flow_id}` | `workspace_write_lock` | `scenarios.py:798` | `:801` |
| 11 | PUT | `.../elements/from-to-matrix` | `workspace_write_lock` | `scenarios.py:878` | `:881` |
| 12 | PUT | `.../views/solver_opt` | `workspace_write_lock` | `optimize.py:155` | `:158` |
| 13 | POST | `/api/jobs/{job_id}/candidates/{rank}/adopt` | `adopt_workspace_write_lock` | `optimize.py:447` | `:451` |
| 14 | POST | `.../import/hexaly-excel` | `workspace_write_lock` | `advanced_solvers.py:138` | `:141` |
| 15 | POST | `.../import/dxf` | `workspace_write_lock` | `dxf_import.py:73` | `:76` |
| 16 | POST | `.../import/simio` | `workspace_write_lock` | `logistics_simio.py:211` | `:214` |

引擎层（3 条，落盘函数自身加锁）：

| # | 方法 | 路径 | 受锁函数 | 路由定义 | 加锁位置 |
| --- | --- | --- | --- | --- | --- |
| 17 | POST | `/api/cases` | `write_case_package` | `import_cases.py:156` | `case_builder.py:650` |
| 18 | POST | `/api/cases/import/excel` | `import_excel`（wrapper） | `import_cases.py:224` | `excel_importer.py:1466` |
| 19 | POST | `/api/cases/import/cdm-uns` | `import_snapshot` → `write_case_package` / `update_workspace_case_anchors` | `import_cases.py:277` | `cdm_uns_adapter.py:1491` / `:1501` → `case_builder.py:650` / `:783` |

依赖定义：`web/api/deps.py:102`（`workspace_write_lock`）、`web/api/routers/optimize.py:148`（`adopt_workspace_write_lock`）。

## 3. 新增错误码与 HTTP 映射

| 错误码 | 异常类（定义） | HTTP | 触发条件 | 写盘语义 |
| --- | --- | --- | --- | --- |
| `PREVIEW_TOKEN_REQUIRED` | `PreviewTokenRequiredError`（`excel_importer.py:118`） | 422 | `update_anchors` + `dryRun=false` 缺 token / 空白 | 零写盘、零建库 |
| `PREVIEW_STALE` | `PreviewStaleError`（:125） | 409 | 锁内重算目录清单后 token 失配 | 零写盘、零建库 |
| `PERIOD_SWITCH_NOT_ALLOWED_IN_EXCEL_UPDATE` | `PeriodSwitchNotAllowedError`（:132） | 422 | 台账显式填写评价周期且与案例不一致 | 零写盘、零建库 |
| `WORKSPACE_INTEGRITY_ERROR` | `WorkspaceIntegrityError`（`workspace_manifest.py:35`） | 409（**自定**，见 §7.3） | 清单门禁失败（符号链接 / 越界 / 非普通条目 / 读盘 `OSError`） | 零写盘 |

错误码常量：`excel_importer.py:105` / `:106` / `:107`；三个异常类均继承 `ExcelImportError` 并在 `__all__` 导出。
路由映射：`web/api/routers/import_cases.py:257–:264`。

## 4. 验收硬断言逐条对应（`tests/test_7a2b_update_transaction.py`，23 项全绿）

| # | 验收硬断言 | 覆盖测试（行号） | 结果 |
| --- | --- | --- | --- |
| 1 | 清单摘要稳定，且对文件**增 / 改 / 删 / 空子目录**均敏感 | `test_manifest_version_is_stable_and_sensitive_to_every_change`（:271） | 通过 |
| 2 | 符号链接条目立即中止 | `test_manifest_aborts_on_symlink_entry`（:321） | 通过 |
| 3 | 既非普通文件也非目录的条目立即中止 | `test_manifest_aborts_on_non_regular_entry`（:338） | 通过 |
| 4 | `resolve()` 越出案例目录边界立即中止 | `test_manifest_aborts_when_resolved_path_escapes_case_dir`（:354） | 通过 |
| 5 | 读盘 `OSError` 立即中止（不跳过、不降级） | `test_manifest_aborts_on_read_oserror`（:375） | 通过 |
| 6 | token 绑定 version / 上传字节 / `ignoreSampleRows` / `authorityStatusDefault` | `test_preview_token_binds_version_upload_bytes_and_switches`（:389） | 通过 |
| 7 | 缺 token（`None` / `""` / `"   "`）422 且零写盘；预检零写盘；合法提交 200 | `test_commit_requires_preview_token_and_preview_is_zero_write`（:411） | 通过 |
| 8 | 引擎层缺 token 抛异常且零写盘 | `test_engine_commit_without_token_raises_and_writes_nothing`（:439） | 通过 |
| 9 | 跨入口过期三类（#08 保存布局、#32 上传底图改 `assets/`、#51 导入 Simio 改 `views/des_sim.json`）全部 409 `PREVIEW_STALE`，另一入口写入零丢失 | `test_token_invalidated_by_three_other_write_entries`（:464） | 通过 |
| 10 | 两线程同一 token 恰 1 成功 + 1 stale | `test_two_threads_with_same_token_yield_exactly_one_commit`（:540） | 通过 |
| 11 | #30 与 #08 屏障竞争串行：`validate_case_package == []`、无 `.staging-*` / `.backup-*` 残骸、#08 改动完好 | `test_update_and_layout_save_barrier_competition_is_serialized`（:582） | 通过 |
| 12 | 禁静默切周期（引擎层抛异常 + 零写盘 + 零建库） | `test_period_switch_is_blocked_with_zero_write`（:633） | 通过 |
| 13 | 禁静默切周期（HTTP 422 + 零写盘） | `test_period_switch_over_http_returns_422`（:663） | 通过 |
| 14 | 旧 4A 模板（清空 8 个项目可选列 + 规则可选列）更新后 `prFtOverlapStatus` / `periodConversion` / `defaultPhysicalFlowScope` / `defaultRankingMetric` / `evaluationPeriod` 全部保留 | `test_old_template_update_keeps_existing_overlap_status_and_period_conversion`（:685） | 通过 |
| 15 | `dryRun=true` / 422 / 409 / 403 在 `tmp_path/"nonexistent"/"layout.db"` 下不创建父目录与 SQLite | `test_preview_and_failures_never_create_parent_dir_or_sqlite`（:743） | 通过 |
| 16 | 注入暂存校验失败（`ContractIssue`）→ 暂存清理、目标目录全文件 SHA-256 不变 | `test_staging_validation_failure_cleans_staging_and_keeps_target`（:792） | 通过 |
| 17 | 注入替换前异常（`_land_staging` 抛 `OSError`）→ 目标目录全文件 SHA-256 不变 | `test_replace_failure_before_landing_keeps_target_bytes`（:821） | 通过 |
| 18 | 19 个写入口覆盖同一把锁（16 路由级依赖名断言 + 3 引擎层源码断言 + 总数 19） | `test_nineteen_workspace_write_routes_take_the_same_case_lock`（:880；清单常量 `ROUTE_LEVEL_LOCKED` :854 / `ENGINE_LEVEL_LOCKED` :873） | 通过 |
| 19 | 锁按规范路径且可重入；跨线程非阻塞获取失败 | `test_lock_is_keyed_by_canonical_path_and_reentrant`（:913） | 通过 |
| 20 | `WEB_CONCURRENCY=2` / `UVICORN_WORKERS=2` 抛中文异常，`TestClient(app)` 启动被拒 | `test_worker_env_gate_rejects_multi_worker`（:947） | 通过 |
| 21 | 同进程引用计数可重复获取（多个 lifespan 不互斥） | `test_same_process_refcount_allows_multiple_lifespans`（:970） | 通过 |
| 22 | 两子进程同 `workspaces_dir`：第二个被拒；锁文件在系统临时目录、`output/` 无 `*.lock` | `test_second_process_on_same_workspaces_dir_is_rejected`（:983） | 通过 |
| 23 | 真实回执不覆盖 + 三方失效闭环（#08 旧回执 N → #24 治理 `cleared` → #51 Simio `isStale=False` → #30 预检 + 提交改「年周期数」→ 回执摘要含 `policyVersion` / `configSnapshot` / `metricSummary` / `inputHashes.effectiveConfigSha256` 且 receipts 行数不变 → #27 转 `stale`、#10 `isStale=True`、#23 `calibration.isStale=True` → 再次 #08：行数 N+1、新编号 ≠ 旧、旧 `payload` 逐字节未变） | `test_receipts_preserved_and_governance_simio_invalidated_after_update`（:1035） | 通过 |

既有 4A 单测两阶段化（`tests/test_excel_import.py`，18 项全绿）：新增 `_preview_token()` 助手；
`test_update_anchors_keeps_placements_and_assumptions`、`test_update_anchors_stages_newly_added_role`
改为「先预检取 token → 再提交」；`test_update_anchors_requires_existing_target`
补充「缺 token → `PreviewTokenRequiredError`（零写盘）」与「带 token 仍走既有目标不存在路径」。

## 5. 本机复验结果

- 专项：`tests/test_7a2b_update_transaction.py` **23 passed**（10.70s）；`tests/test_excel_import.py` **18 passed**。
- 全量：`python -m pytest -o addopts="" -q -rs` → **708 passed / 1 skipped / 0 failed**（178.13s）。
  唯一 skip：`tests/test_reproducibility_7a1.py:1009`（当前环境 Gurobi 可用，只覆盖无许可报错分支）。
  **该结果在收尾 4 处 ruff import 修正之后重跑取得**（`deps.py`、`case_builder.py` 交换 import 顺序；
  删除 `excel_importer.py` 未用的 `WorkspaceIntegrityError` import；删除测试文件未用的 `PERIOD_CONVERSION_COLUMNS`）。
- **默认编码环境复验（不设 `PYTHONUTF8` / `PYTHONPATH`；实测 `locale.getpreferredencoding()=cp936`、
  `sys.stdout.encoding=gbk`）**：专项 **23 passed**（14.37s）、`7a2b + test_excel_import` **41 passed**（23.37s）、
  全量 **708 passed / 1 skipped**（126.60s，附加 `-o faulthandler_timeout=90 -v`）。
  该环境此前会让 `test_second_process_on_same_workspaces_dir_is_rejected` 因父进程按 GBK 解码子进程 stderr 而失败，
  已在测试内显式 `encoding="utf-8"` 修正（见 §10.1）；本节结论以默认环境为准。
- **最小加固后复验（默认编码环境，见 §10.2）**：`7a2b + test_excel_import` **41 passed**（11.39s）、
  全量 **708 passed / 1 skipped**（112.60s，附加 `-o faulthandler_timeout=90`）；
  `ruff check tests/test_7a2b_update_transaction.py` → All checks passed。
- `python -m ruff check . --exclude .audit-deps --output-format=concise`：仅 **2 条 `I001` 基线**
  （`integrations/cdm_uns/bundle_importer.py:12`、`tests/test_bl006_cdm_uns_integration.py:3`），**新增 0**。
  （`.audit-deps/` 为复审方遗留 13001 条噪声，按约定排除、原样保留、不纳入提交。）
- 静态核对 `verify_static.py`：`SCHEMA files=19 errors=0`、`FROZEN files=13 mismatch=0`、
  `ROUTES current=52 expected=52`（missing / extra 均为空）。
- 隔离 HTTP 冒烟（`uvicorn --workers 1`，仓库外脚本 `$env:TEMP\layout_7a2b_smoke.ps1`，可丢弃）：

| 检查项 | 实测 |
| --- | --- |
| `GET /api/health` | 200 |
| `GET /api/cases` | 2 条 |
| 模板下载 | 14667 字节 |
| `POST /api/cases`（create） | 201，`caseId = demo-shop-01` |
| `#30` 预检（`dryRun=true`） | 200，`previewToken` / `targetCaseVersion` 各 64 位十六进制 |
| `#30` 提交缺 token | 422 `PREVIEW_TOKEN_REQUIRED` |
| `#30` 提交带 token | 200，`policyVersion = 7a.1`、`keptPlacementCount = 3` |
| 工作区内容 | 仅 `demo-shop-01`；`layout.db` 未创建 |
| 同 `workspaces_dir` 第二进程 | exit code 3，中文门禁「单 worker 部署门禁：同一 workspaces_dir … 已被另一个工作进程持有排他锁」 |
| `WEB_CONCURRENCY=2` | exit code 3，中文门禁「单 worker 部署门禁：检测到 WEB_CONCURRENCY=2（> 1），拒绝启动」 |
| `output/` 下 `*.lock` | 0 |

- 前端 `web/ui` 本轮未改动，未重跑 build / vitest。
- 依赖环境：Python 3.12（Gurobi 有许可）；pytest 需 `-o addopts=""`；脚本需 `PYTHONUTF8=1`，仓库外脚本需 `PYTHONPATH=C:\AI\Layout`。

## 6. 本轮改动文件（相对仓库根目录）

- `engine/parsers/workspace_manifest.py`（新增：`MANIFEST_SCHEMA` / `WORKSPACE_INTEGRITY_ERROR` /
  `WorkspaceIntegrityError` / `build_workspace_manifest` / `compute_workspace_case_version` /
  `compute_preview_token` / `_stable_json`）
- `engine/parsers/case_lock.py`（新增：`canonical_case_key` / `workspace_case_write_lock`）
- `engine/parsers/case_builder.py`（`write_case_package` 加锁；`update_workspace_case_anchors` wrapper +
  `_update_workspace_case_anchors_locked`；`case_meta_updates` / `period_conversion_updates` 与 `case.yaml` 合并；
  `staleHint` 文案；import 顺序按 ruff 修正）
- `engine/parsers/excel_importer.py`（`import hashlib` / `import yaml`；7A-2b 错误码与三个异常类；
  `provided_project_labels` / `evaluation_period_provided`；`_explicit_case_meta_updates` /
  `_period_switch_message` / `_assert_period_unchanged`；`import_excel` wrapper + `_import_excel_core`；
  `preview_token` 形参；update 分支传参；`staleHint` 新文案；`__all__` 导出三个新异常类）
- `web/api/main.py`（`WORKER_ENV_KEYS` / `_PROCESS_LOCKS` / `assert_single_worker_config` /
  `workspaces_lock_path` / `_acquire_os_lock` / `_release_os_lock` /
  `acquire_workspaces_process_lock` / `release_workspaces_process_lock` / `lifespan` / `app = FastAPI(..., lifespan=lifespan)`）
- `web/api/deps.py`（`workspace_write_lock` 路由级依赖）
- `web/api/routers/import_cases.py`（`#30` 新增 `previewToken` 表单参数与四个新错误码映射；
  `#32` 底图上传与 `#34` 删除案例加路由级写锁）
- `web/api/routers/scenarios.py`（9 条写路由加 `dependencies=[Depends(workspace_write_lock)]`）
- `web/api/routers/optimize.py`（`PUT .../views/solver_opt` 路由级锁；新增 `adopt_workspace_write_lock` 并挂到 adopt 路由）
- `web/api/routers/advanced_solvers.py`、`web/api/routers/dxf_import.py`、`web/api/routers/logistics_simio.py`
  （各 1 条导入写路由加路由级锁）
- `tests/test_7a2b_update_transaction.py`（新增，23 项；含 `ROUTE_LEVEL_LOCKED`（16）与 `ENGINE_LEVEL_LOCKED`（3）路由清单常量；
  独立复审后追加 2 处子进程 `encoding="utf-8"`（§10.1），并按用户确认对屏障竞争用例做最小加固（§10.2））
- `tests/test_excel_import.py`（三个 4A `update_anchors` 单测改为两阶段流程 + `_preview_token()` 助手）
- `docs/evidence/stage7a2b-verification.md`（本文件，新增）

未触碰 / 保持未跟踪：`cases/benchmarks/`（13 份冻结基准）、`docs/pdf/`、`data/raw/`、`output/`、`web/ui/`、
`.audit-deps/`、`docs/hex/`、`docs/manufacture/`（按约定排除，不纳入提交）。
策略层 `engine/solvers/metric_policy.py` 与 `engine/solvers/period_switch.py` **本轮未修改**。

## 7. 指令与仓库不一致处的采用口径

1. 指令中的 `passed_with_ack` 在仓库内**不存在**：治理门控状态只有 `pending | cleared | stale`；
   本轮「签认完成」= `gateStatus == "cleared"`。
2. 指令「#19 改 `solver_opt.json`」与文档不符（文档 #19 = `GET /api/jobs/{job_id}`）；
   实际写入口为 `PUT /api/cases/{case_id}/scenarios/{scenario_id}/views/solver_opt`（§2 第 12 行）。
3. `WORKSPACE_INTEGRITY_ERROR` 的 HTTP 状态码为**自定 409**（指令未指定），与 `PREVIEW_STALE` 同属「冲突类」语义。
4. 台账「评价周期」**留空视为未企图切周期**（更新模式从不写入 `evaluationPeriod`），不触发门禁；
   显式填写且与案例不一致才阻断。
5. `dryRun=true` 的路由级写入口（如 from-to-matrix）**也取锁**，行为为安全超集。
6. `update_anchors` **不更新** `caseName` 与厂房尺寸，只合并显式提供的口径 / 日历列。
7. 路由基线按 **52** 不变（指令写「51/52」）；本轮未增删路由。
8. `.audit-deps/` 期间原样保留、不纳入提交（`ruff` 需 `--exclude .audit-deps`）。

## 8. 过程中被验证的死路与修正

1. 端到端最初想用基准克隆出的工作区案例 `bm_mfg_wh_01` 做 `#30` 目标 → `_guard_update_target` 因该 case id
   同时存在于只读基准目录返回 **403**；改用 Excel 自建 `demo-shop-01`（Simio 负载按该案例真实
   `aisleGraph.edges` 与 `handlingEquipmentProfiles` 编号动态构造）。
2. 切周期用例最初用「未改动模板」预检的 token 去提交「改周期」的台账 → 上传字节 SHA 变化导致 token
   **先**失配（`PREVIEW_STALE`）；改为使用**同一份改周期台账**预检返回的 token（无效预检也会发放 token）。
3. 注入暂存校验失败最初返回字符串列表 → `ContractViolationError` 需要 `ContractIssue` 对象；
   改为构造 `ContractIssue(code="INJECTED", path="case.yaml", message=...)`。
4. Excel 自建案例的 `case.yaml` 默认**没有** `periodConversion`（模板换算列默认为空）；
   旧模板保留用例改为先向 `case.yaml` 注入一致换算参数
   （`shiftsPerDay=2.0, daysPerWeek=5.0, weeksPerMonth=4.0, monthsPerYear=12.0, daysPerYear=240.0`）再断言保留。

## 9. 已知边界与待复审

1. 锁为**进程内**可重入锁 + **启动期**跨进程排他锁：同一 `workspaces_dir` 的多进程部署被显式拒绝（设计如此），
   不提供多进程并发写能力。
2. `previewToken` 绑定上传字节与两个导入开关：台账或开关任何改动都必须重新预检；预检本身零写盘。
3. 清单门禁对符号链接 / 越界 / 非普通条目 / 读盘异常一律**中止**（不做跳过或降级），因此包含这类条目的
   工作区案例无法完成 `update_anchors` 提交（预期行为）。
4. `WORKSPACE_INTEGRITY_ERROR → 409` 为自定选择，若复审要求其他状态码需改 `import_cases.py:263`。
5. `update_anchors` 是否也应更新 `caseName` / 厂房尺寸：本轮按「只更新显式提供的口径 / 日历列」保持不动。
6. 前端未改动、未重跑 build / vitest；本轮证据只覆盖后端与接口层。
7. 跨阶段遗留（7A-1）仍在：证据 §25.4 / §25.6 仍写「未 commit」待订正、证据文件末多余空行、
   `evaluator.py` / `metrics.py` 裸 `float()`、7A-3 未启动、回传云端 / 规格 7 幂等 / 受控报错 vs 逐流线待确认。
8. 仓库外临时脚本（可丢弃）：`$env:TEMP\layout_7a2b_e2e_probe.py`、`layout_7a2b_e2e_probe2.py`、
   `layout_7a2b_smoke.ps1`、`layout_7a2b_hangprobe.py`、`layout_7a2b_lock_thread_probe.py`。

## 10. 独立复审意见与处置（2027-01-02）

复审结论：实现基本通过，**未发现业务实现阻断项**；复验 41 passed（7A-2b 事务与 Excel 导入专项）、
708 passed / 1 skipped（`PYTHONUTF8=1` 全量）、ruff 仅 2 条既有 `I001`、`git diff --check` 通过；
`HEAD = a671a88`，复审方未修改 / 暂存 / 提交任何文件。唯一问题为**测试环境可移植性**。

### 10.1 子进程输出解码（已修正）

- 现象：在 Windows 默认 GBK 环境直接运行专项时，`test_second_process_on_same_workspaces_dir_is_rejected`
  因子进程输出解码失败而失败——该用例已对子进程设 `PYTHONUTF8=1`，但父进程
  `subprocess.run(..., text=True)` 未指定 `encoding`，仍按系统默认编码（cp936）读 stderr。
- 处置：`tests/test_7a2b_update_transaction.py` 的两处子进程调用（`Popen` 与 `run`）显式加
  `encoding="utf-8"`（附一行注释说明原因）；**未改任何断言**。
- 复验：默认编码环境下专项 23 passed、两文件组合 41 passed、全量 708 passed / 1 skipped（见 §5）；
  `ruff check tests/test_7a2b_update_transaction.py` → All checks passed，全仓仍为 2 条 `I001` 基线。
- 口径：本轮之前的全量回归均在 `PYTHONUTF8=1` 下执行；「直接运行 pytest 全绿」现已在**默认环境**成立。

### 10.2 未复现的挂起观察（待复审决定，**未改动实现**）

在默认编码环境复验过程中，出现过 **2 次**运行停滞（19:03 两文件组合、19:12 全量），
两次都停在 `test_update_and_layout_save_barrier_competition_is_serialized`：

- 现象：pytest 进程存活但 CPU 空闲（累计约 3 s / 52 s 后不再增长）、无 `hold_lock.py` 等子进程、
  `pytest-of-<user>` 下不再产生新的 `tmp_path` 目录（最后一次写入均落在该用例的工作区目录内）。
- 后续 3 次默认环境运行（7A-2b 单文件 23 passed、两文件组合 41 passed、全量 708 passed）**均未复现**；
  `PYTHONUTF8=1` 下的历次全量回归也从未出现。
- 已排除的假设：用仓库外探针验证「同步生成器依赖的 `__enter__` / `__exit__` 落在不同线程，
  导致线程亲和 `RLock` 释放失败并永久滞留」——16 并发请求实测 enter/exit 线程 **0 处不一致**、
  0 请求错误、0 死锁线程，**该假设不成立**（探针 `$env:TEMP\layout_7a2b_lock_thread_probe.py`，可丢弃）。
- 未定位：尚无线程栈证据。已确认 pytest 内置 faulthandler 插件会在每个用例结束后
  `cancel_dump_traceback_later()`，因此外部预置的看门狗会被取消；有效取证方式是
  `-o faulthandler_timeout=<秒>`（每用例看门狗，本次全量复验即启用 90 s）。
- 风险与已实施加固（用户确认后实施，2027-01-02）：该用例的两个工作线程原为非守护线程且
  `threading.Barrier(2)` 无超时，一旦某线程卡死，主线程 `join(timeout=180)` 超时后进程仍无法退出，
  会把「失败」放大成「挂死」。**最小加固**：线程改 `daemon=True`、`barrier.wait(timeout=60)`、
  线程体捕获异常并写入 `results`（由既有断言暴露）；**未改任何断言，未改任何业务实现**。
- 加固后复验（默认编码环境）：`7a2b + test_excel_import` **41 passed**（11.39s）、
  全量 **708 passed / 1 skipped**（112.60s），`ruff check` 该文件 All checks passed（见 §5 末条）。
- 残留（未改动，超出本次确认范围）：同类形态的 `test_two_threads_with_same_token_yield_exactly_one_commit`
  仍是非守护线程 + `Barrier(2)` 无超时；该用例已把线程异常记入 `outcomes` 并由断言暴露，
  但若需彻底消除挂死风险可按同一模式加固。

## 11. 停审声明

- 本阶段（7A-2b）代码、测试与本证据文档按用户确认提交，并推送 `main` → `origin/main`
  （同时推送此前未 push 的 `f4be4b8`（7A-1）与 `a671a88`（7A-2a））；提交哈希见 `git log`。
- 复审基线：`main` 分支 `HEAD = a671a88`（7A-2a），父 `f4be4b8`（7A-1），两者均未 push。
- 提交时按长期约束逐路径暂存（禁 `git add .` / `-A`），排除 `.audit-deps/`、`docs/hex/`、`docs/manufacture/`；
  作者使用 `git -c user.name/user.email` 指定 `wyfchina <wyfchina@users.noreply.github.com>`，不写仓库 config。
