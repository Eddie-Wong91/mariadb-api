from __future__ import annotations

import unittest

from pydantic import ValidationError

from competitor_rank_schemas import (
    CompetitorRankKeywordBatchRequest,
    CompetitorRankSnapshotRow,
    StartCompetitorRankRunRequest,
)


class CompetitorRankValidationTests(unittest.TestCase):
    def test_document_run_requires_source_rows_and_fixed_five_pages(self) -> None:
        request = StartCompetitorRankRunRequest.model_validate(
            {
                "document_id": "doc-1",
                "keyword_batches": [
                    {
                        "keyword": "  mini   projector ",
                        "targets": [{"item_id": "123", "source_rows": [8, 2, 8]}],
                    }
                ],
            }
        )
        self.assertEqual(request.keyword_batches[0].keyword, "mini projector")
        self.assertEqual(request.keyword_batches[0].targets[0].source_rows, [2, 8])
        self.assertEqual(request.max_pages, 5)
        with self.assertRaises(ValidationError):
            StartCompetitorRankRunRequest.model_validate(
                {
                    "document_id": "doc-1",
                    "max_pages": 4,
                    "keyword_batches": [
                        {"keyword": "projector", "targets": [{"item_id": "123"}]}
                    ],
                }
            )

    def test_run_rejects_duplicate_normalized_keywords_and_items(self) -> None:
        with self.assertRaises(ValidationError):
            StartCompetitorRankRunRequest.model_validate(
                {
                    "document_id": "doc-1",
                    "keyword_batches": [
                        {
                            "keyword": "Projector",
                            "targets": [{"item_id": "123", "source_rows": [2]}],
                        },
                        {
                            "keyword": " projector ",
                            "targets": [{"item_id": "456", "source_rows": [3]}],
                        },
                    ],
                }
            )
        with self.assertRaises(ValidationError):
            StartCompetitorRankRunRequest.model_validate(
                {
                    "document_id": "doc-1",
                    "keyword_batches": [
                        {
                            "keyword": "projector",
                            "targets": [
                                {"item_id": "123", "source_rows": [2]},
                                {"item_id": "123", "source_rows": [4]},
                            ],
                        }
                    ],
                }
            )

    def test_matched_and_unmatched_row_contract(self) -> None:
        matched = CompetitorRankSnapshotRow(
            item_id="123",
            source_rows=[2],
            match_status="MATCHED",
            page_number=2,
            page_position=4,
            absolute_natural_rank=36,
        )
        self.assertEqual(matched.absolute_natural_rank, 36)
        with self.assertRaises(ValidationError):
            CompetitorRankSnapshotRow(
                item_id="123",
                source_rows=[2],
                match_status="MATCHED",
                page_number=1,
            )
        with self.assertRaises(ValidationError):
            CompetitorRankSnapshotRow(
                item_id="123",
                source_rows=[2],
                match_status="UNMATCHED",
                page_number=5,
            )

    def test_complete_batch_requires_exact_completion_semantics(self) -> None:
        request = CompetitorRankKeywordBatchRequest.model_validate(
            {
                "run_id": "run-1",
                "keyword": "projector",
                "pages_inspected": 5,
                "completion_reason": "PAGE_LIMIT_REACHED",
                "rows": [
                    {
                        "item_id": "123",
                        "source_rows": [2],
                        "match_status": "MATCHED",
                        "page_number": 1,
                        "page_position": 3,
                        "absolute_natural_rank": 3,
                    },
                    {
                        "item_id": "456",
                        "source_rows": [3],
                        "match_status": "UNMATCHED",
                    },
                ],
            }
        )
        self.assertEqual(len(request.rows), 2)
        with self.assertRaises(ValidationError):
            CompetitorRankKeywordBatchRequest.model_validate(
                {
                    "run_id": "run-1",
                    "keyword": "projector",
                    "pages_inspected": 2,
                    "completion_reason": "ALL_TARGETS_MATCHED",
                    "rows": [
                        {
                            "item_id": "456",
                            "source_rows": [3],
                            "match_status": "UNMATCHED",
                        }
                    ],
                }
            )

    def test_row_model_has_no_name_or_brand_matching_fields(self) -> None:
        fields = set(CompetitorRankSnapshotRow.model_fields)
        self.assertNotIn("title", fields)
        self.assertNotIn("brand", fields)


if __name__ == "__main__":
    unittest.main()
