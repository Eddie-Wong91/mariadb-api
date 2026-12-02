from __future__ import annotations

import unittest

from pydantic import ValidationError

from schemas import BatchFailureRequest, SnapshotRow, StartRunRequest, derive_final_status
from sponsored_schemas import (
    SponsoredKeywordBatchRequest,
    SponsoredSnapshotRow,
    StartSponsoredRunRequest,
)


class ValidationTests(unittest.TestCase):
    def test_matched_row_requires_rank_fields(self) -> None:
        with self.assertRaises(ValidationError):
            SnapshotRow.model_validate(
                {"item_id": "123", "brand": "Acme", "match_status": "MATCHED"}
            )

    def test_unmatched_row_rejects_product_values(self) -> None:
        with self.assertRaises(ValidationError):
            SnapshotRow.model_validate(
                {
                    "item_id": "123",
                    "brand": "Acme",
                    "match_status": "UNMATCHED",
                    "current_price": "9.99",
                }
            )

    def test_start_run_rejects_duplicate_normalized_keywords(self) -> None:
        payload = {
            "document_id": "doc-1",
            "keyword_batches": [
                {"keyword": "Projector", "targets": [{"item_id": "1", "brand": "A"}]},
                {"keyword": " projector ", "targets": [{"item_id": "2", "brand": "B"}]},
            ],
        }
        with self.assertRaises(ValidationError):
            StartRunRequest.model_validate(payload)

    def test_document_run_requires_document_id_and_source_rows(self) -> None:
        with self.assertRaises(ValidationError):
            StartRunRequest.model_validate(
                {
                    "source_type": "DINGTALK_DOCUMENT",
                    "keyword_batches": [
                        {"keyword": "projector", "targets": [{"item_id": "1", "brand": "A"}]}
                    ],
                }
            )

    def test_inline_run_accepts_empty_source_rows_without_document_id(self) -> None:
        request = StartRunRequest.model_validate(
            {
                "source_type": "INLINE_DIALOG",
                "source_reference": "ding-message-1",
                "keyword_batches": [
                    {"keyword": "projector", "targets": [{"item_id": "1", "brand": "A"}]}
                ],
            }
        )
        self.assertIsNone(request.document_id)
        self.assertEqual(request.keyword_batches[0].targets[0].source_rows, [])

    def test_inline_run_rejects_document_fields_and_source_rows(self) -> None:
        with self.assertRaises(ValidationError):
            StartRunRequest.model_validate(
                {
                    "source_type": "INLINE_DIALOG",
                    "document_id": "doc-1",
                    "keyword_batches": [
                        {
                            "keyword": "projector",
                            "targets": [{"item_id": "1", "brand": "A", "source_rows": [2]}],
                        }
                    ],
                }
            )

    def test_final_status_derivation(self) -> None:
        self.assertEqual(derive_final_status(["SUCCESS", "SUCCESS"]), "SUCCESS")
        self.assertEqual(derive_final_status(["SUCCESS", "FAILED"]), "PARTIAL_SUCCESS")
        self.assertEqual(derive_final_status(["BLOCKED"]), "BLOCKED")
        self.assertEqual(derive_final_status(["FAILED"]), "FAILED")

    def test_failure_rejects_duplicate_unexecuted_targets(self) -> None:
        with self.assertRaises(ValidationError):
            BatchFailureRequest.model_validate(
                {
                    "run_id": "run-1",
                    "keyword": "projector",
                    "status": "FAILED",
                    "error_code": "PAGE_ERROR",
                    "error_type": "PAGE_LOAD",
                    "error_message": "Page did not load",
                    "unexecuted_targets": [
                        {"item_id": "123", "brand": "Acme"},
                        {"item_id": "123", "brand": "acme"},
                    ],
                }
            )

    def test_sponsored_document_run_requires_source_rows(self) -> None:
        with self.assertRaises(ValidationError):
            StartSponsoredRunRequest.model_validate(
                {
                    "document_id": "doc-1",
                    "keyword_batches": [{"keyword": "projector"}],
                }
            )

    def test_sponsored_inline_run_accepts_keyword_only_batches(self) -> None:
        request = StartSponsoredRunRequest.model_validate(
            {
                "source_type": "INLINE_DIALOG",
                "source_reference": "message-1",
                "keyword_batches": [{"keyword": " projector "}],
                "max_pages": 3,
            }
        )
        self.assertEqual(request.keyword_batches[0].keyword, "projector")
        self.assertEqual(request.keyword_batches[0].source_rows, [])

    def test_sponsored_complete_empty_batch_is_valid(self) -> None:
        request = SponsoredKeywordBatchRequest.model_validate(
            {
                "run_id": "run-1",
                "keyword": "projector",
                "pages_inspected": 1,
                "completion_reason": "NO_NEXT_PAGE",
                "rows": [],
            }
        )
        self.assertEqual(request.rows, [])

    def test_sponsored_batch_rejects_duplicate_items_and_rank_gaps(self) -> None:
        base = {
            "title": "Test",
            "product_url": "https://www.walmart.com/ip/test/123",
            "page_number": 1,
            "page_position": 1,
        }
        with self.assertRaises(ValidationError):
            SponsoredKeywordBatchRequest.model_validate(
                {
                    "run_id": "run-1",
                    "keyword": "projector",
                    "pages_inspected": 3,
                    "completion_reason": "PAGE_LIMIT_REACHED",
                    "rows": [
                        {**base, "item_id": "123", "sponsored_rank": 1},
                        {**base, "item_id": "123", "sponsored_rank": 2},
                    ],
                }
            )
        with self.assertRaises(ValidationError):
            SponsoredKeywordBatchRequest.model_validate(
                {
                    "run_id": "run-1",
                    "keyword": "projector",
                    "pages_inspected": 3,
                    "completion_reason": "PAGE_LIMIT_REACHED",
                    "rows": [{**base, "item_id": "123", "sponsored_rank": 2}],
                }
            )

    def test_sponsored_batch_rejects_duplicate_page_positions(self) -> None:
        with self.assertRaises(ValidationError):
            SponsoredKeywordBatchRequest.model_validate(
                {
                    "run_id": "run-1",
                    "keyword": "projector",
                    "pages_inspected": 3,
                    "completion_reason": "PAGE_LIMIT_REACHED",
                    "rows": [
                        {
                            "item_id": "123",
                            "title": "A",
                            "product_url": "https://www.walmart.com/ip/a/123",
                            "page_number": 1,
                            "page_position": 1,
                            "sponsored_rank": 1,
                        },
                        {
                            "item_id": "456",
                            "title": "B",
                            "product_url": "https://www.walmart.com/ip/b/456",
                            "page_number": 1,
                            "page_position": 1,
                            "sponsored_rank": 2,
                        },
                    ],
                }
            )

    def test_sponsored_row_rejects_natural_snapshot_fields(self) -> None:
        with self.assertRaises(ValidationError):
            SponsoredSnapshotRow.model_validate(
                {
                    "item_id": "123",
                    "brand": "Acme",
                    "title": "Test",
                    "product_url": "https://www.walmart.com/ip/test/123",
                    "page_number": 1,
                    "page_position": 1,
                    "sponsored_rank": 1,
                }
            )


if __name__ == "__main__":
    unittest.main()
