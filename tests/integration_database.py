from __future__ import annotations

import json
import sys
import uuid
from decimal import Decimal
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from config import get_settings
from database import Database
from schemas import (
    BatchFailureRequest,
    KeywordBatchRequest,
    SnapshotRow,
    StartRunRequest,
)


def main() -> None:
    database = Database(get_settings())
    suffix = uuid.uuid4().hex[:12]
    keyword = f"__api_integration_{suffix}__"
    failed_keyword = f"__api_failure_{suffix}__"
    document_id = f"__api_integration_document_{suffix}__"
    first_run_id: str | None = None
    second_run_id: str | None = None
    inline_run_id: str | None = None
    rollback_run_id = str(uuid.uuid4())

    targets = [
        {"item_id": "900000000000001", "brand": "Integration Brand", "source_rows": [2]},
        {"item_id": "900000000000002", "brand": "Integration Brand", "source_rows": [3]},
    ]

    try:
        first = database.start_run(
            StartRunRequest.model_validate(
                {
                    "document_id": document_id,
                    "keyword_batches": [
                        {"keyword": keyword, "targets": targets},
                        {
                            "keyword": failed_keyword,
                            "targets": [
                                {
                                    "item_id": "900000000000003",
                                    "brand": "Failure Brand",
                                    "source_rows": [4],
                                }
                            ],
                        },
                    ],
                }
            )
        )
        first_run_id = first["run_id"]
        snapshot_date = first["snapshot_date"]

        database.upsert_keyword_batch(
            KeywordBatchRequest(
                run_id=first_run_id,
                keyword=keyword,
                rows=[
                    SnapshotRow(
                        **targets[0],
                        match_status="MATCHED",
                        title="Integration Brand Test Product",
                        url="https://www.walmart.com/ip/integration/900000000000001",
                        page_number=1,
                        page_position=2,
                        absolute_natural_rank=2,
                        rating=Decimal("4.2"),
                        review_count=10,
                        current_price=Decimal("39.99"),
                        was_price=Decimal("69.99"),
                        discount_rate=Decimal("0.428633"),
                    ),
                    SnapshotRow(**targets[1], match_status="UNMATCHED"),
                ],
            )
        )
        database.record_batch_failure(
            BatchFailureRequest(
                run_id=first_run_id,
                keyword=failed_keyword,
                status="FAILED",
                error_code="INTEGRATION_EXPECTED_FAILURE",
                error_type="INTEGRATION_TEST",
                error_message="Expected failure record used by the integration check.",
                processed_count=0,
                unexecuted_targets=[
                    {
                        "item_id": "900000000000003",
                        "brand": "Failure Brand",
                        "source_rows": [4],
                    }
                ],
            )
        )
        first_summary = database.finish_run(first_run_id)
        if first_summary["status"] != "PARTIAL_SUCCESS":
            raise AssertionError(f"Expected PARTIAL_SUCCESS, got {first_summary!r}")

        second = database.start_run(
            StartRunRequest.model_validate(
                {
                    "document_id": document_id,
                    "snapshot_date": snapshot_date,
                    "keyword_batches": [{"keyword": keyword, "targets": targets}],
                }
            )
        )
        second_run_id = second["run_id"]
        database.upsert_keyword_batch(
            KeywordBatchRequest(
                run_id=second_run_id,
                keyword=keyword,
                rows=[
                    SnapshotRow(
                        **targets[0],
                        match_status="MATCHED",
                        title="Integration Brand Test Product Updated",
                        url="https://www.walmart.com/ip/integration/900000000000001",
                        page_number=1,
                        page_position=1,
                        absolute_natural_rank=1,
                        rating=Decimal("4.3"),
                        review_count=11,
                        current_price=Decimal("38.99"),
                    ),
                    SnapshotRow(**targets[1], match_status="UNMATCHED"),
                ],
            )
        )
        second_summary = database.finish_run(second_run_id)
        if second_summary["status"] != "SUCCESS":
            raise AssertionError(f"Expected SUCCESS, got {second_summary!r}")

        inline_keyword = f"__api_inline_{suffix}__"
        inline_target = {"item_id": "900000000000004", "brand": "Inline Brand"}
        inline = database.start_run(
            StartRunRequest.model_validate(
                {
                    "source_type": "INLINE_DIALOG",
                    "source_reference": f"integration-message-{suffix}",
                    "snapshot_date": snapshot_date,
                    "keyword_batches": [
                        {"keyword": inline_keyword, "targets": [inline_target]}
                    ],
                }
            )
        )
        inline_run_id = inline["run_id"]
        if inline["source_type"] != "INLINE_DIALOG" or inline["document_id"] is not None:
            raise AssertionError(f"Inline source metadata was not returned correctly: {inline!r}")
        with database.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT source_type, source_reference, document_id
                    FROM walmart_snapshot_runs WHERE run_id = %s
                    """,
                    (inline_run_id,),
                )
                inline_source = cursor.fetchone()
        if inline_source != {
            "source_type": "INLINE_DIALOG",
            "source_reference": f"integration-message-{suffix}",
            "document_id": None,
        }:
            raise AssertionError(f"Inline source metadata was not persisted: {inline_source!r}")
        database.upsert_keyword_batch(
            KeywordBatchRequest(
                run_id=inline_run_id,
                keyword=inline_keyword,
                rows=[SnapshotRow(**inline_target, match_status="UNMATCHED")],
            )
        )
        inline_summary = database.finish_run(inline_run_id)
        if inline_summary["status"] != "SUCCESS":
            raise AssertionError(f"Expected inline SUCCESS, got {inline_summary!r}")

        with database.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT COUNT(*) AS row_count,
                           MAX(run_id = %s) AS points_to_second_run,
                           MAX(CASE WHEN item_id = %s THEN current_price END) AS current_price
                    FROM walmart_product_snapshots
                    WHERE snapshot_date = %s AND keyword = %s
                    """,
                    (second_run_id, targets[0]["item_id"], snapshot_date, keyword),
                )
                verified = cursor.fetchone()
        if verified["row_count"] != 2 or verified["points_to_second_run"] != 1:
            raise AssertionError(f"Same-day upsert verification failed: {verified!r}")
        if Decimal(str(verified["current_price"])) != Decimal("38.99"):
            raise AssertionError(f"Updated value was not persisted: {verified!r}")

        try:
            with database.transaction() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO walmart_snapshot_runs
                            (run_id, snapshot_date, document_id, started_at, total_batches)
                        VALUES (%s, %s, %s, %s, 0)
                        """,
                        (rollback_run_id, snapshot_date, document_id, database.now()),
                    )
                raise RuntimeError("Expected rollback probe")
        except RuntimeError as exc:
            if str(exc) != "Expected rollback probe":
                raise

        with database.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) AS row_count FROM walmart_snapshot_runs WHERE run_id = %s",
                    (rollback_run_id,),
                )
                if cursor.fetchone()["row_count"] != 0:
                    raise AssertionError("Transaction rollback did not remove the probe row")

        print(
            json.dumps(
                {
                    "success": True,
                    "partial_status_verified": True,
                    "success_status_verified": True,
                    "same_day_upsert_verified": True,
                    "inline_source_verified": True,
                    "transaction_rollback_verified": True,
                    "temporary_snapshot_rows": 2,
                },
                ensure_ascii=False,
            )
        )
    finally:
        run_ids = [run_id for run_id in (first_run_id, second_run_id, inline_run_id) if run_id]
        if run_ids:
            placeholders = ",".join(["%s"] * len(run_ids))
            with database.transaction() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"DELETE FROM walmart_product_snapshots WHERE run_id IN ({placeholders})",
                        tuple(run_ids),
                    )
                    cursor.execute(
                        f"DELETE FROM walmart_batch_logs WHERE run_id IN ({placeholders})",
                        tuple(run_ids),
                    )
                    cursor.execute(
                        f"DELETE FROM walmart_snapshot_runs WHERE run_id IN ({placeholders})",
                        tuple(run_ids),
                    )


if __name__ == "__main__":
    main()
