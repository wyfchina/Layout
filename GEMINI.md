# Layout 项目规则

> 本文件在 AI 助手于本项目下工作时自动加载（单文件上限 24KB），请保持精炼。

## 1. 项目简介
- 项目名称：Layout（制造车间与仓储设施布局规划平台）
- 项目目标：以“契约严谨、确定性自动避障寻路、多维运营指标评价、显式布局寻优与分权 AI 治理”替代传统手工拖折点算分工具；首期主力业务场景为**制造车间与仓储**，预留 Blender 3D 汇报渲染与净空复核扩展边界（首期不强求集成）。
- 标准与风格对齐：
  - 数据契约对齐 `C:\AI\CDM_UNS`（ISA-95 / IEC 62264、JSON Schema Draft 2020-12、主锚点与专业外挂视图分离）。
  - 目录结构仅借鉴 `C:\AI\Anylo` 的工程分层规范，不引入 anyLogistix 业务概念。
  - 前端工作台风格对齐 `C:\AI\VSMTool\docs\ui-modernization-plan.md`（浅色工程工具风、统一设计令牌、业务/工程双视角分层）。
- 规划技术栈：Python 3.10+（FastAPI + 确定性寻路/求解与契约校验引擎）+ React/TypeScript 分层 2D Canvas Web 工作台（`web/ui/`）。
- 核心原则：
  - 声明式案例包与通用引擎解耦，引擎层不硬编码具体案例数据。
  - 主锚点（`anchors.json`）、未批准假设（`assumptions.json`）与专业外挂视图（`views/*.json`）严格物理分离。
  - 确定性数值计算、寻路与求解完全归属求解器/引擎代码，AI 仅承担抽取辅助、异常诊断、规则质询与对抗式前提证伪。
  - 洁净室独立实现，不复制原版 `Layout-iQ` 二进制、图标、`.mdb` 模板或教程素材。

## 2. 目录结构约定
```text
Layout/
├── GEMINI.md                    # 本文件：AI 必读的项目规则
├── GLOSSARY.md                  # 业务术语表
├── pyproject.toml               # Python 工程配置与工具约定
├── .gitignore                   # Git 忽略规则（输出、缓存、密钥等）
├── .agents/
│   └── skills/                  # 项目专用技能（可提交 Git 与团队共享）
├── assets/                      # 架构图（SVG/PNG）与静态模板资源
├── cases/                       # 声明式业务案例包（anchors.json + assumptions.json + scenarios/*/views/*.json）
│   ├── benchmarks/              # 基准测试案例（含 bm_mfg_wh_01）
│   └── examples/                # 示例案例
├── data/                        # 公共输入数据与规范化中间数据
│   ├── canonical/               # 经契约校验后的统一中间数据
│   └── raw/                     # 原始只读输入样本
├── docs/                        # 公共文档（契约设计、计算规范、基准规格、验证证据、参考 PDF）
│   ├── evidence/                # 验证证据与阶段评审留档
│   └── pdf/                     # 参考 PDF 文档（只读）
├── engine/                      # 零案例硬编码通用引擎
│   ├── adapters/                # 外部工具/引擎适配器（含未来 Blender / CDM_UNS 只读适配器）
│   ├── ai_governance/           # AI 调用治理与质询校验
│   ├── exporters/               # 结果导出器
│   ├── parsers/                 # 外部输入/输出解析器
│   ├── solvers/                 # 寻路与布局求解器封装
│   └── storage/                 # 持久化与存储访问
├── infra/                       # 基础设施与部署配置
├── output/                      # 运行结果、报表与项目数据库（默认忽略）
├── profiles/                    # JSON Schema Draft 2020-12 契约文件集与规范关系注册表
│   └── schemas/
│       ├── bundles/             # anchors_bundle / assumptions_bundle / calculation_receipt
│       ├── common/              # metadata.schema.json（共享元数据与几何定义）
│       ├── objects/             # 10 个主锚点对象契约
│       └── views/               # 5 类专业外挂视图契约
├── scripts/                     # 通用 CLI 工具与批处理脚本
├── tests/                       # 单元测试与契约校验测试
└── web/                         # Web 后端与前端工作台
    ├── api/                     # FastAPI 后端服务
    │   └── routers/             # 路由模块
    └── ui/
        └── src/
            ├── api/             # 前端接口封装
            ├── components/      # 通用界面组件
            ├── pages/           # 页面视图
            ├── store/           # 前端状态管理
            └── styles/          # 样式与设计变量
```

## 3. 公共资料存放位置
| 类型 | 路径 |
| :--- | :--- |
| 业务/架构说明文档 | `docs/`（索引见 [docs/README.md](docs/README.md)） |
| 主数据契约与外挂视图设计 | `docs/data-contract-and-views.md` |
| 指标与寻路计算规范 | `docs/metrics-and-routing-spec.md` |
| 基准算例规格与手算期望表 | `docs/benchmark-mfg-wh-01-spec.md` |
| Web 工作台与 FastAPI 接口设计 | `docs/web-workbench-design.md` |
| 阶段 3 寻优、推演与 AI 治理设计 | `docs/stage3-optimization-and-governance-design.md` |
| 阶段 4A 建案、导数与底图建廊设计 | `docs/stage4a-case-authoring-and-import-design.md` |
| 阶段 4B Gurobi 后端与 Hexaly Excel 导出设计 | `docs/stage4b-advanced-solvers-and-excel-export-design.md` |
| 阶段 4C CAD（DXF）矢量直读与图层映射设计 | `docs/stage4c-cad-dxf-import-design.md` |
| 阶段 5A 分层 DXF 导出、拖拽即时算账与 From-To 矩阵设计 | `docs/stage5a-dxf-export-instant-economics-and-matrix-design.md` |
| 阶段 5B 自动候选槽位、可行域、预算 Pareto 与备选走廊设计 | `docs/stage5b-auto-slots-feasibility-pareto-and-corridors-design.md` |
| 阶段 6A 真实物流核算、计划实际对比与 Simio 仿真桥设计 | `docs/stage6a-realistic-logistics-and-simio-bridge-design.md` |
| 阶段 7A 指标口径统一、评估周期一致与空白建案基础建模设计 | `docs/stage7a-metric-consistency-and-blank-case-modeling-design.md` |
| JSON Schema 契约与关系注册表 | `profiles/`（索引见 [profiles/README.md](profiles/README.md)） |
| 参考 PDF 原件（只读） | `docs/pdf/`（`Layout_iQ_User_Guide.pdf`、`Layout_iQ_Tutorial.pdf`） |
| 验证证据与评测留档 | `docs/evidence/` |
| 公共数据与契约样本 | `data/` |
| 架构图、静态模板资源 | `assets/` |
| 计算结果、报表与项目数据库 | `output/` |
| AI 按需查阅的技能参考资料 | `.agents/skills/<技能名>/references/` |

## 4. 工作规范
- 所有说明、注释、文档默认使用**中文**编写，遵循平实技术表达，区分“已核验事实”与“规划设计”。
- 修改文件前先阅读相关内容，保持现有风格一致。
- 不得修改或删除 `docs/pdf/` 中的原始参考文件与 `data/raw/` 中的原始数据；运行与导出产物统一写入 `output/`。
- 面向非技术业务用户的默认界面与规则提示遵循去程序化与三段式中文表达，技术明细折叠在「工程视角 / 查看技术细节」。
- 重要变更完成后，简要说明修改了哪些文件及原因。

## 5. 技能使用
项目专用技能位于 `.agents/skills/`。当任务匹配某项技能的描述时，请先阅读对应技能目录下的 `SKILL.md` 再执行。
