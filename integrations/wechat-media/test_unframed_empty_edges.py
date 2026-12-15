import unittest

from layout_read_case import LayoutReadCase, block


class UnframedEmptyEdges(LayoutReadCase):
    def test_merged_headers_keep_outer_cells(self):
        text = self.read_once(block([
            ["编号", "日期", "", ""], ["", "语文", "物理", "化学"],
            ["1", "甲", "乙", "丙"], ["2", "丁", "戊", "己"],
        ], depth=2))
        self.assertEqual(text.splitlines(), [
            "【转写表头层数：2】", "| 编号 | 日期 |  |  |", "|  | 语文 | 物理 | 化学 |",
            "| 1 | 甲 | 乙 | 丙 |", "| 2 | 丁 | 戊 | 己 |",
        ])

    def test_three_headers_keep_empty_cells_on_both_edges(self):
        text = self.read_once(block([
            ["编号", "11月10日", "", ""], ["", "周二", "", ""], ["", "语文", "物理", "化学"],
            ["1", "甲", "乙", "丙"], ["2", "丁", "戊", "己"],
        ], depth=3))
        self.assertEqual(text.splitlines()[0], "【转写表头层数：3】")
        self.assertEqual(text.splitlines()[2], "|  | 周二 |  |  |")

    def test_unframed_or_mixed_text_is_not_reformatted(self):
        for text in (
            "编号 | 日期 |  | \n | 语文 | 物理 | 化学\n1 | 甲 | 乙 | 丙",
            "列一 | 列二\n| 甲 | 乙 |\n丙 | 丁",
            "| 编号 | 内容 | 备注 |\n| 1 | 甲 |  |\n| 2 | 乙 | 丙 |",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.read_once(block(text=text)), text)

    def test_shorter_rows_do_not_truncate_longer_rows(self):
        text = self.read_once(block([["列一", "列二"], ["甲", "乙", "丙"], ["丁", "戊"]], depth=1))
        self.assertEqual(text.splitlines()[1:], ["| 列一 | 列二 |", "| 甲 | 乙 | 丙 |", "| 丁 | 戊 |"])


if __name__ == "__main__":
    unittest.main()
