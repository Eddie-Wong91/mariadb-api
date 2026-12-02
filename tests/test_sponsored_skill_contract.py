from __future__ import annotations

import re
import unittest
from pathlib import Path

from sponsored_schemas import SponsoredSnapshotRow


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = PROJECT_ROOT / "walmart" / "accio" / "walmart-sponsored-search-snapshot"


class SponsoredSkillContractTests(unittest.TestCase):
    def test_skill_uses_the_dedicated_sponsored_tools(self) -> None:
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        required_tools = {"health", "start", "submit", "fail", "finish"}
        self.assertIn("submit.py resume", skill)
        for tool in required_tools:
            self.assertIn(f"`{tool}`", skill)
        self.assertNotIn("`start_collection_run`", skill)
        self.assertNotIn("`upsert_collection_batch`", skill)
        self.assertNotIn("`record_collection_failure`", skill)
        self.assertNotIn("`finish_collection_run`", skill)
        self.assertNotIn("workbook-only mode", skill.casefold())
        self.assertNotIn("persistence is optional", skill.casefold())
        self.assertIn("不支持仅生成文件", skill)

    def test_skill_database_fields_match_the_api_row_model(self) -> None:
        reference = (SKILL_DIR / "references" / "schema.md").read_text(encoding="utf-8")
        persistent_section = reference.split("## 入库结果字段", 1)[1].split(
            "## API 入库契约", 1
        )[0]
        database_fields = set(
            re.findall(r"^\| `([^`]+)` \|", persistent_section, flags=re.MULTILINE)
        )
        database_managed = {
            "snapshot_date",
            "keyword",
            "run_id",
            "batch_id",
            "created_at",
            "updated_at",
        }
        payload_fields = set(SponsoredSnapshotRow.model_fields)
        self.assertEqual(payload_fields, database_fields - database_managed)
        self.assertTrue({"brand", "match_status", "absolute_natural_rank"}.isdisjoint(payload_fields))


if __name__ == "__main__":
    unittest.main()
