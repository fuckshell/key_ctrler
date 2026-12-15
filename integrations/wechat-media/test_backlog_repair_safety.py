import copy
import io
import json
import tempfile
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch
import repair_backlog_2489 as repair


class BacklogRepairSafetyTests(unittest.TestCase):
    def test_accept_unit_preserves_optional_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'table.jpg'
            source.write_bytes(b'fixture-image-bytes')
            sha = repair.digest(source.read_bytes())
            text = ('成绩表\n| 班级 | 学号 | 姓名 | 总成绩 |\n'
                    '| 1 | 1 | 甲 | 98 |\n| 1 | 2 | 乙 | 97 |')
            rows = ['| 班级 | 学号 | 姓名 | 总成绩 |',
                    '| 1 | 1 | 甲 | 98 |', '| 1 | 2 | 乙 | 97 |']
            record = {**self.record(text), 'accepted': True, 'file': str(source),
                      'file_sha': sha, 'table_rows': rows,
                      'confidence_source': 'program-two-pass-table-consensus',
                      'provider': 'gemini', 'model': 'gemini-3.8-flash'}
            unit = {'path': source, 'rows': [{'id': 'fixture', 'talker': 'chat'}]}
            archive = root / 'exports' / 'recovered' / 'chat.jsonl'
            archive.parent.mkdir(parents=True)
            body = record['summary'] + '\n\n实际读取内容：\n' + text
            archive.write_text(json.dumps({'source_key': 'media-repair:' + repair.digest(('fixture|' + sha).encode()),
                                           'content': body, 'file_sha': sha}, ensure_ascii=False) + '\n')
            captured = {}
            with patch.object(repair, 'ROOT', root), \
                    patch.object(repair, 'merge_recovered'), \
                    patch.object(repair, 'commit_results', side_effect=lambda updates: captured.update(updates) or 1):
                self.assertEqual(repair.accept_unit(sha, unit, record), 1)
            saved = captured['fixture']
            self.assertEqual(saved['summary_table_rows'], rows)
            self.assertEqual(saved['summary_confidence_source'], record['confidence_source'])

    def test_revision_does_not_renew_budget_or_unknown_outcome(self):
        for row, entry in [({'vision_attempts': 2}, {}),
                           ({'vision_attempts': 1}, {'count': 1}),
                           ({}, {'count': 2, 'revision_repair_count': 0, 'revision': 'old'}),
                           ({}, {'result_unknown': True}),
                           ({'backlog_api_result_unknown': True}, {}),
                           ({'vision_state': 'repair_required'}, {'count': 2})]:
            with self.subTest(row=row, entry=entry):
                before = copy.deepcopy((row, entry))
                self.assertTrue(repair.automatic_attempts_exhausted(row, entry))
                self.assertEqual((row, entry), before)
        self.assertFalse(repair.automatic_attempts_exhausted({'vision_attempts': 0}, {}))
        self.assertFalse(repair.automatic_attempts_exhausted({'vision_state': 'repair_required'}, {}))
        self.assertFalse(repair.automatic_attempts_exhausted({'vision_state': 'repair_required'}, {'count': 1}))
        self.assertTrue(repair._repair_budget_exhausted({'count': 2, 'revision_repair_count': 0}))

    def record(self, text):
        return {'summary': '课表', 'readable_text': text, 'content_type': 'table',
                'confidence': .99, 'evidence': ['表格'], 'screening_decision': 'summary_complete',
                'screening_reason': '全部课程可见'}

    def test_short_and_partial_text_needs_no_shape_or_consensus_proof(self):
        for body in ('领卡', '课表\n周一|语文|数学\n周二|英语', '姓名|安排\n甲|看不清\n乙|领卡'):
            for suffix in ('.jpg', '.xlsx'):
                with self.subTest(body=body, suffix=suffix):
                    self.assertTrue(repair.valid_result({
                        **self.record(body), 'file': 'fixture' + suffix,
                        'confidence': .69, 'screening_reason': '大部分单元格可见'}))

    def test_empty_incomplete_and_failed_reads_are_still_rejected(self):
        for override in ({'readable_text': '  '}, {'summary': ''}, {'error': 'timeout'},
                         {'screening_decision': 'needs_detail'}, {'ok': False},
                         {'result_unknown': True}, {'bytes_verified': False}):
            with self.subTest(override=override):
                self.assertFalse(repair.valid_result({**self.record('领卡'), **override}))
        self.assertFalse(repair.valid_result(None))

    def test_source_changed_or_unaccepted_result_cannot_be_committed(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.jpg'
            source.write_bytes(b'fixture')
            sha = repair.digest(source.read_bytes())
            unit = {'path': source, 'rows': [{'id': 'fixture', 'talker': 'chat'}]}
            record = {**self.record('领卡'), 'accepted': True, 'file_sha': sha}
            with patch.object(repair, 'merge_recovered') as archive, \
                    patch.object(repair, 'commit_results') as commit:
                for override in ({'file_sha': 'wrong'}, {'accepted': False}):
                    self.assertEqual(repair.accept_unit(sha, unit, {**record, **override}), 0)
                source.write_bytes(b'changed')
                self.assertEqual(repair.accept_unit(sha, unit, record), 0)
                archive.assert_not_called()
                commit.assert_not_called()

    def test_api_reply_attaches_full_workbook_before_validation(self):
        from openpyxl import Workbook
        from backlog_document_text import extract_complete
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'fixture.xlsx'
            book = Workbook()
            book.active.append(['姓名', '导师', '备注'])
            book.active.append(['甲', None, '待确认'])
            book.save(source)
            book.close()
            sha = repair.digest(source.read_bytes())
            unit = {'path': source, 'kind': 'file', 'rows': [],
                    'body': extract_complete(source), 'native_paths': []}
            attempts, completed = {sha: {'inflight': 'fixture'}}, {}
            reply = {'answer': {'items': [{'id': 'I1', **self.record('导师表摘要')}]},
                     'provider': 'gemini', 'model': 'gemini-3.8-flash'}
            with patch.object(repair, 'save'), patch.object(repair, 'audit'), \
                    patch.object(repair, 'accept_unit', return_value=1) as accept:
                self.assertEqual(repair.apply_api_reply('fixture', [(sha, unit)],
                                                        reply, attempts, completed), 1)
            self.assertEqual(completed[sha]['extracted_text'], unit['body'])
            self.assertTrue(completed[sha]['accepted'])
            accept.assert_called_once()

    def test_maintenance_does_not_reopen_completed_jobs(self):
        rows = [{'id': 'sample', 'status': 'done', 'vision_state': 'done', 'file_sha': 'abc',
                 'summary_content_type': 'table', 'vision_attempts': 2,
                 'summary': '课表', 'attachment_text': '领卡',
                 'repair_evidence': {'kind': 'verified-bytes-flash-result', 'revision': repair.REVISION}}]
        snapshot = copy.deepcopy(rows)
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            (root / 'flash-results.json').write_text(json.dumps(
                {'abc': {**self.record('领卡'), 'file_sha': 'abc'}}))
            stack.enter_context(patch.object(repair, 'OUT', root))
            for name in ('recover_text_and_policy', 'progress', 'rebuild_media_index'):
                stack.enter_context(patch.object(repair, name))
            stack.enter_context(patch.object(repair, 'load_manifest', return_value=rows))
            save = stack.enter_context(patch.object(repair, '_save_manifest_unlocked'))
            call = stack.enter_context(patch.object(repair, 'call_flash'))
            with redirect_stdout(io.StringIO()):
                repair.run(only_kind='file')
            self.assertEqual(rows, snapshot)
            save.assert_not_called()
            call.assert_not_called()

    def test_serial_reservation_survives_unknown_outcome_and_stops_replay(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            source = root / 'fixture.txt'
            source.write_text('fixture content')
            row = {'id': 'fixture', 'ts': 1, 'vision_attempts': 0}
            unit = {'path': source, 'kind': 'file', 'rows': [row]}
            stack.enter_context(patch.object(repair, 'OUT', root))
            for name in ('recover_text_and_policy',
                         'progress', 'rebuild_media_index'):
                stack.enter_context(patch.object(repair, name))
            stack.enter_context(patch.object(repair, 'load_manifest', return_value=[row]))
            stack.enter_context(patch.object(repair, 'bind_repair_units', return_value={'sha': unit}))
            stack.enter_context(patch.object(repair, '_extract_doc_text', return_value='fixture content'))
            stack.enter_context(patch.object(repair, 'background_work_should_yield', return_value=False))
            def interrupted(*args):
                entry = json.loads((root / 'repair-attempts.json').read_text())['sha']
                self.assertEqual(entry['count'], 1)
                self.assertTrue(entry['result_unknown'])
                raise RuntimeError('unknown transport outcome')
            call = stack.enter_context(patch.object(repair, 'call_flash', side_effect=interrupted))
            with redirect_stdout(io.StringIO()):
                repair.run(max_batches=1, only_kind='file')
                repair.run(max_batches=1, only_kind='file')
            call.assert_called_once()
            self.assertEqual(json.loads((root / 'repair-attempts.json').read_text())['sha']['count'], 1)
            self.assertEqual(row['vision_attempts'], 0)

    def test_fresh_work_precedes_history(self):
        from pathlib import Path
        old = ('old', {'kind': 'file', 'path': Path('old.zip'),
                       'rows': [{'historical_backlog': True, 'ts': 99}]})
        new = ('new', {'kind': 'file', 'path': Path('new.zip'), 'rows': [{'ts': 1}]})
        self.assertEqual(sorted([old, new], key=repair.work_priority), [new, old])


if __name__ == '__main__':
    unittest.main()
