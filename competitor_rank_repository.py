from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import Any

from pymysql.cursors import DictCursor

from competitor_rank_schemas import (
    CompetitorRankBatchFailureRequest,
    CompetitorRankKeywordBatchRequest,
    StartCompetitorRankRunRequest,
)
from database import Database, DatabaseOperationError
from schemas import derive_final_status


def _keyword_key(keyword: str) -> str:
    normalized = " ".join(keyword.split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class CompetitorRankRepository:
    def __init__(self, database: Database):
        self.database = database

    def reconcile_stale_runs(self) -> int:
        cutoff = self.database.now() - timedelta(minutes=self.database.settings.run_stale_minutes)
        reconciled = 0
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT run_id FROM walmart_competitor_rank_runs
                    WHERE finished_at IS NULL AND last_activity_at < %s
                    FOR UPDATE
                    """,
                    (cutoff,),
                )
                for row in cursor.fetchall():
                    run_id = row["run_id"]
                    cursor.execute(
                        """
                        UPDATE walmart_competitor_rank_batch_logs
                        SET status = 'FAILED', finished_at = %s,
                            error_code = 'AGENT_INTERRUPTED',
                            error_type = 'PROCESS_INTERRUPTION',
                            error_message = 'The previous Agent run ended before recording this keyword batch.',
                            unexecuted_targets = targets_json
                        WHERE run_id = %s AND finished_at IS NULL
                        """,
                        (self.database.now(), run_id),
                    )
                    self._finalize_run(cursor, run_id, interrupted=True)
                    reconciled += 1
        return reconciled

    def start_run(self, request: StartCompetitorRankRunRequest) -> dict[str, Any]:
        reconciled = self.reconcile_stale_runs()
        run_id = str(uuid.uuid4())
        snapshot_date = request.snapshot_date or datetime.now(self.database.timezone).date()
        started_at = self.database.now()

        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO walmart_competitor_rank_runs
                        (run_id, snapshot_date, source_type, source_reference, document_id,
                         max_pages, started_at, last_activity_at, total_batches)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        run_id,
                        snapshot_date,
                        request.source_type,
                        request.source_reference,
                        request.document_id,
                        request.max_pages,
                        started_at,
                        started_at,
                        len(request.keyword_batches),
                    ),
                )
                for batch in request.keyword_batches:
                    targets = [target.model_dump(mode="json") for target in batch.targets]
                    cursor.execute(
                        """
                        INSERT INTO walmart_competitor_rank_batch_logs
                            (batch_id, run_id, batch_key, keyword, targets_json,
                             started_at, planned_pages, target_count)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            str(uuid.uuid4()),
                            run_id,
                            _keyword_key(batch.keyword),
                            batch.keyword,
                            _json(targets),
                            started_at,
                            request.max_pages,
                            len(targets),
                        ),
                    )
        return {
            "success": True,
            "run_id": run_id,
            "snapshot_date": snapshot_date.isoformat(),
            "source_type": request.source_type,
            "source_reference": request.source_reference,
            "document_id": request.document_id,
            "max_pages": request.max_pages,
            "registered_batches": len(request.keyword_batches),
            "registered_items": sum(len(batch.targets) for batch in request.keyword_batches),
            "reconciled_stale_runs": reconciled,
        }

    def upsert_keyword_batch(
        self, request: CompetitorRankKeywordBatchRequest
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                run = self._get_open_run(cursor, request.run_id)
                batch = self._get_batch_for_update(cursor, request.run_id, request.keyword)
                if request.pages_inspected > run["max_pages"]:
                    raise DatabaseOperationError("pages_inspected exceeds the registered page limit")

                registered = {
                    target["item_id"]: target["source_rows"]
                    for target in json.loads(batch["targets_json"])
                }
                submitted = {row.item_id: row for row in request.rows}
                if set(submitted) != set(registered):
                    raise DatabaseOperationError(
                        "Submitted rows must exactly match the registered item_id set"
                    )
                for item_id, row in submitted.items():
                    if row.source_rows != registered[item_id]:
                        raise DatabaseOperationError(
                            f"source_rows do not match the registered target for item_id {item_id}"
                        )

                keyword_key = batch["batch_key"]
                sql = """
                    INSERT INTO walmart_competitor_rank_snapshots
                        (snapshot_date, keyword_key, keyword, item_id, source_rows,
                         run_id, batch_id, match_status, product_url,
                         page_number, page_position, absolute_natural_rank)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        keyword = VALUES(keyword), source_rows = VALUES(source_rows),
                        run_id = VALUES(run_id), batch_id = VALUES(batch_id),
                        match_status = VALUES(match_status), product_url = VALUES(product_url),
                        page_number = VALUES(page_number), page_position = VALUES(page_position),
                        absolute_natural_rank = VALUES(absolute_natural_rank),
                        updated_at = CURRENT_TIMESTAMP(6)
                """
                values = [
                    (
                        run["snapshot_date"],
                        keyword_key,
                        batch["keyword"],
                        row.item_id,
                        _json(row.source_rows),
                        request.run_id,
                        batch["batch_id"],
                        row.match_status,
                        row.product_url,
                        row.page_number,
                        row.page_position,
                        row.absolute_natural_rank,
                    )
                    for row in request.rows
                ]
                cursor.executemany(sql, values)

                matched_count = sum(row.match_status == "MATCHED" for row in request.rows)
                unmatched_count = len(request.rows) - matched_count
                cursor.execute(
                    """
                    SELECT COUNT(*) AS row_count,
                           SUM(match_status = 'MATCHED') AS matched_count,
                           SUM(match_status = 'UNMATCHED') AS unmatched_count
                    FROM walmart_competitor_rank_snapshots
                    WHERE snapshot_date = %s AND keyword_key = %s
                      AND run_id = %s AND batch_id = %s
                    """,
                    (
                        run["snapshot_date"],
                        keyword_key,
                        request.run_id,
                        batch["batch_id"],
                    ),
                )
                verified = cursor.fetchone()
                if (
                    verified["row_count"] != len(request.rows)
                    or int(verified["matched_count"] or 0) != matched_count
                    or int(verified["unmatched_count"] or 0) != unmatched_count
                ):
                    raise DatabaseOperationError(
                        f"Post-write verification failed: expected {len(request.rows)} rows, "
                        f"found {verified!r}"
                    )

                now = self.database.now()
                cursor.execute(
                    """
                    UPDATE walmart_competitor_rank_batch_logs
                    SET finished_at = %s, status = 'SUCCESS', completed_pages = %s,
                        processed_count = %s, matched_count = %s, unmatched_count = %s,
                        completion_reason = %s, error_code = NULL, error_type = NULL,
                        error_message = NULL, error_detail = NULL,
                        unexecuted_targets = NULL
                    WHERE batch_id = %s
                    """,
                    (
                        now,
                        request.pages_inspected,
                        len(request.rows),
                        matched_count,
                        unmatched_count,
                        request.completion_reason,
                        batch["batch_id"],
                    ),
                )
                cursor.execute(
                    "UPDATE walmart_competitor_rank_runs SET last_activity_at = %s WHERE run_id = %s",
                    (now, request.run_id),
                )

        return {
            "success": True,
            "run_id": request.run_id,
            "keyword": batch["keyword"],
            "snapshot_date": run["snapshot_date"].isoformat(),
            "written_rows": len(request.rows),
            "matched_count": matched_count,
            "unmatched_count": unmatched_count,
            "verified": True,
        }

    def record_batch_failure(
        self, request: CompetitorRankBatchFailureRequest
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                run = self._get_open_run(cursor, request.run_id)
                batch = self._get_batch_for_update(cursor, request.run_id, request.keyword)
                if request.pages_inspected > run["max_pages"]:
                    raise DatabaseOperationError("pages_inspected exceeds the registered page limit")
                if request.processed_count + len(request.unexecuted_targets) != batch["target_count"]:
                    raise DatabaseOperationError(
                        "processed_count plus unexecuted_targets must equal the registered target count"
                    )

                registered = {
                    target["item_id"]: target["source_rows"]
                    for target in json.loads(batch["targets_json"])
                }
                for target in request.unexecuted_targets:
                    if target.item_id not in registered:
                        raise DatabaseOperationError(
                            f"Unexecuted item_id {target.item_id} was not registered"
                        )
                    if target.source_rows != registered[target.item_id]:
                        raise DatabaseOperationError(
                            f"source_rows do not match the registered target for item_id {target.item_id}"
                        )

                now = self.database.now()
                cursor.execute(
                    """
                    UPDATE walmart_competitor_rank_batch_logs
                    SET finished_at = %s, status = %s, completed_pages = %s,
                        processed_count = %s, matched_count = %s, unmatched_count = %s,
                        completion_reason = NULL, error_code = %s, error_type = %s,
                        error_message = %s, error_detail = %s, unexecuted_targets = %s
                    WHERE batch_id = %s
                    """,
                    (
                        now,
                        request.status,
                        request.pages_inspected,
                        request.processed_count,
                        request.matched_count,
                        request.unmatched_count,
                        request.error_code,
                        request.error_type,
                        request.error_message,
                        request.error_detail,
                        _json(
                            [target.model_dump(mode="json") for target in request.unexecuted_targets]
                        ),
                        batch["batch_id"],
                    ),
                )
                cursor.execute(
                    "UPDATE walmart_competitor_rank_runs SET last_activity_at = %s WHERE run_id = %s",
                    (now, request.run_id),
                )
        return {
            "success": True,
            "run_id": request.run_id,
            "keyword": batch["keyword"],
            "status": request.status,
            "snapshot_rows_written": 0,
        }

    def finish_run(self, run_id: str) -> dict[str, Any]:
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                self._get_open_run(cursor, run_id)
                now = self.database.now()
                cursor.execute(
                    """
                    UPDATE walmart_competitor_rank_batch_logs
                    SET status = 'FAILED', finished_at = %s,
                        error_code = 'BATCH_NOT_RECORDED',
                        error_type = 'INCOMPLETE_BATCH',
                        error_message = 'The run finished before this keyword batch recorded a terminal result.',
                        unexecuted_targets = targets_json
                    WHERE run_id = %s AND finished_at IS NULL
                    """,
                    (now, run_id),
                )
                summary = self._finalize_run(cursor, run_id, interrupted=False)
        return {"success": True, "run_id": run_id, **summary}

    def _get_open_run(self, cursor: DictCursor, run_id: str) -> dict[str, Any]:
        cursor.execute(
            "SELECT * FROM walmart_competitor_rank_runs WHERE run_id = %s FOR UPDATE",
            (run_id,),
        )
        run = cursor.fetchone()
        if not run:
            raise DatabaseOperationError("Unknown competitor-rank run_id")
        if run["finished_at"] is not None:
            raise DatabaseOperationError("The competitor-rank run is already finalized")
        return run

    def _get_batch_for_update(
        self, cursor: DictCursor, run_id: str, keyword: str
    ) -> dict[str, Any]:
        cursor.execute(
            """
            SELECT * FROM walmart_competitor_rank_batch_logs
            WHERE run_id = %s AND batch_key = %s FOR UPDATE
            """,
            (run_id, _keyword_key(keyword)),
        )
        batch = cursor.fetchone()
        if not batch:
            raise DatabaseOperationError(
                "Competitor-rank keyword batch was not registered for this run"
            )
        if batch["finished_at"] is not None:
            raise DatabaseOperationError(
                "The competitor-rank keyword batch already has a terminal result"
            )
        return batch

    def _finalize_run(
        self, cursor: DictCursor, run_id: str, interrupted: bool
    ) -> dict[str, Any]:
        cursor.execute(
            """
            SELECT status, matched_count, unmatched_count
            FROM walmart_competitor_rank_batch_logs WHERE run_id = %s
            """,
            (run_id,),
        )
        batches = cursor.fetchall()
        statuses = [batch["status"] for batch in batches]
        final_status = derive_final_status(statuses)
        successful = sum(status == "SUCCESS" for status in statuses)
        failed = sum(status == "FAILED" for status in statuses)
        blocked = sum(status == "BLOCKED" for status in statuses)
        matched = sum(
            batch["matched_count"] for batch in batches if batch["status"] == "SUCCESS"
        )
        unmatched = sum(
            batch["unmatched_count"] for batch in batches if batch["status"] == "SUCCESS"
        )
        now = self.database.now()
        cursor.execute(
            """
            UPDATE walmart_competitor_rank_runs
            SET finished_at = %s, last_activity_at = %s, status = %s,
                successful_batches = %s, failed_batches = %s, blocked_batches = %s,
                matched_items = %s, unmatched_items = %s,
                error_code = %s, error_type = %s, error_message = %s
            WHERE run_id = %s
            """,
            (
                now,
                now,
                final_status,
                successful,
                failed,
                blocked,
                matched,
                unmatched,
                "AGENT_INTERRUPTED" if interrupted else None,
                "PROCESS_INTERRUPTION" if interrupted else None,
                "The previous Agent run did not finish normally." if interrupted else None,
                run_id,
            ),
        )
        return {
            "status": final_status,
            "successful_batches": successful,
            "failed_batches": failed,
            "blocked_batches": blocked,
            "matched_items": matched,
            "unmatched_items": unmatched,
        }
