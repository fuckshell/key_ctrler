import unittest

import vision_pipeline as vision
from layout_read_case import LayoutReadCase, block


class DatedClassTableTests(LayoutReadCase):
    title = "四年级11月12日（星期四）临时课表"
    rows = [
        ["节次", "1", "2", "3", "4"],
        ["班级", "", "", "", ""],
        ["四年级1班", "数学", "语文", "英语", "化学"],
        ["四年级2班", "语文", "数学", "化学", "英语"],
    ]

    def test_class_period_mapping_does_not_require_weekday_columns(self):
        text = self.read_once(block(self.rows, depth=2, text=self.title))
        self.assertTrue(vision.schedule_ocr_mapping_complete(text))
        self.assertFalse(vision._is_weekly_lesson_grid(text))

    def test_caption_or_partial_table_stays_available(self):
        for rows in (
            [],
            [self.rows[0], ["班级", "四年级1班", "四年级2班"]],
            [["1", "2", "3", "4"], self.rows[2]],
            [["班级", "四年级1班", "四年级2班"], ["四年级1班", "物理", "语文"]],
            [["四年级1班", "物理", "语文"]],
        ):
            with self.subTest(rows=rows):
                text = self.read_once(block(rows, text=self.title))
                self.assertIn(self.title, text)
                self.assertTrue(vision.schedule_ocr_mapping_complete(text))
                self.assertFalse(vision._is_weekly_lesson_grid(text))
                for row in rows:
                    self.assertIn(" | ".join(row), text)

    def test_repeated_period_and_class_are_not_removed(self):
        answer = self.read_once(block([
            ["班级", "1", "1", "3", "4"],
            ["四年级1班", "数学", "语文"],
            ["四年级1班", "未知", "数学", "化学", "英语"],
        ], depth=1, text=self.title))
        self.assertIn("| 班级 | 1 | 1 | 3 | 4 |", answer)
        self.assertIn("| 四年级1班 | 数学 | 语文 |\n| 四年级1班 | 未知 | 数学 | 化学 | 英语 |", answer)

    def test_merged_class_header_and_note_survive_one_read(self):
        note = "提醒：午辅、晚辅正常进行。"
        text = self.read_once(block(text=self.title), block(self.rows, depth=2), block(text=note))
        self.assertEqual(text.splitlines(), [
            self.title,
            "【转写表头层数：2】",
            "| 节次 | 1 | 2 | 3 | 4 |",
            "| 班级 |  |  |  |  |",
            "| 四年级1班 | 数学 | 语文 | 英语 | 化学 |",
            "| 四年级2班 | 语文 | 数学 | 化学 | 英语 |",
            note,
        ])

    def test_no_text_is_not_a_schedule(self):
        for value in ("", "  \n", None):
            with self.subTest(value=value):
                self.assertFalse(vision.schedule_ocr_mapping_complete(value))


if __name__ == "__main__":
    unittest.main()
