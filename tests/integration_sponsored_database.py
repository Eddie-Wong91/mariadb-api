from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from config import get_settings
from database import Database
from sponsored_repository import SponsoredRepository
from sponsored_schemas import (
    SponsoredBatchFailureRequest,
    SponsoredKeywordBatchRequest,
    StartSponsoredRunRequest,
)


def _row(item_id: str, rank: int, position: int, title: str) -> dict[str, object]:
    return {
        "item_id": item_id,
        "title": title,
        "product_url": f"https://www.walmart.com/ip/integration/{item_id}",
        "page_number": 1,
        "page_position": position,
        "sponsored_rank": rank,
        "rating": "4.5",
        "review_count": 10,
        "current_price": "19.99",
        "was_price": "24.99",
        "discount_rate": "0.200080",
    }


def _start(
    repository: SponsoredRepository, keyword: str, source_reference: str, snapshot_date: str | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {
        "source_type": "INLINE_DIALOG",
        "source_reference": source_reference,
        "keyword_batches": [{"keyword": keyword}],
        "max_pages": 3,
    }
    if snapshot_date is not None:
        payload["snapshot_date"] = snapshot_date
    return repository.start_run(StartSponsoredRunRequest.model_validate(payload))


def main() -> None:
    database = Database(get_settings())
    repository = SponsoredRepository(database)
    suffix = uuid.uuid4().hex[:12]
    keyword = f"__sponsored_integration_{suffix}__"
    source_reference = f"integration-message-{suffix}"
    run_ids: list[str] = []

    try:
        first = _start(repository, keyword, source_reference)
        first_run_id = str(first["run_id"])
        run_ids.append(first_run_id)
        snapshot_date = str(first["snapshot_date"])
        first_write = repository.upsert_keyword_batch(
            SponsoredKeywordBatchRequest.model_validate(
                {
                    "run_id": first_run_id,
                    "keyword": keyword,
                    "pages_inspected": 3,
                    "completion_reason": "PAGE_LIMIT_REACHED",
                    "rows": [
                        _row("910000000000001", 1, 1, "Sponsored A"),
                        _row("910000000000002", 2, 2, "Sponsored B"),
                    ],
                }
            )
        )
        if not first_write["verified"]:
            raise AssertionError(f"First write was not verified: {first_write!r}")
        if repository.finish_run(first_run_id)["status"] != "SUCCESS":
            raise AssertionError("First Sponsored run did not finish successfully")

        second = _start(repository, keyword, source_reference, snapshot_date)
        second_run_id = str(second["run_id"])
        run_ids.append(second_run_id)
        second_write = repository.upsert_keyword_batch(
            SponsoredKeywordBatchRequest.model_validate(
                {
                    "run_id": second_run_id,
                    "keyword": keyword,
                    "pages_inspected": 1,
                    "completion_reason": "NO_NEXT_PAGE",
                    "rows": [
                        _row("910000000000002", 1, 1, "Sponsored B Updated"),
                        _row("910000000000003", 2, 2, "Sponsored C"),
                    ],
                }
            )
        )
        expected_counts = {"inserted_items": 1, "updated_items": 1, "removed_items": 1}
        if any(second_write[key] != value for key, value in expected_counts.items()):
            raise AssertionError(f"Synchronized Upsert counts are wrong: {second_write!r}")
        repository.finish_run(second_run_id)

        failed = _start(repository, keyword, source_reference, snapshot_date)
        failed_run_id = str(failed["run_id"])
        run_ids.append(failed_run_id)
        repository.record_batch_failure(
            SponsoredBatchFailureRequest.model_validate(
                {
                    "run_id": failed_run_id,
                    "keyword": keyword,
                    "status": "FAILED",
                    "error_code": "EXPECTED_INTEGRATION_FAILURE",
                    "error_type": "INTEGRATION_TEST",
                    "error_message": "Expected failure used to verify snapshot preservation.",
                    "pages_inspected": 1,
                    "discovered_count": 1,
                }
            )
        )
        if repository.finish_run(failed_run_id)["status"] != "FAILED":
            raise AssertionError("Failure run did not finish as FAILED")

        with database.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT item_id, sponsored_rank, run_id
                    FROM walmart_sponsored_product_snapshots
                    WHERE snapshot_date = %s AND keyword = %s
                    ORDER BY sponsored_rank
                    """,
                    (snapshot_date, keyword),
                )
                preserved = cursor.fetchall()
        if [row["item_id"] for row in preserved] != ["910000000000002", "910000000000003"]:
            raise AssertionError(f"Failed batch changed the valid snapshot: {preserved!r}")
        if any(row["run_id"] != second_run_id for row in preserved):
            raise AssertionError(f"Failed batch changed snapshot ownership: {preserved!r}")

        empty = _start(repository, keyword, source_reference, snapshot_date)
        empty_run_id = str(empty["run_id"])
        run_ids.append(empty_run_id)
        empty_write = repository.upsert_keyword_batch(
            SponsoredKeywordBatchRequest.model_validate(
                {
                    "run_id": empty_run_id,
                    "keyword": keyword,
                    "pages_inspected": 1,
                    "completion_reason": "NO_NEXT_PAGE",
                    "rows": [],
                }
            )
        )
        if empty_write["removed_items"] != 2 or not empty_write["verified"]:
            raise AssertionError(f"Empty synchronized Upsert failed: {empty_write!r}")
        repository.finish_run(empty_run_id)

        print(
            json.dumps(
                {
                    "success": True,
                    "synchronized_upsert_verified": True,
                    "rank_swap_verified": True,
                    "failed_batch_preserves_snapshot": True,
                    "empty_complete_batch_verified": True,
                },
                ensure_ascii=False,
            )
        )
    finally:
        if run_ids:
            placeholders = ",".join(["%s"] * len(run_ids))
            with database.transaction() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"DELETE FROM walmart_sponsored_product_snapshots WHERE run_id IN ({placeholders})",
                        tuple(run_ids),
                    )
                    cursor.execute(
                        f"DELETE FROM walmart_sponsored_batch_logs WHERE run_id IN ({placeholders})",
                        tuple(run_ids),
                    )
                    cursor.execute(
                        f"DELETE FROM walmart_sponsored_snapshot_runs WHERE run_id IN ({placeholders})",
                        tuple(run_ids),
                    )


if __name__ == "__main__":
    main()
