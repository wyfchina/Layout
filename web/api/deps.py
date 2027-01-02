"""FastAPI 依赖装配：路径解析、案例/情景定位、SQLite 会话与 ID 合法性校验。

读写隔离边界（与 ``docs/web-workbench-design.md`` §2.1 一致）：

- ``cases/benchmarks/``、``cases/examples/`` 全程只读，运行时永不写入；
- 草稿情景与新增元素统一落盘到 ``output/workspaces/<case_id>/``；
- 计算回执与对比索引写入 ``output/layout.db``；
- 同一 ``case_id`` 的只读原始情景与工作区草稿情景合并展示，逐情景返回 ``isReadOnly``。
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from fastapi import Depends

from engine.contracts import ContractIssue, ContractViolationError, sha256_bytes, validate_receipt
from engine.exporters.report_exporter import flow_to_dict
from engine.parsers.case_loader import CasePackage, ScenarioPackage, load_case, validate_case_package
from engine.parsers.case_lock import workspace_case_write_lock
from engine.solvers import metric_policy as metric_policy
from engine.solvers.evaluator import EvaluationResult
from engine.storage.sqlite_store import LayoutStore

PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: 路径参数与克隆目标 ID 的唯一合法形态（防路径穿越）
ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

#: 主观评分口径（与 engine.solvers.metrics 对齐）
SUBJECTIVE_MODES: tuple[str, ...] = ("normalized", "legacy_unnormalized")

#: 案例来源标签
SOURCE_BENCHMARK = "benchmark"
SOURCE_EXAMPLE = "example"
SOURCE_WORKSPACE = "workspace"

#: 案例包必需文件（缺一即不视为案例目录）
CASE_REQUIRED_FILES: tuple[str, ...] = ("case.yaml", "anchors.json")


class ApiError(Exception):
    """统一错误信封：``{errorCode, message, issues}``。"""

    def __init__(
        self,
        status_code: int,
        error_code: str,
        message: str,
        issues: list[dict[str, str]] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        self.issues = issues or []

    def to_payload(self) -> dict[str, Any]:
        return {"errorCode": self.error_code, "message": self.message, "issues": self.issues}


@dataclass(frozen=True)
class Settings:
    """运行期路径配置；测试通过 ``app.dependency_overrides`` 注入临时目录。"""

    project_root: Path
    benchmarks_dir: Path
    examples_dir: Path
    workspaces_dir: Path
    db_path: Path


def get_settings() -> Settings:
    """默认设置（可用环境变量覆写，便于本地多工作区调试）。"""
    root = Path(os.environ.get("LAYOUT_PROJECT_ROOT", PROJECT_ROOT)).resolve()
    return Settings(
        project_root=root,
        benchmarks_dir=Path(os.environ.get("LAYOUT_BENCHMARKS_DIR", root / "cases" / "benchmarks")),
        examples_dir=Path(os.environ.get("LAYOUT_EXAMPLES_DIR", root / "cases" / "examples")),
        workspaces_dir=Path(os.environ.get("LAYOUT_WORKSPACES_DIR", root / "output" / "workspaces")),
        db_path=Path(os.environ.get("LAYOUT_DB_PATH", root / "output" / "layout.db")),
    )


def get_store(settings: Settings = Depends(get_settings)) -> Iterator[LayoutStore]:
    """每个请求一个 SQLite 会话，退出时关闭。"""
    store = LayoutStore(settings.db_path)
    try:
        yield store
    finally:
        store.close()


def workspace_write_lock(case_id: str, settings: Settings = Depends(get_settings)) -> Iterator[None]:
    """工作区案例写入门禁（阶段 7A-2b）。

    作为**路由级依赖**挂在全部会改写 ``output/workspaces/<case_id>/`` 的入口上：
    临界区覆盖「进入写前检查 → 文件读写 / 暂存校验 → 原子落盘 / 目录替换结束」。
    锁按规范绝对路径（Windows 归一大小写）取用且可重入，因此与引擎层
    （``write_case_package`` / ``update_workspace_case_anchors`` / ``import_excel``）嵌套获取安全。
    """
    with workspace_case_write_lock(settings.workspaces_dir / case_id):
        yield


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def validate_identifier(value: str, name: str) -> str:
    """校验 ``case_id`` / ``scenario_id`` / ``newScenarioId``，非法一律 400。"""
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ApiError(
            400,
            "INVALID_PATH_PARAM",
            f"{name} 仅允许字母、数字、下划线与连字符（1–64 字符），收到：{value!r}",
        )
    return value


def subjective_mode_or_400(value: str | None) -> str | None:
    if value is None:
        return None
    if value not in SUBJECTIVE_MODES:
        raise ApiError(
            400,
            "INVALID_PARAMETER",
            f"subjectiveMode 仅支持 {list(SUBJECTIVE_MODES)}，收到：{value!r}",
        )
    return value


def now_iso() -> str:
    """带本地时区偏移的 ISO-8601 时间戳（与基准主锚点时间格式一致）。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def issues_to_dicts(issues: list[ContractIssue]) -> list[dict[str, str]]:
    return [issue.to_dict() for issue in issues]


def raise_contract_violation(issues: list[ContractIssue], message: str) -> None:
    """契约门禁未通过：固定 422 + ``CONTRACT_VIOLATION``，磁盘保持原样。"""
    raise ApiError(422, "CONTRACT_VIOLATION", message, issues_to_dicts(issues))


def dump_json_bytes(payload: Any) -> bytes:
    """统一序列化（缩进 2、非 ASCII 原样），草稿预览哈希与落盘哈希因此完全一致。"""
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(dump_json_bytes(payload))
    tmp.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# 案例与情景定位
# ---------------------------------------------------------------------------


def is_case_dir(path: Path) -> bool:
    return path.is_dir() and all((path / name).exists() for name in CASE_REQUIRED_FILES)


def case_dirs(settings: Settings, case_id: str | None = None) -> list[tuple[str, Path]]:
    """按 ``benchmark → example → workspace`` 顺序枚举案例目录。"""
    found: list[tuple[str, Path]] = []
    for source, base in (
        (SOURCE_BENCHMARK, settings.benchmarks_dir),
        (SOURCE_EXAMPLE, settings.examples_dir),
        (SOURCE_WORKSPACE, settings.workspaces_dir),
    ):
        if not base.is_dir():
            continue
        for candidate in sorted(p for p in base.iterdir() if p.is_dir()):
            if case_id is not None and candidate.name != case_id:
                continue
            if is_case_dir(candidate):
                found.append((source, candidate))
    return found


def list_case_summaries(settings: Settings) -> list[dict[str, Any]]:
    """合并三类根目录的案例摘要（不加载完整案例包，避免列表接口触发全量校验）。"""
    merged: dict[str, dict[str, Any]] = {}
    for source, case_dir in case_dirs(settings):
        meta = read_yaml(case_dir / "case.yaml")
        scenarios_dir = case_dir / "scenarios"
        scenario_ids = (
            sorted(p.name for p in scenarios_dir.iterdir() if p.is_dir()) if scenarios_dir.is_dir() else []
        )
        entry = merged.setdefault(
            case_dir.name,
            {
                "caseId": case_dir.name,
                "caseName": str(meta.get("caseName") or case_dir.name),
                "source": source,
                "isReadOnly": True,
                "hasWorkspace": False,
                "_scenarioIds": set(),
            },
        )
        if source == SOURCE_WORKSPACE:
            entry["hasWorkspace"] = True
            entry["isReadOnly"] = False
        entry["_scenarioIds"].update(scenario_ids)

    summaries: list[dict[str, Any]] = []
    for entry in merged.values():
        scenario_ids = entry.pop("_scenarioIds")
        entry["scenarioCount"] = len(scenario_ids)
        summaries.append(entry)
    return summaries


def load_package(case_dir: Path) -> CasePackage:
    """加载案例包；契约或隔离门禁未通过时转成 422 错误信封。"""
    try:
        return load_case(case_dir)
    except ContractViolationError as exc:
        raise ApiError(
            422,
            "CONTRACT_VIOLATION",
            f"案例包契约校验未通过：{case_dir.name}",
            exc.to_dicts(),
        ) from exc
    except FileNotFoundError as exc:
        raise ApiError(404, "CASE_NOT_FOUND", str(exc)) from exc


@dataclass
class CaseLocator:
    """同一 ``case_id`` 的只读包与工作区包集合。"""

    case_id: str
    read_only: list[tuple[str, CasePackage]]
    workspace: CasePackage | None

    @property
    def primary(self) -> CasePackage:
        """展示用主包：工作区优先（含草稿新增锚点），否则取首个只读包。"""
        if self.workspace is not None:
            return self.workspace
        return self.read_only[0][1]

    def packages(self) -> list[tuple[str, CasePackage]]:
        return [*self.read_only, *([(SOURCE_WORKSPACE, self.workspace)] if self.workspace else [])]

    def scenario_ids(self) -> list[str]:
        ids: list[str] = []
        for _source, package in self.packages():
            for scenario_id in package.scenarios:
                if scenario_id not in ids:
                    ids.append(scenario_id)
        return ids


def resolve_case(settings: Settings, case_id: str) -> CaseLocator:
    validate_identifier(case_id, "case_id")
    read_only: list[tuple[str, CasePackage]] = []
    workspace: CasePackage | None = None
    for source, case_dir in case_dirs(settings, case_id):
        package = load_package(case_dir)
        if source == SOURCE_WORKSPACE:
            workspace = package
        else:
            read_only.append((source, package))
    if not read_only and workspace is None:
        raise ApiError(404, "CASE_NOT_FOUND", f"案例不存在：{case_id}")
    return CaseLocator(case_id=case_id, read_only=read_only, workspace=workspace)


@dataclass(frozen=True)
class ScenarioRef:
    """单个情景及其归属包与读写属性。"""

    package: CasePackage
    scenario: ScenarioPackage
    is_read_only: bool
    source: str


def resolve_scenario(locator: CaseLocator, scenario_id: str) -> ScenarioRef:
    """工作区草稿优先；仅存在于只读根目录的情景返回 ``is_read_only=True``。"""
    validate_identifier(scenario_id, "scenario_id")
    if locator.workspace is not None and scenario_id in locator.workspace.scenarios:
        return ScenarioRef(
            package=locator.workspace,
            scenario=locator.workspace.scenario(scenario_id),
            is_read_only=False,
            source=SOURCE_WORKSPACE,
        )
    for source, package in locator.read_only:
        if scenario_id in package.scenarios:
            return ScenarioRef(
                package=package,
                scenario=package.scenario(scenario_id),
                is_read_only=True,
                source=source,
            )
    raise ApiError(
        404,
        "SCENARIO_NOT_FOUND",
        f"案例 {locator.case_id} 中不存在情景：{scenario_id}",
    )


class MergedCase:
    """跨只读/工作区包的情景聚合视图。

    ``engine.solvers.evaluator.compare()`` 与 ``report_exporter.render_html()`` 只依赖
    ``case_id`` / ``case_meta`` / ``anchors`` / ``scenario(sid)`` / ``assumption_value(key)``；
    本代理让基准原始情景与草稿情景可以在同一次对比中并存，而各自评估仍使用归属包的锚点，
    因此只读基准的指标不会被草稿新增锚点污染。
    """

    def __init__(self, locator: CaseLocator):
        self._locator = locator
        base = locator.read_only[0][1] if locator.read_only else locator.primary
        self.case_id = locator.case_id
        self.case_meta = base.case_meta
        self.case_dir = base.case_dir
        self.anchors = locator.primary.anchors
        self.assumptions = locator.primary.assumptions

    def scenario(self, scenario_id: str) -> ScenarioPackage:
        return resolve_scenario(self._locator, scenario_id).scenario

    def assumption_value(self, assumption_key: str, default: Any = None) -> Any:
        for _source, package in self._locator.packages():
            for item in package.assumptions.get("assumptions", []) or []:
                if item.get("assumptionKey") == assumption_key:
                    return item.get("value")
        return default


# ---------------------------------------------------------------------------
# 评估结果序列化
# ---------------------------------------------------------------------------


def evaluation_payload(result: EvaluationResult) -> dict[str, Any]:
    """把 ``EvaluationResult`` 转成接口约定的评估结构（键名与阶段 1 引擎输出严格一致）。

    阶段 7A-1 兼容扩展：附带 ``policyVersion`` / ``periodMeta``（回执内已含
    ``configSnapshot`` 与 ``metricSummary``）。
    """
    receipt = result.receipt
    period_key = str((receipt.get("configSnapshot") or {}).get("evaluationPeriod") or "")
    return {
        "receipt": receipt,
        "policyVersion": receipt.get("policyVersion"),
        "periodMeta": metric_policy.PERIOD_META.get(period_key),
        "flows": [flow_to_dict(flow) for flow in result.flows],
        "edgeLoads": [edge.to_dict() for edge in result.edge_loads],
        "heatmapSummary": [station.to_dict() for station in result.heatmap_summary],
        "warnings": list(result.warnings),
    }


def receipt_with_draft_hash(receipt: dict[str, Any], draft_layout: dict[str, Any]) -> dict[str, Any]:
    """草稿试算不落盘，因此用草稿序列化字节的 SHA-256 覆盖 ``layout2dViewSha256``。

    落盘时使用同一序列化函数，故该哈希与后续 ``PUT .../views/layout_2d`` 成功后的
    ``inputHashes.layout2dViewSha256`` 完全一致；``receiptId`` 仍为引擎生成的预览编号。
    覆盖后重新过一遍回执 Schema，不通过则保持引擎原值。
    """
    hashes = dict(receipt.get("inputHashes", {}))
    hashes["layout2dViewSha256"] = sha256_bytes(dump_json_bytes(draft_layout))
    candidate = dict(receipt)
    candidate["inputHashes"] = hashes
    if validate_receipt(candidate):
        return receipt
    return candidate


def scenario_with_layout(scenario: ScenarioPackage, layout: dict[str, Any]) -> ScenarioPackage:
    """构造仅替换 ``layout_2d`` 的内存情景包（不触碰磁盘）。"""
    views = dict(scenario.views)
    views["layout_2d"] = layout
    return ScenarioPackage(
        scenario_id=scenario.scenario_id,
        scenario_dir=scenario.scenario_dir,
        meta=scenario.meta,
        views=views,
        view_paths=dict(scenario.view_paths),
    )


def validate_case_roots(settings: Settings, case_id: str) -> list[dict[str, str]]:
    """对同一 ``case_id`` 的所有根目录执行全量契约与隔离校验，返回带来源前缀的 issues。"""
    validate_identifier(case_id, "case_id")
    roots = case_dirs(settings, case_id)
    if not roots:
        raise ApiError(404, "CASE_NOT_FOUND", f"案例不存在：{case_id}")
    issues: list[dict[str, str]] = []
    for source, case_dir in roots:
        for issue in validate_case_package(case_dir):
            issues.append({"code": issue.code, "path": f"{source}:{issue.path}", "message": issue.message})
    return issues
