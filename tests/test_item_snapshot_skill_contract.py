from __future__ import annotations

import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_ROOT = PROJECT_ROOT / "walmart" / "accio"


class ItemSnapshotSkillContractTests(unittest.TestCase):
    def _read_skill(self, name: str) -> str:
        return (SKILL_ROOT / name / "SKILL.md").read_text(encoding="utf-8")

    def test_competitor_skill_uses_matching_api_contract(self) -> None:
        skill = self._read_skill("walmart-competitor-snapshot")
        required = {"health", "start", "submit", "fail", "finish"}
        self.assertIn("submit.py resume", skill)
        for tool in required:
            self.assertIn(f"`{tool}`", skill)
        self.assertIn('source_type: "DINGTALK_DOCUMENT"', skill)
        self.assertIn('source_type: "INLINE_DIALOG"', skill)
        self.assertIn("source_rows: []", skill)
        self.assertIn("(snapshot_date, item_id)", skill)
        self.assertIn("run_id` 前 8 位", skill)
        self.assertIn("不要传 `discount_rate`", skill)
        self.assertIn("`category` 和 `product_line`", skill)
        self.assertIn("不要在 `CompetitorSnapshotRow` 中重复传", skill)
        self.assertIn("严格使用以下 15 列", skill)

    def test_inventory_skill_uses_matching_api_contract(self) -> None:
        skill = self._read_skill("walmart-inventory-snapshot")
        required = {"health", "start", "submit", "fail", "finish"}
        self.assertIn("submit.py resume", skill)
        for tool in required:
            self.assertIn(f"`{tool}`", skill)
        self.assertIn('source_type: "DINGTALK_DOCUMENT"', skill)
        self.assertIn('source_type: "INLINE_DIALOG"', skill)
        self.assertIn("source_rows: []", skill)
        self.assertIn("(snapshot_date, item_id)", skill)
        self.assertIn("run_id` 前 8 位", skill)
        for state in ("VALUE", "NULL_VALUE", "NO_SHIPPING_OPTION"):
            self.assertIn(f'quantity_state: "{state}"', skill)
        self.assertIn('snapshot_status: "NOT_FOUND"', skill)
        self.assertIn("失败工具不得写商品快照", skill)

    def test_skills_do_not_retain_workbook_only_wording(self) -> None:
        forbidden = ("不接数据库", "不称为数据库", "不声称写入数据库", "本地唯一")
        for name in ("walmart-competitor-snapshot", "walmart-inventory-snapshot"):
            skill = self._read_skill(name)
            for phrase in forbidden:
                self.assertNotIn(phrase, skill)


if __name__ == "__main__":
    unittest.main()
