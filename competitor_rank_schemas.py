from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field, field_validator, model_validator

from schemas import BatchFailureStatus, SourceType, StrictModel


CompetitorRankMatchStatus = Literal["MATCHED", "UNMATCHED"]
CompetitorRankCompletionReason = Literal[
    "ALL_TARGETS_MATCHED",
    "PAGE_LIMIT_REACHED",
    "NO_NEXT_PAGE",
]
CompetitorRankMaxPages = Literal[5]


def _clean_text(value: str) -> str:
    return " ".join(value.split())


class CompetitorRankTarget(StrictModel):
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^\d+$")
    source_rows: list[int] = Field(default_factory=list)

    @field_validator("source_rows")
    @classmethod
    def validate_source_rows(cls, value: list[int]) -> list[int]:
        if any(row < 1 for row in value):
            raise ValueError("source_rows must contain positive row numbers")
        return sorted(set(value))


class CompetitorRankKeywordPlan(StrictModel):
    keyword: str = Field(min_length=1, max_length=255)
    targets: list[CompetitorRankTarget] = Field(min_length=1)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)

    @model_validator(mode="after")
    def unique_targets(self) -> "CompetitorRankKeywordPlan":
        item_ids = [target.item_id for target in self.targets]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("targets must contain each item_id once")
        return self


class StartCompetitorRankRunRequest(StrictModel):
    source_type: SourceType = "DINGTALK_DOCUMENT"
    source_reference: str | None = Field(default=None, min_length=1, max_length=255)
    document_id: str | None = Field(default=None, min_length=1, max_length=255)
    keyword_batches: list[CompetitorRankKeywordPlan] = Field(min_length=1)
    snapshot_date: date | None = None
    max_pages: CompetitorRankMaxPages = 5

    @model_validator(mode="after")
    def validate_source_and_keywords(self) -> "StartCompetitorRankRunRequest":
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


class CompetitorRankSnapshotRow(CompetitorRankTarget):
    match_status: CompetitorRankMatchStatus
    product_url: str | None = Field(default=None, max_length=4000)
    page_number: int | None = Field(default=None, ge=1, le=5)
    page_position: int | None = Field(default=None, ge=1)
    absolute_natural_rank: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_match_fields(self) -> "CompetitorRankSnapshotRow":
        result_fields = (
            self.product_url,
            self.page_number,
            self.page_position,
            self.absolute_natural_rank,
        )
        if self.match_status == "MATCHED":
            required = (self.page_number, self.page_position, self.absolute_natural_rank)
            if any(value is None for value in required):
                raise ValueError(
                    "MATCHED rows require page_number, page_position, and absolute_natural_rank"
                )
            if self.absolute_natural_rank < self.page_position:
                raise ValueError("absolute_natural_rank cannot be less than page_position")
        elif any(value is not None for value in result_fields):
            raise ValueError("UNMATCHED rows must not contain product result fields")
        return self


class CompetitorRankKeywordBatchRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=36)
    keyword: str = Field(min_length=1, max_length=255)
    pages_inspected: int = Field(ge=1, le=5)
    completion_reason: CompetitorRankCompletionReason
    rows: list[CompetitorRankSnapshotRow] = Field(min_length=1)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)

    @model_validator(mode="after")
    def validate_complete_batch(self) -> "CompetitorRankKeywordBatchRequest":
        item_ids = [row.item_id for row in self.rows]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("rows must contain each item_id once")

        matched = [row for row in self.rows if row.match_status == "MATCHED"]
        positions = [(row.page_number, row.page_position) for row in matched]
        if len(positions) != len(set(positions)):
            raise ValueError("matched rows must contain each page position at most once")
        ranks = [row.absolute_natural_rank for row in matched]
        if len(ranks) != len(set(ranks)):
            raise ValueError("matched rows must contain each absolute rank at most once")
        if any(row.page_number > self.pages_inspected for row in matched):
            raise ValueError("row page_number cannot exceed pages_inspected")
        if self.completion_reason == "ALL_TARGETS_MATCHED" and len(matched) != len(self.rows):
            raise ValueError("ALL_TARGETS_MATCHED requires every row to be MATCHED")
        if self.completion_reason == "PAGE_LIMIT_REACHED":
            if self.pages_inspected != 5:
                raise ValueError("PAGE_LIMIT_REACHED requires pages_inspected=5")
            if len(matched) == len(self.rows):
                raise ValueError("PAGE_LIMIT_REACHED requires at least one UNMATCHED row")
        if self.completion_reason == "NO_NEXT_PAGE" and len(matched) == len(self.rows):
            raise ValueError("NO_NEXT_PAGE requires at least one UNMATCHED row")
        return self


class CompetitorRankBatchFailureRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=36)
    keyword: str = Field(min_length=1, max_length=255)
    status: BatchFailureStatus
    error_code: str = Field(min_length=1, max_length=100)
    error_type: str = Field(min_length=1, max_length=100)
    error_message: str = Field(min_length=1, max_length=2000)
    error_detail: str | None = Field(default=None, max_length=16000)
    pages_inspected: int = Field(default=0, ge=0, le=5)
    processed_count: int = Field(default=0, ge=0)
    matched_count: int = Field(default=0, ge=0)
    unmatched_count: int = Field(default=0, ge=0)
    unexecuted_targets: list[CompetitorRankTarget] = Field(default_factory=list)

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        return _clean_text(value)

    @model_validator(mode="after")
    def validate_counts(self) -> "CompetitorRankBatchFailureRequest":
        if self.matched_count + self.unmatched_count > self.processed_count:
            raise ValueError("matched_count + unmatched_count cannot exceed processed_count")
        item_ids = [target.item_id for target in self.unexecuted_targets]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("unexecuted_targets must contain each item_id once")
        return self
