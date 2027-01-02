"""AI 调用治理与质询校验模块（阶段 3A 四模块分权治理）。

公开入口：

- :func:`engine.ai_governance.reviewer.run_review`：编排 4 个隔离模块并生成审查回执；
- :func:`engine.ai_governance.reviewer.acknowledge`：记录单条必答条目的人工签认；
- :func:`engine.ai_governance.reviewer.present` / :func:`engine.ai_governance.reviewer.review_summary`：
  门控状态机与哈希绑定失效判定；
- :func:`engine.ai_governance.snapshot.build_snapshot`：只读不可变输入快照。
"""

from engine.ai_governance.reviewer import (  # noqa: F401
    ACTION_LABELS,
    GATE_CLEARED,
    GATE_PENDING,
    GATE_STALE,
    MODULE_ORDER,
    VALID_ACTIONS,
    VERIFICATION_STALE,
    VERIFICATION_UNVERIFIED_HISTORY,
    VERIFICATION_VERIFIED,
    acknowledge,
    can_acknowledge,
    gate_status,
    is_stale,
    mandatory_finding_ids,
    present,
    review_summary,
    run_review,
    verification_state,
)
from engine.ai_governance.snapshot import BOUND_HASH_KEYS, GovernanceSnapshot, build_snapshot  # noqa: F401

__all__ = [
    "ACTION_LABELS",
    "BOUND_HASH_KEYS",
    "GATE_CLEARED",
    "GATE_PENDING",
    "GATE_STALE",
    "MODULE_ORDER",
    "VALID_ACTIONS",
    "VERIFICATION_STALE",
    "VERIFICATION_UNVERIFIED_HISTORY",
    "VERIFICATION_VERIFIED",
    "GovernanceSnapshot",
    "acknowledge",
    "build_snapshot",
    "can_acknowledge",
    "gate_status",
    "is_stale",
    "mandatory_finding_ids",
    "present",
    "review_summary",
    "run_review",
    "verification_state",
]
