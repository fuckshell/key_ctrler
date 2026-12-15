"""Offline coverage for single-read transcription and Flash failover."""
import hashlib
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

import image_store
import vision_pipeline as vision
import inference


def block(rows, depth=0, title=""):
    return {"text": title, "header_depth": depth, "rows": rows}


class SingleReadTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(vision, "WORKSPACE", self.root))
        self.path = self.root / "source.png"
        Image.new("RGB", (400, 600), "white").save(self.path)
        self.sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.manifest = {"message_key": "fixture", "kind": "image"}

        for target in ("socket.socket.connect", "subprocess.Popen"):
            denied = stack.enter_context(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(denied.assert_not_called)
        self.stub = lambda name, **kw: stack.enter_context(patch(name, **kw))
        self.stub("vision_pipeline.resolve_detail_image_path", return_value=self.path)
        self.stub("vision_pipeline.get_detail_record", return_value={})
        self.save_detail = self.stub("vision_pipeline.set_detail_answer")
        self.stub("vision_pipeline.is_local_vision_ready", return_value=True)
        self.ready = self.stub("vision_pipeline.is_interactive_vision_ready", return_value=True)
        self.sub = self.stub("inference.infer")
        self.api = self.stub("media_api_burst.call")

    def detail(self):
        # Skip only the process lock. Receipts and image bytes live in the temporary directory.
        return vision.detail_pass.__wrapped__(
            self.path, self.sha, image_store.SCHEDULE_OCR_QUESTION, manifest_row=self.manifest)

    def one_subscription(self, *blocks):
        payload = {"blocks": list(blocks)}
        self.sub.return_value = payload
        result = self.detail()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["provider"], inference.PROVIDER)
        receipt = json.loads(Path(result["read_receipt"]).read_text())
        self.assertEqual(receipt["response"], payload)
        self.assertEqual(receipt["source_sha256"], self.sha)
        self.assertEqual(self.detail()["answer"], result["answer"])
        self.sub.assert_called_once()
        self.api.assert_not_called()
        return result["answer"]

    def test_ragged_rows_with_empty_last_column_and_unreadable_cells(self):
        rows = [[str(i), "", "看不清", ""] for i in range(120)]
        rows[50] = ["单独说明"]
        answer = self.one_subscription(block(rows))
        self.assertIn("| 单独说明 |", answer)
        self.assertTrue(answer.endswith("| 119 |  | 看不清 |  |"))

    def test_invigilation_all_63_rows_and_merged_blanks(self):
        rows = [["场次", "考场", "监考", "备注"]]
        rows.extend(["上午" if i == 1 else "", str(i), f"岗{i}", ""] for i in range(1, 64))
        answer = self.one_subscription(block(rows, 1, "监考表"))
        lines = [line for line in answer.splitlines() if line.startswith("|")]
        self.assertEqual(len(lines), 64)
        self.assertEqual(lines[1], "| 上午 | 1 | 岗1 |  |")
        self.assertEqual(lines[-1], "|  | 63 | 岗63 |  |")

    def test_sections_keep_order_and_explicit_zero_header_depth(self):
        answer = self.one_subscription(
            block([["时段", "事项"], ["上午", "领卡"]], 1, "通知"),
            block([["材料", "数量"], ["纸", "2"]], 0),
            block([["下午", "归还"]], 0, "补充说明"))
        self.assertEqual(answer.count("【转写表头层数：0】"), 2)
        self.assertLess(answer.index("领卡"), answer.index("材料"))
        self.assertLess(answer.index("材料"), answer.index("补充说明"))
        self.assertLess(answer.index("补充说明"), answer.index("归还"))

    def test_merged_time_header_spacing_and_line_breaks(self):
        rows = [["日期", "第一天", "", ""], ["时段", "8:30\n上午", "13:30", "16:00"],
                ["时长", "60 分钟", "", "30分钟"]]
        answer = self.one_subscription(block(rows, 2, "时间表"))
        self.assertIn("【转写表头层数：2】", answer)
        self.assertIn("| 日期 | 第一天 |  |  |", answer)
        self.assertIn("| 时段 | 8:30 上午 | 13:30 | 16:00 |", answer)
        self.assertIn("| 时长 | 60 分钟 |  | 30分钟 |", answer)

    def test_one_api_fallback_preserves_image_schema_and_receipt(self):
        self.sub.side_effect = inference.InferenceUnavailable("subscription-cooling-down")
        self.api.return_value = ({"blocks": [block([["领卡", ""]])]}, "gemini", "gemini-3.8-flash")
        result = self.detail()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["provider"], "gemini")
        self.assertIn("领卡", result["answer"])
        self.assertEqual(self.detail()["read_receipt"], result["read_receipt"])
        self.sub.assert_called_once()
        self.assertEqual(self.sub.call_args.kwargs["image"], self.path)
        self.assertEqual(self.sub.call_args.kwargs["schema"], vision.TABLE_OCR_SCHEMA)
        self.api.assert_called_once_with(self.sub.call_args.args[0], [self.path], schema=vision.TABLE_OCR_SCHEMA)

    def test_subscription_only_does_not_use_paid_fallback(self):
        self.sub.side_effect = inference.InferenceUnavailable("subscription-cooling-down")
        result = vision._structured_table_read(self.path, "转写", subscription_only=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "subscription-cooling-down")
        self.sub.assert_called_once()
        self.api.assert_not_called()

    def test_new_message_yield_propagates_without_fallback(self):
        self.sub.side_effect = inference.InferenceYield("temporary-new-messages-pending")
        with self.assertRaisesRegex(inference.InferenceYield, "temporary-new-messages-pending"):
            self.detail()
        self.sub.assert_called_once()
        self.api.assert_not_called()

    def test_empty_responses_are_not_content(self):
        empty = {"blocks": [block([[" ", ""]])]}
        self.sub.return_value = empty
        self.api.return_value = (empty, "gemini", "gemini-3.8-flash")
        result = self.detail()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "ocr-empty")
        self.assertIsNone(vision.accepted_table_read(self.sha))
        self.assertIsNone(vision.accepted_plain_read(self.sha))
        self.sub.assert_called_once()
        self.api.assert_called_once()
        self.save_detail.assert_not_called()

    def test_provider_failure_is_visible(self):
        self.sub.side_effect = inference.InferenceUnavailable("subscription-cooling-down")
        self.api.side_effect = TimeoutError("api timeout")
        result = self.detail()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "TimeoutError")
        self.sub.assert_called_once()
        self.api.assert_called_once()
        self.save_detail.assert_not_called()

    def test_missing_or_changed_source_cannot_reuse_a_receipt(self):
        self.one_subscription(block([["场次", "上午"]]))
        for action in ("change", "remove"):
            with self.subTest(action=action):
                if action == "change":
                    Image.new("RGB", (400, 600), "red").save(self.path)
                else:
                    self.path.unlink()
                result = self.detail()
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], "image-source-mismatch")
        self.sub.assert_called_once()
        self.api.assert_not_called()

    def summary(self, kind, decision, detail=None):
        self.stub("vision_pipeline.manifest_row_for_sha", return_value=self.manifest)
        self.stub("vision_pipeline.requires_native_image_source", return_value=False)
        self.stub("vision_pipeline.get_thumb_record", return_value={})
        self.save_summary = self.stub("vision_pipeline.set_thumb_summary")
        self.stub("image_retry.is_requested", return_value=False)
        self.stub("image_retry.reserve_summary", return_value={"ok": True})
        self.stub("image_retry.finish_summary")
        self.stub("image_retry.cancel_summary")
        self.stub("vision_pipeline._ollama_structured_summary",
                  return_value={"ok": False, "reason": "subscription-quota-exhausted"})
        first = {"ok": True, "answer": "监考表中有上午场次" if kind == "table" else "沙发上有一只猫",
                 "provider": "gemini", "model": "gemini-3.8-flash",
                 "confidence": .25 if kind == "table" else .95, "content_type": kind,
                 "screening_decision": decision, "evidence": ["画面主体"]}
        fallback = self.stub("vision_pipeline._gemini_structured_summary", return_value=first)
        self.detail_read = self.stub("vision_pipeline.detail_pass", return_value=detail)
        result = vision._thumb_pass_locked.__wrapped__(self.path, self.sha, policy=vision.VisionPolicy())
        fallback.assert_called_once()
        return result

    def test_complete_table_fallback_needs_no_detail(self):
        result = self.summary("table", "summary_complete")
        self.assertTrue(result["ok"], result)
        self.assertIn("上午场次", result["answer"])
        self.detail_read.assert_not_called()
        self.save_summary.assert_called_once()

    def test_photo_keeps_one_fallback(self):
        result = self.summary("photo", "summary_complete")
        self.assertTrue(result["ok"], result)
        self.detail_read.assert_not_called()
        self.save_summary.assert_called_once()

    def test_explicit_detail_uses_one_read(self):
        detail = {"ok": True, "answer": "上午场次 | 岗1", "provider": "gemini", "model": "gemini-3.8-flash"}
        result = self.summary("table", "needs_detail", detail)
        self.assertTrue(result["ok"], result)
        self.assertIn("岗1", result["answer"])
        self.detail_read.assert_called_once()
        self.save_summary.assert_called_once()

    def test_failed_detail_cannot_save_preliminary_summary(self):
        result = self.summary("table", "needs_detail", {"ok": False, "error": "api-timeout"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "api-timeout")
        self.detail_read.assert_called_once()
        self.save_summary.assert_not_called()

    def test_missing_middle_does_not_attempt_detail(self):
        self.ready.return_value = False
        result = self.summary("table", "needs_detail")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "image-tier-not-ready")
        self.detail_read.assert_not_called()
        self.save_summary.assert_not_called()


if __name__ == "__main__":
    unittest.main()
