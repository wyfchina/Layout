# Layout 平台阶段 0–4C 独立第三方审计报告

**审计结论：🟡 有条件通过**

| 审计项目 | 实测结果 |
|---|---|
| 审计日期 | 2026-12-26 |
| 项目目录 | `C:\AI\Layout` |
| Git HEAD | `506c2c785c5254060e2007f4fcb3156fd48f2ae9` |
| Python | 3.12.0 |
| Windows PowerShell | 5.1.26100.10248 |
| 后端隔离服务 | 127.0.0.1:8028 |
| 前端隔离服务 | 127.0.0.1:5228 |
| 浏览器 | Headless Microsoft Edge + CDP，1440×900 |
| 审计方式 | 源码只读、独立计算、真实 HTTP、浏览器交互 |
| 项目代码修改 | **0** |
| 临时环境 | **已全部清理** |

本次审计重新运行了测试、求解器、导入器、API 服务与浏览器操作，没有直接采用既有验收报告中的通过结论。

**核心计算、求解、Excel 回传、DXF 几何转换和数据隔离均通过主要验收。** 当前主要问题集中在 DXF 预检统计口径、业务视角脱敏以及部分交互信息的完整性。

另外，审计期间项目出现了一个新增的未跟踪文档 `docs/Layout-manual.md`。本轮审计没有创建该文件，也没有删除它。因此，基准数据和 output 零变化可以确认，Git 工作区整体零变化不能确认。详细证据见第六部分。

---

# 一、核心验收指标汇总

| 编号 | 验收项目 | 预期 | 独立实测 | 结论 |
|---|---|---|---|---|
| 01 | Git HEAD | 506c2c7 | 506c2c7 | 🟢 |
| 02 | Python 测试 | 248 passed | **250 passed** | 🟢 |
| 03 | Ruff | 0 error | All checks passed | 🟢 |
| 04 | 前端单元测试 | 125 passed | 125 passed | 🟢 |
| 05 | 前端构建 | Exit 0 | Exit 0 | 🟢 |
| 06 | Schema 数量 | 19 | 19 | 🟢 |
| 07 | 冻结基准 JSON | 9 份不变 | 9/9 一致 | 🟢 |
| 08 | 引擎基准特判 | 0 | 未发现 | 🟢 |
| 09 | 原生弹窗调用 | 0 | 0 | 🟢 |
| 10 | TS/TSX 硬编码颜色 | 0 | 0 | 🟢 |
| 11 | s01 实际 PR | 5,840.0000 | 5,840.0000 | 🟢 |
| 12 | s02 实际 PR | 3,160.0000 | 3,160.0000 | 🟢 |
| 13 | s03 实际 PR | 4,908.3282 | 4,908.3282 | 🟢 |
| 14 | s02 年节约 | 8,090.28 | 8,090.28 | 🟢 |
| 15 | s02 回收期 | 14.83 年 | 14.83 年 | 🟢 |
| 16 | 数字防编造 | 带量纲个位数拦截 | 全部拦截 | 🟢 |
| 17 | 离线治理 | 网络、写入均为 0 | 0 / 0 | 🟢 |
| 18 | HTTP 接口覆盖 | 41 | 41/41 | 🟢 |
| 19 | 冷库并发 | ≥60 请求 | 64/64 成功 | 🟢 |
| 20 | HTTP 500 | 0 | 0 | 🟢 |
| 21 | Gurobi | 12.0.0 | 12.0.0 | 🟢 |
| 22 | Gurobi s01 最优 | 4,218.7259 | 4,218.7259 | 🟢 |
| 23 | Gurobi s02 最优 | 3,160.0000 | 3,160.0000 | 🟢 |
| 24 | 双分支代理分一致 | 逐位一致 | 12/12 候选一致 | 🟢 |
| 25 | 第 1 轮理论下界 | 4,129.507 | 4,129.507 | 🟢 |
| 26 | Hexaly 工作簿 | 6 页签、定义名正确 | 符合 | 🟢 |
| 27 | Excel 回传采纳 | -27.76% | -27.76% | 🟢 |
| 28 | DXF 中文编码 | CRLF/BOM/GB18030 | 全部成功 | 🟢 |
| 29 | DXF 通道连通 | 自动打断并连通 | 22/22 节点连通 | 🟢 |
| 30 | L 型轮廓与裁剪 | 真多边形 | 6 顶点、76 条裁剪网格线 | 🟢 |
| 31 | DXF 精确底图 | 几何一致 | 6 个角点一致 | 🟢 |
| 32 | DXF 预检硬违约计数 | 与权威结果一致 | 3 与 2 不一致 | 🔴 |
| 33 | 流线分栏持久化 | 刷新保持 | 48% → 56.1% | 🟢 |
| 34 | 业务视角脱敏 | 无内部标识泄漏 | 多处残留 | 🔴 |
| 35 | 浏览器运行异常 | 0 | 未观察到异常 | 🟢 |
| 36 | output 零变化 | 14 文件不变 | 14 文件不变 | 🟢 |
| 37 | Git 状态零变化 | 完全一致 | 新增未跟踪文档 | 🟡 |
| 38 | 临时环境清理 | 无残留 | 已完成 | 🟢 |

---

# 二、八大维度独立实测

## 维度一：工程基线、契约与静态质量

### 1.1 Git 基线

审计开始时执行：

```powershell
git rev-parse HEAD
git --no-optional-locks status --short
```

原始结果：

```text
506c2c785c5254060e2007f4fcb3156fd48f2ae9
?? docs/hex/
```

符合指定审计版本。

### 1.2 Python 自动化测试

在指定 Python 3.12 环境运行，禁用字节码写入，并将 pytest 缓存放入隔离目录。

```text
........................................................................ [ 28%]
........................................................................ [ 57%]
........................................................................ [ 86%]
..................................                                       [100%]
250 passed in 52.09s
pytest 0
```

实际通过 **250 项**，比审计指令中的基线多 2 项。

Ruff 原始结果：

```text
All checks passed!
ruff 0
```

### 1.3 前端测试与构建

前端完整复制到临时目录，构建输出、Vite 缓存和依赖运行文件均保留在临时副本中。

| 项目 | 实测 |
|---|---:|
| 测试文件 | 7 |
| 测试通过 | 125 |
| 失败 | 0 |
| 测试耗时 | 932 ms |
| Vite 转换模块 | 2,363 |
| 构建耗时 | 1.21 s |
| 构建退出码 | 0 |
| JS 主包 | 628.92 kB |
| gzip | 184.43 kB |

构建存在大于 500 kB 的分包体积提示，列为 P2 优化建议。

### 1.4 静态扫描

| 扫描内容 | 实测 |
|---|---:|
| `profiles/schemas` | 19 |
| 引擎 Python 文件 | 33 |
| 前端 TS/TSX 文件 | 51 |
| 原生弹窗实际调用 | 0 |
| 硬编码十六进制颜色 | 0 |
| 基准案例专用计算分支 | 未发现 |

原始正则扫描在以下位置产生了文本命中：

- [DxfImportDialog.tsx:9](C:/AI/Layout/web/ui/src/components/DxfImportDialog.tsx#L9) 中的注释说明禁止使用原生弹窗。
- [case_builder.py:36](C:/AI/Layout/engine/parsers/case_builder.py#L36) 中定义新建案例的默认基线情景 ID。
- 同文件第 6、578 行为文档示例。

人工复核后，均不构成原生弹窗调用或针对冻结案例的求值特判。

**本维度结论：🟢 通过。**

---

## 维度二：阶段 0–1 核心计算与黄金值

独立运行 CLI compare，指定 `--no-store` 并将报告输出到临时目录。

### 2.1 CLI 原始输出

```text
多方案对比报告（bm_mfg_wh_01）：
  - s01_baseline：TVD_actual(PR) 5,840.0000 m/日，
    通道效率 61.20%，年化成本 103,204.86 元/年，
    CompareRank —%，违约 1 硬 / 1 预警，不可达 0

  - s02_improved：TVD_actual(PR) 3,160.0000 m/日，
    通道效率 56.21%，年化成本 95,114.58 元/年，
    CompareRank 100.00%，违约 0 硬 / 0 预警，不可达 0，
    回收期 14.83 年

  - s03_fault_injection：TVD_actual(PR) 4,908.3282 m/日，
    通道效率 59.79%，年化成本 91,421.37 元/年，
    CompareRank —%，违约 2 硬 / 1 预警，不可达 1
```

退出码为 0。

### 2.2 独立逐流线累加复算

直接读取本轮生成的 comparison.json 中各条流线的距离、强度、类别和可达状态，在独立脚本中重新计算：

\[
TVD_{PR}=\sum_{\substack{i\in PR\\reachable_i=true}}Intensity_i\times Distance_i
\]

| 情景 | 独立复算直线总距 | 独立复算实际总距 | 与平台差异 |
|---|---:|---:|---:|
| s01 | 3,574.183052 | 5,840.000000 | 0 |
| s02 | 1,776.124969 | 3,160.000000 | 0 |
| s03 | 2,934.801514 | 4,908.328157 | 0 |

实际脚本输出：

```text
s01_baseline [3574.183052202046, 5840.0]
s02_improved [1776.124969497314, 3160.0]
s03_fault_injection [2934.8015144635124, 4908.328157299975]
```

### 2.3 经济性复算

s02 相对于 s01：

| 指标 | 复算结果 |
|---|---:|
| PR 总距减少 | 2,680 m/日 |
| PR 总距降幅 | 45.89041096% |
| 年化节约 | 8,090.27777778 元 |
| 年化成本降幅 | 7.83904720% |
| 投资回收期 | 14.83261803 年 |
| 通道效率变化 | -4.99527822 个百分点 |

回收期可以独立复算为：

\[
120000\div8090.27777778=14.83261803
\]

一致。

### 2.4 s03 断路验证

`flow-pr-07` 实际回执：

```json
{
  "flowId": "flow-pr-07",
  "intensity": 20.0,
  "euclidDistanceM": 32.0,
  "actualDistanceM": null,
  "tripTimeSec": null,
  "reachable": false,
  "reasonCode": "NO_AISLE_ACCESS",
  "nodePath": [],
  "edgePath": []
}
```

经济性相关字段：

```text
isEligibleForRanking = False
compareRankPrPct = None
paybackYears = None
annualOpexSaving = None
annualOpexDeltaPct = None
```

确认断路流线未被强行赋予 32 米直线距离，未计入实际 PR 总距，也没有产生虚假的节约收益。

需要注意，s03 仍有部分可达流线对应的年化运行成本数值，不能将该数值解释为完整可实施方案的经济性。

**本维度结论：🟢 通过。**

---

## 维度三：阶段 2–3 治理、回执与工作区隔离

### 3.1 numeric_guard v0.4

独立调用 `numeric_guard.guard()`，白名单仅提供与测试数字无关的数值 1234。

| 测试文本 | 预期 | 实测 |
|---|---|---|
| 2 台 | 拦截 | 拦截 |
| 3 m | 拦截 | 拦截 |
| 4 处 | 拦截 | 拦截 |
| 7 米 | 拦截 | 拦截 |
| 3m | 拦截 | 拦截 |
| 8台 | 拦截 | 拦截 |
| 1. 事项 2. 建议 | 放行 | 放行 |
| 第3项 | 放行 | 放行 |
| 编号 5 | 放行 | 放行 |

原始结果：

```text
2 台 False
3 m False
4 处 False
1. 事项 2. 建议 True
第3项 True
编号 5 True
7 米 False
3m False
8台 False
```

### 3.2 离线治理零外部副作用

在独立 Python 进程内安装运行时审计钩子，监测 socket 调用以及文件打开写入、创建、删除和重命名等事件。

实际结果：

```text
frozen
deterministic_only
used: False
fallbackReason: None
events = []
```

核实结果：

| 检查项 | 实测 |
|---|---:|
| 网络事件 | 0 |
| 文件写入事件 | 0 |
| 冻结快照修改 | 被拒绝 |
| s02 必答项 | 5 |
| s02 合规异常 | 0 |
| s03 合规异常 | 4 |
| 同输入重复审查 | 结果一致 |

另外，在内存副本中移除逆向流线后，审查结果出现：

```text
adv-premise-missing-reverse-flow
```

说明该规则对输入变化确实有响应。

### 3.3 治理签认生命周期

通过真实 HTTP 服务完成：

```text
POST review                  201
gateStatus                   pending

POST acknowledge             200
POST acknowledge             200
POST acknowledge             200
POST acknowledge             200
POST acknowledge             200

gateStatus                   cleared

PUT layout_2d                200
GET review                   200
gateStatus                   stale

POST acknowledge             409 REVIEW_STALE
```

**已确认旧审查在布局修改后变为 stale，不能继续签认。**

### 3.4 只读基准与契约保护

| 操作 | 实测 | 结果 |
|---|---|---|
| 修改基准 layout_2d | 403 | 正确 |
| 修改基准 solver_opt | 403 | 正确 |
| 删除基准工位 | 403 | 正确 |
| 基准上传底图 | 403 | 正确 |
| 删除基准案例 | 403 | 正确 |
| 克隆工作区草稿 | 201 | 正确 |
| 重复克隆同名草稿 | 409 | 零写盘 |
| 添加未定义字段 | 422 | 零写盘 |
| 工位引用不存在 | 422 | 零写盘 |
| 旋转角 361° | 422 | 零写盘 |
| 删除锁定工位 | 409 | 正确 |

实际错误码：

```text
FORBIDDEN_READONLY_BENCHMARK
SCENARIO_ALREADY_EXISTS
CONTRACT_VIOLATION
ELEMENT_LOCKED
```

工作区零写盘通过递归比较文件路径、修改时间和 SHA-256 核实。

### 3.5 异步任务与采纳

```text
POST optimize       202
POST cancel         200
status              cancelled

POST optimize       202
status              completed

POST adopt          201
POST adopt          409 SCENARIO_ALREADY_EXISTS
unchanged           True
```

采纳结果：

```text
authorityStatus = candidate_not_approved
temporalGroup   = projected_suggestion
dataOrigin      = simulation
```

**本维度结论：🟢 核心治理功能通过，业务视角脱敏问题单独列入问题清单。**

---

## 维度四：阶段 4A 案例创建、Excel 与 CDM_UNS 导入

### 4.1 接口 #28–#34

| 接口 | 实际操作 | HTTP | 结论 |
|---|---|---:|---|
| #28 | 创建 qa-unit | 201 | 通过 |
| #28 | 重复创建 qa-unit | 409 | 通过 |
| #29 | 下载 Excel 模板 | 200 | 通过 |
| #30 | 错误 Excel 预检 | 200，valid=false | 通过 |
| #30 | 正确 Excel 预检 | 200，valid=true | 通过 |
| #30 | 正确 Excel 落盘 | 201 | 通过 |
| #31 | CDM_UNS 预检 | 200 | 通过 |
| #31 | CDM_UNS 落盘 | 201 | 通过 |
| #32 | 上传 PNG | 201 | 通过 |
| #33 | 获取 PNG | 200 | 字节一致 |
| #34 | 删除自建案例 | 200 | 通过 |

### 4.2 Excel 中文模板

实际通过 openpyxl 解包结果：

```text
1_项目信息         visible
2_工位与区域       visible
3_物料与产量       visible
4_搬运设备         visible
5_物料流线         visible
6_空间约束规则     visible
_模板元数据        hidden
```

确认是 **6 个业务页签 + 1 个隐藏元数据页签**。

### 4.3 错误工作簿预检

人为将物料流线页签 D3、D4 修改为两个不存在的工位名称。

返回结果：

```text
valid = False
dryRun = True
workspace unchanged = True
```

逐行定位：

```text
5_物料流线，第3行，起点工位
找不到名为「错站」的工位，请先在 2_工位与区域 登记。

5_物料流线，第4行，起点工位
找不到名为「错站二」的工位，请先在 2_工位与区域 登记。
```

合法表落盘后获得真实回执：

```text
receiptId = rcpt-20261226-8e27eef589d1
scenarioId = s01_baseline
tvdActualPr = 471.7888381017435
```

### 4.4 CDM_UNS 计数修复复核

构造包含两个具有坐标和尺寸的设备对象的快照。

后端返回：

```text
coverageReport.mappedCounts.manufacturingRoles = 2
errorCount = 0
warningCount = 0
```

浏览器实际显示：

```text
预检汇总

工位        2
物料        0
设备        0
流线        0
规则        0
错误/预警   0/0

映射覆盖率
映射 · 工位与区域    2
```

本次样本中的两个机台被映射为工位与区域。

确认预检汇总已正确读取覆盖率计数，原来全部显示为 0 的问题在该样本下没有复现。

### 4.5 底图资产

生成 64×48 像素 PNG 后上传。

```text
filename = floorplan_d7d40506.png
widthPx  = 64
heightPx = 48
size     = 157 bytes
readback == original  True
```

正常文件名校验：

```text
invalid.txt               400
floorplan_deadbeef.png    404
```

同时只读核查了 [import_cases.py:386–399](C:/AI/Layout/web/api/routers/import_cases.py#L386) 的文件名白名单及解析后目录边界检查。

本轮仅验证正常资产访问、非法文件名和合法缺失文件的处理，没有进行攻击性路径穿越探测，因此不对完整路径穿越防护作实测通过声明。

**本维度结论：🟢 核心导入流程通过，存在一项业务文本展示问题。**

---

## 维度五：阶段 4B-1 Gurobi 精确求解

### 5.1 求解器能力探测

真实调用 #35：

```json
{
  "cpSat": {
    "available": true
  },
  "gurobi": {
    "available": true,
    "version": "12.0.0",
    "reason": null
  },
  "localSearch": {
    "available": true
  },
  "hexalyExcelExport": {
    "available": true
  },
  "dxfImport": {
    "available": true,
    "version": "1.4.5",
    "reason": null
  }
}
```

Gurobi 能力探测与实际求解均成功。

### 5.2 独立枚举与求解器交叉验证

在独立脚本中对三个可移动工位的全部选项组合进行枚举，过滤硬约束不合法组合，并计算代理目标。

每组得到 **32 个合法指派**。

最优选项均为：

| 工位 | 工位内选项编号 |
|---|---:|
| role-cnc-02 | 3 |
| role-wash-01 | 1 |
| role-asm-01 | 5 |

求解结果：

| 情景 | 分支 | 线程 | 独立枚举最优分 | 求解后复核分 | PR 实际总距 |
|---|---|---:|---:|---:|---:|
| s01 | MIQP | 1 | 5246.589585292752 | 5246.589585292752 | 4218.725866 |
| s01 | MILP | 1 | 5260.589585292752 | 5260.589585292752 | 4218.725866 |
| s02 | MIQP | 1 | 4117.506944444444 | 4117.506944444444 | 3160.000000 |
| s02 | MILP | 1 | 4135.506944444444 | 4135.506944444444 | 3160.000000 |

四次运行后端均为 `gurobi`。

其中：

- crossings=0 进入 `native_miqp`。
- crossings>0 进入 `linearized_milp`。
- 每个分支均验证了前三个候选。
- 共 12 个候选的代理分和权威复核分逐位一致。

这里的穷举使用平台提供的候选选项与约束模型，由独立枚举过程核对求解结果，不等同于另行开发了一套独立几何引擎。

### 5.3 第 1 轮理论下界

s02 线性化 MILP 实际结果：

```text
round       = 1
status      = OPTIMAL
objective   = 4129.507
bestBound   = 4129.507
mipGap      = 0.0
nodeCount   = 1
wallTimeSec = 0.011
```

平台候选 1：

```text
proxy_score = 4135.506944444444
objective   = 4135.506944444444
```

验证：

\[
4129.507 \le 4135.506944444444
\]

成立。

需要区分求解器内部目标和平台复核加权目标。两者本次相差约 6.0，浏览器已经给出目标口径说明。最优指派同时通过了本轮穷举结果的交叉核验。

### 5.4 浏览器求解质量卡片

真实操作 s02，选择精确整数规划和 Gurobi。

实际显示：

```text
理论下界
4,129.51

最优性间隙
0.00%（已证最优）

求解后端
Gurobi 商业求解器

求解轮次
3

候选 1
移动工位 0 个 · 加权目标 4,135.51
```

错误的第 3 轮下界 `5,196.48` 未出现在结果页面。

**本维度结论：🟢 通过。**

---

## 维度六：阶段 4B-2 Hexaly Excel 导出与回传

### 6.1 工作簿真实性

使用 zipfile 和 XML 解析，直接检查导出的 `xl/workbook.xml`。

六个页签实测：

```text
1_高管看板与决策
2_流线算账明细
3_可行选项清单
4_预计算距离矩阵
5_可达与冲突底表
6_回传导入表
```

### 6.2 隐藏定义名

| 定义名 | XML 实际值 | hidden | 结果 |
|---|---|---:|---|
| solver_eng | 15 | 1 | 通过 |
| solver_ver | 17 | 1 | 通过 |
| solver_typ | 2 | 1 | 通过 |
| solver_lin | 2 | 1 | 通过 |
| solver_ntr | 2 | 1 | 通过 |
| solver_neg | 1 | 1 | 通过 |
| hexaly_sur_limit | 0 | 1 | 通过 |
| solver_opt | `'1_高管看板与决策'!$C$20` | 1 | 通过 |
| solver_adj | `'1_高管看板与决策'!$D$27:$D$29` | 1 | 通过 |
| solver_num | 14 | 1 | 通过 |

全部 XML 文件扫描：

```text
XLOOKUP / LET formula found = False
```

### 6.3 真实回传

使用 openpyxl 写入经独立枚举验证的决策格，未依赖 Excel 公式缓存。

预检：

```text
HTTP 200
dryRun = True
readPath = decision_cells
tvdActualPr = 4218.725865914974
workspace unchanged = True
```

采纳：

```text
HTTP 201
authorityStatus = candidate_not_approved
temporalGroup = projected_suggestion
importSource = hexaly_excel
```

### 6.4 异常工作簿

| 构造条件 | HTTP | 实际结果 |
|---|---:|---|
| 修改 anchorSha256 | 200 | SOURCE_HASH_MISMATCH |
| 选项序号 99 | 422 | OPTION_INDEX_INVALID |
| 两个工位占用同一槽位 | 422 | DUPLICATE_SLOT |
| 决策格为 1.5 | 422 | OPTION_INDEX_INVALID |
| 决策格为 abc | 422 | ROLE_MISSING |
| 决策格为空 | 422 | ROLE_MISSING |
| 删除第六页签 | 422 | WORKBOOK_STRUCTURE |

所有异常预检均未改变工作区文件。

其中，将非数字文本 `abc` 解释成工位缺失，错误提示不够准确，列为 P2。

### 6.5 浏览器完整闭环

已实际完成：

1. 选择 s01。
2. 勾选借用 s02 的求解配置。
3. 点击导出 Hexaly 求解工作簿。
4. 捕获真实浏览器文件下载。
5. 对该下载文件写入最优决策。
6. 重新上传。
7. 预检复核。
8. 采纳为草稿。
9. 打开主画布核查。

实际下载名：

```text
bm_mfg_wh_01-s01_baseline-hexaly.xlsx
```

浏览器预检：

```text
主力工艺总距（实际）    4,218.73 m    -27.76%
通道效率（主力工艺）    42.10%        -19.10 个点
年化运行成本            98,995 元     省 4,210 元
硬约束违约 / 不可达     0 / 0
混行 / 逆流冲突          7
移动工位                3 个
读值来源                决策格（自动兜底）
```

采纳后画布：

```text
草稿 · 已保存

实际搬运总距离（工艺路线）
4,218.7 m/日

较基线 -27.76%
```

原先候选草稿误标为对比基线的问题，本次 Excel 采纳链路已经验证通过。

**验证边界：** 本轮完成了工作簿格式、隐藏定义、真实导出、决策格修改和回传闭环，没有实际运行 Microsoft Excel 内的商业 Analytic Solver/Hexaly 加载项。因此尚不能据此签发商业加载项端到端兼容性认证。

**本维度结论：🟢 平台侧导出、回传和采纳通过。**

---

## 维度七：阶段 4C DXF 几何、拓扑和资产

这是本轮重点验证内容。

### 7.1 独立构造真实 DXF

在临时目录使用 ezdxf 1.4.5 生成 R2010 DXF。

厂房轮廓：

```text
(0,0)
(44,0)
(44,24)
(30,24)
(30,30)
(0,30)
```

面积独立计算：

\[
44\times30-14\times6=1236\ m^2
\]

工厂实体组成：

| 图层 | 实体 | 数量 |
|---|---|---:|
| 厂房 | LWPOLYLINE | 1 |
| 圆柱 | CIRCLE | 1 |
| 隔墙 | LINE | 1 |
| 通道 | LINE | 3 |
| 通道 | ARC | 1 |
| 通道 | 含 bulge 的 LWPOLYLINE | 1 |
| 机台 | INSERT | 1 |
| 标识 | TEXT | 1 |
| 杂项 | LINE | 1 |
| **合计** | | **11** |

特意让隔墙穿过原有收货月台，同时构造未经切断的十字和 T 字路口。

### 7.2 文件编码

| 文件形式 | HTTP | 模型空间实体 | 中文图层 | 工作区 |
|---|---:|---:|---:|---|
| UTF-8 + Windows CRLF | 200 | 11 | 7 | 未改变 |
| UTF-8 BOM + CRLF | 200 | 11 | 7 | 未改变 |
| GB18030 + CRLF | 200 | 11 | 7 | 未改变 |

浏览器第一步实际读取：

```text
厂房    1    LWPOLYLINE ×1
圆柱    1    CIRCLE ×1
机台    1    INSERT ×1
杂项    1    LINE ×1
标识    1    TEXT ×1
通道    5    ARC ×1、LINE ×3、LWPOLYLINE ×1
隔墙    1    LINE ×1
```

确认无需手动将 Windows CRLF 转换为 LF。

### 7.3 刚体对齐和比例校验

给定第二标尺点距离 10 米。

| 输入 | 实测 |
|---|---|
| 期望距离 10 m | 通过 |
| 期望距离 10.09 m | 通过 |
| 期望距离 10.11 m | SCALE_CHECK_MISMATCH |
| 期望距离 0 m | SCALE_CHECK_INVALID |

另行进行 90° 旋转、世界坐标 X 平移 30 米。

所得轮廓：

```text
(30,0)
(30,44)
(6,44)
(6,30)
(0,30)
(0,0)
```

与刚体变换公式一致，未发现因标尺偏差而强制拉伸图纸。

### 7.4 几何预检

实际响应：

```text
valid                   True
obstacleCount           2
circleApproximatedCount 1
wallOffsetCount         1
arcApproximatedCount    2
nodeCount               22
edgeCount               21
splitIntersectionCount  2
bboxM                   [0, 0, 44, 30]
floorplan               2400 × 1666
pixelsPerMeter          52.44755244755245
```

预检工作区文件指纹完全一致。

### 7.5 通道拓扑独立核验

读取已采纳草稿中的 aisleGraph，使用独立邻接表遍历所有节点。

```text
reachable nodes = 22
total nodes     = 22
total edges     = 21

intersection nodes:
l-0c0409-3    degree 4
l-0c0409-5    degree 3
```

确认：

- 十字路口产生四度节点。
- T 字路口产生三度节点。
- 22 个节点全部处于同一连通分量。
- 路口打断数量为 2。

本次测试中仍有两条业务流线断路，这是既有工位接入与新通道布局之间的问题。通道图本身已经连通，两者应当区分。

### 7.6 圆柱和墙厚

圆柱中心为 `(8,18)`，半径 0.6 米。

实际读取多边形顶点数量为 12，独立复算所有顶点距圆心：

```text
[0.6, 0.6, 0.6, 0.6, 0.6, 0.6,
 0.6, 0.6, 0.6, 0.6, 0.6, 0.6]
```

单线墙厚度配置 0.2 米。

实际落盘墙体：

```text
(4.1,3.0)
(4.1,8.0)
(3.9,8.0)
(3.9,3.0)
```

墙体宽度复算：

\[
4.1-3.9=0.2m
\]

正确形成闭合障碍。

块参照与邻近文字：

```text
blockName = B0
worldX = 9.0
worldY = 9.0
label = 压机
```

### 7.7 警告与真实碰撞

预检返回：

```text
CIRCLE_APPROXIMATED
WALL_OFFSET_APPLIED
ARC_APPROXIMATED
STATION_OVERLAPS_NEW_OBSTACLE
```

采纳后重新评估：

```text
violationType = OBSTACLE_COLLISION
affectedRole  = role-dock-in
severity      = hard_gate
measuredValueM = 0.799999999999998
```

实际业务解释：

> “收货月台”与障碍“隔墙 墙体 1”发生碰撞，重叠面积 0.80 平方米。

说明已有工位穿墙没有被静默忽略。

### 7.8 DXF 落盘、重名与资产

| 操作 | 实测 |
|---|---|
| 同名 s01_baseline 落盘 | 409 SCENARIO_ALREADY_EXISTS |
| 同名请求后工作区 | 零变化 |
| 正常采纳 | 201 |
| authorityStatus | candidate_not_approved |
| importSource | dxf |
| 原文件读回 | 200，逐字节一致 |
| 映射 JSON 读回 | 200，逐字节一致 |
| PNG 读回 | 200，逐字节一致 |
| 历史映射列表 | 200，包含完整 mapping |
| 非法文件名 | 400 INVALID_PATH_PARAM |
| 合法缺失文件 | 404 ASSET_NOT_FOUND |
| DWG | 400 INVALID_FILE |

原始 DXF SHA-256：

```text
fab2976d418bd525d34a5a90d7576be8d585fe07d9438525515751d4f0ba60d3
```

资产命名：

```text
dxf_fab2976d.dxf
dxf_mapping_e9109d36.json
dxf_floorplan_76e2d656.png
```

这里有一个值得明确记录的实现细节。

映射文件使用排除 `createdAt` 后的稳定内容哈希命名。实际 JSON 全文件哈希前八位为 `3e90fc5a`，剔除时间戳并按原有序列化方式重算后为 `e9109d36`，与文件名一致。

浏览器采纳形成的另一份七图层映射，同样独立重算得到 `9ced23ef`。

实现与 [dxf_importer.py:2344–2345](C:/AI/Layout/engine/parsers/dxf_importer.py#L2344) 一致。

### 7.9 L 型厂房实际 SVG

浏览器真实 DOM：

```html
<clipPath id="floor-clip">
  <path d="M89.80,727.00
           L974.20,727.00
           L974.20,244.60
           L692.80,244.60
           L692.80,124.00
           L89.80,124.00 Z">
  </path>
</clipPath>
```

画布实际显示：

```text
厂房边界 外包 44m × 30m
非矩形轮廓（6 顶点，实际面积 1,236.0 m²）
```

裁剪网格线 DOM 数量：

```text
#layer-floor [clip-path] line = 76
```

确认实际使用多边形路径及裁剪区域。

### 7.10 精确底图贴合复算

底图实际渲染：

```text
width  = 2400
height = 1666
opacity = 0.35
```

浏览器矩阵主要参数：

```text
scale = 0.3832400000013
tx = 72.112
ty = 106.312
```

根据底图标定点，将六个世界坐标转换为 PNG 像素坐标，再经过 DOM 矩阵计算画布坐标。

| 世界坐标 | PNG 像素坐标 | 独立复算画布坐标 | 实际 SVG |
|---|---|---|---|
| (0,0) | (46.15,1619.58) | (89.80,727.00) | 一致 |
| (44,0) | (2353.85,1619.58) | (974.20,727.00) | 一致 |
| (44,24) | (2353.85,360.84) | (974.20,244.60) | 一致 |
| (30,24) | (1619.58,360.84) | (692.80,244.60) | 一致 |
| (30,30) | (1619.58,46.15) | (692.80,124.00) | 一致 |
| (0,30) | (46.15,46.15) | (89.80,124.00) | 一致 |

另外直接读取 PNG，在六个角点附近均检测到实际像素变化。

本次底图与矢量轮廓在六个关键点上均吻合至显示精度。

**本维度结论：🟢 几何、拓扑、资产和画布通过。🟡 DXF 预检信息存在重要显示错误。**

---

## 维度八：接口完整性、并发和浏览器工作台

### 8.1 OpenAPI 全量覆盖

通过 OpenAPI 提取路径及 HTTP 方法，再匹配本轮服务访问日志中的成功响应。

```text
routes 41 39
2xx routes 41 []
```

含义：

| 指标 | 实测 |
|---|---:|
| 不同路径模板 | 39 |
| 业务接口 | 40 |
| health | 1 |
| HTTP 方法与路径组合 | 41 |
| 出现成功响应 | 41 |
| 未覆盖 | 0 |

不仅统计了接口定义数量，还确认每个接口至少实际成功调用一次。

### 8.2 HTTP 访问统计

本轮最后一次日志统计快照：

```text
Counter({
  '200': 360,
  '201': 13,
  '422': 9,
  '400': 8,
  '409': 6,
  '403': 5,
  '202': 4,
  '404': 3
})
```

共 408 条已统计响应。

其中 4xx 来源于主动构造的业务异常、只读保护、冲突、错误文件和缺失资产测试。

```text
HTTP 500                      0
sqlite3.ProgrammingError      0
database is locked            0
Traceback                     0
```

清理前再次扫描后端日志，仍为 0。

### 8.3 SQLite 冷启动并发

确认 SQLite 文件在压测前尚不存在。

使用 8 个线程并发发送 64 个混合请求。

| 类型 | 请求数 | 200 | 失败 |
|---|---:|---:|---:|
| 读取回执 | 16 | 16 | 0 |
| 查询治理审查 | 16 | 16 | 0 |
| 实时评估 | 16 | 16 | 0 |
| 敏感性推演 | 16 | 16 | 0 |
| **合计** | **64** | **64** | **0** |

原始输出：

```text
cold False

Counter({
  (0, 200): 16,
  (1, 200): 16,
  (2, 200): 16,
  (3, 200): 16
})

3.9969009999913396
```

另行执行第二轮 48 请求：

```text
Counter({
  (0, 200): 12,
  (1, 200): 12,
  (2, 200): 12,
  (3, 200): 12
})

3.2258080000028713
```

两轮合计 **112/112 成功**。

该结果证明当前并发样本稳定，不代表持续高负载或生产规模容量已经验证。

### 8.4 浏览器链路一：流线与热力分析

真实点击表格行，读取聚光灯图层和流线透明度。

| 操作 | 实际聚光灯内容 | 联动 |
|---|---|---|
| 排名第 1 工位 | CNC 精加工区，104，出 69 / 入 35 | 正常 |
| 排名第 2 工位 | 总装线边区，95，出 35 / 入 60 | 正常 |
| 通道段 | 车次 115 | 正常 |
| 流线 | 起、终角标 | 正常 |

相关流线与无关流线出现不同透明度：

```text
1
var(--focus-flow-dim-opacity)
```

未因点击表格行离开当前分析页面。

缩放探针读取聚光灯线段 `x1`：

```text
初始      85.28125
放大      50.8984375
缩小      85.28125
再次放大  50.8984375
适应      85.28125
```

分隔条最终成功执行真实鼠标拖动：

```text
初始位置  x = 723.1875
拖动之后  x = 823.625
刷新之后  x = 823.625

localStorage
layout.flows.leftPct

初始 48
拖动 56.1
刷新 56.1
```

点击“去主画布编辑”后主画布聚光灯仍显示：

```text
车次 115
```

确认所选通道保留。

流线本身当前显示起终角标，未在聚光灯浮层中发现独立强度数值牌，列为 P2 完整性建议。

### 8.5 浏览器链路二：寻优与 Excel 回传

实测完成：

- s02 精确整数规划。
- Gurobi 真实求解。
- 下界 4,129.51。
- 最优性间隙 0.00%。
- 候选 1 加权目标 4,135.51。
- s01 借用配置。
- 浏览器下载真实工作簿并重新上传。
- 采纳后画布显示较基线 -27.76%。

**链路通过。**

### 8.6 浏览器链路三：DXF 四步向导

实际操作：

| 步骤 | 结果 |
|---|---|
| 第一步，读取 CRLF DXF | 11 个实体、7 个图层 |
| 第二步，加载映射 | 成功恢复米制与图层配置 |
| 开启精确底图 | 勾选状态为 true |
| 第三步，预检 | 通过，返回几何摘要和警告 |
| 第四步，采纳 | 成功生成草稿 |
| 主画布 | L 型厂房、精确底图和裁剪网格 |
| 基线 KPI | 较基线 -42.28% |
| 重开历史映射 | 能恢复 7 图层配置 |

实际历史映射下拉：

```text
dxf_mapping_9ced23ef.json（7 图层）
dxf_mapping_e9109d36.json（6 图层）
```

再次恢复后：

```text
unit = m
renderFloorplanPng = true
来自已保存映射配置
```

该链路存在预检计数错误和自动技术文件名直接展示两项问题。

### 8.7 浏览器链路四：业务视角脱敏

对实际可见文字进行扫描，并人工判断英文内容属于业务术语、产品名还是内部技术标识。

| 页面 | 实际情况 | 结论 |
|---|---|---|
| 主画布 | CNC 等正常业务名称 | 🟢 |
| 流线与热力 | 未观察到内部 ID | 🟢 |
| 基础台账 | JSON、CNC 等 | 🟢 |
| 多方案对比 | HTML、OPEX 等 | 🟢 |
| 自动排布普通结果 | 未发现先前的内部警告泄漏 | 🟢 |
| 精确求解结果 | Gurobi、CP-SAT 等正常产品名 | 🟢 |
| 高峰拥堵 | 输出 e-door 等内部编号 | 🔴 |
| 主干道封路 | 输出未命名通道内部编号 | 🔴 |
| 治理审查结果 | forklift、manual_cart 和内部边编号 | 🔴 |
| Excel 回传弹窗 | 本次正常预检未发现内部枚举 | 🟢 |
| DXF 预检 | 未直出实体 handle 和错误码 | 🟢 |
| DXF 映射下拉 | 自动生成的 JSON 文件名 | 🟡 |
| CDM_UNS 预检 | equipment.hierarchyScope 等内部字段 | 🟡 |

切换到工程视角后，可以读取以下信息：

```text
role-cnc-02
role-asm-01
flow-pr-07
e-door
rev-20261226-4cd525
rcpt-20261226-32e2687bc3e8
candidate_not_approved
conceptualRelocationCapex
views/des_sim.json
```

DXF 工程详情也已通过鼠标点击展开：

```text
STATION_OVERLAPS_NEW_OBSTACLE
column=placements
role-dock-in
```

工程视角技术原文保留功能正常。

### 8.8 浏览器稳定性

全程注册：

- `console.error` 监听。
- `pageerror` 监听。
- HTTP 4xx/5xx 响应监听。
- CDP Runtime 会话。

最终完成的核心交互链路中：

```text
console.error              0
pageerror                  0
unexpected HTTP 4xx/5xx    0
```

自动化过程中曾出现定位等待超时，重新获取实际界面状态后完成了对应验证。没有将这些自动化脚本定位问题计为应用运行异常。

**本维度结论：🟡 有条件通过。接口及并发稳定，业务视角脱敏仍未完全达标。**

---

# 三、专项边界挑刺测试

本次除指令要求的主要路径外，还独立构造了多种非法配置和业务边界。

## 3.1 DXF 边界

以下标记为 200 / false 的返回是预检业务校验失败，工作区文件指纹均保持不变。

| # | 测试条件 | 实际返回 | 结论 |
|---|---|---|---|
| 1 | 自交厂房多边形 | SELF_INTERSECTING_POLYGON | 🟢 |
| 2 | 三点共线退化轮廓 | DEGENERATE_POLYGON | 🟢 |
| 3 | 单线墙未填厚度 | UNCLOSED_OBSTACLE | 🟢 |
| 4 | 墙厚 -0.2 | WALL_THICKNESS_INVALID | 🟢 |
| 5 | 圆弧严格拒绝 | ARC_NOT_SUPPORTED | 🟢 |
| 6 | 五层嵌套块 | BLOCK_NESTING_TOO_DEEP | 🟢 |
| 7 | 标尺偏差约 1.1% | SCALE_CHECK_MISMATCH | 🟢 |
| 8 | 标尺偏差约 0.9% | valid=true | 🟢 |
| 9 | 空文件 | 400 INVALID_FILE | 🟢 |
| 10 | 损坏文本 | 400 INVALID_FILE | 🟢 |
| 11 | DWG 文件 | 400 INVALID_FILE，含中文指引 | 🟢 |
| 12 | 通道宽度 0 | AISLE_WIDTH_REQUIRED | 🟢 |
| 13 | 单位 km | UNIT_INVALID | 🟢 |
| 14 | 原点坐标 abc | ORIGIN_COORDINATE_INVALID | 🟢 |
| 15 | 旋转角为文本 | ROTATION_INVALID | 🟢 |
| 16 | 标尺期望距离 0 | SCALE_CHECK_INVALID | 🟢 |
| 17 | 非法合并策略 | MERGE_POLICY_INVALID | 🟢 |
| 18 | 渲染开关传字符串 yes | RENDER_FLAG_INVALID | 🟢 |
| 19 | 图层映射为空 | LAYERS_REQUIRED | 🟢 |
| 20 | 搬运模式 bus | AISLE_MODE_INVALID | 🟢 |
| 21 | 通道限高 -1 | HEIGHT_LIMIT_INVALID | 🟢 |
| 22 | 非法图层角色 road | ROLE_INVALID | 🟢 |
| 23 | 单行开关传整数 1 | AISLE_ONEWAY_REQUIRED | 🟢 |
| 24 | 通道成本系数 0 | AISLE_COST_REQUIRED | 🟢 |
| 25 | 重复图层映射 | LAYER_DUPLICATED | 🟢 |
| 26 | 90° 刚体旋转 | 顶点坐标正确 | 🟢 |
| 27 | 与基准情景重名 | 409，零写盘 | 🟢 |
| 28 | 新墙穿过既有工位 | 预检告警，采纳后硬违约 | 🟢 |

## 3.2 Excel、治理与普通业务边界

| # | 测试条件 | 实际结果 |
|---|---|---|
| 29 | Excel 决策为小数 | 422 |
| 30 | Excel 决策为文本 | 422，错误分类待改善 |
| 31 | Excel 空决策格 | 422 |
| 32 | Excel 决策超出范围 | 422 |
| 33 | Excel 重复占槽 | 422 |
| 34 | 删除回传页签 | 422 |
| 35 | 篡改来源哈希 | SOURCE_HASH_MISMATCH |
| 36 | Excel 两行工位引用错误 | 两行分别定位 |
| 37 | 过期治理签认 | 409 REVIEW_STALE |
| 38 | 布局添加额外字段 | 422，零写盘 |
| 39 | 布局非法工位引用 | 422，零写盘 |
| 40 | 旋转角 361° | 422，零写盘 |
| 41 | 删除锁定工位 | 409 ELEMENT_LOCKED |
| 42 | 负数产量倍率 | 400 INVALID_PARAMETER |
| 43 | 空封路列表 | 400 INVALID_PARAMETER |
| 44 | 未知通道 ID | 返回 missingEdgeIds |
| 45 | 重复采纳候选 | 409，零写盘 |
| 46 | 取消求解任务 | cancelled |
| 47 | 删除被流线引用的工位 | 保留锚点，相关流线不可达 |
| 48 | 高峰系数 10 | 8 条红色瓶颈 |

其中第 13–25 项包含 13 项独立扩展的 DXF 参数边界，已经超过要求的至少 10 条额外边界。

---

# 四、分级问题清单

## P0 阻塞问题

**本轮未发现 P0 阻塞问题。**

没有观察到以下核心故障：

- 黄金值计算错误。
- 基准案例被成功修改。
- 求解器给出错误最优指派。
- Excel 采纳错误落入基准情景。
- DXF 路口拓扑虚假连通。
- 并发数据库异常。
- HTTP 500。
- 过期治理审查仍可签认。

这项结论仅针对本次实际测试范围。

---

## P1 重要问题

### P1-01　DXF 预检将普通预警计入硬约束违约

**状态：稳定复现。**

**源码定位：**

- [DxfImportDialog.tsx:1113–1115](C:/AI/Layout/web/ui/src/components/DxfImportDialog.tsx#L1113)
- 正确口径参考 [KpiOverlay.tsx:70–71](C:/AI/Layout/web/ui/src/components/KpiOverlay.tsx#L70)

**复现步骤：**

1. 从 s01 打开 DXF 导入。
2. 导入本次 L 型、单线墙穿过收货月台的测试图纸。
3. 进入第三步预检。
4. 观察硬约束违约和不可达流线。
5. 采纳为草稿。
6. 比较主画布与原始回执。

**实际结果：**

```text
DXF 预检：
硬约束违约 / 不可达流线  3 / 2

原始回执：
hard_gate  2
warning    1

采纳后画布：
硬约束 2 条
预警   1 条
断路   2 条
```

问题代码直接使用：

```typescript
evaluation.receipt.violations.length
```

将所有违反项都计入硬违约。

**预期结果：**

```text
硬约束违约 2
预警 1
不可达流线 2
```

**影响：** 使用者可能在采纳前高估方案的硬性阻断数量，预检与采纳结果失去一致性。

**建议：** 与主画布共用按 severity 分类的统计逻辑，并增加混合 hard_gate 与 warning 的回归测试。

---

### P1-02　高峰拥堵与封路页面直接显示通道内部编号

**状态：稳定复现。**

**源码定位：**

- [OptimizePage.tsx:852–853](C:/AI/Layout/web/ui/src/pages/OptimizePage.tsx#L852)
- [OptimizePage.tsx:1593](C:/AI/Layout/web/ui/src/pages/OptimizePage.tsx#L1593)
- [OptimizePage.tsx:1641](C:/AI/Layout/web/ui/src/pages/OptimizePage.tsx#L1641)

**复现步骤：**

1. 选择 s02。
2. 保持业务视角。
3. 进入自动排布寻优。
4. 打开高峰拥堵与交叉冲突。
5. 运行推演。
6. 再进入敏感性压测、主干道封路。

**实际显示：**

```text
e-ws-wm
e-wm-dl
e-door
e-dr-wash
e-wash-em
e-em-asm
e-asm-qa
e-mn1-mn2
```

其中两处渲染逻辑在业务和工程分支均直接返回 `edgeId`。

**预期：**

业务视角展示中文通道名称，未命名时提供可区分的业务名称，例如起终点、位置或顺序编号。技术 ID 保留在工程视角。

**影响：** 直接违反本次业务视角脱敏验收要求，且对现场工艺人员不够直观。

---

### P1-03　治理诊断仍泄漏内部通道编号与搬运模式枚举

**状态：稳定复现。**

**源码定位：**

- [diagnosis.py:119–122](C:/AI/Layout/engine/ai_governance/diagnosis.py#L119)
- [GovernancePage.tsx:597](C:/AI/Layout/web/ui/src/pages/GovernancePage.tsx#L597)
- [GovernancePage.tsx:614–618](C:/AI/Layout/web/ui/src/pages/GovernancePage.tsx#L614)
- [labels.ts:404](C:/AI/Layout/web/ui/src/utils/labels.ts#L404)

**复现步骤：**

1. 选择 s02。
2. 保持业务视角。
3. 打开治理审查。
4. 发起一次新的离线治理审查。
5. 查看混行及冲突诊断。

**实际可见文本扫描结果：**

```text
e-asm-qa
e-wash-em
forklift
manual_cart
e-em-asm
e-wm-mn1
e-em-mn2
```

后端诊断原文直接拼接 `edge_id` 和 `mixedModes`，前端业务文本转换未完全处理。

**预期：**

```text
叉车
手推车
对应的中文通道名称
```

工程视角继续保留完整证据。

**影响：** 管理人员和业务审核人员直接看到内部领域枚举。治理报告的业务可读性不符合验收要求。

---

## P2 建议问题

### P2-01　DXF 历史映射下拉显示自动生成的技术文件名

**源码定位：** [DxfImportDialog.tsx:488–489](C:/AI/Layout/web/ui/src/components/DxfImportDialog.tsx#L488)

复现方式为打开已有映射的 DXF 向导。

实际显示：

```text
dxf_mapping_9ced23ef.json（7 图层 · 2026-12-26T14:42:31+08:00）
```

预期显示面向用户的映射名称、图层数量和本地化保存时间。

文件名及指纹可以在工程视角展开。

---

### P2-02　DXF 既有工位碰撞警告丢失业务名称

**源码定位：**

- [dxf_importer.py:1927–1930](C:/AI/Layout/engine/parsers/dxf_importer.py#L1927)
- [stage4c.ts:279–281](C:/AI/Layout/web/ui/src/utils/stage4c.ts#L279)
- [DxfImportDialog.tsx:1163](C:/AI/Layout/web/ui/src/components/DxfImportDialog.tsx#L1163)

业务视角实际提示：

```text
既有工位「（内部标识已隐藏）」与本次导入的障碍重叠，
请在画布人工微调。
```

工程视角可以确认该工位为 `role-dock-in`。

系统实际上已经具备对应的工位名称“收货月台”。

预期提示：

```text
既有工位「收货月台」与本次导入的障碍重叠，
请在画布人工微调。
```

当前脱敏虽然隐藏了内部 ID，也连带丢失了有助于业务处置的信息。

---

### P2-03　CDM_UNS 预检默认补齐项直接展示代码字段

**源码定位：** [CaseAuthoringDialogs.tsx:650–657](C:/AI/Layout/web/ui/src/components/CaseAuthoringDialogs.tsx#L650)

使用只提供设备基本字段和位置的 CDM_UNS 快照预检。

实际显示：

```text
equipment.heightM
equipment.hierarchyScope.area
equipment.hierarchyScope.enterprise
equipment.hierarchyScope.site
equipment.hierarchyScope.workCenter
equipment.hierarchyScope.workUnit
```

预期展示设备高度、区域、企业、厂区、工作中心、工作单元等中文业务字段。

该问题不影响映射计数与落盘结果。

---

### P2-04　DXF 单位换算提示保留内部参数表达式

**源码定位：**

- [dxf_importer.py:2401](C:/AI/Layout/engine/parsers/dxf_importer.py#L2401)
- [DxfImportDialog.tsx:1073](C:/AI/Layout/web/ui/src/components/DxfImportDialog.tsx#L1073)

实际：

```text
1 DXF 单位 = 1.0 m（unit=m）
```

预期：

```text
1 个图纸单位 = 1 米
```

原始参数可保留在工程视角。

---

### P2-05　Excel 非数字决策格被归类为工位缺失

**复现步骤：**

1. 下载合法求解工作簿。
2. 将总装工位决策格修改为 `abc`。
3. 上传预检。

实际：

```text
422 ROLE_MISSING
回传排布缺少可移动工位：role-asm-01。
```

预期为决策值不是合法整数，并定位具体单元格。

该请求已被正确拒收，没有产生错误草稿。

本项已通过真实接口复现，但本轮未进一步定位解析器内部的精确判断行，因此作为待定位建议记录，不提供猜测行号。

---

### P2-06　流线聚光灯缺少独立数值牌

**源码定位：**

- [canvasScene.tsx:1158–1161](C:/AI/Layout/web/ui/src/components/canvasScene.tsx#L1158)
- [FlowsPage.tsx:355–369](C:/AI/Layout/web/ui/src/pages/FlowsPage.tsx#L355)

点击流线后，预览图显示起终工位与角标，关联流线正确高亮。

实际浮层文字为：

```text
起终
```

工位和通道段均已有对应数值牌。按照本轮严格验收口径，流线还可以增加强度、实际距离等简要数值。

---

### P2-07　候选效率变化的单位表达重复

**源码定位：** [OptimizePage.tsx:1149](C:/AI/Layout/web/ui/src/pages/OptimizePage.tsx#L1149)

实际：

```text
-19.10% 个点
```

预期：

```text
-19.10 个百分点
```

数值正确，显示单位需要统一。

---

### P2-08　前端构建主包超过体积提示阈值

实际构建：

```text
JS 628.92 kB
gzip 184.43 kB
```

构建成功。

后续可以考虑对 DXF、求解设置、治理与 Excel 导入等低频功能按需加载。本轮没有定位到单一源码行导致体积增加，不建议仅凭总包大小确定具体拆分方案。

---

# 五、架构审计判断

## 5.1 已经得到实证支持的架构能力

| 架构能力 | 独立判断 |
|---|---|
| 冻结基准与工作区隔离 | 通过 |
| 输入契约严格校验 | 通过 |
| 引擎确定性求值 | 通过本次黄金值及重复计算 |
| 不可达路径处理 | 通过 |
| 经济性门控 | 通过 |
| 代理求解与权威复核分离 | 通过 |
| Gurobi 两种建模分支 | 通过 |
| 外部 Excel 决策回传 | 通过平台侧验证 |
| DXF 先预检再采纳 | 通过 |
| CAD 刚体与尺度约束 | 通过 |
| DXF 几何转通道拓扑 | 通过 |
| 离线治理与签认失效机制 | 通过 |
| 业务视角、工程视角分层 | 部分通过 |

## 5.2 当前最需要关注的架构问题

### 第一，统计口径仍然由多个页面分别实现

DXF 预检与主画布使用了不同的硬违约统计方式。

这意味着相同权威回执经过不同前端组件后，可以产生不同业务结论。

建议统一硬违约、预警、不可达、可排名和经济性完整性等指标的计算入口。

### 第二，业务文本转换尚未覆盖全部来源

普通布局、寻优结果、治理诊断、CDM_UNS 和 DXF 各自存在不同的文本处理方式。

此次已经验证普通寻优警告的脱敏有所改善，但拥堵表、治理诊断、历史映射等仍有遗漏。

建议建立统一的中文业务名称解析能力，覆盖：

- 工位。
- 通道。
- 流线。
- 搬运方式。
- 约束。
- 导入字段。
- 自动生成的资产名称。

### 第三，核心计算可信度高于当前展示层的一致性

目前主要计算黄金值、独立枚举、Gurobi、Excel 和 DXF 几何结果均有实际验证支撑。

当前较大的验收风险来自这些结果经过界面转换后的表达和统计差异。

因此，本轮不建议因为展示问题重新设计求解引擎或 CAD 解析核心。

---

# 六、清理与零污染核验

## 6.1 临时环境

本轮使用：

```text
C:\Users\吴一帆\AppData\Local\Temp\layout-qa-stage4\
```

包含：

- pytest 缓存。
- Ruff 缓存。
- 前端构建副本。
- Vite 临时配置。
- 临时浏览器运行环境。
- SQLite 数据库。
- 工作区案例与候选草稿。
- 自建 DXF。
- Excel 工作簿。
- 独立验证脚本。
- API 与前端日志。

未将上述审计文件写入项目目录。

## 6.2 进程清理

本轮启动的服务：

| 进程 | PID | 端口 | 最终状态 |
|---|---:|---:|---|
| python.exe / uvicorn | 43048 | 8028 | 已停止 |
| node.exe / Vite | 34820 | 5228 | 已停止 |
| 本轮 Headless Edge | 临时实例 | — | 无残留 |

清理实际命令输出：

```text
log issues 0
Edge remaining 0
stopped 43048 python.exe
stopped 34820 node.exe
listening 0
temp exists False
```

长运行服务会话已经回收，退出码为 0。

只停止了本轮 PID 和对应命令行验证一致的服务，没有停止本机 8000、5173 服务或用户浏览器。

---

## 6.3 冻结基准九份 JSON SHA-256

前后均通过 PowerShell `Get-FileHash` 获取。

下表完整哈希为前后共同值。

| 文件 | SHA-256 | 前后 |
|---|---|---|
| anchors.json | `6cdf741a854c6793a6651298a696922891752f4ee9eddc90d50030c27b603452` | 一致 |
| assumptions.json | `5fff2a9d60501471255ad5c02fd7501823ce49198aa3018492f492b484cc7b48` | 一致 |
| s01/blender_3d.json | `3299330b081bf2493fea9f3f045989cb871427e31019398e224e3bab02058b56` | 一致 |
| s01/heatmap_viz.json | `9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779` | 一致 |
| s01/layout_2d.json | `ec0651712dc4a84f11cf3b0cd7b1c3c8772528a8c85f78dd7014a2dc3f8034bb` | 一致 |
| s02/heatmap_viz.json | `9895fc5249d7637189dd46be063b1c5e21b949390bfe7082429501f287675779` | 一致 |
| s02/layout_2d.json | `7a3ffbc4f940a0253361bb187789cd842bf4e8c865e690a6d28604f81a7fc600` | 一致 |
| s02/solver_opt.json | `1142f6832a57b614b333ab02200daaab22d1ba377de5d5a286e2a4837185e391` | 一致 |
| s03/layout_2d.json | `50463ff81cdfaae43aa2875e5b075cc7d85d7425908cfb65f6e20f8700781157` | 一致 |

结果：

```text
JSON count before = 9
JSON count after  = 9
JSON changed      = 0
```

指定 anchors 冻结哈希完全匹配。

---

## 6.4 output 目录零变化

前后统计命令采集所有文件的路径、大小和 `LastWriteTimeUtc.Ticks`。

清理输出：

```text
before output 14 646687
after output 14 646687
```

逐文件原始值如下，前后相同：

```text
comparison.html   57203   639337504932943734
comparison.json   106264  639337504932928679
receipt.json      3613    639337504932444806
receipt.json      1432    639337504932606474
receipt.json      5217    639337504932769110
layout.db         413696  639338484974901707
README.md         336     639337450220498484
anchors.json      44123   639338450423718678
assumptions.json  957     639338450423738704
case.yaml         641     639338450423708711
scenario.yaml     382     639338450423828761
blender_3d.json   1320    639338450423768729
heatmap_viz.json  1560    639338450423778679
layout_2d.json    9943    639338450423788678
```

| 检查项 | 审计前 | 审计后 |
|---|---:|---:|
| 文件数 | 14 | 14 |
| 总字节数 | 646,687 | 646,687 |
| 文件大小变化 | — | 0 |
| 修改时间变化 | — | 0 |
| 原有 layout.db 大小 | 413,696 | 413,696 |
| 原有 layout.db 修改时间 | 639338484974901707 | 639338484974901707 |

**项目原有 output 目录通过零变化核验。**

---

## 6.5 Git 最终状态与审计期间新增文档

这里存在一项必须如实报告的差异。

审计前：

```text
?? docs/hex/
```

审计后：

```text
?? docs/Layout-manual.md
?? docs/hex/
```

综合快照比较原始输出：

```text
diff 1
json 9
output 14
before ?? docs/hex/
after ?? docs/Layout-manual.md
```

再次独立读取 Git HEAD：

```text
506c2c785c5254060e2007f4fcb3156fd48f2ae9
```

新增文档只读属性检查：

```text
Name          : Layout-manual.md
CreationTime  : 2026/12/26 14:42:03
LastWriteTime : 2026/12/26 14:43:22
Length        : 53183
```

文件位置：

[docs/Layout-manual.md](C:/AI/Layout/docs/Layout-manual.md)

本轮审计脚本没有创建该文档，也没有执行文档生成命令。在 `engine`、`web/api`、`tests`、`scripts` 中搜索该文件名，未找到直接引用。

目前无法从现有证据确认该文件由哪个并行进程或人员创建。按照只读审计要求，我保留了它的原始状态。

因此最终核验结果为：

| 项目 | 结果 |
|---|---|
| HEAD 前后一致 | 🟢 |
| 已跟踪文件无 Git 修改 | 🟢 |
| 冻结基准 9 份 JSON 不变 | 🟢 |
| output 14 份文件不变 | 🟢 |
| 本轮临时目录已删除 | 🟢 |
| 本轮服务无残留 | 🟢 |
| Git status 完全一致 | 🟡 存在新增未跟踪文档 |

---

# 七、最终验收意见

## 7.1 问题数量

| 分级 | 数量 | 说明 |
|---|---:|---|
| P0 阻塞 | **0** | 未发现核心阻塞问题 |
| P1 重要 | **3** | DXF 违约统计、拥堵脱敏、治理脱敏 |
| P2 建议 | **8** | 信息展示、错误分类、交互完整性、构建体积 |

工作区新增文档作为审计环境差异单列，不计入平台缺陷数量。

## 7.2 分阶段验收

| 阶段 | 独立结论 |
|---|---|
| 阶段 0 数据契约 | 🟢 通过 |
| 阶段 1 权威评估 | 🟢 通过 |
| 阶段 2 敏感性与分析 | 🟢 核心功能通过 |
| 阶段 3 寻优与治理 | 🟡 业务脱敏待完善 |
| 阶段 4A 案例及数据导入 | 🟢 核心功能通过 |
| 阶段 4B-1 Gurobi | 🟢 通过 |
| 阶段 4B-2 Hexaly Excel | 🟢 平台侧通过 |
| 阶段 4C DXF | 🟡 几何通过，预检统计待修复 |
| 综合验收 | **🟡 有条件通过** |

## 7.3 建议放行条件

在正式宣布阶段 0–4C 全面验收通过前，建议至少完成以下三项：

1. **修复 DXF 预检硬违约计数**，保证同一份权威回执在预检、采纳和主画布中的统计结果一致。
2. **修复拥堵、交叉冲突和封路页面的内部通道编号泄漏**。
3. **修复治理诊断中的搬运枚举和通道编号泄漏**，同时保留工程视角原文。

后续再补充实际商业 Excel 加载项兼容性验证，以及本轮未执行的完整路径安全专项验证。

---

**最终独立判断：当前版本具备继续开发、内部试用和业务场景验证的基础。核心数值计算、精确求解、Excel 决策回传和 DXF 几何转换均获得了独立实测证据支持。按照本次严格验收标准，仍应保留三个 P1 整改项，暂不签发无条件全面通过结论。**

本次审计未修改项目代码，未提交 Git，未清理用户原有文件，所有本轮隔离测试环境均已回收。