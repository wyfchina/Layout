"""最小 SQLite 持久化存储（阶段 1）。

仅使用 Python 标准库 ``sqlite3``。保存确定性计算回执（原始 JSON 负载）与多方案
对比报告索引，用于 CLI 复算留档与后续阶段 2 Web 后端只读查询。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class LayoutStore:
    """Layout 本地项目数据库（默认 ``output/layout.db``）。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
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
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "LayoutStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- 回执 -------------------------------------------------------------

    def save_receipt(self, receipt: dict[str, Any]) -> str:
        """保存（或覆盖同 receiptId 的）计算回执，返回 receiptId。"""
        hashes = receipt.get("inputHashes", {})
        self._conn.execute(
            """
            INSERT OR REPLACE INTO receipts
                (receipt_id, case_id, scenario_id, engine_version, computed_at,
                 anchor_sha256, layout_sha256, payload, stored_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt["receiptId"],
                receipt["caseId"],
                receipt["scenarioId"],
                receipt["engineVersion"],
                receipt["computedAt"],
                str(hashes.get("anchorSha256", "")),
                str(hashes.get("layout2dViewSha256", "")),
                json.dumps(receipt, ensure_ascii=False, sort_keys=True),
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        self._conn.commit()
        return str(receipt["receiptId"])

    def get_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT payload FROM receipts WHERE receipt_id = ?", (receipt_id,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_receipts(self, case_id: str | None = None, scenario_id: str | None = None) -> list[dict[str, Any]]:
        """列出回执摘要（不含完整 metrics 负载），按计算时间倒序。"""
        sql = (
            "SELECT receipt_id, case_id, scenario_id, engine_version, computed_at, "
            "anchor_sha256, layout_sha256, stored_at FROM receipts"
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
