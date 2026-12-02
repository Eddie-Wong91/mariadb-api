from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator, model_validator

from schemas import BatchFailureStatus, SourceType, StrictModel


SponsoredCompletionReason = Literal["PAGE_LIMIT_REACHED", "NO_NEXT_PAGE"]
SponsoredMaxPages = Literal[3]


def _clean_text(value: str) -> str:
    return " ".join(value.split())


class SponsoredKeywordPlan(StrictModel):
    keyword: str = Field(min_length=1, max_length=255)
    source_rows: list[int] = Field(default_factory=list)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)

    @field_validator("source_rows")
    @classmethod
    def validate_source_rows(cls, value: list[int]) -> list[int]:
        if any(row < 1 for row in value):
            raise ValueError("source_rows must contain positive row numbers")
        return sorted(set(value))


class StartSponsoredRunRequest(StrictModel):
    source_type: SourceType = "DINGTALK_DOCUMENT"
    source_reference: str | None = Field(default=None, min_length=1, max_length=255)
    document_id: str | None = Field(default=None, min_length=1, max_length=255)
    keyword_batches: list[SponsoredKeywordPlan] = Field(min_length=1)
    snapshot_date: date | None = None
    max_pages: SponsoredMaxPages = 3

    @model_validator(mode="after")
    def validate_source_and_keywords(self) -> "StartSponsoredRunRequest":
        keys = [batch.keyword.casefold() for batch in self.keyword_batches]
        if len(keys) != len(set(keys)):
            raise ValueError("keyword_batches must contain each normalized keyword once")

        if self.source_type == "DINGTALK_DOCUMENT":
            if not self.document_id:
                raise ValueError("document_id is required for DINGTALK_DOCUMENT runs")
            if any(not batch.source_rows for batch in self.keyword_batches):
                raise ValueError("document keyword batches require at least one source row")
        else:
            if self.document_id is not None:
                raise ValueError("document_id must be omitted for INLINE_DIALOG runs")
            if any(batch.source_rows for batch in self.keyword_batches):
                raise ValueError("inline keyword batches must use an empty source_rows list")
        return self


class SponsoredSnapshotRow(StrictModel):
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    title: str = Field(min_length=1, max_length=4000)
    product_url: str = Field(min_length=1, max_length=4000)
    page_number: int = Field(ge=1, le=3)
    page_position: int = Field(ge=1)
    sponsored_rank: int = Field(ge=1)
    rating: Decimal | None = Field(default=None, ge=0, le=5)
    review_count: int | None = Field(default=None, ge=0)
    current_price: Decimal | None = Field(default=None, ge=0)
    was_price: Decimal | None = Field(default=None, gt=0)
    discount_rate: Decimal | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_price_fields(self) -> "SponsoredSnapshotRow":
        if self.was_price is None and self.discount_rate is not None:
            raise ValueError("discount_rate requires was_price")
        if self.was_price is not None and self.current_price is None:
            raise ValueError("was_price requires current_price")
        return self


class SponsoredKeywordBatchRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=36)
    keyword: str = Field(min_length=1, max_length=255)
    pages_inspected: int = Field(ge=1, le=3)
    completion_reason: SponsoredCompletionReason
    rows: list[SponsoredSnapshotRow] = Field(default_factory=list)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)

    @model_validator(mode="after")
    def validate_complete_batch(self) -> "SponsoredKeywordBatchRequest":
        item_ids = [row.item_id for row in self.rows]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("rows must contain each item_id once")

        positions = [(row.page_number, row.page_position) for row in self.rows]
        if len(positions) != len(set(positions)):
            raise ValueError("rows must contain each page position at most once")

        ranks = [row.sponsored_rank for row in self.rows]
        if sorted(ranks) != list(range(1, len(self.rows) + 1)):
            raise ValueError("sponsored_rank values must be exactly 1..N")

        if any(row.page_number > self.pages_inspected for row in self.rows):
            raise ValueError("row page_number cannot exceed pages_inspected")
        if self.completion_reason == "PAGE_LIMIT_REACHED" and self.pages_inspected != 3:
            raise ValueError("PAGE_LIMIT_REACHED requires pages_inspected=3")
        return self


class SponsoredBatchFailureRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=36)
    keyword: str = Field(min_length=1, max_length=255)
    status: BatchFailureStatus
    error_code: str = Field(min_length=1, max_length=100)
    error_type: str = Field(min_length=1, max_length=100)
    error_message: str = Field(min_length=1, max_length=2000)
    error_detail: str | None = Field(default=None, max_length=16000)
    pages_inspected: int = Field(default=0, ge=0, le=3)
    discovered_count: int = Field(default=0, ge=0)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)
