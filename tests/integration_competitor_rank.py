from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from competitor_rank_repository import CompetitorRankRepository
from competitor_rank_schemas import (
    CompetitorRankBatchFailureRequest,
    CompetitorRankKeywordBatchRequest,
    StartCompetitorRankRunRequest,
)
from config import get_settings
from database import Database


def main() -> None:
    database = Database(get_settings())
    repository = CompetitorRankRepository(database)
    suffix = uuid.uuid4().hex[:12]
    item_ids = [
        str(int(f"8{int(suffix[:10], 16):014d}"[-15:])),
        str(int(f"7{int(suffix[1:11], 16):014d}"[-15:])),
        str(int(f"6{int(suffix[2:12], 16):014d}"[-15:])),
    ]
    keyword = f"integration rank {suffix}"
    other_keyword = f"integration other {suffix}"
    run_ids: list[str] = []

    try:
        first = repository.start_run(
            StartCompetitorRankRunRequest.model_validate(
                {
                    "source_type": "DINGTALK_DOCUMENT",
                    "document_id": f"integration-doc-{suffix}",
                    "keyword_batches": [
                        {
                            "keyword": keyword,
                            "targets": [
                                {"item_id": item_ids[0], "source_rows": [2, 8]},
                                {"item_id": item_ids[1], "source_rows": [3]},
                            ],
                        },
                        {
                            "keyword": other_keyword,
                            "targets": [
                                {"item_id": item_ids[2], "source_rows": [4]},
                            ],
                        },
                    ],
                }
            )
        )
        run_ids.append(first["run_id"])
        written = repository.upsert_keyword_batch(
            CompetitorRankKeywordBatchRequest.model_validate(
                {
                    "run_id": first["run_id"],
                    "keyword": keyword,
                    "pages_inspected": 5,
                    "completion_reason": "PAGE_LIMIT_REACHED",
                    "rows": [
                        {
                            "item_id": item_ids[0],
                            "source_rows": [2, 8],
                            "match_status": "MATCHED",
                            "product_url": f"https://www.walmart.com/ip/test/{item_ids[0]}",
                            "page_number": 1,
                            "page_position": 5,
                            "absolute_natural_rank": 5,
                        },
                        {
                            "item_id": item_ids[1],
                            "source_rows": [3],
                            "match_status": "UNMATCHED",
                        },
                    ],
                }
            )
        )
        if not written["verified"] or written["matched_count"] != 1:
            raise AssertionError(f"Unexpected rank write result: {written!r}")
        repository.record_batch_failure(
            CompetitorRankBatchFailureRequest.model_validate(
                {
                    "run_id": first["run_id"],
                    "keyword": other_keyword,
                    "status": "FAILED",
                    "error_code": "EXPECTED_TEST_FAILURE",
                    "error_type": "INTEGRATION_TEST",
                    "error_message": "Expected competitor-rank batch failure.",
                    "unexecuted_targets": [
                        {"item_id": item_ids[2], "source_rows": [4]},
                    ],
                }
            )
        )
        first_summary = repository.finish_run(first["run_id"])
        if first_summary["status"] != "PARTIAL_SUCCESS":
            raise AssertionError(f"Unexpected first run status: {first_summary!r}")

        second = repository.start_run(
            StartCompetitorRankRunRequest.model_validate(
                {
                    "source_type": "INLINE_DIALOG",
                    "keyword_batches": [
                        {
                            "keyword": keyword.upper(),
                            "targets": [{"item_id": item_ids[0], "source_rows": []}],
                        }
                    ],
                }
            )
        )
        run_ids.append(second["run_id"])
        repository.upsert_keyword_batch(
            CompetitorRankKeywordBatchRequest.model_validate(
                {
                    "run_id": second["run_id"],
                    "keyword": keyword.upper(),
                    "pages_inspected": 1,
                    "completion_reason": "ALL_TARGETS_MATCHED",
                    "rows": [
                        {
                            "item_id": item_ids[0],
                            "source_rows": [],
                            "match_status": "MATCHED",
                            "page_number": 1,
                            "page_position": 2,
                            "absolute_natural_rank": 2,
                        }
                    ],
                }
            )
        )
        repository.finish_run(second["run_id"])

        failed_retry = repository.start_run(
            StartCompetitorRankRunRequest.model_validate(
                {
                    "source_type": "INLINE_DIALOG",
                    "keyword_batches": [
                        {
                            "keyword": keyword,
                            "targets": [{"item_id": item_ids[0], "source_rows": []}],
                        }
                    ],
                }
            )
        )
        run_ids.append(failed_retry["run_id"])
        repository.record_batch_failure(
            CompetitorRankBatchFailureRequest.model_validate(
                {
                    "run_id": failed_retry["run_id"],
                    "keyword": keyword,
                    "status": "FAILED",
                    "error_code": "EXPECTED_RETRY_FAILURE",
                    "error_type": "INTEGRATION_TEST",
                    "error_message": "Expected retry failure.",
                    "unexecuted_targets": [{"item_id": item_ids[0], "source_rows": []}],
                }
            )
        )
        repository.finish_run(failed_retry["run_id"])

        with database.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT item_id, run_id, match_status, page_number,
                           page_position, absolute_natural_rank, source_rows
                    FROM walmart_competitor_rank_snapshots
                    WHERE item_id IN (%s, %s, %s) ORDER BY item_id
                    """,
                    tuple(item_ids),
                )
                rows = {row["item_id"]: row for row in cursor.fetchall()}
                if rows[item_ids[0]]["run_id"] != second["run_id"]:
                    raise AssertionError(f"Failed batch overwrote the valid rank: {rows!r}")
                if rows[item_ids[0]]["absolute_natural_rank"] != 2:
                    raise AssertionError(f"Same-day rank upsert failed: {rows!r}")
                if json.loads(rows[item_ids[0]]["source_rows"]) != []:
                    raise AssertionError(f"source_rows were not updated: {rows!r}")
                if rows[item_ids[1]]["match_status"] != "UNMATCHED":
                    raise AssertionError(f"UNMATCHED was not persisted: {rows!r}")
                if item_ids[2] in rows:
                    raise AssertionError(f"Failed batch wrote a snapshot: {rows!r}")

        print(
            json.dumps(
                {
                    "success": True,
                    "partial_status_verified": True,
                    "matched_and_unmatched_verified": True,
                    "normalized_keyword_upsert_verified": True,
                    "failure_preserves_snapshot": True,
                    "failed_batch_writes_zero_snapshots": True,
                },
                ensure_ascii=False,
            )
        )
    finally:
        with database.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM walmart_competitor_rank_snapshots WHERE item_id IN (%s, %s, %s)",
                    tuple(item_ids),
                )
                if run_ids:
                    placeholders = ",".join(["%s"] * len(run_ids))
                    cursor.execute(
                        f"DELETE FROM walmart_competitor_rank_batch_logs WHERE run_id IN ({placeholders})",
                        tuple(run_ids),
                    )
                    cursor.execute(
                        f"DELETE FROM walmart_competitor_rank_runs WHERE run_id IN ({placeholders})",
                        tuple(run_ids),
                    )


if __name__ == "__main__":
    main()
