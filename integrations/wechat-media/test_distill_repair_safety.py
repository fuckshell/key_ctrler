import copy
import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

with patch('gemini_budget.load_gemini_env'):
    import distill_media as distill
from media_dispatch import ordered_items


class DistillRepairSafetyTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(distill, 'WORKSPACE', root))
        with patch('gemini_budget.load_gemini_env'):
            from vision_pipeline import VisionPolicy
        self.enterContext(patch('vision_pipeline.vision_policy_from_row', return_value=VisionPolicy()))
        self.enterContext(patch('vision_pipeline.WORKSPACE', root))
        self.enterContext(patch('image_retry.STATE', root / 'state'))
        self.enterContext(patch('image_store.CACHE_PATH', root / 'cache.json'))
        self.enterContext(patch('media_lib.MEDIA_DIR', root))
        self.enterContext(patch('media_lib.MANIFEST_PATH', root / 'manifest.jsonl'))
        self.enterContext(patch('media_lib.MANIFEST_LOCK_DIR', root / 'manifest.lock'))
        self.enterContext(patch('cached_photo_completion.reconcile'))
        self.enterContext(patch('policy_lib.display_name_for_talker', return_value='fixture'))
        for name in ('socket.socket.connect', 'subprocess.Popen', 'distill_media.subscription_infer',
                     'distill_media.subscription_answer', 'vision_pipeline.subscription_infer'):
            self.enterContext(patch(name, side_effect=AssertionError('offline test')))

    def table_result(self):
        from vision_pipeline import _rectangular_table_rows
        body = ('测试中餐菜单\n| | 周一 | 周二 |\n'
                '| 大荤 | 甲菜 | 乙菜 |\n| 素菜 | 丙菜 | 丁菜 |\n'
                '测试晚餐菜单\n| 大荤 | 戊菜 | 己菜 |\n'
                '| 素菜 | 庚菜 | 辛菜 |\n| 汤 | 壬汤 | 癸汤 |')
        return dict(ok=True, answer=body, confidence=1.0,
                    provider='antigravity-subscription', model='gemini-3.8-flash-medium',
                    content_type='table', evidence=['independent full reads agree'],
                    screening_decision='summary_complete', screening_reason='逐格复核一致',
                    confidence_source='program-two-pass-table-consensus',
                    table_rows=_rectangular_table_rows(body))

    def test_image_adapter_keeps_independent_table_proof(self):
        from media_lib import _merge_manifest_entry_monotonic
        result = self.table_result()
        entry = dict(id='fixture', kind='image', talker='fixture', historical_backlog=True)
        policy = SimpleNamespace(content_pool='private', group_label='fixture')
        with ExitStack() as stack:
            for name, value in [('vision_policy_from_row', policy), ('build_image_tags', {}),
                                ('thumb_pass', result), ('sync_tags_summary', {})]:
                stack.enter_context(patch('vision_pipeline.' + name, return_value=value))
            stack.enter_context(patch('image_store.canonicalize_file', return_value={
                'file_sha': 'fixture-sha', 'canonical_file': '/fixture.png'}))
            stack.enter_context(patch('backlog_attachment_input.is_silk', return_value=False))
            stack.enter_context(patch.object(distill, '_maybe_decode_dat', return_value=None))
            self.assertEqual(distill.summarize_file(entry, Path('/fixture.png')), result['answer'])
        self.assertEqual(entry.get('summary_table_rows'), result['table_rows'])
        stale = dict(entry, summary=None, summary_table_rows=['stale'],
                     screening_decision='needs_detail', status='pending')
        merged = _merge_manifest_entry_monotonic(entry, stale)
        self.assertEqual(merged['summary_table_rows'], result['table_rows'])

    def test_saved_read_is_reused_but_stale_receipt_does_not_block_new_text(self):
        from PIL import Image
        from image_store import file_sha256
        from vision_pipeline import VisionPolicy, _table_blocks_answer

        for valid in (True, False):
            with self.subTest(valid=valid), tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
                root = Path(directory)
                path = root / 'middle.png'
                Image.new('RGB', (200, 300), 'white').save(path)
                sha = file_sha256(path)
                receipt = root / 'state' / 'table-read-evidence' / sha / 'read.json'
                receipt.parent.mkdir(parents=True)
                response = {'blocks': [{'text': '', 'header_depth': 1, 'rows': [
                    ['字段', '数值'], ['第一组', '12'], ['第二组', '24'],
                ]}]}
                answer = _table_blocks_answer(response)
                provider, model = 'antigravity-subscription', 'gemini-4-hydrogen-medium'
                receipt.write_text(json.dumps(dict(validation='accepted',
                    source_sha256=sha, provider=provider, model=model, response=response,
                    answer=answer if valid else 'different transcription')))
                row = dict(id='fixture', message_key='fixture', talker='fixture', kind='image',
                    source='pc-hook', status='pending', vision_state='retry',
                    vision_attempts=1, vision_last_error='vision-image:jpg:image-tier-not-ready',
                    file=str(path), file_sha=sha, captured_tier='middle', middle_sha256=sha,
                    thumbnail_sha256='0' * 64, middle_pending=False)

                def summarize(candidate, _path):
                    candidate.update(summary_source_sha256=sha, summary_confidence=None,
                        summary_provider=provider, summary_model=model, summary_content_type='table',
                        summary_evidence=[str(receipt)], screening_decision='summary_complete',
                        screening_reason='source-table-transcription')
                    return answer

                for name, value in [('load_manifest', [row]), ('background_work_should_yield', False)]:
                    stack.enter_context(patch.object(distill, name, return_value=value))
                for name in ('append_manifest', 'append_manifest_many', 'rebuild_media_index', '_append_memory_note'):
                    stack.enter_context(patch.object(distill, name))
                stack.enter_context(patch('cached_photo_completion.reconcile'))
                stack.enter_context(patch('vision_pipeline.WORKSPACE', root))
                stack.enter_context(patch('vision_pipeline.resolve_vision_policy',
                    return_value=VisionPolicy(content_pool='private')))
                stack.enter_context(patch('image_retry.read_demands', return_value=[]))
                stack.enter_context(patch('image_retry.summary_wait', return_value={}))
                stack.enter_context(patch('image_retry.migrate_legacy_failure'))
                stack.enter_context(patch('image_store.get_thumb_record', return_value={}))
                read = stack.enter_context(patch.object(distill, '_summarize_with_timeout', side_effect=summarize))
                sent_errors = []
                stack.enter_context(patch.object(distill, '_request_media_repair',
                    side_effect=lambda candidate: sent_errors.append(candidate['vision_last_error'])))

                distill.process_pending(limit=1)

                if valid:
                    read.assert_not_called()
                else:
                    read.assert_called_once()
                self.assertEqual(row['vision_attempts'], 1 if valid else 2)
                self.assertIsNone(row['summary_confidence'])
                self.assertEqual(row['summary'], answer)
                self.assertEqual(row['status'], 'done')
                self.assertEqual(sent_errors, [])

    def test_success_clears_stale_summary_failure_diagnostics(self):
        from media_lib import _merge_manifest_entry_monotonic
        previous = {
            'id': 'fixture', 'kind': 'image', 'file_sha': 'same',
            'summary_failure_stage': 'vision-image',
            'summary_failure_detail': 'table-consensus-failed',
        }
        incoming = {
            **previous,
            'summary': '已读取图片内容',
            'summary_confidence': .98,
            'screening_decision': 'summary_complete',
            'summary_failure_stage': None,
            'summary_failure_detail': None,
        }
        merged = _merge_manifest_entry_monotonic(previous, incoming)
        self.assertIsNone(merged.get('summary_failure_stage'))
        self.assertIsNone(merged.get('summary_failure_detail'))

    def test_recover_same_source_cache_without_table_rows_or_more_inference(self):
        from PIL import Image
        from image_store import file_sha256
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'middle.png'
        Image.new('RGB', (200, 300), 'white').save(path)
        sha = file_sha256(path)
        cache = dict(summary='领取', confidence_source='model', content_type='table',
                     screening_decision='summary_complete', provider='gemini',
                     model='gemini-3.8-flash', source_sha256=sha, table_rows=[])
        policy = SimpleNamespace(content_pool='private', group_label='fixture',
                                 priority=1, allow_gemini=True, local_only=False)
        for valid in (True, False):
            with self.subTest(valid=valid), ExitStack() as stack:
                row = dict(id='fixture', message_key='fixture', talker='fixture', kind='image',
                    source='pc-hook', status='pending', file_sha=sha, file=str(path),
                    captured_tier='middle', middle_sha256=sha, middle_pending=False,
                    summary='legacy', summary_confidence=1., summary_content_type='table',
                    screening_decision='summary_complete', vision_attempts=2,
                    vision_state='repair_required')
                cached = copy.deepcopy(cache)
                if not valid:
                    cached['source_sha256'] = '0' * 64
                for name, value in [('load_manifest', [row]),
                                    ('background_work_should_yield', False),
                                    ('resolve_file', path)]:
                    stack.enter_context(patch.object(distill, name, return_value=value))
                for name in ('append_manifest', 'append_manifest_many', 'rebuild_media_index',
                             '_request_media_repair'):
                    stack.enter_context(patch.object(distill, name))
                stack.enter_context(patch('vision_pipeline.resolve_vision_policy', return_value=policy))
                stack.enter_context(patch('vision_pipeline.is_interactive_vision_ready', return_value=True))
                stack.enter_context(patch('image_retry.read_demands', return_value=[]))
                stack.enter_context(patch('image_store.get_thumb_record', return_value=cached))
                summarize = stack.enter_context(patch.object(distill, '_summarize_with_timeout',
                    side_effect=AssertionError('exhausted task must not call inference')))
                distill.process_pending(limit=1)
            summarize.assert_not_called()
            self.assertEqual(row['vision_attempts'], 2)
            if valid:
                self.assertEqual(row['status'], 'done')
                self.assertEqual(row['summary'], cache['summary'])
                self.assertEqual(row['summary_table_rows'], [])
                self.assertEqual(row['summary_source_sha256'], sha)
            else:
                self.assertEqual(row['status'], 'pending')

    def test_verified_source_table_receipt_recovers_after_retry_exhaustion(self):
        from PIL import Image
        from image_store import file_sha256
        from media_dispatch import dispatch
        from vision_pipeline import _table_blocks_answer

        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            path = root / 'middle.png'
            Image.new('RGB', (200, 300), 'white').save(path)
            sha = file_sha256(path)
            receipt = root / 'state' / 'table-read-evidence' / sha / 'read.json'
            receipt.parent.mkdir(parents=True)
            response = {'blocks': [{'text': '', 'header_depth': 1, 'rows': [
                ['字段', '数值'], ['第一组', '12'], ['第二组', '24'],
            ]}]}
            answer = _table_blocks_answer(response)
            provider, model = 'antigravity-subscription', 'gemini-4-hydrogen-medium'
            receipt.write_text(json.dumps(dict(validation='accepted',
                source_sha256=sha, provider=provider, model=model, response=response,
                answer=answer)))
            row = dict(id='fixture', message_key='fixture', talker='fixture', kind='image',
                source='pc-hook', status='pending', vision_state='repair_required',
                vision_attempts=2, vision_last_error='important-low-confidence-awaiting-gemini:retry-limit-2',
                file=str(path), file_sha=sha, captured_tier='middle', middle_sha256=sha,
                thumbnail_sha256='0' * 64, middle_pending=False, cdn_ready=True,
                middle_expected_bytes=path.stat().st_size, summary=answer,
                summary_confidence=None, summary_source_sha256=sha,
                summary_provider=provider, summary_model=model,
                summary_content_type='table', summary_evidence=[str(receipt)],
                screening_decision='summary_complete',
                screening_reason='source-table-transcription',
                media_repair_launch_attempts=distill.MAX_MEDIA_REPAIR_REQUESTS,
                media_repair={'request_id': 'previous-request'})
            invalid = dict(row, id='mismatch', message_key='mismatch', summary='different answer',
                           file_sha='0' * 64, summary_source_sha256='0' * 64)
            manifest = root / 'manifest.jsonl'
            manifest.write_text(''.join(json.dumps(entry) + '\n' for entry in (row, invalid)))

            for name, value in [('MANIFEST_PATH', manifest), ('MEDIA_DIR', root),
                                ('MANIFEST_LOCK_DIR', root / 'manifest.lock')]:
                stack.enter_context(patch('media_lib.' + name, value))
            stack.enter_context(patch('vision_pipeline.WORKSPACE', root))
            for target in ('partial_media_note.reconcile', 'cached_photo_completion.reconcile'):
                stack.enter_context(patch(target))
            priority = stack.enter_context(patch.object(distill, 'background_work_should_yield'))
            launch = stack.enter_context(patch.object(distill, '_request_media_repair'))
            spawn = stack.enter_context(patch('media_dispatch.subprocess.Popen'))

            for busy in (True, False):
                priority.return_value = busy
                self.assertEqual(dispatch(Path(distill.__file__), distill.load_manifest,
                    priority, 1, resolve_file=distill.resolve_file,
                    repair_scan=distill.request_stranded_media_repairs), 0)
                saved, unchanged = distill.load_manifest()
                self.assertEqual(unchanged, invalid)
                if busy:
                    self.assertEqual(saved, row)

        spawn.assert_not_called()
        launch.assert_not_called()
        self.assertEqual(saved['status'], 'done')
        self.assertEqual(saved['vision_state'], 'done')
        self.assertEqual(saved['vision_attempts'], 2)
        self.assertEqual(saved['media_repair_launch_attempts'], row['media_repair_launch_attempts'])
        self.assertEqual(saved['media_repair'], row['media_repair'])
        self.assertIsNone(saved['summary_confidence'])
        self.assertIsNone(saved['vision_last_error'])

    def test_sha_reuse_preserves_optional_table_metadata_and_rejects_wrong_source(self):
        from PIL import Image
        import hashlib
        result = self.table_result()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'fixture.png'
            Image.new('RGB', (32, 32), 'white').save(path)
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            source = dict(id='source', message_key='source', talker='fixture', kind='image',
                file=str(path), file_sha=sha, source='pc-hook', status='done',
                summary=result['answer'], summary_confidence=1., summary_content_type='table',
                summary_provider=result['provider'], summary_model=result['model'],
                summary_evidence=result['evidence'], summary_table_rows=result['table_rows'],
                summary_confidence_source=result['confidence_source'],
                screening_decision='summary_complete', screening_reason=result['screening_reason'])
            policy = SimpleNamespace(content_pool='private', group_label='fixture',
                                     priority=1, allow_gemini=True, local_only=False)
            for verified in (True, False):
                with self.subTest(verified=verified), ExitStack() as stack:
                    previous = copy.deepcopy(source)
                    if not verified:
                        previous['summary_source_sha256'] = '0' * 64
                        previous['status'] = 'pending'
                        previous['vision_attempts'] = 2
                    target = dict(id='target', message_key='target', talker='fixture', kind='image',
                        source='pc-hook', file=str(path), file_sha=sha, status='pending',
                        vision_attempts=0)
                    for name, value in [('load_manifest', [previous, target]),
                                        ('background_work_should_yield', False)]:
                        stack.enter_context(patch.object(distill, name, return_value=value))
                    for name in ('append_manifest', 'append_manifest_many', 'rebuild_media_index',
                                 '_request_media_repair'):
                        stack.enter_context(patch.object(distill, name))
                    stack.enter_context(patch('vision_pipeline.resolve_vision_policy', return_value=policy))
                    stack.enter_context(patch('vision_pipeline.is_interactive_vision_ready', return_value=True))
                    stack.enter_context(patch('image_retry.read_demands', return_value=[]))
                    stack.enter_context(patch('image_retry.summary_wait', return_value={}))
                    stack.enter_context(patch('image_retry.migrate_legacy_failure'))
                    stack.enter_context(patch('image_store.get_thumb_record', return_value={}))
                    summarize = stack.enter_context(patch.object(distill, '_summarize_with_timeout',
                                                                 return_value=None))
                    distill.process_pending(limit=1)
                if verified:
                    self.assertEqual(target['status'], 'done')
                    self.assertEqual(target.get('summary_table_rows'), result['table_rows'])
                    self.assertEqual(target.get('summary_confidence_source'), result['confidence_source'])
                    summarize.assert_not_called()
                else:
                    self.assertEqual(previous['status'], 'pending')
                    self.assertEqual(previous['vision_attempts'], 2)
                    self.assertNotEqual(target['status'], 'done')

    def test_maintenance_drain_yields_before_scanning_or_claiming(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'state').mkdir()
            gate = root / 'state/ingest-maintenance-pause'
            gate.write_text('{"mode":"drain","owner":"fixture"}')
            for args in (['--once', '--pc-only'],
                         ['--once', '--message-key', 'fixture'],
                         ['--once', '--item-id', 'fixture']):
                with self.subTest(args=args), ExitStack() as stack:
                    stack.enter_context(patch.object(distill, 'WORKSPACE', root))
                    stack.enter_context(patch('sys.argv', ['distill_media.py', *args]))
                    scan = stack.enter_context(patch.object(distill, 'scan_live_transcripts',
                        side_effect=AssertionError('scan started during maintenance drain')))
                    claim = stack.enter_context(patch.object(distill, 'process_pending',
                        side_effect=AssertionError('task claimed during maintenance drain')))
                    self.assertEqual(distill.main(), 0)
                    scan.assert_not_called()
                    claim.assert_not_called()
                    self.assertEqual(gate.read_text(), '{"mode":"drain","owner":"fixture"}')

    def test_silk_disguised_as_image_uses_native_audio_and_requires_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'capture.jpg'
            source.write_bytes(b'\x02#!SILK_V3\x01\x00\x00')
            wav = root / 'complete.wav'
            prepared = {'body': 'full audio', 'paths': [wav],
                        'provenance': {'kind': 'complete-silk-audio', 'full_timeline': True}}
            for kind in ('file', 'image'):
                for readable in ('00:00 fixture transcript', ''):
                    row = {'kind': kind, 'talker': 'fixture', 'allow_gemini': True}
                    with patch('backlog_attachment_input.prepare', return_value=prepared) as prepare, \
                            patch.object(distill, 'subscription_infer', return_value={
                                'summary': 'fixture summary', 'confidence': .9,
                                'evidence': ['fixture'], 'readable_text': readable}), \
                            patch('vision_pipeline.thumb_pass') as vision, \
                            patch.object(distill, '_maybe_decode_dat') as decode:
                        answer = distill.summarize_file(row, source)
                    prepare.assert_called_once()
                    vision.assert_not_called()
                    decode.assert_not_called()
                    if readable:
                        self.assertEqual(answer, 'fixture summary')
                        self.assertEqual(row['attachment_text_format'], 'silk')
                        self.assertTrue(row['attachment_read_complete'])
                        self.assertEqual(row['screening_decision'], 'summary_complete')
                    else:
                        self.assertIsNone(answer)
                        self.assertEqual(row['summary_failure_detail'],
                                         'native-media-readable-evidence-missing')

    def test_dispatch_never_reopens_exhausted_sources_or_paid_claims(self):
        rows = [{'id': 'old', 'status': 'pending', 'vision_state': 'repair_required',
                 'vision_attempts': 8, 'repair_execution_rounds': 0},
                {'id': 'claimed', 'status': 'pending', 'vision_state': 'repair_required',
                 'vision_attempts': 0, 'backlog_api_job': {'id': 'fixture'}},
                {'id': 'retry', 'status': 'pending', 'vision_attempts': 1, 'ts': 3},
                {'id': 'fresh', 'status': 'pending', 'vision_attempts': 0, 'ts': 2}]
        before = copy.deepcopy(rows)
        self.assertEqual([r['id'] for r in ordered_items(rows, resolve_file=lambda r: True)],
                         ['fresh', 'retry'])
        self.assertEqual(ordered_items(rows, message_key='old', resolve_file=lambda r: True), [])
        self.assertEqual(rows, before)

    def test_success_receipt_and_old_marker_never_authorize_replay(self):
        marker = {"request_id": "successful-diagnostic"}
        rows = [{"id": "exhausted", "status": "pending", "vision_state": "repair_required",
                 "vision_attempts": 2, "repair_requeued_after_success": marker},
                {"id": "claimed", "status": "pending", "vision_state": "repair_required",
                 "vision_attempts": 0, "backlog_api_job": {"id": "paid"},
                 "repair_requeued_after_success": marker}]
        before = copy.deepcopy(rows)
        self.assertEqual(ordered_items(rows, resolve_file=lambda r: True), [])
        with patch.object(distill, "load_manifest", return_value=rows), \
                patch.object(distill, "append_manifest") as persist:
            self.assertEqual(distill._reconcile_codex_repair_receipts(), 0)
        persist.assert_not_called()
        self.assertEqual(rows, before)

    def test_exact_item_worker_cannot_take_extra_repair_round(self):
        rows = [{'id': 'old', 'status': 'pending', 'kind': 'file', 'talker': 'fixture',
                 'vision_state': 'repair_required', 'vision_attempts': 8,
                 'repair_execution_rounds': 0, 'repair_requeued_after_success': {'request_id': 'old'},
                 'source': 'pc-hook'}]
        policy = SimpleNamespace(content_pool='private', group_label='fixture',
                                 priority=1, allow_gemini=True, local_only=False)
        with ExitStack() as stack:
            for name, value in [('load_manifest', rows), ('background_work_should_yield', False)]:
                stack.enter_context(patch.object(distill, name, return_value=value))
            for name in ('append_manifest', 'append_manifest_many', 'rebuild_media_index',
                         '_request_media_repair'):
                stack.enter_context(patch.object(distill, name))
            stack.enter_context(patch('vision_pipeline.resolve_vision_policy', return_value=policy))
            stack.enter_context(patch('image_retry.read_demands', return_value=[]))
            summarize = stack.enter_context(patch.object(distill, '_summarize_with_timeout'))
            self.assertEqual(distill.process_pending(limit=1, item_id='old'), 0)
        summarize.assert_not_called()
        self.assertEqual(rows[0]['vision_attempts'], 8)
        self.assertEqual(rows[0]['repair_execution_rounds'], 0)
        self.assertEqual(rows[0]['status'], 'pending')
        self.assertEqual(rows[0]['vision_state'], 'repair_required')

    def test_unfiled_legacy_failures_reach_repair_without_model_replay(self):
        rows = [
            {'id': 'quarantined', 'status': 'manual_review', 'vision_state': 'backlog-quarantined', 'vision_attempts': 0},
            {'id': 'missing', 'status': 'missing', 'vision_last_error': 'no-media-file', 'vision_attempts': 0},
            {'id': 'invalid-table', 'status': 'pending', 'completion_validation_failure': {'automatic_replay_blocked': True}},
            {'id': 'exhausted', 'status': 'pending', 'vision_attempts': 2},
            {'id': 'new-download', 'status': 'pending', 'vision_state': 'waiting_media'},
            {'id': 'paid', 'status': 'pending', 'vision_attempts': 2, 'backlog_api_job': {'id': 'live'}},
            {'id': 'finished', 'status': 'done', 'vision_attempts': 2}]
        before = copy.deepcopy(rows)
        def request(row):
            row['media_repair_requested_at'] = 'fixture-request'
        with patch.object(distill, '_request_media_repair', side_effect=request) as request, \
                patch.object(distill, 'append_manifest') as persist, \
                patch.object(distill, 'background_work_should_yield', return_value=False):
            self.assertEqual(distill.request_stranded_media_repairs(rows, limit=8), 4)
        self.assertEqual([c.args[0]['id'] for c in request.call_args_list],
                         ['quarantined', 'missing', 'invalid-table', 'exhausted'])
        self.assertEqual(persist.call_count, 4)
        for old, new in zip(before, rows):
            self.assertEqual(new.get('vision_attempts'), old.get('vision_attempts'))
            self.assertEqual(new['status'], old['status'])
        self.assertEqual(ordered_items(rows[:4], resolve_file=lambda row: False), [])

    def test_stranded_sweep_is_bounded_and_yields_to_phone(self):
        rows = [{'id': str(i), 'status': 'missing'} for i in range(12)]
        with patch.object(distill, '_request_media_repair') as request, \
                patch.object(distill, 'append_manifest'), \
                patch.object(distill, 'background_work_should_yield', return_value=False):
            distill.request_stranded_media_repairs(rows, limit=3)
            self.assertEqual(request.call_count, 3)
        with patch.object(distill, '_request_media_repair') as request, \
                patch.object(distill, 'background_work_should_yield', return_value=True):
            distill.request_stranded_media_repairs(rows, limit=3)
            request.assert_not_called()

    def test_unfiled_advertisement_filtered_before_file_dispatch_but_explicit_request_kept(self):
        rows = [{'id': key, 'talker': 'ad', 'kind': 'image', 'status': 'pending',
                 'placeholder': '[动画表情]'} for key in ('ad-emoji', 'user-asked')]
        rows += [{'id': 'missing-document', 'talker': 'work', 'kind': 'file', 'status': 'missing'}]
        def policy(talker, label):
            return SimpleNamespace(content_pool='spam' if talker == 'ad' else 'work')
        with patch('vision_pipeline.resolve_vision_policy', side_effect=policy), \
                patch('image_retry.read_demands', return_value=[]), \
                patch('image_retry.requested_messages', autospec=True, return_value={'user-asked'}), \
                patch('image_retry.is_requested', return_value=False), \
                patch.object(distill, 'append_manifest') as persist:
            self.assertEqual(distill.preprocess_unfiled_media(rows), 1)
        self.assertEqual(rows[0]['status'], 'filtered')
        self.assertEqual(rows[1]['status'], 'pending')
        self.assertEqual(rows[2]['status'], 'missing')
        persist.assert_called_once()

    def test_source_upgrade_cannot_replay_invalidated_completion(self):
        row = {'id': 'new-source', 'file_sha': 'new-sha', 'status': 'pending',
               'vision_attempts': 0, 'completion_validation_failure': {
                   'file_sha': 'old-sha', 'automatic_replay_blocked': True}}
        self.assertEqual(ordered_items([row], message_key='new-source', resolve_file=lambda r: True), [])


if __name__ == '__main__':
    unittest.main()
