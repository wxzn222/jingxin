"""Bounded company processes; only the coordinator publishes batch results."""
import json
import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .atomic_cache import write_text

TASK_TIMEOUT = 1800


class BatchReviewError(RuntimeError):
    pass


def load_settings(work_dir):
    path = Path(work_dir) / '运行设置.json'
    data = json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}
    if not isinstance(data, dict) or set(data) - {'company_concurrency'}:
        raise ValueError('运行设置.json 只能包含 company_concurrency')
    workers = data.get('company_concurrency', 8)
    if type(workers) is not int or not 1 <= workers <= 8:
        raise ValueError('运行设置.json 的 company_concurrency 必须是 1 至 8 的整数')
    return {'company_concurrency': workers}


def worker_command():
    if getattr(sys, 'frozen', False):
        return [sys.executable, '--step', 'precheck.company_worker']
    return [sys.executable, '-m', 'precheck.company_worker']


def _run_job(index, job, directory, command, env):
    task_id = uuid.uuid4().hex
    directory = directory / ('%04d-' % (index + 1) + task_id)
    directory.mkdir(parents=True)
    payload = dict(job, task_id=task_id)
    request = directory / 'request.json'
    write_text(request, json.dumps(payload, ensure_ascii=False))
    print('[企业复核开始] %s' % job['company'], flush=True)
    with (directory / '运行日志.txt').open('w', encoding='utf-8') as log:
        result = subprocess.run(
            [*command, str(request)], env=dict(env, XSSJ_TASK_LOG=str(directory / '运行日志.txt')),
            stdout=log, stderr=subprocess.STDOUT,
            timeout=TASK_TIMEOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    if result.returncode:
        raise BatchReviewError('子进程返回码 %s' % result.returncode)
    answer = json.loads((directory / 'result.json').read_text(encoding='utf-8'))
    h, c = answer['handoff'], answer['conclusion']
    if (answer.get('task_id') != task_id or h.get('company_name') != job['company']
            or c.get('company') != job['company']):
        raise BatchReviewError('返回结果与企业任务不一致，已拒绝接收')
    return index, h, c


def iter_reviews(jobs, task_dir, workers=8, command=None, *, failures=None):
    """Yield completed (input_index, handoff, conclusion); raise after any failure.

    The threads only wait on isolated subprocesses. No review/PDF code runs in them.
    """
    if type(workers) is not int or not 1 <= workers <= 8:
        raise ValueError('企业并发数必须是 1 至 8 的整数')
    if not jobs:
        return
    directory = Path(task_dir) / uuid.uuid4().hex
    directory.mkdir(parents=True)
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    app = str(Path(__file__).resolve().parents[1])
    env['PYTHONPATH'] = app + os.pathsep + env.get('PYTHONPATH', '')
    command = worker_command() if command is None else command
    collected = failures if failures is not None else []
    with ThreadPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
        pending = {pool.submit(_run_job, i, job, directory, command, env): i
                   for i, job in enumerate(jobs)}
        for completed, future in enumerate(as_completed(pending), 1):
            index = pending[future]
            try:
                value = future.result()
            except Exception as exc:
                error = ('企业审查超时（本次上限 %s 秒），请单独补审。' % TASK_TIMEOUT
                         if isinstance(exc, subprocess.TimeoutExpired) else
                         '企业审查未完成（%s），请单独补审；详细信息见复核记录。' % type(exc).__name__)
                collected.append({'company': jobs[index]['company'], 'index': index,
                                  'type': type(exc).__name__, 'error': error})
                print('[企业复核失败] %s（%s），其他企业继续' %
                      (jobs[index]['company'], type(exc).__name__), flush=True)
            else:
                print('[企业复核完成] %s（进度 %s/%s）' %
                      (jobs[index]['company'], completed, len(jobs)), flush=True)
                yield value
    if collected:
        write_text(directory / '失败任务.json', json.dumps(collected, ensure_ascii=False, indent=2))
        if failures is None:
            raise BatchReviewError('%s 家企业复核失败；已完成结果保留，本批未完整完成。记录：%s' %
                                   (len(collected), directory))
