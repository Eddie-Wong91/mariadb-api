from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from schemas import BatchFailureStatus, SourceType, StrictModel


InventorySnapshotStatus = Literal["READ", "NOT_FOUND"]
InventoryQuantityState = Literal["VALUE", "NULL_VALUE", "NO_SHIPPING_OPTION"]
MAX_SAFE_INTEGER = 9_007_199_254_740_991


class InventoryTarget(StrictModel):
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    source_rows: list[int] = Field(default_factory=list)

    @field_validator("source_rows")
    @classmethod
    def validate_source_rows(cls, value: list[int]) -> list[int]:
        if any(row < 1 for row in value):
            raise ValueError("source_rows must contain positive row numbers")
        return sorted(set(value))


class StartInventoryRunRequest(StrictModel):
    source_type: SourceType = "DINGTALK_DOCUMENT"
    source_reference: str | None = Field(default=None, min_length=1, max_length=255)
    document_id: str | None = Field(default=None, min_length=1, max_length=255)
    targets: list[InventoryTarget] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_source_and_targets(self) -> "StartInventoryRunRequest":
        item_ids = [target.item_id for target in self.targets]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("targets must contain each item_id once")
        if self.source_type == "DINGTALK_DOCUMENT":
            if not self.document_id:
                raise ValueError("document_id is required for DINGTALK_DOCUMENT runs")
            if any(not target.source_rows for target in self.targets):
                raise ValueError("document targets require at least one source row")
        else:
            if self.document_id is not None:
                raise ValueError("document_id must be omitted for INLINE_DIALOG runs")
            if any(target.source_rows for target in self.targets):
                raise ValueError("inline targets must use an empty source_rows list")
        return self


class InventorySnapshotRow(StrictModel):
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    snapshot_status: InventorySnapshotStatus
    product_url: str | None = Field(default=None, max_length=4000)
    quantity_state: InventoryQuantityState | None = None
    available_quantity: int | None = Field(default=None, ge=0, le=MAX_SAFE_INTEGER)

    @model_validator(mode="after")
    def validate_status_and_quantity(self) -> "InventorySnapshotRow":
        if self.snapshot_status == "NOT_FOUND":
            if self.product_url is not None or self.quantity_state is not None or self.available_quantity is not None:
                raise ValueError("NOT_FOUND rows must not contain inventory result fields")
            return self

        if not self.product_url:
            raise ValueError("READ rows require product_url")
        if self.quantity_state is None:
            raise ValueError("READ rows require quantity_state")
        if self.quantity_state == "VALUE":
            if self.available_quantity is None:
                raise ValueError("VALUE requires available_quantity")
        elif self.available_quantity is not None:
            raise ValueError("NULL_VALUE and NO_SHIPPING_OPTION require null available_quantity")
        return self


class InventoryItemFailureRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=36)
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    status: BatchFailureStatus
    error_code: str = Field(min_length=1, max_length=100)
    error_type: str = Field(min_length=1, max_length=100)
    error_message: str = Field(min_length=1, max_length=2000)
    error_detail: str | None = Field(default=None, max_length=16000)
