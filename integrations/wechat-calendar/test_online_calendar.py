"""Exercise the live and backfill calendar routes without contacting any service."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import context_calendar_pipeline as pipeline


class OnlineCalendarTests(unittest.TestCase):
    def setUp(self):
        self.entry = {"talker": "example@chatroom", "time": "2026-01-10 15:00:00",
                      "content": "请各位去办公室领取资料", "context": [{"content": "资料已到"}]}
        self.bundle = {"message": self.entry}
        self.key = hashlib.sha256(json.dumps({"policy": pipeline.POLICY_VERSION, "evidence": self.bundle},
                                            sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.receipt = {"ok": True, "uid": "item", "task_guid": "task", "title": "领取资料",
                        "due_date": "", "remote_verified": True}
        self.decision = {"status": "noop", "reason": "task verified", "receipts": [],
                         "coverage": {"required": False}, "todo_result": self.receipt}

    def test_unscored_messages_reach_online_once_even_with_old_skip_receipts(self):
        for incremental, key in ((False, self.key), (True, self.key), (True, "sibling")):
            with self.subTest(incremental=incremental, key=key), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(pipeline, "WORKSPACE", Path(tmp)), \
                    patch.object(pipeline, "load_state", return_value={}), \
                    patch.object(pipeline, "normalize_message_evidence", side_effect=lambda row: row), \
                    patch.object(pipeline, "evidence", return_value=self.bundle), \
                    patch.object(pipeline, "screen_relevance", side_effect=AssertionError("screen called")), \
                    patch.object(pipeline, "verify_todo_result") as verify, \
                    patch.object(pipeline, "execute_online", return_value=self.decision) as online:
                directory = Path(tmp) / "calendar"
                directory.mkdir()
                old = {"ok": True, "status": "noop", "reason": "local-irrelevant",
                       "cached_at": pipeline.clock.time(), "calendar_revision": pipeline.calendar_revision({}),
                       "semantic_evidence_key": pipeline.semantic_evidence_key(self.bundle)}
                if key == self.key and incremental:
                    old.pop("semantic_evidence_key")  # exact-only journal format
                pipeline.commit_context_result(directory, key, old)
                first = pipeline.process_context(self.entry, incremental=incremental)
                self.assertEqual(first.get("todo_result"), self.receipt)
                self.assertEqual(online.call_args.args[0]["message"], self.entry)
                verify.assert_called_once_with(self.receipt)
                second = pipeline.process_context(self.entry, incremental=incremental)
                self.assertTrue(second["duplicate"])
                verify.assert_called_with(self.receipt, allow_completed=True)
                verify.side_effect = ValueError("missing remote task")
                third = pipeline.process_context(self.entry, incremental=incremental)
                self.assertEqual(third["reason"], "todo-needs-reconciliation")
                online.assert_called_once()

    def test_echo_and_empty_messages_stay_offline(self):
        with patch.object(pipeline, "execute_online") as online:
            self.assertEqual(pipeline.process_context({})["reason"], "empty")
            self.assertEqual(pipeline.process_context(dict(self.entry, agent_generated=True))["reason"],
                             "agent-self-echo")
            online.assert_not_called()


if __name__ == "__main__":
    unittest.main()
