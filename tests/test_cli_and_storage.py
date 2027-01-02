"""CLI 入口、SQLite 存储与 HTML/JSON 报告导出测试。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engine.storage.sqlite_store import LayoutStore

CLI = Path(__file__).resolve().parents[1] / "scripts" / "layout_cli.py"


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(CLI.parents[1]),
        timeout=120,
    )


def test_cli_validate_ok(benchmark_dir: Path):
    proc = _run_cli("validate", "--case", str(benchmark_dir))
    assert proc.returncode == 0, proc.stderr
    assert "契约校验通过" in proc.stdout


def test_cli_validate_reports_structured_json_on_failure(tmp_path: Path, benchmark_dir: Path):
    copied = tmp_path / "broken_case"
    shutil.copytree(benchmark_dir, copied)
    anchors_path = copied / "anchors.json"
    anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
    anchors["manufacturingRoles"][0]["blenderAsset"] = "x"
    anchors_path.write_text(json.dumps(anchors, ensure_ascii=False), encoding="utf-8")
    proc = _run_cli("validate", "--case", str(copied), "--json")
    assert proc.returncode == 2
    issues = json.loads(proc.stdout)
    assert any(i["code"] == "FORBIDDEN_NAMESPACE_PREFIX" for i in issues)


def test_cli_calculate_writes_receipt_and_sqlite(tmp_path: Path, benchmark_dir: Path):
    out_dir = tmp_path / "out"
    db_path = tmp_path / "layout.db"
    proc = _run_cli(
        "calculate",
        "--case",
        str(benchmark_dir),
        "--scenario",
        "s02_improved",
        "--out",
        str(out_dir),
        "--db",
        str(db_path),
    )
    assert proc.returncode == 0, proc.stderr
    receipt_path = out_dir / "s02_improved" / "receipt.json"
    assert receipt_path.exists()
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["metrics"]["tvdActualPr"] == 3160.0

    with LayoutStore(db_path) as store:
        latest = store.latest_receipt("bm_mfg_wh_01", "s02_improved")
        assert latest is not None
        assert latest["receiptId"] == receipt["receiptId"]
        rows = store.list_receipts(case_id="bm_mfg_wh_01")
        assert len(rows) == 1

    proc_list = _run_cli("receipts", "list", "--db", str(db_path))
    assert proc_list.returncode == 0
    assert receipt["receiptId"] in proc_list.stdout

    proc_show = _run_cli("receipts", "show", receipt["receiptId"], "--db", str(db_path))
    assert proc_show.returncode == 0
    assert json.loads(proc_show.stdout)["scenarioId"] == "s02_improved"


def test_cli_compare_exports_json_and_html(tmp_path: Path, benchmark_dir: Path):
    out_dir = tmp_path / "report"
    # 阶段 7A-1 迁移登记：CLI 显式选择历史轨口径（默认 ambiguous_pr_ft 下不输出经济结论）
    proc = _run_cli(
        "compare",
        "--case",
        str(benchmark_dir),
        "--out",
        str(out_dir),
        "--no-store",
        "--flow-scope",
        "legacy_all_sum",
    )
    assert proc.returncode == 0, proc.stderr
    json_path = out_dir / "comparison.json"
    html_path = out_dir / "comparison.html"
    assert json_path.exists() and html_path.exists()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["comparison"]["baselineScenarioId"] == "s01_baseline"
    rows = {r["scenarioId"]: r for r in payload["comparison"]["scenarios"]}
    assert rows["s02_improved"]["paybackYears"] == pytest.approx(14.83, abs=0.01)
    assert rows["s01_baseline"]["isEligibleForRanking"] is False
    assert rows["s01_baseline"]["compareRankPrPct"] is None
    assert rows["s03_fault_injection"]["paybackYears"] is None
    assert len(payload["scenarios"]) == 3

    # 通道段负荷与工位强度汇总随 comparison.json 一起输出
    s01 = next(s for s in payload["scenarios"] if s["scenarioId"] == "s01_baseline")
    door = next(e for e in s01["edgeLoads"] if e["edgeId"] == "e-door")
    assert door["widthM"] == pytest.approx(1.8)
    assert set(door["tripsByTransportMode"]) == {"manual_cart"}
    assert s01["heatmapSummary"]
    assert all("totalIntensity" in item for item in s01["heatmapSummary"])

    html = html_path.read_text(encoding="utf-8")
    assert "多方案确定性计算对比报告" in html
    assert "flow-pr-07" in html
    assert "UNREACHABLE" in html or "NO_AISLE_ACCESS" in html
    assert "14.83" in html


def test_html_body_uses_chinese_names_and_hides_internal_ids(tmp_path: Path, benchmark_dir: Path):
    """HTML 正文只出现中文业务名称与中文标签，原始 ID / 枚举 / 哈希收进工程视角折叠块。"""
    out_dir = tmp_path / "report"
    # 阶段 7A-1 迁移登记：CLI 显式选择历史轨口径（默认 ambiguous_pr_ft 下不输出经济结论）
    proc = _run_cli(
        "compare",
        "--case",
        str(benchmark_dir),
        "--out",
        str(out_dir),
        "--no-store",
        "--flow-scope",
        "legacy_all_sum",
    )
    assert proc.returncode == 0, proc.stderr
    html = (out_dir / "comparison.html").read_text(encoding="utf-8")
    blocks = re.findall(r"<details>.*?</details>", html, flags=re.S)
    assert blocks, "缺少工程视角折叠块"
    body = re.sub(r"<details>.*?</details>", "", html, flags=re.S)
    engineering = "".join(blocks)

    # 正文：中文业务名称与中文标签
    for expected in ("硬约束阻断", "预警提示", "通道未连通", "工位外轮廓重叠", "净距规则违约", "手推车", "是否参与排名"):
        assert expected in body, f"正文缺少中文标签 {expected}"

    # 正文不得出现英文枚举与内部 ID
    for forbidden in (
        "hard_gate",
        "NO_AISLE_ACCESS",
        "STATION_OVERLAP",
        "MIN_DISTANCE_VIOLATION",
        "UNREACHABLE",
        "flow-pr-07",
        "role-dock-in",
        "n-w-s",
        "anchorSha256",
    ):
        assert forbidden not in body, f"正文不应出现内部标识 {forbidden}"

    # 工程视角折叠块：原始 ID、枚举与分视图哈希
    for expected in ("flow-pr-07", "NO_AISLE_ACCESS", "role-dock-in", "anchorSha256", "edgeId"):
        assert expected in engineering, f"工程视角缺少 {expected}"


def test_sqlite_store_roundtrip(tmp_path: Path):
    db = tmp_path / "store.db"
    receipt = {"receiptId": "rcpt-test-1", "caseId": "c1", "scenarioId": "s1", "engineVersion": "0.1.0", "computedAt": "2026-12-25T00:00:00+08:00", "inputHashes": {"anchorSha256": "a", "layout2dViewSha256": "b"}}
    with LayoutStore(db) as store:
        assert store.save_receipt(receipt) == "rcpt-test-1"
        assert store.get_receipt("rcpt-test-1") == receipt
        assert store.latest_receipt("c1", "s1") == receipt
        assert store.get_receipt("missing") is None
        cid = store.save_comparison("c1", {"hello": "世界"})
        assert cid >= 1
        assert store.latest_comparison("c1") == {"hello": "世界"}
    # 重新打开数据库仍可读取
    with LayoutStore(db) as store2:
        assert store2.get_receipt("rcpt-test-1") == receipt
