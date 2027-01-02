"""pytest 公共夹具：统一把项目根目录加入导入路径，并加载只读黄金基准案例。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dataclasses import replace  # noqa: E402

from engine.parsers.case_loader import CasePackage, load_case  # noqa: E402
from engine.solvers import evaluator  # noqa: E402

BENCHMARK_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"

#: 阶段 7A-1 历史轨：基准案例默认落入 ``ambiguous_pr_ft``（PR/FT 未确认互不重叠），
#: 需确定物理来源的动作一律阻断。既有历史用例在**测试侧显式**选择 ``legacy_all_sum``，
#: 以内存副本回放原 ``PR+FT+SU`` 混加行为（不触碰磁盘、不改冻结资产）。
#: 修正轨（``7a.1`` 独立黄金值）见 ``tests/test_metric_policy_7a1.py``。
LEGACY_FLOW_SCOPE = "legacy_all_sum"


def with_flow_scope(case: CasePackage, scope: str) -> CasePackage:
    """返回仅在内存中覆盖案例级 ``defaultPhysicalFlowScope`` 的案例副本。"""
    return replace(case, case_meta={**case.case_meta, "defaultPhysicalFlowScope": scope})


@pytest.fixture(scope="session")
def project_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def benchmark_dir() -> Path:
    return BENCHMARK_DIR


@pytest.fixture(scope="session")
def benchmark_case(benchmark_dir: Path):
    """历史轨基准案例（显式 ``legacy_all_sum`` 内存副本）。"""
    return with_flow_scope(load_case(benchmark_dir), LEGACY_FLOW_SCOPE)


@pytest.fixture(scope="session")
def benchmark_results(benchmark_case):
    """基准案例三个情景的评估结果（固定计算时间以保证可复现）。"""
    return {
        sid: evaluator.evaluate_scenario(
            benchmark_case,
            benchmark_case.scenario(sid),
            computed_at=FIXED_COMPUTED_AT,
        )
        for sid in benchmark_case.scenarios
    }
