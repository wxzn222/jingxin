"""One fresh process, one company's materials, one result."""
import json
import os
import sys
from pathlib import Path

from .atomic_cache import write_text


def main():
    try:
        return run()
    except Exception as exc:
        print('企业复核异常：%s：%s；本任务已停止。' %
              (type(exc).__name__, str(exc) or '未提供详细信息'), flush=True)
        return 2


def run():
    from . import review, textract
    request = Path(sys.argv[1])
    job = json.loads(request.read_text(encoding='utf-8'))
    pages_done = 0
    for doc in job['docs']:
        if doc.get('ingest_error'):
            raise RuntimeError('原始压缩包无法读取：' + doc['ingest_error'])
        pages = textract.get_pages(doc['path'])
        if not pages or any(p.get('src') in ('error', 'unsupported', 'none') or p.get('error') for p in pages):
            raise RuntimeError('文件无法读取：' + Path(doc['path']).name)
        pages_done += len(pages)
    if job.get('phase') == 'prebuild':
        h, c = {'company_name': job['company'], 'pages_done': pages_done}, {'company': job['company']}
    else:
        h, c = review.review_company(
            job['company'], job['docs'], job.get('declared'),
            job.get('declared_from', 'unknown'), ip_declared=job.get('ip_declared'),
        )
        import jsonschema
        from . import paths
        schema = json.loads(paths.contract_schema_path().read_text(encoding='utf-8'))
        jsonschema.validate(h, schema)
    value = {'task_id': job['task_id'], 'pid': os.getpid(), 'handoff': h, 'conclusion': c}
    write_text(request.parent / 'result.json', json.dumps(value, ensure_ascii=False))


if __name__ == '__main__':
    sys.exit(main() or 0)
