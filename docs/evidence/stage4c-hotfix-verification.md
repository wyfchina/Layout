# 阶段 4C 补丁验证留档：流线页热力圆点可取消 + 草稿情景删除（#41）

- 留档日期：2026-12-26
- 留档范围：两个缺陷修复（热力图选中后无法取消、草稿/方案保存后无法删除）、新增接口 `#41`、前后端单测、全量回归、隔离 `1440×900` headless Edge 逐项复测
- 结论：**全部通过**；冻结资产（`profiles/`、`cases/benchmarks/bm_mfg_wh_01/`、`docs/pdf/`、`data/raw/`、`docs/hex/`）零改动，阶段 1 确定性算分与求解口径零改动
- 前序留档：第三方独立审计整改收口见 [stage4c-audit-closure.md](stage4c-audit-closure.md)

## 一、缺陷现象与修复口径

| 缺陷 | 根因 | 修复 |
| :--- | :--- | :--- |
| 热力图一旦选中就无法取消 | 「流线与热力分析」页点击表格行会强制开启热力图层，而图层浮层只挂在主画布（`App.tsx` 在非画布页直接 return，`L` 快捷键无效），该页无任何关闭入口 | `web/ui/src/pages/FlowsPage.tsx` 预览区新增「热力圆点」开关（`chip` + `aria-pressed`）；**行点击仍自动开启**（保持既有联动），但可在本页随时取消 |
| 草稿/方案不能删除（一旦保存） | 后端从来没有情景级删除路由（只有元素级删除与案例级删除），前端情景下拉只做切换 | 新增 `#41 DELETE /api/cases/{case_id}/scenarios/{scenario_id}` + 前端删除链路（类型 / 客户端 / 状态层 / 弹窗 / 顶栏危险项） |

## 二、变更清单（相对仓库根路径）

| 相对路径 | 类型 | 说明 |
| :--- | :--- | :--- |
| `web/ui/src/pages/FlowsPage.tsx` | 修改 | 预览区 `actions` 新增「热力圆点」开关；新增 `layers` / `toggleLayer` 两个 store selector |
| `web/api/routers/scenarios.py` | 修改 | 新增 `#41` 情景级 `DELETE` 端点（四道门禁 + 级联清理 + 空壳工作区清理） |
| `engine/storage/sqlite_store.py` | 修改 | 新增 `delete_scenario_records(case_id, scenario_id)`，按 `(case_id, scenario_id)` 清 `receipts` / `solver_jobs` / `governance_reviews` |
| `web/api/main.py` | 修改 | 应用描述接口数 `40 → 41` |
| `tests/test_api.py` | 修改 | 新增 3 条情景删除用例；路由计数断言 `40 → 41`（`test_business_route_count_is_40` → `..._is_41`） |
| `web/ui/src/api/types.ts` | 修改 | 新增 `ScenarioDeleteResponse`（含 `workspaceCaseRemoved`） |
| `web/ui/src/api/client.ts` | 修改 | 新增 `deleteScenario(caseId, scenarioId)`（#41） |
| `web/ui/src/store/useWorkbench.ts` | 修改 | `CaseDialog` 扩展 `deleteScenario`；新增 `deleteCurrentWorkspaceScenario()`（成功后刷新并自动切到剩余情景） |
| `web/ui/src/components/CaseAuthoringDialogs.tsx` | 修改 | 新增 `DeleteScenarioDialog`（Radix AlertDialog；失败时保留弹窗，由顶部错误提示说明原因） |
| `web/ui/src/components/TopBar.tsx` | 修改 | 情景下拉在非只读时追加「删除当前草稿情景」危险项 |
| `docs/stage4c-cad-dxf-import-design.md` | 修改 | 追加「补丁登记」：登记 `#41` 与业务接口 `40 → 41` |
| `docs/README.md` | 修改 | 文档索引补记本留档与两组截图目录 |

## 三、接口 #41 边界与口径

- **只读保护**：只读基准 / 示例情景一律 `403 FORBIDDEN_READONLY_BENCHMARK`（`cases/` 为冻结目录）。
- **路径守卫**：只删 `workspaces_dir/{case_id}/scenarios/{scenario_id}` 这一个目录，父目录或目录名不符即 `403 FORBIDDEN_SCENARIO_PATH`。
- **最后一个情景**：案例下只剩这一个情景时 `409 LAST_SCENARIO_NOT_DELETABLE`，提示改用「删除当前自建案例」。
- **寻优占用**：该情景仍有 `queued` / `running` 寻优任务时 `409 SCENARIO_BUSY`。
- **记录级联**：`receipts` / `solver_jobs` / `governance_reviews` 按 `(case_id, scenario_id)` 清理，避免同 ID 情景重建后串历史；`comparisons` 为案例级快照，不动。
- **空壳工作区清理**：删除后若工作区已无任何情景（仅剩 `cases/` 只读情景可回退），连同空壳工作区目录一并清理，案例回退为只读包。**原因**：实测发现留着零情景的工作区目录会让案例加载直接 `422`（`NO_SCENARIOS` 契约失败），整案例不可用。
- **显式声明的断言变更**：新增路由使业务接口 `40 → 41`（含 `/api/health` 共 42 条），因此 `web/api/main.py` 描述与 `tests/test_api.py` 路由计数断言同步更新；属**已声明的口径变更**，非静默修改。

## 四、单元测试与全量回归

新增后端用例（`tests/test_api.py`）：

- `test_delete_workspace_scenario_purges_records_and_keeps_benchmark`：删除草稿 → 目录与三表记录清零、基准 9 份 JSON 指纹不变、情景 404、工作区空壳目录一并清理
- `test_delete_workspace_scenario_keeps_workspace_when_other_drafts_remain`：工作区仍有其他草稿时保留工作区目录
- `test_delete_scenario_guards_readonly_missing_last_and_busy`：只读 `403`、不存在 `404`、最后一个情景 `409`、寻优占用 `409`

全量回归（源码自本次回归后未再改动，其后仅新增文档与留档）：

| 项目 | 命令 | 结果 |
| :--- | :--- | :--- |
| 后端测试 | `pytest -o addopts="" -q` | **258 passed**（原 255 + 新增 3） |
| 静态检查 | `ruff check engine web scripts tests` | 全绿 |
| 前端类型 | `npx tsc --noEmit` | 0 错误 |
| 前端单测 | `npm test -- --run` | 7 文件 / **150 passed** |
| 前端构建 | `npm run build` | 成功 |
| 组件红线 | 扫描 `web/ui/src/**/*.ts(x)` | 硬编码 `#hex` = 0；原生 `alert/confirm/prompt` = 0 |

## 五、隔离 1440×900 浏览器逐项复测

复测环境（与用户自有 `8000` / `5173` 完全隔离）：

- 后端：真实 `uvicorn`，端口 `8772`，`LAYOUT_WORKSPACES_DIR` / `LAYOUT_DB_PATH` 指向 `%TEMP%\layout-hotfix\`
- 前端：静态托管 `web/ui/dist` + `/api` 代理到 `8772`，端口 `5199`
- 浏览器：headless Edge + CDP（端口 `9373`），`Emulation.setDeviceMetricsOverride` `1440×900@1x`；Node 22 全局 `WebSocket` 自写驱动（无第三方依赖）
- 数据准备：克隆两个草稿（`draft-keep` / `draft-drop`）+ 新建只有一个情景的自建案例 `e2e-solo`

| # | 步骤 | 实测 | 结论 |
| :--- | :--- | :--- | :--- |
| 1 | 流线页热力圆点 | 初始 `0` → 点工位行自动开启 `1`（`aria-pressed=true`）→ 点 chip 取消 `0`（`aria-pressed=false`）→ 再开 `1` → 再关 `0` | 通过 |
| 2 | 删除草稿（工作区仍有其他草稿） | Toast「已删除草稿情景「E2E 待删草稿」，已切到「E2E 保留草稿」」；`draft-drop` 目录消失、`draft-keep` 保留；案例情景列表 4 → 3（含 `draft-keep`） | 通过 |
| 3 | 删除最后一个工作区草稿 | 工作区目录整体清理；`/api/cases` 显示该案例 `isReadOnly=true` / `hasWorkspace=false` / 3 个只读情景；自动切到只读情景 | 通过 |
| 4 | 只读情景下拉 | 无「删除当前草稿情景」危险项 | 通过 |
| 5 | 只剩一个情景的自建案例 | `409` 拒绝；弹窗保留 + 错误提示「案例 e2e-solo 只剩这一个情景，不能删除；请改用「删除当前自建案例」。」；目录未删 | 通过 |
| 6 | 控制台 | console error 0、页面异常 0 | 通过 |

口径说明：案例详情接口（`GET /api/cases/{case_id}`）只返回 `caseMeta` / `anchors` / `assumptions` / `scenarios`，**没有** `isReadOnly` 字段，因此第 3 步的只读回退以列表接口 `GET /api/cases` 为准。

截图（相对仓库根路径 `docs/evidence/stage4c-hotfix-shots/`）：

1. `docs/evidence/stage4c-hotfix-shots/01-flows-heatmap-auto-on.png`
2. `docs/evidence/stage4c-hotfix-shots/02-flows-heatmap-cancelled.png`
3. `docs/evidence/stage4c-hotfix-shots/03-delete-scenario-dialog.png`
4. `docs/evidence/stage4c-hotfix-shots/04-after-delete-first.png`
5. `docs/evidence/stage4c-hotfix-shots/05-after-delete-last-draft.png`
6. `docs/evidence/stage4c-hotfix-shots/06-readonly-dropdown-no-delete.png`
7. `docs/evidence/stage4c-hotfix-shots/07-last-scenario-guard.png`

机器可读报告：`docs/evidence/stage4c-hotfix-report.json`

## 六、零污染与清理核对

- **项目 `output/` 零写入**：隔离工作区与 SQLite 均指向 `%TEMP%\layout-hotfix\`；复测前后核对 `C:\AI\Layout\output` 无本轮新增或改动文件。
- **隔离资源已清理**：`8772` / `5199` / `9373` 均无监听；headless Edge 进程按 `--user-data-dir` 关键字清理完毕；用户自有 `8000` / `5173` 未受影响。
- **复测阶段零 git 写操作**：复测与留档期间未执行任何 `git add` / `commit` / `push`；留档完成后按用户明确要求提交。
- 临时目录 `%TEMP%\layout-hotfix\`（探针脚本、隔离数据、截图副本）保留备查，不在仓库内。

## 七、遗留与待拍板

- 本轮未实现（需用户确认是否需要）：
  - 情景下拉内逐项删除其他草稿（当前只能删「当前草稿情景」，要删其他草稿先切过去）
  - 「记住用户手动关闭热力、不再自动开启」的增强
- 上一轮（审计整改）遗留待拍板：`cad` extra 只含 `ezdxf` 而底图渲染依赖 `Pillow` 的口径；P2-05 报错文案直出工位 ID 是否脱敏；DXF 单线墙告警图层名显示「（未标注图层）」观察项
