from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta
from typing import Any

from pymysql.cursors import DictCursor

from database import Database, DatabaseOperationError
from schemas import derive_final_status
from sponsored_schemas import (
    SponsoredBatchFailureRequest,
    SponsoredKeywordBatchRequest,
    StartSponsoredRunRequest,
)


def _keyword_key(keyword: str) -> str:
    normalized = " ".join(keyword.split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class SponsoredRepository:
    def __init__(self, database: Database):
        self.database = database

    def reconcile_stale_runs(self) -> int:
        cutoff = self.database.now() - timedelta(minutes=self.database.settings.run_stale_minutes)
        reconciled = 0
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT run_id
                    FROM walmart_sponsored_snapshot_runs
                    WHERE finished_at IS NULL AND started_at < %s
                    FOR UPDATE
                    """,
                    (cutoff,),
                )
                run_ids = [row["run_id"] for row in cursor.fetchall()]
                for run_id in run_ids:
                    cursor.execute(
                        """
                        UPDATE walmart_sponsored_batch_logs
                        SET status = 'FAILED', finished_at = %s,
                            error_code = 'AGENT_INTERRUPTED',
                            error_type = 'PROCESS_INTERRUPTION',
                            error_message = 'The previous Agent run ended before recording this keyword batch.'
                        WHERE run_id = %s AND finished_at IS NULL
                        """,
                        (self.database.now(), run_id),
                    )
                    self._finalize_run(cursor, run_id, interrupted=True)
                    reconciled += 1
        return reconciled

    def start_run(self, request: StartSponsoredRunRequest) -> dict[str, Any]:
        reconciled = self.reconcile_stale_runs()
        run_id = str(uuid.uuid4())
        snapshot_date = request.snapshot_date or datetime.now(self.database.timezone).date()
        started_at = self.database.now()

        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO walmart_sponsored_snapshot_runs
                        (run_id, snapshot_date, source_type, source_reference, document_id,
                         max_pages, started_at, total_batches)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        run_id,
                        snapshot_date,
                        request.source_type,
                        request.source_reference,
                        request.document_id,
                        request.max_pages,
                        started_at,
                        len(request.keyword_batches),
                    ),
                )
                for batch in request.keyword_batches:
                    cursor.execute(
                        """
                        INSERT INTO walmart_sponsored_batch_logs
                            (batch_id, run_id, batch_key, keyword, source_rows,
                             started_at, planned_pages)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            str(uuid.uuid4()),
                            run_id,
                            _keyword_key(batch.keyword),
                            batch.keyword,
                            ",".join(str(row) for row in batch.source_rows) or None,
                            started_at,
                            request.max_pages,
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
            "reconciled_stale_runs": reconciled,
        }

    def upsert_keyword_batch(self, request: SponsoredKeywordBatchRequest) -> dict[str, Any]:
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                run = self._get_open_run(cursor, request.run_id)
                batch = self._get_batch_for_update(cursor, request.run_id, request.keyword)
                if request.pages_inspected > run["max_pages"]:
                    raise DatabaseOperationError("pages_inspected exceeds the registered page limit")

                cursor.execute(
                    """
                    SELECT item_id
                    FROM walmart_sponsored_product_snapshots
                    WHERE snapshot_date = %s AND keyword = %s
                    FOR UPDATE
                    """,
                    (run["snapshot_date"], batch["keyword"]),
                )
                old_item_ids = {row["item_id"] for row in cursor.fetchall()}
                new_item_ids = {row.item_id for row in request.rows}

                cursor.execute(
                    """
                    DELETE FROM walmart_sponsored_product_snapshots
                    WHERE snapshot_date = %s AND keyword = %s
                    """,
                    (run["snapshot_date"], batch["keyword"]),
                )

                if request.rows:
                    sql = """
                        INSERT INTO walmart_sponsored_product_snapshots
                            (snapshot_date, keyword, item_id, run_id, batch_id,
                             title, product_url, page_number, page_position,
                             sponsored_rank, rating, review_count, current_price,
                             was_price, discount_rate)
                        VALUES
                            (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                             %s, %s, %s, %s, %s)
                    """
                    values = [
                        (
                            run["snapshot_date"],
                            batch["keyword"],
                            row.item_id,
                            request.run_id,
                            batch["batch_id"],
                            row.title,
                            row.product_url,
                            row.page_number,
                            row.page_position,
                            row.sponsored_rank,
                            row.rating,
                            row.review_count,
                            row.current_price,
                            row.was_price,
                            row.discount_rate,
                        )
                        for row in request.rows
                    ]
                    cursor.executemany(sql, values)

                cursor.execute(
                    """
                    SELECT COUNT(*) AS row_count,
                           COUNT(DISTINCT item_id) AS item_count,
                           COALESCE(MIN(sponsored_rank), 0) AS min_rank,
                           COALESCE(MAX(sponsored_rank), 0) AS max_rank,
                           COALESCE(SUM(sponsored_rank), 0) AS rank_sum
                    FROM walmart_sponsored_product_snapshots
                    WHERE snapshot_date = %s AND keyword = %s
                      AND run_id = %s AND batch_id = %s
                    """,
                    (
                        run["snapshot_date"],
                        batch["keyword"],
                        request.run_id,
                        batch["batch_id"],
                    ),
                )
                verified = cursor.fetchone()
                expected_count = len(request.rows)
                expected_sum = expected_count * (expected_count + 1) // 2
                if (
                    verified["row_count"] != expected_count
                    or verified["item_count"] != expected_count
                    or (expected_count and verified["min_rank"] != 1)
                    or verified["max_rank"] != expected_count
                    or verified["rank_sum"] != expected_sum
                ):
                    raise DatabaseOperationError(
                        f"Post-write verification failed: expected {expected_count} synchronized rows, "
                        f"found {verified!r}"
                    )

                cursor.execute(
                    """
                    UPDATE walmart_sponsored_batch_logs
                    SET finished_at = %s, status = 'SUCCESS', completed_pages = %s,
                        result_count = %s, discovered_count = %s,
                        completion_reason = %s, error_code = NULL, error_type = NULL,
                        error_message = NULL, error_detail = NULL
                    WHERE batch_id = %s
                    """,
                    (
                        self.database.now(),
                        request.pages_inspected,
                        expected_count,
                        expected_count,
                        request.completion_reason,
                        batch["batch_id"],
                    ),
                )

        return {
            "success": True,
            "run_id": request.run_id,
            "keyword": batch["keyword"],
            "snapshot_date": run["snapshot_date"].isoformat(),
            "written_rows": len(request.rows),
            "inserted_items": len(new_item_ids - old_item_ids),
            "updated_items": len(new_item_ids & old_item_ids),
            "removed_items": len(old_item_ids - new_item_ids),
            "verified": True,
        }

    def record_batch_failure(self, request: SponsoredBatchFailureRequest) -> dict[str, Any]:
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                run = self._get_open_run(cursor, request.run_id)
                batch = self._get_batch_for_update(cursor, request.run_id, request.keyword)
                if request.pages_inspected > run["max_pages"]:
                    raise DatabaseOperationError("pages_inspected exceeds the registered page limit")
                cursor.execute(
                    """
                    UPDATE walmart_sponsored_batch_logs
                    SET finished_at = %s, status = %s, completed_pages = %s,
                        discovered_count = %s, completion_reason = NULL,
                        error_code = %s, error_type = %s, error_message = %s,
                        error_detail = %s
                    WHERE batch_id = %s
                    """,
                    (
                        self.database.now(),
                        request.status,
                        request.pages_inspected,
                        request.discovered_count,
                        request.error_code,
                        request.error_type,
                        request.error_message,
                        request.error_detail,
                        batch["batch_id"],
                    ),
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
                cursor.execute(
                    """
                    UPDATE walmart_sponsored_batch_logs
                    SET status = 'FAILED', finished_at = %s,
                        error_code = 'BATCH_NOT_RECORDED',
                        error_type = 'INCOMPLETE_BATCH',
                        error_message = 'The run finished before this keyword batch recorded a terminal result.'
                    WHERE run_id = %s AND finished_at IS NULL
                    """,
                    (self.database.now(), run_id),
                )
                summary = self._finalize_run(cursor, run_id, interrupted=False)
        return {"success": True, "run_id": run_id, **summary}

    def _get_open_run(self, cursor: DictCursor, run_id: str) -> dict[str, Any]:
        cursor.execute(
            "SELECT * FROM walmart_sponsored_snapshot_runs WHERE run_id = %s FOR UPDATE",
            (run_id,),
        )
        run = cursor.fetchone()
        if not run:
            raise DatabaseOperationError("Unknown sponsored run_id")
        if run["finished_at"] is not None:
            raise DatabaseOperationError("The sponsored run is already finalized")
        return run

    def _get_batch_for_update(
        self, cursor: DictCursor, run_id: str, keyword: str
    ) -> dict[str, Any]:
        cursor.execute(
            """
            SELECT * FROM walmart_sponsored_batch_logs
            WHERE run_id = %s AND batch_key = %s
            FOR UPDATE
            """,
            (run_id, _keyword_key(keyword)),
        )
        batch = cursor.fetchone()
        if not batch:
            raise DatabaseOperationError("Sponsored keyword batch was not registered for this run")
        if batch["finished_at"] is not None:
            raise DatabaseOperationError("The sponsored keyword batch already has a terminal result")
        return batch

    def _finalize_run(
        self, cursor: DictCursor, run_id: str, interrupted: bool
    ) -> dict[str, Any]:
        cursor.execute(
            """
            SELECT status, result_count
            FROM walmart_sponsored_batch_logs WHERE run_id = %s
            """,
            (run_id,),
        )
        batches = cursor.fetchall()
        statuses = [batch["status"] for batch in batches]
        final_status = derive_final_status(statuses)
        successful = sum(status == "SUCCESS" for status in statuses)
        failed = sum(status == "FAILED" for status in statuses)
        blocked = sum(status == "BLOCKED" for status in statuses)
        total_rows = sum(
            batch["result_count"] for batch in batches if batch["status"] == "SUCCESS"
        )
        error_code = "AGENT_INTERRUPTED" if interrupted else None
        error_type = "PROCESS_INTERRUPTION" if interrupted else None
        error_message = "The previous Agent run did not finish normally." if interrupted else None
        cursor.execute(
            """
            UPDATE walmart_sponsored_snapshot_runs
            SET finished_at = %s, status = %s,
                successful_batches = %s, failed_batches = %s, blocked_batches = %s,
                total_rows = %s, error_code = %s, error_type = %s, error_message = %s
            WHERE run_id = %s
            """,
            (
                self.database.now(), final_status, successful, failed, blocked,
                total_rows, error_code, error_type, error_message, run_id,
            ),
        )
        return {
            "status": final_status,
            "successful_batches": successful,
            "failed_batches": failed,
            "blocked_batches": blocked,
            "total_rows": total_rows,
        }
