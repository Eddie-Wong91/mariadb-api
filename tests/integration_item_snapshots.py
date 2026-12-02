from __future__ import annotations

import json
import sys
import uuid
from decimal import Decimal
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from competitor_repository import CompetitorRepository
from competitor_schemas import (
    CompetitorItemFailureRequest,
    CompetitorSnapshotRow,
    StartCompetitorRunRequest,
)
from config import get_settings
from database import Database
from inventory_repository import InventoryRepository
from inventory_schemas import (
    InventoryItemFailureRequest,
    InventorySnapshotRow,
    StartInventoryRunRequest,
)


def main() -> None:
    database = Database(get_settings())
    competitor = CompetitorRepository(database)
    inventory = InventoryRepository(database)
    suffix = str(int(uuid.uuid4().hex[:12], 16)).zfill(15)[-15:]
    competitor_ids = [f"8{suffix[:14]}", f"7{suffix[:14]}", f"6{suffix[:14]}"]
    inventory_ids = [f"5{suffix[:14]}", f"4{suffix[:14]}", f"3{suffix[:14]}"]
    competitor_run_ids: list[str] = []
    inventory_run_ids: list[str] = []

    try:
        first = competitor.start_run(
            StartCompetitorRunRequest.model_validate(
                {
                    "source_type": "INLINE_DIALOG",
                    "source_reference": f"integration-competitor-{suffix}",
                    "targets": [
                        {
                            "item_id": item_id,
                            "category": "Integration Category",
                            "product_line": "Integration Product Line",
                        }
                        for item_id in competitor_ids
                    ],
                }
            )
        )
        competitor_run_ids.append(first["run_id"])
        found = competitor.upsert_item(
            first["run_id"],
            CompetitorSnapshotRow(
                item_id=competitor_ids[0],
                snapshot_status="FOUND",
                product_url=f"https://www.walmart.com/ip/test/{competitor_ids[0]}",
                brand="Integration Brand",
                rating=Decimal("4.3"),
                review_count=10,
                coupon_amount=Decimal("5.00"),
                current_price=Decimal("39.99"),
                was_price=Decimal("69.99"),
                main_image_count=6,
                has_video=True,
                has_brand_highlights=False,
                tags=["Overall pick", "Rollback"],
            ),
        )
        expected_discount = Decimal("0.428633")
        if Decimal(found["discount_rate"]) != expected_discount:
            raise AssertionError(f"Unexpected computed discount: {found!r}")
        competitor.upsert_item(
            first["run_id"],
            CompetitorSnapshotRow(
                item_id=competitor_ids[1],
                snapshot_status="NOT_FOUND",
            ),
        )
        competitor.record_item_failure(
            CompetitorItemFailureRequest(
                run_id=first["run_id"],
                item_id=competitor_ids[2],
                status="FAILED",
                error_code="EXPECTED_TEST_FAILURE",
                error_type="INTEGRATION_TEST",
                error_message="Expected competitor failure.",
            )
        )
        first_summary = competitor.finish_run(first["run_id"])
        if first_summary["status"] != "PARTIAL_SUCCESS":
            raise AssertionError(f"Unexpected competitor status: {first_summary!r}")

        second = competitor.start_run(
            StartCompetitorRunRequest.model_validate(
                {
                    "source_type": "INLINE_DIALOG",
                    "targets": [
                        {
                            "item_id": competitor_ids[0],
                            "category": "Updated Category",
                            "product_line": "Updated Product Line",
                        }
                    ],
                }
            )
        )
        competitor_run_ids.append(second["run_id"])
        competitor.upsert_item(
            second["run_id"],
            CompetitorSnapshotRow(
                item_id=competitor_ids[0],
                snapshot_status="FOUND",
                product_url=f"https://www.walmart.com/ip/test/{competitor_ids[0]}",
                current_price=Decimal("38.99"),
                tags=[],
            ),
        )
        competitor.finish_run(second["run_id"])

        failed_retry = competitor.start_run(
            StartCompetitorRunRequest.model_validate(
                {
                    "source_type": "INLINE_DIALOG",
                    "targets": [
                        {
                            "item_id": competitor_ids[0],
                            "category": "Failed Category",
                            "product_line": "Failed Product Line",
                        }
                    ],
                }
            )
        )
        competitor_run_ids.append(failed_retry["run_id"])
        competitor.record_item_failure(
            CompetitorItemFailureRequest(
                run_id=failed_retry["run_id"],
                item_id=competitor_ids[0],
                status="FAILED",
                error_code="EXPECTED_RETRY_FAILURE",
                error_type="INTEGRATION_TEST",
                error_message="Expected retry failure.",
            )
        )
        competitor.finish_run(failed_retry["run_id"])

        inventory_run = inventory.start_run(
            StartInventoryRunRequest.model_validate(
                {
                    "source_type": "INLINE_DIALOG",
                    "source_reference": f"integration-inventory-{suffix}",
                    "targets": [{"item_id": item_id} for item_id in inventory_ids],
                }
            )
        )
        inventory_run_ids.append(inventory_run["run_id"])
        inventory.upsert_item(
            inventory_run["run_id"],
            InventorySnapshotRow(
                item_id=inventory_ids[0],
                snapshot_status="READ",
                product_url=f"https://business.walmart.com/ip/test/{inventory_ids[0]}",
                quantity_state="VALUE",
                available_quantity=0,
            ),
        )
        inventory.upsert_item(
            inventory_run["run_id"],
            InventorySnapshotRow(
                item_id=inventory_ids[1],
                snapshot_status="READ",
                product_url=f"https://business.walmart.com/ip/test/{inventory_ids[1]}",
                quantity_state="NULL_VALUE",
                available_quantity=None,
            ),
        )
        inventory.upsert_item(
            inventory_run["run_id"],
            InventorySnapshotRow(
                item_id=inventory_ids[2],
                snapshot_status="NOT_FOUND",
            ),
        )
        inventory_summary = inventory.finish_run(inventory_run["run_id"])
        if inventory_summary["status"] != "SUCCESS":
            raise AssertionError(f"Unexpected inventory status: {inventory_summary!r}")

        with database.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT category, product_line, run_id, current_price,
                           discount_rate, tags_json
                    FROM walmart_competitor_snapshots WHERE item_id = %s
                    """,
                    (competitor_ids[0],),
                )
                competitor_row = cursor.fetchone()
                if competitor_row["run_id"] != second["run_id"]:
                    raise AssertionError(f"Failed run overwrote competitor snapshot: {competitor_row!r}")
                if competitor_row["category"] != "Updated Category":
                    raise AssertionError(f"Competitor category was not updated: {competitor_row!r}")
                if competitor_row["product_line"] != "Updated Product Line":
                    raise AssertionError(f"Competitor product line was not updated: {competitor_row!r}")
                if Decimal(str(competitor_row["current_price"])) != Decimal("38.99"):
                    raise AssertionError(f"Competitor upsert failed: {competitor_row!r}")
                if json.loads(competitor_row["tags_json"]) != []:
                    raise AssertionError(f"Competitor tags were not replaced: {competitor_row!r}")

                cursor.execute(
                    """
                    SELECT item_id, snapshot_status, quantity_state, available_quantity
                    FROM walmart_inventory_snapshots
                    WHERE item_id IN (%s, %s, %s) ORDER BY item_id
                    """,
                    tuple(inventory_ids),
                )
                inventory_rows = {row["item_id"]: row for row in cursor.fetchall()}
                if inventory_rows[inventory_ids[0]]["available_quantity"] != 0:
                    raise AssertionError(f"Zero inventory was not preserved: {inventory_rows!r}")
                if inventory_rows[inventory_ids[1]]["quantity_state"] != "NULL_VALUE":
                    raise AssertionError(f"Null inventory state was not preserved: {inventory_rows!r}")
                if inventory_rows[inventory_ids[2]]["snapshot_status"] != "NOT_FOUND":
                    raise AssertionError(f"Inventory NOT_FOUND was not persisted: {inventory_rows!r}")

        print(
            json.dumps(
                {
                    "success": True,
                    "competitor_partial_status_verified": True,
                    "competitor_same_day_upsert_verified": True,
                    "competitor_failure_preserves_snapshot": True,
                    "inventory_zero_verified": True,
                    "inventory_null_verified": True,
                    "inventory_not_found_verified": True,
                },
                ensure_ascii=False,
            )
        )
    finally:
        with database.transaction() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM walmart_competitor_snapshots WHERE item_id IN (%s, %s, %s)",
                    tuple(competitor_ids),
                )
                if competitor_run_ids:
                    placeholders = ",".join(["%s"] * len(competitor_run_ids))
                    cursor.execute(
                        f"DELETE FROM walmart_competitor_item_logs WHERE run_id IN ({placeholders})",
                        tuple(competitor_run_ids),
                    )
                    cursor.execute(
                        f"DELETE FROM walmart_competitor_snapshot_runs WHERE run_id IN ({placeholders})",
                        tuple(competitor_run_ids),
                    )
                cursor.execute(
                    "DELETE FROM walmart_inventory_snapshots WHERE item_id IN (%s, %s, %s)",
                    tuple(inventory_ids),
                )
                if inventory_run_ids:
                    placeholders = ",".join(["%s"] * len(inventory_run_ids))
                    cursor.execute(
                        f"DELETE FROM walmart_inventory_item_logs WHERE run_id IN ({placeholders})",
                        tuple(inventory_run_ids),
                    )
                    cursor.execute(
                        f"DELETE FROM walmart_inventory_snapshot_runs WHERE run_id IN ({placeholders})",
                        tuple(inventory_run_ids),
                    )


if __name__ == "__main__":
    main()
