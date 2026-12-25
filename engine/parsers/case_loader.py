"""声明式案例包加载器（阶段 1）。

读取任意符合契约结构的 ``cases/<case_id>/`` 目录：

```text
<case_dir>/
├── case.yaml
├── anchors.json
├── assumptions.json
└── scenarios/<scenario_id>/
    ├── scenario.yaml
    └── views/{layout_2d,heatmap_viz,solver_opt,des_sim,blender_3d}.json
```

加载时自动执行契约与隔离门禁校验，失败时抛出 :class:`ContractViolationError`
（携带结构化错误列表）。引擎层不硬编码任何具体案例编号、工位、设备或坐标。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from engine.contracts import (
    ContractIssue,
    ContractViolationError,
    compute_input_hashes,
    validate_anchors,
    validate_assumptions,
    validate_view,
)

VIEW_DOMAINS: tuple[str, ...] = ("layout_2d", "heatmap_viz", "solver_opt", "des_sim", "blender_3d")


@dataclass
class ScenarioPackage:
    """单个情景（方案）的声明式数据包。"""

    scenario_id: str
    scenario_dir: Path
    meta: dict[str, Any]
    views: dict[str, dict[str, Any]] = field(default_factory=dict)
    view_paths: dict[str, Path] = field(default_factory=dict)

    @property
    def layout(self) -> dict[str, Any]:
        return self.views["layout_2d"]

    def view(self, domain: str) -> dict[str, Any] | None:
        return self.views.get(domain)


@dataclass
class CasePackage:
    """完整案例包：案例元信息 + 主锚点 + 假设 + 若干情景。"""

    case_dir: Path
    case_meta: dict[str, Any]
    anchors: dict[str, Any]
    assumptions: dict[str, Any]
    scenarios: dict[str, ScenarioPackage] = field(default_factory=dict)

    @property
    def case_id(self) -> str:
        return str(self.case_meta.get("caseId") or self.case_dir.name)

    def scenario(self, scenario_id: str) -> ScenarioPackage:
        if scenario_id not in self.scenarios:
            raise KeyError(f"案例 {self.case_id} 中不存在情景 '{scenario_id}'，可选：{sorted(self.scenarios)}")
        return self.scenarios[scenario_id]

    def input_hashes(self, scenario_id: str) -> dict[str, str | None]:
        return compute_input_hashes(self.case_dir, self.scenario(scenario_id).scenario_dir)

    def assumption_value(self, assumption_key: str, default: Any = None) -> Any:
        for item in self.assumptions.get("assumptions", []):
            if item.get("assumptionKey") == assumption_key:
                return item.get("value")
        return default


def _read_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_case_package(case_dir: Path) -> list[ContractIssue]:
    """对案例目录执行契约与隔离门禁校验，返回结构化错误列表（不抛异常）。"""
    case_dir = Path(case_dir)
    issues: list[ContractIssue] = []

    for rel in ("case.yaml", "anchors.json", "assumptions.json"):
        if not (case_dir / rel).exists():
            issues.append(ContractIssue("MISSING_FILE", rel, f"案例包缺少必需文件 {rel}。"))
    if issues:
        return issues

    try:
        case_meta = _read_yaml(case_dir / "case.yaml")
    except yaml.YAMLError as exc:  # pragma: no cover - 防御性
        issues.append(ContractIssue("INVALID_YAML", "case.yaml", f"YAML 解析失败：{exc}"))
        case_meta = {}
    for key in ("caseId", "evaluationPeriod", "periodWorkHours", "periodsPerYear", "targetUtilization"):
        if key not in case_meta:
            issues.append(ContractIssue("MISSING_CASE_FIELD", "case.yaml", f"case.yaml 缺少必需字段 '{key}'。"))

    anchors = _read_json(case_dir / "anchors.json")
    assumptions = _read_json(case_dir / "assumptions.json")
    issues.extend(validate_anchors(anchors, root_path="anchors.json"))
    issues.extend(validate_assumptions(assumptions, root_path="assumptions.json"))

    scenarios_dir = case_dir / "scenarios"
    if not scenarios_dir.exists():
        issues.append(ContractIssue("MISSING_DIR", "scenarios", "案例包缺少 scenarios/ 目录。"))
        return issues

    scenario_dirs = sorted(p for p in scenarios_dir.iterdir() if p.is_dir())
    if not scenario_dirs:
        issues.append(ContractIssue("NO_SCENARIOS", "scenarios", "scenarios/ 下没有任何情景。"))
    for scn_dir in scenario_dirs:
        rel_scn = f"scenarios/{scn_dir.name}"
        scn_yaml = scn_dir / "scenario.yaml"
        if not scn_yaml.exists():
            issues.append(ContractIssue("MISSING_FILE", f"{rel_scn}/scenario.yaml", "情景缺少 scenario.yaml。"))
        else:
            try:
                meta = _read_yaml(scn_yaml)
            except yaml.YAMLError as exc:  # pragma: no cover
                issues.append(ContractIssue("INVALID_YAML", f"{rel_scn}/scenario.yaml", f"YAML 解析失败：{exc}"))
                meta = {}
            if meta and meta.get("scenarioId") != scn_dir.name:
                issues.append(
                    ContractIssue(
                        "SCENARIO_ID_MISMATCH",
                        f"{rel_scn}/scenario.yaml",
                        f"scenarioId '{meta.get('scenarioId')}' 与目录名 '{scn_dir.name}' 不一致。",
                    )
                )
        views_dir = scn_dir / "views"
        if not views_dir.exists():
            issues.append(ContractIssue("MISSING_DIR", f"{rel_scn}/views", "情景缺少 views/ 目录。"))
            continue
        if not (views_dir / "layout_2d.json").exists():
            issues.append(ContractIssue("MISSING_FILE", f"{rel_scn}/views/layout_2d.json", "情景缺少 layout_2d.json。"))
        for view_path in sorted(views_dir.glob("*.json")):
            domain = view_path.stem
            rel_view = f"{rel_scn}/views/{view_path.name}"
            if domain not in VIEW_DOMAINS:
                issues.append(ContractIssue("UNKNOWN_VIEW_DOMAIN", rel_view, f"未登记的视图域 '{domain}'。"))
                continue
            try:
                view = _read_json(view_path)
            except json.JSONDecodeError as exc:
                issues.append(ContractIssue("INVALID_JSON", rel_view, f"JSON 解析失败：{exc}"))
                continue
            issues.extend(validate_view(view, domain, anchors, root_path=rel_view))
    return issues


def load_case(case_dir: str | Path, *, validate: bool = True) -> CasePackage:
    """加载案例包；``validate=True`` 时先执行全量契约与隔离门禁校验。"""
    case_dir = Path(case_dir).resolve()
    if not case_dir.exists():
        raise FileNotFoundError(f"案例目录不存在：{case_dir}")

    if validate:
        issues = validate_case_package(case_dir)
        if issues:
            raise ContractViolationError(issues)

    case_meta = _read_yaml(case_dir / "case.yaml")
    anchors = _read_json(case_dir / "anchors.json")
    assumptions = _read_json(case_dir / "assumptions.json")

    package = CasePackage(
        case_dir=case_dir,
        case_meta=case_meta,
        anchors=anchors,
        assumptions=assumptions,
    )

    scenarios_dir = case_dir / "scenarios"
    for scn_dir in sorted(p for p in scenarios_dir.iterdir() if p.is_dir()):
        meta = _read_yaml(scn_dir / "scenario.yaml")
        scenario = ScenarioPackage(
            scenario_id=str(meta.get("scenarioId") or scn_dir.name),
            scenario_dir=scn_dir,
            meta=meta,
        )
        views_dir = scn_dir / "views"
        if views_dir.exists():
            for view_path in sorted(views_dir.glob("*.json")):
                domain = view_path.stem
                if domain in VIEW_DOMAINS:
                    scenario.views[domain] = _read_json(view_path)
                    scenario.view_paths[domain] = view_path
        package.scenarios[scenario.scenario_id] = scenario
    return package
