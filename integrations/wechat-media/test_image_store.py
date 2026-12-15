import json
import multiprocessing
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import image_store
import vision_pipeline


def _cache_worker(worker, count):
    for number in range(count):
        sha = f"image-{worker}-{number}"
        image_store.set_thumb_summary(sha, "recognized", provider="gemini", path="fixture",
            confidence=0.9, confidence_source="program-two-pass-cell-consensus",
            table_rows=["Monday | 1 | Physics"])
        image_store.set_detail_answer("shared", f"question-{worker}-{number}", "answer",
                                     provider="gemini", path="fixture")


def _inference_worker(start):
    start.wait(timeout=5)
    result = vision_pipeline.thumb_pass(Path("fixture.png"), "shared-image", tags={"fixture": True})
    if not result.get("ok"):
        raise RuntimeError("fixture recognition failed")


class ImageStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "cache.json"
        self.path_patch = patch.object(image_store, "CACHE_PATH", self.path)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)

    def test_concurrent_writes_preserve_all_images_and_shared_details(self):
        workers = [multiprocessing.get_context("fork").Process(target=_cache_worker,
                   args=(worker, 12)) for worker in range(6)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=20)
            if worker.is_alive():
                worker.terminate()
                worker.join()
                self.fail("cache worker deadlocked")
            self.assertEqual(worker.exitcode, 0)
        data = image_store.load_cache()
        self.assertEqual(len(data["images"]), 73)
        self.assertEqual(len(data["images"]["shared"]["details"]), 72)
        for sha, bucket in data["images"].items():
            if sha == "shared":
                continue
            thumb = bucket["thumb"]
            self.assertEqual(thumb["provider"], "gemini")
            self.assertEqual(thumb["confidence_source"], "program-two-pass-cell-consensus")
            self.assertIsNone(thumb["model_confidence"])
            self.assertEqual(thumb["table_rows"], ["Monday | 1 | Physics"])

    def test_corrupt_cache_is_preserved_and_not_treated_as_a_miss(self):
        for original in ("broken", "[]", '{"images":[]}', '{"images":{"sha":[]}}'):
            self.path.write_text(original)
            with self.assertRaises(RuntimeError):
                image_store.get_thumb_record("sha")
            with self.assertRaises(RuntimeError):
                image_store.set_context_work("sha", work_related=True, reason="fixture",
                                             confidence=0.9, provider="local")
            self.assertEqual(self.path.read_text(), original)

    def test_failed_replace_preserves_previous_cache(self):
        image_store.set_thumb_summary("sha", "original", provider="local", path="fixture")
        original = self.path.read_bytes()
        with patch.object(image_store.os, "replace", side_effect=OSError("fixture")):
            with self.assertRaises(RuntimeError):
                image_store.set_thumb_summary("sha", "new", provider="gemini", path="fixture")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()),
                         ["cache.json", "cache.lock"])

    def test_shared_schedule_and_details_survive_later_updates(self):
        image_store.set_detail_answer("sha", image_store.SCHEDULE_OCR_QUESTION, "exact cells",
                                     provider="gemini", model="gemini-3.8-flash", path="fixture")
        image_store.set_thumb_summary("sha", "summary", provider="local", path="fixture")
        image_store.set_context_work("sha", work_related=True, reason="fixture",
                                    confidence=0.9, provider="local")
        self.assertEqual(image_store.get_schedule_ocr("sha"), "exact cells")
        self.assertEqual(image_store.get_detail_answer("sha", image_store.SCHEDULE_OCR_QUESTION),
                         "exact cells")
        self.assertTrue(image_store.get_context_work("sha")["work_related"])
        self.assertEqual(image_store.get_thumb_summary("sha"), "summary")

    def test_concurrent_thumb_requests_run_inference_once(self):
        ctx = multiprocessing.get_context("fork")
        calls = ctx.Value("i", 0)
        start = ctx.Event()

        def recognize(*args, **kwargs):
            with calls.get_lock():
                calls.value += 1
            time.sleep(0.1)
            return {"ok": True, "answer": "photo of a ball", "confidence": 0.95,
                    "provider": "antigravity-subscription", "model": "gemini-3.8-flash-medium", "evidence": ["visible ball"], "content_type": "photo",
                    "screening_decision": "summary_complete", "screening_reason": "visible subject fully screened"}

        with patch("image_retry.STATE", Path(self.directory.name) / "retry-state"), \
             patch.object(vision_pipeline, "manifest_row_for_sha", return_value={}), \
             patch.object(vision_pipeline, "resolve_detail_image_path", side_effect=lambda path, *args: path), \
             patch.object(vision_pipeline, "is_local_vision_ready", return_value=True), \
             patch.object(vision_pipeline, "_ollama_structured_summary", side_effect=recognize):
            workers = [ctx.Process(target=_inference_worker, args=(start,)) for _ in range(6)]
            for worker in workers:
                worker.start()
            start.set()
            for worker in workers:
                worker.join(timeout=10)
                if worker.is_alive():
                    worker.terminate()
                    worker.join()
                    self.fail("inference worker deadlocked")
                self.assertEqual(worker.exitcode, 0)
        self.assertEqual(calls.value, 1)

    def test_nested_same_image_inference_is_reentrant(self):
        @image_store.serialized_image_inference
        def inner(path, file_sha):
            return "nested-result"

        @image_store.serialized_image_inference
        def outer(path, file_sha):
            return inner(path, file_sha)

        self.assertEqual(outer(Path("fixture.png"), "sha"), "nested-result")


if __name__ == "__main__":
    unittest.main()
