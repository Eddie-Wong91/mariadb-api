from __future__ import annotations

import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = PROJECT_ROOT / "walmart" / "accio" / "walmart-competitor-rank-snapshot"


class CompetitorRankSkillContractTests(unittest.TestCase):
    def test_skill_uses_dedicated_api_tools_and_fixed_page_limit(self) -> None:
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        required = {"health", "start", "submit", "fail", "finish"}
        self.assertIn("submit.py resume", skill)
        for tool in required:
            self.assertIn(f"`{tool}`", skill)
        self.assertIn("固定 `max_pages: 5`", skill)
        self.assertIn("不得为每个 itemId 单独搜索", skill)
        self.assertIn("不点击商品卡", skill)

    def test_skill_does_not_use_name_matching(self) -> None:
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        extraction = (SKILL_DIR / "references" / "extraction.md").read_text(encoding="utf-8")
        combined = skill + extraction
        self.assertNotIn("title", combined.casefold())
        self.assertNotIn("标题", combined)
        self.assertNotIn("商品名称", combined)
        self.assertIn("明确禁止使用 `data-item-id`", extraction)
        self.assertIn("严格等于 `Sponsored`", extraction)


if __name__ == "__main__":
    unittest.main()
