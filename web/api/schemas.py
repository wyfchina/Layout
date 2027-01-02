"""Pydantic v2 请求/响应模型与统一错误信封。

约定：

- 响应体中所有业务数值键名直接复用阶段 1 ``engine`` 输出，避免中间层二次翻译；
- 请求体一律 ``extra="forbid"``，未知字段由全局异常处理器转成 422 ``CONTRACT_VIOLATION``；
- 视图写入接口（``layout_2d`` / ``heatmap_viz``）直接接收完整 JSON 对象，
  字段合法性完全交给 ``engine.contracts.validate_view()`` 判定。
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _assert_finite_numbers(value: Any, *, label: str) -> None:
    """递归校验数值叶子必须为**有限数**（``NaN`` / ``±Infinity`` 一律拒绝）。

    阶段 7A-1 复审（针对第七轮返修）规格 3：非有限数（如 ``1e999`` 解析出的 ``Infinity``）会让
    ``json.dumps`` 默认序列化产出**非标准** JSON（``Infinity`` / ``NaN``），破坏回执 Schema
    合法性与配置摘要稳定性，因此在请求入口即拦截。非数值叶子（字符串 / 布尔 / ``null``）不校验。
    """
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except OverflowError as exc:  # 超大整数无法转 float，等价于无穷大
            raise ValueError(f"{label} 数值超出可表示范围（不得为无穷大）：{value}") from exc
        if not math.isfinite(number):
            raise ValueError(f"{label} 必须为有限数（不得为 NaN 或无穷大）：{value}")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_finite_numbers(item, label=f"{label}[{key}]")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_finite_numbers(item, label=f"{label}[{index}]")


class ContractIssueModel(BaseModel):
    """结构化契约校验错误。"""

    code: str
    path: str
    message: str


class ErrorEnvelope(BaseModel):
    """统一错误响应信封。"""

    errorCode: str
    message: str
    issues: list[ContractIssueModel] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: str
    engineVersion: str
    caseCount: int


class CaseSummary(BaseModel):
    caseId: str
    caseName: str
    source: Literal["benchmark", "example", "workspace"]
    scenarioCount: int
    isReadOnly: bool
    hasWorkspace: bool = False


class ScenarioSummary(BaseModel):
    scenarioId: str
    scenarioName: str
    scenarioType: str | None = None
    authorityStatus: str | None = None
    temporalGroup: str | None = None
    parentScenarioId: str | None = None
    description: str | None = None
    isReadOnly: bool
    source: Literal["benchmark", "example", "workspace"]


class CaseDetail(BaseModel):
    caseMeta: dict[str, Any]
    anchors: dict[str, Any]
    assumptions: dict[str, Any]
    scenarios: list[ScenarioSummary]


class ValidateResponse(BaseModel):
    valid: bool
    issueCount: int
    issues: list[ContractIssueModel]


class EvaluateRequest(BaseModel):
    """无副作用草稿试算请求（拖拽防抖预览核心）。"""

    model_config = ConfigDict(extra="forbid")

    layout2dDraft: dict[str, Any] | None = None
    subjectiveMode: str | None = None
    changedRoleIds: list[str] | None = None
    # 阶段 7A-1 兼容扩展：可选物流统计口径
    flowScope: str | None = None


class CloneRequest(BaseModel):
    """克隆为可写草稿。"""

    model_config = ConfigDict(extra="forbid")

    newScenarioId: str
    scenarioName: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class CompareRequest(BaseModel):
    """多方案横向对比。"""

    model_config = ConfigDict(extra="forbid")

    scenarioIds: list[str] | None = None
    subjectiveMode: str | None = None
    persistReport: bool = False
    #: 阶段 7A-1：可选排名指标（缺省 ``auto``，由口径策略模块解析）
    rankingMetric: str | None = None
    #: 阶段 7A-1：可选物流统计口径（缺省按案例 / 情景默认口径裁决）
    flowScope: str | None = None


class Point2DModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float
    y: float


class IoPortModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portId: str = Field(min_length=1)
    portType: Literal["in", "out", "bidirectional", "maintenance"]
    localX: float
    localY: float
    normalAngleDeg: float = 0.0


class StationElementRequest(BaseModel):
    """放置已有工位（``roleId``）或新建草稿工位（``displayName`` + ``spaceClass``）。"""

    model_config = ConfigDict(extra="forbid")

    roleId: str | None = None
    displayName: str | None = None
    spaceClass: Literal["workstation", "storage", "dock", "buffer", "inspection", "utility"] | None = None
    posX: float
    posY: float
    rotationDeg: float = 0.0
    footprintPolygon: list[Point2DModel] | None = None
    ioPorts: list[IoPortModel] | None = None
    isLocked: bool = False


class FlowElementRequest(BaseModel):
    """新建草稿搬运流线；类型相关必填项由 ``validate_anchors()`` 统一门禁。"""

    model_config = ConfigDict(extra="forbid")

    displayName: str = Field(min_length=1, max_length=120)
    flowType: Literal["process_routing", "from_to_trip", "subjective_opinion"] = "from_to_trip"
    fromRoleId: str
    toRoleId: str
    fromPortId: str | None = None
    toPortId: str | None = None
    equipmentProfileId: str | None = None
    materialId: str | None = None
    evaluatorId: str | None = None
    flowFactor: float | None = None
    unitLoad: float | None = None
    tripCountPerPeriod: float | None = None
    closenessGrade: Literal["A", "E", "I", "O", "U", "X"] | None = None
    partName: str | None = None


class DxfExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preset: Literal["layout", "flow", "relocation"] = "layout"
    exportUnit: Literal["mm", "m"] = "mm"
    baselineScenarioId: str | None = None
    includeLayers: list[str] | None = None
    subjectiveMode: Literal["normalized", "legacy_unnormalized"] | None = None
    # 阶段 7A-1 兼容扩展：可选物流统计口径（缺省按案例/情景默认解析，不强制 PR）
    flowScope: str | None = None


class FromToMatrixCell(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fromRoleId: str
    toRoleId: str
    tripCountPerPeriod: float
    equipmentProfileId: str | None = None


class FromToMatrixRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dryRun: bool = True
    defaultEquipmentId: str
    zeroPolicy: Literal["set_zero", "delete_draft"] = "set_zero"
    cells: list[FromToMatrixCell] = Field(default_factory=list)


class OptimizeRequest(BaseModel):
    """提交异步寻优任务（不修改当前情景）。"""

    model_config = ConfigDict(extra="forbid")

    solverOptOverride: dict[str, Any] | None = None
    subjectiveMode: str | None = None
    #: 仅 ``solverMethod == "qap_mip"`` 时生效；``auto`` 有授权即用 Gurobi，否则回退 CP-SAT
    mipBackend: Literal["auto", "gurobi", "ortools"] = "auto"
    #: Gurobi 线程数（``0`` 表示允许全核并行；默认 ``1`` 保障结果可复现）
    gurobiThreads: int = Field(default=1, ge=0, le=64)
    #: 阶段 5B-1：可选搬迁预算上限（金额，``>= 0``；缺省不启用；必须为有限数）
    maxRelocationBudget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    #: 阶段 5B-1：可选最多搬迁工位数（``>= 0``；缺省不启用）
    maxRelocatedCount: int | None = Field(default=None, ge=0)
    #: 阶段 5B-1：按工位搬迁费（未提供的工位回退 ``solver_opt.movableRoles[].relocationPenalty``）
    relocationCostByRole: dict[str, float] | None = None
    #: 阶段 7A-1：可选物理距离口径（缺省按案例 / 情景默认口径裁决；来源未定即拦截）
    physicalDistanceScope: str | None = None
    #: 阶段 7A-1：可选目标权重覆盖（含 ``subjectivePreference``，只作用于 SU 流线）
    objectiveWeights: dict[str, float] | None = None

    @field_validator("objectiveWeights")
    @classmethod
    def _check_objective_weights(cls, value: dict[str, float] | None) -> dict[str, float] | None:
        if value is None:
            return None
        for key, weight in value.items():
            _assert_finite_numbers(weight, label=f"objectiveWeights[{key}]")
            if float(weight) < 0:
                raise ValueError(f"objectiveWeights[{key}] 不能为负数：{weight}")
        return value

    @field_validator("relocationCostByRole")
    @classmethod
    def _check_relocation_costs(cls, value: dict[str, float] | None) -> dict[str, float] | None:
        if value is None:
            return None
        for role_id, cost in value.items():
            _assert_finite_numbers(cost, label=f"relocationCostByRole[{role_id}]")
            if float(cost) < 0:
                raise ValueError(f"relocationCostByRole[{role_id}] 不能为负数：{cost}")
        return value

    @field_validator("solverOptOverride")
    @classmethod
    def _check_solver_opt_override(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        """求解参数覆盖里的数值叶子必须为有限数（防止绕过 ``objectiveWeights`` 字段校验）。"""
        if value is None:
            return None
        _assert_finite_numbers(value, label="solverOptOverride")
        return value


class GenerateSlotsRequest(BaseModel):
    """``#44`` 自动候选槽位采样请求（纯内存零写盘）。"""

    model_config = ConfigDict(extra="forbid")

    layout2dDraft: dict[str, Any] | None = None
    movableRoleIds: list[str] = Field(min_length=1)
    strategies: list[Literal["keep_current", "aisle_adjacent", "grid"]] | None = None
    stepM: float = Field(default=2.0, ge=0.5, le=5.0)
    aisleClearanceM: float = Field(default=0.2, ge=0.0, le=3.0)
    minSlotSpacingM: float = Field(default=1.5, ge=0.5, le=10.0)
    maxSlots: int = Field(default=24, ge=1, le=60)
    allowedRotationsDeg: list[float] = Field(default_factory=lambda: [0.0, 90.0], min_length=1)
    requireAisleAccess: bool = True


class FeasibilityMapRequest(BaseModel):
    """``#45`` 单工位红黄绿可行域与最近吸附请求（纯内存零写盘）。"""

    model_config = ConfigDict(extra="forbid")

    roleId: str = Field(min_length=1)
    layout2dDraft: dict[str, Any] | None = None
    rotationDeg: float | None = None
    gridStepM: float = Field(default=1.0, ge=0.5, le=2.0)
    allowRotationSearch: bool = False
    aisleClearanceM: float = Field(default=0.2, ge=0.0, le=3.0)


class CandidateCorridorNode(BaseModel):
    """备选走廊端点：给既有通道节点 ID，或给新坐标（二者必居其一）。

    ``label`` 仅在新建坐标节点时生效，用于覆盖默认的 ``<走廊名>起点`` / ``<走廊名>终点``。
    """

    model_config = ConfigDict(extra="forbid")

    nodeId: str | None = None
    x: float | None = None
    y: float | None = None
    label: str | None = Field(default=None, max_length=120)


class CandidateCorridorInput(BaseModel):
    """单条备选走廊（0-1 决策候选）。"""

    model_config = ConfigDict(extra="forbid")

    corridorId: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    fromNode: CandidateCorridorNode
    toNode: CandidateCorridorNode
    widthM: float = Field(gt=0)
    costMultiplier: float = Field(default=1.0, gt=0)
    allowedModes: list[str] = Field(min_length=1)
    heightLimitM: float | None = Field(default=None, gt=0)
    constructionCost: float = Field(ge=0)
    oneWay: bool = False


class ParetoOptimizeRequest(BaseModel):
    """``#46`` 预算 ε-约束 Pareto + 备选走廊联合寻优请求（异步任务）。"""

    model_config = ConfigDict(extra="forbid")

    solverOptOverride: dict[str, Any] | None = None
    subjectiveMode: str | None = None
    mipBackend: Literal["auto", "gurobi", "ortools"] = "auto"
    gurobiThreads: int = Field(default=1, ge=0, le=64)
    budgetLevels: list[Annotated[float, Field(ge=0, allow_inf_nan=False)]] | None = Field(
        default=None, min_length=1, max_length=8
    )
    maxOpenCorridors: int = Field(default=1, ge=0)
    candidateCorridors: list[CandidateCorridorInput] = Field(default_factory=list)
    relocationCostByRole: dict[str, float] | None = None
    maxRelocatedCount: int | None = Field(default=None, ge=0)
    #: 阶段 7A-1：Pareto 指标扩展为 6 项，缺省 ``auto`` 由口径策略模块解析
    paretoMetric: Literal[
        "auto",
        "tvdActualPr",
        "tvdActualFt",
        "tvdActualSu",
        "tvdActualPhysical",
        "objectiveScore",
    ] = "auto"
    #: 阶段 7A-1：可选物理距离口径（缺省按案例 / 情景默认口径裁决）
    physicalDistanceScope: str | None = None
    #: 阶段 7A-1：可选目标权重覆盖（含 ``subjectivePreference``，只作用于 SU 流线）
    objectiveWeights: dict[str, float] | None = None

    @field_validator("objectiveWeights")
    @classmethod
    def _check_objective_weights(cls, value: dict[str, float] | None) -> dict[str, float] | None:
        if value is None:
            return None
        for key, weight in value.items():
            _assert_finite_numbers(weight, label=f"objectiveWeights[{key}]")
            if float(weight) < 0:
                raise ValueError(f"objectiveWeights[{key}] 不能为负数：{weight}")
        return value

    @field_validator("relocationCostByRole")
    @classmethod
    def _check_relocation_costs(cls, value: dict[str, float] | None) -> dict[str, float] | None:
        if value is None:
            return None
        for role_id, cost in value.items():
            _assert_finite_numbers(cost, label=f"relocationCostByRole[{role_id}]")
            if float(cost) < 0:
                raise ValueError(f"relocationCostByRole[{role_id}] 不能为负数：{cost}")
        return value

    @field_validator("solverOptOverride")
    @classmethod
    def _check_solver_opt_override(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        """求解参数覆盖里的数值叶子必须为有限数（防止绕过 ``objectiveWeights`` 字段校验）。"""
        if value is None:
            return None
        _assert_finite_numbers(value, label="solverOptOverride")
        return value


class HexalyExportRequest(BaseModel):
    """导出 Analytic Solver / Hexaly 6 页签求解工作簿（零写盘）。"""

    model_config = ConfigDict(extra="forbid")

    solverOptOverride: dict[str, Any] | None = None
    maxNoImproveSec: int | None = Field(default=None, ge=1, le=86400)
    timeLimitSec: int | None = Field(default=None, ge=1, le=86400)
    #: 阶段 7A-1：可选物理距离口径（来源未定时阻断求解工作簿导出）
    physicalDistanceScope: str | None = None


class AdoptRequest(BaseModel):
    """把某个候选方案采纳为可写草稿。"""

    model_config = ConfigDict(extra="forbid")

    newScenarioId: str
    scenarioName: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class FleetDeltaItem(BaseModel):
    """设备减配演练的单项调整。"""

    model_config = ConfigDict(extra="forbid")

    equipmentId: str
    deltaQty: int


class SensitivityRequest(BaseModel):
    """无副作用敏感性压测请求（纯内存推演，不写盘不写库）。"""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["volume_sweep", "edge_closure", "fleet_reduction"]
    multipliers: list[float] | None = None
    materialIds: list[str] | None = None
    closedEdgeIds: list[str] | None = None
    fleetDelta: list[FleetDeltaItem] | None = None
    subjectiveMode: str | None = None
    #: 阶段 7A-1：可选物流统计口径（基线 / 扰动 / 通道负荷同源）
    flowScope: str | None = None


class CongestionRequest(BaseModel):
    """高峰通道拥堵推演请求（纯内存推演，不写盘不写库）。"""

    model_config = ConfigDict(extra="forbid")

    peakFactorOverride: float | None = None
    subjectiveMode: str | None = None
    #: 阶段 7A-1：可选物流统计口径（通道负荷与敏感性同源）
    flowScope: str | None = None


class GovernanceReviewRequest(BaseModel):
    """发起四模块分权治理审查。"""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["deterministic_only", "llm_assisted"] = "deterministic_only"
    subjectiveMode: str | None = None
    #: 阶段 7A-1：可选物流统计口径（写入审查回执的生效配置快照）
    flowScope: str | None = None


class AcknowledgeRequest(BaseModel):
    """人工逐条签认回应质询项。"""

    model_config = ConfigDict(extra="forbid")

    findingId: str = Field(min_length=1, max_length=200)
    action: Literal["plan_fix", "waive_with_evidence", "accepted_risk"]
    rationale: str = Field(min_length=1, max_length=2000)
    signerName: str = Field(min_length=1, max_length=120)


class RealisticLogisticsRequest(BaseModel):
    """``#47`` 真实物流双口径核算请求（纯内存零写盘）。

    取值区间由 ``engine.solvers.realistic_logistics`` 统一校验（越界转 422），此处不做二次收窄，
    避免接口层与引擎层出现两套口径。
    """

    model_config = ConfigDict(extra="forbid")

    loadFactor: float = 1.0
    loadFactorByEquipment: dict[str, float] | None = None
    ceilTrips: bool = True
    applyLoadFactorToFromTo: bool = False
    emptyReturnRatio: float = 0.0
    emptyReturnRatioByEquipment: dict[str, float] | None = None
    emptySpeedMultiplier: float = 1.0
    subjectiveMode: str | None = None
    #: 阶段 7A-1：可选物流统计口径（逐条流线排除 SU，并返回排除计数）
    flowScope: str | None = None


class SimioExportRequest(BaseModel):
    """``#50`` 导出 Simio 标准包请求（零写盘）。"""

    model_config = ConfigDict(extra="forbid")

    format: Literal["json", "xlsx"] = "json"
    includeRealistic: bool = False
    loadFactor: float = 1.0
    emptyReturnRatio: float = 0.0
    subjectiveMode: str | None = None
    #: 阶段 7A-1：可选物流统计口径（Simio 搬运需求行与计划聚合同一选择）
    flowScope: str | None = None


class CreateCaseRequest(BaseModel):
    """新建工作区空白案例（阶段 4A-1 #28）。"""

    model_config = ConfigDict(extra="forbid")

    caseId: str = Field(min_length=1, max_length=64)
    caseName: str = Field(min_length=1, max_length=120)
    floorWidthM: float = Field(default=40.0, gt=0)
    floorLengthM: float = Field(default=24.0, gt=0)
    evaluationPeriod: Literal["per_shift", "per_day", "per_week", "per_month", "per_year"] = "per_day"
    periodWorkHours: float = Field(default=8.0, gt=0)
    periodsPerYear: int = Field(default=250, gt=0)
    targetUtilization: float = Field(default=0.85, gt=0, le=1)
    dataOrigin: Literal["production", "synthetic_demo", "simulation"] = "production"
    description: str | None = Field(default=None, max_length=2000)
    includeDefaultEquipment: bool = False
    includePerimeterAisle: bool = False
    includeDefaultPeakAssumption: bool = False
