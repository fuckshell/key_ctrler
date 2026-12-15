"""Offline media, retry and calendar integration for partial source reads."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cached_photo_completion
import distill_media as distill
import image_retry as retry
import image_store as store
import media_lib as media
import vision_pipeline as vision

ROUTE = {"provider": "gemini", "model": "gemini-3.8-flash"}
READ = {**ROUTE, "ok": True, "content_type": "table",
        "screening_decision": "summary_complete", "answer": "领卡 | 部分无法确定"}


class PartialDistill(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.path = root / "sample.png"
        self.path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (100).to_bytes(4, "big") * 2)
        self.sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.row = dict(id="fixture", message_key="fixture", talker="fixture", source="pc-hook",
                        kind="image", file_sha=self.sha, file=str(self.path), status="pending",
                        captured_tier="middle", middle_sha256=self.sha, middle_pending=False,
                        vision_state="retry", vision_attempts=0)
        self.policy = vision.VisionPolicy()
        self.mock(retry, "STATE", root / "state")
        self.mock(store, "CACHE_PATH", root / "vision.json")
        self.mock(vision, "WORKSPACE", root)
        self.mock(vision, "resolve_vision_policy", return_value=self.policy)
        self.mock(vision, "vision_policy_from_row", return_value=self.policy)
        self.mock(vision, "image_likely_work_related", return_value=(True, "source"))
        self.mock(vision, "subscription_infer", side_effect=AssertionError("no provider calls"))
        self.mock(vision, "_gemini_api", side_effect=AssertionError("no provider calls"))
        self.mock(cached_photo_completion, "reconcile")
        self.mock(distill, "load_manifest", return_value=[self.row])
        self.mock(distill, "background_work_should_yield", return_value=False)
        self.mock(distill.subprocess, "Popen", side_effect=AssertionError("no external tasks"))
        self.mock(distill, "_append_memory_note")
        self.mock(distill, "append_manifest")
        self.mock(distill, "append_manifest_many")
        self.mock(distill, "rebuild_media_index")
        self.launch = self.mock(distill, "_request_media_repair")
        self.schedule = self.mock(distill, "_schedule_ocr_and_calendar_async")
        self.bridge = self.mock(distill, "_trigger_calendar_bridge")
        self.summarize = self.mock(distill, "_summarize_with_timeout",
                                   side_effect=AssertionError("no new summary expected"))

    def mock(self, *args, **kwargs):
        p = patch.object(*args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def process(self):
        distill.process_pending(item_id=self.row["id"])

    def calendar(self):
        distill._maybe_schedule_ocr_and_calendar(self.row, self.path, self.sha, self.policy, {})

    def receipt(self):
        file = self.root / "state" / "table-read-evidence" / self.sha / "old.json"
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps({**ROUTE, "source_sha256": self.sha, "validation": "rejected",
                                    "validation_error": "table-row-mapping-incomplete",
                                    "response": {"blocks": [{"text": "", "header_depth": 0,
                                                             "rows": [["领卡"], ["无法确定", ""]]}]}}))
        return file

    def test_short_calendar_uses_current_read(self):
        store.set_schedule_ocr(self.sha, "旧缓存", path=str(self.path), **ROUTE)
        with patch.object(vision, "ensure_schedule_ocr", return_value={**READ, "answer": " 领卡 "}):
            self.calendar()
        self.bridge.assert_called_once_with(self.row, "领卡")

    def test_failed_calendar_cannot_fall_back_to_stale_cache(self):
        store.set_schedule_ocr(self.sha, "旧缓存", path=str(self.path), **ROUTE)
        for change in [{"answer": " "}, {"answer": []}, {"ok": False}, {"error": "offline"},
                       {"source_sha256": "a" * 64}]:
            with patch.object(vision, "ensure_schedule_ocr", return_value={**READ, **change}):
                self.calendar()
        self.bridge.assert_not_called()

    def test_legacy_short_partial_migration(self):
        with patch.object(store, "get_detail_record", return_value=READ):
            self.assertEqual(store.migrate_legacy_schedule_ocr(self.sha), READ["answer"])
        self.assertEqual(store.get_schedule_ocr(self.sha), READ["answer"])
        for change in [{"answer": " "}, {"ok": False}, {"source_sha256": "b" * 64}, {"provider": "cache"}]:
            with patch.object(store, "get_detail_record", return_value={**READ, **change}):
                self.assertIsNone(store.migrate_legacy_schedule_ocr(self.sha))

    def test_low_confidence_retry_does_not_reset_budget(self):
        retry.reserve_summary(self.sha, now=10)
        retry.finish_summary(self.sha, {**READ, "confidence": .01})
        self.assertEqual(retry.summary_wait(self.sha, now=11), {})
        with retry._budget(self.sha) as (_, data):
            self.assertEqual(data["attempts"], [10])
            self.assertIsNone(data["last_error"])
        for change in [{"ok": False}, {"answer": ""}, {"source_sha256": "b" * 64},
                       {"screening_decision": "needs_detail"}, {"provider": "cache"}]:
            retry.finish_summary(self.sha, {**READ, "confidence": .99, **change})
            with retry._budget(self.sha) as (_, data):
                self.assertTrue(data["last_error"])

    def test_exhausted_read_recovers_before_retry(self):
        receipt = self.receipt()
        original = receipt.read_bytes()
        self.row.update(vision_attempts=2, vision_state="repair_required",
                        summary_failure_detail="table-row-mapping-incomplete")
        with patch.object(retry, "summary_wait", side_effect=AssertionError("retry")):
            self.process()
        self.assertEqual(self.row["status"], "done")
        self.assertIn("领卡", self.row["summary"])
        self.assertIn("无法确定", self.row["summary"])
        self.assertEqual(self.row["vision_attempts"], 2)
        self.assertIsNone(self.row["summary_failure_detail"])
        self.assertIsNone(self.row["summary_confidence"])
        self.assertEqual(receipt.read_bytes(), original)
        self.launch.assert_not_called()
        self.summarize.assert_not_called()

    def test_unscored_cache_without_receipt_or_special_label(self):
        self.row.update(vision_attempts=2)
        store.set_thumb_summary(self.sha, READ["answer"], path=str(self.path), **ROUTE,
                                screening_decision="summary_complete", content_type="table")
        self.process()
        self.assertEqual(self.row["summary"], READ["answer"])
        self.assertEqual(self.row["status"], "done")
        self.assertEqual(self.row["vision_attempts"], 2)
        self.launch.assert_not_called()

    def test_wrong_source_stays_visible(self):
        self.receipt()
        self.path.write_bytes(b"changed")
        self.row.update(vision_attempts=2)
        self.process()
        self.assertEqual(self.row["status"], "pending")
        self.launch.assert_called_once()

    def test_saved_transcription_stranded_scan(self):
        self.receipt()
        self.row.update(vision_attempts=2, media_repair_launch_attempts=distill.MAX_MEDIA_REPAIR_REQUESTS)
        self.mock(media, "MEDIA_DIR", self.root)
        self.mock(media, "MANIFEST_LOCK_DIR", self.root / "manifest.lock")
        save = self.mock(media, "_save_manifest_unlocked")
        self.assertEqual(distill.request_stranded_media_repairs([self.row]), 1)
        save.assert_called_once()
        self.assertEqual(self.row["status"], "done")
        self.assertEqual(self.row["vision_attempts"], 2)
        self.launch.assert_not_called()

    def test_old_snapshot_cannot_resurrect_success(self):
        previous = dict(self.row, status="done", vision_state="done", summary=READ["answer"],
                        summary_source_sha256=self.sha, summary_provider=READ["provider"],
                        summary_model=READ["model"], screening_decision="summary_complete",
                        summary_confidence=.08, summary_content_type="table")
        stale = dict(self.row, summary_failure_detail="table-row-mapping-incomplete")
        merged = media._merge_manifest_entry_monotonic(previous, stale)
        self.assertEqual(merged["status"], "done")
        self.assertFalse(merged.get("summary_failure_detail"))
        for change in [{"summary_source_sha256": "b" * 64}, {"summary_content_type": "photo"},
                       {"summary_provider": "cache"}, {"screening_decision": "needs_detail"}]:
            self.assertFalse(media._has_usable_summary({**previous, **change}))

    def test_new_partial_read_reaches_calendar(self):
        self.summarize.side_effect = distill.summarize_file
        self.mock(store, "canonicalize_file", return_value={"file_sha": self.sha,
                                                          "canonical_file": str(self.path)})
        self.mock(vision, "thumb_pass", return_value=READ)
        self.mock(distill, "_maybe_decode_dat", return_value=None)
        self.mock(vision, "sync_tags_summary", return_value={})
        self.mock(vision, "build_image_tags", return_value={})
        with patch("policy_lib.display_name_for_talker", return_value="fixture"):
            self.process()
        self.assertEqual(self.row["status"], "done")
        self.assertIsNone(self.row["summary_confidence"])
        self.assertEqual(self.row["summary"], READ["answer"])
        self.schedule.assert_called_once()
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
