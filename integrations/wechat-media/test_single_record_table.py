import unittest

from layout_read_case import LayoutReadCase, block
import repair_backlog_2489 as backlog


class SingleRecordTable(LayoutReadCase):
    header = ["年级", "实际课时", "学员", "扣费人数", "上课日期", "上课时间"]
    row = ["高二", "2.00", "甲", "1", "2026-06-07", "10:10 - 12:10"]

    @staticmethod
    def record(text):
        return {
            "summary": "一条课程记录", "readable_text": text, "confidence": 0.9,
            "screening_reason": "图片中有课程记录", "screening_decision": "summary_complete",
            "content_type": "table", "evidence": ["可见上课日期"], "file": "fixture.jpg",
        }

    def test_one_record_passes_downstream_without_consensus_metadata(self):
        text = self.read_once(block([self.header, self.row], depth=1))
        self.assertIn("| 高二 | 2.00 | 甲 | 1 | 2026-06-07 | 10:10 - 12:10 |", text)
        self.assertTrue(backlog.valid_result(self.record(text)))

    def test_header_alone_does_not_create_a_record(self):
        text = self.read_once(block([self.header], depth=1))
        self.assertEqual(text.splitlines(), [
            "【转写表头层数：1】", "| 年级 | 实际课时 | 学员 | 扣费人数 | 上课日期 | 上课时间 |",
        ])

    def test_blank_header_unknown_cell_and_short_record_pass_downstream(self):
        text = self.read_once(block([
            ["年级", "实际课时", "", "扣费人数", "上课日期", "上课时间"],
            ["高二", "2.00", "看不清", "1", "2026-06-07"],
        ], depth=1))
        self.assertIn("| 年级 | 实际课时 |  | 扣费人数 |", text)
        self.assertTrue(text.endswith("| 高二 | 2.00 | 看不清 | 1 | 2026-06-07 |"))
        self.assertTrue(backlog.valid_result(self.record(text)))

    def test_missing_text_and_failed_source_are_not_accepted(self):
        self.assertFalse(backlog.valid_result(self.record("  ")))
        self.assertFalse(backlog.valid_result({**self.record("高二"), "bytes_verified": False}))


if __name__ == "__main__":
    unittest.main()
