# 阶段 5A-1 验证留档

验证日期为 2026-12-26。此次工作实现后端分层 DXF 导出、From-To 矩阵两阶段批量更新，以及相应 REST 接口。前端、既有寻路口径和基准案例没有纳入改动。

## 实现范围

新增 `engine/exporters/dxf_exporter.py`，提供 layout、flow、relocation 三种图纸、十个标准图层、mm/m 单位转换、图签、不可达端口标记、图层白名单和 DXF 往返导入支持。DXF 依赖在调用时加载，依赖不可用时映射到结构化 503 错误。

新增 `engine/parsers/from_to_matrix.py`，按 From-To 与设备组合校验和更新流线，支持创建、更新、清零和安全删除草稿。`process_routing` 与 `subjective_opinion` 记录保持不变。新增 #42 DXF 导出接口，并在 #35 能力探测中加入 `dxfExport`。新增 #43 矩阵预检与写入接口，写入时更新 anchors 并保存评估回执。

修改范围仅包含 API 装配、请求模型、两项新增引擎、测试和本验证记录。没有提交或推送代码。

## 自动化检查

- `python -m ruff check engine web scripts tests`：通过。
- `python -m pytest -o addopts="" -q -x --tb=short`：271 passed。
- `git diff --check`：通过。
- 测试覆盖 DXF 三种图纸、十层、单位缩放、非矩形厂房、流线不可达标记、治理图签状态、白名单、依赖缺失、固定时间确定性和 4C 导入往返。矩阵测试覆盖创建、更新、未变、清零、删除降级、悬空引用、重复单元格、多设备歧义、只读基准、dry-run 零写盘、写入和治理回执过期。

## 隔离服务冒烟

Uvicorn 在 `127.0.0.1:8015` 启动，工作区和 SQLite 均位于 `%TEMP%\layout-5a1-smoke`。服务已停止，临时目录已删除。

- `GET /api/solvers/capabilities` 成功，`dxfExport.available` 为 true。
- `POST /api/cases/bm_mfg_wh_01/scenarios/s02_improved/export/dxf` 返回 200，媒体类型为 `application/dxf`，最终平面图为 47,814 字节。物流图和搬迁图也返回 200，分别为 58,290 和 50,087 字节。
- 克隆临时情景返回 201。
- `PUT .../elements/from-to-matrix` 的 dry-run 返回有效预览并报告创建 1 条，随后确认写入返回成功和评估回执。在临时 SQLite 的 receipts 表查到回执 `rcpt-20261226-6ed48271cad3`。TestClient 另行验证了签认后导出图签显示放行，矩阵写入后重新导出显示已过期。

## 只读边界复核

运行前后对 `cases/benchmarks/bm_mfg_wh_01` 中的 13 个文件（9 个 JSON 和 4 个 YAML）逐文件比较路径和 SHA-256，结果一致。`output/` 中的 22 个文件也逐文件比较路径和 SHA-256，结果一致。临时服务没有向项目 `output/` 写入内容。

没有写入 `web/ui/`、`profiles/`、`cases/benchmarks/`、`docs/pdf/`、`data/raw/` 或 `docs/hex/`。工作区中原有的未跟踪 `docs/hex/` 状态保留。

## 复审说明

这份记录证明静态检查、自动化测试和本地 API 冒烟通过。实服务冒烟聚焦于 `bm_mfg_wh_01` 和三个新增/扩展接口，不能替代独立审阅业务规则、DXF 在不同 CAD 软件中的显示效果或更多真实工厂数据验证。

## 复审收尾补丁（2026-12-26）

复审提出三处后端小修与一条断言，本轮已全部落盘，未改动前端、冻结资产与 `docs/hex/`。

- `web/api/routers/scenarios.py` 的 `update_from_to_matrix_route()`：`dryRun=False` 的返回体补回 `"issues": result["issues"]`。此前只有预检（dry-run）路径带 `issues`，落盘响应会丢掉「已批准或仍被引用的流线不能删除、已安全降级为置零」这类 warning；补回后写入响应与预检口径一致。
- `tests/test_api.py` 对应用例新增一条断言：`dryRun=false` 的响应包含 `issues` 列表。
- `engine/exporters/dxf_exporter.py` 的 `LAYOUT-AISLE`：移除单行边在同一坐标叠写的独立「→」文字，改为单条文案 `("→ " if oneWay else "") + "净宽 X m" + (" / 单行" if oneWay else "")`，避免在 CAD 实机打开时两段文字重叠。
- `engine/exporters/dxf_exporter.py` 的 `LAYOUT-TITLEBLOCK`：`authorityStatus` 由两态改为三态中文映射（`approved` → 已批准、`field_verified` → 现场已核实、`candidate_not_approved` → 候选未批准，未知值仍按候选未批准）；「主力工艺实际总距」改为两位小数带单位（例如 `3,160.00 m/日`），指标缺失时显示「未生成」，不再打印长浮点。

复跑结果：

- `python -m ruff check engine web scripts tests`：All checks passed。
- `python -m pytest -o addopts="" -q`：271 passed（58.44s）。

边界说明：本次只补一条断言（`issues` 列表），图签三态文案与总距新格式没有专门断言，依赖既有 DXF 导出用例覆盖执行路径；CAD 实机显示效果仍需人工开图确认。提交与推送按约定等待用户明确批准后执行。
