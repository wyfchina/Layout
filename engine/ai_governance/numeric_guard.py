"""数字一致性护栏（阶段 3A）。

对 LLM 返回的每一段文本执行正则数值抽取（含千分位、小数与百分数），并与白名单数值集合
比对：绝对容差 ``0.05`` 或相对误差 ``0.5%``。一旦检出疑似编造或错引的数字，立即判定
该段文本不可用，由调用方回退到确定性模板并记录 ``llmFallbackReason = "NUMERIC_MISMATCH"``。

白名单来源：权威回执、对比结论、通道负荷、交叉冲突、流线明细、设备参数与案例元信息中的
全部数值，外加确定性模板文本中已出现的数值（保证模板里的门槛常量不会被误判为编造）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

#: 绝对容差与相对误差
ABS_TOLERANCE = 0.05
REL_TOLERANCE = 0.005
#: 忽略纯计数/序号类小整数（0–9），避免「第 1 项」「3 条」等表述误报
IGNORED_SMALL_INTEGERS = frozenset(range(0, 10))

DATE_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?)?"
)
TIME_PATTERN = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?")
#: 标识符（含字母的编号，如 pr-07、eqp-forklift-2t、s02）不参与数值抽取
IDENTIFIER_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]*")
NUMBER_PATTERN = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?%?")


@dataclass(frozen=True)
class NumericToken:
    """从文本中抽取的一个数值。"""

    raw: str
    value: float
    is_percent: bool


@dataclass(frozen=True)
class GuardResult:
    """护栏判定结果。"""

    ok: bool
    mismatches: tuple[dict[str, Any], ...]
    reason: str | None


def extract_numbers(text: str) -> list[NumericToken]:
    """抽取文本中的数值（先剔除日期、时间与标识符）。"""
    cleaned = DATE_PATTERN.sub(" ", text)
    cleaned = TIME_PATTERN.sub(" ", cleaned)
    cleaned = IDENTIFIER_PATTERN.sub(" ", cleaned)

    tokens: list[NumericToken] = []
    for raw in NUMBER_PATTERN.findall(cleaned):
        is_percent = raw.endswith("%")
        numeric = raw.rstrip("%").replace(",", "")
        try:
            value = float(numeric)
        except ValueError:  # pragma: no cover - 正则已保证可解析
            continue
        if not is_percent and value.is_integer() and int(value) in IGNORED_SMALL_INTEGERS:
            continue
        tokens.append(NumericToken(raw=raw, value=value, is_percent=is_percent))
    return tokens


def _walk(value: Any, out: set[float]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        out.add(float(value))
        return
    if isinstance(value, str):
        out.update(token.value for token in extract_numbers(value))
        return
    if isinstance(value, Mapping):
        for item in value.values():
            _walk(item, out)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _walk(item, out)
        return


def build_whitelist(
    *structures: Any,
    extra_texts: Iterable[str] = (),
    abs_tolerance: float = ABS_TOLERANCE,
) -> set[float]:
    """构建白名单数值集合（结构化数据 + 确定性模板文本）。"""
    values: set[float] = set()
    for structure in structures:
        _walk(structure, values)
    for text in extra_texts:
        values.update(token.value for token in extract_numbers(text))
    return values


def _matches(value: float, whitelist: Iterable[float], abs_tolerance: float, rel_tolerance: float) -> bool:
    for candidate in (value, value / 100.0):
        for allowed in whitelist:
            tolerance = max(abs_tolerance, rel_tolerance * abs(allowed))
            if abs(candidate - allowed) <= tolerance:
                return True
    return False


def guard(
    text: str,
    whitelist: Iterable[float],
    *,
    abs_tolerance: float = ABS_TOLERANCE,
    rel_tolerance: float = REL_TOLERANCE,
) -> GuardResult:
    """校验文本中的全部数值是否可由白名单解释；不可解释即判定编造/错引。"""
    allowed = list(whitelist)
    mismatches = [
        {"raw": token.raw, "value": token.value, "isPercent": token.is_percent}
        for token in extract_numbers(text)
        if not _matches(token.value, allowed, abs_tolerance, rel_tolerance)
    ]
    return GuardResult(
        ok=not mismatches,
        mismatches=tuple(mismatches),
        reason=None if not mismatches else "NUMERIC_MISMATCH",
    )
