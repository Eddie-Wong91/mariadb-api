from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


FinalStatus = Literal["SUCCESS", "PARTIAL_SUCCESS", "FAILED", "BLOCKED"]
BatchFailureStatus = Literal["FAILED", "BLOCKED"]
MatchStatus = Literal["MATCHED", "UNMATCHED"]
SourceType = Literal["DINGTALK_DOCUMENT", "INLINE_DIALOG"]


def _clean_text(value: str) -> str:
    return " ".join(value.split())


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TargetIdentity(StrictModel):
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    brand: str = Field(min_length=1, max_length=255)
    source_rows: list[int] = Field(default_factory=list)

    @field_validator("brand")
    @classmethod
    def normalize_brand(cls, value: str) -> str:
        return _clean_text(value)

    @field_validator("source_rows")
    @classmethod
    def validate_source_rows(cls, value: list[int]) -> list[int]:
        if any(row < 1 for row in value):
            raise ValueError("source_rows must contain positive row numbers")
        return sorted(set(value))


class KeywordPlan(StrictModel):
    keyword: str = Field(min_length=1, max_length=255)
    targets: list[TargetIdentity] = Field(min_length=1)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)

    @model_validator(mode="after")
    def unique_targets(self) -> "KeywordPlan":
        keys = [(target.item_id, target.brand.casefold()) for target in self.targets]
        if len(keys) != len(set(keys)):
            raise ValueError("targets must be unique by item_id and normalized brand")
        return self


class StartRunRequest(StrictModel):
    source_type: SourceType = "DINGTALK_DOCUMENT"
    source_reference: str | None = Field(default=None, min_length=1, max_length=255)
    document_id: str | None = Field(default=None, min_length=1, max_length=255)
    keyword_batches: list[KeywordPlan] = Field(min_length=1)
    snapshot_date: date | None = None

    @model_validator(mode="after")
    def validate_source_and_keywords(self) -> "StartRunRequest":
        keys = [batch.keyword.casefold() for batch in self.keyword_batches]
        if len(keys) != len(set(keys)):
            raise ValueError("keyword_batches must contain each normalized keyword once")

        targets = [target for batch in self.keyword_batches for target in batch.targets]
        if self.source_type == "DINGTALK_DOCUMENT":
            if not self.document_id:
                raise ValueError("document_id is required for DINGTALK_DOCUMENT runs")
            if any(not target.source_rows for target in targets):
                raise ValueError("document targets require at least one source row")
        else:
            if self.document_id is not None:
                raise ValueError("document_id must be omitted for INLINE_DIALOG runs")
            if any(target.source_rows for target in targets):
                raise ValueError("inline targets must use an empty source_rows list")
        return self


class SnapshotRow(TargetIdentity):
    match_status: MatchStatus
    title: str | None = Field(default=None, max_length=4000)
    url: str | None = Field(default=None, max_length=4000)
    page_number: int | None = Field(default=None, ge=1)
    page_position: int | None = Field(default=None, ge=1)
    absolute_natural_rank: int | None = Field(default=None, ge=1)
    rating: Decimal | None = Field(default=None, ge=0, le=5)
    review_count: int | None = Field(default=None, ge=0)
    current_price: Decimal | None = Field(default=None, ge=0)
    was_price: Decimal | None = Field(default=None, gt=0)
    discount_rate: Decimal | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_match_fields(self) -> "SnapshotRow":
        result_fields = (
            self.title,
            self.url,
            self.page_number,
            self.page_position,
            self.absolute_natural_rank,
            self.rating,
            self.review_count,
            self.current_price,
            self.was_price,
            self.discount_rate,
        )
        if self.match_status == "MATCHED":
            required = (self.title, self.url, self.page_number, self.page_position, self.absolute_natural_rank)
            if any(value is None or value == "" for value in required):
                raise ValueError("MATCHED rows require title, url, page number, page position, and rank")
        elif any(value is not None for value in result_fields):
            raise ValueError("UNMATCHED rows must not contain product result fields")

        if self.was_price is None and self.discount_rate is not None:
            raise ValueError("discount_rate requires was_price")
        if self.was_price is not None and self.current_price is None:
            raise ValueError("was_price requires current_price")
        return self


class KeywordBatchRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=36)
    keyword: str = Field(min_length=1, max_length=255)
    rows: list[SnapshotRow] = Field(min_length=1)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)

    @model_validator(mode="after")
    def unique_rows(self) -> "KeywordBatchRequest":
        keys = [(row.item_id, row.brand.casefold()) for row in self.rows]
        if len(keys) != len(set(keys)):
            raise ValueError("rows must be unique by item_id and normalized brand")
        return self


class BatchFailureRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=36)
    keyword: str = Field(min_length=1, max_length=255)
    status: BatchFailureStatus
    error_code: str = Field(min_length=1, max_length=100)
    error_type: str = Field(min_length=1, max_length=100)
    error_message: str = Field(min_length=1, max_length=2000)
    error_detail: str | None = Field(default=None, max_length=16000)
    processed_count: int = Field(default=0, ge=0)
    matched_count: int = Field(default=0, ge=0)
    unmatched_count: int = Field(default=0, ge=0)
    unexecuted_targets: list[TargetIdentity] = Field(default_factory=list)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)

    @model_validator(mode="after")
    def validate_counts(self) -> "BatchFailureRequest":
        if self.matched_count + self.unmatched_count > self.processed_count:
            raise ValueError("matched_count + unmatched_count cannot exceed processed_count")
        keys = [(target.item_id, target.brand.casefold()) for target in self.unexecuted_targets]
        if len(keys) != len(set(keys)):
            raise ValueError("unexecuted_targets must be unique by item_id and normalized brand")
        return self


def derive_final_status(batch_statuses: list[str | None]) -> FinalStatus:
    successful = sum(status == "SUCCESS" for status in batch_statuses)
    blocked = sum(status == "BLOCKED" for status in batch_statuses)
    non_successful = len(batch_statuses) - successful
    if batch_statuses and non_successful == 0:
        return "SUCCESS"
    if successful > 0:
        return "PARTIAL_SUCCESS"
    if blocked > 0:
        return "BLOCKED"
    return "FAILED"
