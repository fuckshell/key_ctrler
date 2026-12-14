"""Regression checks for date, session and clock under one time header."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scoped_table_consensus import from_receipts
import vision_pipeline as vision


class MergedTimeHeader(unittest.TestCase):
    def value(self):
        return {"blocks": [
            {"text": "模拟活动表", "header_depth": 0, "rows": []},
            {"text": "", "header_depth": 1, "rows": [
                ["时间", "", "", "活动", "区域"],
                ["2日\n周一", "上午", "09:05~09:30", "甲", "A"],
                ["", "", "10：00 至 10：45", "乙", "B"],
                ["", "下午", "14:00-14:45", "丙", "C"],
                ["3日", "上午", "8:00～9:20", "丁", "D"],
            ]},
        ]}

    def test_titled_schedule_round_trip(self):
        value = self.value()
        answer = vision._table_blocks_answer(value)
        rows = vision._rectangular_table_rows(answer)
        self.assertEqual(rows[:2], ["模拟活动表", "【转写表头层数：1】"])
        self.assertEqual(vision._rectangular_table_rows("\n".join(rows)), rows)
        self.assertTrue(vision._table_mapping_complete({"content_type": "table", "table_rows": rows}))
        self.assertFalse(vision._rectangular_table_rows("\n".join(rows[2:])))
        self.assertEqual(rows[2], "时间 |  |  | 活动 | 区域")
        self.assertEqual(rows[3], "2日 周一 | 上午 | 09:05~09:30 | 甲 | A")
        self.assertEqual(rows[4], "|  |  | 10：00 至 10：45 | 乙 | B |")

    def test_invalid_or_unheaded_cells_remain_rejected(self):
        for index, col, cell in (
            (0, 0, "其他"), (0, 3, ""), (0, 4, ""),
            (1, 0, ""), (1, 1, ""), (1, 0, "0日"), (4, 0, "32日"),
            (3, 1, "其他"), (1, 2, "24:01-25:59"), (1, 2, "8:60-9:30"),
            (1, 2, "8:00-8:00"), (2, 2, "9:30-8:00"), (4, 2, ""),
        ):
            with self.subTest(index=index, col=col, cell=cell):
                value = self.value()
                value["blocks"][1]["rows"][index][col] = cell
                with self.assertRaisesRegex(ValueError, "table-row-mapping-incomplete"):
                    vision._table_blocks_answer(value)

    def test_independent_reads_must_agree(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(vision, "WORKSPACE", root))
        source = "a" * 64
        paths = [root / "first.json", root / "review.json"]

        def write(index, value):
            paths[index].write_text(json.dumps({
                "source_sha256": source, "prompt_sha256": str(index) * 64,
                "provider": "gemini", "model": "gemini-flash", "response": value,
            }))

        write(0, self.value())
        write(1, self.value())
        result = from_receipts(paths, source, root)
        self.assertTrue(vision._verified_table_result(result))
        second = self.value()
        second["blocks"][1]["rows"][1][2] = "09:15~09:30"
        write(1, second)
        with self.assertRaisesRegex(ValueError, "full-table-reads-disagree"):
            from_receipts(paths, source, root)
        self.assertFalse(vision._verified_table_result(result))


if __name__ == "__main__":
    unittest.main()
