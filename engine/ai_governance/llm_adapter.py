"""可选 LLM 适配器（默认 ``deterministic_only``，零网络调用）。

仅当入参 ``mode="llm_assisted"`` 且同时配置环境变量 ``LAYOUT_LLM_BASE_URL``、
``LAYOUT_LLM_API_KEY``、``LAYOUT_LLM_MODEL`` 时，才经 ``httpx`` 调用 OpenAI 兼容接口
对确定性中文结论做**文案润色**；模型被严格禁止自行计算任何数字。

所有返回文本必须通过 :mod:`engine.ai_governance.numeric_guard` 数字护栏；超时、异常、
未配置密钥或护栏拦截时静默降级回确定性模板，并记录降级原因。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Iterable

from engine.ai_governance import numeric_guard

MODE_DETERMINISTIC_ONLY = "deterministic_only"
MODE_LLM_ASSISTED = "llm_assisted"
REVIEW_MODES: tuple[str, ...] = (MODE_DETERMINISTIC_ONLY, MODE_LLM_ASSISTED)

REQUIRED_ENV: tuple[str, ...] = ("LAYOUT_LLM_BASE_URL", "LAYOUT_LLM_API_KEY", "LAYOUT_LLM_MODEL")
DEFAULT_TIMEOUT_SEC = 20.0

SYSTEM_PROMPT = (
    "你是一名工厂布局评审文案润色助手。"
    "你只能在不改变任何数字、编号与单位的前提下润色中文表述，严禁自行计算或推测任何数值。"
)


@dataclass(frozen=True)
class LlmSettings:
    """LLM 连接配置（仅在三个环境变量齐备时构造）。"""

    base_url: str
    api_key: str
    model: str
    timeout_sec: float = DEFAULT_TIMEOUT_SEC


@dataclass(frozen=True)
class LlmOutcome:
    """一次模块润色的结果；``used=False`` 时调用方继续使用确定性模板。"""

    requested: bool
    used: bool
    text: str | None
    fallback_reason: str | None


def load_settings() -> LlmSettings | None:
    """读取环境变量配置；任一缺失即返回 ``None``（保持完全离线）。"""
    values = {key: os.environ.get(key) for key in REQUIRED_ENV}
    if not all(values.values()):
        return None
    timeout_raw = os.environ.get("LAYOUT_LLM_TIMEOUT_SEC")
    try:
        timeout_sec = float(timeout_raw) if timeout_raw else DEFAULT_TIMEOUT_SEC
    except ValueError:
        timeout_sec = DEFAULT_TIMEOUT_SEC
    return LlmSettings(
        base_url=str(values["LAYOUT_LLM_BASE_URL"]).rstrip("/"),
        api_key=str(values["LAYOUT_LLM_API_KEY"]),
        model=str(values["LAYOUT_LLM_MODEL"]),
        timeout_sec=timeout_sec,
    )


def build_prompt(module: str, deterministic_text: str) -> str:
    """构造润色提示词（明确禁止改数与改结论方向）。"""
    return (
        "请把下面这段确定性中文审查结论润色为更易读的表述。\n"
        "硬性要求：\n"
        "1. 不得新增、删除或修改任何数字；不得自行计算任何数值；\n"
        "2. 不得改变结论方向（不得把质询改为放行，也不得把参考建议改为强制要求）；\n"
        "3. 只输出润色后的中文段落，不要标题、不要解释。\n"
        f"模块：{module}\n"
        "原文：\n"
        f"{deterministic_text}"
    )


def _post_chat_completion(settings: LlmSettings, prompt: str) -> str:
    """调用 OpenAI 兼容 ``/chat/completions``（测试可替换本函数以模拟模型返回）。"""
    import httpx

    payload: dict[str, Any] = {
        "model": settings.model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }
    with httpx.Client(timeout=settings.timeout_sec) as client:
        response = client.post(
            f"{settings.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {settings.api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
    return str(data["choices"][0]["message"]["content"])


def enhance(
    *,
    module: str,
    deterministic_text: str,
    whitelist: Iterable[float],
    mode: str = MODE_DETERMINISTIC_ONLY,
) -> LlmOutcome:
    """按模式尝试润色；任何异常或护栏拦截都静默降级并返回原因。"""
    if mode != MODE_LLM_ASSISTED:
        return LlmOutcome(requested=False, used=False, text=None, fallback_reason=None)

    settings = load_settings()
    if settings is None:
        return LlmOutcome(requested=True, used=False, text=None, fallback_reason="LLM_NOT_CONFIGURED")

    try:
        text = _post_chat_completion(settings, build_prompt(module, deterministic_text))
    except Exception as exc:  # noqa: BLE001 - 任何异常都必须静默降级
        reason = "LLM_TIMEOUT" if "timeout" in type(exc).__name__.lower() else f"LLM_ERROR:{type(exc).__name__}"
        return LlmOutcome(requested=True, used=False, text=None, fallback_reason=reason)

    if not text or not text.strip():
        return LlmOutcome(requested=True, used=False, text=None, fallback_reason="LLM_EMPTY_RESPONSE")

    guard_result = numeric_guard.guard(text, whitelist)
    if not guard_result.ok:
        return LlmOutcome(requested=True, used=False, text=None, fallback_reason=guard_result.reason)

    return LlmOutcome(requested=True, used=True, text=text.strip(), fallback_reason=None)
