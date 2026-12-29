# 交接包：LAYOUT-CDM-01 `Layout` 边界适配层（`BL-006` Phase 2）

- 仓库：`wyfchina/Layout`
- 分支：`agent/cdm-uns-adapter-v03`（基于 `main@02e950a`）
- 依赖契约：`sc-cdm-core == 0.3.0`（wheel）+ Python 标准库 + Layout 公开 API `engine.contracts.validate_case_directory`
- 声明交互模式（R2）：模式 A（消费主档）、模式 D（仿真回流，`dataOrigin="simulation"`）
- 使用 `viewDomain`（R4）：`planning_scenario`、`vsm_canvas`、`layout_2d`
- 新增文件（未改动 `engine/`、`profiles/` 与既有 `tests/test_cdm_uns_adapter.py`）：
  - `integrations/cdm_uns/__init__.py`
  - `integrations/cdm_uns/bundle_importer.py`
  - `integrations/cdm_uns/README.md`
  - `tests/test_bl006_cdm_uns_integration.py`
  - `docs/reviews/handoffs/LAYOUT-CDM-01-handoff.md`

## R1–R6 准入验收门禁

- **G1 目录与依赖隔离**：PASS — AST 确认 `integrations/cdm_uns/` 零导入 `CDM_UNS` 内部模块与 `httpx`/`requests`/`fastapi`。
- **G2 篡改指纹拦截**：PASS — 篡改 `anchorSha256` 在写盘前被 `E_ANCHOR_BUNDLE_HASH_MISMATCH` 拦截且不创建目录。
- **G3 映射冲突与动态别名拦截**：PASS — `run_app_integration_gates()` 验证通过。
- **G4 主锚点防渗漏拦截**：PASS — 计划产量严格从 `planning_scenario` 视图（优先）或 `OrderDemand × BOM` 投影。
- **G5 分视图哈希独立性**：PASS — 回流模式 D 与局部视图修改均保持 `anchorSha256` 严格不变。
- **G6 来源与确权隔离**：PASS — 非生产锚点默认被 `E_NON_PRODUCTION_FORBIDDEN` 拦截；模式 D 评估假设强制标 `dataOrigin="simulation"` 与 `authorityStatus="candidate_not_approved"`。

## 自检结果

| 命令 | 环境 | 状态 | 结果摘要 |
| --- | --- | --- | --- |
| `py -3.12 -m pytest tests/test_bl006_cdm_uns_integration.py tests/test_cdm_uns_adapter.py -v` | Windows Python 3.12（`sc-cdm-core 0.3.0`） | PASS | `18 passed in 1.32s` |
| `py -3.12 -m pytest tests/test_contracts.py -v` | Windows Python 3.12（Windows worktree） | 13 passed / 1 CRLF | 唯一差异为 `test_input_hashes_match_golden_table_6`（Git LF→CRLF 字节哈希），与本次改动无关 |
| 三仓真实 `VALVE-X200` 联调（`run_phase2_e2e.py`） | Windows Python 3.12 + CDM_UNS `.venv` | PASS | `validationIssuesCount=0`、`plannedVolumeProvenanceSources=["domainViews.planning_scenario"]`、`tvdActualPr=1393.74`、回流 `anchorSha256` 不变且 CDM_UNS 复验 `valid=true` |
