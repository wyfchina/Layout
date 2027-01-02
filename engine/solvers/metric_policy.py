"""阶段 7A-1 统一有效物流来源、评估周期换算与指标口径策略引擎（纯函数）。

本模块是 7A 全链路**唯一**的口径裁决点，禁止任何子模块私自判断流线集合或硬编码
``tvdActualPr`` / ``PR+FT+SU`` 混加：

- :data:`PERIOD_META` / :func:`resolve_period_conversion_factor`：五种规范评估周期与
  跨周期换算（只用明确、有限、为正的参数推导；缺参列出缺项，**禁止静默按 1**；
  多路径冲突直接拒绝并解释）；
- :func:`resolve_effective_logistics_sources`：PR / FT / SU 有效来源与重叠事实裁决
  （调用级 > 情景级 > 案例级；重叠事实只由 ``case.yaml`` 声明）；
- :func:`build_effective_config_snapshot` / :func:`compute_effective_config_sha256`：
  可复现配置快照与稳定键序摘要；
- :func:`resolve_ranking_policy`：七种数据组合下的排名指标、资格门禁、平局与可比性；
- :func:`resolve_objective_policy` / :func:`build_objective_breakdown`：寻优目标分解、
  纯主观默认权重与混合尺度说明；
- :func:`resolve_pareto_metric` / :func:`build_pareto_sub_solver_opt`：Pareto 指标解析与
  内层 ``sub_solver_opt`` 真实透传；
- :func:`iter_effective_spatial_rules` / :func:`is_rule_active`：空间规则软停用统一读取。

本模块不读写任何文件、不触碰数据库、不硬编码任何具体案例编号。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

#: 策略版本（写入每份回执的 ``policyVersion`` 与配置快照）
POLICY_VERSION = "7a.1"

# ---------------------------------------------------------------------------
# 枚举与常量
# ---------------------------------------------------------------------------

PROCESS_ROUTING = "process_routing"
FROM_TO_TRIP = "from_to_trip"
SUBJECTIVE_OPINION = "subjective_opinion"

#: 代表真实物理搬运车次的流线类型（可参与距离/工时/台数/成本/通道/冲突/Simio）
PHYSICAL_FLOW_TYPES: tuple[str, ...] = (PROCESS_ROUTING, FROM_TO_TRIP)
#: 主观密切度关系（只代表偏好评分，**绝不进入任何物理口径**）
SUBJECTIVE_FLOW_TYPE = SUBJECTIVE_OPINION
ALL_FLOW_TYPES: tuple[str, ...] = PHYSICAL_FLOW_TYPES + (SUBJECTIVE_OPINION,)

#: 流线类型 → 指标分组标识（与 ``metrics.flow_category`` 同源）
CATEGORY_BY_FLOW_TYPE: dict[str, str] = {
    PROCESS_ROUTING: "PR",
    FROM_TO_TRIP: "FT",
    SUBJECTIVE_OPINION: "SU",
}

SCOPE_AUTO = "auto"
SCOPE_PR_ONLY = "pr_only"
SCOPE_FT_ONLY = "ft_only"
SCOPE_PHYSICAL_PR_FT = "physical_pr_ft"
SCOPE_LEGACY_ALL_SUM = "legacy_all_sum"
SCOPE_SUBJECTIVE_ONLY = "subjective_only"

#: 允许在案例默认 / 情景视图 / 调用级显式请求的取值
REQUESTABLE_SCOPES: tuple[str, ...] = (
    SCOPE_AUTO,
    SCOPE_PR_ONLY,
    SCOPE_FT_ONLY,
    SCOPE_PHYSICAL_PR_FT,
    SCOPE_LEGACY_ALL_SUM,
)
#: 解析后的生效口径取值
RESOLVED_SCOPES: tuple[str, ...] = (
    SCOPE_PR_ONLY,
    SCOPE_FT_ONLY,
    SCOPE_PHYSICAL_PR_FT,
    SCOPE_SUBJECTIVE_ONLY,
    SCOPE_LEGACY_ALL_SUM,
)

OVERLAP_UNKNOWN = "unknown"
OVERLAP_DISJOINT_CONFIRMED = "disjoint_confirmed"
OVERLAP_OVERLAPPING = "overlapping"
VALID_OVERLAP_STATUS: tuple[str, ...] = (
    OVERLAP_UNKNOWN,
    OVERLAP_DISJOINT_CONFIRMED,
    OVERLAP_OVERLAPPING,
)

#: 解析结果状态
STATUS_OK = "ok"
STATUS_AMBIGUOUS_PR_FT = "ambiguous_pr_ft"
STATUS_NO_VALID_DATA = "no_valid_data"
STATUS_SUBJECTIVE_ONLY = "subjective_only"

#: 排名指标（``auto`` 由本模块解析）
RANKING_METRIC_AUTO = "auto"
RANKING_METRICS: tuple[str, ...] = (
    RANKING_METRIC_AUTO,
    "tvdActualPr",
    "tvdActualFt",
    "tvdActualSu",
    "tvdActualPhysical",
)
#: Pareto 额外支持综合目标分
PARETO_METRICS: tuple[str, ...] = RANKING_METRICS + ("objectiveScore",)

#: 物理排名指标（与来源口径可能矛盾，需拦截）
PHYSICAL_RANKING_METRICS: tuple[str, ...] = ("tvdActualPr", "tvdActualFt", "tvdActualPhysical")

#: 各排名指标**依赖的流线类别**（不可达流线只阻断依赖它的目标，不跨口径连坐）
METRIC_DEPENDENT_CATEGORIES: dict[str, tuple[str, ...]] = {
    "tvdActualPr": ("PR",),
    "tvdActualFt": ("FT",),
    "tvdActualPhysical": ("PR", "FT"),
    "tvdActualSu": ("SU",),
}

#: 换算错误归属未知（历史回执只有 ``hasPeriodConversionError`` 布尔标记，或条目缺
#: ``flowCategory``）时的保守占位：视为影响**全部**类别，不得放宽既有阻断。
UNKNOWN_CONVERSION_CATEGORY = "*"

#: 换算错误归属的**已知**指标分组（与 ``metrics.FLOW_CATEGORY_BY_TYPE`` 的取值同源）。
#: 任何**不属于**这三类的取值（含 ``"XYZ"`` 这类非空非法值、非字符串、空白）一律按
#: :data:`UNKNOWN_CONVERSION_CATEGORY` 保守处理，不得被当成普通类别而漏过门禁。
KNOWN_CONVERSION_CATEGORIES: tuple[str, ...] = ("PR", "FT", "SU")


def normalize_conversion_category(raw: Any) -> str:
    """把回执里的 ``flowCategory`` 归一为已知分组；缺失 / 空白 / 非法取值一律返回未知占位。

    阶段 7A-1 复审（针对第七轮返修）规格 1：保守规则必须覆盖**非空未知值**（如 ``"XYZ"``），否则非法
    类别会既不阻断任何排名指标、又被切周期预检排除在范围内换算错误之外。
    """
    category = str(raw or "").strip().upper()
    return category if category in KNOWN_CONVERSION_CATEGORIES else UNKNOWN_CONVERSION_CATEGORY


def conversion_error_scopes(
    errors: Any,
    *,
    has_error: bool = False,
) -> tuple[tuple[str, bool], ...]:
    """返回换算错误的 ``(指标分组, 是否为设置冲突)`` 元组序列。

    阶段 7A-1 第七次复审规格 1：换算错误门禁必须按**生效排名指标所依赖的类别**判断，
    无关口径（如按 ``tvdActualFt`` 排名时的 PR 换算异常）不得连坐（v0.2.1 §2.1 / §2.5 / AC-11）。
    逐条读取 ``periodConversionErrors[].flowCategory``；只有布尔标记、条目缺少归属或归属
    **不是** PR / FT / SU 时，以 :data:`UNKNOWN_CONVERSION_CATEGORY` 占位，保守视为影响全部类别。
    """
    raw_items = list(errors or [])
    items = [item for item in raw_items if isinstance(item, Mapping)]
    if not items:
        # 条目存在但结构异常（非 Mapping）时同样按未知保守处理，不得静默放行。
        return (
            ((UNKNOWN_CONVERSION_CATEGORY, False),)
            if (has_error or raw_items)
            else ()
        )
    scopes = {
        (
            normalize_conversion_category(item.get("flowCategory")),
            str(item.get("errorCode") or "") == CODE_PERIOD_CONVERSION_CONFLICT,
        )
        for item in items
    }
    return tuple(sorted(scopes))

#: 平局判定容差（绝对差）
TIE_TOLERANCE = 1e-6

#: 错误码（接口层统一映射为 HTTP 422 标准信封）
CODE_AMBIGUOUS_PR_FT_OVERLAP = "AMBIGUOUS_PR_FT_OVERLAP"
CODE_SCOPE_CONFLICT_PR_FT_OVERLAP = "SCOPE_CONFLICT_PR_FT_OVERLAP"
CODE_SCOPE_METRIC_MISMATCH = "SCOPE_METRIC_MISMATCH"
CODE_PERIOD_CONVERSION_MISSING = "PERIOD_CONVERSION_MISSING"
CODE_PERIOD_CONVERSION_CONFLICT = "PERIOD_CONVERSION_CONFLICT"
CODE_INVALID_PERIOD_UNIT = "INVALID_PERIOD_UNIT"
CODE_INVALID_SCOPE = "INVALID_SCOPE"
CODE_INVALID_RANKING_METRIC = "INVALID_RANKING_METRIC"
#: 目标需要物理来源但当前没有可解析的物理来源（不得静默把物理权重改成 0）
CODE_PHYSICAL_SOURCE_REQUIRED = "PHYSICAL_SOURCE_REQUIRED"
#: 生效配置 / 目标权重出现非有限数（NaN / ±Infinity）：不得进入快照、摘要与求解
CODE_NON_FINITE_CONFIG_VALUE = "NON_FINITE_CONFIG_VALUE"

#: 主观评分单位（权重·米），与物理距离（米/周期）尺度不同
SUBJECTIVE_UNIT = "权重·米"

#: 五种规范评估周期（前后端同源；单位后缀与 ``web/ui/src/utils/periodUnits.ts`` 严格一致）
PERIOD_META: dict[str, dict[str, str]] = {
    "per_shift": {"name": "每班", "distanceUnit": "m/班", "tripUnit": "次/班", "hoursUnit": "h/班"},
    "per_day": {"name": "每日", "distanceUnit": "m/日", "tripUnit": "次/日", "hoursUnit": "h/日"},
    "per_week": {"name": "每周", "distanceUnit": "m/周", "tripUnit": "次/周", "hoursUnit": "h/周"},
    "per_month": {"name": "每月", "distanceUnit": "m/月", "tripUnit": "次/月", "hoursUnit": "h/月"},
    "per_year": {"name": "每年", "distanceUnit": "m/年", "tripUnit": "次/年", "hoursUnit": "h/年"},
}
PERIOD_UNITS: tuple[str, ...] = tuple(PERIOD_META)

#: 跨周期换算参数（``case.yaml`` 的可选 ``periodConversion``，均须为有限正数）
PERIOD_CONVERSION_KEYS: tuple[str, ...] = (
    "shiftsPerDay",
    "daysPerWeek",
    "weeksPerMonth",
    "monthsPerYear",
    "daysPerYear",
)
#: 跨周期换算参数中文名称（默认业务正文与图签严禁直出英文键名）
PERIOD_CONVERSION_KEY_LABELS: dict[str, str] = {
    "shiftsPerDay": "每日班次数",
    "daysPerWeek": "每周工作天数",
    "weeksPerMonth": "每月周数",
    "monthsPerYear": "每年月数",
    "daysPerYear": "每年工作天数",
    # 案例「年度周期数」：按日建案时等价于年工作日数，按年 / 按周建案时表示每年案例周期数
    "periodsPerYear": "每年周期数",
}


def format_missing_period_keys_zh(missing_keys: Sequence[str] | None) -> str:
    """将缺失的跨周期换算键名转为中文业务名称列表。"""
    labels = [
        PERIOD_CONVERSION_KEY_LABELS.get(str(key), str(key))
        for key in (missing_keys or ())
        if str(key)
    ]
    return "、".join(dict.fromkeys(labels))


def _describe_conversion_candidate(item: Mapping[str, Any]) -> str:
    """把一条折算路径写成人可读的中文业务描述（不直出英文键名与 ``per_x->per_y`` 枚举）。"""
    values = item.get("paramValues") or {}
    if values:
        label = "、".join(
            f"{PERIOD_CONVERSION_KEY_LABELS.get(str(key), str(key))}={float(value):g}"
            for key, value in values.items()
        )
    else:
        label = "、".join(
            PERIOD_CONVERSION_KEY_LABELS.get(str(key), str(key))
            for key in (item.get("params") or ())
        )
    return f"按「{label}」折算倍率为 {float(item['factor']):.6g}"


#: 周期换算有向边：``(from, to) -> (参数名, 方向)``；``mul`` 表示 factor = 参数值，``div`` 表示 1 / 参数值。
#:
#: 语义（与 ``metrics.compute_flow_states_detailed`` 的 ``q * factor`` 一致）：
#: ``factor(from→to) = 每 to 周期数量 / 每 from 周期数量 = 时长(to) / 时长(from)``。
#: 例：100 趟/周、``daysPerWeek=5`` → 每日 20 趟，即 ``per_week→per_day`` 倍率 ``1/5 = 0.2``；
#: 每班 10 趟、``shiftsPerDay=2`` → 每日 20 趟，即 ``per_shift→per_day`` 倍率 ``2``。
_PERIOD_EDGES: dict[tuple[str, str], tuple[str, str]] = {
    ("per_shift", "per_day"): ("shiftsPerDay", "mul"),
    ("per_day", "per_shift"): ("shiftsPerDay", "div"),
    ("per_day", "per_week"): ("daysPerWeek", "mul"),
    ("per_week", "per_day"): ("daysPerWeek", "div"),
    ("per_week", "per_month"): ("weeksPerMonth", "mul"),
    ("per_month", "per_week"): ("weeksPerMonth", "div"),
    ("per_month", "per_year"): ("monthsPerYear", "mul"),
    ("per_year", "per_month"): ("monthsPerYear", "div"),
    ("per_day", "per_year"): ("daysPerYear", "mul"),
    ("per_year", "per_day"): ("daysPerYear", "div"),
}


class MetricPolicyError(Exception):
    """口径裁决阻断错误（由接口层按 ``error_code`` 转 HTTP 422 标准信封）。"""

    def __init__(self, error_code: str, message: str, *, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.error_code = error_code
        self.details: dict[str, Any] = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "errorCode": self.error_code,
            "message": str(self),
            "details": dict(self.details),
        }


# ---------------------------------------------------------------------------
# 评估周期与跨周期换算
# ---------------------------------------------------------------------------


def period_meta(period_unit: str | None) -> dict[str, str]:
    """返回规范周期字典；未知周期抛 :class:`MetricPolicyError`。"""
    key = str(period_unit or "")
    if key not in PERIOD_META:
        raise MetricPolicyError(
            CODE_INVALID_PERIOD_UNIT,
            f"未登记的评估周期 '{period_unit}'（可选：{', '.join(PERIOD_UNITS)}）。",
            details={"periodUnit": period_unit, "supported": list(PERIOD_UNITS)},
        )
    return dict(PERIOD_META[key])


def normalize_period_conversion(raw: Mapping[str, Any] | None) -> dict[str, float]:
    """只保留明确、有限、为正的换算参数；其余一律丢弃（绝不猜测）。

    阶段 7A-1 第九次复审：换算参数**存在但非有限**（``NaN`` / ``±Infinity`` / 无法折算为 float 的
    超大整数）既不得静默丢弃（会静默降级成「缺参」并掩盖配置错误），也不得抛裸 ``OverflowError``
    （会绕过只捕获 :class:`MetricPolicyError` 的换算错误处理）；统一抛受控
    :class:`MetricPolicyError`（``NON_FINITE_CONFIG_VALUE``）。非数值 / 布尔 / 非正数仍按既有口径
    丢弃（后续按缺参处理），不改变既有断言。
    """
    result: dict[str, float] = {}
    for key in PERIOD_CONVERSION_KEYS:
        value = (raw or {}).get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        try:
            number = float(value)
        except OverflowError as exc:
            raise MetricPolicyError(
                CODE_NON_FINITE_CONFIG_VALUE,
                f"周期换算参数 {key} 必须为有限正数（超大整数无法折算为 float，等价于无穷大）。",
                details={"paramKey": key, "reason": "overflow"},
            ) from exc
        if number != number or number in (float("inf"), float("-inf")):
            raise MetricPolicyError(
                CODE_NON_FINITE_CONFIG_VALUE,
                f"周期换算参数 {key} 必须为有限正数（不得为 NaN 或无穷大）。",
                details={"paramKey": key, "reason": "non_finite"},
            )
        if number <= 0:
            continue
        result[key] = number
    return result


def _simple_period_paths(from_unit: str, to_unit: str) -> list[list[tuple[str, str]]]:
    """枚举周期图上 ``from_unit → to_unit`` 的全部简单路径（5 节点，路径数量有限）。"""
    paths: list[list[tuple[str, str]]] = []

    def walk(node: str, visited: tuple[str, ...], edges: list[tuple[str, str]]) -> None:
        if node == to_unit:
            paths.append(list(edges))
            return
        for (src, dst), _spec in _PERIOD_EDGES.items():
            if src != node or dst in visited:
                continue
            edges.append((src, dst))
            walk(dst, visited + (dst,), edges)
            edges.pop()

    walk(from_unit, (from_unit,), [])
    return paths


def _reject_degenerate_conversion_factor(
    factor: float, *, src: str, dst: str, path: list[str]
) -> None:
    """候选倍率必须为**有限正数**：溢出（非有限）与下溢（非正）一律受控拒绝。

    - 阶段 7A-1 第九次复审：参数各自有限但连乘溢出为 ``Infinity`` / ``NaN`` 时，不得把无穷倍率
      交给调用方（会生成带无穷值的结论）——``reason="factor_overflow"``。
    - 阶段 7A-1 第十次复审：多个极大但有限的正参数经**反向连乘**（``1/param``）可能下溢为
      ``0.0``；零倍率会把趟次与数量折算为零，也不符合回执 Schema 的正数约束，必须与溢出同级
      拒绝——``reason="factor_underflow"``。
    """
    details: dict[str, Any] = {"fromPeriod": src, "toPeriod": dst, "path": list(path)}
    if factor != factor or factor in (float("inf"), float("-inf")):
        raise MetricPolicyError(
            CODE_NON_FINITE_CONFIG_VALUE,
            "周期换算倍率溢出为非有限数（换算参数过大），已拒绝以避免生成带无穷值的结论。",
            details={**details, "reason": "factor_overflow"},
        )
    if factor <= 0:
        raise MetricPolicyError(
            CODE_NON_FINITE_CONFIG_VALUE,
            "周期换算倍率下溢为非正数（换算参数过大），已拒绝以避免把数量折算为零。",
            details={**details, "reason": "factor_underflow"},
        )


def resolve_period_conversion(
    from_unit: str,
    to_unit: str,
    period_conversion: Mapping[str, Any] | None,
    periods_per_year: float | None = None,
    *,
    case_period_unit: str | None = None,
) -> dict[str, Any]:
    """返回把「每 ``from_unit`` 周期」的数量折算为「每 ``to_unit`` 周期」的确定性正倍率及其**实际路径**。

    倍率语义：``factor = 每 to 周期数量 / 每 from 周期数量``（调用方按 ``q * factor`` 使用）。

    - 同周期恒返回 ``{"factor": 1.0, "path": [], "params": [], "source": "same_period"}``；
    - 跨周期只用 ``period_conversion`` 中明确、有限、为正的参数推导；缺参抛
      :class:`MetricPolicyError`（``PERIOD_CONVERSION_MISSING``）并列出缺项，
      **禁止静默按 1**；
    - 多条可用路径倍率不一致时抛 ``PERIOD_CONVERSION_CONFLICT`` 并解释冲突来源；
    - 案例「年度周期数」``periods_per_year`` **只有在案例评估周期确为按日时**才可作为
      「年工作日数」候选（``case_period_unit == "per_day"``）；按年 / 按周 / 按月建案时
      它表示「每年有多少个案例周期」，不得当作日↔年换算参数（否则会出现
      ``periodsPerYear=1`` 被当成 1 天/年、甚至与 ``daysPerYear`` 冲突的静默错算）。
    """
    src = str(from_unit or "")
    dst = str(to_unit or "")
    for unit in (src, dst):
        if unit not in PERIOD_META:
            raise MetricPolicyError(
                CODE_INVALID_PERIOD_UNIT,
                f"未登记的评估周期 '{unit}'（可选：{', '.join(PERIOD_UNITS)}）。",
                details={"periodUnit": unit, "supported": list(PERIOD_UNITS)},
            )
    if src == dst:
        return {"factor": 1.0, "path": [], "params": [], "source": "same_period"}

    params = normalize_period_conversion(period_conversion)
    candidates: list[dict[str, Any]] = []
    missing_all: set[str] = set()

    for path in _simple_period_paths(src, dst):
        required = [_PERIOD_EDGES[edge][0] for edge in path]
        missing = [key for key in required if key not in params]
        if missing:
            missing_all.update(missing)
            continue
        factor = 1.0
        for edge in path:
            key, direction = _PERIOD_EDGES[edge]
            factor *= params[key] if direction == "mul" else 1.0 / params[key]
        _reject_degenerate_conversion_factor(
            factor, src=src, dst=dst, path=[f"{a}->{b}" for a, b in path]
        )
        candidates.append(
            {
                "path": [f"{a}->{b}" for a, b in path],
                "params": required,
                "paramValues": {key: float(params[key]) for key in required},
                "factor": factor,
                "source": "periodConversion",
            }
        )

    # 可选：案例「年度周期数」提供的 日↔年 候选路径。
    # 仅当案例评估周期确为按日时，它才等价于「年工作日数」；其余周期一律不得挪用。
    if (
        str(case_period_unit or "") == "per_day"
        and periods_per_year is not None
        and isinstance(periods_per_year, (int, float))
        and not isinstance(periods_per_year, bool)
    ):
        # 阶段 7A-1 第九次复审：案例「年度周期数」同属周期换算配置，纳入统一数值契约——
        # 超大整数（裸 OverflowError）与 NaN / ±Infinity 一律受控报错，不得静默降级。
        try:
            yearly = float(periods_per_year)
        except OverflowError as exc:
            raise MetricPolicyError(
                CODE_NON_FINITE_CONFIG_VALUE,
                "案例「年度周期数」必须为有限正数（超大整数无法折算为 float，等价于无穷大）。",
                details={"paramKey": "periodsPerYear", "reason": "overflow"},
            ) from exc
        if yearly != yearly or yearly in (float("inf"), float("-inf")):
            raise MetricPolicyError(
                CODE_NON_FINITE_CONFIG_VALUE,
                "案例「年度周期数」必须为有限正数（不得为 NaN 或无穷大）。",
                details={"paramKey": "periodsPerYear", "reason": "non_finite"},
            )
        if yearly > 0:
            if (src, dst) == ("per_day", "per_year"):
                candidates.append(
                    {
                        "path": ["per_day->per_year"],
                        "params": ["periodsPerYear"],
                        "paramValues": {"periodsPerYear": yearly},
                        "factor": yearly,
                        "source": "periodsPerYear",
                    }
                )
            elif (src, dst) == ("per_year", "per_day"):
                yearly_factor = 1.0 / yearly
                _reject_degenerate_conversion_factor(
                    yearly_factor, src=src, dst=dst, path=["per_year->per_day"]
                )
                candidates.append(
                    {
                        "path": ["per_year->per_day"],
                        "params": ["periodsPerYear"],
                        "paramValues": {"periodsPerYear": yearly},
                        "factor": yearly_factor,
                        "source": "periodsPerYear",
                    }
                )

    if not candidates:
        raise MetricPolicyError(
            CODE_PERIOD_CONVERSION_MISSING,
            f"缺少把 {PERIOD_META[src]['name']} 数量折算为 {PERIOD_META[dst]['name']} 的换算参数："
            f"{format_missing_period_keys_zh(sorted(missing_all))}。",
            details={
                "fromPeriod": src,
                "toPeriod": dst,
                "missingKeys": sorted(missing_all),
                "availableKeys": sorted(params),
                "casePeriodUnit": str(case_period_unit or ""),
            },
        )

    reference = candidates[0]["factor"]
    conflicting = [item for item in candidates if abs(item["factor"] - reference) > 1e-9 * max(1.0, abs(reference))]
    if conflicting:
        # 阶段 7A-1 第五次复审规范 1：换算冲突不得写成「缺少参数」，
        # 正文只说明「哪几种设置互相冲突、各自的取值与倍率」，并指导先统一再计算。
        raise MetricPolicyError(
            CODE_PERIOD_CONVERSION_CONFLICT,
            "同一折算存在多条倍率不一致的设置，为避免静默混算已拒绝："
            + "；".join(_describe_conversion_candidate(item) for item in candidates)
            + "。请先统一这些设置（使各路径折算倍率一致）后再计算。",
            details={
                "fromPeriod": src,
                "toPeriod": dst,
                "candidates": candidates,
                "casePeriodUnit": str(case_period_unit or ""),
            },
        )
    chosen = candidates[0]
    return {
        "factor": float(chosen["factor"]),
        "path": list(chosen["path"]),
        "params": list(chosen["params"]),
        "source": str(chosen["source"]),
    }


def resolve_period_conversion_factor(
    from_unit: str,
    to_unit: str,
    period_conversion: Mapping[str, Any] | None,
    periods_per_year: float | None = None,
    *,
    case_period_unit: str | None = None,
) -> float:
    """兼容入口：只返回倍率（路径信息见 :func:`resolve_period_conversion`）。"""
    return float(
        resolve_period_conversion(
            from_unit,
            to_unit,
            period_conversion,
            periods_per_year,
            case_period_unit=case_period_unit,
        )["factor"]
    )


# ---------------------------------------------------------------------------
# 有效物流来源裁决
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EffectiveLogisticsSources:
    """一次计算的有效物流来源裁决结果（全链路 12 个入口共用）。"""

    status: str
    resolved_scope: str | None
    active_physical_flow_types: tuple[str, ...]
    active_sources: dict[str, bool]
    requires_user_choice: bool
    is_legacy_replay: bool
    requested_scopes: dict[str, str | None]
    reason_code: str | None = None
    per_source_flow_counts: dict[str, int] = field(default_factory=dict)

    @property
    def has_physical(self) -> bool:
        return bool(self.active_physical_flow_types)

    @property
    def includes_subjective(self) -> bool:
        return bool(self.active_sources.get(SUBJECTIVE_OPINION))

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "resolvedScope": self.resolved_scope,
            "activePhysicalFlowTypes": list(self.active_physical_flow_types),
            "activeSources": dict(self.active_sources),
            "requiresUserChoice": self.requires_user_choice,
            "isLegacyReplay": self.is_legacy_replay,
            "requestedScopes": dict(self.requested_scopes),
            "reasonCode": self.reason_code,
            "perSourceFlowCounts": dict(self.per_source_flow_counts),
        }


def _iter_flow_records(anchors_or_flows: Any) -> list[Any]:
    if isinstance(anchors_or_flows, Mapping):
        return list(anchors_or_flows.get("materialFlowSpecs", []) or [])
    return list(anchors_or_flows or [])


def _flow_type_of(flow: Any) -> str:
    if isinstance(flow, Mapping):
        return str(flow.get("flowType") or flow.get("flow_type") or "")
    return str(getattr(flow, "flow_type", "") or "")


def _flow_intensity_of(flow: Any) -> float:
    if isinstance(flow, Mapping):
        raw = flow.get("intensity")
        if raw is None:
            raw = flow.get("tripCountPerPeriod", 0.0)
    else:
        raw = getattr(flow, "intensity", None)
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def detect_active_sources(anchors_or_flows: Any) -> tuple[dict[str, bool], dict[str, int]]:
    """按**有效正向需求**判定各来源是否激活（不看距离，避免不可达零距离误判为无需求）。"""
    if isinstance(anchors_or_flows, Mapping):
        # 传入主锚点：按与评价完全一致的强度口径判定（跳过 ≤0 的流线）
        from engine.solvers import metrics as mx  # 延迟导入，避免模块级循环依赖

        flows, _aggregates, _warnings = mx.compute_flow_states(anchors_or_flows, {})
        records: list[Any] = list(flows)
    else:
        records = _iter_flow_records(anchors_or_flows)

    presence = {flow_type: False for flow_type in ALL_FLOW_TYPES}
    counts = {flow_type: 0 for flow_type in ALL_FLOW_TYPES}
    for flow in records:
        flow_type = _flow_type_of(flow)
        if flow_type not in presence:
            continue
        counts[flow_type] += 1
        if _flow_intensity_of(flow) > 0:
            presence[flow_type] = True
    return presence, counts


def _validate_scope(value: str | None, *, level: str) -> str | None:
    if value is None:
        return None
    text = str(value)
    if text not in REQUESTABLE_SCOPES:
        raise MetricPolicyError(
            CODE_INVALID_SCOPE,
            f"{level} 物流来源口径 '{text}' 不合法（可选：{', '.join(REQUESTABLE_SCOPES)}）。",
            details={"level": level, "value": text, "supported": list(REQUESTABLE_SCOPES)},
        )
    return text


def case_overlap_status(case_meta: Mapping[str, Any] | None) -> str:
    """重叠事实唯一落脚点：``case.yaml`` 的 ``prFtOverlapStatus``（缺省 ``unknown``）。"""
    raw = str((case_meta or {}).get("prFtOverlapStatus") or OVERLAP_UNKNOWN)
    if raw not in VALID_OVERLAP_STATUS:
        raise MetricPolicyError(
            CODE_INVALID_SCOPE,
            f"case.yaml 的 prFtOverlapStatus '{raw}' 不合法（可选：{', '.join(VALID_OVERLAP_STATUS)}）。",
            details={"prFtOverlapStatus": raw, "supported": list(VALID_OVERLAP_STATUS)},
        )
    return raw


def case_default_scope(case_meta: Mapping[str, Any] | None) -> str:
    return _validate_scope((case_meta or {}).get("defaultPhysicalFlowScope"), level="案例级") or SCOPE_AUTO


def metric_implied_scope(ranking_metric: str | None) -> str | None:
    """显式单一物理排名指标蕴含的唯一物流来源（``None`` 表示指标不蕴含物理来源）。"""
    metric = str(ranking_metric or "")
    if metric == "tvdActualPr":
        return SCOPE_PR_ONLY
    if metric == "tvdActualFt":
        return SCOPE_FT_ONLY
    if metric == "tvdActualPhysical":
        return SCOPE_PHYSICAL_PR_FT
    return None


def scope_implied_metric(scope: str | None) -> str | None:
    """显式物流来源蕴含的唯一物理排名指标（``None`` 表示该来源不蕴含物理排名指标）。"""
    return {
        SCOPE_PR_ONLY: "tvdActualPr",
        SCOPE_FT_ONLY: "tvdActualFt",
        SCOPE_PHYSICAL_PR_FT: "tvdActualPhysical",
        SCOPE_LEGACY_ALL_SUM: "tvdActualPr",
    }.get(str(scope or ""))


#: 可在**计算前**直接作为选源依据的案例默认排名指标（单源指标）
SINGLE_SOURCE_DEFAULT_METRICS: tuple[str, ...] = ("tvdActualPr", "tvdActualFt")


@dataclass(frozen=True)
class ResolvedEvaluationRequest:
    """计算前解析结果：比较 / HTML 报告 / 寻优预检**唯一**共用的解析出口。

    - ``requested_metric`` / ``requested_scope``：原始请求（审计用，不得被覆盖）；
    - ``metric_request`` / ``scope_request``：解析后的生效排名指标与应传给评价的来源；
    - ``eval_metric``：写入评价口径的排名指标（仅调用级**显式**请求时非空，
      案例默认不写入评价口径，避免同口径治理签认因快照多出排名指标而失效）；
    - ``applied_case_default`` / ``overridden_case_default`` / ``notes``：默认值取舍留痕。
    """

    requested_metric: str
    requested_scope: str | None
    metric_request: str
    scope_request: str | None
    eval_metric: str | None
    case_default_metric: str | None
    applied_case_default: bool
    overridden_case_default: str | None
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "requestedMetric": self.requested_metric,
            "requestedScope": self.requested_scope,
            "metricRequest": self.metric_request,
            "scopeRequest": self.scope_request,
            "evalMetric": self.eval_metric,
            "caseDefaultMetric": self.case_default_metric,
            "appliedCaseDefault": self.applied_case_default,
            "overriddenCaseDefault": self.overridden_case_default,
            "notes": list(self.notes),
        }


def resolve_evaluation_request(
    requested_metric: str | None,
    requested_scope: str | None,
    *,
    case_metas: Sequence[Any] = (),
) -> ResolvedEvaluationRequest:
    """**计算前**解析「排名指标 + 物流来源 + 案例默认排名」的优先级（唯一实现）。

    优先级（显式单源优先于案例默认排名）：

    1. 调用级显式指标与显式来源矛盾 → :data:`CODE_SCOPE_METRIC_MISMATCH`（接口层 422）；
    2. 调用级显式指标 → 指标蕴含的唯一来源即生效来源；
    3. 调用级显式来源 → 排名指标由来源反推；案例默认排名指标与之矛盾时**不得**覆盖显式来源；
    4. 两项都缺省 → 仅当各案例默认排名指标一致且为合法单源指标时，**先据此选源再计算**；
       默认合并指标在案例未确认 PR/FT 互不重叠时不得据此选源（仍需用户选择）；
    5. 跨案例默认值不一致 → 不采用任何默认值（零猜测）。
    """
    metric = str(requested_metric or RANKING_METRIC_AUTO)
    if metric not in PARETO_METRICS:
        raise MetricPolicyError(
            CODE_INVALID_RANKING_METRIC,
            f"未登记的排名指标 '{metric}'。",
            details={"rankingMetric": metric, "supported": list(PARETO_METRICS)},
        )
    scope = _validate_scope(requested_scope, level="调用级")

    defaults = {
        str((_case_meta_of(meta) or {}).get("defaultRankingMetric") or RANKING_METRIC_AUTO)
        for meta in case_metas
    }
    default_metric: str | None = None
    notes: list[str] = []
    if len(defaults) == 1:
        only = next(iter(defaults))
        if only in RANKING_METRICS:
            default_metric = only
    elif len(defaults) > 1:
        notes.append(
            "参比方案所属案例的默认排名指标不一致（"
            + "、".join(sorted(defaults))
            + "）：不采用任何默认值，请显式选择排名指标或物流来源。"
        )

    implied = metric_implied_scope(metric)
    if implied is not None and scope not in (None, SCOPE_AUTO) and scope != implied:
        raise MetricPolicyError(
            CODE_SCOPE_METRIC_MISMATCH,
            f"请求的物流来源 {scope} 与排名指标 {metric}（应使用 {implied}）矛盾，已拦截。",
            details={"requestedScope": scope, "rankingMetric": metric, "impliedScope": implied},
        )

    # 2) 调用级显式指标
    if metric != RANKING_METRIC_AUTO:
        overridden = (
            default_metric
            if default_metric not in (None, RANKING_METRIC_AUTO, metric)
            else None
        )
        if overridden is not None:
            notes.append(
                f"调用级显式排名指标 {metric} 优先于案例默认排名指标 {overridden}。"
            )
        return ResolvedEvaluationRequest(
            requested_metric=metric,
            requested_scope=scope,
            metric_request=metric,
            scope_request=implied if implied is not None else scope,
            eval_metric=metric,
            case_default_metric=default_metric,
            applied_case_default=False,
            overridden_case_default=overridden,
            notes=tuple(notes),
        )

    # 3) 调用级显式来源（单源 / 合并 / 历史复现）
    if scope not in (None, SCOPE_AUTO):
        derived = scope_implied_metric(scope)
        overridden = (
            default_metric
            if default_metric not in (None, RANKING_METRIC_AUTO, derived)
            else None
        )
        if overridden is not None:
            notes.append(
                f"调用级显式物流来源 {scope} 优先于案例默认排名指标 {overridden}："
                f"排名指标按来源取 {derived}。"
            )
        return ResolvedEvaluationRequest(
            requested_metric=metric,
            requested_scope=scope,
            metric_request=derived or RANKING_METRIC_AUTO,
            scope_request=scope,
            eval_metric=None,
            case_default_metric=default_metric,
            applied_case_default=False,
            overridden_case_default=overridden,
            notes=tuple(notes),
        )

    # 4) 两项都缺省：仅合法单源默认指标可作为计算前选源依据
    if default_metric in SINGLE_SOURCE_DEFAULT_METRICS:
        notes.append(
            f"两项均未显式指定：按案例默认排名指标 {default_metric} 先选定物流来源再计算。"
        )
        return ResolvedEvaluationRequest(
            requested_metric=metric,
            requested_scope=scope,
            metric_request=default_metric,
            scope_request=metric_implied_scope(default_metric),
            eval_metric=None,
            case_default_metric=default_metric,
            applied_case_default=True,
            overridden_case_default=None,
            notes=tuple(notes),
        )
    if default_metric == "tvdActualSu":
        notes.append("两项均未显式指定：按案例默认排名指标 tvdActualSu（纯主观，不依赖物理选源）。")
        return ResolvedEvaluationRequest(
            requested_metric=metric,
            requested_scope=scope,
            metric_request="tvdActualSu",
            scope_request=scope,
            eval_metric=None,
            case_default_metric=default_metric,
            applied_case_default=True,
            overridden_case_default=None,
            notes=tuple(notes),
        )
    if default_metric == "tvdActualPhysical":
        confirmed = all(
            case_overlap_status(_case_meta_of(meta)) == OVERLAP_DISJOINT_CONFIRMED
            for meta in case_metas
        )
        if confirmed:
            notes.append("两项均未显式指定：案例已确认 PR/FT 互不重叠，按默认合并指标计算。")
            return ResolvedEvaluationRequest(
                requested_metric=metric,
                requested_scope=scope,
                metric_request="tvdActualPhysical",
                scope_request=SCOPE_PHYSICAL_PR_FT,
                eval_metric=None,
                case_default_metric=default_metric,
                applied_case_default=True,
                overridden_case_default=None,
                notes=tuple(notes),
            )
        notes.append(
            "案例默认排名指标 tvdActualPhysical 需要先确认 PR/FT 互不重叠："
            "未确认前不得据此选源，也不得输出合并排名，仍需用户选择物流统计口径。"
        )

    return ResolvedEvaluationRequest(
        requested_metric=metric,
        requested_scope=scope,
        metric_request=RANKING_METRIC_AUTO,
        scope_request=scope,
        eval_metric=None,
        case_default_metric=default_metric,
        applied_case_default=False,
        overridden_case_default=None,
        notes=tuple(notes),
    )



def resolve_request_scope_for_metric(
    requested_metric: str | None,
    requested_scope: str | None,
) -> str | None:
    """**计算前**解析「排名指标 + 物流来源」请求，返回应传给评价/求解的来源。

    这是比较、HTML 报告、寻优预检与内层求解共用的**唯一**计算前解析过程：

    - 指标 ``tvdActualPr`` / ``tvdActualFt`` / ``tvdActualPhysical`` 蕴含唯一来源，
      因此「只传指标」与「明确选来源」必须得到完全相同的范围、经济指标与推荐；
    - 显式来源与指标矛盾 → :data:`CODE_SCOPE_METRIC_MISMATCH`（含 legacy 复现轨）；
    - 指标 ``tvdActualSu`` 不蕴含物理来源，物理来源歧义不得阻断纯 SU 请求；
    - 指标 ``auto``（或缺省）不改变请求来源。
    """
    metric = str(requested_metric or "auto")
    if metric not in PARETO_METRICS:
        raise MetricPolicyError(
            CODE_INVALID_RANKING_METRIC,
            f"未登记的排名指标 '{metric}'。",
            details={"rankingMetric": metric, "supported": list(PARETO_METRICS)},
        )
    scope = _validate_scope(requested_scope, level="调用级")
    implied = metric_implied_scope(metric)
    if implied is None:
        return scope
    if scope in (None, SCOPE_AUTO):
        return implied
    if scope != implied:
        raise MetricPolicyError(
            CODE_SCOPE_METRIC_MISMATCH,
            f"请求的物流来源 {scope} 与排名指标 {metric}（应使用 {implied}）矛盾，已拦截。",
            details={"requestedScope": scope, "rankingMetric": metric, "impliedScope": implied},
        )
    return implied


def resolve_effective_logistics_sources(
    anchors_or_flows: Any,
    case_meta: Mapping[str, Any] | None,
    *,
    scenario_scope: str | None = None,
    request_scope: str | None = None,
    require_resolved_physical: bool = False,
    ranking_metric: str | None = None,
) -> EffectiveLogisticsSources:
    """裁决本次计算的生效物流来源（调用级 > 情景级 > 案例级；重叠事实只由案例声明）。

    - 显式 ``legacy_all_sum`` → 历史兼容复现（``isLegacyReplay=True``）；
    - 显式 ``pr_only`` / ``ft_only`` → 锁定单源（即便重叠未确认也合法）；
    - 任一层级请求 ``physical_pr_ft``（或排名指标 ``tvdActualPhysical``）但案例未确认
      ``disjoint_confirmed`` → 立即抛 ``SCOPE_CONFLICT_PR_FT_OVERLAP``；
    - ``auto`` → 严格按 v0.2 §2.1 七种组合解析，零猜测；
    - ``require_resolved_physical=True`` 且 PR/FT 未定 → 抛 ``AMBIGUOUS_PR_FT_OVERLAP``。
    """
    case_meta = dict(case_meta or {})
    overlap = case_overlap_status(case_meta)
    case_scope = case_default_scope(case_meta)
    scenario_level = _validate_scope(scenario_scope, level="情景级")
    request_level = _validate_scope(request_scope, level="调用级")

    implied_scope = metric_implied_scope(ranking_metric)
    # 显式单一物理排名指标蕴含唯一来源：只传指标与明确选来源必须等价。
    # 只有**调用级显式请求**与指标矛盾才拦截；案例/情景级默认来源被指标唯一来源覆盖
    # （否则会出现「按 FT 排名、成本却取 PR」的口径错配）。
    if implied_scope is not None and request_level not in (None, SCOPE_AUTO, implied_scope):
        raise MetricPolicyError(
            CODE_SCOPE_METRIC_MISMATCH,
            f"请求的物流来源 {request_level} 与排名指标 {ranking_metric}"
            f"（应使用 {implied_scope}）矛盾，已拦截。",
            details={
                "requestedScope": request_level,
                "rankingMetric": ranking_metric,
                "impliedScope": implied_scope,
                "requestedScopes": {
                    "case": case_scope,
                    "scenario": scenario_level,
                    "request": request_level,
                },
            },
        )

    # 任一层级请求合并但案例未确认互不重叠 → 立即阻断（严禁静默降级）
    requested_merge = any(
        level == SCOPE_PHYSICAL_PR_FT for level in (case_scope, scenario_level, request_level) if level
    )
    if ranking_metric is not None and str(ranking_metric) == "tvdActualPhysical":
        requested_merge = True
    # 指标蕴含单源且调用级未请求合并时，案例/情景级的合并默认被唯一来源覆盖，
    # 单源请求即便重叠未确认也合法。
    if implied_scope in (SCOPE_PR_ONLY, SCOPE_FT_ONLY) and request_level != SCOPE_PHYSICAL_PR_FT:
        requested_merge = False
    if requested_merge and overlap != OVERLAP_DISJOINT_CONFIRMED:
        raise MetricPolicyError(
            CODE_SCOPE_CONFLICT_PR_FT_OVERLAP,
            "案例尚未确认工艺路线与起止趟次互不重叠，禁止按 PR+FT 合并计算；"
            "请显式选择仅 PR / 仅 FT，或在案例设置中确认互不重叠。",
            details={
                "prFtOverlapStatus": overlap,
                "requestedScopes": {
                    "case": case_scope,
                    "scenario": scenario_level,
                    "request": request_level,
                },
                "rankingMetric": ranking_metric,
            },
        )

    # 生效口径：最高优先级的非 auto 值
    effective_requested = SCOPE_AUTO
    for level in (request_level, scenario_level, case_scope):
        if level and level != SCOPE_AUTO:
            effective_requested = level
            break

    if implied_scope is not None:
        effective_requested = implied_scope
    # 纯主观目标不依赖物理来源：物理来源歧义不得阻断它
    if str(ranking_metric or "") == "tvdActualSu":
        require_resolved_physical = False

    presence, counts = detect_active_sources(anchors_or_flows)
    has_pr = presence[PROCESS_ROUTING]
    has_ft = presence[FROM_TO_TRIP]
    has_su = presence[SUBJECTIVE_OPINION]

    requested_scopes = {
        "case": case_scope,
        "scenario": scenario_level,
        "request": request_level,
        "effectiveRequested": effective_requested,
    }

    # 1) 显式历史回归复现
    if effective_requested == SCOPE_LEGACY_ALL_SUM:
        sources = EffectiveLogisticsSources(
            status=STATUS_OK,
            resolved_scope=SCOPE_LEGACY_ALL_SUM,
            active_physical_flow_types=PHYSICAL_FLOW_TYPES,
            active_sources=presence,
            requires_user_choice=False,
            is_legacy_replay=True,
            requested_scopes=requested_scopes,
            reason_code="LEGACY_REPLAY",
            per_source_flow_counts=counts,
        )
        _assert_metric_consistency(sources, ranking_metric)
        return sources

    # 2) 显式单源覆盖（安全收敛）
    if effective_requested in (SCOPE_PR_ONLY, SCOPE_FT_ONLY):
        chosen = PROCESS_ROUTING if effective_requested == SCOPE_PR_ONLY else FROM_TO_TRIP
        if not presence[chosen]:
            sources = EffectiveLogisticsSources(
                status=STATUS_NO_VALID_DATA,
                resolved_scope=None,
                active_physical_flow_types=(),
                active_sources=presence,
                requires_user_choice=False,
                is_legacy_replay=False,
                requested_scopes=requested_scopes,
                reason_code="SELECTED_SOURCE_EMPTY",
                per_source_flow_counts=counts,
            )
        else:
            sources = EffectiveLogisticsSources(
                status=STATUS_OK,
                resolved_scope=effective_requested,
                active_physical_flow_types=(chosen,),
                active_sources=presence,
                requires_user_choice=False,
                is_legacy_replay=False,
                requested_scopes=requested_scopes,
                reason_code="EXPLICIT_SINGLE_SOURCE",
                per_source_flow_counts=counts,
            )
        _assert_metric_consistency(sources, ranking_metric)
        _require_resolved(sources, require_resolved_physical)
        return sources

    # 3) auto：严格按 §2.1 七种组合解析
    if has_pr and has_ft:
        if overlap == OVERLAP_DISJOINT_CONFIRMED:
            sources = EffectiveLogisticsSources(
                status=STATUS_OK,
                resolved_scope=SCOPE_PHYSICAL_PR_FT,
                active_physical_flow_types=PHYSICAL_FLOW_TYPES,
                active_sources=presence,
                requires_user_choice=False,
                is_legacy_replay=False,
                requested_scopes=requested_scopes,
                reason_code="CONFIRMED_DISJOINT_MERGE",
                per_source_flow_counts=counts,
            )
        else:
            sources = EffectiveLogisticsSources(
                status=STATUS_AMBIGUOUS_PR_FT,
                resolved_scope=None,
                active_physical_flow_types=(),
                active_sources=presence,
                requires_user_choice=True,
                is_legacy_replay=False,
                requested_scopes=requested_scopes,
                reason_code="PR_FT_OVERLAP_UNCONFIRMED",
                per_source_flow_counts=counts,
            )
    elif has_pr:
        sources = EffectiveLogisticsSources(
            status=STATUS_OK,
            resolved_scope=SCOPE_PR_ONLY,
            active_physical_flow_types=(PROCESS_ROUTING,),
            active_sources=presence,
            requires_user_choice=False,
            is_legacy_replay=False,
            requested_scopes=requested_scopes,
            reason_code="AUTO_PR_ONLY",
            per_source_flow_counts=counts,
        )
    elif has_ft:
        sources = EffectiveLogisticsSources(
            status=STATUS_OK,
            resolved_scope=SCOPE_FT_ONLY,
            active_physical_flow_types=(FROM_TO_TRIP,),
            active_sources=presence,
            requires_user_choice=False,
            is_legacy_replay=False,
            requested_scopes=requested_scopes,
            reason_code="AUTO_FT_ONLY",
            per_source_flow_counts=counts,
        )
    elif has_su:
        sources = EffectiveLogisticsSources(
            status=STATUS_SUBJECTIVE_ONLY,
            resolved_scope=SCOPE_SUBJECTIVE_ONLY,
            active_physical_flow_types=(),
            active_sources=presence,
            requires_user_choice=False,
            is_legacy_replay=False,
            requested_scopes=requested_scopes,
            reason_code="AUTO_SUBJECTIVE_ONLY",
            per_source_flow_counts=counts,
        )
    else:
        sources = EffectiveLogisticsSources(
            status=STATUS_NO_VALID_DATA,
            resolved_scope=None,
            active_physical_flow_types=(),
            active_sources=presence,
            requires_user_choice=False,
            is_legacy_replay=False,
            requested_scopes=requested_scopes,
            reason_code="NO_POSITIVE_DEMAND",
            per_source_flow_counts=counts,
        )

    _assert_metric_consistency(sources, ranking_metric)
    _require_resolved(sources, require_resolved_physical)
    return sources


def _require_resolved(sources: EffectiveLogisticsSources, require_resolved_physical: bool) -> None:
    if not require_resolved_physical:
        return
    if sources.requires_user_choice:
        raise MetricPolicyError(
            CODE_AMBIGUOUS_PR_FT_OVERLAP,
            "同时存在工艺路线与起止趟次且尚未确认互不重叠：请显式选择仅 PR / 仅 FT，"
            "或在案例设置中确认两者互不重叠后再执行该计算。",
            details=sources.to_dict(),
        )


def _assert_metric_consistency(sources: EffectiveLogisticsSources, ranking_metric: str | None) -> None:
    """同一请求内来源与物理排名指标矛盾或选定来源缺失时拦截。"""
    if ranking_metric is None:
        return
    metric = str(ranking_metric)
    if metric not in PHYSICAL_RANKING_METRICS:
        return
    if sources.is_legacy_replay:
        return
    if sources.resolved_scope is None:
        # 显式选中了空来源（SELECTED_SOURCE_EMPTY）或无有效需求，且请求了物理指标：
        # 绝不放行到后台求解或比较，直接给出精确矛盾/缺失错误码。
        if sources.reason_code == "SELECTED_SOURCE_EMPTY":
            raise MetricPolicyError(
                CODE_SCOPE_METRIC_MISMATCH,
                f"当前所选来源不包含有效需求，无法按 {metric} 执行计算，已拦截。",
                details={"rankingMetric": metric, **sources.to_dict()},
            )
        if sources.reason_code == "NO_POSITIVE_DEMAND":
            raise MetricPolicyError(
                CODE_SCOPE_METRIC_MISMATCH,
                f"当前案例缺少有效物理需求，无法按 {metric} 执行计算，已拦截。",
                details={"rankingMetric": metric, **sources.to_dict()},
            )
        return
    expected = {
        "tvdActualPr": (SCOPE_PR_ONLY,),
        "tvdActualFt": (SCOPE_FT_ONLY,),
        "tvdActualPhysical": (SCOPE_PHYSICAL_PR_FT,),
    }[metric]
    if sources.resolved_scope not in expected:
        raise MetricPolicyError(
            CODE_SCOPE_METRIC_MISMATCH,
            f"有效物流来源为 {sources.resolved_scope}，与所请求的排名指标 {metric} 矛盾，已拦截。",
            details={"resolvedScope": sources.resolved_scope, "rankingMetric": metric},
        )


# ---------------------------------------------------------------------------
# 配置快照与摘要
# ---------------------------------------------------------------------------


def build_effective_config_snapshot(
    case_meta: Mapping[str, Any] | None,
    effective_scope: str | None,
    subjective_mode: str | None,
    is_legacy_replay: bool,
    period_conversions_applied: Sequence[Mapping[str, Any]] = (),
    *,
    requested_scopes: Mapping[str, Any] | None = None,
    active_physical_flow_types: Sequence[str] = (),
    active_sources: Mapping[str, bool] | None = None,
    ranking_metric: str | None = None,
    requested_objective_weights: Mapping[str, Any] | None = None,
    effective_objective_weights: Mapping[str, Any] | None = None,
    effective_objective_mode: str | None = None,
    default_subjective_weight_applied: bool = False,
    call_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """固化本次计算的全部生效配置（可复现、可审计）。

    快照只收录**影响计算结果**的配置；生成时间、请求号与展示文案一律不入快照，
    以保证同配置摘要稳定。原始选择（``requested*``）与最终生效值（``effective*``）分列。
    """
    meta = dict(case_meta or {})
    period_unit = str(meta.get("evaluationPeriod") or "")
    conversion_table = normalize_period_conversion(meta.get("periodConversion"))
    return {
        "policyVersion": POLICY_VERSION,
        "evaluationPeriod": period_unit,
        "periodMeta": PERIOD_META.get(period_unit, {}),
        "periodWorkHours": _as_number(meta.get("periodWorkHours")),
        "periodsPerYear": _as_number(meta.get("periodsPerYear")),
        "targetUtilization": _as_number(meta.get("targetUtilization")),
        "subjectiveMode": str(subjective_mode or meta.get("subjectiveModeDefault") or "normalized"),
        "prFtOverlapStatus": case_overlap_status(meta),
        "periodConversion": conversion_table,
        "periodConversionsApplied": [dict(item) for item in period_conversions_applied],
        "requestedScopes": dict(requested_scopes or {}),
        "effectiveLogisticsScope": effective_scope,
        "activePhysicalFlowTypes": list(active_physical_flow_types),
        "activeSources": dict(active_sources or {}),
        "isLegacyReplay": bool(is_legacy_replay),
        "rankingMetric": ranking_metric,
        "requestedObjectiveWeights": _weights(requested_objective_weights),
        "effectiveObjectiveWeights": _weights(effective_objective_weights),
        "effectiveObjectiveMode": effective_objective_mode,
        "defaultSubjectiveWeightApplied": bool(default_subjective_weight_applied),
        "callOverrides": dict(call_overrides or {}),
    }


def compute_effective_config_sha256(snapshot: Mapping[str, Any]) -> str:
    """稳定键序序列化后计算 SHA-256（键序不影响摘要；不含生成时间/请求号/展示文案）。

    排除仅反映传参写法的 ``requestedScopes`` 及 ``callOverrides`` 中的 ``flowScope`` /
    ``subjectiveMode``（真正生效的 ``effectiveLogisticsScope``、``subjectiveMode``、
    ``activePhysicalFlowTypes``、``activeSources`` 均已纳入哈希）。这样 PR 默认案例下
    「显式传 ``pr_only``」与「省略由默认解析为 ``pr_only``」同判同哈希；快照本身仍完整
    保留原始调用参数供审计。
    """
    normalized: dict[str, Any] = {}
    for key, value in snapshot.items():
        if key == "requestedScopes":
            continue
        if key == "callOverrides" and isinstance(value, Mapping):
            filtered = {
                ok: ov
                for ok, ov in value.items()
                if ok not in ("flowScope", "subjectiveMode")
            }
            normalized[key] = filtered
            continue
        normalized[key] = value
    try:
        # 阶段 7A-1 复审（针对第七轮返修）规格 3：默认序列化会把 NaN / Infinity 写成**非标准** JSON
        # （``Infinity`` / ``NaN``），既破坏回执 Schema 合法性，也让配置摘要不可复现。
        payload = json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except ValueError as exc:
        raise MetricPolicyError(
            CODE_NON_FINITE_CONFIG_VALUE,
            "生效配置含非有限数（NaN 或无穷大），无法生成可复现的配置摘要。",
            details={"reason": str(exc)},
        ) from exc
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        # 阶段 7A-1 第八次复审规格 1（同类加固）：超大整数（如 10**10000）无法折算为 float，
        # 等价于无穷大；按本函数既有容错契约返回 None，不得抛裸 OverflowError 中断快照构造。
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _weights(raw: Mapping[str, Any] | None) -> dict[str, float]:
    """共享权重解析入口：数值权重必须为**有限数**，非有限值一律阻断（不得静默丢弃）。

    阶段 7A-1 复审（针对第七轮返修）规格 3：``NaN`` / ``±Infinity`` 若被静默丢弃，会让「请求权重」与
    「生效权重」不一致却仍生成快照与摘要，破坏复现；这里统一抛
    :data:`CODE_NON_FINITE_CONFIG_VALUE`。非数值键保持既有忽略行为（向后兼容）。

    阶段 7A-1 第八次复审规格 1：超大整数（如 ``10**10000``）在 ``float(value)`` 时会抛**裸**
    ``OverflowError``，与 NaN / 无穷大同属「非有限权重」，必须同样映射为
    :data:`CODE_NON_FINITE_CONFIG_VALUE`，不得让未受控异常逃逸出共享入口。
    """
    result: dict[str, float] = {}
    for key, value in dict(raw or {}).items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        try:
            number = float(value)
        except OverflowError as exc:
            raise MetricPolicyError(
                CODE_NON_FINITE_CONFIG_VALUE,
                f"目标权重 {key} 必须为有限数（超大整数无法折算为 float，等价于无穷大）。",
                details={"weightKey": str(key), "reason": "overflow"},
            ) from exc
        if number != number or number in (float("inf"), float("-inf")):
            raise MetricPolicyError(
                CODE_NON_FINITE_CONFIG_VALUE,
                f"目标权重 {key} 必须为有限数（不得为 NaN 或无穷大）：{value}",
                details={"weightKey": str(key)},
            )
        result[str(key)] = number
    return result


# ---------------------------------------------------------------------------
# 排名策略（比较入口统一调用）
# ---------------------------------------------------------------------------


def metric_unit_for(metric_key: str | None, period_unit: str | None) -> str | None:
    """返回排名指标的单位（物理距离按周期单位，主观评分为「权重·米」）。"""
    if not metric_key:
        return None
    if metric_key == "tvdActualSu":
        return SUBJECTIVE_UNIT
    if metric_key in ("tvdActualPr", "tvdActualFt", "tvdActualPhysical"):
        try:
            return period_meta(period_unit)["distanceUnit"]
        except MetricPolicyError:
            return None
    if metric_key == "objectiveScore":
        return "综合目标分"
    return None


def _result_metric_summary(result: Any) -> dict[str, Any]:
    receipt = getattr(result, "receipt", None) or {}
    summary = receipt.get("metricSummary") if isinstance(receipt, Mapping) else None
    return dict(summary) if isinstance(summary, Mapping) else {}


def _result_config_snapshot(result: Any) -> dict[str, Any]:
    receipt = getattr(result, "receipt", None) or {}
    snapshot = receipt.get("configSnapshot") if isinstance(receipt, Mapping) else None
    return dict(snapshot) if isinstance(snapshot, Mapping) else {}


def _case_meta_of(item: Any) -> dict[str, Any]:
    if item is None:
        return {}
    meta = getattr(item, "case_meta", None)
    if isinstance(meta, Mapping):
        return dict(meta)
    if isinstance(item, Mapping):
        return dict(item)
    return {}


def _scenario_id_of(result: Any) -> str:
    return str(getattr(result, "scenario_id", "") or (getattr(result, "receipt", {}) or {}).get("scenarioId", ""))


def _business_metric_value(summary: Mapping[str, Any], metric_key: str) -> tuple[bool, float | None]:
    """读取权威「业务可用值」对象 ``metricSummary.businessMetrics``。

    阶段 7A-1 第五次复审规格 3：原始 ``metrics`` 保留部分结果仅为兼容既有 Schema，
    不可用（断路 / 换算缺失 / 口径未定）时业务值必须为 ``None``；返回 ``(是否提供, 值)``。
    """
    business = summary.get("businessMetrics") if isinstance(summary, Mapping) else None
    if not isinstance(business, Mapping) or metric_key not in business:
        return False, None
    value = business.get(metric_key)
    if value is None:
        return True, None
    try:
        return True, float(value)
    except (TypeError, ValueError):
        return True, None


def _single_metric_value(metrics: Mapping[str, Any], summary: Mapping[str, Any], metric_key: str) -> float | None:
    """统一指标取值：业务可用值优先，缺失该对象时才回退原始 ``metrics``（真实零值保留）。"""
    provided, value = _business_metric_value(summary, metric_key)
    if provided:
        return value
    raw = metrics.get(metric_key)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def extract_metric_value(row_or_result: Any, metric_key: str) -> float | None:
    """从评价结果或对比行中统一提取指标值（含合并物理总距 ``tvdActualPhysical``）。

    ``tvdActualPhysical`` 仅在已确认 PR/FT 互不重叠（或显式历史复现轨）时成立；
    其他口径返回 ``None``，防止把并不存在的合并口径展示为数值。

    阶段 7A-1 第五次复审规格 3：指标**不可用**（业务值为 ``None``）时一律返回 ``None``，
    不得让部分结果进入排名、改善百分比或命令行展示。
    """
    if isinstance(row_or_result, Mapping):
        metrics = row_or_result.get("metrics") or {}
        summary = row_or_result.get("metricSummary") or {}
    else:
        receipt = (getattr(row_or_result, "receipt", {}) or {})
        metrics = receipt.get("metrics") or {}
        summary = _result_metric_summary(row_or_result)
    if metric_key == "tvdActualPhysical":
        scope = str(summary.get("resolvedScope") or "")
        if scope not in (SCOPE_PHYSICAL_PR_FT, SCOPE_LEGACY_ALL_SUM):
            return None
        pr = _single_metric_value(metrics, summary, "tvdActualPr")
        ft = _single_metric_value(metrics, summary, "tvdActualFt")
        if pr is None or ft is None:
            return None
        return float(pr) + float(ft)
    return _single_metric_value(metrics, summary, metric_key)


def _metric_value(result: Any, metric_key: str) -> float | None:
    return extract_metric_value(result, metric_key)


def resolve_ranking_policy(
    scenario_results: Sequence[Any],
    case_packages_or_metas: Sequence[Any] = (),
    *,
    requested_metric: str = RANKING_METRIC_AUTO,
    requested_scope: str | None = None,
) -> dict[str, Any]:
    """统一排名策略：选指标、判资格、判可比、并列最优（v0.2 §2.1 七种组合）。

    - 逐个读取各方案所属案例包的实际周期与生效来源（禁止统一合并元数据覆盖）；
    - 无有效数据 / 无合格方案 → 空推荐数组并说明原因；
    - 合格方案最小值为参照，绝对差 ≤ ``1e-6`` 全部并列推荐并返回 ``isTie``；
    - 周期或物理范围不一致 → ``comparabilityStatus="incompatible_period_or_scope"``，
      不推荐且差值/节约/回收期不可用。
    """
    results = list(scenario_results)
    metas = list(case_packages_or_metas)
    metric_request = str(requested_metric or RANKING_METRIC_AUTO)
    if metric_request not in RANKING_METRICS:
        raise MetricPolicyError(
            CODE_INVALID_RANKING_METRIC,
            f"排名指标 '{metric_request}' 不合法（可选：{', '.join(RANKING_METRICS)}）。",
            details={"rankingMetric": metric_request, "supported": list(RANKING_METRICS)},
        )
    scope_request = _validate_scope(requested_scope, level="调用级")

    descriptors: list[dict[str, Any]] = []
    for index, result in enumerate(results):
        meta = _case_meta_of(metas[index]) if index < len(metas) else {}
        summary = _result_metric_summary(result)
        snapshot = _result_config_snapshot(result)
        period_unit = str(
            snapshot.get("evaluationPeriod") or meta.get("evaluationPeriod") or ""
        )
        descriptors.append(
            {
                "scenarioId": _scenario_id_of(result),
                "periodUnit": period_unit,
                "resolvedScope": summary.get("resolvedScope"),
                "physicalAggregateStatus": summary.get("physicalAggregateStatus"),
                "requiresUserChoice": bool(summary.get("requiresUserChoice")),
                "isLegacyReplay": bool(summary.get("isLegacyReplay") or snapshot.get("isLegacyReplay")),
                "hasPeriodConversionError": bool(summary.get("hasPeriodConversionError")),
                # 阶段 7A-1 第五次复审规范 1：冲突与缺参必须分开表述
                "hasPeriodConversionConflict": any(
                    str(err.get("errorCode") or "") == CODE_PERIOD_CONVERSION_CONFLICT
                    for err in (summary.get("periodConversionErrors") or [])
                    if isinstance(err, Mapping)
                ),
                # 阶段 7A-1 第七次复审规格 1：换算错误按指标分组归属，供依赖范围门禁使用
                "periodConversionErrorScopes": conversion_error_scopes(
                    summary.get("periodConversionErrors"),
                    has_error=bool(summary.get("hasPeriodConversionError")),
                ),
                "unreachableInActiveScope": list(summary.get("unreachableInActiveScope") or []),
                "unreachableByCategory": {
                    str(key): list(value)
                    for key, value in (summary.get("unreachableByCategory") or {}).items()
                },
                "metricAvailability": dict(summary.get("metricAvailability") or {}),
                "hardGateViolations": sum(
                    1 for v in getattr(result, "violations", []) if str(getattr(v, "severity", "")) == "hard_gate"
                ),
                "caseDefaultRankingMetric": str(meta.get("defaultRankingMetric") or RANKING_METRIC_AUTO),
            }
        )

    # 逐方案机器口径值仅供结构化回执与报表审计明细使用（``scenarioPeriods`` / ``scenarioScopes``）
    periods = {item["scenarioId"]: item["periodUnit"] for item in descriptors}
    scopes = {item["scenarioId"]: item["resolvedScope"] for item in descriptors}

    # --- 可比性：周期与生效物理范围必须全组一致 ---
    # 阶段 7A-1 第五次复审规范 2：正文只给业务结论与统一指引，
    # 逐方案的机器口径值（scenarioId=pr_only 等）由报表审计明细与结构化回执承载。
    incomparable_reasons: list[str] = []
    distinct_periods = sorted({item["periodUnit"] for item in descriptors})
    if len(distinct_periods) > 1:
        incomparable_reasons.append("参比方案的评估周期不一致，请统一周期后再比较。")
    distinct_scopes = sorted({str(item["resolvedScope"]) for item in descriptors})
    if len(distinct_scopes) > 1:
        incomparable_reasons.append("参比方案的有效物流来源口径不一致，请统一统计口径后再比较。")
    comparability_status = "incompatible_period_or_scope" if incomparable_reasons else "comparable"

    # --- 选指标 ---
    requires_user_choice = any(item["requiresUserChoice"] for item in descriptors)
    case_defaults = {item["caseDefaultRankingMetric"] for item in descriptors}
    effective_request = metric_request
    applied_case_default = False
    if effective_request == RANKING_METRIC_AUTO and len(case_defaults) == 1:
        only = next(iter(case_defaults))
        if only in RANKING_METRICS and only != RANKING_METRIC_AUTO:
            # 案例默认排名指标只在**与实际生效来源一致**时才可采用：
            # 否则会重现「按 FT 排名、成本却取 PR」的口径错配。
            implied_default = metric_implied_scope(only)
            if implied_default is None:
                consistent = True
            elif requires_user_choice:
                consistent = False
            else:
                consistent = all(
                    str(item["resolvedScope"] or "") == implied_default for item in descriptors
                )
            if consistent:
                effective_request = only
                applied_case_default = True

    all_legacy = bool(descriptors) and all(item["isLegacyReplay"] for item in descriptors)
    no_valid_data = bool(descriptors) and all(
        str(item["physicalAggregateStatus"]) in ("no_valid_data", "") for item in descriptors
    )

    active_metric_key: str | None
    if effective_request != RANKING_METRIC_AUTO:
        active_metric_key = effective_request
    elif all_legacy:
        # 历史兼容复现轨：沿用 pre-7A 的 tvdActualPr 排名口径
        active_metric_key = "tvdActualPr"
    elif requires_user_choice:
        active_metric_key = None
    elif not descriptors:
        active_metric_key = None
    else:
        scope_values = {str(item["resolvedScope"]) for item in descriptors}
        if len(scope_values) != 1:
            active_metric_key = None
        else:
            scope = next(iter(scope_values))
            active_metric_key = {
                SCOPE_PR_ONLY: "tvdActualPr",
                SCOPE_FT_ONLY: "tvdActualFt",
                SCOPE_PHYSICAL_PR_FT: "tvdActualPhysical",
                SCOPE_SUBJECTIVE_ONLY: "tvdActualSu",
                SCOPE_LEGACY_ALL_SUM: "tvdActualPr",
            }.get(scope)
            if active_metric_key is None and no_valid_data:
                active_metric_key = None

    # 物理来源仍需用户选择时，不得用任何物理排名指标给出推荐 / 合计 / 经济结论
    if requires_user_choice and active_metric_key in PHYSICAL_RANKING_METRICS:
        active_metric_key = None

    # --- 资格门禁 ---
    eligibility: dict[str, dict[str, Any]] = {}
    for item, result in zip(descriptors, results):
        reasons: list[str] = []
        if item["hardGateViolations"] > 0:
            reasons.append(f"存在 {item['hardGateViolations']} 项硬性安全违约。")
        # 「当前有效目标依赖的流线」与「物理统计集合」分开：
        # 主观关系断路只阻断依赖该主观关系的目标，不得计作物理车次、也不得阻断物理排名。
        dependent = METRIC_DEPENDENT_CATEGORIES.get(str(active_metric_key or ""), ("PR", "FT"))
        by_category = item["unreachableByCategory"]
        if by_category:
            metric_unreachable = [
                flow for category in dependent for flow in by_category.get(category, [])
            ]
        else:
            metric_unreachable = list(item["unreachableInActiveScope"])
        # 阶段 7A-1 第七次复审规格 1：换算错误只按**生效排名指标所依赖的类别**阻断排名；
        # 无关口径的换算异常不得连坐（v0.2.1 §2.1 / §2.5 / AC-11）。归属未知的历史回执
        # （只有布尔标记或条目缺 flowCategory）保守视为影响全部类别，不得放宽既有阻断。
        conversion_scopes = item["periodConversionErrorScopes"]
        if active_metric_key is None:
            blocking_scopes = list(conversion_scopes)
        else:
            blocking_scopes = [
                scope
                for scope in conversion_scopes
                if scope[0] == UNKNOWN_CONVERSION_CATEGORY or scope[0] in dependent
            ]
        if blocking_scopes:
            has_conflict = any(is_conflict for _category, is_conflict in blocking_scopes) or (
                any(
                    category == UNKNOWN_CONVERSION_CATEGORY
                    for category, _is_conflict in blocking_scopes
                )
                and bool(item.get("hasPeriodConversionConflict"))
            )
            reasons.append(
                "存在跨周期换算设置冲突，指标口径不完整。"
                if has_conflict
                else "存在跨周期换算缺失，指标口径不完整。"
            )
        if active_metric_key is None:
            if item["unreachableInActiveScope"]:
                reasons.append(
                    f"有效统计范围内存在 {len(item['unreachableInActiveScope'])} 条不可达流线。"
                )
            if item["requiresUserChoice"]:
                reasons.append("工艺路线与起止趟次重叠未确认，待选择物流统计口径。")
            elif str(item["physicalAggregateStatus"]) == "no_valid_data":
                reasons.append("无有效物流数据。")
            else:
                reasons.append("本次比较未确定有效排名指标。")
        else:
            availability = item["metricAvailability"].get(active_metric_key)
            if isinstance(availability, Mapping) and not bool(availability.get("available", True)):
                reasons.append(str(availability.get("reason") or f"指标 {active_metric_key} 不可用。"))
            elif metric_unreachable:
                reasons.append(
                    f"当前排名指标 {active_metric_key} 依赖的流线中存在 "
                    f"{len(metric_unreachable)} 条不可达流线。"
                )
            elif _metric_value(result, active_metric_key) is None:
                reasons.append(f"指标 {active_metric_key} 不可用。")
        if comparability_status != "comparable":
            reasons.append("参比方案周期或统计口径不可比。")
        eligibility[item["scenarioId"]] = {
            "isEligibleForRanking": not reasons,
            "ineligibleReasons": reasons,
        }

    # --- 推荐与平局 ---
    recommended: list[str] = []
    is_tie = False
    no_recommendation_reason: str | None = None
    eligible_values: dict[str, float] = {}
    if active_metric_key is not None and comparability_status == "comparable":
        for item, result in zip(descriptors, results):
            sid = item["scenarioId"]
            if not eligibility[sid]["isEligibleForRanking"]:
                continue
            value = _metric_value(result, active_metric_key)
            if value is None:
                continue
            eligible_values[sid] = value
        if eligible_values:
            best = min(eligible_values.values())
            recommended = [
                sid
                for sid, value in eligible_values.items()
                if abs(value - best) <= TIE_TOLERANCE
            ]
            is_tie = len(recommended) > 1
        else:
            no_recommendation_reason = "无满足排名资格的方案。"
    else:
        if comparability_status != "comparable":
            no_recommendation_reason = "参比方案周期或统计口径不可比，暂停自动排名。"
        elif requires_user_choice:
            no_recommendation_reason = "工艺路线与起止趟次重叠未确认，待选择物流统计口径。"
        elif no_valid_data:
            no_recommendation_reason = "全部参比方案均无有效物流数据。"
        else:
            no_recommendation_reason = "本次比较未确定有效排名指标。"

    # --- 多口径排名百分比（保留 compareRankPrPct 兼容） ---
    compare_rank_pct_by_metric: dict[str, dict[str, float | None]] = {}
    for metric_key in ("tvdActualPr", "tvdActualFt", "tvdActualSu", "tvdActualPhysical"):
        values: dict[str, float] = {}
        for item, result in zip(descriptors, results):
            sid = item["scenarioId"]
            if not eligibility[sid]["isEligibleForRanking"]:
                continue
            value = _metric_value(result, metric_key)
            if value is None or value <= 0:
                continue
            values[sid] = value
        if not values:
            compare_rank_pct_by_metric[metric_key] = {}
            continue
        best = min(values.values())
        compare_rank_pct_by_metric[metric_key] = {
            sid: (best / value * 100.0 if value > 0 else None) for sid, value in values.items()
        }

    return {
        "policyVersion": POLICY_VERSION,
        "requestedMetric": metric_request,
        "requestedScope": scope_request,
        "activeMetricKey": active_metric_key,
        "metricUnit": metric_unit_for(active_metric_key, distinct_periods[0] if distinct_periods else None),
        "comparabilityStatus": comparability_status,
        "incomparableReasons": incomparable_reasons,
        "requiresUserChoice": requires_user_choice,
        "caseDefaultRankingMetrics": sorted(case_defaults),
        "appliedCaseDefault": applied_case_default,
        "recommendedScenarioIds": recommended,
        "isTie": is_tie,
        "noRecommendationReason": no_recommendation_reason,
        "eligibility": eligibility,
        "compareRankPctByMetric": compare_rank_pct_by_metric,
        "compareRankPrPct": dict(compare_rank_pct_by_metric.get("tvdActualPr") or {}),
        "scenarioPeriods": periods,
        "scenarioScopes": scopes,
        "isLegacyReplay": all_legacy,
    }


# ---------------------------------------------------------------------------
# 寻优目标分解与 Pareto 透传
# ---------------------------------------------------------------------------

OBJECTIVE_MODE_PHYSICAL_ONLY = "physical_only"
OBJECTIVE_MODE_MIXED = "mixed"
OBJECTIVE_MODE_SUBJECTIVE_ONLY = "subjective_only"
OBJECTIVE_MODE_LEGACY_ALL_SUM = "legacy_all_sum"
#: 仅含不产生正向得分的 X 级意见、且无有效物理来源：不得凭空生成有效主观目标
OBJECTIVE_MODE_NO_VALID_DATA = "no_valid_data"

#: 纯主观案例未设置主观权重时自动采用的有效权重
DEFAULT_SUBJECTIVE_WEIGHT = 1.0


@dataclass(frozen=True)
class ObjectivePolicy:
    """一次寻优的生效目标与权重（代理目标、模型系数、启发式评分、权威复核共用）。"""

    mode: str
    physical_weight: float
    subjective_weight: float
    handling_hours_weight: float
    crossings_weight: float
    relocation_penalty_weight: float
    default_subjective_weight_applied: bool
    requested_weights: dict[str, float]
    is_legacy_replay: bool

    def effective_weights(self) -> dict[str, float]:
        return {
            "tvdActual": self.physical_weight,
            "subjectivePreference": self.subjective_weight,
            "handlingHours": self.handling_hours_weight,
            "crossings": self.crossings_weight,
            "relocationPenalty": self.relocation_penalty_weight,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "effectiveObjectiveMode": self.mode,
            "effectiveWeights": self.effective_weights(),
            "requestedWeights": dict(self.requested_weights),
            "defaultSubjectiveWeightApplied": self.default_subjective_weight_applied,
            "isLegacyReplay": self.is_legacy_replay,
        }


def objective_needs_physical_source(requested_weights: Mapping[str, Any] | None) -> bool:
    """生效目标是否依赖物理来源（预检与内层求解共用同一判定）。"""
    return resolve_effective_objective(requested_weights).needs_physical_source


def objective_requests_subjective(requested_weights: Mapping[str, Any] | None) -> bool:
    """是否显式请求了主观偏好权重（纯 SU 目标不依赖物理选源）。"""
    return resolve_effective_objective(requested_weights).requests_subjective


@dataclass(frozen=True)
class EffectiveObjective:
    """一次解析的**生效目标**及其依赖（预检 / 执行 / 资格判断共用同一份）。

    阶段 7A-1 第三次复审规范建议 2：目标权重判断原先在接口预检、Pareto 外层与
    ``metric_policy`` 三处各自解释；现统一由本结构给出，避免同一请求在不同入口
    得出不同结论。
    """

    requested_weights: dict[str, float]
    needs_physical_source: bool
    requests_subjective: bool

    @property
    def is_pure_subjective(self) -> bool:
        """纯主观目标：不依赖物理选源（物理来源歧义不得阻断）。"""
        return self.requests_subjective and not self.needs_physical_source

    def to_dict(self) -> dict[str, Any]:
        return {
            "requestedWeights": dict(self.requested_weights),
            "needsPhysicalSource": self.needs_physical_source,
            "requestsSubjective": self.requests_subjective,
            "isPureSubjective": self.is_pure_subjective,
        }


def resolve_effective_objective(
    requested_weights: Mapping[str, Any] | None,
) -> EffectiveObjective:
    """解析生效目标及其依赖（**唯一**入口）。"""
    requested = _weights(requested_weights)
    return EffectiveObjective(
        requested_weights=dict(requested),
        needs_physical_source=any(
            float(requested.get(key, 0.0) or 0.0) > 0
            for key in ("tvdActual", "handlingHours", "crossings")
        ),
        requests_subjective=float(requested.get("subjectivePreference", 0.0) or 0.0) > 0,
    )


def resolve_objective_policy(
    *,
    resolved_scope: str | None,
    active_physical_flow_types: Sequence[str] = (),
    requested_weights: Mapping[str, Any] | None = None,
    is_legacy_replay: bool = False,
    subjective_available: bool = False,
    sources_reason_code: str | None = None,
    requested_scope: str | None = None,
) -> ObjectivePolicy:
    """统一目标分解：物理距离项只算选定来源，``subjectivePreference`` 只作用 SU。

    - 显式选中了空物理来源（如 ``ft_only`` 但无 FT 数据）且未显式请求纯主观目标时，
      **绝不**静默切换为主观目标，直接返回 ``no_valid_data``；
    - 仅案例本身为纯主观（``resolved_scope == "subjective_only"``）且未设 ``subjectivePreference``
      或为 0，或用户显式请求纯主观权重时，才启用主观目标与默认权重 ``1.0``；
    - ``legacy_all_sum`` 复现旧 ``PR+FT+SU`` 混加公式并标明历史口径。
    """
    requested = _weights(requested_weights)
    physical = float(requested.get("tvdActual", 0.0) or 0.0)
    subjective = float(requested.get("subjectivePreference", 0.0) or 0.0)
    handling = float(requested.get("handlingHours", 0.0) or 0.0)
    crossings = float(requested.get("crossings", 0.0) or 0.0)
    relocation = float(requested.get("relocationPenalty", 0.0) or 0.0)

    if is_legacy_replay:
        # 历史兼容：旧公式把 PR+FT+SU 合并计入同一 tvdActual 权重
        legacy_subjective = subjective if subjective > 0 else physical
        return ObjectivePolicy(
            mode=OBJECTIVE_MODE_LEGACY_ALL_SUM,
            physical_weight=physical,
            subjective_weight=legacy_subjective,
            handling_hours_weight=handling,
            crossings_weight=crossings,
            relocation_penalty_weight=relocation,
            default_subjective_weight_applied=False,
            requested_weights=requested,
            is_legacy_replay=True,
        )

    explicit_physical_requested = any(w > 0 for w in (physical, handling, crossings))
    pure_subjective_requested = subjective > 0 and not explicit_physical_requested
    selected_empty_physical = (
        sources_reason_code == "SELECTED_SOURCE_EMPTY"
        or (
            requested_scope in (SCOPE_PR_ONLY, SCOPE_FT_ONLY, SCOPE_PHYSICAL_PR_FT)
            and not active_physical_flow_types
        )
    )

    # 阶段 7A-1 第二次复审第 7 项：物理项只按**生效口径**加权——
    # 生效口径为纯主观（``subjective_only``）时不得因「物理来源存在」而把目标标为 mixed。
    has_physical = bool(active_physical_flow_types) and resolved_scope != SCOPE_SUBJECTIVE_ONLY
    default_applied = False
    if not has_physical and not subjective_available:
        # 仅含不产生正向得分的 X 级意见或无任何有效数据：不得凭空生成有效主观目标
        return ObjectivePolicy(
            mode=OBJECTIVE_MODE_NO_VALID_DATA,
            physical_weight=0.0,
            subjective_weight=0.0,
            handling_hours_weight=0.0,
            crossings_weight=0.0,
            relocation_penalty_weight=relocation,
            default_subjective_weight_applied=False,
            requested_weights=requested,
            is_legacy_replay=False,
        )
    if not has_physical:
        # 第四次复审规格 2：仅当**显式选中了空物理来源**且未显式请求纯主观目标时，
        # 才拒绝静默切换成 subjective_only（返回 no_valid_data）；
        # 若案例本身确实是纯主观（非显式选空物理来源），则按 AC-02 自动启用主观目标与默认权重 1.0。
        if not pure_subjective_requested and selected_empty_physical:
            return ObjectivePolicy(
                mode=OBJECTIVE_MODE_NO_VALID_DATA,
                physical_weight=0.0,
                subjective_weight=0.0,
                handling_hours_weight=0.0,
                crossings_weight=0.0,
                relocation_penalty_weight=relocation,
                default_subjective_weight_applied=False,
                requested_weights=requested,
                is_legacy_replay=False,
            )
        if subjective <= 0:
            subjective = DEFAULT_SUBJECTIVE_WEIGHT
            default_applied = True
        return ObjectivePolicy(
            mode=OBJECTIVE_MODE_SUBJECTIVE_ONLY,
            physical_weight=0.0,
            subjective_weight=subjective,
            handling_hours_weight=0.0,
            crossings_weight=0.0,
            relocation_penalty_weight=relocation,
            default_subjective_weight_applied=default_applied,
            requested_weights=requested,
            is_legacy_replay=False,
        )

    mode = OBJECTIVE_MODE_MIXED if (subjective > 0 and subjective_available) else OBJECTIVE_MODE_PHYSICAL_ONLY
    return ObjectivePolicy(
        mode=mode,
        physical_weight=physical,
        subjective_weight=subjective if subjective_available else 0.0,
        handling_hours_weight=handling,
        crossings_weight=crossings,
        relocation_penalty_weight=relocation,
        default_subjective_weight_applied=False,
        requested_weights=requested,
        is_legacy_replay=False,
    )


def build_objective_breakdown(
    *,
    physical_tvd: float,
    subjective_tvd: float,
    handling_hours: float,
    crossings: float,
    relocation_penalty: float,
    policy: ObjectivePolicy,
    period_unit: str | None = None,
) -> dict[str, Any]:
    """输出混合目标分项：``rawValue`` / ``unit`` / ``weight`` / ``weightedContribution`` /
    ``sharePct`` / 中文 ``scaleNotice``；总分为综合目标分且**不除零**。"""
    physical_unit = metric_unit_for("tvdActualPhysical", period_unit) or "m/周期"
    items = [
        ("physicalDistance", float(physical_tvd), physical_unit, policy.physical_weight),
        ("subjectivePreference", float(subjective_tvd), SUBJECTIVE_UNIT, policy.subjective_weight),
        ("handlingHours", float(handling_hours), metric_unit_for(None, None) or "h/周期", policy.handling_hours_weight),
        ("crossings", float(crossings), "次", policy.crossings_weight),
        ("relocationPenalty", float(relocation_penalty), "元", policy.relocation_penalty_weight),
    ]
    weighted = {name: value * weight for name, value, _unit, weight in items}
    total = sum(weighted.values())
    breakdown: list[dict[str, Any]] = []
    for name, value, unit, weight in items:
        contribution = weighted[name]
        share = (abs(contribution) / abs(total) * 100.0) if abs(total) > 0 else None
        breakdown.append(
            {
                "term": name,
                "rawValue": value,
                "unit": unit,
                "weight": weight,
                "weightedContribution": contribution,
                "sharePct": share,
            }
        )
    return {
        "policyVersion": POLICY_VERSION,
        "effectiveObjectiveMode": policy.mode,
        "defaultSubjectiveWeightApplied": policy.default_subjective_weight_applied,
        "isLegacyReplay": policy.is_legacy_replay,
        "terms": breakdown,
        "totalScore": total,
        "scaleNotice": (
            "物理搬运距离（米/周期）与主观关系评分（权重·米）数值尺度不同，"
            "权重不等于 1:1 可比，请结合分项占比判断。"
        ),
    }


def pareto_precheck_weights(
    solver_opt: Mapping[str, Any], pareto_metric: str | None
) -> dict[str, Any]:
    """Pareto 预检与后台求解共用的生效权重映射（规范建议 2：单一真相源）。"""
    if pareto_metric in ("tvdActualPr", "tvdActualFt", "tvdActualPhysical"):
        return {"tvdActual": 1.0}
    if pareto_metric == "tvdActualSu":
        return {"subjectivePreference": 1.0}
    return dict((solver_opt or {}).get("objectiveWeights") or {})


def resolve_pareto_metric(
    requested_metric: str,
    sources: EffectiveLogisticsSources,
    requested_weights: Mapping[str, Any] | None = None,
) -> str:
    """把 ``auto`` 解析为具体 Pareto 指标；``ambiguous_pr_ft``、缺源或未确认合并一律阻断。

    阶段 7A-1 第四次复审规范 2 & 规格 6：预检与后台执行共用同一套判定；
    显式请求 ``tvdActualPr`` / ``tvdActualFt`` / ``tvdActualPhysical`` 时必须验证所需来源确实存在。
    """
    metric = str(requested_metric or RANKING_METRIC_AUTO)
    if metric not in PARETO_METRICS:
        raise MetricPolicyError(
            CODE_INVALID_RANKING_METRIC,
            f"Pareto 指标 '{metric}' 不合法（可选：{', '.join(PARETO_METRICS)}）。",
            details={"paretoMetric": metric, "supported": list(PARETO_METRICS)},
        )
    objective = resolve_effective_objective(requested_weights)
    if objective.is_pure_subjective and metric in (RANKING_METRIC_AUTO, "tvdActualSu", "objectiveScore"):
        # 纯主观目标不依赖物理来源：物理来源歧义不得阻断它（与预检同判）
        if metric == RANKING_METRIC_AUTO:
            return "tvdActualSu"
        return metric
    if metric == "tvdActualSu":
        # 纯主观指标本身不依赖物理来源：物理来源歧义不得阻断它
        return metric
    if sources.requires_user_choice:
        raise MetricPolicyError(
            CODE_AMBIGUOUS_PR_FT_OVERLAP,
            "同时存在工艺路线与起止趟次且尚未确认互不重叠：请显式选择仅 PR / 仅 FT，"
            "或在案例设置中确认两者互不重叠后再执行 Pareto 扫描。",
            details=sources.to_dict(),
        )
    if metric == RANKING_METRIC_AUTO:
        return {
            SCOPE_PR_ONLY: "tvdActualPr",
            SCOPE_FT_ONLY: "tvdActualFt",
            SCOPE_PHYSICAL_PR_FT: "tvdActualPhysical",
            SCOPE_SUBJECTIVE_ONLY: "tvdActualSu",
            SCOPE_LEGACY_ALL_SUM: "tvdActualPr",
        }.get(str(sources.resolved_scope or ""), "tvdActualPr")
    if metric == "tvdActualPhysical":
        if sources.resolved_scope != SCOPE_PHYSICAL_PR_FT:
            raise MetricPolicyError(
                CODE_SCOPE_CONFLICT_PR_FT_OVERLAP,
                "请求按 PR+FT 合并物理总距优化，但案例未确认两者互不重叠或缺少其中之一，已阻断。",
                details={"paretoMetric": metric, **sources.to_dict()},
            )
        if not (
            sources.active_sources.get(PROCESS_ROUTING)
            and sources.active_sources.get(FROM_TO_TRIP)
        ):
            raise MetricPolicyError(
                CODE_SCOPE_METRIC_MISMATCH,
                "案例虽已确认互不重叠，但缺少工艺路线（PR）或起止趟次（FT）有效需求，无法按 tvdActualPhysical 优化。",
                details={"paretoMetric": metric, **sources.to_dict()},
            )
    if metric == "tvdActualPr" and PROCESS_ROUTING not in sources.active_physical_flow_types:
        raise MetricPolicyError(
            CODE_SCOPE_METRIC_MISMATCH,
            "当前有效物流来源不含工艺路线（PR），无法按 tvdActualPr 优化。",
            details={"paretoMetric": metric, **sources.to_dict()},
        )
    if metric == "tvdActualFt" and FROM_TO_TRIP not in sources.active_physical_flow_types:
        raise MetricPolicyError(
            CODE_SCOPE_METRIC_MISMATCH,
            "当前有效物流来源不含起止趟次（FT），无法按 tvdActualFt 优化。",
            details={"paretoMetric": metric, **sources.to_dict()},
        )
    return metric


def build_pareto_sub_solver_opt(solver_opt: Mapping[str, Any], metric: str) -> dict[str, Any]:
    """按选定 Pareto 指标构造**真实透传**给内层 ``optimize()`` 的 ``sub_solver_opt``。"""
    sub = dict(solver_opt)
    weights = dict(sub.get("objectiveWeights") or {})
    single = {
        "tvdActual": 1.0,
        "subjectivePreference": 0.0,
        "handlingHours": 0.0,
        "crossings": 0.0,
        "relocationPenalty": 0.0,
    }
    if metric == "tvdActualPr":
        sub["physicalDistanceScope"] = SCOPE_PR_ONLY
        sub["objectiveWeights"] = dict(single)
    elif metric == "tvdActualFt":
        sub["physicalDistanceScope"] = SCOPE_FT_ONLY
        sub["objectiveWeights"] = dict(single)
    elif metric == "tvdActualPhysical":
        sub["physicalDistanceScope"] = SCOPE_PHYSICAL_PR_FT
        sub["objectiveWeights"] = dict(single)
    elif metric == "tvdActualSu":
        sub["physicalDistanceScope"] = SCOPE_AUTO
        sub["objectiveWeights"] = {**single, "tvdActual": 0.0, "subjectivePreference": 1.0}
    elif metric == "objectiveScore":
        # 沿用用户配置的权重与已解析的有效口径（不改写）
        sub["objectiveWeights"] = weights
    else:  # pragma: no cover - resolve_pareto_metric 已限定取值
        raise MetricPolicyError(
            CODE_INVALID_RANKING_METRIC,
            f"未登记的 Pareto 指标 '{metric}'。",
            details={"paretoMetric": metric},
        )
    return sub


# ---------------------------------------------------------------------------
# 空间规则软停用统一读取
# ---------------------------------------------------------------------------


def is_rule_active(rule: Mapping[str, Any] | None) -> bool:
    """缺省 ``isActive`` 视为启用；显式 ``false`` 为停用（规则与引用原样保留）。"""
    if not isinstance(rule, Mapping):
        return True
    value = rule.get("isActive", True)
    if isinstance(value, bool):
        return value
    if value is None:
        return True
    return bool(value)


def iter_effective_spatial_rules(anchors: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """返回当前**生效**的空间约束规则（所有独立读取路径必须经此入口）。"""
    rules = (anchors or {}).get("spatialConstraintRules", []) or []
    return [rule for rule in rules if isinstance(rule, Mapping) and is_rule_active(rule)]


__all__ = [
    "ALL_FLOW_TYPES",
    "CATEGORY_BY_FLOW_TYPE",
    "CODE_AMBIGUOUS_PR_FT_OVERLAP",
    "CODE_INVALID_PERIOD_UNIT",
    "CODE_INVALID_RANKING_METRIC",
    "CODE_INVALID_SCOPE",
    "CODE_PERIOD_CONVERSION_CONFLICT",
    "CODE_PERIOD_CONVERSION_MISSING",
    "CODE_SCOPE_CONFLICT_PR_FT_OVERLAP",
    "CODE_SCOPE_METRIC_MISMATCH",
    "DEFAULT_SUBJECTIVE_WEIGHT",
    "EffectiveLogisticsSources",
    "EffectiveObjective",
    "FROM_TO_TRIP",
    "MetricPolicyError",
    "OBJECTIVE_MODE_LEGACY_ALL_SUM",
    "OBJECTIVE_MODE_MIXED",
    "OBJECTIVE_MODE_PHYSICAL_ONLY",
    "OBJECTIVE_MODE_SUBJECTIVE_ONLY",
    "ObjectivePolicy",
    "OVERLAP_DISJOINT_CONFIRMED",
    "OVERLAP_OVERLAPPING",
    "OVERLAP_UNKNOWN",
    "PARETO_METRICS",
    "PERIOD_CONVERSION_KEYS",
    "PERIOD_CONVERSION_KEY_LABELS",
    "PERIOD_META",
    "PERIOD_UNITS",
    "PHYSICAL_FLOW_TYPES",
    "PHYSICAL_RANKING_METRICS",
    "POLICY_VERSION",
    "PROCESS_ROUTING",
    "RANKING_METRICS",
    "REQUESTABLE_SCOPES",
    "RESOLVED_SCOPES",
    "SCOPE_AUTO",
    "SCOPE_FT_ONLY",
    "SCOPE_LEGACY_ALL_SUM",
    "SCOPE_PHYSICAL_PR_FT",
    "SCOPE_PR_ONLY",
    "SCOPE_SUBJECTIVE_ONLY",
    "STATUS_AMBIGUOUS_PR_FT",
    "STATUS_NO_VALID_DATA",
    "STATUS_OK",
    "STATUS_SUBJECTIVE_ONLY",
    "SUBJECTIVE_FLOW_TYPE",
    "SUBJECTIVE_UNIT",
    "TIE_TOLERANCE",
    "build_effective_config_snapshot",
    "build_objective_breakdown",
    "build_pareto_sub_solver_opt",
    "case_default_scope",
    "case_overlap_status",
    "compute_effective_config_sha256",
    "detect_active_sources",
    "extract_metric_value",
    "format_missing_period_keys_zh",
    "is_rule_active",
    "iter_effective_spatial_rules",
    "metric_unit_for",
    "normalize_period_conversion",
    "pareto_precheck_weights",
    "period_meta",
    "resolve_effective_logistics_sources",
    "resolve_effective_objective",
    "resolve_objective_policy",
    "resolve_pareto_metric",
    "resolve_period_conversion_factor",
    "METRIC_DEPENDENT_CATEGORIES",
    "metric_implied_scope",
    "resolve_period_conversion",
    "resolve_request_scope_for_metric",
    "resolve_ranking_policy",
]
