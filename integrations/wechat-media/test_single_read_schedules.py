"""Offline checks for single-read schedules, forms and provider fallback."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

from PIL import Image

with patch('gemini_budget.load_gemini_env'):
    import vision_pipeline as vision
    import flash_backlog_api as flash
    import media_api_burst as media
import image_retry
import image_store
import inference


def block(rows=(), title='', depth=0):
    return dict(text=title, header_depth=depth, rows=list(rows))


def response(*blocks):
    return {'blocks': list(blocks)}


class Offline(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {'GEMINI_API_KEY': 'fixture-key',
                                                  'WECHAT_MEDIA_API_BURST': '1'}))
        for name in ('socket.socket.connect', 'subprocess.Popen', 'requests.sessions.Session.request'):
            self.enterContext(patch(name, side_effect=AssertionError('offline test')))
        self.enterContext(patch('policy_lib.display_name_for_talker', return_value='fixture'))
        self.enterContext(patch.object(media, 'STATE', self.root / 'burst'))
        self.enterContext(patch.object(media, 'active_until', return_value=0))
        self.enterContext(patch.object(image_store, 'CACHE_PATH', self.root / 'cache.json'))
        self.enterContext(patch.object(image_retry, 'STATE', self.root / 'state'))
        self.enterContext(patch.object(vision, 'WORKSPACE', self.root))


class Schedule(Offline):
    def setUp(self):
        super().setUp()
        self.path = self.root / 'middle.png'
        Image.new('RGB', (240, 320), 'white').save(self.path)
        self.sha = image_store.file_sha256(self.path)
        self.row = dict(kind='image', source='pc-hook', file_sha=self.sha, file=str(self.path),
                        middle_sha256=self.sha, captured_tier='middle', middle_pending=False,
                        message_key='fixture', talker='fixture')
        self.enterContext(patch.object(vision, 'manifest_row_for_sha', return_value=self.row))
        self.subscription = self.enterContext(patch.object(inference, 'infer'))
        self.api = self.enterContext(patch.object(media, 'call'))
        self.enterContext(patch.object(vision, '_gemini_api', side_effect=AssertionError('unexpected API')))
        self.enterContext(patch.object(vision, '_gemini_structured_summary',
                                       side_effect=AssertionError('unexpected API summary')))
        self.directory = self.root / 'state/table-read-evidence' / self.sha

    def schedule(self, **options):
        return vision.ensure_schedule_ocr(self.path, self.sha, user_asked=True, **options)

    def summary(self):
        return vision._thumb_pass_locked(self.path, self.sha)

    def single(self, *blocks):
        original = response(*blocks)
        self.subscription.return_value = original
        first = self.schedule()
        self.assertTrue(first['ok'], first)
        self.assertEqual(first['source_sha256'], self.sha)
        self.assertEqual(first['provider'], inference.PROVIDER)
        self.assertEqual(first['model'], inference.MODEL)
        self.assertNotIn('confidence_source', first)
        receipt, = self.directory.glob('*.json')
        self.assertEqual(Path(first['read_receipt']), receipt)
        saved = json.loads(receipt.read_text())
        self.assertEqual(saved['response'], original)
        self.assertEqual(saved['answer'], first['answer'])
        self.assertEqual(self.schedule()['answer'], first['answer'])
        self.subscription.assert_called_once()
        self.assertEqual(self.subscription.call_args.kwargs['image'], self.path)
        self.assertEqual(self.subscription.call_args.kwargs['schema'], vision.TABLE_OCR_SCHEMA)
        self.api.assert_not_called()
        return first['answer']

    def test_weekly_matrix_without_title_keeps_partial_row(self):
        text = self.single(block([['', '周一', '周二'], ['第一节', '甲', ''], ['第二节', '乙']], depth=1))
        self.assertEqual(text.splitlines(), [
            '【转写表头层数：1】', '|  | 周一 | 周二 |', '| 第一节 | 甲 |  |', '| 第二节 | 乙 |'])

    def test_roster_preserves_distinct_classes_in_same_time_slot(self):
        text = self.single(block([['周四', '第五节', '甲班'], ['周四', '第五节', '乙班']]))
        self.assertEqual(text.splitlines()[1:], ['| 周四 | 第五节 | 甲班 |', '| 周四 | 第五节 | 乙班 |'])

    def test_dated_schedule_preserves_soft_wrap_and_session_ranges(self):
        text = self.single(block([['5月1日', '', '5月2日'], ['周一', '', '周二'],
                                  ['8:00-9:00', '甲组\n值班', '']], '模拟安排', 2))
        self.assertIn('【转写表头层数：2】\n| 5月1日 |  | 5月2日 |\n| 周一 |  | 周二 |', text)
        self.assertTrue(text.endswith('| 8:00-9:00 | 甲组 值班 |  |'))

    def test_blank_rows_columns_and_untitled_values(self):
        text = self.single(block([['班级', '', '人数', ''], ['', '', '', ''],
                                  ['甲班', 'A', '12', ''], ['甲班', '', '12', '']], depth=1))
        self.assertEqual(text.splitlines()[1:], ['| 班级 |  | 人数 |  |', '|  |  |  |  |',
                                                 '| 甲班 | A | 12 |  |', '| 甲班 |  | 12 |  |'])

    def test_repeated_and_unknown_rows_retain_position(self):
        text = self.single(block([['甲', ''], ['甲', ''], ['乙', '看不清'], ['丙']]))
        self.assertEqual(text.splitlines()[1:], ['| 甲 |  |', '| 甲 |  |', '| 乙 | 看不清 |', '| 丙 |'])

    def test_named_menus_keep_titles_corner_blanks_and_tail(self):
        text = self.single(block([['', '周一'], ['汤', '甲']], '中餐菜单', 1),
                           block([['', '周一'], ['汤', '乙']], '晚餐菜单', 1),
                           block(title='以现场为准。'))
        self.assertEqual(text.splitlines(), [
            '中餐菜单', '【转写表头层数：1】', '|  | 周一 |', '| 汤 | 甲 |',
            '晚餐菜单', '【转写表头层数：1】', '|  | 周一 |', '| 汤 | 乙 |', '以现场为准。'])

    def test_untitled_side_by_side_blocks_do_not_merge_or_pad(self):
        text = self.single(block([['左一', '甲'], ['左二', '乙']]), block([['右一']]))
        self.assertEqual(text.splitlines(), ['【转写表区：1】', '【转写表头层数：0】', '| 左一 | 甲 |',
                                             '| 左二 | 乙 |', '【转写表区：2】', '【转写表头层数：0】', '| 右一 |'])

    def test_merged_form_preserves_blank_and_header_punctuation(self):
        text = self.single(block([['字段（甲、乙）', '内容'], ['安排/日期', '5月1日'],
                                  ['记录/不足', ''], ['登记', '☑甲 □乙']], '示例表单', 1))
        self.assertIn('| 字段（甲、乙） | 内容 |', text)
        self.assertIn('| 安排/日期 | 5月1日 |\n| 记录/不足 |  |\n| 登记 | ☑甲 □乙 |', text)

    def test_headerless_split_form_labels_and_multiline_explanation(self):
        text = self.single(block([['记录', '日期', '5月1日'], ['', '反馈', '甲\n乙'], ['', '备注', '']]))
        self.assertEqual(text, '【转写表头层数：0】\n| 记录 | 日期 | 5月1日 |\n|  | 反馈 | 甲 乙 |\n|  | 备注 |  |')

    def test_mixed_notice_preserves_prose_before_and_after_form(self):
        text = self.single(block(title='领取说明\n地点 | 甲区'), block([['登记/日期', '待定']]),
                           block(title='领取后签收。'))
        self.assertEqual(text, '领取说明\n地点 | 甲区\n【转写表头层数：0】\n| 登记/日期 | 待定 |\n领取后签收。')

    def test_periods_in_prose_do_not_force_table_generation(self):
        notice = '周一第一节结束后领取，周二第二节前归还。'
        self.assertEqual(self.single(block(title=notice)), notice)
        self.assertEqual(self.schedule()['tier'], 'plain_text')
        self.subscription.assert_called_once()

    def test_structured_prompt_requests_transcription_without_answer_hints(self):
        self.single(block([['示例专有值', '☐']]))
        prompt = self.subscription.call_args.args[0]
        self.assertIn(image_store.SCHEDULE_OCR_QUESTION, prompt)
        self.assertIn('header_depth', prompt)
        self.assertIn('看不清', prompt)
        self.assertNotIn('1-3 句', prompt)
        self.assertNotIn('示例专有值', prompt)

    def test_detail_cache_before_summary_budget(self):
        answer = '上午 | 甲\n下午 | 看不清'
        image_store.set_detail_answer(self.sha, image_store.SCHEDULE_OCR_QUESTION, answer,
                                      provider=inference.PROVIDER, model=inference.MODEL,
                                      path=str(self.path), verification={'source_sha256': self.sha})
        with patch.object(image_retry, 'reserve_summary') as reserve:
            result = self.summary()
        self.assertTrue(result['cache_hit'])
        self.assertEqual(result['answer'], answer)
        reserve.assert_not_called()
        self.subscription.assert_not_called()
        self.api.assert_not_called()

    def test_irrelevant_screenshot_drops_separators_without_detail(self):
        self.subscription.return_value = dict(
            summary='普通界面截图中显示两列导航，无安排。', evidence=['导航栏'], content_type='screenshot',
            table_rows=['甲|乙', '丙|丁'], screening_relevance='irrelevant',
            screening_decision='summary_complete', confidence=.95)
        result = self.summary()
        self.assertTrue(result['ok'], result)
        self.assertEqual(image_store.get_thumb_record(self.sha)['table_rows'], [])
        self.subscription.assert_called_once()
        self.api.assert_not_called()

    def test_irrelevant_image_labeled_table_without_rows_keeps_caption(self):
        self.subscription.return_value = dict(
            summary='教学题目截图', evidence=['版面'], content_type='table',
            table_rows=[], screening_relevance='irrelevant',
            screening_decision='summary_complete', confidence=.1)
        result = self.summary()
        self.assertEqual(result['answer'], '教学题目截图')
        self.assertFalse(vision._is_complex_table_result(result))
        self.assertEqual(image_store.get_thumb_record(self.sha)['table_rows'], [])
        self.subscription.assert_called_once()
        self.api.assert_not_called()

    def test_document_with_columns_keeps_partial_table_rows(self):
        rows = ['甲 | 乙 | 丙', '甲 | 看不清']
        self.subscription.return_value = dict(
            summary='分组', evidence=['分组'], content_type='document', table_rows=rows,
            screening_decision='summary_complete', confidence=.1)
        result = self.summary()
        self.assertTrue(result['ok'], result)
        self.assertTrue(vision._is_complex_table_result(result))
        self.assertEqual(image_store.get_thumb_record(self.sha)['table_rows'], rows)
        self.assertTrue(self.summary()['cache_hit'])
        self.subscription.assert_called_once()
        self.api.assert_not_called()

    def test_uncertain_photo_with_schedule_calls_detail_once(self):
        preview = dict(summary='照片中有课程表', evidence=['课表'], content_type='photo',
                       screening_decision='needs_detail', confidence=.99)
        self.subscription.side_effect = [preview, response(block([['8:00', '甲'], ['8:45']]))]
        result = self.summary()
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['screening_decision'], 'summary_complete')
        self.assertIn('| 8:00 | 甲 |\n| 8:45 |', result['answer'])
        self.assertEqual(image_store.get_thumb_record(self.sha)['summary'], result['answer'])
        self.assertEqual(self.schedule()['answer'], result['answer'])
        self.assertEqual(self.subscription.call_count, 2)
        self.api.assert_not_called()

    def test_interrupted_read_yields_without_api_or_fake_success(self):
        self.subscription.side_effect = inference.InferenceYield('phone')
        with self.assertRaises(inference.InferenceYield):
            self.schedule()
        self.api.assert_not_called()
        self.assertFalse(self.directory.exists())

    def test_provider_unavailable_calls_fallback_once_with_same_schema(self):
        self.subscription.side_effect = inference.InferenceUnavailable('quota')
        self.api.return_value = response(block([['看不清', '甲']])), 'gemini', 'gemini-3.8-flash'
        result = self.schedule()
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['provider'], 'gemini')
        self.assertIn('看不清', result['answer'])
        self.assertEqual(self.schedule()['answer'], result['answer'])
        self.subscription.assert_called_once()
        self.api.assert_called_once_with(self.subscription.call_args.args[0], [self.path],
                                         schema=vision.TABLE_OCR_SCHEMA)

    def test_empty_result_uses_one_fallback_and_preserves_both_receipts(self):
        self.subscription.return_value = response(block([[]]))
        self.api.return_value = response(block([['甲']])), 'gemini', 'gemini-3.8-flash'
        result = self.schedule()
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['provider'], 'gemini')
        records = [json.loads(path.read_text()) for path in self.directory.glob('*.json')]
        self.assertEqual(len(records), 2)
        rejected, = [item for item in records if item['validation'] == 'rejected']
        self.assertEqual(rejected['response'], self.subscription.return_value)
        self.assertEqual(rejected['validation_error'], 'ocr-empty')
        self.assertEqual(json.loads(Path(result['read_receipt']).read_text())['validation'], 'accepted')
        self.subscription.assert_called_once()
        self.api.assert_called_once()

    def test_empty_fallback_stays_failed_and_next_attempt_can_read(self):
        empty = response(block([[' ']]))
        self.subscription.side_effect = [empty, response(block([['补读']]))]
        self.api.return_value = empty, 'gemini', 'gemini-3.8-flash'
        first = self.schedule()
        self.assertFalse(first['ok'])
        self.assertEqual(first['error'], 'ocr-empty')
        self.assertIsNone(vision.accepted_table_read(self.sha))
        self.assertIn('补读', self.schedule()['answer'])
        self.assertEqual(self.subscription.call_count, 2)
        self.api.assert_called_once()

    def test_subscription_only_empty_result_does_not_call_api(self):
        self.subscription.return_value = response(block([]))
        result = vision._structured_table_read(self.path, 'fixture', subscription_only=True)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'ocr-empty')
        self.subscription.assert_called_once()
        self.api.assert_not_called()

    def test_prescreen_preserves_detail_rate_limit_instead_of_caching_caption(self):
        preview = dict(summary='值班表', content_type='table', evidence=['值班'],
                       screening_decision='needs_detail', confidence=.98)
        self.subscription.side_effect = [preview, inference.InferenceUnavailable('quota')]
        receipt = dict(status='unknown', phase='generation', http_code=429,
                       response={'error': {'message': 'provider-rate-limit'}})
        self.api.side_effect = lambda prompt, paths, **kw: flash.FlashClient().recover_result(
            prompt, paths, 'fixture', **kw)
        with patch.object(flash.FlashClient, 'read_receipt', return_value=receipt):
            result = self.summary()
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'flash-http-429')
        self.assertEqual(result['gemini_error'], 'flash-http-429')
        self.assertFalse(image_store.get_thumb_record(self.sha))
        self.assertFalse(self.directory.exists())
        self.assertEqual(self.subscription.call_count, 2)
        self.api.assert_called_once()

    def test_cache_cannot_pass_when_source_changes(self):
        self.single(block([['甲组']]))
        Image.new('RGB', (240, 320), 'black').save(self.path)
        self.assertFalse(self.schedule()['ok'])
        self.subscription.assert_called_once()
        self.api.assert_not_called()

    def test_explicitly_failed_schedule_cache_needs_new_text(self):
        failed = dict(provider='gemini', model='gemini-3.8-flash', ok=False, text='失效')
        self.subscription.return_value = response(block(title='新内容'))
        with patch.object(image_store, 'get_schedule_record', return_value=failed):
            self.assertEqual(self.schedule()['answer'], '新内容')
        self.subscription.assert_called_once()
        self.api.assert_not_called()

    def test_failed_detail_cache_cannot_stand_in_for_schedule(self):
        failed = dict(provider='gemini', model='gemini-3.8-flash', error='flash-http-503', answer='失效')
        self.subscription.return_value = response(block(title='新内容'))
        with patch.object(vision, 'get_detail_record', return_value=failed):
            self.assertEqual(self.schedule()['answer'], '新内容')
        self.subscription.assert_called_once()
        self.api.assert_not_called()

    def test_failed_detail_cache_does_not_short_circuit_summary_budget(self):
        failed = dict(provider='gemini', model='gemini-3.8-flash', ok=False, answer='失效')
        with patch.object(vision, 'get_detail_record', return_value=failed), \
             patch.object(image_retry, 'reserve_summary', return_value={'ok': False, 'error': 'limit'}) as reserve:
            result = self.summary()
        reserve.assert_called_once()
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'limit')
        self.subscription.assert_not_called()
        self.api.assert_not_called()

    def test_saved_thumb_failure_cannot_be_reported_as_success(self):
        failed = dict(provider='gemini', model='gemini-3.8-flash', error='flash-http-503',
                      content_type='table', summary='失效', screening_decision='summary_complete')
        with patch.object(vision, 'get_thumb_record', return_value=failed), \
             patch.object(image_retry, 'reserve_summary', return_value={'ok': False, 'error': 'limit'}) as reserve:
            result = self.summary()
        reserve.assert_called_once()
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'limit')
        self.subscription.assert_not_called()
        self.api.assert_not_called()


class SchemaIdentity(Offline):
    def test_schema_changes_durable_identity_without_changing_legacy_identity(self):
        ids = []
        def generate(prompt, paths, before_generation, request_id, **kwargs):
            before_generation()
            ids.append(request_id)
            return {'fixture': True}, 'gemini', 'flash'
        with tempfile.TemporaryDirectory() as folder, patch.object(media, 'STATE', Path(folder)), \
             patch.object(flash.FlashClient, 'call', side_effect=generate) as paid:
            for schema in (None, {'type': 'object'}, vision.TABLE_OCR_SCHEMA):
                args = {'schema': schema} if schema is not None else {}
                media.call('fixture', **args)
                media.call('fixture', **args)
            self.assertEqual(paid.call_count, 3)
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(ids[0], 'api-file-' + hashlib.sha256(b'media-burst-v1\0fixture').hexdigest()[:32])

    def test_receipt_recovery_rejects_schema_mismatch_without_submission(self):
        client = flash.FlashClient()
        schema = vision.TABLE_OCR_SCHEMA
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'fixture-key'}):
            payload = client.payload('fixture', [], schema=schema)
            self.assertEqual(payload['generationConfig']['responseJsonSchema'], schema)
            route = urlsplit(flash.generate_url(flash.DEFAULT_MODEL)).path
            fingerprint = hashlib.sha256((route + '|' + hashlib.sha256(b'fixture-key').hexdigest() + '|'
                + json.dumps(payload, sort_keys=True, separators=(',', ':'))).encode()).hexdigest()
            receipt = dict(request_id='fixture-id', fingerprint=fingerprint, status='completed', http_code=200,
                response={'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': '{"blocks":[]}'}]}}]})
            session = MagicMock()
            session.get.return_value.ok = True
            session.get.return_value.json.return_value = receipt
            with patch.object(flash.requests, 'Session') as factory:
                factory.return_value.__enter__.return_value = session
                self.assertIsNotNone(client.recover_result('fixture', [], 'fixture-id', schema=schema))
                self.assertIsNone(client.recover_result('fixture', [], 'fixture-id'))
            session.post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
