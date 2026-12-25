# 公共文档目录（`docs/`）

存放 Layout 项目的方案设计、数据契约、计算规范、基准算例规格、验证证据及外部参考资料。

## 文档索引

| 路径 | 说明 |
| :--- | :--- |
| [data-contract-and-views.md](data-contract-and-views.md) | 《主数据契约与外挂视图设计》（v0.1）：对齐 `CDM_UNS`/ISA-95 的主锚点与 5 类外挂视图分离设计、`VSMTool` 风格前端架构规范及未来 Blender 3D 配合评估 |
| [metrics-and-routing-spec.md](metrics-and-routing-spec.md) | 《指标与寻路计算规范》（v0.1）：统一 SI/坐标基准、原版 `Layout-iQ` 核心算式 IL 实证核查、制造/仓储增强指标、自动避障寻路、寻优接口与 AI 治理门控 |
| [benchmark-mfg-wh-01-spec.md](benchmark-mfg-wh-01-spec.md) | 《制造车间与仓储联合基准算例规格与手算期望表》（`bm_mfg_wh_01`）：含 3 情景完整期望数值、负例门控清单、实算 SHA-256 摘要与 6 条阶段 1 验收断言 |
| [web-workbench-design.md](web-workbench-design.md) | 《Web 工作台架构、FastAPI 接口契约与交互设计》（v0.1，阶段 2）：12 个 REST 接口、只读基准与草稿隔离、7 层矢量 SVG 画布、业务/工程双视角与 2A/2B 分期验收标准 |
| `docs/evidence/` | 验证证据、评测输出与阶段性核查留档（含 [stage1-verification.md](evidence/stage1-verification.md)：阶段 1 回归测试与基准算例实算留档） |
| `docs/pdf/Layout_iQ_User_Guide.pdf` | 原版 Layout-iQ 用户手册（只读参考，禁止修改或覆盖） |
| `docs/pdf/Layout_iQ_Tutorial.pdf` | 原版 Layout-iQ 教程手册（只读参考，禁止修改或覆盖） |
