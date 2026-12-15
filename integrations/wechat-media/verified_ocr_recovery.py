"""Recover an exhausted job only when its failure preceded calendar execution."""
import hashlib
import re
from pathlib import Path

FIX = 'verified-source-ocr-v1'


def verify(job):
    import vision_pipeline as vision
    from validate_repaired_ocr import recorded_source

    rejected = {'ok': False, 'job_id': job.get('id'), 'reason': 'verified-source-ocr-not-proven'}
    event = job.get('event') or {}
    sha, key = event.get('media_file_sha256'), event.get('media_message_key')
    if (job.get('status') != 'retry' or job.get('attempts') != 2
            or job.get('retry_exhausted') is not True or job.get('repair_execution')
            or job.get('recovery_execution') or job.get('repair_execution_history')
            or not key or not event.get('talker') or not re.fullmatch('[a-f0-9]{64}', sha or '')
            or event.get('media_middle_sha256') != sha):
        return rejected

    # Only the empty-vision branch emits this exact frame before process_entry.
    # Reject additional data, e.g. a receipt, an uncertain write or a second pipeline.
    result = job.get('result') or {}
    reason = job.get('last_error')
    if not reason or result != {
        'ok': True, 'pending': True, 'calendar': False,
        'vision_calendar': {'ok': False, 'reason': 'postprocess-failed', 'exit_code': 1,
                            'result': {'ok': False, 'retryable': True, 'sha': sha[:12],
                                       'message_key': key, 'hint': 'retry-focused-vision',
                                       'reason': reason, 'provider_error': reason,
                                       'diagnostics': {'reason': reason}}}
    }:
        return rejected

    row = recorded_source(event, key, sha)
    path = Path(event.get('media_canonical_file') or '')
    if (not row or row.get('file_sha') != sha or row.get('middle_sha256') != sha
            or not path.is_file() or vision.file_sha256(path) != sha
            or not vision.is_interactive_vision_ready(row, path)):
        return rejected
    read = vision.accepted_table_read(sha) or vision.accepted_plain_read(sha)
    if not read or read.get('source_sha256') != sha or not read.get('answer', '').strip():
        return rejected
    source = Path(read['read_receipt'])
    return {'ok': True, 'fix_id': FIX, 'job_id': job['id'], 'attempts': job['attempts'],
            'last_error': reason, 'before_calendar': True, 'original_event': event,
            'original_result': result, 'file_sha': sha, 'message_key': key, 'path': str(path),
            'verified_ocr_sha256': hashlib.sha256(read['answer'].strip().encode()).hexdigest(),
            'read_receipt': {'path': str(source), 'sha256': vision.file_sha256(source)}}
