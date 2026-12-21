# -*- coding: utf-8 -*-
"""Re-read originals for pending manual checks; decisions remain with review rules."""
import copy
import hashlib
import json
import re
import time

from . import identity, missing_recheck, paths, rules, vision

from . import self_boundary
from .atomic_cache import read_text, write_text

VERSION = 'manual-recheck-v4'
MAX_PAGES = 12
MAX_SECONDS = 180
CALL_TIMEOUT = 45
CHECK_ISSUES = {'SUBJECT_UNRESOLVED', 'SUBJECT_CONFLICT', 'WRONG_MATERIAL_TYPE',
                'UNREADABLE', 'EVIDENCE_EXPIRED', 'DIRECT_EVIDENCE_INVALID', 'NONSTANDARD_EVIDENCE'}


def targets(handoff):
    if not handoff.get('manual_review_required'):
        return []
    if {'ROSTER_MISSING', 'CLUSTER_NAME_SUSPECT'} & set(handoff.get('issues') or []):
        return []
    out = []
    seal = handoff.get('application', {}).get('seal_check') or {}
    for m in handoff.get('materials', []):
        if m.get('waived') or not m.get('page_refs'):
            continue
        reason = sorted(CHECK_ISSUES & set(m.get('issues') or []))
        if (m.get('high_tech') or {}).get('manual'):
            reason.append('high_tech')
        if m.get('material_type') == 'self_assessment' and (not seal.get('checked') or seal.get('status') != 'yes'):
            reason.append('seal')
        mid = m.get('material_type')
        if reason and mid in rules.MATERIALS:
            out.append({'material_id': m.get('material_id'), 'material_type': mid,
                        'reason': ','.join(reason), 'page_refs': copy.deepcopy(m['page_refs'])})
    return out


def validate_answer(raw, company, wanted):
    hit = missing_recheck.validate_answer(raw, company, [t['material_type'] for t in wanted])
    if not hit:
        return None
    # Deterministic guard: a self-assessment/table of contents cannot substitute another document.
    text = identity.normalize_name(hit['evidence_text'])
    mid = hit['material_type']
    if any(x in text[:160] for x in ('材料目录', '附件目录')):
        return None
    if mid != 'self_assessment' and '自评表' in text[:160]:
        return None
    clean = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw.strip()).strip()
    d = json.loads(clean)
    hit['seal'] = d.get('seal') if mid == 'self_assessment' else None
    return hit


def _prompt(company, wanted):
    return (missing_recheck._prompt(company, [t['material_type'] for t in wanted]) +
            '\n本次为待人工事项复核。待核原因：'+json.dumps(wanted, ensure_ascii=False)+
            '。逐字完整转录本页可见文字到 evidence_text，保留标题、企业名、日期、编号及正文。'
            '不得把申报名称抄成图片上的名称。不得从文件名、上下文补字；其他企业名称也不得删除。'
            '不得判断直通资格、批准替代材料或编造有效期。只描述本页原件事实。'
            '目标为自评表时允许自评表原件，其他类型仍不得用自评表或目录充当。'
            '如为自评表，另加 seal 字段 yes/no/unclear；仅本页存在清晰圆形企业公章才写yes；'
            '（盖章）提示字、签字、事务所章或其他材料公章均不算。')


def _candidates(analysed, wanted):
    # Only actual pending material spans; no unrelated enterprise-wide scan.
    out = []
    for a in analysed:
        for p in a['pages']:
            ts = [t for t in wanted if any(r['file_id'] == a['fid'] and p['page'] in r['pages']
                                          for r in t['page_refs'])]
            if ts:
                # Material first/last pages and certificate/name fields get priority.
                score = sum(10 for t in ts for r in t['page_refs'] if r['file_id'] == a['fid']
                            and p['page'] in (min(r['pages']), max(r['pages'])))
                score += 8 * any(k in (p.get('text') or '') for k in ('企业名称', '名称', '发证', '有效期', '证书编号'))
                out.append((score, a, p, ts))
    return sorted(out, key=lambda x: -x[0])


def search(company, analysed, wanted, cfg):
    start = time.monotonic()
    candidates = _candidates(analysed, wanted)
    report = {'status': 'not_found', 'findings': [], 'pages_checked': 0, 'total_pages': len(candidates),
              'errors': [], 'cache_hits': 0, 'budget_exhausted': False}
    cache = paths.CACHE_DIR / 'manual_recheck'
    cache.mkdir(parents=True, exist_ok=True)
    failures = 0
    for _score, a, p, ts in candidates:
        left = MAX_SECONDS - (time.monotonic() - start)
        if report['pages_checked'] >= MAX_PAGES or left < 1:
            report['budget_exhausted'] = True
            break
        ts = [t for t in ts if self_boundary.allowed(a, p['page'], t['material_type'])]
        if not ts:
            continue
        try:
            png = missing_recheck._page_png(a['doc']['path'], p['page'])
            # Page refs excluded: identical page and check reuse the same cache.
            checks = [{'material_type': t['material_type'], 'reason': t['reason']} for t in ts]
            prompt = _prompt(company, checks)
            key = hashlib.sha256(png+(VERSION+prompt+str(cfg['model'])+str(cfg['base_url'])).encode('utf-8')).hexdigest()
            cached = cache / (key+'.json')
            report['pages_checked'] += 1
            raw = None
            if cached.is_file():
                try:
                    raw = json.loads(read_text(cached))['answer']
                    report['cache_hits'] += 1
                except (ValueError, KeyError, OSError):
                    pass
            if raw is None:
                request_cfg = dict(cfg, timeout=min(float(cfg.get('timeout') or CALL_TIMEOUT), CALL_TIMEOUT, left))
                raw = vision._call(request_cfg, png, prompt=prompt)
                clean = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw.strip()).strip()
                parsed = json.loads(clean)
                if not isinstance(parsed, dict) or type(parsed.get('found')) is not bool:
                    raise ValueError('invalid_answer')
                if validate_answer(clean, company, checks):
                    write_text(cached, json.dumps({'answer': clean}, ensure_ascii=False))
            finding = validate_answer(raw, company, checks)
            if finding and self_boundary.allowed(a, p['page'], finding['material_type']):
                finding.update(file_id=a['fid'], file=a['doc']['name'], page=p['page'],
                               original_ocr_text=p.get('text') or '')
                report['findings'].append(finding)
            failures = 0
        except Exception as exc:
            report['errors'].append({'file_id': a['fid'], 'page': p['page'], 'type': type(exc).__name__})
            failures += 1
            if failures >= 3:
                report['status'] = 'unavailable'
                break
    if report['findings']:
        report['status'] = 'partial' if report['errors'] or report['budget_exhausted'] else 'found'
    report['elapsed_seconds'] = round(time.monotonic()-start, 2)
    return report


def recheck(company, analysed, handoff):
    wanted = targets(handoff)
    if not handoff.get('manual_review_required'):
        return None
    report = {'status': 'unavailable', 'findings': [], 'pages_checked': 0, 'total_pages': 0, 'errors': []}
    cfg = vision.config()
    if wanted and cfg.get('enabled'):
        print('[AI人工复核] %s：复核%d项待人工事项' % (company, len(wanted)), flush=True)
        try:
            report = search(company, analysed, wanted, cfg)
        except Exception as exc:
            report['errors'] = [{'type': type(exc).__name__}]
    if not wanted:
        report['reason'] = '无可定位的待人工原件页；名单缺失、主体不明或仍缺件须人工处理'
    report.update(version=VERSION, requested_checks=wanted, original_result=handoff['review_result'],
                  original_manual_review_required=True)
    return report


def apply_findings(analysed, findings):
    result = copy.deepcopy(analysed)
    for hit in findings:
        a = next((a for a in result if a['fid'] == hit['file_id']), None)
        page = hit['page']
        if a is not None and type(page) is int and 1 <= page <= len(a['pages']):
            if not self_boundary.allowed(a, page, hit['material_type']):
                continue
            # Re-read OCR only. Do not discard other pages or overwrite rule decisions.
            a['pages'][page-1]['text'] = hit['evidence_text']
    return result


def seal_override(findings):
    for hit in findings:
        if hit['material_type'] == 'self_assessment' and hit.get('seal') == 'yes':
            return {'ok': True, 'status': 'yes', 'why': 'AI待人工复核：自评表原件本页清晰企业公章',
                    'reason': '', 'source': {'file': hit['file'], 'page': hit['page']}}
    return None
