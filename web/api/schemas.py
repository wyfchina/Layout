"""Pydantic v2 请求/响应模型与统一错误信封。

约定：

- 响应体中所有业务数值键名直接复用阶段 1 ``engine`` 输出，避免中间层二次翻译；
- 请求体一律 ``extra="forbid"``，未知字段由全局异常处理器转成 422 ``CONTRACT_VIOLATION``；
- 视图写入接口（``layout_2d`` / ``heatmap_viz``）直接接收完整 JSON 对象，
  字段合法性完全交给 ``engine.contracts.validate_view()`` 判定。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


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


class HexalyExportRequest(BaseModel):
    """导出 Analytic Solver / Hexaly 6 页签求解工作簿（零写盘）。"""

    model_config = ConfigDict(extra="forbid")

    solverOptOverride: dict[str, Any] | None = None
    maxNoImproveSec: int | None = Field(default=None, ge=1, le=86400)
    timeLimitSec: int | None = Field(default=None, ge=1, le=86400)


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


class CongestionRequest(BaseModel):
    """高峰通道拥堵推演请求（纯内存推演，不写盘不写库）。"""

    model_config = ConfigDict(extra="forbid")

    peakFactorOverride: float | None = None
    subjectiveMode: str | None = None


class GovernanceReviewRequest(BaseModel):
    """发起四模块分权治理审查。"""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["deterministic_only", "llm_assisted"] = "deterministic_only"
    subjectiveMode: str | None = None


class AcknowledgeRequest(BaseModel):
    """人工逐条签认回应质询项。"""

    model_config = ConfigDict(extra="forbid")

    findingId: str = Field(min_length=1, max_length=200)
    action: Literal["plan_fix", "waive_with_evidence", "accepted_risk"]
    rationale: str = Field(min_length=1, max_length=2000)
    signerName: str = Field(min_length=1, max_length=120)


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
