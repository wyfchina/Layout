#!/usr/bin/env python
"""Layout 阶段 1 Headless 引擎命令行入口。

用法示例：
    python scripts/layout_cli.py validate --case cases/benchmarks/bm_mfg_wh_01
    python scripts/layout_cli.py calculate --case cases/benchmarks/bm_mfg_wh_01
    python scripts/layout_cli.py compare --case cases/benchmarks/bm_mfg_wh_01
    python scripts/layout_cli.py receipts list --db output/layout.db

所有运行产物统一写入 ``output/``（或 ``--out`` 指定目录）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:  # 保证 Windows 控制台输出中文不报编码错误
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

from engine.contracts import ContractViolationError  # noqa: E402
from engine.exporters.report_exporter import export_report, write_scenario_receipt  # noqa: E402
from engine.parsers.case_loader import load_case, validate_case_package  # noqa: E402
from engine.solvers import evaluator  # noqa: E402
from engine.storage.sqlite_store import LayoutStore  # noqa: E402

DEFAULT_DB = ROOT / "output" / "layout.db"


def _fmt(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:,.{digits}f}"


def _select_scenarios(case, requested: list[str] | None) -> list[str]:
    if not requested:
        return list(case.scenarios.keys())
    missing = [s for s in requested if s not in case.scenarios]
    if missing:
        raise SystemExit(f"案例中不存在情景：{missing}，可选：{list(case.scenarios)}")
    return requested


def cmd_validate(args: argparse.Namespace) -> int:
    case_dir = Path(args.case).resolve()
    issues = validate_case_package(case_dir)
    if args.json:
        print(json.dumps([i.to_dict() for i in issues], ensure_ascii=False, indent=2))
    elif issues:
        print(f"契约校验未通过，共 {len(issues)} 条问题：")
        for i in issues:
            print(f"  [{i.code}] {i.path}: {i.message}")
    else:
        print(f"契约校验通过：{case_dir}（19 份 Schema + 5 条隔离检查 + 规范关系门禁全部通过）")
    return 0 if not issues else 2


def _evaluate_cli_scenarios(
    case,
    scenario_ids: list[str],
    *,
    subjective_mode: str | None,
    ranking_metric: str | None,
    flow_scope: str | None,
):
    """阶段 7A-1 第四次复审规范 3：统一 CLI 计算前解析与评价入口，消除重复组装。"""
    resolved = _resolve_cli_request(case, ranking_metric, flow_scope)
    results = [
        evaluator.evaluate_scenario(
            case,
            case.scenario(sid),
            subjective_mode=subjective_mode,
            flow_scope=resolved.scope_request,
            ranking_metric=resolved.eval_metric,
        )
        for sid in scenario_ids
    ]
    return resolved, results


def _resolve_cli_request(case, ranking_metric: str | None, flow_scope: str | None):
    """阶段 7A-1 第三次复审规范建议 1 / 规格 4：命令行必须复用**计算前**解析过程。

    与比较 API、HTML 报告、寻优预检共用 ``resolve_evaluation_request``：
    显式单一物理指标蕴含唯一来源（先选源再计算），不得「先计算后套排名」。
    """
    from engine.solvers.evaluator import resolve_evaluation_request

    return resolve_evaluation_request(
        ranking_metric or "auto", flow_scope, case_metas=[case.case_meta]
    )


def _hours_unit(case) -> str:
    """阶段 7A-1 第三次复审规格 4：工时单位取自评价周期（禁止固定「h/日」）。"""
    from engine.solvers import metric_policy as mp

    return mp.PERIOD_META.get(str(case.case_meta.get("evaluationPeriod") or ""), {}).get(
        "hoursUnit", "h/周期"
    )


def _metric_availability(summary: dict, key: str) -> tuple[bool, str | None]:
    """读取单指标可用性与原因（不可用时禁止打印占位数字）。"""
    entry = (summary.get("metricAvailability") or {}).get(key)
    if isinstance(entry, dict):
        return bool(entry.get("available", True)), entry.get("reason")
    return True, None


def _business_opex(row_or_receipt: dict) -> tuple[bool, float | None, str | None]:
    """返回 ``(是否可用, 业务年成本, 不可用原因)``。"""
    summary = row_or_receipt.get("metricSummary") or {}
    ok, reason = _metric_availability(summary, "annualOpex")
    if not ok:
        return False, None, reason
    bm = row_or_receipt.get("businessMetrics") or summary.get("businessMetrics") or {}
    value = bm.get("annualOpex")
    if value is None:
        value = (row_or_receipt.get("metrics") or {}).get("annualOpex")
    return True, (float(value) if value is not None else None), None


def _dist_unit(case) -> str:
    """阶段 7A-1：距离单位取自评价周期（禁止固定「米/日」）。"""
    from engine.solvers import metric_policy as mp

    return mp.PERIOD_META.get(str(case.case_meta.get("evaluationPeriod") or ""), {}).get(
        "distanceUnit", "m/周期"
    )


def cmd_calculate(args: argparse.Namespace) -> int:
    case = load_case(args.case)
    scenario_ids = _select_scenarios(case, args.scenario)
    _resolved, results = _evaluate_cli_scenarios(
        case,
        scenario_ids,
        subjective_mode=args.subjective_mode,
        ranking_metric=None,
        flow_scope=getattr(args, "flow_scope", None),
    )
    unit = _dist_unit(case)
    hours_unit = _hours_unit(case)
    out_dir = Path(args.out).resolve() if args.out else ROOT / "output" / case.case_id
    store = None if args.no_store else LayoutStore(Path(args.db).resolve() if args.db else DEFAULT_DB)
    try:
        for r in results:
            receipt_path = write_scenario_receipt(r, out_dir)
            receipt_id = store.save_receipt(r.receipt) if store else None
            m = r.receipt["metrics"]
            summary = r.receipt.get("metricSummary") or {}
            scope = summary.get("resolvedScope") or "待选"
            print(f"== 情景 {r.scenario_id}（回执 {r.receipt['receiptId']}）")
            print(f"   生效物流来源：{scope}")
            # 阶段 7A-1 第七次复审规范 1：完整指标按 ``metricAvailability`` 显示；
            # 不可达 / 换算不完整时保留的**部分结果**只允许出现在明确标注的诊断区。
            diagnostics: list[str] = []
            pr_ok, pr_reason = _metric_availability(summary, "tvdActualPr")
            pr_line = (
                f"TVD_euclid / TVD_actual（PR）：{_fmt(m['tvdEuclidPr'], 4)} / "
                f"{_fmt(m['tvdActualPr'], 4)} {unit}；通道效率 {_fmt(m['aisleEffectivenessPrPct'])}%"
            )
            if pr_ok:
                print(f"   {pr_line}")
            else:
                print(f"   TVD_euclid / TVD_actual（PR）：不可用（{pr_reason or '数据不完整'}）")
                diagnostics.append(f"PR：{pr_line}")
            ft_ok, ft_reason = _metric_availability(summary, "tvdActualFt")
            ft_line = f"TVD（FT）：{_fmt(m['tvdEuclidFt'], 4)} / {_fmt(m['tvdActualFt'], 4)} {unit}"
            if ft_ok:
                print(f"   {ft_line}")
            else:
                print(f"   TVD（FT）：不可用（{ft_reason or '数据不完整'}）")
                diagnostics.append(f"FT：{ft_line}")
            su_ok, su_reason = _metric_availability(summary, "tvdActualSu")
            su_line = f"TVD（SU）：{_fmt(m['tvdEuclidSu'], 4)} / {_fmt(m['tvdActualSu'], 4)} 权重·m"
            if su_ok:
                print(f"   {su_line}")
            else:
                print(f"   TVD（SU）：不可用（{su_reason or '数据不完整'}）")
                diagnostics.append(f"SU：{su_line}")
            hours_ok, hours_reason = _metric_availability(summary, "handlingHoursByEquipment")
            if hours_ok:
                print("   搬运工时与需求台数：" + "；".join(
                    f"{eid} {_fmt(h, 6)} {hours_unit} / {m['requiredFleetByEquipment'].get(eid, 0)} 台" for eid, h in m["handlingHoursByEquipment"].items()
                ))
            else:
                print(f"   搬运工时与需求台数：不可用（{hours_reason or '数据不完整'}）")
            opex_ok, opex_val, opex_reason = _business_opex(r.receipt)
            if opex_ok:
                print(f"   年化运行成本：{_fmt(opex_val)} 元/年")
            else:
                print(f"   年化运行成本：不可用（{opex_reason or '物流来源未定或经济数据不完整'}）")
            if diagnostics:
                print("   —— 部分结果诊断区（仅含可达 / 已折算流线，不得用于排名、节约或回收期）——")
                for line in diagnostics:
                    print(f"   [诊断] {line}")
            print(f"   违约 {len(r.receipt['violations'])} 条；不可达流线 {len(r.receipt['unreachableFlows'])} 条；回执写入 {receipt_path}")
            for u in r.receipt["unreachableFlows"]:
                print(f"   [断路] {u['flowRef']['id']} → {u['reasonCode']}：{u['businessExplanation']['trigger']}")
            for v in r.receipt["violations"]:
                print(f"   [违约] {v['violationType']}（{v['severity']}）：{v['businessExplanation']['trigger']}")
            if receipt_id:
                print(f"   SQLite 已入库：{receipt_id}")
    finally:
        if store:
            store.close()
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    from engine.solvers import metric_policy as mp

    case = load_case(args.case)
    scenario_ids = _select_scenarios(case, args.scenario)
    requested_metric = getattr(args, "ranking_metric", None)
    requested_scope = getattr(args, "flow_scope", None)
    resolved, results = _evaluate_cli_scenarios(
        case,
        scenario_ids,
        subjective_mode=args.subjective_mode,
        ranking_metric=requested_metric,
        flow_scope=requested_scope,
    )
    comparison = evaluator.compare(
        results,
        case,
        requested_metric=resolved.metric_request,
        requested_scope=resolved.scope_request,
        case_metas=[case.case_meta],
        resolved_request=resolved,
        request_audit={"rankingMetric": requested_metric, "flowScope": requested_scope},
    )
    unit = _dist_unit(case)
    out_dir = Path(args.out).resolve() if args.out else ROOT / "output" / case.case_id
    paths = export_report(case, results, comparison, out_dir)
    store = None if args.no_store else LayoutStore(Path(args.db).resolve() if args.db else DEFAULT_DB)
    if store:
        try:
            for r in results:
                store.save_receipt(r.receipt)
            store.save_comparison(case.case_id, comparison)
        finally:
            store.close()

    active_metric = str(comparison.get("activeMetricKey") or "")
    metric_unit = str(comparison.get("metricUnit") or unit)
    requires_choice = bool(comparison.get("requiresUserChoice"))
    rank_map = (comparison.get("compareRankPctByMetric") or {}).get(active_metric) or {}

    print(f"多方案对比报告（{case.case_id}）：")
    print(f"  有效排名指标：{active_metric or '待选'}（单位 {metric_unit}）")
    if requires_choice:
        print("  物流统计口径待选：未显式选择来源且案例未确认 PR/FT 互不重叠，")
        print("  本次不输出排名、年化成本、年节约与回收期（禁止输出占位值）。")
    for row in comparison["scenarios"]:
        summary = row.get("metricSummary") or {}
        scope = summary.get("resolvedScope") or "待选"
        # 规范 3 / 规格 4：复用 metric_policy.extract_metric_value 正确提取派生指标（如 tvdActualPhysical）
        metric_value = mp.extract_metric_value(row, active_metric) if active_metric else None
        line = (
            f"  - {row['scenarioId']}：{active_metric or '待选'} {_fmt(metric_value, 4)} {metric_unit}，"
            f"生效来源 {scope}"
        )
        if requires_choice:
            line += "，年化成本 待选，回收期 待选"
        else:
            opex_ok, opex_val, opex_reason = _business_opex(row)
            if opex_ok:
                line += f"，年化成本 {_fmt(opex_val)} 元/年"
            else:
                line += f"，年化成本 不可用（{opex_reason or '数据不完整'}）"
            line += f"，CompareRank {_fmt(rank_map.get(row['scenarioId']))}%"
            delta = row.get("deltaVsBaseline") or {}
            saving = delta.get("annualOpexSaving")
            if saving is not None:
                line += f"，年节约 {_fmt(saving)} 元/年"
            if row.get("paybackYears") is not None:
                line += f"，回收期 {_fmt(row['paybackYears'])} 年"
        line += (
            f"，违约 {row['kpiCounts']['hardGateViolations']} 硬 / {row['kpiCounts']['warningViolations']} 预警，"
            f"不可达 {row['kpiCounts']['unreachableFlows']}"
        )
        print(line)
    print(f"  JSON 报告：{paths['comparisonJson']}")
    print(f"  HTML 报告：{paths['comparisonHtml']}")
    return 0


def cmd_receipts_list(args: argparse.Namespace) -> int:
    db_path = Path(args.db).resolve() if args.db else DEFAULT_DB
    if not db_path.exists():
        print(f"数据库不存在：{db_path}")
        return 1
    with LayoutStore(db_path) as store:
        rows = store.list_receipts(case_id=args.case, scenario_id=args.scenario)
    if not rows:
        print("暂无回执记录。")
        return 0
    for r in rows:
        print(f"{r['receipt_id']}  case={r['case_id']}  scenario={r['scenario_id']}  computedAt={r['computed_at']}")
    return 0


def cmd_receipts_show(args: argparse.Namespace) -> int:
    db_path = Path(args.db).resolve() if args.db else DEFAULT_DB
    with LayoutStore(db_path) as store:
        receipt = store.get_receipt(args.receipt_id)
    if receipt is None:
        print(f"未找到回执：{args.receipt_id}")
        return 1
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="layout_cli", description="Layout 确定性布局规划引擎 CLI（阶段 1 Headless MVP）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="校验声明式案例包的契约与隔离门禁")
    p_val.add_argument("--case", required=True, help="案例包目录（cases/<case_id>）")
    p_val.add_argument("--json", action="store_true", help="以 JSON 输出结构化错误列表")
    p_val.set_defaults(func=cmd_validate)

    p_calc = sub.add_parser("calculate", help="计算一个或多个情景并写出确定性计算回执")
    p_calc.add_argument("--case", required=True)
    p_calc.add_argument("--scenario", action="append", help="情景编号（可重复指定；缺省为全部情景）")
    p_calc.add_argument("--out", help="回执输出目录（默认 output/<caseId>）")
    p_calc.add_argument("--db", help="SQLite 数据库路径（默认 output/layout.db）")
    p_calc.add_argument("--no-store", action="store_true", help="不写入 SQLite")
    p_calc.add_argument("--subjective-mode", choices=["normalized", "legacy_unnormalized"], help="主观评分口径覆盖")
    p_calc.add_argument("--flow-scope", choices=["auto", "pr_only", "ft_only", "physical_pr_ft", "legacy_all_sum"], help="阶段 7A-1：物流统计口径覆盖")
    p_calc.set_defaults(func=cmd_calculate)

    p_cmp = sub.add_parser("compare", help="计算多方案并导出 JSON/HTML 对比报告")
    p_cmp.add_argument("--case", required=True)
    p_cmp.add_argument("--scenario", action="append", help="参与对比的情景编号（可重复指定；缺省为全部情景）")
    p_cmp.add_argument("--out", help="报告输出目录（默认 output/<caseId>）")
    p_cmp.add_argument("--db", help="SQLite 数据库路径（默认 output/layout.db）")
    p_cmp.add_argument("--no-store", action="store_true", help="不写入 SQLite")
    p_cmp.add_argument("--subjective-mode", choices=["normalized", "legacy_unnormalized"], help="主观评分口径覆盖")
    p_cmp.add_argument("--flow-scope", choices=["auto", "pr_only", "ft_only", "physical_pr_ft", "legacy_all_sum"], help="阶段 7A-1：物流统计口径覆盖")
    p_cmp.add_argument("--ranking-metric", help="阶段 7A-1：排名指标覆盖（缺省 auto）")
    p_cmp.set_defaults(func=cmd_compare)

    p_rec = sub.add_parser("receipts", help="查询 SQLite 中已保存的回执")
    rec_sub = p_rec.add_subparsers(dest="receipts_command", required=True)
    p_list = rec_sub.add_parser("list", help="列出回执摘要")
    p_list.add_argument("--db")
    p_list.add_argument("--case", help="按案例编号过滤")
    p_list.add_argument("--scenario", help="按情景编号过滤")
    p_list.set_defaults(func=cmd_receipts_list)
    p_show = rec_sub.add_parser("show", help="按回执编号查看完整回执 JSON")
    p_show.add_argument("receipt_id")
    p_show.add_argument("--db")
    p_show.set_defaults(func=cmd_receipts_show)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ContractViolationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"文件不存在：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
