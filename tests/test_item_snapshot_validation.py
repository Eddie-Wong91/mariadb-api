from __future__ import annotations

import unittest

from pydantic import ValidationError

from competitor_schemas import CompetitorSnapshotRow, StartCompetitorRunRequest
from inventory_schemas import InventorySnapshotRow, StartInventoryRunRequest


class ItemSnapshotValidationTests(unittest.TestCase):
    def test_competitor_inline_targets_use_empty_source_rows(self) -> None:
        request = StartCompetitorRunRequest.model_validate(
            {
                "source_type": "INLINE_DIALOG",
                "targets": [
                    {
                        "item_id": "123",
                        "category": "  Home   Electronics ",
                        "product_line": " Projectors ",
                    }
                ],
            }
        )
        self.assertEqual(request.targets[0].source_rows, [])
        self.assertEqual(request.targets[0].category, "Home Electronics")
        self.assertEqual(request.targets[0].product_line, "Projectors")

    def test_competitor_targets_require_classification(self) -> None:
        for target in (
            {"item_id": "123", "product_line": "Projectors"},
            {"item_id": "123", "category": "Electronics"},
            {"item_id": "123", "category": "   ", "product_line": "Projectors"},
        ):
            with self.subTest(target=target), self.assertRaises(ValidationError):
                StartCompetitorRunRequest.model_validate(
                    {"source_type": "INLINE_DIALOG", "targets": [target]}
                )

    def test_competitor_document_requires_source_rows(self) -> None:
        with self.assertRaises(ValidationError):
            StartCompetitorRunRequest.model_validate(
                {
                    "document_id": "doc-1",
                    "targets": [
                        {
                            "item_id": "123",
                            "category": "Electronics",
                            "product_line": "Projectors",
                        }
                    ],
                }
            )

    def test_competitor_found_requires_url_and_valid_price_relation(self) -> None:
        with self.assertRaises(ValidationError):
            CompetitorSnapshotRow.model_validate(
                {"item_id": "123", "snapshot_status": "FOUND"}
            )
        with self.assertRaises(ValidationError):
            CompetitorSnapshotRow.model_validate(
                {
                    "item_id": "123",
                    "snapshot_status": "FOUND",
                    "product_url": "https://www.walmart.com/ip/test/123",
                    "current_price": "20.00",
                    "was_price": "10.00",
                }
            )

    def test_competitor_not_found_rejects_details(self) -> None:
        with self.assertRaises(ValidationError):
            CompetitorSnapshotRow.model_validate(
                {
                    "item_id": "123",
                    "snapshot_status": "NOT_FOUND",
                    "brand": "Acme",
                }
            )

    def test_inventory_inline_targets_use_empty_source_rows(self) -> None:
        request = StartInventoryRunRequest.model_validate(
            {
                "source_type": "INLINE_DIALOG",
                "targets": [{"item_id": "123"}],
            }
        )
        self.assertEqual(request.targets[0].source_rows, [])

    def test_inventory_preserves_zero_quantity(self) -> None:
        row = InventorySnapshotRow.model_validate(
            {
                "item_id": "123",
                "snapshot_status": "READ",
                "product_url": "https://business.walmart.com/ip/test/123",
                "quantity_state": "VALUE",
                "available_quantity": 0,
            }
        )
        self.assertEqual(row.available_quantity, 0)

    def test_inventory_null_states_reject_quantity(self) -> None:
        with self.assertRaises(ValidationError):
            InventorySnapshotRow.model_validate(
                {
                    "item_id": "123",
                    "snapshot_status": "READ",
                    "product_url": "https://business.walmart.com/ip/test/123",
                    "quantity_state": "NULL_VALUE",
                    "available_quantity": 1,
                }
            )

    def test_inventory_not_found_rejects_result_fields(self) -> None:
        with self.assertRaises(ValidationError):
            InventorySnapshotRow.model_validate(
                {
                    "item_id": "123",
                    "snapshot_status": "NOT_FOUND",
                    "quantity_state": "NO_SHIPPING_OPTION",
                }
            )


if __name__ == "__main__":
    unittest.main()
