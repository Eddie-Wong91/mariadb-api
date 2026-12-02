from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from pymysql.cursors import DictCursor

from competitor_schemas import (
    CompetitorItemFailureRequest,
    CompetitorSnapshotRow,
    StartCompetitorRunRequest,
)
from database import Database, DatabaseOperationError


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class CompetitorRepository:
    def __init__(self, database: Database):
        self.database = database

    def reconcile_stale_runs(self) -> int:
        cutoff = self.database.now() - timedelta(minutes=self.database.settings.run_stale_minutes)
        reconciled = 0
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT run_id FROM walmart_competitor_snapshot_runs
                    WHERE finished_at IS NULL AND last_activity_at < %s
                    FOR UPDATE
                    """,
                    (cutoff,),
                )
                for row in cursor.fetchall():
                    run_id = row["run_id"]
                    cursor.execute(
                        """
                        UPDATE walmart_competitor_item_logs
                        SET status = 'NOT_EXECUTED', finished_at = %s,
                            error_code = 'AGENT_INTERRUPTED',
                            error_type = 'PROCESS_INTERRUPTION',
                            error_message = 'The previous Agent run ended before recording this item.'
                        WHERE run_id = %s AND finished_at IS NULL
                        """,
                        (self.database.now(), run_id),
                    )
                    self._finalize_run(cursor, run_id, interrupted=True)
                    reconciled += 1
        return reconciled

    def start_run(self, request: StartCompetitorRunRequest) -> dict[str, Any]:
        reconciled = self.reconcile_stale_runs()
        run_id = str(uuid.uuid4())
        started_at = self.database.now()
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO walmart_competitor_snapshot_runs
                        (run_id, run_date, source_type, source_reference, document_id,
                         started_at, last_activity_at, total_items)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        run_id,
                        started_at.date(),
                        request.source_type,
                        request.source_reference,
                        request.document_id,
                        started_at,
                        started_at,
                        len(request.targets),
                    ),
                )
                for target in request.targets:
                    cursor.execute(
                        """
                        INSERT INTO walmart_competitor_item_logs
                            (item_log_id, run_id, item_id, category, product_line,
                             source_rows, started_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            str(uuid.uuid4()),
                            run_id,
                            target.item_id,
                            target.category,
                            target.product_line,
                            _json(target.source_rows),
                            started_at,
                        ),
                    )
        return {
            "success": True,
            "run_id": run_id,
            "run_date": started_at.date().isoformat(),
            "source_type": request.source_type,
            "source_reference": request.source_reference,
            "document_id": request.document_id,
            "registered_items": len(request.targets),
            "reconciled_stale_runs": reconciled,
        }

    def upsert_item(self, run_id: str, row: CompetitorSnapshotRow) -> dict[str, Any]:
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                self._get_open_run(cursor, run_id)
                item_log = self._get_open_item(cursor, run_id, row.item_id)
                if not item_log.get("category") or not item_log.get("product_line"):
                    raise DatabaseOperationError(
                        "The registered competitor target is missing category or product_line; "
                        "start a new run with complete classification metadata"
                    )
                captured_at = self.database.now()
                snapshot_date = captured_at.date()
                discount_rate: Decimal | None = None
                if row.was_price is not None and row.current_price is not None:
                    discount_rate = ((row.was_price - row.current_price) / row.was_price).quantize(
                        Decimal("0.000001"), rounding=ROUND_HALF_UP
                    )
                tags_json = _json(row.tags) if row.tags is not None else None
                cursor.execute(
                    """
                    INSERT INTO walmart_competitor_snapshots
                        (snapshot_date, item_id, category, product_line, run_id,
                         item_log_id, snapshot_status, product_url, brand, rating,
                         review_count, coupon_amount, current_price, was_price,
                         discount_rate, main_image_count, has_video,
                         has_brand_highlights, tags_json, captured_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        category = VALUES(category), product_line = VALUES(product_line),
                        run_id = VALUES(run_id), item_log_id = VALUES(item_log_id),
                        snapshot_status = VALUES(snapshot_status), product_url = VALUES(product_url),
                        brand = VALUES(brand), rating = VALUES(rating),
                        review_count = VALUES(review_count), coupon_amount = VALUES(coupon_amount),
                        current_price = VALUES(current_price), was_price = VALUES(was_price),
                        discount_rate = VALUES(discount_rate), main_image_count = VALUES(main_image_count),
                        has_video = VALUES(has_video),
                        has_brand_highlights = VALUES(has_brand_highlights),
                        tags_json = VALUES(tags_json), captured_at = VALUES(captured_at),
                        updated_at = CURRENT_TIMESTAMP(6)
                    """,
                    (
                        snapshot_date,
                        row.item_id,
                        item_log["category"],
                        item_log["product_line"],
                        run_id,
                        item_log["item_log_id"],
                        row.snapshot_status,
                        row.product_url,
                        row.brand,
                        row.rating,
                        row.review_count,
                        row.coupon_amount,
                        row.current_price,
                        row.was_price,
                        discount_rate,
                        row.main_image_count,
                        row.has_video,
                        row.has_brand_highlights,
                        tags_json,
                        captured_at,
                    ),
                )
                item_status = "SUCCESS" if row.snapshot_status == "FOUND" else "NOT_FOUND"
                cursor.execute(
                    """
                    UPDATE walmart_competitor_item_logs
                    SET finished_at = %s, status = %s,
                        error_code = NULL, error_type = NULL,
                        error_message = NULL, error_detail = NULL
                    WHERE item_log_id = %s
                    """,
                    (captured_at, item_status, item_log["item_log_id"]),
                )
                cursor.execute(
                    "UPDATE walmart_competitor_snapshot_runs SET last_activity_at = %s WHERE run_id = %s",
                    (captured_at, run_id),
                )
                cursor.execute(
                    """
                    SELECT category, product_line, run_id, item_log_id,
                           snapshot_status, discount_rate
                    FROM walmart_competitor_snapshots
                    WHERE snapshot_date = %s AND item_id = %s
                    """,
                    (snapshot_date, row.item_id),
                )
                verified = cursor.fetchone()
                if (
                    not verified
                    or verified["category"] != item_log["category"]
                    or verified["product_line"] != item_log["product_line"]
                    or verified["run_id"] != run_id
                    or verified["item_log_id"] != item_log["item_log_id"]
                    or verified["snapshot_status"] != row.snapshot_status
                    or verified["discount_rate"] != discount_rate
                ):
                    raise DatabaseOperationError(f"Post-write verification failed: {verified!r}")
        return {
            "success": True,
            "run_id": run_id,
            "item_id": row.item_id,
            "category": item_log["category"],
            "product_line": item_log["product_line"],
            "snapshot_date": snapshot_date.isoformat(),
            "snapshot_status": row.snapshot_status,
            "discount_rate": str(discount_rate) if discount_rate is not None else None,
            "verified": True,
        }

    def record_item_failure(self, request: CompetitorItemFailureRequest) -> dict[str, Any]:
        with self.database.transaction() as connection:
            with connection.cursor() as cursor:
                self._get_open_run(cursor, request.run_id)
                item_log = self._get_open_item(cursor, request.run_id, request.item_id)
                now = self.database.now()
                cursor.execute(
                    """
                    UPDATE walmart_competitor_item_logs
                    SET finished_at = %s, status = %s, error_code = %s,
                        error_type = %s, error_message = %s, error_detail = %s
                    WHERE item_log_id = %s
                    """,
                    (
                        now,
                        request.status,
                        request.error_code,
                        request.error_type,
                        request.error_message,
                        request.error_detail,
                        item_log["item_log_id"],
                    ),
                )
                cursor.execute(
                    "UPDATE walmart_competitor_snapshot_runs SET last_activity_at = %s WHERE run_id = %s",
                    (now, request.run_id),
                )
        return {
            "success": True,
            "run_id": request.run_id,
            "item_id": request.item_id,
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
                    UPDATE walmart_competitor_item_logs
                    SET status = 'NOT_EXECUTED', finished_at = %s,
                        error_code = 'ITEM_NOT_RECORDED', error_type = 'INCOMPLETE_ITEM',
                        error_message = 'The run finished before this item recorded a terminal result.'
                    WHERE run_id = %s AND finished_at IS NULL
                    """,
                    (now, run_id),
                )
                summary = self._finalize_run(cursor, run_id, interrupted=False)
        return {"success": True, "run_id": run_id, **summary}

    def _get_open_run(self, cursor: DictCursor, run_id: str) -> dict[str, Any]:
        cursor.execute(
            "SELECT * FROM walmart_competitor_snapshot_runs WHERE run_id = %s FOR UPDATE",
            (run_id,),
        )
        run = cursor.fetchone()
        if not run:
            raise DatabaseOperationError("Unknown competitor run_id")
        if run["finished_at"] is not None:
            raise DatabaseOperationError("The competitor run is already finalized")
        return run

    def _get_open_item(self, cursor: DictCursor, run_id: str, item_id: str) -> dict[str, Any]:
        cursor.execute(
            """
            SELECT * FROM walmart_competitor_item_logs
            WHERE run_id = %s AND item_id = %s FOR UPDATE
            """,
            (run_id, item_id),
        )
        item = cursor.fetchone()
        if not item:
            raise DatabaseOperationError("Item was not registered for this competitor run")
        if item["finished_at"] is not None:
            raise DatabaseOperationError("The competitor item already has a terminal result")
        return item

    def _finalize_run(self, cursor: DictCursor, run_id: str, interrupted: bool) -> dict[str, Any]:
        cursor.execute(
            "SELECT status, COUNT(*) AS count FROM walmart_competitor_item_logs WHERE run_id = %s GROUP BY status",
            (run_id,),
        )
        counts = {row["status"]: row["count"] for row in cursor.fetchall()}
        successful = counts.get("SUCCESS", 0)
        not_found = counts.get("NOT_FOUND", 0)
        failed = counts.get("FAILED", 0)
        blocked = counts.get("BLOCKED", 0)
        not_executed = counts.get("NOT_EXECUTED", 0)
        valid = successful + not_found
        invalid = failed + blocked + not_executed
        if invalid == 0:
            status = "SUCCESS"
        elif valid > 0:
            status = "PARTIAL_SUCCESS"
        elif blocked > 0:
            status = "BLOCKED"
        else:
            status = "FAILED"
        now = self.database.now()
        cursor.execute(
            """
            UPDATE walmart_competitor_snapshot_runs
            SET finished_at = %s, last_activity_at = %s, status = %s,
                successful_items = %s, not_found_items = %s, failed_items = %s,
                blocked_items = %s, not_executed_items = %s,
                error_code = %s, error_type = %s, error_message = %s
            WHERE run_id = %s
            """,
            (
                now,
                now,
                status,
                successful,
                not_found,
                failed,
                blocked,
                not_executed,
                "AGENT_INTERRUPTED" if interrupted else None,
                "PROCESS_INTERRUPTION" if interrupted else None,
                "The previous Agent run did not finish normally." if interrupted else None,
                run_id,
            ),
        )
        return {
            "status": status,
            "successful_items": successful,
            "not_found_items": not_found,
            "failed_items": failed,
            "blocked_items": blocked,
            "not_executed_items": not_executed,
        }
