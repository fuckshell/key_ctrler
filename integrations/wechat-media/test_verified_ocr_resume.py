"""Prove cache-only recovery on isolated fixtures without touching live jobs."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

SKILLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SKILLS / name) for name in ('wechat-media', 'wechat-calendar', 'wechat-antigravity')]

import cache_retry_proof as proof
import image_store
import image_retry
import vision_calendar_bridge as bridge
with patch('gemini_budget.load_gemini_env'):
    import vision_pipeline as vision


class VerifiedOcrResume(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(image_store, 'CACHE_PATH', root / 'cache.json'))
        self.enterContext(patch.object(image_retry, 'STATE', root / 'state'))
        self.enterContext(patch.object(vision, 'WORKSPACE', root))
        for name in ('requests.sessions.Session.request', 'urllib.request.OpenerDirector.open',
                     'subprocess.Popen', 'socket.socket.connect'):
            self.enterContext(patch(name, side_effect=AssertionError('offline test')))

        path = root / 'middle.png'
        Image.new('RGB', (200, 300), 'white').save(path)
        sha = self.sha = image_store.file_sha256(path)
        row = dict(kind='image', captured_tier='middle', source='pc-hook', middle_sha256=sha,
                   file_sha=sha, message_key='fixture', talker='fixture', file=str(path), middle_pending=False)
        self.enterContext(patch.object(bridge, 'load_manifest', return_value=[row]))
        self.source = dict(provider='gemini', model='gemini-3.8-flash', path=str(path))
        image_store.set_thumb_summary(sha, '图片摘要', **self.source, evidence=['图片'], content_type='table',
                                      screening_decision='summary_complete', confidence_source='model', table_rows=[])
        image_store.set_schedule_ocr(sha, '领卡', **self.source)
        error = 'generation-invalid-json'
        failure = dict(ok=False, retryable=True, reason=error, provider_error=error,
                       sha=sha[:12], message_key='fixture')
        self.job = dict(
            id='fixture', attempts=2, status='retry', last_error=error,
            event=dict(media_message_key='fixture', talker='fixture', media_file_sha256=sha,
                       media_canonical_file=str(path)),
            result=dict(ok=True, pending=True, calendar=False,
                        vision_calendar=dict(ok=False, exit_code=1, reason=error, result=failure)),
        )

    def test_short_ocr_without_table_structure_resumes_without_generation(self):
        result = proof.verify(self.job)
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['verified_ocr_sha256'], hashlib.sha256('领卡'.encode()).hexdigest())

    def test_unknown_calendar_side_effects_stay_blocked(self):
        self.job['result']['calendar'] = {'pending': True}
        self.assertFalse(proof.verify(self.job)['ok'])

    def test_caption_cannot_replace_empty_ocr(self):
        image_store.set_schedule_ocr(self.sha, '', **self.source)
        self.assertTrue(image_store.get_thumb_record(self.sha)['summary'])
        self.assertFalse(proof.verify(self.job)['ok'])

    def test_missing_or_different_schedule_text_stays_blocked(self):
        for text in ('', 'different full OCR'):
            with self.subTest(text=text), patch.object(image_store, 'get_schedule_ocr', return_value=text):
                self.assertFalse(proof.verify(self.job)['ok'])

    def test_completed_recovery_cannot_be_renewed(self):
        self.job['repair_execution_history'] = [{'fix_id': proof.FIX}]
        self.assertFalse(proof.verify(self.job)['ok'])

    def test_changed_source_identity_stays_blocked(self):
        self.job['event']['media_file_sha256'] = '0' * 64
        self.assertFalse(proof.verify(self.job)['ok'])


if __name__ == '__main__':
    unittest.main()
