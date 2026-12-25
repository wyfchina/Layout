"""数字一致性护栏（阶段 3A）。

对 LLM 返回的每一段文本执行正则数值抽取（含千分位、小数与百分数），并与白名单数值集合
比对：绝对容差 ``0.05`` 或相对误差 ``0.5%``。一旦检出疑似编造或错引的数字，立即判定
该段文本不可用，由调用方回退到确定性模板并记录 ``llmFallbackReason = "NUMERIC_MISMATCH"``。

白名单来源：权威回执、对比结论、通道负荷、交叉冲突、流线明细、设备参数与案例元信息中的
全部数值，外加确定性模板文本中已出现的数值（保证模板里的门槛常量不会被误判为编造）。

``0–9`` 个位数默认放行（「第 N 项/步/条」等序数与无量纲散文计数），仅当紧跟业务/物理量纲
且无「第」前缀时纳入白名单核验（设计文档 v0.4 §4.4）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

#: 绝对容差与相对误差
ABS_TOLERANCE = 0.05
REL_TOLERANCE = 0.005
#: 0–9 个位数默认放行（序数与无量纲散文计数），仅紧跟业务/物理量纲且无「第」前缀时纳入核验
IGNORED_SMALL_INTEGERS = frozenset(range(0, 10))

DATE_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?)?"
)
TIME_PATTERN = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?")
#: 标识符（含字母的编号，如 pr-07、eqp-forklift-2t、s02）不参与数值抽取
IDENTIFIER_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]*")
NUMBER_PATTERN = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?%?")

#: 业务/物理量纲（中文），紧跟 0–9 个位数时须纳入白名单核验（设计文档 v0.4 §4.4）
CN_UNITS: tuple[str, ...] = (
    "台", "处", "条", "段", "个", "班", "年", "天", "日", "小时", "分钟", "秒", "米", "平方米",
    "平米", "元", "万元", "倍", "次", "车次", "件", "托", "吨", "千克", "公斤", "度",
)
#: 符号与英文量纲（英文单位须避免误匹配单词首字母）
SYMBOL_UNITS: tuple[str, ...] = ("%", "°", "m²", "㎡", "m2", "hr", "sec", "kg", "CNY", "m", "h", "s")
#: 紧跟数字时须保留、不得被标识符规则提前抹掉的英文单位（3 m、4 h、2s、5kg）
EN_UNIT_TOKENS = frozenset({"m", "h", "hr", "s", "sec", "kg", "CNY", "m2"})
#: 数值后紧跟（允许空白）的量纲
UNIT_AFTER_PATTERN = re.compile(r"\s*(?:" + "|".join(CN_UNITS + SYMBOL_UNITS) + r")(?![A-Za-z0-9_])")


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


def _mask_identifiers(text: str) -> str:
    """剔除含字母编号（pr-07、eqp-forklift-2t、s02），但保留紧跟数字的英文单位（3 m、5kg）。"""

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token in EN_UNIT_TOKENS and text[: match.start()].rstrip()[-1:].isdigit():
            return token
        return " "

    return IDENTIFIER_PATTERN.sub(_replace, text)


def _is_unit_bound(text: str, match: re.Match[str]) -> bool:
    """判断 0–9 个位数是否须核验：无「第」前缀且紧跟业务/物理量纲（设计文档 v0.4 §4.4）。"""
    if text[: match.start()].rstrip().endswith("第"):
        return False
    if match.group(0).endswith("%"):
        return True
    return UNIT_AFTER_PATTERN.match(text[match.end() :]) is not None


def extract_numbers(text: str) -> list[NumericToken]:
    """抽取文本中的数值（先剔除日期、时间与含字母编号，保留紧跟数字的英文单位）。"""
    cleaned = DATE_PATTERN.sub(" ", text)
    cleaned = TIME_PATTERN.sub(" ", cleaned)
    cleaned = _mask_identifiers(cleaned)

    tokens: list[NumericToken] = []
    for match in NUMBER_PATTERN.finditer(cleaned):
        raw = match.group(0)
        is_percent = raw.endswith("%")
        numeric = raw.rstrip("%").replace(",", "")
        try:
            value = float(numeric)
        except ValueError:  # pragma: no cover - 正则已保证可解析
            continue
        if (
            value.is_integer()
            and int(value) in IGNORED_SMALL_INTEGERS
            and not _is_unit_bound(cleaned, match)
        ):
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
