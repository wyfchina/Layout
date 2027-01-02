"""阶段 3A 任务 4：离线分权治理（四模块 + 门控状态机 + LLM 护栏）回归测试。

覆盖：s02 命中五条必答对抗质询（含回收期）、s03 合规投影与稳定 findingId、知识卡只给参考建议、
快照递归只读、门控 ``pending → cleared``、绑定摘要失配即 ``stale``、LLM 默认完全离线、
未配置 / 超时 / 数字护栏拦截时静默降级、移除回流流线后命中 ``PREMISE_MISSING_REVERSE_FLOW``、
``summary.hardGateViolations`` 只统计硬门禁违约。
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re

import pytest

from engine.ai_governance import (
    acknowledge,
    adversarial,
    build_snapshot,
    diagnosis,
    is_stale,
    llm_adapter,
    numeric_guard,
    present,
    review_summary,
    run_review,
)
from engine.ai_governance.snapshot import freeze, thaw
from engine.contracts import compute_input_hashes
from engine.solvers.evaluator import resolve_effective_config

FIXED_COMPUTED_AT = "2026-12-25T06:30:00+08:00"
BASELINE = "s01_baseline"
IMPROVED = "s02_improved"
FAULT = "s03_fault_injection"
REQUIRED_ADVERSARIAL_IDS = {
    "adv-premise-unapproved-capex",
    "adv-premise-long-payback",
    "adv-premise-avg-masks-peak",
    "adv-premise-handling-time-dominated",
    "adv-premise-incomplete-opex-or-mixed-traffic",
}


def _is_reverse_flow(flow: dict) -> bool:
    text = " ".join(str(flow.get(key, "")) for key in ("id", "flowCode", "displayName")).lower()
    return any(keyword in text for keyword in adversarial.REVERSE_FLOW_KEYWORDS)


@pytest.fixture(scope="module")
def improved_scenario(benchmark_case):
    return benchmark_case.scenario(IMPROVED)


@pytest.fixture(scope="module")
def fault_scenario(benchmark_case):
    return benchmark_case.scenario(FAULT)


@pytest.fixture(scope="module")
def improved_review(benchmark_case, improved_scenario):
    return run_review(benchmark_case, improved_scenario, computed_at=FIXED_COMPUTED_AT, created_at=FIXED_COMPUTED_AT)


@pytest.fixture(scope="module")
def fault_review(benchmark_case, fault_scenario):
    return run_review(benchmark_case, fault_scenario, computed_at=FIXED_COMPUTED_AT, created_at=FIXED_COMPUTED_AT)


def test_improved_scenario_hits_mandatory_adversarial_rules(improved_review) -> None:
    review = improved_review
    assert review["reviewMode"] == "deterministic_only"
    assert review["llm"]["used"] is False
    assert review["llm"]["fallbackReason"] is None
    assert review["gateStatus"] == "pending"
    assert review["isStale"] is False

    adversarial_ids = {finding["findingId"] for finding in review["modules"]["adversarial"]["findings"]}
    assert REQUIRED_ADVERSARIAL_IDS <= adversarial_ids
    assert set(review["mandatoryFindingIds"]) == adversarial_ids
    assert review["modules"]["compliance"]["findings"] == []
    assert review["summary"]["hardGateViolations"] == 0
    assert review["summary"]["unreachableFlows"] == 0


def test_fault_scenario_projects_compliance_with_stable_ids(benchmark_case, fault_scenario, fault_review) -> None:
    review = fault_review
    compliance = review["modules"]["compliance"]["findings"]
    ids = {finding["findingId"] for finding in compliance}
    assert len(compliance) == 4
    assert "cmp-STATION_OVERLAP-geometry-role-dock-in+role-wh-raw" in ids
    assert "cmp-unreachable-flow-pr-07" in ids
    assert all(finding["isMandatory"] is True for finding in compliance)
    assert all("businessExplanation" in finding for finding in compliance)

    # 同一输入重复审查：findingId 与 reviewId 稳定（可审计、可复现）
    again = run_review(
        benchmark_case, fault_scenario, computed_at=FIXED_COMPUTED_AT, created_at=FIXED_COMPUTED_AT
    )
    assert {finding["findingId"] for finding in again["modules"]["compliance"]["findings"]} == ids
    assert again["reviewId"] == review["reviewId"]
    assert again["receiptId"] == review["receiptId"]


def test_knowledge_cards_are_advisory_only(improved_review) -> None:
    cards = improved_review["modules"]["knowledge"]["findings"]
    assert cards
    assert all(card["isMandatory"] is False for card in cards)
    for card in cards:
        assert "参考建议非强制标准" in json.dumps(card, ensure_ascii=False)


def test_snapshot_is_recursively_read_only(benchmark_case, improved_scenario) -> None:
    snapshot = build_snapshot(benchmark_case, improved_scenario, computed_at=FIXED_COMPUTED_AT)
    assert snapshot.receipt_id.startswith("rcpt-")
    assert snapshot.has_des_sim is False
    assert snapshot.crossing_summary["totalConflicts"] >= 0

    with pytest.raises(TypeError):
        snapshot.metrics["tvdActualPr"] = 0.0  # type: ignore[index]
    with pytest.raises(TypeError):
        snapshot.receipt["metrics"] = {}  # type: ignore[index]
    with pytest.raises(AttributeError):
        snapshot.flows.append({})  # type: ignore[attr-defined]

    # 冻结结构可还原为可序列化普通结构
    assert isinstance(thaw(freeze({"a": [1, {"b": 2}]})), dict)


def test_gate_clears_after_all_mandatory_acknowledged(benchmark_case, improved_scenario) -> None:
    review = run_review(
        benchmark_case, improved_scenario, computed_at=FIXED_COMPUTED_AT, created_at=FIXED_COMPUTED_AT
    )
    assert review["gateStatus"] == "pending"

    with pytest.raises(KeyError):
        acknowledge(
            review,
            finding_id="adv-not-exist",
            action="plan_fix",
            rationale="不存在",
            signer_name="张三",
        )
    with pytest.raises(ValueError):
        acknowledge(
            review,
            finding_id=review["mandatoryFindingIds"][0],
            action="not-an-action",
            rationale="非法动作",
            signer_name="张三",
        )

    for finding_id in review["mandatoryFindingIds"]:
        acknowledge(
            review,
            finding_id=finding_id,
            action="waive_with_evidence",
            rationale="已附工程部报价与安全评估依据。",
            signer_name="李四",
            acknowledged_at=FIXED_COMPUTED_AT,
        )
    assert review["gateStatus"] == "cleared"
    assert set(review["acknowledgments"]) == set(review["mandatoryFindingIds"])
    assert review["updatedAt"] == FIXED_COMPUTED_AT


def test_bound_hash_mismatch_marks_review_stale(benchmark_case, improved_scenario, improved_review) -> None:
    # 阶段 7A-1 迁移登记：当前摘要须含生效配置摘要（与审查记录同口径），
    # 否则按「当前情景未提供生效配置摘要，无法核验」保守展示为 stale
    config = resolve_effective_config(benchmark_case, improved_scenario)
    current = compute_input_hashes(
        benchmark_case.case_dir,
        improved_scenario.scenario_dir,
        effective_config_sha256=config["effectiveConfigSha256"],
    )
    assert is_stale(improved_review, current) is False
    assert present(improved_review, current)["gateStatus"] == "pending"

    tampered = {**current, "layout2dViewSha256": "0" * 64}
    assert is_stale(improved_review, tampered) is True
    assert present(improved_review, tampered)["gateStatus"] == "stale"

    summary = review_summary(improved_review, tampered)
    assert summary["isStale"] is True
    assert summary["gateStatus"] == "stale"
    assert summary["mandatoryCount"] == len(improved_review["mandatoryFindingIds"])


def test_deterministic_only_never_calls_llm(benchmark_case, improved_scenario, monkeypatch) -> None:
    def _boom(*_args, **_kwargs):
        raise AssertionError("deterministic_only 模式不得发起任何 LLM 调用")

    monkeypatch.setattr(llm_adapter, "_post_chat_completion", _boom)
    review = run_review(
        benchmark_case,
        improved_scenario,
        mode="deterministic_only",
        computed_at=FIXED_COMPUTED_AT,
        created_at=FIXED_COMPUTED_AT,
    )
    assert review["llm"]["used"] is False
    assert review["llm"]["modules"] == {}


def test_llm_assisted_without_env_falls_back(benchmark_case, improved_scenario, monkeypatch) -> None:
    for key in llm_adapter.REQUIRED_ENV:
        monkeypatch.delenv(key, raising=False)
    review = run_review(
        benchmark_case,
        improved_scenario,
        mode="llm_assisted",
        computed_at=FIXED_COMPUTED_AT,
        created_at=FIXED_COMPUTED_AT,
    )
    assert review["reviewMode"] == "llm_assisted"
    assert review["llm"]["used"] is False
    assert review["llm"]["fallbackReason"] == "LLM_NOT_CONFIGURED"


def _configure_llm(monkeypatch) -> None:
    monkeypatch.setenv("LAYOUT_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("LAYOUT_LLM_API_KEY", "test-key")
    monkeypatch.setenv("LAYOUT_LLM_MODEL", "test-model")


def test_llm_assisted_uses_faithful_polish(benchmark_case, improved_scenario, monkeypatch) -> None:
    _configure_llm(monkeypatch)
    monkeypatch.setattr(
        llm_adapter,
        "_post_chat_completion",
        lambda _settings, prompt: prompt.split("原文：\n", 1)[1],
    )
    review = run_review(
        benchmark_case,
        improved_scenario,
        mode="llm_assisted",
        computed_at=FIXED_COMPUTED_AT,
        created_at=FIXED_COMPUTED_AT,
    )
    assert review["llm"]["used"] is True
    assert review["llm"]["fallbackReason"] is None
    assert "llmSupplement" in review["modules"]["adversarial"]


def test_llm_assisted_numeric_mismatch_falls_back(benchmark_case, improved_scenario, monkeypatch) -> None:
    _configure_llm(monkeypatch)
    monkeypatch.setattr(
        llm_adapter,
        "_post_chat_completion",
        lambda _settings, _prompt: "本次审查共发现 2800 处异常，建议全部放行。",
    )
    review = run_review(
        benchmark_case,
        improved_scenario,
        mode="llm_assisted",
        computed_at=FIXED_COMPUTED_AT,
        created_at=FIXED_COMPUTED_AT,
    )
    assert review["llm"]["used"] is False
    assert review["llm"]["fallbackReason"] == "NUMERIC_MISMATCH"
    assert "llmSupplement" not in review["modules"]["adversarial"]
    # 确定性结论与必答清单不受 LLM 影响
    adversarial_ids = {finding["findingId"] for finding in review["modules"]["adversarial"]["findings"]}
    assert REQUIRED_ADVERSARIAL_IDS <= adversarial_ids


def test_llm_assisted_timeout_falls_back(benchmark_case, improved_scenario, monkeypatch) -> None:
    _configure_llm(monkeypatch)

    def _timeout(_settings, _prompt):
        raise TimeoutError("simulated timeout")

    monkeypatch.setattr(llm_adapter, "_post_chat_completion", _timeout)
    review = run_review(
        benchmark_case,
        improved_scenario,
        mode="llm_assisted",
        computed_at=FIXED_COMPUTED_AT,
        created_at=FIXED_COMPUTED_AT,
    )
    assert review["llm"]["used"] is False
    assert review["llm"]["fallbackReason"] == "LLM_TIMEOUT"


def test_numeric_guard_detects_fabricated_numbers() -> None:
    whitelist = numeric_guard.build_whitelist({"tvdActualPr": 4218.725865914974})
    ok = numeric_guard.guard("最优方案总搬运距离为 4218.73 m。", whitelist)
    assert ok.ok is True
    assert ok.reason is None

    bad = numeric_guard.guard("最优方案总搬运距离为 2800 m。", whitelist)
    assert bad.ok is False
    assert bad.reason == "NUMERIC_MISMATCH"
    assert bad.mismatches[0]["value"] == pytest.approx(2800.0)

    # 日期、时间与含字母编号不参与抽取；「共 3 条」因紧跟量纲「条」须纳入核验
    tokens = numeric_guard.extract_numbers("2026-12-25T06:30:00+08:00 生成；流线 pr-07 共 3 条。")
    assert [token.raw for token in tokens] == ["3"]

    # 紧跟数字的英文单位不得被标识符规则提前抹掉（3 m / 5kg 均可识别，pr-07 不被误抽）
    tokens = numeric_guard.extract_numbers("距离 6 m，耗时 5kg，编号 pr-07")
    assert [token.raw for token in tokens] == ["6", "5"]


def test_numeric_guard_checks_unit_bound_small_integers() -> None:
    """设计文档 v0.4 §4.4：紧跟业务/物理量纲且无「第」前缀的 0–9 个位数须纳入白名单核验。"""
    whitelist = numeric_guard.build_whitelist({"countA": 1, "countB": 7})

    passed = numeric_guard.guard("需要 1 台叉车；发现 7 处冲突；分 2 步整改。", whitelist)
    assert passed.ok is True
    assert passed.reason is None

    for text in ("需要 4 台叉车", "发现 3 处冲突", "耗时 5 h", "距离 6 m", "回收期 8 年"):
        result = numeric_guard.guard(text, whitelist)
        assert result.ok is False, text
        assert result.reason == "NUMERIC_MISMATCH", text

    # 白名单与待检文本口径一致：确定性模板中的量纲数值同样进入白名单
    template_whitelist = numeric_guard.build_whitelist({}, extra_texts=["共 3 条流线，需 2 台叉车"])
    assert numeric_guard.guard("共 3 条流线，需 2 台叉车", template_whitelist).ok is True


def test_numeric_guard_skips_ordinals_and_dimensionless_counts() -> None:
    """「第 N 项/步/条」等序数与无量纲散文计数继续放行。"""
    whitelist = numeric_guard.build_whitelist({"countA": 1, "countB": 7})
    for text in (
        "第 1 项",
        "分 2 步处理",
        "按 3 点核查",
        "2026-12-26T06:00:00+08:00",
        "流线 pr-07",
        "设备 eqp-forklift-2t",
    ):
        result = numeric_guard.guard(text, whitelist)
        assert result.ok is True, text
        assert result.reason is None, text


def test_missing_reverse_flow_rule_and_hard_gate_only_summary(benchmark_case) -> None:
    """内存副本移除回流/返工流线后命中 PREMISE_MISSING_REVERSE_FLOW；summary 只统计硬门禁违约。"""
    baseline = benchmark_case.scenario(BASELINE)
    review = run_review(
        benchmark_case, baseline, computed_at=FIXED_COMPUTED_AT, created_at=FIXED_COMPUTED_AT
    )
    ids = {finding["findingId"] for finding in review["modules"]["adversarial"]["findings"]}
    assert "adv-premise-missing-reverse-flow" not in ids
    # s01_baseline：1 条硬门禁违约 + 1 条预警，summary 只统计硬门禁
    assert review["summary"]["hardGateViolations"] == 1
    assert review["summary"]["warningViolations"] == 1

    anchors = copy.deepcopy(benchmark_case.anchors)
    specs = anchors["materialFlowSpecs"]
    remaining = [flow for flow in specs if not _is_reverse_flow(flow)]
    assert len(remaining) == len(specs) - 2
    anchors["materialFlowSpecs"] = remaining

    stripped = run_review(
        dataclasses.replace(benchmark_case, anchors=anchors),
        baseline,
        computed_at=FIXED_COMPUTED_AT,
        created_at=FIXED_COMPUTED_AT,
    )
    stripped_ids = {finding["findingId"] for finding in stripped["modules"]["adversarial"]["findings"]}
    assert "adv-premise-missing-reverse-flow" in stripped_ids
    assert "adv-premise-missing-reverse-flow" in stripped["mandatoryFindingIds"]


def test_diagnosis_corridor_findings_hide_internal_ids(benchmark_case) -> None:
    """P1-03：走廊类诊断（高负荷 / 混行 / 对冲）业务正文 0 内部编号与 0 英文搬运方式枚举。

    原始 ``edgeId`` 与 ``mixedModes`` 仍保留在 ``evidence`` 与 ``findingId`` 供工程视角核对。
    """
    corridor: list[dict] = []
    for scenario_id in (BASELINE, IMPROVED, FAULT):
        snapshot = build_snapshot(
            benchmark_case, benchmark_case.scenario(scenario_id), computed_at=FIXED_COMPUTED_AT
        )
        edge_ids = {str(load["edgeId"]) for load in snapshot.edge_loads}
        findings = diagnosis.run(snapshot)["findings"]
        for finding in findings:
            if finding["category"] not in {"high_load_edge", "mixed_traffic", "counter_flow"}:
                continue
            corridor.append(finding)
            text = " ".join(
                [
                    finding["title"],
                    finding["businessExplanation"]["trigger"],
                    finding["businessExplanation"]["systemAction"],
                    finding["businessExplanation"]["shopfloorHandling"],
                ]
            )
            assert not re.search(r"\be-[A-Za-z0-9_-]+", text), text
            for edge_id in edge_ids:
                assert edge_id not in text, text
            for token in ("forklift", "manual_cart", "pallet_jack", "conveyor", "crane", "pedestrian"):
                assert token not in text, text

    assert corridor, "三个情景应至少命中一条走廊类诊断"

    for finding in corridor:
        labels = {str(row["label"]) for row in finding["evidence"]}
        assert "通道边编号" in labels
        assert re.search(r"\be-[A-Za-z0-9_-]+", finding["findingId"])
        if finding["category"] == "mixed_traffic":
            assert "搬运方式枚举" in labels

