"""最小 SQLite 持久化存储（阶段 1 + 阶段 3A 增量表）。

仅使用 Python 标准库 ``sqlite3``。保存确定性计算回执（原始 JSON 负载）、多方案
对比报告索引，以及阶段 3A 新增的异步寻优任务（``solver_jobs``）与治理签认台账
（``governance_reviews``）。

并发注意：异步求解线程**不得跨线程复用** FastAPI 请求线程的 ``sqlite3.Connection``；
每个后台线程须自行打开短生命周期 :class:`LayoutStore`。本类在打开连接时统一启用
``journal_mode=WAL`` 与 ``busy_timeout=5000``，并以进程内互斥锁串行化 WAL 切换，
以降低读写互斥与并发冷建库导致的 ``database is locked``。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# 并发冷建库时 journal_mode=WAL 切换需要排他锁，且 busy_timeout 对该操作不生效；
# 用进程内互斥锁串行化切换，避免多连接同时切 WAL 直接撞 SQLITE_BUSY。
_WAL_SWITCH_LOCK = threading.Lock()

#: 治理签认「最新一条」的**唯一**排序定义（阶段 7A-1 第三次复审规范建议 4）：
#: 只读导出与存储层共用同一排序条件，避免两处各自维护；同秒多次签认以 ``rowid`` 倒序兜底，
#: 保证取到**最后写入**的那条。
GOVERNANCE_LATEST_ORDER_BY = "ORDER BY created_at DESC, rowid DESC"


def latest_governance_review_readonly(
    db_path: str | Path, case_id: str, scenario_id: str
) -> dict[str, Any] | None:
    """只读连接取某情景**最新一条**治理审查负载（与 :meth:`LayoutStore.latest_governance_review` 同序）。

    阶段 7A-1 第二次复审规范建议 #2：只读导出与存储层共享同一「最新签认」查询。
    只读消费**不得触发建库或升级**：无库文件、无 ``governance_reviews`` 表均返回 ``None``；
    同秒多次签认以 ``rowid`` 倒序兜底，保证取到最后写入的那条。
    """
    path = Path(db_path)
    if not path.is_file():
        return None
    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='governance_reviews'"
        ).fetchone()
        row = (
            connection.execute(
                "SELECT payload FROM governance_reviews WHERE case_id=? AND scenario_id=? "
                f"{GOVERNANCE_LATEST_ORDER_BY} LIMIT 1",
                (case_id, scenario_id),
            ).fetchone()
            if exists
            else None
        )
    finally:
        connection.close()
    if not row:
        return None
    return json.loads(row[0])


class LayoutStore:
    """Layout 本地项目数据库（默认 ``output/layout.db``）。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # busy_timeout 必须先于 journal_mode=WAL 生效：多并发首次冷建库切 WAL 时，
        # 若先切 WAL 再设超时，等待锁的连接仍按默认 0 超时直接撞锁报错。
        self._conn.execute("PRAGMA busy_timeout=5000")
        # journal_mode 切换需排他锁且 busy_timeout 对其不生效，进程内串行化避免 SQLITE_BUSY。
        with _WAL_SWITCH_LOCK:
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    # -- 生命周期 ---------------------------------------------------------

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS receipts (
                receipt_id      TEXT PRIMARY KEY,
                case_id         TEXT NOT NULL,
                scenario_id     TEXT NOT NULL,
                engine_version  TEXT NOT NULL,
                computed_at     TEXT NOT NULL,
                anchor_sha256   TEXT NOT NULL,
                layout_sha256   TEXT NOT NULL,
                payload         TEXT NOT NULL,
                stored_at       TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_receipts_case_scenario
                ON receipts (case_id, scenario_id, computed_at);

            CREATE TABLE IF NOT EXISTS comparisons (
                comparison_id   INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id         TEXT NOT NULL,
                created_at      TEXT NOT NULL,
                payload         TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS solver_jobs (
                job_id          TEXT PRIMARY KEY,
                case_id         TEXT NOT NULL,
                scenario_id     TEXT NOT NULL,
                solver_method   TEXT NOT NULL,
                status          TEXT NOT NULL,  -- queued | running | completed | failed | cancelled
                request_payload TEXT NOT NULL,
                result_payload  TEXT,
                error_message   TEXT,
                created_at      TEXT NOT NULL,
                updated_at      TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_solver_jobs_case_scenario
                ON solver_jobs (case_id, scenario_id, created_at);

            CREATE TABLE IF NOT EXISTS governance_reviews (
                review_id          TEXT PRIMARY KEY,
                case_id            TEXT NOT NULL,
                scenario_id        TEXT NOT NULL,
                receipt_id         TEXT NOT NULL,
                anchor_sha256      TEXT NOT NULL,
                assumptions_sha256 TEXT NOT NULL,
                layout_sha256      TEXT NOT NULL,
                gate_status        TEXT NOT NULL,  -- pending | cleared | stale
                review_mode        TEXT NOT NULL,  -- deterministic_only | llm_assisted
                payload            TEXT NOT NULL,
                created_at         TEXT NOT NULL,
                updated_at         TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_governance_reviews_case_scenario
                ON governance_reviews (case_id, scenario_id, created_at);

            CREATE TABLE IF NOT EXISTS simio_runs (
                run_id           TEXT PRIMARY KEY,
                case_id          TEXT NOT NULL,
                scenario_id      TEXT NOT NULL,
                source_run_id    TEXT,
                model_version    TEXT,
                source_timestamp TEXT,
                anchor_sha256    TEXT NOT NULL,
                layout_sha256    TEXT NOT NULL,
                payload          TEXT NOT NULL,
                stored_at        TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_simio_runs_case_scenario
                ON simio_runs (case_id, scenario_id, stored_at);
            """
        )
        self._conn.commit()
        self._ensure_7a_columns()

    #: 阶段 7A-1 幂等补列（旧库升级；旧行默认空串，**禁止用当前配置倒填历史**）
    _7A_COLUMNS: dict[str, tuple[str, ...]] = {
        "receipts": ("effective_config_sha256", "demand_override_sha256"),
        "governance_reviews": ("effective_config_sha256", "demand_override_sha256"),
        "simio_runs": ("effective_config_sha256", "demand_override_sha256"),
    }

    def _ensure_7a_columns(self) -> None:
        """对既有表幂等补齐阶段 7A-1 的两个摘要列（重复初始化正常，不改写历史行）。

        并发初始化（多线程各自新建连接）时两个连接可能同时判定缺列并各自 ``ALTER TABLE``，
        后者会抛 ``duplicate column name``；此处按「已存在即视为成功」收敛，保证幂等且不 500。
        """
        for table, columns in self._7A_COLUMNS.items():
            for column in columns:
                existing = {
                    str(row["name"])
                    for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if column in existing:
                    continue
                try:
                    self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                    )
                except sqlite3.OperationalError as exc:  # 并发补列竞态：另一连接已补齐
                    if "duplicate column" not in str(exc).lower():
                        raise
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "LayoutStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- 回执 -------------------------------------------------------------

    def save_receipt(self, receipt: dict[str, Any]) -> str:
        """保存计算回执，返回**实际入库**的 receiptId（正文编号与主键必须一致）。

        阶段 7A-1 返修语义：

        - 同编号且负载逐字节相同 → 幂等，直接返回原编号（旧载荷字节不变）；
        - 同编号但内容不同 → **保留原记录**，为新负载生成独立编号（``<原编号>-2``、``-3``…），
          并**先确定最终编号再序列化正文**，使 ``receipts.receipt_id`` 与正文 ``receiptId``
          逐位一致（否则按正文编号反查会取回旧记录，回执无法复现）。

        最终编号会同步写回传入的 ``receipt["receiptId"]``，使接口层与 CLI 返回的回执编号
        与入库主键一致（调用方无须再自行改写）。
        """
        hashes = receipt.get("inputHashes", {}) or {}
        receipt_id = str(receipt["receiptId"])
        payload = json.dumps(receipt, ensure_ascii=False, sort_keys=True)

        existing = self._conn.execute(
            "SELECT payload FROM receipts WHERE receipt_id = ?", (receipt_id,)
        ).fetchone()
        if existing is not None:
            if str(existing["payload"]) == payload:
                return receipt_id  # 幂等：旧载荷字节保持不变
            suffix = 2
            while True:
                candidate = f"{receipt_id}-{suffix}"
                clash = self._conn.execute(
                    "SELECT 1 FROM receipts WHERE receipt_id = ?", (candidate,)
                ).fetchone()
                if clash is None:
                    receipt_id = candidate
                    break
                suffix += 1
            # 先确定最终编号，再序列化正文：主键与正文编号必须一致
            receipt["receiptId"] = receipt_id
            payload = json.dumps(receipt, ensure_ascii=False, sort_keys=True)

        self._conn.execute(
            """
            INSERT INTO receipts
                (receipt_id, case_id, scenario_id, engine_version, computed_at,
                 anchor_sha256, layout_sha256, effective_config_sha256, demand_override_sha256,
                 payload, stored_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt_id,
                receipt["caseId"],
                receipt["scenarioId"],
                receipt["engineVersion"],
                receipt["computedAt"],
                str(hashes.get("anchorSha256", "")),
                str(hashes.get("layout2dViewSha256", "")),
                str(hashes.get("effectiveConfigSha256") or ""),
                str(hashes.get("demandOverrideSha256") or ""),
                payload,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        self._conn.commit()
        return receipt_id

    def get_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT payload FROM receipts WHERE receipt_id = ?", (receipt_id,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_receipts(self, case_id: str | None = None, scenario_id: str | None = None) -> list[dict[str, Any]]:
        """列出回执摘要（不含完整 metrics 负载），按计算时间倒序。"""
        sql = (
            "SELECT receipt_id, case_id, scenario_id, engine_version, computed_at, "
            "anchor_sha256, layout_sha256, effective_config_sha256, demand_override_sha256, "
            "stored_at FROM receipts"
        )
        clauses: list[str] = []
        params: list[Any] = []
        if case_id is not None:
            clauses.append("case_id = ?")
            params.append(case_id)
        if scenario_id is not None:
            clauses.append("scenario_id = ?")
            params.append(scenario_id)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY computed_at DESC, receipt_id ASC"
        return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def latest_receipt(self, case_id: str, scenario_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            """
            SELECT payload FROM receipts
            WHERE case_id = ? AND scenario_id = ?
            ORDER BY computed_at DESC, stored_at DESC LIMIT 1
            """,
            (case_id, scenario_id),
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    # -- 对比报告 ---------------------------------------------------------

    def save_comparison(self, case_id: str, payload: dict[str, Any]) -> int:
        cur = self._conn.execute(
            "INSERT INTO comparisons (case_id, created_at, payload) VALUES (?, ?, ?)",
            (case_id, datetime.now(timezone.utc).isoformat(timespec="seconds"), json.dumps(payload, ensure_ascii=False)),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def latest_comparison(self, case_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT payload FROM comparisons WHERE case_id = ? ORDER BY comparison_id DESC LIMIT 1",
            (case_id,),
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    # -- 异步寻优任务（阶段 3A） -------------------------------------------

    @staticmethod
    def _job_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "jobId": row["job_id"],
            "caseId": row["case_id"],
            "scenarioId": row["scenario_id"],
            "solverMethod": row["solver_method"],
            "status": row["status"],
            "requestPayload": json.loads(row["request_payload"]),
            "resultPayload": json.loads(row["result_payload"]) if row["result_payload"] else None,
            "errorMessage": row["error_message"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def save_job(self, job: dict[str, Any]) -> str:
        """保存（或覆盖同 jobId 的）寻优任务记录，返回 jobId。"""
        self._conn.execute(
            """
            INSERT OR REPLACE INTO solver_jobs
                (job_id, case_id, scenario_id, solver_method, status,
                 request_payload, result_payload, error_message, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(job["jobId"]),
                str(job["caseId"]),
                str(job["scenarioId"]),
                str(job["solverMethod"]),
                str(job["status"]),
                json.dumps(job.get("requestPayload") or {}, ensure_ascii=False),
                json.dumps(job["resultPayload"], ensure_ascii=False) if job.get("resultPayload") else None,
                job.get("errorMessage"),
                str(job["createdAt"]),
                str(job["updatedAt"]),
            ),
        )
        self._conn.commit()
        return str(job["jobId"])

    def update_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        result_payload: dict[str, Any] | None = None,
        error_message: str | None = None,
        updated_at: str | None = None,
    ) -> None:
        """局部更新任务状态 / 结果 / 错误信息（未传入的字段保持不变）。"""
        assignments: list[str] = []
        params: list[Any] = []
        if status is not None:
            assignments.append("status = ?")
            params.append(status)
        if result_payload is not None:
            assignments.append("result_payload = ?")
            params.append(json.dumps(result_payload, ensure_ascii=False))
        if error_message is not None:
            assignments.append("error_message = ?")
            params.append(error_message)
        assignments.append("updated_at = ?")
        params.append(updated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"))
        params.append(job_id)
        self._conn.execute(
            f"UPDATE solver_jobs SET {', '.join(assignments)} WHERE job_id = ?",
            params,
        )
        self._conn.commit()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM solver_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._job_row(row) if row else None

    def list_jobs(
        self, case_id: str | None = None, scenario_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM solver_jobs"
        clauses: list[str] = []
        params: list[Any] = []
        if case_id is not None:
            clauses.append("case_id = ?")
            params.append(case_id)
        if scenario_id is not None:
            clauses.append("scenario_id = ?")
            params.append(scenario_id)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, job_id ASC LIMIT ?"
        params.append(int(limit))
        return [self._job_row(row) for row in self._conn.execute(sql, params).fetchall()]

    # -- 治理审查与签认台账（阶段 3A） -------------------------------------

    @staticmethod
    def _review_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "reviewId": row["review_id"],
            "caseId": row["case_id"],
            "scenarioId": row["scenario_id"],
            "receiptId": row["receipt_id"],
            "anchorSha256": row["anchor_sha256"],
            "assumptionsSha256": row["assumptions_sha256"],
            "layoutSha256": row["layout_sha256"],
            "effectiveConfigSha256": row["effective_config_sha256"],
            "demandOverrideSha256": row["demand_override_sha256"],
            "gateStatus": row["gate_status"],
            "reviewMode": row["review_mode"],
            "payload": json.loads(row["payload"]),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def save_governance_review(self, review: dict[str, Any]) -> str:
        """保存（或覆盖同 reviewId 的）治理审查回执，返回 reviewId。"""
        bound = review.get("boundHashes", {}) or {}
        self._conn.execute(
            """
            INSERT OR REPLACE INTO governance_reviews
                (review_id, case_id, scenario_id, receipt_id, anchor_sha256,
                 assumptions_sha256, layout_sha256, effective_config_sha256, demand_override_sha256,
                 gate_status, review_mode, payload, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(review["reviewId"]),
                str(review["caseId"]),
                str(review["scenarioId"]),
                str(review["receiptId"]),
                str(bound.get("anchorSha256") or ""),
                str(bound.get("assumptionsSha256") or ""),
                str(bound.get("layout2dViewSha256") or ""),
                str(bound.get("effectiveConfigSha256") or ""),
                str(bound.get("demandOverrideSha256") or ""),
                str(review["gateStatus"]),
                str(review["reviewMode"]),
                json.dumps(review, ensure_ascii=False),
                str(review["createdAt"]),
                str(review["updatedAt"]),
            ),
        )
        self._conn.commit()
        return str(review["reviewId"])

    def update_governance_review(
        self,
        review_id: str,
        *,
        gate_status: str | None = None,
        payload: dict[str, Any] | None = None,
        updated_at: str | None = None,
    ) -> None:
        """局部更新审查的门控状态与负载（签认后回写）。"""
        assignments: list[str] = []
        params: list[Any] = []
        if gate_status is not None:
            assignments.append("gate_status = ?")
            params.append(gate_status)
        if payload is not None:
            assignments.append("payload = ?")
            params.append(json.dumps(payload, ensure_ascii=False))
        assignments.append("updated_at = ?")
        params.append(updated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"))
        params.append(review_id)
        self._conn.execute(
            f"UPDATE governance_reviews SET {', '.join(assignments)} WHERE review_id = ?",
            params,
        )
        self._conn.commit()

    def get_governance_review(self, review_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM governance_reviews WHERE review_id = ?", (review_id,)
        ).fetchone()
        return self._review_row(row) if row else None

    def list_governance_reviews(
        self, case_id: str, scenario_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        """按创建时间倒序列出某情景的治理审查记录。

        同秒创建的记录以 ``rowid`` 倒序兜底：``latest_governance_review`` 必须返回**最后写入**
        的那条，否则同一秒内先后发起的两次审查会让正式报告取到较早的签认。
        """
        rows = self._conn.execute(
            f"""
            SELECT * FROM governance_reviews
            WHERE case_id = ? AND scenario_id = ?
            {GOVERNANCE_LATEST_ORDER_BY} LIMIT ?
            """,
            (case_id, scenario_id, int(limit)),
        ).fetchall()
        return [self._review_row(row) for row in rows]

    def latest_governance_review(self, case_id: str, scenario_id: str) -> dict[str, Any] | None:
        reviews = self.list_governance_reviews(case_id, scenario_id, limit=1)
        return reviews[0] if reviews else None

    # -- Simio 仿真回传台账（阶段 6A-1） ----------------------------------

    @staticmethod
    def _simio_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "runId": row["run_id"],
            "caseId": row["case_id"],
            "scenarioId": row["scenario_id"],
            "sourceRunId": row["source_run_id"],
            "modelVersion": row["model_version"],
            "sourceTimestamp": row["source_timestamp"],
            "anchorSha256": row["anchor_sha256"],
            "layoutSha256": row["layout_sha256"],
            "effectiveConfigSha256": row["effective_config_sha256"],
            "demandOverrideSha256": row["demand_override_sha256"],
            "payload": json.loads(row["payload"]),
            "storedAt": row["stored_at"],
        }

    def save_simio_run(self, row: dict[str, Any]) -> str:
        """保存（或覆盖同 runId 的）Simio 回传记录，返回 runId。

        记录必须绑定当时的 ``anchorSha256`` 与 ``layout2dViewSha256``（阶段 7A-1 起另含
        ``effectiveConfigSha256`` / ``demandOverrideSha256``），供 ``#10`` 对比实时判定
        ``isStale``（任一变化即失效）。
        """
        bound = row.get("boundHashes") or {}
        self._conn.execute(
            """
            INSERT OR REPLACE INTO simio_runs
                (run_id, case_id, scenario_id, source_run_id, model_version,
                 source_timestamp, anchor_sha256, layout_sha256, effective_config_sha256,
                 demand_override_sha256, payload, stored_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(row["runId"]),
                str(row["caseId"]),
                str(row["scenarioId"]),
                row.get("sourceRunId"),
                row.get("modelVersion"),
                row.get("sourceTimestamp"),
                str(row.get("anchorSha256") or bound.get("anchorSha256") or ""),
                str(row.get("layoutSha256") or bound.get("layout2dViewSha256") or ""),
                # 阶段 7A-1：列为 NOT NULL DEFAULT ''，合法 null 落空串；
                # 「回传包是否声明过该指纹」由 payload.boundHashes 承载（缺键 = 历史未核验）
                str(row.get("effectiveConfigSha256") or bound.get("effectiveConfigSha256") or ""),
                str(row.get("demandOverrideSha256") or bound.get("demandOverrideSha256") or ""),
                json.dumps(row.get("payload") or {}, ensure_ascii=False),
                str(row["storedAt"]),
            ),
        )
        self._conn.commit()
        return str(row["runId"])

    def get_simio_run(self, run_id: str) -> dict[str, Any] | None:
        """按 ``runId`` 回读单条 Simio 回传记录。"""
        row = self._conn.execute(
            "SELECT * FROM simio_runs WHERE run_id = ?", (str(run_id),)
        ).fetchone()
        return self._simio_row(row) if row else None

    def find_simio_run_by_fingerprint(
        self, case_id: str, scenario_id: str, verification_fingerprint: str
    ) -> dict[str, Any] | None:
        """按核验上下文指纹查找既有等价 Simio 记录（普通重试跨日/A→B→A 幂等返回原记录）。"""
        if not verification_fingerprint:
            return None
        rows = self._conn.execute(
            """
            SELECT * FROM simio_runs
            WHERE case_id = ? AND scenario_id = ?
            ORDER BY stored_at ASC, rowid ASC
            """,
            (case_id, scenario_id),
        ).fetchall()
        for row in rows:
            parsed = self._simio_row(row)
            if str((parsed.get("payload") or {}).get("verificationFingerprint") or "") == verification_fingerprint:
                return parsed
        return None

    def latest_simio_run(self, case_id: str, scenario_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            """
            SELECT * FROM simio_runs
            WHERE case_id = ? AND scenario_id = ?
            ORDER BY stored_at DESC, rowid DESC LIMIT 1
            """,
            (case_id, scenario_id),
        ).fetchone()
        return self._simio_row(row) if row else None

    def list_simio_runs(self, case_id: str, scenario_id: str | None = None) -> list[dict[str, Any]]:
        """按入库时间倒序列出 Simio 回传记录（``scenario_id`` 为空时列出整个案例）。"""
        sql = "SELECT * FROM simio_runs WHERE case_id = ?"
        params: list[Any] = [case_id]
        if scenario_id is not None:
            sql += " AND scenario_id = ?"
            params.append(scenario_id)
        sql += " ORDER BY stored_at DESC, rowid DESC"
        return [self._simio_row(row) for row in self._conn.execute(sql, params).fetchall()]

    def delete_simio_run(self, run_id: str) -> int:
        """撤销一条 Simio 回传记录（阶段 7A-1 第五次复审规格 7：失败操作不得占用成功记录）。

        跨存储逻辑更新失败回滚时调用：磁盘已回到旧状态，数据库中本次已提交的行必须一并撤销，
        否则重试会命中重复记录而实际仍是旧版本。返回删除行数。
        """
        cursor = self._conn.execute("DELETE FROM simio_runs WHERE run_id = ?", (str(run_id),))
        self._conn.commit()
        return int(cursor.rowcount or 0)

    # -- 情景级联清理 -----------------------------------------------------

    def delete_scenario_records(self, case_id: str, scenario_id: str) -> dict[str, int]:
        """按 ``(case_id, scenario_id)`` 清理该情景的回执 / 寻优任务 / 治理审查 / Simio 台账记录。

        删除工作区情景时调用：避免同 ID 情景重建后读到已删除情景的历史记录
        （含 ``simio_runs`` 中的 Simio 回传台账，否则同名重建会读到幽灵仿真记录）。
        ``comparisons`` 为案例级快照，不在此清理。返回各表删除行数。
        """
        removed: dict[str, int] = {}
        for table in ("receipts", "solver_jobs", "governance_reviews", "simio_runs"):
            cursor = self._conn.execute(
                f"DELETE FROM {table} WHERE case_id = ? AND scenario_id = ?",
                (case_id, scenario_id),
            )
            removed[table] = int(cursor.rowcount or 0)
        self._conn.commit()
        return removed
