from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator, model_validator

from schemas import BatchFailureStatus, SourceType, StrictModel


CompetitorSnapshotStatus = Literal["FOUND", "NOT_FOUND"]


def _clean_text(value: str) -> str:
    return " ".join(value.split())


class CompetitorTarget(StrictModel):
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    category: str = Field(min_length=1, max_length=255)
    product_line: str = Field(min_length=1, max_length=255)
    source_rows: list[int] = Field(default_factory=list)

    @field_validator("category", "product_line")
    @classmethod
    def normalize_classification(cls, value: str) -> str:
        cleaned = _clean_text(value)
        if not cleaned:
            raise ValueError("category and product_line must not be blank")
        return cleaned

    @field_validator("source_rows")
    @classmethod
    def validate_source_rows(cls, value: list[int]) -> list[int]:
        if any(row < 1 for row in value):
            raise ValueError("source_rows must contain positive row numbers")
        return sorted(set(value))


class StartCompetitorRunRequest(StrictModel):
    source_type: SourceType = "DINGTALK_DOCUMENT"
    source_reference: str | None = Field(default=None, min_length=1, max_length=255)
    document_id: str | None = Field(default=None, min_length=1, max_length=255)
    targets: list[CompetitorTarget] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_source_and_targets(self) -> "StartCompetitorRunRequest":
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


class CompetitorSnapshotRow(StrictModel):
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    snapshot_status: CompetitorSnapshotStatus
    product_url: str | None = Field(default=None, max_length=4000)
    brand: str | None = Field(default=None, max_length=255)
    rating: Decimal | None = Field(default=None, ge=0, le=5)
    review_count: int | None = Field(default=None, ge=0)
    coupon_amount: Decimal | None = Field(default=None, gt=0)
    current_price: Decimal | None = Field(default=None, ge=0)
    was_price: Decimal | None = Field(default=None, gt=0)
    main_image_count: int | None = Field(default=None, ge=0)
    has_video: bool | None = None
    has_brand_highlights: bool | None = None
    tags: list[str] | None = Field(default=None, max_length=100)

    @field_validator("brand")
    @classmethod
    def normalize_brand(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _clean_text(value)
        return cleaned or None

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [_clean_text(tag) for tag in value]
        if any(not tag for tag in cleaned):
            raise ValueError("tags must not contain blank values")
        if any(len(tag) > 500 for tag in cleaned):
            raise ValueError("each tag must be at most 500 characters")
        return list(dict.fromkeys(cleaned))

    @model_validator(mode="after")
    def validate_status_and_prices(self) -> "CompetitorSnapshotRow":
        detail_fields = (
            self.product_url,
            self.brand,
            self.rating,
            self.review_count,
            self.coupon_amount,
            self.current_price,
            self.was_price,
            self.main_image_count,
            self.has_video,
            self.has_brand_highlights,
            self.tags,
        )
        if self.snapshot_status == "FOUND":
            if not self.product_url:
                raise ValueError("FOUND rows require product_url")
        elif any(value is not None for value in detail_fields):
            raise ValueError("NOT_FOUND rows must not contain product detail fields")

        if self.was_price is not None:
            if self.current_price is None:
                raise ValueError("was_price requires current_price")
            if self.current_price > self.was_price:
                raise ValueError("current_price cannot exceed was_price")
        return self


class CompetitorItemFailureRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=36)
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    status: BatchFailureStatus
    error_code: str = Field(min_length=1, max_length=100)
    error_type: str = Field(min_length=1, max_length=100)
    error_message: str = Field(min_length=1, max_length=2000)
    error_detail: str | None = Field(default=None, max_length=16000)
