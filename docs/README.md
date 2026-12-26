# 公共文档目录（`docs/`）

存放 Layout 项目的方案设计、数据契约、计算规范、基准算例规格、验证证据及外部参考资料。

## 文档索引

| 路径 | 说明 |
| :--- | :--- |
| [data-contract-and-views.md](data-contract-and-views.md) | 《主数据契约与外挂视图设计》（v0.1）：对齐 `CDM_UNS`/ISA-95 的主锚点与 5 类外挂视图分离设计、`VSMTool` 风格前端架构规范及未来 Blender 3D 配合评估 |
| [metrics-and-routing-spec.md](metrics-and-routing-spec.md) | 《指标与寻路计算规范》（v0.1）：统一 SI/坐标基准、原版 `Layout-iQ` 核心算式 IL 实证核查、制造/仓储增强指标、自动避障寻路、寻优接口与 AI 治理门控 |
| [benchmark-mfg-wh-01-spec.md](benchmark-mfg-wh-01-spec.md) | 《制造车间与仓储联合基准算例规格与手算期望表》（`bm_mfg_wh_01`）：含 3 情景完整期望数值、负例门控清单、实算 SHA-256 摘要与 6 条阶段 1 验收断言 |
| [web-workbench-design.md](web-workbench-design.md) | 《Web 工作台架构、FastAPI 接口契约与交互设计》（v0.1，阶段 2）：16 个 REST 接口、只读基准与草稿隔离、7 层矢量 SVG 画布、业务/工程双视角与 2A/2B 分期验收标准 |
| [stage3-optimization-and-governance-design.md](stage3-optimization-and-governance-design.md) | 《自动布局寻优、敏感性推演与分权 AI 治理设计》（v0.4，阶段 3）：OR-Tools CP-SAT/SA 求解器、混行交叉与高峰拥堵推演、离线四模块分权治理与强制质询签认门控、11 个新增 REST 接口（累计 27 个，含 #27 `GET /api/governance/reviews/{review_id}`）与 3A/3B 验收标准；v0.4 定版三项历史挂起项（混行边实测口径、案例级导出、`numeric_guard` 仅校验紧跟业务/物理量纲的 `0–9` 个位数） |
| [stage4a-case-authoring-and-import-design.md](stage4a-case-authoring-and-import-design.md) | 《新建案例、数据批量导入与底图描图建廊设计》（v0.1，阶段 4A）：工作区空白建案、6 页签中文 Excel 模板与两阶段导入、`CDM_UNS` 静态快照适配器、底图两点标尺校准、画布走廊骨架编辑、7 个新增 REST 接口（累计 34 个）与 4A-1/4A-2 验收标准 |
| [stage4b-advanced-solvers-and-excel-export-design.md](stage4b-advanced-solvers-and-excel-export-design.md) | 《可选 Gurobi 后端与 Analytic Solver / Hexaly 求解工作簿设计》（v0.2，阶段 4B）：动态探测 Python Gurobi 12（原生 MIQP / 线性化双分支 + 自动回退 CP-SAT）、紧凑查表 6 页签 Hexaly Excel 编译器（注入实盘 `solver_eng=15`、`solver_ntr=2` 等隐藏名）、排布回传权威复核（含可选 `solverOptOverride`）与 3 个新增 REST 接口（累计 37 个） |
| [stage4c-cad-dxf-import-design.md](stage4c-cad-dxf-import-design.md) | 《车间 CAD（DXF）矢量直读与图层语义映射设计》（v0.3 实施回写，阶段 4C）：可选依赖 `ezdxf` 动态探测、刚体保真坐标变换与比例尺核验、走廊线段求交打断（planar noding）、圆柱/显式单线墙/圆弧离散、可选精确标尺 PNG 底图兜底、3 个新增 REST 接口（累计 40 个）与 4C-1/4C-2 验收标准 |
| `docs/evidence/` | 验证证据、评测输出与阶段性核查留档：[stage1-verification.md](evidence/stage1-verification.md)（阶段 1 回归测试与基准算例实算留档）、[stage2a-verification.md](evidence/stage2a-verification.md)（阶段 2A：FastAPI 后端 + 交互式 2D 工作台核心闭环）、[stage2-verification.md](evidence/stage2-verification.md)（阶段 2 收口：5 个模块页、2A 复审 6 小项修正、草稿删除闭环、7 条验收标准核对与已知遗留）、[stage3a-verification.md](evidence/stage3a-verification.md)（阶段 3A：寻优 / 敏感性 / 拥堵 / 四模块治理引擎与 10 个新接口）、[stage3-verification.md](evidence/stage3-verification.md)（阶段 3B：前端三页签与签认台升级、桌面端端到端收口与 8 条验收标准核对）、[stage4a1-verification.md](evidence/stage4a1-verification.md)（阶段 4A-1：建案/导数/底图后端与 7 个新接口）、[stage4a-verification.md](evidence/stage4a-verification.md)（阶段 4A-2：前端建案向导、两阶段导入、底图两点校准与走廊编辑）、[stage4b1-verification.md](evidence/stage4b1-verification.md)（阶段 4B-1：Gurobi 后端、Hexaly 工作簿编译回传与 3 个新接口）、[stage4b-verification.md](evidence/stage4b-verification.md)（阶段 4B-2：前端寻优集成、Excel 回传预览与理论下界复审收口）、[stage4c1-verification.md](evidence/stage4c1-verification.md)（阶段 4C-1：DXF 矢量直读引擎、求交打断与 `#38/#39/#40` 接口，含 CRLF / BOM / GB18030 解码修复记录）、[stage4c-verification.md](evidence/stage4c-verification.md)（阶段 4C-2：DXF 四步导入向导与非矩形厂房轮廓画布升级，含设计 §9 六条双层验收逐条核验）、[stage4c2-verification.md](evidence/stage4c2-verification.md)（阶段 4C-2 前端体验补丁：流线与热力同屏可调分栏、全画布聚光灯、预览缩放按钮修复与宽度持久化；与 `stage4c-verification.md` 的 4C-2 正式实施留档区隔）；[stage2-shots/](evidence/stage2-shots/)、[stage3b-shots/](evidence/stage3b-shots/)、[stage4a-shots/](evidence/stage4a-shots/)、[stage4b-shots/](evidence/stage4b-shots/)、[stage4c-shots/](evidence/stage4c-shots/) 与 [stage4c2-shots/](evidence/stage4c2-shots/) 为浏览器核验截图与 JSON 报告（1440×900） |
| `docs/pdf/Layout_iQ_User_Guide.pdf` | 原版 Layout-iQ 用户手册（只读参考，禁止修改或覆盖） |
| `docs/pdf/Layout_iQ_Tutorial.pdf` | 原版 Layout-iQ 教程手册（只读参考，禁止修改或覆盖） |
