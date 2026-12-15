import unittest

from layout_read_case import LayoutReadCase, block


class HeaderlessMatrix(LayoutReadCase):
    def test_each_section_retains_its_own_headers_and_empty_data(self):
        text = self.read_once(
            block(text="中餐菜单"),
            block([["", "周一", "周二"], ["大荤", "甲", "乙"], ["素菜", "丙", "丁"]], depth=1),
            block(text="晚餐菜单"),
            block([["大荤", "", ""], ["小荤", "", ""], ["素菜", "", ""], ["汤", "", ""]]),
        )
        lunch, dinner = text.split("晚餐菜单\n")
        self.assertIn("中餐菜单\n【转写表头层数：1】\n|  | 周一 | 周二 |", lunch)
        self.assertEqual(dinner.splitlines(), [
            "【转写表头层数：0】", "| 大荤 |  |  |", "| 小荤 |  |  |", "| 素菜 |  |  |", "| 汤 |  |  |",
        ])

    def test_multiline_date_stays_in_one_cell_and_raw_read_stays_intact(self):
        date = "11月1日\r\n周一"
        value = block([["", date, "周二"]], depth=1)
        text = self.read_once(value)
        self.assertEqual(text.splitlines(), ["【转写表头层数：1】", "|  | 11月1日 周一 | 周二 |"])
        self.assertEqual(value["rows"][0][1], date)

    def test_embedded_separators_are_preserved(self):
        for separator in ("|", "｜", "\t"):
            with self.subTest(separator=separator):
                cell = "甲" + separator + "乙"
                self.assertIn(cell, self.read_once(block([[cell]])))

    def test_uncertain_and_short_rows_do_not_trigger_second_read(self):
        answer = self.read_once(block([["大荤", "看不清", "?"], ["素菜", ""]]))
        self.assertTrue(answer.endswith("| 大荤 | 看不清 | ? |\n| 素菜 |  |"))

    def test_mixed_notes_and_merged_labels_preserve_original_order(self):
        text = self.read_once(
            block(text="今日安排"),
            block([["上午", "1", "整理资料"], ["", "2", "检查设备"],
                   ["下午", "3", "布置展板"], ["", "4", "清点物品"]]),
            block(text="右侧手写说明：展示结束后归还器材。"),
        )
        self.assertEqual(text.splitlines(), [
            "今日安排", "【转写表头层数：0】", "| 上午 | 1 | 整理资料 |", "|  | 2 | 检查设备 |",
            "| 下午 | 3 | 布置展板 |", "|  | 4 | 清点物品 |", "右侧手写说明：展示结束后归还器材。",
        ])


if __name__ == "__main__":
    unittest.main()
