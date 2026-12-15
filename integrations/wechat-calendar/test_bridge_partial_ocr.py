"""Exercise the calendar entrance without contacting models or calendar services."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import vision_calendar_bridge as bridge
import context_calendar_pipeline as pipeline
import image_retry
import realtime_calendar
import vision_pipeline as vision


class BridgeOCR(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "source.jpg"
        self.path.write_bytes(b"offline-test")
        self.sha = bridge.file_sha256(self.path)
        self.row = {"file_sha": self.sha, "talker": "synthetic", "captured_tier": "middle"}
        self.payload = {"file_sha": self.sha, "talker": "synthetic", "message_key": "synthetic-key"}
        self.mock(vision, "WORKSPACE", self.root)
        self.mock(vision, "resolve_vision_policy", return_value=vision.VisionPolicy())
        self.mock(vision, "is_interactive_vision_ready", return_value=True)
        self.mock(vision, "verified_coarse_source", return_value=False)
        self.mock(image_retry, "is_requested", return_value=False)
        self.mock(pipeline, "wait_for_maintenance_gate")
        self.mock(pipeline, "idle_retry_should_yield", return_value=False)
        self.mock(bridge, "row_from_payload", return_value=self.row)
        self.mock(bridge, "resolve_row_path", return_value=self.path)
        self.mock(bridge, "load_state", return_value={})
        self.mock(bridge, "migrate_legacy_schedule_ocr", return_value=None)
        self.cached = self.mock(bridge, "get_schedule_ocr", return_value=None)
        self.triage = self.mock(bridge, "_calendar_image_triage",
                                return_value={"content_type": "table", "relevance": "uncertain"})
        self.ocr = self.mock(vision, "ensure_schedule_ocr", side_effect=AssertionError("unexpected OCR"))
        self.entry = self.mock(realtime_calendar, "process_entry", return_value={"ok": True})

    def mock(self, *args, **kwargs):
        item = patch.object(*args, **kwargs)
        self.addCleanup(item.stop)
        return item.start()

    def process(self, **kwargs):
        return bridge.process_vision_message({**self.payload, **kwargs}, use_llm=False)

    def make_receipt(self):
        directory = self.root / "state/table-read-evidence" / self.sha
        directory.mkdir(parents=True)
        (directory / "1.json").write_text(json.dumps({
            "source_sha256": self.sha, "provider": "antigravity-subscription",
            "model": "gemini-4-hydrogen-medium", "validation": "rejected",
            "validation_error": "table-row-mapping-incomplete",
            "response": {"blocks": [{"text": "", "header_depth": 0,
                                     "rows": [["周一", "物理"], ["看不清"]]}]},
        }))

    def test_cache_only_original_receipt(self):
        self.make_receipt()
        text = vision.accepted_table_read(self.sha)["answer"]
        recovery = {"file_sha": self.sha, "ocr_sha256": hashlib.sha256(text.encode()).hexdigest()}
        result = self.process(cache_only=True, verified_ocr_recovery=recovery)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.entry.call_args.args[0]["media_context"]["summary"], text)
        self.triage.assert_not_called()
        self.ocr.assert_not_called()

    def test_wrong_image_cannot_use_receipt(self):
        self.make_receipt()
        self.path.write_bytes(b"other-image")
        result = self.process(cache_only=True)
        self.assertFalse(result["ok"])
        self.entry.assert_not_called()

    def test_short_cached_ocr(self):
        self.cached.return_value = "领卡"
        result = self.process(cache_only=True)
        self.assertEqual(result["vision_chars"], 2)
        self.entry.assert_called_once()
        self.triage.assert_not_called()

    def test_short_supplied_ocr(self):
        self.assertTrue(self.process(ocr_text="周一 | 第1节 | 物理")["ok"])
        self.entry.assert_called_once()

    def test_legacy_table_summary(self):
        self.row.update(status="done", vision_state="done", summary_content_type="table",
                        summary_evidence=["课表"], summary_confidence=0.1,
                        summary_provider="gemini", summary_model="gemini-3-flash",
                        summary="课表 | 数学")
        self.assertTrue(self.process(cache_only=True)["ok"])
        self.entry.assert_called_once()

    def test_empty_ocr_and_provider_failure(self):
        self.ocr.side_effect = None
        for value, expected in [
            ({"ok": True, "answer": "  "}, "ocr-empty"),
            ({"ok": True, "answer": [None]}, "ocr-empty"),
            ({"ok": False, "answer": "partial", "reason": "provider-down"}, "provider-down"),
            (None, "invalid-ocr-result"),
        ]:
            with self.subTest(value=value):
                self.ocr.return_value = value
                result = self.process()
                self.assertFalse(result["ok"])
                self.assertEqual(result["reason"], expected)
        self.entry.assert_not_called()

    def test_empty_cache_only_preserves_failure(self):
        result = self.process(cache_only=True)
        self.assertEqual(result["reason"], "ocr-cache-empty")
        self.assertFalse(result["ok"])
        self.entry.assert_not_called()


if __name__ == "__main__":
    unittest.main()
