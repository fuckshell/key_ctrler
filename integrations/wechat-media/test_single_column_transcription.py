import unittest

from layout_read_case import LayoutReadCase, block


class SingleColumnTranscription(LayoutReadCase):
    def test_single_column_keeps_every_line(self):
        answer = self.read_once(block([["甲、乙、丙"], ["丁、戊、己"]]))
        self.assertEqual(answer.splitlines()[1:], ["| 甲、乙、丙 |", "| 丁、戊、己 |"])

    def test_single_column_with_header(self):
        answer = self.read_once(block([["项目"], ["甲"], ["乙"]], depth=1))
        self.assertEqual(answer, "【转写表头层数：1】\n| 项目 |\n| 甲 |\n| 乙 |")

    def test_single_record_without_header(self):
        self.assertEqual(self.read_once(block([["甲", "乙"]])), "【转写表头层数：0】\n| 甲 | 乙 |")

    def test_missing_cells_and_unclear_text_remain_visible(self):
        answer = self.read_once(block([["甲"], [], ["乙", "丙"], ["看不清"]]))
        self.assertEqual(answer.splitlines()[1:], ["| 甲 |", "|  |", "| 乙 | 丙 |", "| 看不清 |"])

    def test_plain_lines_remain_plain_text(self):
        for text in ("甲\n乙\n丙", "|甲|\n|乙|\n|丙|"):
            with self.subTest(text=text):
                self.assertEqual(self.read_once(block(text=text)), text)


if __name__ == "__main__":
    unittest.main()
