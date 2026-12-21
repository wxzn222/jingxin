"""One user-facing checklist shared by every report surface."""
from . import rules

COMMON = tuple(mid for mid, _ in rules.BASE_REQUIRED if mid != 'audit_report')
LABELS = {mid: label for mid, label in rules.BASE_REQUIRED}
LABELS['intellectual_property_evidence'] = '知识产权佐证'


def items(handoff):
    if isinstance(handoff.get('material_checklist'), list):
        supplied = {item.get('key'): item for item in handoff['material_checklist'] if isinstance(item, dict)}
    else:
        supplied = {}
    app = handoff.get('application') or {}
    direct = bool(app.get('direct_pass_requested'))
    materials = handoff.get('materials') or []
    out = []
    for mid in COMMON + ('audit_report', 'intellectual_property_evidence'):
        required = mid in COMMON or not direct
        m = next((m for m in materials if m.get('material_type') == mid and m.get('role') == 'primary'), None)
        if not m:
            m = next((m for m in materials if m.get('material_type') == mid), {})
        if not required:
            status, detail = '不要求', '直通企业不要求提供'
        elif m.get('substitute'):
            status, detail = '已提供', m.get('note') or '已提供财务替代材料'
        elif m.get('status') == 'PRESENT_READABLE_MATCHED':
            status, detail = '已提供', '；'.join(m.get('source_files') or []) or '已找到对应材料'
        elif m.get('status') == 'PRESENT_UNREADABLE':
            status, detail = '待人工确认', '请人工查看已有材料的内容'
        elif m.get('status') in ('INVALID', 'PRESENT_READABLE_UNMATCHED'):
            status, detail = '不符合要求', m.get('note') or '请人工核对材料主体及内容'
        else:
            status = '缺失'
            detail = m.get('note') or '未找到对应材料'
        out.append(supplied.get(mid) or {'key': mid, 'label': LABELS[mid], 'required': required,
                                        'status': status, 'detail': detail})
    direct_ok = app.get('direct_pass_review_status') == 'evidence_confirmed'
    direct_materials = [m for m in materials if (m.get('required_reason') or '').startswith('直通条件佐证')]
    if direct:
        if direct_ok:
            status, detail = '已提供', '；'.join(m.get('material_name', '') for m in direct_materials
                                           if m.get('status') == 'PRESENT_READABLE_MATCHED') or '已确认直通佐证'
        else:
            status = '缺失'
            detail = '尚未确认符合申报条件的直通佐证，请核对已有材料'
    else:
        status, detail = '不要求', '非直通企业不要求提供'
    out.insert(5, supplied.get('direct_evidence') or
               {'key': 'direct_evidence', 'label': '直通佐证', 'required': direct,
                'status': status, 'detail': detail})
    return out


def summary(handoff):
    return '；'.join('%s：%s%s' % (x['label'], x['status'],
                                 '（%s）' % x['detail'] if x['status'] != '已提供' else '')
                    for x in items(handoff))


def ip_status(handoff):
    app = handoff.get('application') or {}
    if app.get('direct_pass_requested'):
        return '不要求（直通）'
    if app.get('declared_from') == 'unknown':
        return '待确认（无名单）'
    ip = next((m for m in handoff.get('materials') or []
               if m.get('material_type') == 'intellectual_property_evidence'
               and m.get('evidence_confirmed')), None)
    return '已确认佐证' if ip else '未确认佐证'
