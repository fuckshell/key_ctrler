"""Offline regressions for partial OCR. No production caches, queue or models."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import image_retry
import image_store
import vision_pipeline as vision


ROUTE = {"provider": "antigravity-subscription", "model": "gemini-4-hydrogen-medium"}


def payload(rows, text=""):
    return {"blocks": [{"text": text, "header_depth": 0, "rows": rows}]}


class PartialOCR(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "sample.png"
        self.path.write_bytes(b"offline-fixture")
        self.sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.manifest = {"file_sha": self.sha}
        self.patch(vision, "WORKSPACE", self.root)
        self.patch(image_store, "CACHE_PATH", self.root / "vision.json")
        self.patch(vision, "manifest_row_for_sha", return_value=self.manifest)
        self.patch(vision, "is_interactive_vision_ready", return_value=True)
        self.patch(vision, "is_local_vision_ready", return_value=True)
        self.patch(image_retry, "is_requested", return_value=False)
        self.reserve = self.patch(image_retry, "reserve_summary", return_value={"ok": True})
        self.patch(image_retry, "finish_summary")
        self.patch(vision, "_gemini_api", side_effect=AssertionError("unexpected API"))
        self.patch(vision, "_gemini_structured_summary", side_effect=AssertionError("unexpected API"))
        self.infer = self.patch(vision, "subscription_infer", side_effect=AssertionError("unexpected inference"))

    def patch(self, *args, **kwargs):
        item = patch.object(*args, **kwargs)
        self.addCleanup(item.stop)
        return item.start()

    def receipt(self, response, name="1", **extra):
        directory = self.root / "state/table-read-evidence" / self.sha
        directory.mkdir(parents=True, exist_ok=True)
        file = directory / (name + ".json")
        data = {**ROUTE, "source_sha256": self.sha, "response": response,
                "validation": "rejected", "validation_error": "table-row-mapping-incomplete",
                **extra}
        file.write_text(json.dumps(data))
        return file

    def schedule(self, sha=None):
        return vision.ensure_schedule_ocr(self.path, sha or self.sha, user_asked=True)

    def thumb(self):
        return vision._thumb_pass_locked(self.path, self.sha)

    def test_ragged_unknown_and_mixed_text(self):
        value = payload([["周一", "第1节", "物理"], [""], ["看不清", ""]], "列表 | 临时")
        self.infer.side_effect = None
        self.infer.return_value = value
        result = self.schedule()
        self.assertTrue(result["ok"], result)
        self.assertIn("列表 | 临时", result["answer"])
        self.assertIn("| 看不清 |  |", result["answer"])
        self.assertNotIn("confidence_source", result)
        self.assertEqual(self.schedule()["answer"], result["answer"])
        self.infer.assert_called_once()

    def test_empty_and_wrong_types(self):
        for bad in [None, {}, {"blocks": []}, payload([]), payload([[]]),
                    payload([["", " "]]), payload([[None]]), payload(["row"])]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                vision._table_blocks_answer(bad)
        for bad in [None, [], [[]], " "]:
            self.assertFalse(vision.schedule_ocr_mapping_complete(bad))
            self.assertFalse(vision._verified_table_result({"answer": bad, "table_rows": [[]]}))

    def test_one_lesson_one_read(self):
        answer = {"ok": True, **ROUTE, "answer": "周一 | 第1节 | 物理"}
        with patch.object(vision, "_gemini", return_value=answer) as read:
            result = vision._gemini_schedule_consensus(self.path, self.sha, "转写", manifest_row=None)
        read.assert_called_once()
        self.assertEqual(answer, result)
        self.assertNotIn("confidence_source", result)

    def test_old_rejection_before_budget_and_no_new_reads(self):
        file = self.receipt(payload([["第一行", "第二列"], ["看不清"]]))
        before = file.read_bytes()
        self.reserve.return_value = {"ok": False, "error": "exhausted"}
        result = self.thumb()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["evidence"], [str(file)])
        self.assertEqual(result["screening_reason"], "source-table-transcription")
        self.assertEqual(result["source_sha256"], self.sha)
        self.assertEqual(result["answer"], self.schedule()["answer"])
        self.assertEqual(before, file.read_bytes())
        self.reserve.assert_not_called()
        self.infer.assert_not_called()

    def test_plain_uses_latest_valid_read(self):
        self.receipt(payload([], "甲"), "1", validation="accepted", answer="甲")
        self.receipt(payload([], "乙 | 通知"), "2", validation_error="table-ocr-table-in-prose")
        self.receipt(payload([], "丙"), "3", validation_error="provider-error")
        self.assertEqual(self.schedule()["answer"], "乙 | 通知")
        self.infer.assert_not_called()

    def test_source_binding_and_provider(self):
        data = payload([["甲"]])
        for extra in [{"source_sha256": "0" * 64}, {"provider": "unknown"},
                      {"model": "pro"}, {"validation_error": "timeout"},
                      {"validation": "accepted", "answer": "changed"}]:
            file = self.receipt(data, **extra)
            self.assertIsNone(vision.accepted_table_read(self.sha, receipt=file))
        self.receipt(data)
        self.path.write_bytes(b"different-file")
        self.assertEqual(self.schedule()["reason"], "image-source-mismatch")
        self.infer.assert_not_called()

    def test_completed_low_confidence_table_and_cache(self):
        value = {"ok": True, **ROUTE, "answer": "课表 | 物理", "evidence": ["课表"],
                 "content_type": "table", "screening_decision": "summary_complete",
                 "confidence": 0.12}
        summary = self.patch(vision, "_ollama_structured_summary", return_value=value)
        self.assertEqual(self.thumb()["confidence"], 0.12)
        self.assertTrue(self.thumb()["cache_hit"])
        summary.assert_called_once()
        self.reserve.assert_called_once()
        self.infer.assert_not_called()

    def test_required_detail_retains_actual_receipt(self):
        summary = {"ok": True, **ROUTE, "answer": "课表", "evidence": ["课表"],
                   "content_type": "table", "screening_decision": "needs_detail"}
        self.patch(vision, "_ollama_structured_summary", return_value=summary)
        self.infer.side_effect = None
        self.infer.return_value = payload([["物理"]])
        result = self.thumb()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["evidence"], [result["read_receipt"]])
        self.assertEqual(result["source_sha256"], self.sha)
        self.assertFalse(result.get("confidence"))
        self.infer.assert_called_once()

    def test_short_cache_and_failed_provider(self):
        image_store.set_schedule_ocr(self.sha, "物理", **ROUTE, path=str(self.path))
        self.assertEqual(self.schedule()["answer"], "物理")
        self.infer.assert_not_called()
        self.infer.side_effect = vision.InferenceUnavailable("offline-provider-error")
        result = vision.ensure_schedule_ocr(self.path, self.sha, user_asked=True, force=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "offline-provider-error")
        self.assertEqual(self.schedule()["answer"], "物理")
        self.infer.assert_called_once()


if __name__ == "__main__":
    unittest.main()
