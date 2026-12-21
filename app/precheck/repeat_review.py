"""Reuse a completed review only when the complete batch and review logic match."""

import csv
import hashlib
import json
from pathlib import Path

VERSION = 'repeat-review-v6-required-routes'
INDEX = 'completed_reviews.json'


def batch_fingerprint(inbox, rules_version, converter_version, model_version):
    root = Path(inbox)
    digest = hashlib.sha256()
    digest.update(json.dumps([VERSION, rules_version, converter_version, model_version],
                             ensure_ascii=False).encode('utf-8'))
    for path in sorted(p for p in root.rglob('*') if p.is_file() and not p.name.endswith('.part')):
        digest.update(path.relative_to(root).as_posix().encode('utf-8'))
        digest.update(b'\0')
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        digest.update(b'\0')
    return digest.hexdigest()


def lookup(cache_dir, key, output_dir):
    try:
        entries = json.loads((Path(cache_dir) / INDEX).read_text(encoding='utf-8'))
        name = entries.get(key)
        root = Path(output_dir) / name
        if root.parent.resolve() != Path(output_dir).resolve():
            return None
        if ((root / '看板.html').is_file() and (root / '汇总表.xlsx').is_file()
                and (root / '证据页' / 'index.html').is_file()
                and (root / '数据包（给打分端）' / 'handoff' / '_all.json').is_file()):
            handoffs = json.loads((root / '数据包（给打分端）/handoff/_all.json').read_text(encoding='utf-8'))
            if any(w.get('status') in ('partial', 'failed') for h in handoffs
                   for w in h.get('conversion_warnings', [])):
                return None  # Retry conversion next run; OCR content caches still apply.
            with (root / '数据包（给打分端）/汇总表.csv').open(encoding='utf-8-sig', newline='') as f:
                if '企业注册地' not in (csv.DictReader(f).fieldnames or []):
                    return None
            return root
    except (OSError, ValueError, TypeError):
        pass
    return None


def save(cache_dir, key, run_root):
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    index = cache_dir / INDEX
    try:
        entries = json.loads(index.read_text(encoding='utf-8'))
        if not isinstance(entries, dict):
            entries = {}
    except (OSError, ValueError, TypeError):
        entries = {}
    entries[key] = Path(run_root).name
    temporary = index.with_suffix('.tmp')
    temporary.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding='utf-8')
    temporary.replace(index)
