"""Formatting-only differences must not conceal conflicting schedule cells."""
from copy import deepcopy
import unittest

from scoped_table_consensus import _full_table_consensus


class TimeHeaderPair(unittest.TestCase):
    def value(self):
        return {"blocks": [
            {"text": "演示安排（1月2日）", "header_depth": 0, "rows": []},
            {"text": "", "header_depth": 1, "rows": [
                ["时间", "", "", "活动", "时长"],
                ["2日\n周一", "上午", "09:05~09:30", "甲\n乙", "25分钟"],
                ["", "", "10:00~10:45", "丙", "45分钟"],
            ]},
        ]}

    def test_escaped_newline_requires_corresponding_real_break(self):
        left, right = self.value(), self.value()
        row = right["blocks"][1]["rows"][1]
        row[0], row[3] = "2日\\n周一", "甲\\n乙"
        original = deepcopy(right)
        for pair in ((left, right), (right, left)):
            self.assertTrue(_full_table_consensus(*pair)["ok"])
        self.assertEqual(right, original)
        row[3] = "甲乙\\n"
        with self.assertRaises(ValueError):
            _full_table_consensus(left, right)

    def test_unit_spaces_only(self):
        right = self.value()
        right["blocks"][0]["text"] = "演示安排（1 月 2 日）"
        right["blocks"][1]["rows"][1][4] = "25 分钟"
        self.assertTrue(_full_table_consensus(self.value(), right)["ok"])
        for col, mutation in [(0, "3日\n周一"), (1, "下午"), (2, "09:06~09:30"),
                              (2, "0 9:05~09:30"), (3, "甲\n丙"),
                              (4, "26 分钟"), (4, "2 5 分钟"), (4, "25 秒")]:
            with self.subTest(col=col, mutation=mutation):
                changed = deepcopy(right)
                changed["blocks"][1]["rows"][1][col] = mutation
                with self.assertRaises(ValueError):
                    _full_table_consensus(self.value(), changed)
        right["blocks"][0]["text"] = "演示安排（11 月 2 日）"
        with self.assertRaises(ValueError):
            _full_table_consensus(self.value(), right)

    def test_other_tables_unchanged(self):
        left = self.value()
        left["blocks"][1]["rows"][0][:3] = ["日期", "时段", "时间"]
        right = deepcopy(left)
        right["blocks"][1]["rows"][1][4] = "25 分钟"
        with self.assertRaises(ValueError):
            _full_table_consensus(left, right)
