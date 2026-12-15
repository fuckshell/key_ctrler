"""Seat maps should retain visible positions without a repeat recognition pass."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import image_retry
import image_store
from layout_read_case import LayoutReadCase, block
import vision_pipeline as vision


class SeatingTableContractTests(LayoutReadCase):
    rows = [
        ["排号/座号", "3", "2", "1"],
        ["第1排", "甲", "", "乙"],
        ["第2排", "", "", ""],
        ["第3排", "丙", "丁", ""],
    ]
    expected = (
        "座位表\n【转写表头层数：1】\n| 排号/座号 | 3 | 2 | 1 |\n"
        "| 第1排 | 甲 |  | 乙 |\n| 第2排 |  |  |  |\n| 第3排 | 丙 | 丁 |  |"
    )

    def test_empty_row_and_seat_order_survive_one_read_and_reuse(self):
        self.assertEqual(self.read_once(block(self.rows, depth=1, text="座位表")), self.expected)

    def test_missing_column_does_not_drop_names_or_invent_a_seat(self):
        rows = [self.rows[0], self.rows[1], ["第2排", "", ""], ["第3排", "丙", "丁"]]
        result = self.read_once(block(rows, depth=1, text="座位表"), block(text="讲台在前方"))
        self.assertEqual(result.splitlines(), [
            "座位表", "【转写表头层数：1】", "| 排号/座号 | 3 | 2 | 1 |",
            "| 第1排 | 甲 |  | 乙 |", "| 第2排 |  |  |", "| 第3排 | 丙 | 丁 |", "讲台在前方",
        ])

    def test_legacy_coordinate_text_is_not_discarded(self):
        legacy = ("座位表\n第1排：\n第1排 | 3列 | 甲\n第1排 | 1列 | 乙\n"
                  "第2排：（全空）\n第3排：\n第3排 | 3列 | 丙\n第3排 | 2列 | 丁")
        self.assertEqual(self.read_once(block(text=legacy)), legacy)

    def test_summary_reuses_source_bound_seating_data_without_retry(self):
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            source = root / "seating.jpg"
            source.write_bytes(b"synthetic seating source")
            sha = vision.file_sha256(source)
            stack.enter_context(patch("socket.socket.connect", side_effect=AssertionError("offline")))
            stack.enter_context(patch("subprocess.Popen", side_effect=AssertionError("offline")))
            stack.enter_context(patch.object(vision, "WORKSPACE", root))
            stack.enter_context(patch.object(image_store, "CACHE_PATH", root / "cache.json"))
            for name, value in (("manifest_row_for_sha", {"message_key": "fixture"}),
                                ("is_local_vision_ready", True), ("is_interactive_vision_ready", True)):
                stack.enter_context(patch.object(vision, name, return_value=value))
            stack.enter_context(patch.object(image_retry, "is_requested", return_value=False))
            reserve = stack.enter_context(patch.object(
                image_retry, "reserve_summary", side_effect=AssertionError("unexpected summary retry")))
            provider = stack.enter_context(patch.object(
                vision, "subscription_infer", return_value={"blocks": [block(self.rows, depth=1, text="座位表")]}))
            read = vision._structured_table_read(source, image_store.SCHEDULE_OCR_QUESTION)
            self.assertTrue(read["ok"], read)
            result = vision._thumb_pass_locked.__wrapped__(source, sha, tags={"content_pool": "fixture"})
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["cache_hit"])
            self.assertEqual(result["screening_decision"], "summary_complete")
            self.assertEqual(result["answer"], self.expected)
            self.assertEqual(result["source_sha256"], sha)
            self.assertIn(read["read_receipt"], result["evidence"])
            reserve.assert_not_called()
            provider.assert_called_once()

            source.write_bytes(b"another seating source")
            mismatch = vision.ensure_schedule_ocr.__wrapped__(
                source, sha, tags={"content_pool": "fixture"}, manifest_row={"message_key": "fixture"})
            self.assertFalse(mismatch["ok"], mismatch)
            self.assertEqual(mismatch["reason"], "image-source-mismatch")
            provider.assert_called_once()


if __name__ == "__main__":
    unittest.main()
