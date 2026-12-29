# Layout ↔ CDM_UNS 边界适配层（`LAYOUT-CDM-01`）

本目录落实 `BL-006` 通用应用接入规范（R1–R6），保留 Layout 既有引擎、Schema 与 `engine/adapters/cdm_uns_adapter.py` 不变，新增：

- `bundle_importer.py`：
  - `import_anchor_bundle_to_layout_case()`：前置调用 `sc_cdm_core.verify_anchor_bundle_local()` 拦住篡改/渗漏/冲突映射，强制生产来源隔离；计划产量严格从 `planning_scenario` 视图或 `OrderDemand × BOM` 投影；输出通过 `engine.contracts.validate_case_directory()` 的完整案例包与 `cdm_uns_import_receipt.json`；
  - `fetch_and_import_anchor_bundle()`：通过 `CdmUnsReadonlyClient` 在线拉取（本地回环免代理）并导入；
  - `export_layout_simulation_bundle()`：模式 D 仿真回流，将最新 `layout_2d` 视图与评估结果打包，假设强制标注 `dataOrigin="simulation"` 且 `authorityStatus="candidate_not_approved"`，并确保 `anchorSha256` 严格不变。
