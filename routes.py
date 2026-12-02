from schemas import StrictModel
from schemas import StartRunRequest, KeywordBatchRequest, BatchFailureRequest
from sponsored_schemas import StartSponsoredRunRequest, SponsoredKeywordBatchRequest, SponsoredBatchFailureRequest
from sponsored_repository import SponsoredRepository
from competitor_rank_schemas import StartCompetitorRankRunRequest, CompetitorRankKeywordBatchRequest, CompetitorRankBatchFailureRequest
from competitor_rank_repository import CompetitorRankRepository
from competitor_schemas import StartCompetitorRunRequest, CompetitorSnapshotRow, CompetitorItemFailureRequest
from competitor_repository import CompetitorRepository
from inventory_schemas import StartInventoryRunRequest, InventorySnapshotRow, InventoryItemFailureRequest
from inventory_repository import InventoryRepository


class CompetitorResult(StrictModel):
    run_id: str
    row: CompetitorSnapshotRow


class InventoryResult(StrictModel):
    run_id: str
    row: InventorySnapshotRow


def register_tasks(register, finish_model):
    register("natural-search", "start", StartRunRequest,
             lambda db, body: db.start_run(body))
    register("natural-search", "submit", KeywordBatchRequest,
             lambda db, body: db.upsert_keyword_batch(body))
    register("natural-search", "fail", BatchFailureRequest,
             lambda db, body: db.record_batch_failure(body))
    register("natural-search", "finish", finish_model,
             lambda db, body: db.finish_run(body.run_id))

    register("sponsored-search", "start", StartSponsoredRunRequest,
             lambda db, body: SponsoredRepository(db).start_run(body))
    register("sponsored-search", "submit", SponsoredKeywordBatchRequest,
             lambda db, body: SponsoredRepository(db).upsert_keyword_batch(body))
    register("sponsored-search", "fail", SponsoredBatchFailureRequest,
             lambda db, body: SponsoredRepository(db).record_batch_failure(body))
    register("sponsored-search", "finish", finish_model,
             lambda db, body: SponsoredRepository(db).finish_run(body.run_id))

    register("competitor-rank", "start", StartCompetitorRankRunRequest,
             lambda db, body: CompetitorRankRepository(db).start_run(body))
    register("competitor-rank", "submit", CompetitorRankKeywordBatchRequest,
             lambda db, body: CompetitorRankRepository(db).upsert_keyword_batch(body))
    register("competitor-rank", "fail", CompetitorRankBatchFailureRequest,
             lambda db, body: CompetitorRankRepository(db).record_batch_failure(body))
    register("competitor-rank", "finish", finish_model,
             lambda db, body: CompetitorRankRepository(db).finish_run(body.run_id))

    register("competitor-item", "start", StartCompetitorRunRequest,
             lambda db, body: CompetitorRepository(db).start_run(body))
    register("competitor-item", "submit", CompetitorResult,
             lambda db, body: CompetitorRepository(db).upsert_item(body.run_id, body.row))
    register("competitor-item", "fail", CompetitorItemFailureRequest,
             lambda db, body: CompetitorRepository(db).record_item_failure(body))
    register("competitor-item", "finish", finish_model,
             lambda db, body: CompetitorRepository(db).finish_run(body.run_id))

    register("inventory", "start", StartInventoryRunRequest,
             lambda db, body: InventoryRepository(db).start_run(body))
    register("inventory", "submit", InventoryResult,
             lambda db, body: InventoryRepository(db).upsert_item(body.run_id, body.row))
    register("inventory", "fail", InventoryItemFailureRequest,
             lambda db, body: InventoryRepository(db).record_item_failure(body))
    register("inventory", "finish", finish_model,
             lambda db, body: InventoryRepository(db).finish_run(body.run_id))
