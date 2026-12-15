import unittest

from layout_read_case import LayoutReadCase, block


class AdjacentBlocks(LayoutReadCase):
    first = block([["姓名", "项目"], ["甲", "一"]], depth=1)
    second = block([["姓名", "项目"], ["乙", "二"]], depth=1)

    def test_two_tables_preserve_caption_and_order(self):
        self.assertEqual(
            self.read_once(block(text="原图总标题"), self.first, self.second),
            "原图总标题\n【转写表头层数：1】\n| 姓名 | 项目 |\n| 甲 | 一 |\n"
            "【转写表区：2】\n【转写表头层数：1】\n| 姓名 | 项目 |\n| 乙 | 二 |",
        )

    def test_reversed_input_is_not_reordered(self):
        answer = self.read_once(self.second, self.first)
        self.assertLess(answer.index("| 乙 | 二 |"), answer.index("| 甲 | 一 |"))

    def test_single_table_has_no_section_label(self):
        self.assertNotIn("转写表区", self.read_once(self.first))

    def test_marker_like_visible_text_is_preserved(self):
        answer = self.read_once(block(text="【转写表区：1】"), self.first)
        self.assertTrue(answer.startswith("【转写表区：1】\n"))

    def test_short_second_table_retains_both_records(self):
        answer = self.read_once(self.first, block([["姓名", "项目"], ["乙"]], depth=1))
        self.assertIn("| 甲 | 一 |", answer)
        self.assertTrue(answer.endswith("| 乙 |"))


if __name__ == "__main__":
    unittest.main()
