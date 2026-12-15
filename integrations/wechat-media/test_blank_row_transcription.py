import unittest

import vision_pipeline as v
from layout_read_case import LayoutReadCase, block


class BlankRows(LayoutReadCase):
    def test_explicit_blank_and_duplicate_rows_are_preserved(self):
        answer = self.read_once(block([[""], ["甲"], [""], ["甲"], [""]]))
        self.assertEqual(answer.splitlines()[1:], ["|  |", "| 甲 |", "|  |", "| 甲 |", "|  |"])

    def test_no_visible_text_is_not_a_completed_read(self):
        for blocks in ([], [block([[""], ["  "]])], [block([[]], text="\t")]):
            with self.subTest(blocks=blocks), self.assertRaisesRegex(ValueError, "^ocr-empty$"):
                v._table_blocks_answer({"blocks": blocks})

    def test_invalid_provider_payload_does_not_become_visible_text(self):
        for bad in (None, {"blocks": "甲"}, {"blocks": [None]},
                    {"blocks": [block([["甲"], [None]])]}, {"blocks": [block(["甲"])]}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "^invalid-ocr-json$"):
                v._table_blocks_answer(bad)

    def test_duplicate_unframed_rows_remain_visible(self):
        text = "项目 | 内容\n甲 | 乙\n甲 | 乙"
        self.assertEqual(self.read_once(block(text=text)), text)


if __name__ == "__main__":
    unittest.main()
