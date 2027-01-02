# Layout 阶段 7A 架构与功能设计文档（v0.2 评审定版 · v0.2.1 / v0.2.2 / v0.2.3 / v0.2.4 / v0.2.5 / v0.2.6 / v0.2.7 口径订正）

> **文档名称**：《指标口径统一、评估周期一致与空白建案基础建模设计（阶段 7A）》
> **文档状态**：**v0.2 评审定版 + v0.2.1 / v0.2.2 / v0.2.3 口径订正**（已吸纳 v0.1 评审决议的全部 8 项修订要求；v0.2.1 订正排名资格说明并正式写入 Simio 普通重试幂等与主动恢复口径；v0.2.2 把换算错误门禁改为**按生效指标依赖范围**判断，并补齐 CLI 与切周期预检的「部分结果不得当完整指标 / 不得判等效」口径；v0.2.3 把**未知 / 非法 `flowCategory` 一律保守归为未知**、把切周期预检的**完整性门禁前置**为 `undetermined` 优先、并补齐**非有限目标权重**的接口与共享入口拦截，同时澄清「寻优时整案门禁」的有意范围；v0.2.4 把**超大整数溢出**（`float()` 抛 `OverflowError`）统一纳入非有限配置值门禁，并明确切周期预检数值转换的容错契约；v0.2.5 把 v0.2.4 披露的**残留数值入口**（预检工时字典、显式日历参数、周期换算配置）全部纳入**统一数值契约**并分别补永久回归；v0.2.6 收口第十次复审的三处边界——**数据容错转换同时过滤非有限值**、**案例元数据按配置值先校验再使用**、**换算倍率下溢为非正数同样拒绝**；v0.2.7 收口第十一次复审的规格边界——**回执透传结构（`metricAvailability` / 换算错误 / 已应用换算）递归过滤非有限值并在报告返回前整体兜底**，并订正设计文档对证据小节的交叉引用；不新增功能与接口；可据此分期下发 7A-1 / 7A-2 / 7A-3 开发实施指令）
> **更新日期**：2027-01-02
> **基线版本**：`HEAD = 6e9eae3`（业务 REST 接口 51 个 / 含 `/api/health` 共 52 个；后端 pytest 369 通过；前端 vitest 286 通过）
> **关联依据**：`docs/metrics-and-routing-spec.md`、`docs/data-contract-and-views.md`、`docs/stage3-optimization-and-governance-design.md`、`docs/stage6a-realistic-logistics-and-simio-bridge-design.md` 及 v0.1 评审决议

---

## 0. v0.1 → v0.2 修订对照摘要

下表概括本次从 v0.1 修订至 v0.2 的 8 项核心调整及文档落点，便于开发与复审对照核查：

| 序号 | 评审修订要求 | v0.1 原状 | v0.2 定版落点 |
| :---: | :--- | :--- | :--- |
| 1 | 消除 §2.1 与 §2.2 关于 PR/FT 未确认重叠时的冲突；明确案例级与情景级优先级 | §2.2 曾允许 `auto` 下游静默选主物理来源 | §2.1/§2.2 彻底统一：**禁止任何下游模块静默选主物理来源**；`prFtOverlapStatus` 单点落脚于 `case.yaml`，冲突即返 `422` 阻断 |
| 2 | 扩展为统一有效物流来源选择机制，补齐全部计算入口并修正 §8.1 误述 | 仅聚焦 TVD 与 9 模块；§8.1 误称历史工时/成本为单来源 | §2.2/§2.3 扩展至搬运距离、工时、台数、OPEX、回收期、通道负荷、交叉冲突、计划实际对账与 Simio 导出（含 `metrics.py`、`actual_logistics.py`、`simio_bridge.py`）；§8.1 修正误述 |
| 3 | 增加有效计算配置摘要、策略版本与配置快照；不覆盖历史回执并联动三方失效；取消“仅三处扩展”硬上限 | 仅扩 3 处且未含 `effectiveConfigSha256`、`policyVersion`、`configSnapshot`，`receiptId` 可能覆盖旧回执 | §3.2 取消数量硬上限，改按“向后兼容、历史可读、计算可复现”原则新增 `effectiveConfigSha256`、`policyVersion`、`configSnapshot`，改造 `receiptId` 与三方失效链 |
| 4 | 补齐已有 FT 趟次与整案切换评估周期机制，及只读基准与草稿跨周期/跨口径可比性检查 | 仅覆盖物料跨周期拦截，未覆盖 FT 趟次与整案切周期回滚及跨方案可比性 | §2.4 增补整案切周期（含 `ftConversionMode`、两阶段预检与双文件原子回滚）与对比页跨周期/跨口径可比性阻断 |
| 5 | 明确纯主观寻优默认目标、混合权重尺度、Pareto 内部求解真实透传与排名资格门禁 | 纯 SU 默认权重易退化为 0；Pareto 仅外层挑点未传内层求解 | §2.5 明确纯 SU 有效默认目标、混合尺度说明、`paretoMetric` 逐档透传至内层求解器，及四重 `isEligibleForRanking` 门禁 |
| 6 | `X` 级不预填无业务依据默认净距；补齐空间规则修改、停用与冲突闭环 | 曾建议默认 `5.0 m`；空间规则仅支持新建 | §4/§5/§6 取消硬编码默认净距；增加空间规则 `PUT`（修改与 `isActive` 停用/启用）及 `409` 冲突处置闭环 |
| 7 | 明确 7B 独立需求冻结须具备可恢复基线或完整有效需求快照，7A 严守预留边界 | 仅写 `baseAnchorSha256`，未写防篡改恢复保障 | §3.3 明确 7B-1 须存完整冻结快照或不可变可恢复基线，7A 仅做契约/解析钩子/失效预留 |
| 8 | 扩充验收矩阵至 `AC-01`–`AC-13`，区隔历史兼容回归与修正后独立黄金基准 | 仅 `AC-01`–`AC-07` | §8.1/§8.2 增补 `AC-08`–`AC-13` 并明确两轨黄金基准边界 |

### 0.1 v0.2 → v0.2.1 订正摘要（第六次独立复审）

| 序号 | 订正点 | 落点 |
| :---: | :--- | :--- |
| 1 | 排名资格说明由「存在不可达断路流线即不具备资格」的笼统表述，订正为「当前生效排名指标**所依赖**的流线不可达或换算不完整才不具备资格；无关来源的断路不连坐有效单源排名」 | §2.1 业务视角第 4 条、§2.5 业务视角第 4 条、§2.5 工程视角「四重门禁」、§6 `AC-11` |
| 2 | 正式写入用户确认的 **Simio 普通重试幂等与主动恢复口径**（历史核验结果与当前实际生效状态分别返回；主动恢复须重新核验并单独留痕；试算全程不写盘） | §3.2 |

### 0.2 v0.2.1 → v0.2.2 订正摘要（第七次独立复审）

| 序号 | 订正点 | 落点 |
| :---: | :--- | :--- |
| 1 | **换算错误门禁由「全局」改为「按生效指标依赖范围」**：工程门禁不再要求 `hasPeriodConversionError == False`，改为「`periodConversionErrors[]` 中归属（`flowCategory`）属于当前生效排名指标依赖类别的条目为空」；无关口径（如按 `tvdActualFt` 排名时的 PR 换算异常）不连坐有效单源排名。归属未知的历史回执（只有布尔标记或条目缺 `flowCategory`）**保守视为影响全部类别**，不得放宽既有阻断 | §2.1 业务视角第 4 条、§2.3 跨周期折算与历史案例容错门禁、§2.5 业务视角第 4 条、§2.5 工程视角「四重门禁」、§6 `AC-11` |
| 2 | **物理聚合可用性同源作用域化**：工时 / 台数 / 年运行成本的可用性只受**当前有效物理来源**内的换算错误影响；范围之外的换算异常不得使本口径经济指标不可用（`require_complete_conversion=True` 仍是**整案**显式门禁，语义不变） | §2.3、§2.5 工程视角「四重门禁」末段 |
| 3 | **CLI 与切周期预检的「部分结果」口径**：CLI `calculate` 按 `metricAvailability` 显示完整指标，不可用的部分结果只进明确标注的诊断区；整案切周期预检的年度视图保留各指标可用性，相关物流或经济指标不完整时**不得**给出年度等效结论（`equivalent=False` + `equivalenceStatus="undetermined"`） | §2.3 跨周期折算与历史案例容错门禁、§2.4 整案切换评估周期 |

### 0.3 v0.2.2 → v0.2.3 订正摘要（针对第七轮返修的独立复审）

| 序号 | 订正点 | 落点 |
| :---: | :--- | :--- |
| 1 | **未知 / 非法 `flowCategory` 一律保守归为未知**：只有 `PR` / `FT` / `SU`（大小写与空白归一后）是已知归属；缺失、空白、**任何不属于这三类的取值**（如 `"XYZ"`、非字符串、条目结构异常）一律按「归属未知」处理，保守视为影响**全部**类别——`metric_policy` 的排名资格门禁与切周期预检的范围内换算错误筛选同源，不得把非法类别当成普通类别而漏过阻断。回执 Schema **可**用枚举约束新回执，但**不能替代**对历史 / 异常输入的保守处理；本版**不加**枚举（引擎对未知 `flow_type` 会输出空字符串归属，枚举会拒绝合法审计输出） | §2.3 历史案例只读容错门禁、§2.4 预检等效判定、§2.5 工程视角「四重门禁」、§6 `AC-11` |
| 2 | **切周期预检的完整性门禁前置**：`equivalenceStatus` 先判数据完整性（不完整指标 / 范围内换算错误 / 无有效物流数据 → `undetermined`），**再**判年度差异与显式日历变更（→ `not_equivalent`）；不完整数据与差异或显式工时变更并存时**不得**误报为「确定不等效」 | §2.4 预检等效判定的可用性门禁、§6 `AC-10` |
| 3 | **非有限目标权重一律拒绝**：两个寻优请求模型（`objectiveWeights`、`solverOptOverride` 内全部数值叶子、`maxRelocationBudget`、`budgetLevels`、`relocationCostByRole`）与共享入口（`metric_policy` 权重解析、配置摘要序列化 `allow_nan=False`）同时拦截 `NaN` / `±Infinity`（含 `1e999` 这类超大指数输入）；非有限值不得静默丢弃，也不得让默认序列化产出非标准 `Infinity` / `NaN`。新增错误码 `NON_FINITE_CONFIG_VALUE`（接口层统一 422） | §2.5 工程视角「目标权重与生效配置的有限数门禁」、§6 `AC-12` |
| 4 | **澄清「寻优时整案门禁」的有意范围**：`require_complete_conversion=True` / `assert_complete_period_conversion()` **有意**检查全部 PR/FT 换算错误，不随当前目标依赖范围收窄——寻优结果须跨口径可复现可比，且目标可能组合多口径；这与「排名 / 比较按生效指标依赖范围判断」是**两条不同规则**，不得互相混淆 | §2.5 工程视角「四重门禁」末段 |

### 0.4 v0.2.3 → v0.2.4 订正摘要（第八次独立复审）

| 序号 | 订正点 | 落点 |
| :---: | :--- | :--- |
| 1 | **超大整数溢出纳入非有限配置值门禁**：共享权重解析入口对整数执行 `float(value)` 时，超大整数（如 `10**10000`）会抛**裸** `OverflowError`；现与 `NaN` / `±Infinity` 同级，统一映射为受控策略错误 `NON_FINITE_CONFIG_VALUE`（附 `weightKey` 与 `reason="overflow"`，错误消息**不**回填超大整数原文以免超长响应体），不得让未受控异常逃逸出共享入口；同类加固：快照构造路径的 `_as_number` 按其既有容错契约返回 `None` | §2.5 工程视角「目标权重与生效配置的有限数门禁」、§6 `AC-12` |
| 2 | **切周期预检数值转换的容错契约**：预检的容错转换函数 `_as_float` 捕获 `OverflowError`，超大整数与非数值同样视为缺失值（`None`），**不得**让异常数值中断预检流程；本版**未**改动预检中其余直接 `float()` 的入口（工时字典、显式日历参数、换算参数），属已知残留，见证据 §22.6 | §2.4 预检数值转换、§6 `AC-10` |

### 0.5 v0.2.4 → v0.2.5 订正摘要（第九次独立复审）

第九次复审确认 v0.2.4 的两项修复（共享权重溢出映射、`_as_number` / `_as_float` 溢出容错）已核对通过，但要求把 §22.6 披露的残留数值入口**纳入修复并分别补永久测试**，且不得静默降级。

| 序号 | 订正点 | 落点 |
| :---: | :--- | :--- |
| 1 | **统一数值契约（数据值 vs 显式参数 / 配置）**：切周期预检读取**回执 / 派生数据值**（`handlingHoursByEquipment` 工时字典、年度距离与年度工时乘积、FT 年度趟次）时一律按**数据值容错契约**处理——无法折算为 `float` 的超大整数、非数值一律视为缺失值（`None`），派生乘积溢出为非有限同样按缺失处理，**报告内不得出现 `Infinity` / `NaN`**；**显式用户参数与周期换算配置**（显式 `periodWorkHours` / `periodsPerYear`、工作日历倍率、其派生的目标周期工时 / 年度周期数、FT 趟次折算结果、案例 `periodConversion` 换算参数与案例年度周期数）一律按**配置值契约**处理——非有限一律抛受控策略错误 `NON_FINITE_CONFIG_VALUE`（附 `label` / `paramKey` 与 `reason`：`overflow` / `non_finite` / `not_a_number` / `bool`），**不得静默降级为缺参** | §2.4 预检数值转换、§2.5 有限数门禁、§6 `AC-10` |
| 2 | **周期换算配置的非有限参数一律受控报错**：`normalize_period_conversion` 对**存在但非有限**的换算参数（`NaN` / `±Infinity` / `float()` 抛 `OverflowError` 的超大整数）不再静默丢弃、也不再抛裸 `OverflowError`，统一抛受控策略错误；`resolve_period_conversion` 对**候选路径倍率连乘溢出**（`reason="factor_overflow"`）与**案例年度周期数非有限**（`reason="overflow"` / `"non_finite"`）同样受控报错。既有口径**不变**：非数值 / 布尔 / 非正数的换算参数仍被丢弃（后续按缺参处理），不改变既有断言 | §2.4、§2.5 工程视角「有限数门禁」、§6 `AC-10` / `AC-12` |
| 3 | **真实评估路径的边界如实说明**：案例 `periodConversion` 含非有限参数时，评估在**有效配置快照构造阶段**（`build_effective_config_snapshot` 内部调用 `normalize_period_conversion`）即抛受控 `MetricPolicyError`（接口层 `422`），**早于** `metrics.py` 中「捕获 `MetricPolicyError` → 逐流线记录 `PeriodConversionError`」的处理；即整案评估被受控阻断，而非逐流线记录换算错误。此行为已实测并留档 | 证据 §23.4 |

### 0.6 v0.2.5 → v0.2.6 订正摘要（第十次独立复审）

第十次复审确认 v0.2.5 三类残留入口的主要修复已核对，但指出三处边界仍可能让非有限值进入预检报告、或让配置被静默降级。

| 序号 | 订正点 | 落点 |
| :---: | :--- | :--- |
| 1 | **数据容错转换同时过滤非有限值**：预检的数据值容错转换（`_as_float`）此前只捕获**转换异常**，未拒绝**成功转换出的非有限浮点值**——回执的 `annualOpex` / 距离 / 工时 / 台数 / 快照年度周期数为 `Infinity` / `NaN` 时会被保留进年度视图。现规定：数据值容错转换对 `NaN` / `±Infinity` 同样返回缺失值（`None`）；台数字典与 FT 趟次一并纳入（FT 趟次**不得伪造为 0**，按缺失 `None` 处理），**预检报告内不得出现 `Infinity` / `NaN`** | §2.4 预检数值转换、§6 `AC-10` |
| 2 | **案例元数据按配置值先校验再使用**：案例登记的 `periodsPerYear` / `periodWorkHours` 属**配置值**，此前先经容错转换，超大整数被降级为 `None`——换算解析看不到原配置、无法按 v0.2.5 抛 `NON_FINITE_CONFIG_VALUE`，且可能让年度量两侧同时成为 `None` 而被比较逻辑当成相等。现规定：案例元数据**先按配置值契约校验**（非有限 / 超大整数 / 布尔 / 非数值一律受控报错，附 `label` 与 `reason`），再使用转换结果；未登记（`None`）仍按既有缺参口径处理 | §2.4 预检数值转换、§2.5 有限数门禁、§6 `AC-10` |
| 3 | **换算倍率下溢为非正数同样拒绝**：候选路径检查此前只拒绝 `NaN` / `Infinity`；多个极大但有限的正参数经**反向连乘**（`1/param`）可能下溢为 `0.0` 并被当作有效候选返回，零倍率会把趟次与数量折算为零，也不符合回执 Schema 的正数约束。现规定：**周期倍率必须为有限正数**——溢出 `reason="factor_overflow"`、下溢为非正 `reason="factor_underflow"`，一律受控报错（含年度周期数派生的 `per_year→per_day` 候选） | §2.4、§2.5 工程视角「有限数门禁」、§6 `AC-10` / `AC-12` |

### 0.7 v0.2.6 → v0.2.7 订正摘要（第十一次独立复审）

第十一次复审确认第十轮三项主修复的实现与永久测试基本对应，但指出非有限值过滤**未覆盖所有返回字段**，另有一处文档交叉引用错误。

| 序号 | 订正点 | 落点 |
| :---: | :--- | :--- |
| 1 | **回执透传结构同样过滤非有限值（P2）**：`periodConversionErrors` / `periodConversionsApplied` 从回执读取后原样返回、`metricAvailability` 直接进入年度视图；若这些嵌套字段含 `NaN` / `±Infinity`，最终报告仍会带出非有限数，与 §2.4 及 `AC-10`「报告不含 `Infinity` / `NaN`」冲突。现规定：上述透传结构进入年度视图与报告前必须**递归过滤非有限浮点数**（按缺失 `None` 处理，键、顺序、容器类型与 `flowCategory` 等其它取值不变，范围内换算错误筛选语义不变），并在报告返回前做一次**整体兜底过滤**，确保任何返回字段都不得带出非有限数 | §2.4 预检数值转换、§6 `AC-10` |
| 2 | **文档交叉引用订正（P3）**：§2.4 中「仍未加固的直接 `float()` 入口」此前指向证据 §24.5（实为改动文件清单），实际残留说明位于 §24.6；本版改指 **§25.6**（第十一轮残留说明）并注明 §24.6 为上一轮同项披露 | §2.4 末条 |
| 3 | **规范轴**：未发现可确认的硬性编码规范违规；两处有限数校验与两处可选元数据校验存在轻微重复，按「改动最小、反对过度工程」**暂不抽取**共享辅助逻辑（当前写法清楚，不构成阻断） | — |

---

## 1. 总体路线、目标与 7A 边界

### 1.1 业务视角：为什么先收口 7A，再推进 7B → 7C → 8

当前 Layout 已具备避障寻路、多求解器寻优、DXF 双向读写、预算 Pareto 与真实物流核算等计算能力，但工业工程师在真实项目中仍面临三类直接影响决策可信度与操作闭环的断层：

1. **物流来源与量纲混算导致错误推荐**：当案例仅有起止趟次（FT）或仅有主观关系（SU）时，对比页仍按工艺路线（PR）排序并推荐错误方案；同时，工时、台数、年化运行成本、通道负荷、寻优、敏感性、真实物流、计划实际对账与 Simio 导出等多处将 PR/FT 静默相加，甚至把无物理车次含义的主观关系评分混入物理距离和通道车次。
2. **评估周期与配置变更追溯不足**：按班、周、月建模时，界面、报告与 DXF 图签多处仍写死「每日 / m/日」；修改案例评估周期、年度周期数或周期工时后，不仅缺少对既有 FT 趟次的一致转换保护，还可能覆盖同一天生成的历史计算回执，且不会让旧治理签认与 Simio 仿真绑定自动失效。
3. **空白案例无法在工作台独立闭环**：新建空白案例后缺少产品/物料、评价人、搬运设备与空间规则的草稿维护能力，导致手工录入工艺路线和主观关系保存失败；`X`（不宜邻近）与空间安全间距规则脱节。

因此，平台维持 **7A → 7B → 7C → 8** 四阶段路线，继续暂缓原 6B AI 助手，并将基础主数据维护提前纳入 7A。下表概括各阶段目标与 7A 边界：

| 阶段 | 核心目标 | 状态 | 边界说明 |
| :--- | :--- | :--- | :--- |
| **阶段 7A（本设计）** | 统一有效物流来源与计算可复现 + 评估周期一致 + 空白建案基础主数据与 `X` 联动闭环 | **批准启动** | 7A-1 → 7A-2 → 7A-3 分步实施，每步独立复审 |
| 阶段 7B | 情景独立物流需求实验（`demand_override`）+ 批量建模效率（工艺路线复制、批量改行、产品族） | 下一阶段 | 7A 仅落契约预留、解析入口与失效链 |
| 阶段 7C | 方案归因解释（按产品/评价人筛选重算）、多人评议管理、高阶画布操作 | 规划中 | 不强求全部画布细节作为阶段 8 前置 |
| 阶段 8（原 6B） | 分权 AI 助手与改善机会推荐 | 顺延 | 待口径、基础数据、独立实验与产品归因稳定后启动 |

### 1.2 工程视角：演进原则与明确非目标

- **契约演进原则（替代“零 Schema 修改”与“固定数量限制”）**：所有契约扩展须同时满足**向后兼容**（既有 `required` 不破坏、旧案例与历史回执可正常读取校验）、**历史可追溯**（配置变更不覆盖旧回执）、**计算可复现**（影响结果的策略版本与有效配置随回执留档）。
- **明确非目标（7A 不纳入）**：
  1. 不做工位连续坐标与走廊网络全自由混合整数非线性联合寻优（MINLP）；
  2. 不做通用 CAD 矢量图形编辑器；
  3. 不做叉车/AGV 连续倒车运动学与离散事件排队仿真引擎；
  4. 不在 7A 开发独立需求编辑 UI 或情景级覆盖补丁逻辑（仅预留契约、钩子与失效链，留待 7B-1）；
  5. 不在 7A 做批量工艺路线复制/改行、产品族与单产品画布筛选重算（留待 7B/7C）。

---

## 2. 统一有效物流来源、指标口径与评估周期规范

### 2.1 业务视角：全链路同源算账，绝不静默混算或猜测

工业工程师在一个布局项目里可能掌握三类流线数据：工艺路线（PR）、起止趟次（FT）、主观密切度关系（SU）。阶段 7A 在全平台确立四条不可违背的业务口径：

1. **物理物流与主观评分彻底分账**：只有 PR 和 FT 代表真实物理搬运车次，能够参与物理搬运距离、搬运工时、设备需求台数、年化运行成本、投资回收期、通道车次负荷、混行/逆流交叉、真实物流（装载率/空驶）、计划实际对账以及 Simio 搬运需求导出。主观关系（SU）只代表人员对工位亲疏偏好的加权距离分，**绝对禁止进入任何物理距离、车次、工时、成本、通道冲突或 Simio 搬运清单**。
2. **PR 与 FT 重叠未确认时，全系统一律禁止自动合并、禁止擅自替用户二选一**：若同一案例同时存在有效 PR 和有效 FT，且尚未明确确认两者属于“互不重叠的两批物流”，那么：
   - 展示与比较环节（画布、对比页、HTML 报告、DXF 图签）必须**分别列示 PR 与 FT**，不给合并物理总距，不给唯一推荐第一名，也不基于混加后的车次给出误导性总工时/成本/回收期结论；
   - 计算与求解环节（自动寻优、敏感性压测、真实物流核算、Pareto、计划实际对账、Simio 导出、Hexaly 工作簿导出）**禁止任何模块自行默认挑 PR 或挑 FT**，必须要求用户显式选择单来源（仅 PR / 仅 FT）或在案例设置中确认两者互不重叠后再合并计算。
3. **事实口径归案例统一管理，情景不得越权推翻**：PR 与 FT 是否重叠是对“同一套工厂物流台账”的客观事实判断，统一在案例设置中声明；某个情景的寻优配置可以选择“这次只看 PR”或“这次只看 FT”，但如果案例声明为“重叠未确认”或“存在重叠”，任何情景都不得擅自把两者合并起来算。
4. **无有效数据不强推、平局并列展示、不可比不强行算差值**：所有方案无有效数据时不推荐；多个方案指标一致时并列标出全部最优；存在硬约束违约、**当前生效排名指标所依赖的流线**不可达或跨周期换算缺失的方案不具备排名资格（无关来源的断路不连坐有效单源排名）；评估周期或有效物流来源口径不一致的方案（如只读基准按日、草稿改成按周）不强行排名或算节约。

下表汇总 7 种数据组合下的统一口径行为，供全系统各模块共同遵循：

| 序号 | 有效数据组合 | 案例 `prFtOverlapStatus` | 统一口径判定 | 比较推荐与下游计算行为 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | 仅 PR > 0（FT = 0，SU ≥ 0） | 任意 | `pr_only` | 主物理来源为 PR；物理距离/工时/台数/OPEX/负荷/对账/Simio 全部仅用 PR；SU 仅独立列示 |
| 2 | 仅 FT > 0（PR = 0，SU ≥ 0） | 任意 | `ft_only` | 主物理来源为 FT；全链路物理指标全部仅用 FT；对比按 FT 排名，不再按 0 的 PR 误推 |
| 3 | 仅 SU > 0（PR = 0，FT = 0） | 任意 | `subjective_only` | 对比按 SU 最小推荐（标明非物理搬运距离）；物理距离/工时/台数/OPEX/真实物流/Simio 物理需求均为 0；寻优走纯主观目标 |
| 4 | PR > 0 且 FT > 0 | `disjoint_confirmed` | `physical_pr_ft` | 已确认互不重叠，全链路物理指标按 PR + FT 合并计算；对比按物理总距排名 |
| 5 | PR > 0 且 FT > 0 | `unknown` 或 `overlapping` | **`ambiguous_pr_ft`** | **全系统严禁自动合并、严禁下游擅自二选一**。展示/对比分开列 PR 与 FT 且不给唯一推荐；寻优/敏感性/真实物流/Pareto/对账/Simio/Hexaly 须由用户显式选定 `pr_only` 或 `ft_only`（或在案例确认 `disjoint_confirmed`），否则返 `422 AMBIGUOUS_PR_FT_OVERLAP` |
| 6 | PR = 0，FT = 0，SU = 0 | 任意 | `no_valid_data` | 对比不推荐任何方案；下游物理计算给出明确空数据提示 |
| 7 | 任意有效单口径或确认合并下，多个合格方案指标相等（差值 `≤ 1e-6`） | 对应有效状态 | `ok` + `isTie=true` | 返回全部并列最优方案列表，全部标注「并列最优」 |

### 2.2 工程视角：统一有效物流来源策略引擎 `metric_policy.py` 与配置优先级

新增唯一权威纯函数模块 `engine/solvers/metric_policy.py`（策略版本 `POLICY_VERSION = "7a.1"`），禁止各子模块私自判断流线集合或硬编码 `tvdActualPr` / `PR+FT+SU`。

#### （1）核心枚举与配置优先级（彻底消除案例级 vs 情景级冲突）

- **案例级事实与默认配置（`case.yaml`）**：
  - `prFtOverlapStatus`: `"unknown" | "disjoint_confirmed" | "overlapping"`（默认 `"unknown"`）。**全系统唯一事实落脚点**；情景级 `solver_opt.json` **禁止**自声明重叠事实（取消 v0.1 中可能冲突的 `prFtOverlapConfirmed` 布尔字段）。
  - `defaultPhysicalFlowScope`: `"auto" | "pr_only" | "ft_only" | "physical_pr_ft"`（默认 `"auto"`）。
  - `defaultRankingMetric`: `"auto" | "tvdActualPr" | "tvdActualFt" | "tvdActualSu" | "tvdActualPhysical"`（默认 `"auto"`）。
- **情景/调用级显式覆盖（`views/solver_opt.json` 的 `physicalDistanceScope` 或 API 请求参数 `flowScope` / `rankingMetric`）**：
  - 取值：`"auto" | "pr_only" | "ft_only" | "physical_pr_ft" | "legacy_all_sum"`。
- **确定性优先级与冲突裁决规则（`resolve_effective_logistics_sources(...)`）**：
  1. **显式历史回归复现**：仅当调用方或 `solver_opt` 显式传入 `"legacy_all_sum"` 时，进入历史兼容模式（标 `isLegacyReplay=True`），专用于历史回归审计，默认业务路径绝不自动进入。
  2. **显式单源覆盖（安全收敛）**：若调用级 > 情景级 > 案例级中最高优先级的非 `"auto"` 值为 `"pr_only"` 或 `"ft_only"`，则生效来源锁定为对应单源（即便案例 `prFtOverlapStatus` 为 `"unknown"` 或 `"overlapping"` 也合法，因为单源不存在重算风险）。
  3. **合并请求冲突门禁**：若任一层级（调用级 / 情景级 / 案例级）请求 `"physical_pr_ft"` 或 `"tvdActualPhysical"`，但 `case.yaml` 的 `prFtOverlapStatus != "disjoint_confirmed"` → **立即阻断**，返回错误码 `SCOPE_CONFLICT_PR_FT_OVERLAP`（HTTP `422`），严禁静默降级或覆盖事实状态。
  4. **`"auto"` 统一解析（零猜测）**：当最终生效配置为 `"auto"` 时，按流线激活情况（PR/FT/SU 是否存在正向有效流）严格执行 §2.1 表：
     - 仅 PR → `activePhysicalFlowTypes = ("process_routing",)`、`resolvedScope = "pr_only"`；
     - 仅 FT → `activePhysicalFlowTypes = ("from_to_trip",)`、`resolvedScope = "ft_only"`；
     - PR 与 FT 均有且 `prFtOverlapStatus == "disjoint_confirmed"` → `activePhysicalFlowTypes = ("process_routing", "from_to_trip")`、`resolvedScope = "physical_pr_ft"`；
     - PR 与 FT 均有且 `prFtOverlapStatus != "disjoint_confirmed"` → `status = "ambiguous_pr_ft"`、`activePhysicalFlowTypes = ()`、`requiresUserChoice = True`（展示态分开列 PR/FT；动作态抛 `AMBIGUOUS_PR_FT_OVERLAP`）；
     - 仅 SU → `resolvedScope = "subjective_only"`、`activePhysicalFlowTypes = ()`；
     - 全空 → `status = "no_valid_data"`。

### 2.3 工程视角：全链路 12 个计算与导出入口对齐清单

`resolve_effective_logistics_sources()` 的结果（`activePhysicalFlowTypes`、`resolvedScope`、`status`、`isLegacyReplay`）必须贯穿以下全部 12 类后端入口与前端页面，做到**物理距离、搬运工时、台数、年化运行成本、投资回收期、通道负荷、交叉冲突、真实物流、计划实际对账与 Simio 导出完全同源**：

| 序号 | 源码模块与关键入口 | 当前 `6e9eae3` 缺陷 | 阶段 7A 统一改造契约 |
| :---: | :--- | :--- | :--- |
| 1 | `engine/solvers/metrics.py`（`compute_flow_states`、`compute_edge_loads`、`compute_crossings`、`compute_station_intensity`） | 未校验跨周期折算；`compute_edge_loads` / `compute_crossings` / `compute_station_intensity` 直接汇总全部流线，甚至把 `SU` 权重混进物理 `totalTrips` 与冲突统计 | `compute_flow_states` 接入跨周期折算与缺失阻断标记；`compute_edge_loads` 与 `compute_crossings` **只接受有效物理流线集合**（严格排除 `SU`，在 `ambiguous_pr_ft` 未指定单源时不混加 PR+FT，并输出分来源明细）；`compute_station_intensity` 将物理搬运强度与主观 `byCategory["SU"]` 严格隔离，不再把 SU 加进物理 `totalIntensity` |
| 2 | `engine/solvers/evaluator.py`（`evaluate_scenario` L440–485 & `compare` L560–686） | `hours_by_equipment`/`required_fleet`/`annual_opex` 静默累加 PR+FT；`receiptId` 不含配置哈希；`compare()` 仅按 `tvdActualPr` 排名且不校验周期/口径可比性 | `evaluate_scenario` 按 `activePhysicalFlowTypes` 计算工时/台数/OPEX（`ambiguous_pr_ft` 时置标 `physicalAggregateStatus="ambiguous_pr_ft"` 且明确不生成误导性合并经济结论，同时保留分来源 PR/FT 基础 TVD）；`receiptId` 纳入 `effectiveConfigSha256` 与 `demandOverrideSha256`；`compare()` 接入四重排名资格门禁、跨方案可比性门禁、平局数组与多口径排名 |
| 3 | `engine/solvers/optimizer.py`（L586 / L1164） | `proxy_objective` 与 `authoritative_objective` 混加 `PR+FT+SU` | 接入 `resolve_optimizer_objective()`，支持 `pr_only` / `ft_only` / `physical_pr_ft` / `subjective_only` / `legacy_all_sum`；`ambiguous_pr_ft` 时拒绝静默挑源并返错；代理分与权威分继续逐位相等 |
| 4 | `engine/solvers/gurobi_solver.py`（L252） | 沿用旧混加权重 | 共用 `optimizer.py` 的有效边权与目标构建函数，确保与 CP-SAT/SA/TS 在所有模式下同口径逐位一致 |
| 5 | `engine/solvers/pareto.py`（L653 / L730–860） | `PARETO_METRICS` 仅 2 项且未传给内部求解器；`_economics` 依赖未分源 OPEX | `paretoMetric` 扩展支持 `auto` / `tvdActualPr` / `tvdActualFt` / `tvdActualSu` / `tvdActualPhysical` / `objectiveScore`，并**实际构造 `sub_solver_opt` 传入每个预算档位的内部 `optimize()` 求解**；经济节约严格遵循同源有效 OPEX 与不可达/模糊门禁 |
| 6 | `engine/solvers/sensitivity.py`（L80 `_tvd_block` & 拥堵分析） | `_tvd_block` 混加 `PR+FT+SU`；拥堵通道负荷混入 SU/未分源 PR+FT | 接入统一有效物流来源，物理总距、设备工时、台数与高峰通道饱和度完全基于 `activePhysicalFlowTypes`，`SU` 独立返回不入物理和；`ambiguous_pr_ft` 且未显式选源时阻断 |
| 7 | `engine/solvers/realistic_logistics.py`（L432 `baseline_tvd`） | 混加 `SU` 与未分源 PR+FT | 仅消费 `activePhysicalFlowTypes`，彻底剔除 `SU` 并记录 `excludedSubjectiveFlowCount`；`ambiguous_pr_ft` 且未显式选源时阻断 |
| 8 | `engine/parsers/actual_logistics.py`（`compare_actual_with_plan`、`_sample_rows`） | 计划侧无条件累加全部 PR+FT 流线 | 计划侧改由 `resolve_effective_logistics_sources()` 获取有效物理流线（支持入参 `flowScope`）；`ambiguous_pr_ft` 且未选源时阻断，防止拿“PR+FT 重复相加的计划车次”去对比实际台账得出假偏差 |
| 9 | `engine/adapters/simio_bridge.py`（`_distance_matrix`、`_demand_rows`、指纹与 `isStale`） | 导出需求清单静默合并 PR+FT；`isStale` 未绑定计算配置哈希与 `demandOverrideSha256` | `_demand_rows` 严格按有效物理来源导出（支持显式 `flowScope`，`ambiguous_pr_ft` 未选源时阻断），彻底排除 `SU`；校验指纹与 `simio_runs` 绑定 `effectiveConfigSha256` 与 `demandOverrideSha256` |
| 10 | `engine/exporters/hexaly_excel_exporter.py`（L372） | 工作簿目标混加 `PR+FT+SU` | 与 `optimizer.py` 共用有效目标与权重分解，按有效物理来源与独立主观权重生成 Excel 公式；`ambiguous_pr_ft` 未选源时阻断 |
| 11 | `engine/exporters/report_exporter.py`（L422–487） | 写死「m/日」与 `tvdActualPr` 推荐文案 | 接入统一周期单位与 `rankingPolicy`，如实展示多周期单位、平局、空数据、PR/FT 分列提示与配置快照摘要 |
| 12 | `engine/exporters/dxf_exporter.py`（L362–363）+ 前端工作台 | 图签写死 `tvdActualPr` 与「m/日」；前端硬编码 PR 排序与 `m/日` | DXF 图签按 `evaluationPeriod` 与有效主指标动态渲染；前端统一走 `periodUnits.ts`，服从后端 `rankingPolicy` 与可比性门禁 |

### 2.4 评估周期统一、已有案例切周期机制与跨方案可比性检查

#### 业务视角

车间按班、按日、按周、按月或按年建模时，所有界面与导出文件的单位必须与案例评估周期一致。更重要的是两类真实操作风险必须兜住：

1. **已有案例切换评估周期（含已有 FT 起止趟次）**：如果一个案例原本按「每日」填了 20 条起止趟次（FT）和 3 个产品产量，现在工程师把案例评估周期切换成「每周」，单改个标签会把原来的日车次误当成周车次（直接差 5 倍！）。系统必须先给出一份**影响预检清单**（列出哪些物料会触发换算、哪些既有 FT 趟次将如何按换算倍率放大、哪些情景的旧回执/治理签认/仿真绑定会失效），并让用户明确选择「按换算系数等比折算既有 FT 趟次」还是「确认既有 FT 趟次已是新周期口径、保持原值不变」；一旦落盘中途出现任何校验或写入故障，必须完整回滚，不能把 `case.yaml` 改成了每周而 `anchors.json` 还是每日。
2. **跨周期或跨统计口径的方案禁止直接混排**：如果只读基准案例是按「每日」算的，而工作区里某个副本被改成了「每周”，或者两个方案采用了不同的有效物流来源口径，系统必须立刻识别出“口径不可比”，禁止强行排第一名或算年度节约与回收期。

#### 工程视角

1. **统一周期字典（前后端同源）**：

   下表定义五类规范评估周期的唯一中文标签与单位后缀，后端 `engine/solvers/metric_policy.py` 与前端 `web/ui/src/utils/periodUnits.ts` 严格一致：

   | 规范枚举值 | 周期名称 | 距离单位 | 趟次单位 | 工时单位 |
   | :--- | :--- | :--- | :--- | :--- |
   | `per_shift` | 每班 | `m/班` | `次/班` | `h/班` |
   | `per_day` | 每日 | `m/日` | `次/日` | `h/日` |
   | `per_week` | 每周 | `m/周` | `次/周` | `h/周` |
   | `per_month` | 每月 | `m/月` | `次/月` | `h/月` |
   | `per_year` | 每年 | `m/年` | `次/年` | `h/年` |

2. **跨周期折算与历史案例容错门禁**：
   - `case.yaml` 新增可选 `periodConversion` 对象（均为有限正数）：`shiftsPerDay`、`daysPerWeek`、`weeksPerMonth`、`monthsPerYear`、`daysPerYear`。
   - **新建/修改物料写入门禁**：当 `material.periodUnit != case.evaluationPeriod` 且按 `periodConversion` 无法构造确定性换算倍率时，`#52/#53` 直接返 `422 PERIOD_CONVERSION_MISSING`（附缺失参数名列表，如 `["daysPerWeek"]`）；前端保留已填写的表单内容并提供快捷跳转/内联补录换算参数的入口。
   - **历史案例只读容错门禁**：若既有历史案例中已存在无法换算的跨周期物料，系统允许正常打开和读取案例包（不崩溃），但在评估结果中标记 `hasPeriodConversionError = True`、`periodConversionErrors = [...]`（逐条附 `flowCategory` 指标分组归属）、跳过静默 1:1 混算；**受影响口径**的指标与经济结论一律按不可用处理（`metricAvailability.*.available = False`，业务值为 `None`），且当**当前生效排名指标依赖该口径**时置 `isEligibleForRanking = False`；无关口径的换算异常不连坐有效单源排名，也不得使本口径的工时 / 台数 / 年运行成本不可用。
   - **归属未知一律保守（v0.2.3）**：只有 `PR` / `FT` / `SU`（大小写与空白归一后）算已知归属；`flowCategory` 缺失、空白或**任何不属于这三类的取值**（含 `"XYZ"` 这类非空非法值、非字符串、条目结构异常）一律按「归属未知」处理，保守视为影响**全部**类别，排名资格门禁与切周期预检的范围内筛选必须同源遵循。回执 Schema **可**用枚举约束新回执，但**不能替代**对历史 / 异常输入的保守处理。
   - **展示与导出的「部分结果」纪律**：不可达 / 换算不完整时引擎保留的局部数值仅供诊断，任何展示面（CLI、报告、DXF、对比页）必须按 `metricAvailability` 显示完整指标；部分结果只允许出现在明确标注「不得用于排名、节约或回收期」的诊断区。
3. **整案切换评估周期（`#60 PUT /api/cases/{case_id}/case-settings`）**：
   - 当请求修改 `evaluationPeriod` 且案例中存在 `from_to_trip` 流线时，必须显式传入 `ftConversionMode`：
     - `"scale_by_conversion"`：要求 `periodConversion` 能推导 `oldPeriod -> newPeriod` 的精确正倍率，按倍率同步缩放 `anchors.json` 中全部 `from_to_trip` 的 `tripCountPerPeriod`；
     - `"keep_raw_trips_confirmed"`：用户显式确认保留原 FT 数值不缩放。
     - 未传 `ftConversionMode` 时返 `422 PERIOD_SWITCH_CONFIRMATION_REQUIRED`；选缩放但缺换算倍率时返 `422 PERIOD_CONVERSION_MISSING`。
   - **两阶段预检与双文件原子回滚**：支持 `dryRun: bool = True` 先零写盘返回受影响物料清单、FT 趟次缩放前后预览、将失效的治理/Simio 记录数及校验结果；`dryRun=False` 时先完整校验修改后的 `case.yaml` 与 `anchors.json`，写前备份双文件原始字节，任一写盘或后校验异常立即按原字节回滚 `case.yaml` 与 `anchors.json`，确保零半截状态。
   - **预检等效判定的可用性门禁**：预检的年度视图必须同时保留各指标可用性（`annualVolume.*.metricAvailability`）；相关物流或经济指标不完整（仅可达子集的部分结果 / 范围内换算不完整 / 无有效物流数据）时**不得**给出年度等效结论——`equivalent = False`、`equivalenceStatus = "undetermined"`、`incompleteMetrics[]` 逐项列明；当前有效统计范围之外的换算异常不进入本次判定的换算阻断项（仅列入 `conversionErrors[]` 供审计）；`flowCategory` 缺失 / 空白 / **非法取值**的换算错误一律按归属未知保守计入范围内阻断项。
   - **`equivalenceStatus` 判定顺序（v0.2.3）**：先判数据完整性（`incompleteMetrics` 非空 / 范围内换算错误非空 / 无有效物流数据）→ `undetermined`；**再**判年度差异与显式日历变更（`differences` 非空、`keepFtOriginal`、显式 `periodWorkHours` / `periodsPerYear`）→ `not_equivalent`；数据完整且无差异 → `equivalent`。不完整数据与差异或显式工时变更**并存**时只能返回 `undetermined`，不得误报为「确定不等效」。
   - **预检数值转换的统一数值契约（v0.2.4 / v0.2.5 / v0.2.6 / v0.2.7）**：
     - **数据值容错（v0.2.4 / v0.2.6）**：预检读取**回执 / 配置快照**数值一律经容错转换（`_as_float`），**超大整数**（如 `10**10000`，`float()` 抛 `OverflowError`）与非数值同样视为缺失值（`None`），**不得**让异常数值中断预检流程；**转换成功但结果为非有限**（`NaN` / `±Infinity`）时同样按缺失处理（v0.2.6）——回执的 `annualOpex` / 距离 / 工时 / 台数 / 快照年度周期数均适用。
     - **工时字典、台数与派生量（v0.2.5 / v0.2.6）**：`handlingHoursByEquipment` 与 `requiredFleetByEquipment` 逐值经容错转换，超大整数 / 非数值 / 非有限一律视为缺失值（`None`）；年度距离、年度工时乘积与 FT 年度趟次等**派生量**若溢出为非有限，同样按缺失处理——**预检报告内不得出现 `Infinity` / `NaN`**，也不得因异常数值中断预检。FT 趟次为非有限时按缺失 `None` 处理，**不得伪造为 0**（避免虚假零业务量）；未登记趟次仍按既有 `0.0` 口径。
     - **回执透传结构同样过滤（v0.2.7）**：`metricAvailability`、`periodConversionErrors`、`periodConversionsApplied` 等回执摘要结构进入年度视图与报告前必须**递归过滤非有限浮点数**（按缺失 `None` 处理，键、顺序、容器类型与归属 `flowCategory` 等其它取值保持不变，范围内换算错误筛选语义不变）；报告返回前再做一次**整体兜底过滤**，确保**任何返回字段**都不得带出 `Infinity` / `NaN`。
     - **显式参数与换算配置（v0.2.5）**：显式 `periodWorkHours` / `periodsPerYear`、工作日历倍率及其派生的目标周期工时 / 年度周期数、FT 趟次折算结果，以及传入的 `periodConversion` 换算参数，一律按**配置值契约**处理——`NaN` / `±Infinity` / 超大整数 / 非数值 / 布尔一律抛受控策略错误 `NON_FINITE_CONFIG_VALUE`（`reason` 区分 `overflow` / `non_finite` / `not_a_number` / `bool`），**不得静默降级为缺参**，也不得让裸 `OverflowError` 逃逸。
     - **案例元数据先校验再使用（v0.2.6）**：案例登记的 `periodsPerYear` / `periodWorkHours` 属**配置值**，必须**先按配置值契约校验**（非有限 / 超大整数 / 布尔 / 非数值一律受控报错，附 `label` 与 `reason`），**再**使用转换结果——不得先经容错转换降级为「缺失」（否则换算解析看不到原配置，且可能让年度量两侧同时成为 `None` 而被比较逻辑当成相等）；未登记（`None`）仍按既有缺参口径处理。
     - **周期倍率必须为有限正数（v0.2.6）**：候选路径倍率连乘后若为 `NaN` / `±Infinity`（`reason="factor_overflow"`）或**下溢为非正数**（`reason="factor_underflow"`，含年度周期数派生的 `per_year→per_day` 候选）一律受控报错；零倍率会把趟次与数量折算为零，也不符合回执 Schema 的正数约束。
     - 本版仍**未**改动的直接 `float()` 入口（非复审点名项，按「改动最小」保留）：`engine/solvers/evaluator.py` 的 `case_meta["periodsPerYear"]` 与 `engine/solvers/metrics.py` 的 `plannedVolumePerPeriod`，见证据 **§25.6**（第十一轮残留说明；§24.6 为上一轮同项披露）。
4. **跨周期 / 跨口径可比性检查（`compare()`）**：
   - 比较前校验全部参比情景的 `(evaluationPeriod, resolvedPhysicalScope)`（特别是只读基准情景与工作区草稿情景混比时，需读取各自所属案例包的有效 `case.yaml` 设置）。
   - 若存在不一致：`comparabilityStatus = "incompatible_period_or_scope"`，附 `incomparableReasons[]`，强制 `recommendedScenarioIds = []`、`isEligibleForRanking = False`，且 `deltaVsBaseline`、`annualOpexSaving`、`paybackYears` 全部置 `None`，附三段式中文说明。

### 2.5 纯主观寻优目标、混合尺度解释、Pareto 透传与排名资格门禁

#### 业务视角

1. **纯主观案例也能直接跑自动寻优**：在概念设计初期，车间往往只有主管们打的主观密切度关系（A/E/I/O/U/X），没有任何物理搬运距离。如果自动寻优仍把主观权重默认为 0，算法算出来的目标值全是 0，根本排不出好坏。因此，系统在识别到「纯主观关系案例」且用户未单独设权重时，自动采用有效的主观偏好优化目标，让 CP-SAT、Gurobi、启发式算法和 Pareto 都能真实寻优。
2. **混合优化清楚交代两类量纲**：当同时优化“物理搬运距离（米/周期）”和“主观关系评分（权重 × 米）”时，界面与回执明确展示每一项的原始值、单位、权重、加权贡献和占比，并提醒用户两者的数值尺度不同，避免盲目设 1:1 权重。
3. **Pareto 选什么指标，内部求解器就真正优化什么指标**：以前用户选不同的 Pareto 评价指标时，内部求解器还是按原来的综合目标算，只是在外层换了把尺子量。现在必须把选定的指标真实透传到每一个预算档位的内部求解中，确保「按 FT 优化」「按 SU 优化」「按合并物理总距优化」各自真正求出对应目标的最优前沿。
4. **合格才能参与排名**：无论按哪种口径比较，只要方案存在硬性安全违约、**当前生效排名指标所依赖的流线**不可达或其**依赖口径**的跨周期换算不完整，或与基线周期/口径不可比，就不具备排名资格，防止“靠违约抄近道”或“漏算断路流线”的劣质方案排到第一；某一类流线断路或换算异常只影响依赖它的指标与对应经济性，**不连坐无关来源的有效单源排名**。

#### 工程视角

1. **统一寻优目标函数与分解结构**：
   $$\text{Objective} = w_{\text{phys}} \cdot \text{TVD}_{\text{phys}} + w_{\text{su}} \cdot \text{TVD}_{\text{su}} + w_{\text{hr}} \cdot H_{\text{handling}} + w_{\text{cross}} \cdot C_{\text{crossings}} + w_{\text{reloc}} \cdot P_{\text{relocation}}$$
   - **纯主观案例默认规则**：当 `resolvedScope == "subjective_only"` 且 `objectiveWeights.subjectivePreference` 未设置或为 `0`（非 `legacy_all_sum`）时，自动将有效主观权重设为 `1.0`（同时 `w_phys = 0`、`H_handling = 0`、`C_crossings = 0`），并在 `objectiveBreakdown` 与 `configSnapshot` 中显式记录 `effectiveObjectiveMode = "subjective_only"`、`defaultSubjectiveWeightApplied = True`；若用户显式设置了 `subjectivePreference > 0`，则按用户值计算。
   - **混合案例权重与尺度元数据**：当物理源与主观源同时存在时，`w_phys = objectiveWeights.tvdActual`（单位 `1 / (m/周期)`），`w_su = objectiveWeights.subjectivePreference`（默认 `0.0`，单位 `1 / (主观分·m)`）。结果返回 `objectiveBreakdown`：包含每项的 `rawValue`、`unit`、`weight`、`weightedContribution`、`sharePct` 及 `scaleNotice`（中文尺度提示，前端业务视角可见）。
   - **历史兼容复现**：仅在显式指定 `physicalDistanceScope == "legacy_all_sum"` 时启用旧公式 `w_tvd * (PR + FT + SU)`，并标 `isLegacyReplay = True`。
2. **Pareto 内部求解器真实透传（`engine/solvers/pareto.py`）**：
   - `PARETO_METRICS` 扩展为 `("auto", "tvdActualPr", "tvdActualFt", "tvdActualSu", "tvdActualPhysical", "objectiveScore")`。
   - 先通过 `metric_policy.resolve_pareto_metric(...)` 将 `"auto"` 解析为具体指标；若处于 `ambiguous_pr_ft` 或请求 `tvdActualPhysical` 但未确认 `disjoint_confirmed`，**同步阻断**（`422 AMBIGUOUS_PR_FT_OVERLAP` / `SCOPE_CONFLICT_PR_FT_OVERLAP`）。
   - 对每个预算档位的内部 `optimize()` 调用，构造专用 `sub_solver_opt`：
     - `tvdActualPr` → `physicalDistanceScope="pr_only"`，`objectiveWeights={tvdActual: 1.0, subjectivePreference: 0.0, handlingHours: 0.0, crossings: 0.0, relocationPenalty: 0.0}`；
     - `tvdActualFt` → `physicalDistanceScope="ft_only"`，`objectiveWeights={tvdActual: 1.0, subjectivePreference: 0.0, handlingHours: 0.0, crossings: 0.0, relocationPenalty: 0.0}`；
     - `tvdActualPhysical` → `physicalDistanceScope="physical_pr_ft"`，`objectiveWeights={tvdActual: 1.0, subjectivePreference: 0.0, handlingHours: 0.0, crossings: 0.0, relocationPenalty: 0.0}`；
     - `tvdActualSu` → `physicalDistanceScope="auto"`（配合 `effectiveObjectiveMode="subjective_only"`），`objectiveWeights={tvdActual: 0.0, subjectivePreference: 1.0, handlingHours: 0.0, crossings: 0.0, relocationPenalty: 0.0}`；
     - `objectiveScore` → 沿用用户配置的 `solver_opt.objectiveWeights` 与已解析的有效口径。
   - 预算约束由 `max_relocation_budget` 施加，不再受内层 `relocationPenalty` 干扰，从而保证每一档预算下求出的前沿点是该 `paretoMetric` 的真实最优解。
3. **四重 `isEligibleForRanking` 排名资格门禁**：
   单情景具备排名资格当且仅当同时满足：
   - `hardGateViolations == 0`；
   - **当前生效排名指标所依赖的流线**全部可达（`unreachableFlows == 0`；无关来源的断路不连坐有效单源排名）；
   - 数据完整：**当前生效排名指标所依赖口径**无跨周期换算缺失 / 冲突——即 `periodConversionErrors[]` 中 `flowCategory` 属于该指标依赖类别（`METRIC_DEPENDENT_CATEGORIES`）的条目为空，且当前激活对比指标有效（非 `no_valid_data`、非 `ambiguous_pr_ft`）；无关口径的换算异常不阻断排名。**归属未知的历史回执**（只有 `hasPeriodConversionError` 布尔标记或条目缺 `flowCategory`）保守视为影响全部类别，不得放宽既有阻断；**任何不属于 `PR` / `FT` / `SU` 的 `flowCategory` 取值**（含 `"XYZ"` 这类非空非法值、非字符串与条目结构异常）同样按归属未知保守处理（v0.2.3）；
   - 跨方案可比：`comparabilityStatus == "comparable"`。
   任何一条不满足，即置 `isEligibleForRanking = False`，并在 `ineligibleReasons[]` 返回纯中文业务原因；经济性（工时、成本、节约与回收期）按当前生效物理来源的数据完整性**独立判定**——**有效物理来源范围内**存在断路或换算问题时对应经济结论置空，范围之外的换算异常与无关来源的断路不影响有效单源排名与本口径经济结论。
4. **目标权重与生效配置的有限数门禁（v0.2.3）**：
   - 寻优请求模型（`OptimizeRequest` / `ParetoOptimizeRequest`）必须拒绝非有限数（`NaN` / `±Infinity`，含 `1e999` 这类会被解析为 `Infinity` 的超大指数输入）：`objectiveWeights`、`solverOptOverride` 内**全部数值叶子**（防止绕过字段校验的后门）、`maxRelocationBudget`、`budgetLevels`、`relocationCostByRole`；非数值叶子（字符串 / 布尔 / `null`）不受影响，既有负数拦截不得回归。
   - 共享入口同样设防：`metric_policy` 的权重解析入口对非有限权重抛 `NON_FINITE_CONFIG_VALUE`（**不得静默丢弃**，否则「请求权重」与「生效权重」不一致却仍生成快照与摘要）；配置摘要序列化必须 `allow_nan=False`，非有限值一律阻断，不得产出非标准 `Infinity` / `NaN`（接口层统一转 `422`）。**超大整数溢出（v0.2.4）**：共享权重解析入口对整数执行 `float(value)` 抛出的裸 `OverflowError` 与 `NaN` / `±Infinity` 同级，必须同样映射为 `NON_FINITE_CONFIG_VALUE`（附 `weightKey` 与 `reason="overflow"`），不得让未受控异常逃逸出共享入口；快照构造路径的数值转换（`_as_number`）按既有容错契约返回 `None`。
   - **周期换算配置同属该门禁（v0.2.5 / v0.2.6）**：`normalize_period_conversion` 对**存在但非有限**的换算参数（`NaN` / `±Infinity` / `float()` 抛 `OverflowError` 的超大整数）一律抛 `NON_FINITE_CONFIG_VALUE`（附 `paramKey` 与 `reason="overflow"` / `"non_finite"`），**不得静默丢弃**（静默丢弃会把「参数写错」伪装成「参数缺失」，进而按缺参口径生成缺换算的快照）；`resolve_period_conversion` 对候选路径倍率连乘溢出（`reason="factor_overflow"`）与案例年度周期数非有限同样受控报错。**周期倍率必须为有限正数（v0.2.6）**：极大但有限的正参数经反向连乘（`1/param`）可能下溢为 `0.0`，零倍率会把趟次与数量折算为零、也不符合回执 Schema 的正数约束，因此**下溢为非正数同样受控报错**（`reason="factor_underflow"`，含年度周期数派生的 `per_year→per_day` 候选）。**既有口径不变**：非数值 / 布尔 / 非正数的换算参数仍按缺参处理，不改变既有断言。
5. **「寻优时整案门禁」的有意范围（v0.2.3 澄清）**：`require_complete_conversion=True` / `assert_complete_period_conversion()` **有意**检查全部 PR/FT 换算错误，不随当前目标依赖范围收窄——寻优结果须跨口径可复现可比，且寻优目标可能同时组合多口径来源；这与「排名 / 比较按生效指标依赖范围判断」是**两条不同规则**（前者管寻优入口的数据完整性，后者管排名资格的连坐范围），不得互相混淆。

---

## 3. 向后兼容契约演进、计算可复现与 7B 预留边界

### 3.1 业务视角：每次算账留全底稿，改了配置不覆写老账，旧签认自动作废

工程评审最怕两件事：一是“上个月导出的报告今天复算不出来，也不知道当时用的是按日还是按周、年工作天数是多少”；二是“把每年工作天数从 250 天改成了 300 天，系统把老回执悄悄覆盖了，上个月签认放行的治理审核却还挂着绿灯”。

阶段 7A 在契约与存储层把这三道锁全部扣死：

1. **每次计算自带「配置快照与策略版本」**：记录当时生效的周期、工时、年周期数、目标负荷率、PR/FT 重叠状态、有效物流来源、换算系数及策略版本，日后随时可审计、可复现。
2. **改任何计算参数都生成新回执，绝不覆盖历史回执**：历史回执完整保存在本地数据库，可随时追溯对比。
3. **配置一变，旧治理签认与旧 Simio 校准立即标为「已过期」**：防止拿着旧周期或旧口径下的签认与仿真去背书新计算结论。

### 3.2 工程视角：向后兼容契约扩展清单（无硬性数量限制，遵循兼容/可读/复现三原则）

下表列出阶段 7A 涉及的全部向后兼容契约与存储扩展；所有新增字段均为**可选字段**，既有 `required` 列表、`cases/benchmarks/bm_mfg_wh_01/` 的 9 份冻结 JSON 及历史数据库记录保持零破坏兼容：

| 目标文件 / 存储表 | 新增可选字段 / 结构 | 类型与语义 | 兼容性与复现保障 |
| :--- | :--- | :--- | :--- |
| `profiles/schemas/common/metadata.schema.json`（`$defs.InputHashes`） | `effectiveConfigSha256`、`demandOverrideSha256` | `oneOf: [Sha256Hex, null]`（均不入 `required`） | 历史 7 键回执继续合法；7A 写入 `effectiveConfigSha256`（SHA-256），`demandOverrideSha256` 无独立覆盖时为 `null` |
| `profiles/schemas/bundles/calculation_receipt.schema.json` | `policyVersion`、`configSnapshot`、`metricSummary` | 均为可选顶层字段；`policyVersion` 为字符串（如 `"7a.1"`）；`configSnapshot` 固化有效周期/工时/年周期/负荷率/重叠状态/有效来源/换算表/复现标志；`metricSummary` 记物理分源状态、跨周期错误与完备性 | 既有 `metrics` 全部必需键保持不变；任何历史回执不经迁移可直接通过 `validate_receipt()` |
| `profiles/schemas/views/solver_opt.schema.json` | `physicalDistanceScope`、`objectiveWeights.subjectivePreference` | `physicalDistanceScope` 枚举 `"auto" \| "pr_only" \| "ft_only" \| "physical_pr_ft" \| "legacy_all_sum"`；`subjectivePreference >= 0` | 不设 `prFtOverlapConfirmed`（事实口径唯一归属 `case.yaml`）；旧 `solver_opt.json` 零修改通过校验 |
| `profiles/schemas/objects/SpatialConstraintRule.schema.json` | `isActive` | 可选 `boolean`（缺省视作 `true`） | 支持空间规则软停用/重新启用并保留审计轨迹，旧规则缺该键默认启用 |
| `case.yaml`（案例级配置） | `prFtOverlapStatus`、`defaultPhysicalFlowScope`、`defaultRankingMetric`、`periodConversion` | 均为可选；缺省按 `unknown` / `auto` / `auto` / `{}` 加载 | 旧案例 `case.yaml` 零修改可读 |
| `engine/solvers/evaluator.py` + `engine/storage/sqlite_store.py` | `receiptId` 摘要算法升级 + SQLite 兼容列（`effective_config_sha256`、`demand_override_sha256`） | `receiptId` 摘要输入新增 `policyVersion`、`effectiveConfigSha256`、`demandOverrideSha256`；`receipts`/`governance_reviews`/`simio_runs` 通过幂等 `ALTER TABLE` 补列（旧行默认 `''`） | 修改 `case.yaml` 计算参数生成新 `receiptId`，**绝不覆盖历史回执**；旧库无损升级 |
| `engine/contracts.py` + `engine/ai_governance/snapshot.py` + `engine/adapters/simio_bridge.py` | 失效范围扩充 | `VALIDITY_SCOPE`（`routingAndTvd`、`costAndFleet`、`heatmapRender`）、治理 `BOUND_HASH_KEYS` 与 Simio `isStale` 同步纳入 `effectiveConfigSha256` 与 `demandOverrideSha256` | 修改周期/工时/年周期/换算/重叠状态或未来独立需求后，评估缓存、治理签认（`stale`）与 Simio 校准（`isStale=true`）同步自动失效 |

> **兼容判定细节**：对于 7A 之前写入 SQLite 的历史 `governance_reviews` 与 `simio_runs`（库中 `effective_config_sha256` 为空串），只有当对比双方都具值且不等、或历史记录本就绑定旧锚点/布局哈希不等时才触发 `stale`；对于 7A 之后新生成的记录，均持久化完整的 `effectiveConfigSha256` 与 `demandOverrideSha256`，任何计算配置变更立即精准触发失效。

**Simio 普通重试幂等与主动恢复口径（v0.2.1 正式写入，用户确认）**：

> 同一案例、同一情景、相同原始字节且影响核验的上下文一致时，普通重试复用原核验编号与首次接收时间，不新增历史记录，不修改原归档，也不改变当前生效版本；响应须分别返回历史核验结果与当前实际生效状态。若影响核验的来源、配置或输入发生变化，须重新核验并独立留痕，不得覆盖此前记录。用户主动恢复历史版本属独立操作，须按当前依赖重新核验，通过后才可切换并单独留存恢复事件。试算（dryRun=true）全程不写盘。

对应实现：`engine/adapters/simio_bridge.py` 的 `_fill_duplicate()`——历史字段（`runId` / `storedAt` / `originalCalibrationStatus` / `isDuplicateRetry=True` / `activeViewWritten=False`）保持不变，当前实时生效字段（`isCurrentlyActive` / `calibrationIsBlocked` / `currentCalibrationStatus` / `currentCalibrationReasons` / `activeRunId`）一律取自 `des_sim_calibration_state()` 这一**唯一活跃态真相源**；`restore_simio_run()` 为独立恢复操作，按当前依赖重新核验并单独留存恢复事件。

### 3.3 工程视角：7B-1 情景独立需求（`demand_override.json`）预留边界

阶段 7A **不实现**情景独立需求的编辑 UI 与覆盖补丁业务，仅严格落实以下三项架构预留，同时写死 7B-1 必须遵守的冻结可恢复契约：

1. **7B-1 冻结可恢复原则（写入契约前置约束）**：
   - 当 7B-1 引入 `scenarios/<id>/views/demand_override.json` 且用户将某情景设为「独立冻结需求」时，**严禁仅记录一个 `baseAnchorSha256` 指针而把共享 `anchors.json` 改掉后无处复原**。
   - 7B-1 必须二选一落盘可实际恢复的数据源（推荐方案 A）：
     - **方案 A（推荐）**：在 `views/demand_override.json` 中固化该情景冻结时刻的完整 `effectiveDemandSnapshot`（物料定义与搬运流快照）及 `baseAnchorSha256` / `lockedAt`，使其完全自包含、可随时重算与复现；
     - **方案 B**：在工作区 `snapshots/<anchor_sha256>.json` 持久化不可变基线快照，并由 `demand_override.json` 引用 `baseDemandSnapshotRef` + `baseAnchorSha256` 叠加补丁还原。
   - 共享 `anchors.json` 后续变更时，绝不静默改写独立冻结情景，仅在界面提示「共享主数据已更新，可手动选择同步」。
2. **7A 实际落地的三项最小预留**：
   - **契约槽位**：`InputHashes` 增加可选 `demandOverrideSha256`，`compute_input_hashes()` 在检测到 `views/demand_override.json` 时计算其 SHA-256，否则填 `None`；
   - **失效联动**：`VALIDITY_SCOPE`、`receiptId` 摘要、治理 `BOUND_HASH_KEYS` 与 Simio `isStale` 均接入 `demandOverrideSha256`；
   - **解析入口钩子**：在 `engine/parsers/case_loader.py` 新增 `resolve_effective_demand(case: CasePackage, scenario: ScenarioPackage) -> dict[str, Any]`，7A 阶段直接返回 `case.anchors`（透传零行为改变），`evaluator.py`、`actual_logistics.py`、`simio_bridge.py` 统一经此入口读取需求，7B-1 只需在此单点挂载覆盖还原。

---

## 4. 草稿态基础主数据维护（TASK-07 提前纳入 7A）

### 4.1 业务视角：空白案例在工作台内完整跑通建模闭环

在空白案例中，工程师不再需要准备外部 Excel 或手工改 JSON，直接在工作台的「基础数据台账」或画布弹窗的「+ 就地新建」中维护四类基础主数据，并保持两处表单体验完全一致：

- **产品与物料**：维护名称、编码（自动生成可微调）、类别（成品/在制品/原材料/SKU）、周期产量、产量周期单位、主观评价权重（可选）、单件重量（可选）。修改既有物料产量或周期时，先经「影响预检」展示受影响的工艺路线与情景清单再确认落盘；若跨周期缺换算系数，保留全部表单输入并提供便捷换算参数补充入口。
- **评价人**：维护姓名、部门（可选）、评价权重（默认 `1.0`）。
- **搬运设备**：维护名称、搬运方式、额定速度、装卸时间、默认装载量、通道宽度与限高需求、有效系数、可用台数及基础小时成本；提供贴合车间实际的中文参考预设（如标准电动叉车、人工手推车、潜伏式 AGV）供用户按需点选并修改。
- **空间与安全约束规则（完整最小生命周期）**：支持独立**新建、修改、停用/重新启用**工位间最小净距或最大邻近规则，既可在台账独立管理，也可在 `X` 级主观关系弹窗内主动联动创建或化解冲突。停用后的规则保留在台账中标「已停用」供审计追溯，不再触发画布与治理违约，可随时重新启用。

下表明确 7A 与 7B 的基础主数据功能边界：

| 主数据对象 | 阶段 7A 最小完整能力 | 留待阶段 7B 扩展 |
| :--- | :--- | :--- |
| 产品与物料 | 新建、修改（含产量/周期变更影响预检与跨周期补录引导）、查看 | 批量改产量、产品族归类、Excel 差异同步 |
| 评价人 | 新建、修改姓名/部门/权重、查看 | 多人评议矩阵导入导出与分歧对比 |
| 搬运设备 | 新建（含常用中文预设）、修改参数、查看 | 班次日历精细化、多车型动态混派 |
| 工艺路线与搬运流 | 单条新增（PR/FT/SU）与删除（修复并复用现有弹窗） | 整条产品工艺路线复制、批量改行/换车 |
| 空间约束规则 | 新建、修改、停用/重新启用（`isActive`）、冲突处置闭环 | 规则模板库与按车间分区批量套用 |

### 4.2 工程视角：写入边界、草稿身份与引擎模块

- **只读基准保护**：纯只读基准案例（`cases/benchmarks/` 且无工作区可写副本）调用 `#52–#60` 一律返 `403 FORBIDDEN_READONLY_BENCHMARK`，磁盘零变动。
- **契约与身份门禁**：新增纯引擎模块 `engine/parsers/anchor_editor.py`（零案例硬编码），所有经工作台新建/修改的主锚点统一标记 `authorityStatus: "candidate_not_approved"`、`temporalGroup: "projected_suggestion"`、`dataOrigin: "simulation"`、`sourceSystem: "LAYOUT-WORKBENCH"`；落盘前强制过 `validate_anchors()`，失败返 `422 CONTRACT_VIOLATION` 且零写盘；原子写入后 `anchorSha256` 变更自动使旧治理签认与旧 Simio 绑定失效。
- **空间规则生命周期支持**：`evaluator.py::_evaluate_violations()` 检查空间约束规则时，跳过 `rule.get("isActive", True) is False` 的已停用规则；前端「基础数据台账」与 `ElementDialogs.tsx` 共用 `MasterDataForms.tsx`。

---

## 5. 主观关系手工录入修复与 `X` 不宜邻近间距联动（TASK-04 + TASK-05）

### 5.1 业务视角：能顺畅保存，且由工程师基于现场依据决定是否建硬约束

1. **修复主观关系保存失败**：在流线弹窗选择「主观关系」时，显式提供「关联产品/物料（必填）」「评价人（必填）」「密切度等级（A/E/I/O/U/X，必填）」「评价理由（可选）」；空白案例下可直接点「+ 新建产品」「+ 新建评价人」就地创建并自动回填；校验报错时完整保留表单已填项，绝不清空重填。
2. **`X` 级不宜邻近的审慎联动（不编造默认净距）**：
   - 当用户选中密切度等级 `X` 时，界面展开「是否同步建立空间安全间距规则」选择区，**绝不预填缺少业务依据的通用安全净距（例如不自动填 `5.0 m`）**，而是由用户主动二选一：
     - **选项 A：同时建立空间安全间距规则** —— 用户结合本厂工艺、安全、消防或防振规范主动填写「最小净距（米，必填，无默认伪造值）」，并选择距离基准（边缘净距 / 中心距）、约束类别（安全隔离 / 污染防护 / 噪声热源振动 / 消防规范）和严格等级（硬性阻断 / 预警提示）及中文说明；提交后原子生成「主观关系 + 空间规则」。
     - **选项 B：仅记录主观不宜邻近意见** —— 不建立空间间距门禁，界面如实提示「当前仅记为主观意见，画布与治理审查不会据此产生净距阻断」。
   - **冲突闭环**：若两工位间已存在同类别、同距离基准的空间规则，系统不静默重复创建，而是返回已有规则详情，引导用户选择「直接更新既有规则（如调大净距或重新启用）」或「保留既有规则，本次仅记主观意见」。

### 5.2 工程视角：原子接口扩展与冲突负载

- `#14 POST /api/cases/{case_id}/scenarios/{scenario_id}/elements/flow` 新增可选 `linkedSpatialRule`（仅当 `flowType == "subjective_opinion"` 且 `closenessGrade == "X"` 时合法，否则 `400 INVALID_PARAMETER`；且 `minDistanceM` 为必填有限正数，后端不提供隐式默认值）。
- 同一次 `anchors.json` 内存修改中原子追加 `MaterialFlowSpec` 与 `SpatialConstraintRule`（或当用户显式传 `onRuleConflict: "update_existing"` 时同步更新既有同键规则），统一过 `validate_anchors()`，任一失败整体回滚不落盘。
- 默认 `onRuleConflict: "reject"` 遇到同工位对同类别同基准规则时，返回 `409 SPATIAL_RULE_CONFLICT` 并在 `details.existingRule` 返回既有规则 ID、中文名称、`minDistanceM`、`severity` 与 `isActive`，前端直接承接冲突处置对话。

---

## 6. REST 接口契约设计（`51 → 60` 业务接口）

### 6.1 业务视角

保留前序 51 个接口全部向后兼容；新增 9 个接口（`#52–#60`）完整覆盖物料、评价人、搬运设备、空间规则（含修改与停用）及案例计算口径/评估周期切换，所有修改类操作均先校验权限与合法性再落盘。

### 6.2 工程视角：既有接口兼容扩展清单

下表汇总阶段 7A 对既有接口的向后兼容扩展（只增可选入参或响应字段，不删改既有键名）：

| 接口编号与路径 | 兼容扩展内容 |
| :--- | :--- |
| `#10 POST /api/cases/{case_id}/compare` | 入参增可选 `rankingMetric`、`flowScope`；响应增 `rankingPolicy`、`activeMetricKey`、`metricUnit`、`evaluationPeriod`、`comparabilityStatus`、`incomparableReasons`、`recommendedScenarioIds`、`isTie`、`requiresUserChoice`、`compareRankPctByMetric`；保留 `compareRankPrPct` |
| `#05/#06/#08`（`evaluation_payload`） | 响应附带 `policyVersion`、`configSnapshot`、`periodMeta`、`metricSummary`（含 `resolvedScope`、`physicalAggregateStatus`、`hasPeriodConversionError`、`periodConversionErrors`、`activeSources`） |
| `#14 POST .../elements/flow` | 入参增可选 `linkedSpatialRule` 与 `onRuleConflict`；冲突返 `409 SPATIAL_RULE_CONFLICT` 含 `existingRule` |
| `#18 POST .../optimize` & `#46 POST .../pareto` | 支持 `physicalDistanceScope`、`objectiveWeights.subjectivePreference`；`pareto` 扩展 `paretoMetric` 并透传至内层求解；`ambiguous_pr_ft` 返 `422 AMBIGUOUS_PR_FT_OVERLAP`；响应返回 `objectiveBreakdown`、`configSnapshot`、`isLegacyReplay` |
| `#22 POST .../sensitivity`、`#47 POST .../realistic-logistics`、`#48/#49` 计划实际对账、`#50` Simio 导出 | 均支持可选 `flowScope`；统一接入有效物流来源，彻底排除 `SU`，`ambiguous_pr_ft` 且未显式选源时返 `422 AMBIGUOUS_PR_FT_OVERLAP`；`#50/#51` 绑定 `effectiveConfigSha256` 与 `demandOverrideSha256` |
| `#36` Hexaly Excel、`#42` DXF、HTML 导出 | 统一接入 `metric_policy`、`periodMeta` 与 `configSnapshot` |

### 6.3 工程视角：新增 9 个 REST 接口清单（`#52–#60`，累计 60 业务接口 / 61 含 `/api/health`）

下表列出收敛至新路由 `web/api/routers/master_data.py` 的 9 个接口：

| 编号 | 方法与路径 | 用途 | 核心门禁与错误码 |
| :---: | :--- | :--- | :--- |
| `#52` | `POST /api/cases/{case_id}/anchors/materials` | 新建草稿物料/产品 | 只读 `403`；重名 `409`；跨周期缺换算 `422 PERIOD_CONVERSION_MISSING` |
| `#53` | `PUT /api/cases/{case_id}/anchors/materials/{material_id}` | 修改物料属性/产量/周期（支持 `dryRun=true` 影响预检） | 只读 `403`；不存在 `404`；跨周期缺换算 `422 PERIOD_CONVERSION_MISSING` |
| `#54` | `POST /api/cases/{case_id}/anchors/evaluators` | 新建草稿评价人 | 只读 `403`；重名 `409`；契约失败 `422` |
| `#55` | `PUT /api/cases/{case_id}/anchors/evaluators/{evaluator_id}` | 修改草稿评价人 | 只读 `403`；不存在 `404`；契约失败 `422` |
| `#56` | `POST /api/cases/{case_id}/anchors/equipments` | 新建草稿搬运设备（支持预设模板展开） | 只读 `403`；重名 `409`；契约失败 `422` |
| `#57` | `PUT /api/cases/{case_id}/anchors/equipments/{equipment_id}` | 修改搬运设备参数 | 只读 `403`；不存在 `404`；契约失败 `422` |
| `#58` | `POST /api/cases/{case_id}/anchors/spatial-rules` | 新建空间安全/邻近约束规则 | 只读 `403`；工位不存在 `404`；重复规则 `409 SPATIAL_RULE_CONFLICT`（含 `existingRule`） |
| `#59` | `PUT /api/cases/{case_id}/anchors/spatial-rules/{rule_id}` | 修改空间规则参数或停用/重新启用（`isActive`） | 只读 `403`；不存在 `404`；契约失败 `422`；变更后刷新回执与失效链 |
| `#60` | `PUT /api/cases/{case_id}/case-settings` | 修改案例级计算配置与评估周期切换（支持 `dryRun=true`、`ftConversionMode` 及双文件原子回滚） | 只读 `403`；切周期缺 FT 确认 `422 PERIOD_SWITCH_CONFIRMATION_REQUIRED`；缺换算 `422 PERIOD_CONVERSION_MISSING`；重叠冲突 `422 SCOPE_CONFLICT_PR_FT_OVERLAP` |

---

## 7. 业务视角去程序化与三段式异常规范

### 7.1 业务视角

默认业务视角一律禁止直出 `tvdActualPr`、`prFtOverlapStatus`、`ambiguous_pr_ft`、`effectiveConfigSha256`、`legacy_all_sum`、`per_week`、`isActive` 等技术字段与内部编码；所有口径阻断、跨周期缺失与不可比提示均按「触发情况 → 系统动作 → 处理建议」三段式中文表述，原始技术信息收纳进「工程视角 / 查看技术细节」折叠块。

阶段 7A-1 第五次复审补充（规范 1–4）：

- 正文不得出现 `per_year->per_day`、`periodsPerYear`、`isEligibleForRanking=true`、`s01_baseline=pr_only` 这类机器表达式；机器值一律留在结构化回执与报表「审计明细」折叠块。
- 换算**设置冲突**（例如「每年工作天数 300」与「每年周期数 250」并存）与换算**参数缺失**必须分开表述：冲突要列出互相冲突的设置及其取值与倍率，并指导先统一再计算，**不得**提示「补充缺失参数」。
- 混用口径的不可比提示只给业务结论与统一指引，逐方案差异在正文用**方案名称 + 中文来源**说明。
- 全组无有效物流数据时，排名栏与正文应提示**先补充搬运或关系数据**；只有多来源待选（PR 与 FT 未确认互不重叠）时才引导选择物流统计口径；不参与排名原因不得出现空括号。


### 7.2 工程视角：五类核心门控的三段式表达契约

下表规范阶段 7A 新增的五类门控场景的前后台表现：

| 场景 | 工程码 / 状态 | 默认业务视角三段式文案要点 | 工程视角明细 |
| :--- | :--- | :--- | :--- |
| PR + FT 重叠未确认 | `AMBIGUOUS_PR_FT_OVERLAP` / `ambiguous_pr_ft` | 触发：同时存在工艺路线与起止趟次且未确认无重叠 → 动作：分开列示、不自动合并且不给唯一推荐（计算任务暂拦截） → 处理：显式选择单来源或于案例设置确认互不重叠 | `prFtOverlapStatus`, `activeSources` |
| 跨周期缺换算系数 | `PERIOD_CONVERSION_MISSING` | 触发：物料周期与案例评估周期不一致且缺换算倍率 → 动作：保留已填表单并拦截落盘（历史案例标注不完整） → 处理：统一周期或在快捷入口补录每周天数等换算参数 | `missingKeys`, `fromPeriod`, `toPeriod` |
| 跨周期换算设置冲突 | `PERIOD_CONVERSION_CONFLICT` | 触发：同一折算存在多条倍率不一致的设置（如「每年工作天数 300」与「每年周期数 250」并存） → 动作：拒绝折算、跳过受影响流线并标注口径不完整 → 处理：**先统一这些设置**（使各路径折算倍率一致）后再计算；正文不得提示「补充缺失参数」，也不得直出 `per_year->per_day` / `periodsPerYear` | `errorCode`, `fromPeriod`, `toPeriod`, `candidates` |
| 切周期未确认既有 FT | `PERIOD_SWITCH_CONFIRMATION_REQUIRED` | 触发：切换评估周期且案例存在既有起止趟次 → 动作：展示受影响趟次清单，等待确认处理方式 → 处理：选择按换算倍率等比折算或确认保持原值 | `affectedFtCount`, `conversionFactor` |
| 跨方案周期/口径不可比 | `incompatible_period_or_scope` | 触发：参比方案的评估周期或有效物流来源不一致 → 动作：暂停自动排名及节约/回收期计算 → 处理：将参比方案统一至相同周期与统计口径后再比较 | `scenarioPeriods`, `scenarioScopes` |
| 无有效数据 / 真实平局 | `no_valid_data` / `isTie=true` | 触发：无有效流线（或多个合格方案主指标完全一致） → 动作：不强推推荐结论（或并列标注全部最优方案）；排名栏与正文提示**先补充搬运或关系数据**（只有多来源待选才引导选择物流统计口径），不参与排名原因不得出现空括号 → 处理：补充搬运/关系数据（或结合工时、回收期与拥堵进一步择优） | `recommendedScenarioIds`, `isTie` |

---

## 8. 黄金基准演进策略与 13 项专项验收算例矩阵

### 8.1 业务视角：纠偏历史误述，严格区分「历史兼容回归」与「修正后新黄金基准」

在 v0.1 中曾误认为 `bm_mfg_wh_01` 的历史搬运工时、设备台数与年化运行成本属于单来源指标。经源码复核确认：在 `6e9eae3` 基线上，`bm_mfg_wh_01` 同时包含 PR、FT 和 SU 三类流线，因此：

- **真正不受影响的单来源基准**：`tvdActualPr`（5840.0 / 3160.0 / 0）、`tvdEuclidPr`、`tvdActualFt`、`tvdEuclidFt`、`tvdActualSu`、`tvdEuclidSu` 与三类 `aisleEffectiveness*` 以及几何违约、不可达流线清单，继续逐位保持与 `bm_mfg_wh_01` 黄金值一致。
- **历史上存在混加缺陷的聚合指标**：工时、设备台数、年化运行成本、通道负荷（此前甚至把 SU 权重加进了通道 `totalTrips`）、交叉冲突、寻优目标（`PR+FT+SU`）、真实物流与计划实际对账基准——这些均属于**历史混加口径**。

因此采用**严格两轨基准策略**：

1. **历史兼容回归轨（`legacy_all_sum`）**：显式传入 `physicalDistanceScope="legacy_all_sum"`（及既有基准兼容回归夹具）时，精准复现 pre-7A 历史目标与指标数值，仅用于验证历史数据可读取、可追溯、可解释差异来源；**不得把存在混加缺陷的历史口径当作默认业务口径**。
2. **修正后独立黄金基准轨（`POLICY_VERSION = "7a.1"`）**：在测试套件中为修正后的有效物流来源机制建立独立、手算可复核的新黄金基准表（涵盖 `pr_only`、`ft_only`、`physical_pr_ft` 已确认无重叠、`subjective_only` 四种模式下的 TVD、工时、台数、OPEX、通道负荷、交叉冲突、真实物流、计划实际对账、Simio 导出及 CP-SAT/Gurobi 寻优最优解），同时保持 `cases/benchmarks/bm_mfg_wh_01/` 下的 9 份冻结 JSON **零修改**。

### 8.2 工程视角：13 项专项验收算例矩阵（`AC-01`–`AC-13`）

除既有回归与上述两轨基准外，阶段 7A 验收必须完整跑通以下 **13 项专项算例**（其中 `AC-01`–`AC-06` 与 `AC-08`–`AC-13` 须先在 7A-1/7A-2 引擎与接口层通过硬断言，再与 `AC-07` 一起在 7A-3 浏览器端到端全量闭环）：

| 编号 | 专项算例名称 | 核心验证构造 | 业务层期望 | 工程层硬断言 |
| :---: | :--- | :--- | :--- | :--- |
| **AC-01** | 纯 FT 方案对比防错推 | 仅含 `from_to_trip`（A=1200 m, B=800 m） | 按起止趟次推荐 B，不按 0 的 PR 误推 A | `activeMetricKey=="tvdActualFt"`, `recommendedScenarioIds==["B"]` |
| **AC-02** | 纯 SU 方案对比与物理隔离 | 仅含 `subjective_opinion`（A=420, B=260） | 标明按主观评分比较并推荐 B；物理搬运与通道车次为 0 | `activeMetricKey=="tvdActualSu"`, `recommendedScenarioIds==["B"]`, 物理 `edgeLoads.totalTrips==0`, `realistic_logistics` 物理总距 `0` |
| **AC-03** | PR + FT 混合（未确认 vs 已确认） | 同步含 PR 与 FT；先 `unknown` 后改 `disjoint_confirmed` | 未确认时分开展示、不合并、不推荐、下游计算拦错；确认后按 PR+FT 合并排名 | 未确认：`status=="ambiguous_pr_ft"`, 下游返 `422 AMBIGUOUS_PR_FT_OVERLAP`；确认后 `activeMetricKey=="tvdActualPhysical"` 且等于 `PR+FT` |
| **AC-04** | 无有效数据防强推 | 两方案均无有效流线 | 不出现推荐徽标，给三段式缺数提示 | `status=="no_valid_data"`, `recommendedScenarioIds==[]` |
| **AC-05** | 真实平局并列最优 | A = B = 960.0 m < C = 1100.0 m | A、B 同时标「并列最优」 | `isTie==True`, `recommendedScenarioIds==["A","B"]` |
| **AC-06** | 多评估周期一致与跨周期门控 | `per_shift`/`per_week`/`per_month` 输出对比/HTML/DXF；另测跨周期缺换算 vs 补 `daysPerWeek=5` | 全站及导出零残留「每日 / m/日」；新建/修改缺换算拦错且保留表单；历史错账案例可读但阻断误导总值 | 新建缺换算返 `422 PERIOD_CONVERSION_MISSING`；补 `daysPerWeek=5` 后工艺流精确 `×0.2`；历史缺换算 `hasPeriodConversionError==True` 且 `isEligibleForRanking==False` |
| **AC-07** | 零 Excel / 零手改 JSON 完整空白建案端到端 | 浏览器从新建空白案例起步，全程界面建厂房、通道、3 工位、物料、设备、评价人、PR/FT/SU + `X` 联动规则、克隆草稿拖动并对比 | 工艺工程师仅靠 Web 界面走通从零建模到方案对比与 `X` 报警消除全闭环 | 1440×900 端到端全绿、0 console error、落盘过 `validate_anchors`、零污染基准与 `output/` |
| **AC-08** | 有效物流来源全链路一致性 | 同一含 PR+FT+SU 算例分别在 `pr_only`、`ft_only`、`physical_pr_ft`（确认后）、`unknown` 下跑全部 10 个物理计算出口 | TVD、工时、台数、OPEX、回收期、通道负荷、交叉冲突、真实物流、计划实际对账与 Simio 需求导出完全同源，SU 永不混入 | 10 出口逐项核对同源相等；`edgeLoads` 与 `crossings` 均含 0 条 SU；`unknown` 下下游动作入口全部 `422` 拒绝静默挑源 |
| **AC-09** | 计算配置变更不覆盖历史回执与三方失效 | 依次生成回执、签认治理、导入 Simio，然后修改 `periodsPerYear` 或 `periodWorkHours` 重算 | 新旧两份回执均完整保留且可查各自配置快照；旧治理签认与 Simio 校准立即转过期 | 新旧 `receiptId` 与 `effectiveConfigSha256` 不同；SQLite 行数 +1 且旧回执逐字节未变；治理 `gateStatus=="stale"`、Simio `isStale==True` |
| **AC-10** | 已有案例整案切周期（含 FT 转换与原子回滚） | 含 PR 物料 + FT 趟次案例由 `per_day` 切 `per_week`：预检 → 缩放确认 / 保留原值确认 → 注入写盘故障测试回滚 | 预检准确展示 FT 前后值；确认缩放后 FT 精确等比更新；中途失败时两文件原样回滚 | 未传 `ftConversionMode` 返 `422 PERIOD_SWITCH_CONFIRMATION_REQUIRED`；故障注入后 `case.yaml` 与 `anchors.json` SHA-256 与修改前一致；不完整指标与年度差异 / 显式日历变更并存时 `equivalenceStatus=="undetermined"`（不得误报 `not_equivalent`）；异常数值（超大整数）进入预检**不得**中断流程（v0.2.4）；工时字典含超大整数按缺失值容错、预检报告不得出现 `Infinity` / `NaN`；显式 `periodWorkHours` / `periodsPerYear`、工作日历倍率与 `periodConversion` 换算参数为非有限时一律受控报错 `NON_FINITE_CONFIG_VALUE`，不得静默降级（v0.2.5）；回执中的 `NaN` / `±Infinity` 不得进入预检报告（按缺失处理）、FT 趟次非有限不得伪造为 0；案例登记的周期工时 / 年度周期数按**配置值**先校验再使用；换算倍率下溢为非正数同样受控报错（v0.2.6）；`metricAvailability` / `periodConversionErrors` / `periodConversionsApplied` 等回执透传结构递归过滤非有限值，报告**任何返回字段**都不得带出 `Infinity` / `NaN`（v0.2.7） |
| **AC-11** | 排名资格门禁与跨周期/跨口径可比性检查 | ① 含硬约束违约 / 依赖流线不可达 / **依赖口径**缺换算方案，并含「无关来源断路」「无关口径换算异常（按 `tvdActualFt` 排名、PR 缺换算参数）」但生效排名指标仍完整的对照方案，另含 `flowCategory` 取非法值（如 `"XYZ"`）的异常回执；② 只读基准（`per_day`）对比工作区草稿（`per_week` 或不同 `flowScope`） | 硬约束违约、当前生效排名指标所依赖流线不可达或其依赖口径换算不完整、跨方案周期/口径不可比的方案不参与排名；无关来源的断路与无关口径的换算异常不连坐有效单源排名；归属未知 / 非法的 `flowCategory` 保守阻断；跨周期或跨口径方案明确标「不可比」，不算节约与回收期 | ① 违约 / 依赖流线断路 / 依赖口径缺换算方案 `isEligibleForRanking==False` 且 `ineligibleReasons[]` 非空；无关来源断路与无关口径换算异常的对照方案 `isEligibleForRanking==True`；非法 / 未知归属回执 `isEligibleForRanking==False`；② `comparabilityStatus=="incompatible_period_or_scope"`、`recommendedScenarioIds==[]`、`paybackYears is None`、`annualOpexSaving is None` |
| **AC-12** | 纯主观有效寻优与 Pareto 内部真实透传 | ① 纯 SU 算例跑 CP-SAT/Gurobi/SA/TS；② 构造 FT 与 PR 方向相反的算例，分别以 `tvdActualFt`、`tvdActualSu`、`tvdActualPhysical`、`objectiveScore` 跑 Pareto；③ 传入非有限目标权重（`NaN` / `±Infinity` / `1e999`）与 `solverOptOverride` 内非有限数值叶子 | 纯 SU 求出真实最优而非退化 0 目标；Pareto 不同指标真正驱动内层求解产出对应最优前沿；非有限权重一律被拒，不产生非标准 `Infinity` 快照 | 纯 SU CP-SAT/Gurobi 解与暴力枚举最优一致且 `score > 0`；Pareto 传 `tvdActualFt` 所得 FT 优于传 `tvdActualPr` 所得 FT，证实内层目标真实透传；非有限权重在两个请求模型与共享权重解析、配置摘要入口一律阻断（`422 NON_FINITE_CONFIG_VALUE`）；超大整数权重（`10**10000`）在共享权重解析与两个公开入口同样映射为 `NON_FINITE_CONFIG_VALUE`，不得抛裸 `OverflowError`（v0.2.4）；案例 `periodConversion` 含非有限换算参数（含超大整数）与倍率连乘溢出时，真实评估路径抛受控 `NON_FINITE_CONFIG_VALUE`，不得抛裸 `OverflowError`、不得静默降级为缺参（v0.2.5）；换算倍率下溢为 `0.0`（非正）时同样受控报错 `NON_FINITE_CONFIG_VALUE`（`reason="factor_underflow"`），不得把零倍率当作有效候选（v0.2.6） |
| **AC-13** | 空间约束规则生命周期与冲突闭环 | `X` 级录入（无预填默认净距）→ 建规则触发违约 → `PUT` 调参 → `PUT` 停用（`isActive=false`）消除违约 → 重新启用 → 再次录 `X` 触发 `409` 并选更新既有规则 | 全程由用户依据现场规范填净距；停用后不再报警但台账可查；遇冲突可一步更新既有规则 | 无默认净距；停用后 `violations==[]` 且规则保留在 `anchors.json`；重复创建返 `409 SPATIAL_RULE_CONFLICT` 含 `existingRule`，`onRuleConflict="update_existing"` 原子更新成功 |

---

## 9. 分期实施计划（7A-1 / 7A-2 / 7A-3）

阶段 7A 严格按以下三个子阶段顺序推进，每子阶段结束后均执行独立复审并停在提交前等待批准：

| 子阶段 | 范围 | 核心交付物 | 覆盖的专项算例 |
| :---: | :--- | :--- | :--- |
| **7A-1** | 契约扩展、计算可复现存储、`metric_policy.py` 与全系统 12 处引擎/导出器对齐 | Schema 向后兼容扩展、SQLite 兼容列与不覆盖回执、三方失效链、`metric_policy.py`、12 处计算与导出对齐、7B `resolve_effective_demand` 预留钩子、两轨基准与引擎单测 | `AC-01`–`AC-06`、`AC-08`–`AC-12`（引擎与存储层） |
| **7A-2** | 草稿主数据编辑引擎、`X` 级原子联动、空间规则生命周期、整案切周期与 `#52–#60` 接口 | `engine/parsers/anchor_editor.py`、`web/api/routers/master_data.py`（`#52–#60`，累计 60 业务接口 / 61 含 health）、`#10/#14/#18/#22/#36/#42/#46–#51` 兼容扩展、隔离 `uvicorn` 冒烟 | `AC-01`–`AC-06`、`AC-08`–`AC-13`（完整 REST 接口层） |
| **7A-3** | 前端工作台升级、`periodUnits.ts`、基础数据台账、主观关系与 `X` 引导、零 Excel 空白建案端到端 | `periodUnits.ts`、`stage7a.ts`、`MasterDataDrawer/Forms`、`CaseSettingsDialog`、`ElementDialogs`、`ComparePage`/`OptimizePage`/`FlowsPage`/`CanvasStage` 对齐、1440×900 端到端实测 | **`AC-01`–`AC-13` 全量闭环（含 `AC-07` 零 Excel 空白建案）** |
