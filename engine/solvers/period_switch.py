"""整案切周期**纯计算预检**（阶段 7A-1）。

只做内存计算与断言，**零写盘、零入库、不改案例文件**：分别展示既有 FT 趟次、物料换算、
周期工时、年度周期数、年度搬运量与年度经济指标的变化，并判定「仅改变计量周期」时年度口径
是否等效（AC-10）。

- 物料按其**原周期**在评价内只折算一次；已按案例周期存储的 FT 趟次在切周期时按倍率折算
  **一次**（``keep_ft_original=True`` 表示用户确认保留 FT 原值，此时**只**改变 FT 数量规则，
  业务量已变，必须明确列出年度影响与原因）。
- 工作日历（周期工时 / 年度周期数）与 FT 数量倍率**分开**求解：未显式覆盖的工作日历一律
  继续按周期换算，缺少日历换算依据时抛 ``PERIOD_CONVERSION_MISSING`` / ``PERIOD_CONVERSION_CONFLICT``
  并列出缺项，**不得**因保留 FT 原值而静默冻结日历。
- 缺倍率**不得完成缩放**：直接抛 ``PERIOD_CONVERSION_MISSING`` / ``PERIOD_CONVERSION_CONFLICT``
  （由接口层转 422），绝不静默按 1 折算。
- #60 的预检确认流、``PERIOD_SWITCH_CONFIRMATION_REQUIRED`` 与双文件事务留在 7A-2。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from engine.parsers.case_loader import CasePackage, ScenarioPackage
from engine.solvers import metric_policy as mp
from engine.solvers import metrics as mx
from engine.solvers.evaluator import (
    AGGREGATE_NO_VALID_DATA,
    ENGINE_VERSION,
    evaluate_scenario,
)

#: 年度口径等效判定相对容差（仅改变计量周期时年度量必须逐位一致）
EQUIVALENCE_REL_TOL = 1e-9

#: 年度等效判定必须逐项核对的物流 / 经济指标（来源不在本次统计范围内时跳过）
EQUIVALENCE_METRIC_KEYS: tuple[str, ...] = (
    "tvdActualPr",
    "tvdActualFt",
    "handlingHoursByEquipment",
    "requiredFleetByEquipment",
    "annualOpex",
)

#: 分来源指标键 → 指标分组（经济类聚合指标不在此表：始终属于本次判定范围）
METRIC_KEY_CATEGORY: dict[str, str] = {"tvdActualPr": "PR", "tvdActualFt": "FT"}


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        # 阶段 7A-1 第八次复审规格 2：超大整数（如 10**10000）无法折算为 float，
        # 与非数值同样按本函数容错契约返回 None，不得让预检流程被异常数值打断。
        return None
    # 阶段 7A-1 第十次复审规格 1：转换**成功**但结果为非有限（NaN / ±Infinity）时同样按缺失
    # 处理——回执中的 annualOpex / 距离 / 工时若为无穷值，不得保留进年度视图与预检报告。
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _finite_or_none(value: float | None) -> float | None:
    """数据派生量溢出为非有限时按缺失处理，避免 ``Infinity`` / ``NaN`` 进入预检报告。"""
    if value is None:
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _sanitize_structure(value: Any) -> Any:
    """递归把透传结构中的**非有限浮点数**替换为 ``None``（键、顺序与其它类型保持不变）。

    阶段 7A-1 第十一次复审规格 1：``metricAvailability`` / ``periodConversionErrors`` /
    ``periodConversionsApplied`` 等回执摘要结构此前原样进入预检报告，若嵌套字段含 ``NaN`` /
    ``±Infinity`` 仍会把非有限数带出报告，与「报告不含 Infinity / NaN」的承诺冲突。
    """
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        return None if (value != value or value in (float("inf"), float("-inf"))) else value
    if isinstance(value, Mapping):
        return {key: _sanitize_structure(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize_structure(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_structure(item) for item in value)
    return value


def _require_finite(value: Any, *, label: str) -> float:
    """显式用户参数 / 日历倍率 / 由其派生的目标值的**统一数值契约**：必须为有限数。

    阶段 7A-1 第九次复审：超大整数（``float()`` 抛裸 ``OverflowError``）、``NaN`` 与
    ``±Infinity`` 一律抛受控 :class:`metric_policy.MetricPolicyError`
    （``NON_FINITE_CONFIG_VALUE``）——不得抛裸异常，不得静默降级为「未登记」，
    更不得让无穷值进入预检报告。
    """
    if isinstance(value, bool):
        raise mp.MetricPolicyError(
            mp.CODE_NON_FINITE_CONFIG_VALUE,
            f"{label} 必须为有限数（不得为布尔值）。",
            details={"label": label, "reason": "bool"},
        )
    try:
        number = float(value)
    except OverflowError as exc:
        raise mp.MetricPolicyError(
            mp.CODE_NON_FINITE_CONFIG_VALUE,
            f"{label} 必须为有限数（超大整数无法折算为 float，等价于无穷大）。",
            details={"label": label, "reason": "overflow"},
        ) from exc
    except (TypeError, ValueError) as exc:
        raise mp.MetricPolicyError(
            mp.CODE_NON_FINITE_CONFIG_VALUE,
            f"{label} 必须为有限数（无法折算为数值）。",
            details={"label": label, "reason": "not_a_number"},
        ) from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise mp.MetricPolicyError(
            mp.CODE_NON_FINITE_CONFIG_VALUE,
            f"{label} 必须为有限数（不得为 NaN 或无穷大）。",
            details={"label": label, "reason": "non_finite"},
        )
    return number


def _metric_availability(receipt: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """回执各项指标可用性（``available`` / ``reason`` / ``sourcePresent`` / ``dataComplete``）。

    阶段 7A-1 第十一次复审规格 1：可用性结构原样进入年度视图与报告，嵌套字段含非有限数时
    同样按缺失（``None``）处理。
    """
    summary = receipt.get("metricSummary") or {}
    return {
        str(key): _sanitize_structure(dict(value))
        for key, value in (summary.get("metricAvailability") or {}).items()
        if isinstance(value, Mapping)
    }


def _incomplete_metrics(
    availability: dict[str, dict[str, Any]],
    active_categories: set[str] | None = None,
) -> list[str]:
    """「来源存在但数据不完整」的指标键（部分结果 / 换算不完整）。

    阶段 7A-1 第七次复审规格 2：年度等效不得建立在**可达子集的部分结果**之上。
    两类「不在本次判定范围内」的情形必须跳过，否则会误阻断：
    - ``sourcePresent=False``（该口径无有效来源，如纯主观口径下的物理指标）；
    - 指标分组不在当前有效物理来源内（如仅 FT 口径下的 PR 距离），由
      ``active_categories`` 判定；``None`` 表示归属未知（保守不跳过）。
    """
    incomplete: list[str] = []
    for key in EQUIVALENCE_METRIC_KEYS:
        category = METRIC_KEY_CATEGORY.get(key)
        if (
            category is not None
            and active_categories
            and category not in active_categories
        ):
            continue
        entry = availability.get(key)
        if not isinstance(entry, Mapping):
            continue  # 历史回执无该键：按可用处理（向后兼容）
        if entry.get("sourcePresent") is False:
            continue
        if entry.get("available") is False or entry.get("dataComplete") is False:
            incomplete.append(key)
    return incomplete


def _annual_view(receipt: dict[str, Any]) -> dict[str, Any]:
    """从回执提取周期量与年度量（年度量一律由周期量 × 年度周期数得到）。"""
    snapshot = receipt.get("configSnapshot") or {}
    metrics = receipt.get("metrics") or {}
    periods_per_year = _as_float(snapshot.get("periodsPerYear"))
    per_period = {
        key: _as_float(metrics.get(key))
        for key in ("tvdActualPr", "tvdActualFt", "tvdActualSu")
    }
    hours = metrics.get("handlingHoursByEquipment") or {}
    # 阶段 7A-1 第九次复审：工时字典按**数据值**容错契约处理（``_as_float``）——超大整数 /
    # 非数值一律视为缺失（``None``），不得抛裸 ``OverflowError`` 中断预检；派生乘积溢出为
    # 非有限时同样按缺失处理，避免 ``Infinity`` 进入预检报告。
    period_hours = {str(key): _as_float(value) for key, value in hours.items()}
    # 主观评分单位为「权重·米」，不附物理搬运周期：只保留周期值，**不做年度化**
    annual_distance = {
        key: _finite_or_none(
            None if value is None or periods_per_year is None else value * periods_per_year
        )
        for key, value in per_period.items()
        if key != "tvdActualSu"
    }
    annual_hours = {
        key: _finite_or_none(
            None if value is None or periods_per_year is None else value * periods_per_year
        )
        for key, value in period_hours.items()
    }
    return {
        "evaluationPeriod": snapshot.get("evaluationPeriod"),
        "periodWorkHours": _as_float(snapshot.get("periodWorkHours")),
        "periodsPerYear": periods_per_year,
        "perPeriodDistanceM": per_period,
        "annualDistanceM": annual_distance,
        "periodHandlingHoursByEquipment": period_hours,
        "annualHandlingHoursByEquipment": annual_hours,
        # 阶段 7A-1 第十次复审规格 1：台数字典同样按数据值容错契约过滤，不得让 Infinity / NaN
        # 原样进入预检报告。
        "requiredFleetByEquipment": {
            str(key): _as_float(value)
            for key, value in dict(metrics.get("requiredFleetByEquipment") or {}).items()
        },
        "annualOpex": _as_float(metrics.get("annualOpex")),
        # 阶段 7A-1 第七次复审规格 2：年度视图必须同时保留各指标可用性，
        # 供消费者区分「完整年度量」与「仅可达子集的部分结果」。
        "metricAvailability": _metric_availability(receipt),
        "physicalAggregateStatus": (receipt.get("metricSummary") or {}).get(
            "physicalAggregateStatus"
        ),
    }


def _ft_trip_totals(anchors: dict[str, Any]) -> dict[str, float | None]:
    totals: dict[str, float | None] = {}
    for flow in anchors.get("materialFlowSpecs", []) or []:
        if str(flow.get("flowType") or flow.get("flow_type") or "") != mp.FROM_TO_TRIP:
            continue
        code = str(flow.get("flowCode") or flow.get("id") or "")
        raw = flow.get("tripCountPerPeriod")
        # 阶段 7A-1 第十次复审规格 1：未登记趟次保持既有 0.0 口径；已登记却无法折算或为非有限
        # （NaN / ±Infinity / 超大整数）时按缺失（None）处理——既不得让 Infinity 进报告，
        # 也不得伪造为 0（虚假零业务量）。
        totals[code] = 0.0 if raw is None else _as_float(raw)
    return totals


def _close(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return left is None and right is None
    scale = max(abs(left), abs(right), 1.0)
    return abs(left - right) <= EQUIVALENCE_REL_TOL * scale


def preview_period_switch(
    case: CasePackage,
    scenario: ScenarioPackage,
    *,
    target_period_unit: str,
    period_conversion: dict[str, Any] | None = None,
    period_work_hours: float | None = None,
    periods_per_year: float | None = None,
    keep_ft_original: bool = False,
    subjective_mode: str | None = None,
    flow_scope: str | None = None,
    computed_at: str | None = None,
    engine_version: str = ENGINE_VERSION,
) -> dict[str, Any]:
    """整案切周期纯计算预检：返回切换前后的周期量、年度量与等效性判定。

    参数
    ----
    target_period_unit
        目标评估周期（``per_shift`` / ``per_day`` / ``per_week`` / ``per_month`` / ``per_year``）。
    period_conversion
        切周期使用的换算参数（如 ``{"daysPerWeek": 5}``）；缺参即抛错，不做静默 1:1。
    period_work_hours / periods_per_year
        显式覆盖目标周期工时 / 年度周期数（主动改变工作日历）；缺省按周期倍率等比换算。
    keep_ft_original
        ``True`` 表示用户确认**保留 FT 原值**（只改变 FT 数量规则；工作日历仍按周期换算，
        年度影响必须列出）。
    """
    case_meta = dict(case.case_meta)
    from_unit = str(case_meta.get("evaluationPeriod") or "")
    to_unit = str(target_period_unit or "")
    if to_unit not in mp.PERIOD_META:
        raise mp.MetricPolicyError(
            mp.CODE_INVALID_PERIOD_UNIT,
            f"未登记的目标评估周期 '{to_unit}'（可选：{', '.join(mp.PERIOD_UNITS)}）。",
            details={"periodUnit": to_unit, "supported": list(mp.PERIOD_UNITS)},
        )
    if from_unit not in mp.PERIOD_META:
        raise mp.MetricPolicyError(
            mp.CODE_INVALID_PERIOD_UNIT,
            f"案例当前评估周期 '{from_unit}' 未登记，无法预检切周期。",
            details={"periodUnit": from_unit, "supported": list(mp.PERIOD_UNITS)},
        )

    warnings: list[str] = []
    conversion_params = dict(case_meta.get("periodConversion") or {})
    if period_conversion:
        conversion_params.update({str(k): v for k, v in period_conversion.items()})

    # 阶段 7A-1 第十次复审规格 2：案例元数据里的周期工时 / 年度周期数属**配置值**，必须先按配置值
    # 契约校验（非有限 / 超大整数一律受控报错），**不得**先经容错转换降级为「缺失」——否则换算解析
    # 看不到原配置、无法按 v0.2.5 抛 NON_FINITE_CONFIG_VALUE，且可能让年度量两侧同时成为 None
    # 而被比较逻辑当成相等。未登记（None）仍按既有缺参口径处理。
    case_ppy_raw = case_meta.get("periodsPerYear")
    case_ppy = (
        None
        if case_ppy_raw is None
        else _require_finite(case_ppy_raw, label="案例登记的年度周期数")
    )
    case_hours_raw = case_meta.get("periodWorkHours")
    case_hours = (
        None
        if case_hours_raw is None
        else _require_finite(case_hours_raw, label="案例登记的周期工时")
    )

    # 1) 工作日历倍率：**始终**按周期换算解析（保留 FT 原值只改变 FT 数量规则，
    #    不得顺带冻结未显式覆盖的工作日历）；缺依据即报缺项，绝不静默按 1。
    calendar = mp.resolve_period_conversion(
        from_unit,
        to_unit,
        conversion_params,
        case_ppy,
        case_period_unit=from_unit,
    )
    calendar_factor = _require_finite(calendar["factor"], label="工作日历倍率")
    calendar_path = list(calendar["path"])
    calendar_params = list(calendar["params"])
    calendar_source = str(calendar["source"])

    # 2) 既有 FT 趟次：已按案例周期存储，切周期时只折算一次；保留原值时业务量已变
    if keep_ft_original:
        ft_factor = 1.0
        ft_mode = "kept_original"
        ft_path: list[str] = []
        ft_params: list[str] = []
        ft_source = "user_confirmed_keep_original"
        warnings.append(
            "用户确认保留 FT 原值：周期趟次不变（仅 FT 数量规则不变），"
            "工作日历仍按周期换算，年度业务量与年度经济指标随之改变。"
        )
    else:
        ft_factor = calendar_factor
        ft_mode = "scaled_once"
        ft_path = calendar_path
        ft_params = calendar_params
        ft_source = calendar_source

    # 3) 周期工时与年度周期数：显式覆盖即「主动改变工作日历」，否则按**日历倍率**等比换算
    from_hours = case_hours
    if period_work_hours is not None:
        # 阶段 7A-1 第九次复审：显式用户参数必须为有限数（超大整数 / NaN / ±Infinity 一律受控报错）
        to_hours = _require_finite(period_work_hours, label="显式指定的目标周期工时")
        hours_reason = "用户显式指定目标周期工时（主动改变工作日历）。"
    elif from_hours is not None:
        to_hours = _require_finite(
            from_hours * calendar_factor, label="按周期倍率换算的目标周期工时"
        )
        hours_reason = "按周期倍率等比换算。"
    else:
        to_hours = None
        hours_reason = "案例未登记周期工时，无法换算。"

    from_ppy = case_ppy
    if periods_per_year is not None:
        to_ppy = _require_finite(periods_per_year, label="显式指定的年度周期数")
        ppy_reason = "用户显式指定年度周期数（主动改变工作日历）。"
    elif from_ppy is not None and calendar_factor > 0:
        to_ppy = _require_finite(
            from_ppy / calendar_factor, label="按周期倍率换算的年度周期数"
        )
        ppy_reason = "按周期倍率等比换算。"
    else:
        to_ppy = None
        ppy_reason = "案例未登记年度周期数，无法换算。"

    # 3) 构造内存变体（零写盘）：FT 趟次按倍率折算一次，物料保持原周期由评价折算
    anchors = copy.deepcopy(case.anchors)
    ft_before = _ft_trip_totals(anchors)
    for flow in anchors.get("materialFlowSpecs", []) or []:
        if str(flow.get("flowType") or flow.get("flow_type") or "") != mp.FROM_TO_TRIP:
            continue
        trips = _as_float(flow.get("tripCountPerPeriod"))
        if trips is None:
            continue
        # 折算结果不得为非有限（否则 Infinity 会写进内存变体并进入预检报告）
        flow["tripCountPerPeriod"] = _require_finite(
            trips * ft_factor, label="FT 趟次折算结果"
        )
    ft_after = _ft_trip_totals(anchors)

    def _annual_trips(totals: dict[str, float | None], periods: float | None) -> dict[str, float | None]:
        return {
            code: _finite_or_none(None if value is None or periods is None else value * periods)
            for code, value in totals.items()
        }

    switched_meta = {
        **case_meta,
        "evaluationPeriod": to_unit,
        "periodConversion": conversion_params or None,
    }
    if to_hours is not None:
        switched_meta["periodWorkHours"] = to_hours
    if to_ppy is not None:
        switched_meta["periodsPerYear"] = to_ppy
    switched_case = replace(case, anchors=anchors, case_meta=switched_meta)

    before = evaluate_scenario(
        case,
        scenario,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
        engine_version=engine_version,
        flow_scope=flow_scope,
    ).receipt
    after = evaluate_scenario(
        switched_case,
        scenario,
        subjective_mode=subjective_mode,
        computed_at=computed_at,
        engine_version=engine_version,
        flow_scope=flow_scope,
    ).receipt

    before_view = _annual_view(before)
    after_view = _annual_view(after)
    summary_after = after.get("metricSummary") or {}
    # 阶段 7A-1 第十一次复审规格 1：换算错误 / 已应用换算属回执透传结构，嵌套字段含非有限数时
    # 同样按缺失（None）处理——过滤在范围内筛选之前完成，归属（flowCategory）与条目结构不变。
    conversion_errors = _sanitize_structure(
        list(summary_after.get("periodConversionErrors") or [])
    )
    material_conversions = _sanitize_structure(
        list(summary_after.get("periodConversionsApplied") or [])
    )

    # 4) 等效性判定（AC-10）：仅改变计量周期时年度口径必须一致
    differences: list[str] = []
    for key in ("tvdActualPr", "tvdActualFt"):
        if not _close(before_view["annualDistanceM"].get(key), after_view["annualDistanceM"].get(key)):
            differences.append(f"{key} 年度搬运量发生变化。")
    for equipment_id, hours in before_view["annualHandlingHoursByEquipment"].items():
        if not _close(hours, after_view["annualHandlingHoursByEquipment"].get(equipment_id)):
            differences.append(f"设备 {equipment_id} 年度搬运工时发生变化。")
    for equipment_id, fleet in before_view["requiredFleetByEquipment"].items():
        if not _close(_as_float(fleet), _as_float(after_view["requiredFleetByEquipment"].get(equipment_id))):
            differences.append(f"设备 {equipment_id} 所需台数发生变化。")
    if not _close(before_view["annualOpex"], after_view["annualOpex"]):
        differences.append("年度经济指标（annualOpex）发生变化。")

    reasons: list[str] = []
    if keep_ft_original:
        reasons.append("保留 FT 原值：周期趟次未随周期缩放，年度业务量已变。")
    if period_work_hours is not None:
        reasons.append("显式指定目标周期工时：工作日历已变。")
    if periods_per_year is not None:
        reasons.append("显式指定年度周期数：工作日历已变。")

    # 阶段 7A-1 第七次复审规格 2：等效判定必须先看**可用性**，不得把切换前后「相同的可达子集
    # 部分结果」判成年度等效；换算错误也只按当前有效统计范围判断（无关口径不得连坐）。
    active_types = [str(item) for item in (summary_after.get("activePhysicalFlowTypes") or [])]
    active_categories = {
        mx.FLOW_CATEGORY_BY_TYPE.get(flow_type, "") for flow_type in active_types
    } - {""}
    incomplete_metrics = sorted(
        set(
            _incomplete_metrics(
                before_view["metricAvailability"], active_categories or None
            )
        )
        | set(
            _incomplete_metrics(
                after_view["metricAvailability"], active_categories or None
            )
        )
    )
    if not active_types:
        in_scope_errors = list(conversion_errors)  # 归属未知：保守视为影响本次判定
    else:
        def _in_scope(error: Any) -> bool:
            """范围内换算错误：归属未知（含**非 PR/FT/SU 的非法值**）保守视为影响本次判定。

            阶段 7A-1 复审（针对第七轮返修）规格 1：``flowCategory`` 缺失 / 空白 / 非法（如 ``"XYZ"``）
            一律按未知处理，不得被排除在范围内换算错误之外。
            """
            if not isinstance(error, Mapping):
                return True
            category = mp.normalize_conversion_category(error.get("flowCategory"))
            return (
                category == mp.UNKNOWN_CONVERSION_CATEGORY or category in active_categories
            )

        in_scope_errors = [error for error in conversion_errors if _in_scope(error)]
    if in_scope_errors:
        reasons.append("存在未完成的周期换算，年度口径不完整。")
    elif conversion_errors:
        reasons.append("存在当前统计范围之外的周期换算问题：不影响本次年度等效判定，仅供审计。")
    if incomplete_metrics:
        reasons.append(
            "相关物流或经济指标不完整（"
            + "、".join(incomplete_metrics)
            + "）：不得给出年度等效结论。"
        )
    no_valid_data = any(
        str(view.get("physicalAggregateStatus") or "") == AGGREGATE_NO_VALID_DATA
        for view in (before_view, after_view)
    )
    if no_valid_data:
        reasons.append("存在无有效物流数据的口径：不得给出年度等效结论。")

    equivalent = (
        not differences
        and not in_scope_errors
        and not incomplete_metrics
        and not no_valid_data
    )
    if equivalent:
        equivalence_status = "equivalent"
    elif in_scope_errors or incomplete_metrics or no_valid_data:
        # 阶段 7A-1 复审（针对第七轮返修）规格 2：数据完整性门禁**优先**——不完整指标 / 范围内换算错误 /
        # 无有效数据时结论无法确定，即使同时存在年度差异或显式日历变更也必须是
        # ``undetermined``（v0.2.2 §2.4），不得误报为「确定不等效」。
        equivalence_status = "undetermined"
    elif differences or keep_ft_original or period_work_hours is not None or periods_per_year is not None:
        equivalence_status = "not_equivalent"
    else:
        equivalence_status = "undetermined"

    report: dict[str, Any] = {
        "policyVersion": mp.POLICY_VERSION,
        "action": "periodSwitchPreview",
        "from": {
            "evaluationPeriod": from_unit,
            "periodWorkHours": from_hours,
            "periodsPerYear": from_ppy,
        },
        "to": {
            "evaluationPeriod": to_unit,
            "periodWorkHours": to_hours,
            "periodsPerYear": to_ppy,
        },
        "calendar": {
            "factor": calendar_factor,
            "path": calendar_path,
            "params": calendar_params,
            "source": calendar_source,
        },
        "ftTrips": {
            "mode": ft_mode,
            "factor": ft_factor,
            "path": ft_path,
            "params": ft_params,
            "source": ft_source,
            "before": ft_before,
            "after": ft_after,
            "annualBefore": _annual_trips(ft_before, from_ppy),
            "annualAfter": _annual_trips(ft_after, to_ppy),
        },
        "materialConversions": material_conversions,
        "periodWorkHours": {
            "before": from_hours,
            "after": to_hours,
            "changed": not _close(from_hours, to_hours),
            "reason": hours_reason,
        },
        "periodsPerYear": {
            "before": from_ppy,
            "after": to_ppy,
            "changed": not _close(from_ppy, to_ppy),
            "reason": ppy_reason,
        },
        "annualVolume": {"before": before_view, "after": after_view},
        "annualEconomics": {
            "before": {
                "annualOpex": before_view["annualOpex"],
                "requiredFleetByEquipment": before_view["requiredFleetByEquipment"],
            },
            "after": {
                "annualOpex": after_view["annualOpex"],
                "requiredFleetByEquipment": after_view["requiredFleetByEquipment"],
            },
        },
        "equivalent": equivalent,
        "equivalenceStatus": equivalence_status,
        "incompleteMetrics": incomplete_metrics,
        "differences": differences,
        "reasons": reasons,
        "conversionErrors": conversion_errors,
        "inScopeConversionErrors": in_scope_errors,
        "warnings": warnings,
        "receipts": {"before": before.get("receiptId"), "after": after.get("receiptId")},
    }
    # 阶段 7A-1 第十一次复审规格 1：最终兜底——任何返回字段都不得带出 ``Infinity`` / ``NaN``。
    return _sanitize_structure(report)


__all__ = ["EQUIVALENCE_REL_TOL", "preview_period_switch"]
