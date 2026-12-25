"""pytest 公共夹具：统一把项目根目录加入导入路径，并加载只读黄金基准案例。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.parsers.case_loader import load_case  # noqa: E402
from engine.solvers import evaluator  # noqa: E402

BENCHMARK_DIR = ROOT / "cases" / "benchmarks" / "bm_mfg_wh_01"
FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"


@pytest.fixture(scope="session")
def project_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def benchmark_dir() -> Path:
    return BENCHMARK_DIR


@pytest.fixture(scope="session")
def benchmark_case(benchmark_dir: Path):
    return load_case(benchmark_dir)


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
