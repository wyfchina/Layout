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


def _compute(case, scenario_ids: list[str], subjective_mode: str | None):
    results = []
    for sid in scenario_ids:
        results.append(evaluator.evaluate_scenario(case, case.scenario(sid), subjective_mode=subjective_mode))
    return results


def cmd_calculate(args: argparse.Namespace) -> int:
    case = load_case(args.case)
    scenario_ids = _select_scenarios(case, args.scenario)
    results = _compute(case, scenario_ids, args.subjective_mode)
    out_dir = Path(args.out).resolve() if args.out else ROOT / "output" / case.case_id
    store = None if args.no_store else LayoutStore(Path(args.db).resolve() if args.db else DEFAULT_DB)
    try:
        for r in results:
            receipt_path = write_scenario_receipt(r, out_dir)
            receipt_id = store.save_receipt(r.receipt) if store else None
            m = r.receipt["metrics"]
            print(f"== 情景 {r.scenario_id}（回执 {r.receipt['receiptId']}）")
            print(f"   TVD_euclid / TVD_actual（PR）：{_fmt(m['tvdEuclidPr'], 4)} / {_fmt(m['tvdActualPr'], 4)} m/日；通道效率 {_fmt(m['aisleEffectivenessPrPct'])}%")
            print(f"   TVD（FT）：{_fmt(m['tvdEuclidFt'], 4)} / {_fmt(m['tvdActualFt'], 4)} m/日；TVD（SU）：{_fmt(m['tvdEuclidSu'], 4)} / {_fmt(m['tvdActualSu'], 4)} 权重·m")
            print("   搬运工时（h/日）与需求台数：" + "；".join(
                f"{eid} {_fmt(h, 6)} h / {m['requiredFleetByEquipment'].get(eid, 0)} 台" for eid, h in m["handlingHoursByEquipment"].items()
            ))
            print(f"   年化运行成本：{_fmt(m['annualOpex'])} 元/年")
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
    case = load_case(args.case)
    scenario_ids = _select_scenarios(case, args.scenario)
    results = _compute(case, scenario_ids, args.subjective_mode)
    comparison = evaluator.compare(results, case)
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

    print(f"多方案对比报告（{case.case_id}）：")
    for row in comparison["scenarios"]:
        m = row["metrics"]
        print(
            f"  - {row['scenarioId']}：TVD_actual(PR) {_fmt(m['tvdActualPr'], 4)} m/日，"
            f"通道效率 {_fmt(m['aisleEffectivenessPrPct'])}%，年化成本 {_fmt(m['annualOpex'])} 元/年，"
            f"CompareRank {_fmt(row['compareRankPrPct'])}%，"
            f"违约 {row['kpiCounts']['hardGateViolations']} 硬 / {row['kpiCounts']['warningViolations']} 预警，"
            f"不可达 {row['kpiCounts']['unreachableFlows']}"
            + (f"，回收期 {_fmt(row['paybackYears'])} 年" if row["paybackYears"] is not None else "")
        )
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
    p_calc.set_defaults(func=cmd_calculate)

    p_cmp = sub.add_parser("compare", help="计算多方案并导出 JSON/HTML 对比报告")
    p_cmp.add_argument("--case", required=True)
    p_cmp.add_argument("--scenario", action="append", help="参与对比的情景编号（可重复指定；缺省为全部情景）")
    p_cmp.add_argument("--out", help="报告输出目录（默认 output/<caseId>）")
    p_cmp.add_argument("--db", help="SQLite 数据库路径（默认 output/layout.db）")
    p_cmp.add_argument("--no-store", action="store_true", help="不写入 SQLite")
    p_cmp.add_argument("--subjective-mode", choices=["normalized", "legacy_unnormalized"], help="主观评分口径覆盖")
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
