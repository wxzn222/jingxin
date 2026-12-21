"""Persist batch inputs and per-company attempts, outside the formal handoff."""
import copy
import hashlib
import json
from datetime import datetime
from pathlib import Path

from .atomic_cache import write_text

STATE_NAME = '批次状态.json'


def state_path(root):
    return Path(root) / '数据包（给打分端）' / STATE_NAME


def fingerprint(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def create(root, jobs, roster):
    state = {'version': 1, 'created_at': datetime.now().astimezone().isoformat(),
             'jobs': copy.deepcopy(jobs), 'roster': copy.deepcopy(roster),
             'companies': {j['company']: {'status': 'pending', 'attempts': []} for j in jobs}}
    for job in state['jobs']:
        stamps = {}
        for doc in job['docs']:
            for key in ('path', 'original_path', 'source_archive_path'):
                if doc.get(key):
                    path = doc[key]
                    try:
                        stamps[path] = fingerprint(path)
                    except OSError:
                        stamps[path] = None
        job['source_fingerprints'] = stamps
    save(root, state)
    return state


def refresh_sources(job):
    """Accept current bytes for this failed company's saved source paths."""
    stamps = {}
    for doc in job.get('docs', []):
        for key in ('path', 'original_path', 'source_archive_path'):
            path = doc.get(key)
            if path:
                try:
                    stamps[path] = fingerprint(path)
                except OSError:
                    stamps[path] = None
    job['source_fingerprints'] = stamps
    return stamps


def load(root):
    path = state_path(root)
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


def save(root, state):
    state['updated_at'] = datetime.now().astimezone().isoformat()
    state['batch_status'] = status(state)
    write_text(state_path(root), json.dumps(state, ensure_ascii=False, indent=2))


def finish(state, company, error=None, error_type=None):
    item = state['companies'][company]
    attempt = {'finished_at': datetime.now().astimezone().isoformat(),
               'status': 'failed' if error else 'completed'}
    if error:
        attempt.update(error=error, error_type=error_type or 'CompanyError')
    item.setdefault('attempts', []).append(attempt)
    item.update(status=attempt['status'], error=error or '', error_type=error_type or '')


def status(state):
    items = list(state['companies'].values())
    completed = sum(i['status'] == 'completed' for i in items)
    if items and completed == len(items):
        return '审查完成'
    return '部分完成' if completed else '审查未完成'


def retry_jobs(state, only=None):
    return [j for j in state['jobs'] if state['companies'][j['company']]['status'] != 'completed'
            and (not only or j['company'] in only)]


def verify_sources(job):
    for path, expected in job.get('source_fingerprints', {}).items():
        try:
            current = fingerprint(path)
        except OSError:
            return '原批次材料已不可读取，请恢复原材料后补审。'
        if expected is not None and current != expected:
            return '原批次材料已发生变化，请恢复原材料或作为新批次审查，避免混用结果。'
    return ''


def failure_handoff(state, company):
    item = state['companies'][company]
    job = next(j for j in state['jobs'] if j['company'] == company)
    file_index = {f'FILE-{i + 1:03d}': dict(d) for i, d in enumerate(job['docs'])}
    return {'company_name': company, 'review_result': 'INCOMPLETE',
            'reviewed_at': state.get('updated_at'), 'materials': [],
            'application': {'direct_pass_requested': bool(job.get('declared')),
                            'direct_pass_conditions': job.get('declared') or []},
            'provenance': {'file_index': file_index},
            '_incomplete_reason': item.get('error') or '该企业尚未完成审查，请单独补审。'}


def report_handoffs(root, state, successes):
    by_name = {h['company_name']: h for h in successes}
    return [by_name[j['company']] if state['companies'][j['company']]['status'] == 'completed'
            and j['company'] in by_name else failure_handoff(state, j['company'])
            for j in state['jobs']]
