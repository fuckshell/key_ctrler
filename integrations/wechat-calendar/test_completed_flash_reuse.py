"""Offline calendar handoff using generated images and per-test OCR receipts."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import vision_calendar_bridge as bridge
with patch("gemini_budget.load_gemini_env"):
    import context_calendar_pipeline as pipeline
    import image_retry
    import image_store
    import inference
    import media_api_burst
    import realtime_calendar
    import vision_pipeline as vision


STATUS = "示例甲、示例乙\n作业未交"


class CompletedFlashReuseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "middle.png"
        Image.new("RGB", (240, 320), "white").save(self.path)
        self.sha = image_store.file_sha256(self.path)
        self.row = dict(kind="image", source="pc-hook", file=str(self.path),
                        file_sha=self.sha, talker="fixture", message_key="fixture",
                        captured_tier="middle", middle_sha256=self.sha, media_status="ready")
        for target in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("offline test")))
        self.enterContext(patch("policy_lib.display_name_for_talker", return_value="fixture"))
        self.mock(vision, "WORKSPACE", self.root)
        self.mock(image_store, "CACHE_PATH", self.root / "cache.json")
        self.mock(image_retry, "STATE", self.root / "state")
        self.mock(vision, "resolve_vision_policy", return_value=vision.VisionPolicy())
        self.mock(pipeline, "wait_for_maintenance_gate")
        self.mock(pipeline, "idle_retry_should_yield", return_value=False)
        self.mock(bridge, "load_state", return_value={})
        self.mock(bridge, "save_state", side_effect=AssertionError("unexpected write"))
        self.mock(bridge, "load_manifest", return_value=[])
        self.requested = self.mock(image_retry, "is_requested", return_value=False)
        self.triage = self.mock(bridge, "_calendar_image_triage",
                                return_value={"relevance": "uncertain", "content_type": "photo"})
        self.entry = self.mock(realtime_calendar, "process_entry", return_value={"ok": True})
        self.reader = self.mock(inference, "infer", side_effect=AssertionError("unexpected OCR"))
        self.api = self.mock(media_api_burst, "call", side_effect=AssertionError("unexpected API"))
        self.mock(vision, "_gemini_api", side_effect=AssertionError("unexpected API"))

    def mock(self, *args, **kwargs):
        return self.enterContext(patch.object(*args, **kwargs))

    def process(self, *, cache_only=False):
        return bridge.process_vision_message(dict(self.row), use_llm=False, cache_only=cache_only)

    def read(self, text, rows=None):
        self.reader.side_effect = None
        self.reader.return_value = {"blocks": [{"text": text, "header_depth": 0, "rows": rows or []}]}
        result = self.process()
        self.reader.assert_called_once()
        self.api.assert_not_called()
        return result

    def assert_received(self, result, text):
        self.assertTrue(result["ok"], result)
        self.entry.assert_called_once()
        entry = self.entry.call_args.args[0]
        self.assertEqual(entry["media_context"]["summary"], text)
        self.assertEqual(entry["media_context"]["file_sha"], self.sha)
        self.assertIn(text, entry["content"])

    def test_uncertain_photo_ocr_can_confirm_a_short_homework_status_list(self):
        result = self.read("示例甲、示例乙 示例丙\n纠错本未交")
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["calendar"])
        self.assertEqual(result["reason"], "irrelevant-image")
        self.assertEqual(result["triage"]["reason"], "homework-submission-status-only")
        receipt = Path(result["triage"]["read_receipt"])
        self.assertEqual(json.loads(receipt.read_text())["source_sha256"], self.sha)
        self.entry.assert_not_called()

    def test_homework_deadline_reaches_calendar(self):
        text = STATUS + "\n明早8点收齐"
        self.assert_received(self.read(text), text)

    def test_action_in_name_list_reaches_calendar(self):
        text = "示例甲、明天交\n作业未交"
        self.assert_received(self.read(text), text)

    def test_status_without_name_list_reaches_calendar(self):
        self.assert_received(self.read("作业未交"), "作业未交")

    def test_relevant_photo_does_not_apply_status_shortcut(self):
        self.triage.return_value["relevance"] = "relevant"
        self.assert_received(self.read(STATUS), STATUS)

    def test_explicit_request_does_not_apply_status_shortcut(self):
        self.requested.return_value = True
        self.assert_received(self.read(STATUS), STATUS)

    def test_missing_receipt_cannot_confirm_irrelevance(self):
        self.mock(vision, "_gemini", return_value={
            "ok": True, "answer": STATUS, "source_sha256": self.sha,
            "provider": inference.PROVIDER, "model": inference.MODEL,
        })
        self.assert_received(self.process(), STATUS)

    def test_source_mismatch_never_reaches_calendar(self):
        self.mock(vision, "_gemini", return_value={
            "ok": True, "answer": STATUS, "source_sha256": "b" * 64,
            "provider": inference.PROVIDER, "model": inference.MODEL,
        })
        result = self.process()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "image-source-mismatch")
        self.entry.assert_not_called()

    def test_plain_notice_keeps_short_action_and_is_reusable(self):
        self.assert_received(self.read("领卡"), "领卡")
        self.entry.reset_mock()
        self.assert_received(self.process(cache_only=True), "领卡")
        self.reader.assert_called_once()
        self.triage.assert_called_once()

    def test_prose_mentioning_schedule_does_not_become_a_table(self):
        text = "周一第3节调课，老师发的课表收到了吗？"
        self.assert_received(self.read(text), text)
        self.assertEqual(vision.accepted_plain_read(self.sha)["answer"], text)
        self.assertIsNone(vision.accepted_table_read(self.sha))

    def test_table_with_short_row_is_reused_as_table(self):
        result = self.read("明早八点收齐", [["时间", "课程"], ["周一"]])
        self.assertIsNone(vision.accepted_plain_read(self.sha))
        text = vision.accepted_table_read(self.sha)["answer"]
        self.assertIn("明早八点收齐", text)
        self.assertIn("| 周一 |", text)
        self.assert_received(result, text)
        self.entry.reset_mock()
        self.assert_received(self.process(cache_only=True), text)
        self.reader.assert_called_once()

    def legacy(self, **updates):
        row = dict(kind="image", talker="fixture", message_key="fixture",
                   file=str(self.path), file_sha=self.sha, thumbnail_sha256=self.sha,
                   status="done", vision_state="done", captured_tier="thumbnail",
                   summary_provider="antigravity-subscription",
                   summary_model="gemini-3.8-flash-medium", summary_confidence=.92,
                   summary_content_type="photo", summary_evidence=["海边合影"],
                   summary="照片中几个人站在海边合影，远处可以看到海面和天空。")
        row.update(updates)
        return row

    def test_completed_legacy_thumbnail_reuses_exact_source_without_ocr(self):
        recorded = self.legacy()
        bridge.load_manifest.return_value = [recorded]
        row = bridge.row_from_payload(dict(talker="fixture", message_key=recorded["message_key"],
                                           file_sha=self.sha, file=str(self.path)))
        text = bridge.get_schedule_vision_text(self.path, self.sha, row, allow_run=True)
        self.assertEqual(row["file_sha"], self.sha)
        self.assertEqual(text, "")
        self.assertEqual(row["_calendar_triage"]["relevance"], "irrelevant")
        self.triage.assert_not_called()
        self.reader.assert_not_called()

    def test_completed_legacy_document_reuses_text(self):
        row = self.legacy(summary_content_type="document",
                          summary="工作通知：11月9日下午14:00在报告厅参加教师会议，请准时到场。")
        self.assertEqual(bridge.get_schedule_vision_text(self.path, self.sha, row), row["summary"])

    def test_completed_irrelevant_document_does_not_enter_calendar_screening(self):
        row = self.legacy(
            summary_content_type="document", screening_relevance="irrelevant",
            screening_decision="summary_complete", screening_reason="学生答题卡，不含教师工作安排",
            summary_evidence=["选择题填涂区和手写作答痕迹"], summary="九年级数学期中答题卡试卷")
        self.assertEqual(bridge.get_schedule_vision_text(self.path, self.sha, row), "")
        self.assertEqual(row["_calendar_triage"]["relevance"], "irrelevant")

    def test_incomplete_or_unproven_photos_still_require_detail(self):
        for changes in ({"screening_decision": "needs_detail"}, {"summary_confidence": .65},
                        {"summary_confidence": "invalid"}, {"summary_evidence": []},
                        {"summary_model": "gemini-pro-flash"}, {"status": "pending"},
                        {"vision_state": "repair_required"}, {"summary_provider": "unknown"}):
            with self.subTest(changes=changes):
                self.assertFalse(bridge.completed_flash_result(self.legacy(**changes)))

    def test_current_explicit_completion_keeps_existing_confidence_semantics(self):
        self.assertTrue(bridge.completed_flash_result(self.legacy(
            screening_decision="summary_complete", summary_confidence=.65, status="pending")))

    def test_explicit_low_confidence_non_calendar_photo_reuses_summary(self):
        row = self.legacy(summary_confidence=.70, screening_decision="summary_complete",
                          screening_reason="普通物理习题批注照片，不包含日程、考试安排等任务细节",
                          summary_evidence=["物理公式和红笔批注"])
        self.assertEqual(bridge.get_schedule_vision_text(self.path, self.sha, row), "")
        self.assertEqual(row["_calendar_triage"]["relevance"], "irrelevant")

    def test_low_confidence_photo_without_explicit_completion_still_needs_detail(self):
        row = self.legacy(summary_confidence=.70, screening_decision="needs_detail",
                          screening_reason="无法判断是否为日程", summary_evidence=["模糊文字"])
        self.assertEqual(bridge.get_schedule_vision_text(self.path, self.sha, row), "")
        self.assertNotIn("_calendar_triage", row)

    def test_completed_table_keeps_its_source_before_native_middle_lookup(self):
        row = self.legacy(captured_tier="full", full_sha256=self.sha, thumbnail_sha256="",
                          summary_content_type="table", screening_decision="summary_complete",
                          summary="课表", summary_evidence=["临时课表"],
                          attachment_text="临时课表\n班级 | 1 | 2\n甲班 | 数学 | 语文\n乙班 | 英语")
        native = self.mock(bridge, "native_middle_file", side_effect=AssertionError("extra lookup"))
        found = bridge.verified_middle_row(row)
        self.assertEqual(found["file_sha"], self.sha)
        self.assertEqual(bridge.get_schedule_vision_text(self.path, self.sha, found), row["attachment_text"])
        native.assert_not_called()

    def test_short_completed_image_is_not_a_missing_cache(self):
        row = self.legacy(summary="领卡", summary_content_type="table",
                          summary_evidence=["领卡"], summary_confidence=.1)
        bridge.load_manifest.return_value = [row]
        self.row = row
        self.assert_received(self.process(cache_only=True), "领卡")
        self.reader.assert_not_called()

    def test_explicitly_failed_manifest_never_counts_as_completed(self):
        for flag in ({"ok": False}, {"error": "provider-down"}):
            for decision in ("", "summary_complete"):
                with self.subTest(flag=flag, decision=decision):
                    row = self.legacy(summary="领卡", summary_content_type="table",
                                      summary_evidence=["领卡"], screening_decision=decision, **flag)
                    self.assertFalse(bridge.completed_flash_result(row))
                    self.assertEqual(bridge.get_schedule_vision_text(self.path, self.sha, row), "")

    def test_explicit_failure_in_saved_receipt_never_reaches_calendar(self):
        self.assert_received(self.read("领卡"), "领卡")
        self.entry.reset_mock()
        receipt = Path(vision.accepted_plain_read(self.sha)["read_receipt"])
        record = json.loads(receipt.read_text())
        for flag in ({"ok": False}, {"error": "provider-down"}):
            with self.subTest(flag=flag):
                receipt.write_text(json.dumps({**record, **flag}))
                result = self.process(cache_only=True)
                self.assertFalse(result["ok"])
                self.entry.assert_not_called()
        self.reader.assert_called_once()

    def test_provider_errors_and_empty_text_are_not_cached(self):
        gem = self.mock(vision, "_gemini")
        cache = self.mock(vision, "set_detail_answer")
        for flag, reason in (({"ok": False, "reason": "provider-down"}, "provider-down"),
                             ({"ok": True, "error": "provider-down"}, "provider-down"),
                             ({"ok": True, "answer": " "}, "ocr-empty")):
            with self.subTest(flag=flag):
                gem.return_value = {"answer": "领卡", "provider": inference.PROVIDER,
                                    "model": inference.MODEL, "source_sha256": self.sha, **flag}
                result = self.process()
                self.assertFalse(result["ok"])
                self.assertEqual(result["reason"], reason)
        cache.assert_not_called()
        self.entry.assert_not_called()

    def test_bridge_never_promotes_error_marked_text(self):
        self.mock(vision, "ensure_schedule_ocr", return_value={
            "ok": True, "answer": "领卡", "error": "provider-down"})
        result = self.process()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "provider-down")
        self.entry.assert_not_called()

    def test_failed_ocr_preserves_nested_error_instead_of_media_wait(self):
        self.mock(bridge, "row_from_payload", return_value={**self.row, "middle_pending": True})
        self.mock(vision, "ensure_schedule_ocr", return_value={
            "ok": False, "error": "provider-failed", "gemini_error": "provider-timeout",
            "retryable": True})
        result = self.process()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "provider-timeout")
        self.assertTrue(result["retryable"])
        self.entry.assert_not_called()


if __name__ == "__main__":
    unittest.main()
