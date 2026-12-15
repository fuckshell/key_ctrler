"""Offline fixtures for testing layout handling through the real OCR receipt path."""
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import image_store
import vision_pipeline as v


def block(rows=(), *, depth=0, text=""):
    return {"text": text, "header_depth": depth, "rows": list(rows)}


class LayoutReadCase(TestCase):
    def read_once(self, *blocks):
        payload = {"blocks": list(blocks)}

        def provide(prompt, *, image, validate_subscription, **kwargs):
            self.assertEqual(image, source)
            validate_subscription(payload)
            return payload

        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            source = root / "fixture.jpg"
            source.write_bytes(b"synthetic layout source")
            sha = v.file_sha256(source)
            row = {"message_key": "layout-fixture"}
            stack.enter_context(patch("socket.socket.connect", side_effect=AssertionError("offline")))
            stack.enter_context(patch("subprocess.Popen", side_effect=AssertionError("offline")))
            stack.enter_context(patch.object(v, "WORKSPACE", root))
            for name, value in (
                ("resolve_detail_image_path", source),
                ("is_interactive_vision_ready", True),
                ("is_local_vision_ready", True),
                ("get_detail_record", {}),
            ):
                stack.enter_context(patch.object(v, name, return_value=value))
            stack.enter_context(patch.object(image_store, "get_schedule_record", return_value={}))
            stack.enter_context(patch.object(v, "set_detail_answer"))
            stack.enter_context(patch.object(v, "detail_pass", wraps=v.detail_pass.__wrapped__))
            provider = stack.enter_context(patch.object(v, "subscription_infer", side_effect=provide))
            result = v.detail_pass(source, sha, image_store.SCHEDULE_OCR_QUESTION, manifest_row=row)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["source_sha256"], sha)
            receipt = Path(result["read_receipt"])
            self.assertEqual(json.loads(receipt.read_text())["response"], payload)
            cached = v.ensure_schedule_ocr.__wrapped__(
                source, sha, manifest_row=row, tags={"content_pool": "fixture"}, user_asked=True,
            )
            self.assertTrue(cached["ok"], cached)
            self.assertEqual(cached["answer"], result["answer"])
            self.assertEqual(cached["read_receipt"], str(receipt))
            provider.assert_called_once()
            return result["answer"]
