from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

import pymysql
from pymysql.connections import Connection
from pymysql.cursors import DictCursor

from config import MIGRATIONS_DIR, Settings
from schemas import (
    BatchFailureRequest,
    KeywordBatchRequest,
    StartRunRequest,
    derive_final_status,
)


class DatabaseOperationError(RuntimeError):
    """Raised for safe, user-facing database operation failures."""


def _json_default(value: Any) -> str:
    if isinstance(value, (datetime, Decimal)):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=_json_default)


def _keyword_key(keyword: str) -> str:
    normalized = " ".join(keyword.split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        # Each API request owns its Database instance. Repository transactions
        # join this connection so writes and the HTTP receipt commit together.
        self._active_connection: Connection | None = None
        self.timezone = ZoneInfo(settings.app_timezone)

    def now(self) -> datetime:
        return datetime.now(self.timezone).replace(tzinfo=None)

    def connect(self) -> Connection:
        connection = pymysql.connect(
            host=self.settings.host,
            port=self.settings.port,
            user=self.settings.user,
            password=self.settings.password,
            database=self.settings.database,
            charset=self.settings.charset,
            connect_timeout=self.settings.connect_timeout,
            read_timeout=self.settings.connect_timeout,
            write_timeout=self.settings.connect_timeout,
            autocommit=False,
            cursorclass=DictCursor,
        )
        with connection.cursor() as cursor:
            cursor.execute("SET time_zone = %s", (self.settings.mariadb_time_zone,))
        return connection

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        if self._active_connection is not None:
            yield self._active_connection
            return
        connection = self.connect()
        try:
            connection.begin()
            self._active_connection = connection
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            self._active_connection = None
            connection.close()

    def ensure_schema(self) -> None:
        with self.transaction() as connection:
            with connection.cursor() as cursor:
                for migration_path in sorted(Path(MIGRATIONS_DIR).glob("*.sql")):
                    migration = migration_path.read_text(encoding="utf-8")
                    statements = [
                        statement.strip() for statement in migration.split(";") if statement.strip()
                    ]
                    for statement in statements:
                        cursor.execute(statement)

    def health_check(self) -> dict[str, Any]:
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT request_id, response_json FROM api_request_receipts LIMIT 0")
                cursor.execute("SELECT VERSION() AS version, DATABASE() AS database_name")
                result = cursor.fetchone()
        return {
            "success": True,
            "database": result["database_name"],
            "server_version": result["version"],
            "schema_ready": True,
        }

    def reconcile_stale_runs(self) -> int:
        cutoff = self.now() - timedelta(minutes=self.settings.run_stale_minutes)
        reconciled = 0
        with self.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT run_id
                    FROM walmart_snapshot_runs
                    WHERE finished_at IS NULL AND started_at < %s
                    FOR UPDATE
                    """,
                    (cutoff,),
                )
                run_ids = [row["run_id"] for row in cursor.fetchall()]
                for run_id in run_ids:
                    cursor.execute(
                        """
                        UPDATE walmart_batch_logs
                        SET status = 'FAILED', finished_at = %s,
                            error_code = 'AGENT_INTERRUPTED',
                            error_type = 'PROCESS_INTERRUPTION',
                            error_message = 'The previous Agent run ended before recording this keyword batch.'
                        WHERE run_id = %s AND finished_at IS NULL
                        """,
                        (self.now(), run_id),
                    )
                    self._finalize_run(cursor, run_id, interrupted=True)
                    reconciled += 1
        return reconciled

    def start_run(self, request: StartRunRequest) -> dict[str, Any]:
        reconciled = self.reconcile_stale_runs()
        run_id = str(uuid.uuid4())
        snapshot_date = request.snapshot_date or datetime.now(self.timezone).date()
        started_at = self.now()

        with self.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO walmart_snapshot_runs
                        (run_id, snapshot_date, source_type, source_reference, document_id,
                         started_at, total_batches)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        run_id,
                        snapshot_date,
                        request.source_type,
                        request.source_reference,
                        request.document_id,
                        started_at,
                        len(request.keyword_batches),
                    ),
                )
                for batch in request.keyword_batches:
                    batch_id = str(uuid.uuid4())
                    targets = [target.model_dump(mode="json") for target in batch.targets]
                    cursor.execute(
                        """
                        INSERT INTO walmart_batch_logs
                            (batch_id, run_id, batch_key, keyword, started_at,
                             target_count, unexecuted_targets)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            batch_id,
                            run_id,
                            _keyword_key(batch.keyword),
                            batch.keyword,
                            started_at,
                            len(batch.targets),
                            _json(targets),
                        ),
                    )
        return {
            "success": True,
            "run_id": run_id,
            "snapshot_date": snapshot_date.isoformat(),
            "source_type": request.source_type,
            "source_reference": request.source_reference,
            "document_id": request.document_id,
            "registered_batches": len(request.keyword_batches),
            "reconciled_stale_runs": reconciled,
        }

    def upsert_keyword_batch(self, request: KeywordBatchRequest) -> dict[str, Any]:
        with self.transaction() as connection:
            with connection.cursor() as cursor:
                run = self._get_open_run(cursor, request.run_id)
                batch = self._get_batch_for_update(cursor, request.run_id, request.keyword)
                planned_targets = json.loads(batch["unexecuted_targets"] or "[]")
                planned_keys = {(row["item_id"], " ".join(row["brand"].split()).casefold()) for row in planned_targets}
                supplied_keys = {(row.item_id, row.brand.casefold()) for row in request.rows}
                if planned_keys != supplied_keys:
                    missing = sorted(planned_keys - supplied_keys)
                    unexpected = sorted(supplied_keys - planned_keys)
                    raise DatabaseOperationError(
                        f"Keyword batch does not exactly match its registered targets; "
                        f"missing={missing!r}, unexpected={unexpected!r}"
                    )

                sql = """
                    INSERT INTO walmart_product_snapshots
                        (snapshot_date, keyword, item_id, brand, run_id, batch_id,
                         match_status, title, product_url, page_number, page_position,
                         absolute_natural_rank, rating, review_count, current_price,
                         was_price, discount_rate)
                    VALUES
                        (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                         %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        run_id = VALUES(run_id), batch_id = VALUES(batch_id),
                        match_status = VALUES(match_status), title = VALUES(title),
                        product_url = VALUES(product_url), page_number = VALUES(page_number),
                        page_position = VALUES(page_position),
                        absolute_natural_rank = VALUES(absolute_natural_rank),
                        rating = VALUES(rating), review_count = VALUES(review_count),
                        current_price = VALUES(current_price), was_price = VALUES(was_price),
                        discount_rate = VALUES(discount_rate), updated_at = CURRENT_TIMESTAMP(6)
                """
                values = []
                for row in request.rows:
                    values.append(
                        (
                            run["snapshot_date"],
                            request.keyword,
                            row.item_id,
                            row.brand,
                            request.run_id,
                            batch["batch_id"],
                            row.match_status,
                            row.title,
                            row.url,
                            row.page_number,
                            row.page_position,
                            row.absolute_natural_rank,
                            row.rating,
                            row.review_count,
                            row.current_price,
                            row.was_price,
                            row.discount_rate,
                        )
                    )
                cursor.executemany(sql, values)

                matched = sum(row.match_status == "MATCHED" for row in request.rows)
                unmatched = len(request.rows) - matched
                cursor.execute(
                    """
                    UPDATE walmart_batch_logs
                    SET finished_at = %s, status = 'SUCCESS', processed_count = %s,
                        matched_count = %s, unmatched_count = %s,
                        error_code = NULL, error_type = NULL, error_message = NULL,
                        error_detail = NULL, unexecuted_targets = NULL
                    WHERE batch_id = %s
                    """,
                    (self.now(), len(request.rows), matched, unmatched, batch["batch_id"]),
                )
                cursor.execute(
                    """
                    SELECT COUNT(*) AS row_count
                    FROM walmart_product_snapshots
                    WHERE snapshot_date = %s AND keyword = %s
                      AND run_id = %s AND batch_id = %s
                    """,
                    (run["snapshot_date"], request.keyword, request.run_id, batch["batch_id"]),
                )
                verified = cursor.fetchone()["row_count"]
                if verified != len(request.rows):
                    raise DatabaseOperationError(
                        f"Post-write verification failed: expected {len(request.rows)}, found {verified}"
                    )

        return {
            "success": True,
            "run_id": request.run_id,
            "keyword": request.keyword,
            "written_rows": len(request.rows),
            "matched_rows": matched,
            "unmatched_rows": unmatched,
            "verified": True,
        }

    def record_batch_failure(self, request: BatchFailureRequest) -> dict[str, Any]:
        with self.transaction() as connection:
            with connection.cursor() as cursor:
                self._get_open_run(cursor, request.run_id)
                batch = self._get_batch_for_update(cursor, request.run_id, request.keyword)
                planned_targets = json.loads(batch["unexecuted_targets"] or "[]")
                planned_keys = {
                    (row["item_id"], " ".join(row["brand"].split()).casefold())
                    for row in planned_targets
                }
                unexecuted_keys = {
                    (target.item_id, target.brand.casefold())
                    for target in request.unexecuted_targets
                }
                if not unexecuted_keys.issubset(planned_keys):
                    raise DatabaseOperationError(
                        "unexecuted_targets contains targets not registered for this keyword batch"
                    )
                if request.processed_count > batch["target_count"]:
                    raise DatabaseOperationError("processed_count exceeds the registered target count")
                if request.processed_count + len(unexecuted_keys) != batch["target_count"]:
                    raise DatabaseOperationError(
                        "processed_count plus unexecuted target count must equal the registered target count"
                    )
                cursor.execute(
                    """
                    UPDATE walmart_batch_logs
                    SET finished_at = %s, status = %s, processed_count = %s,
                        matched_count = %s, unmatched_count = %s,
                        error_code = %s, error_type = %s, error_message = %s,
                        error_detail = %s, unexecuted_targets = %s
                    WHERE batch_id = %s
                    """,
                    (
                        self.now(),
                        request.status,
                        request.processed_count,
                        request.matched_count,
                        request.unmatched_count,
                        request.error_code,
                        request.error_type,
                        request.error_message,
                        request.error_detail,
                        _json([target.model_dump(mode="json") for target in request.unexecuted_targets]),
                        batch["batch_id"],
                    ),
                )
        return {
            "success": True,
            "run_id": request.run_id,
            "keyword": request.keyword,
            "status": request.status,
            "snapshot_rows_written": 0,
        }

    def finish_run(self, run_id: str) -> dict[str, Any]:
        with self.transaction() as connection:
            with connection.cursor() as cursor:
                self._get_open_run(cursor, run_id)
                cursor.execute(
                    """
                    UPDATE walmart_batch_logs
                    SET status = 'FAILED', finished_at = %s,
                        error_code = 'BATCH_NOT_RECORDED',
                        error_type = 'INCOMPLETE_BATCH',
                        error_message = 'The run finished before this keyword batch recorded a terminal result.'
                    WHERE run_id = %s AND finished_at IS NULL
                    """,
                    (self.now(), run_id),
                )
                summary = self._finalize_run(cursor, run_id, interrupted=False)
        return {"success": True, "run_id": run_id, **summary}

    def _get_open_run(self, cursor: DictCursor, run_id: str) -> dict[str, Any]:
        cursor.execute(
            "SELECT * FROM walmart_snapshot_runs WHERE run_id = %s FOR UPDATE",
            (run_id,),
        )
        run = cursor.fetchone()
        if not run:
            raise DatabaseOperationError("Unknown run_id")
        if run["finished_at"] is not None:
            raise DatabaseOperationError("The run is already finalized")
        return run

    def _get_batch_for_update(self, cursor: DictCursor, run_id: str, keyword: str) -> dict[str, Any]:
        cursor.execute(
            """
            SELECT * FROM walmart_batch_logs
            WHERE run_id = %s AND batch_key = %s
            FOR UPDATE
            """,
            (run_id, _keyword_key(keyword)),
        )
        batch = cursor.fetchone()
        if not batch:
            raise DatabaseOperationError("Keyword batch was not registered for this run")
        return batch

    def _finalize_run(self, cursor: DictCursor, run_id: str, interrupted: bool) -> dict[str, Any]:
        cursor.execute(
            """
            SELECT status, matched_count, unmatched_count
            FROM walmart_batch_logs WHERE run_id = %s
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
        error_code = "AGENT_INTERRUPTED" if interrupted else None
        error_type = "PROCESS_INTERRUPTION" if interrupted else None
        error_message = "The previous Agent run did not finish normally." if interrupted else None
        cursor.execute(
            """
            UPDATE walmart_snapshot_runs
            SET finished_at = %s, status = %s,
                successful_batches = %s, failed_batches = %s, blocked_batches = %s,
                matched_rows = %s, unmatched_rows = %s,
                error_code = %s, error_type = %s, error_message = %s
            WHERE run_id = %s
            """,
            (
                self.now(), final_status, successful, failed, blocked,
                matched, unmatched, error_code, error_type, error_message, run_id,
            ),
        )
        return {
            "status": final_status,
            "successful_batches": successful,
            "failed_batches": failed,
            "blocked_batches": blocked,
            "matched_rows": matched,
            "unmatched_rows": unmatched,
        }
