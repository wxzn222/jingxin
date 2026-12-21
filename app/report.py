# -*- coding: utf-8 -*-
"""出结果（第 4 步）：把交接包渲染成领导能看的三件套。

  A  看板.html          一页纸，一眼看完（谁形式审查通过、谁退回、哪些要人工看）
  B  汇总表.xlsx        能转发、能存档、能排序筛选
  C  证据页/<企业>.html 点「看原件」直接跳到 PDF 那一页

三件套读取「数据包（给打分端）/handoff/*.json」，企业注册地另从本批名单读取。
不重新识别材料，也不改任何结论。
所以「跑一遍审查 → 换台电脑只重出报表」也行。

每条结论都带：审查时间 + 受理编号 + 规则版本号。
「待人工确认」单独成列、单独成表，绝不混进形式审查通过结论里。
"""

import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from precheck import paths, docx_preview, batch_state
from precheck import checklist
from precheck import rules
from precheck import vision
from precheck.review import conversion_requires_manual, direct_source_label, NOTICE_FORM_NOTE, WAIVED_CN, WORD_INCOMPLETE_HINT

# 自评表盖章（视觉模型判读）：说法唯一来源在 precheck/vision.py 的 SEAL_CN，
# 这里只补两个「没读到」的说法，避免两处各写一套中文。
SEAL_CN = dict(vision.SEAL_CN)
SEAL_CN["unknown"] = "未识别（待人工确认）"
SEAL_CN[""] = "未识别（待人工确认）"

ISSUE_CN = {
    "MISSING_REQUIRED": "必备材料缺失",
    "UNREADABLE": "请人工查看已有材料，确认企业名称、日期、编号和关键正文是否能读清",
    "SUBJECT_UNRESOLVED": "请人工查看材料上的企业名称和统一社会信用代码，确认是否属于本企业",
    "SUBJECT_CONFLICT": "请人工核对材料上的企业名称和统一社会信用代码是否与本企业一致",
    "WRONG_MATERIAL_TYPE": "请人工查看材料正文，确认材料内容是否与材料名称相符；文件名与内容可能不一致",
    "KEY_FIELD_MISSING": "关键字段缺失（格式不规范）",
    "NONSTANDARD_EVIDENCE": "非标材料（需打分端专项确认）",
    "MISSING_DIRECT_PASS_EVIDENCE": "申报了直通条件，但没交对应佐证材料",
    "DIRECT_EVIDENCE_INVALID": "直通佐证无效（公告/公示没写本企业证书编号）",
    "EVIDENCE_EXPIRED": "请人工查看证书上的发证日期和有效期，确认是否仍在有效期内",
    "SELF_DECLARE_UNREADABLE": "自评表勾选栏读不准（已停用，不再产生）",
    "INTELLECTUAL_PROPERTY_NOT_FOUND": "未识别到知识产权佐证",
    "CLUSTER_NAME_SUSPECT": "材料归类存疑：材料里找不到可用的企业名称",
    "ROSTER_MISSING": "未找到可用的企业名单 Excel，无法判定直通申报（退回补名单）",
}

STATUS_CN = {
    "PRESENT_READABLE_MATCHED": "齐全",
    "PRESENT_READABLE_UNMATCHED": "存在·主体存疑",
    "PRESENT_UNREADABLE": "存在·请人工查看",
    "MISSING": "缺失",
    "INVALID": "无效",
}

RESULT_CN = {"PASS_FORMAL": "形式审查通过", "RETURN_CORRECTION": "退回补正", "INCOMPLETE": "审查未完成"}
RESULT_MARK = {"PASS_FORMAL": "✓", "RETURN_CORRECTION": "✗"}
DASH = '<span class="muted">—</span>'

MANUAL_SUBJECT = {"POSSIBLE_ALIAS", "POSSIBLE_TRANSFER", "NEEDS_REVIEW", "OTHER_ENTITY"}
COND_CN = {
    "tech_award": "获得科技奖励",
    "high_tech_enterprise": "高新技术企业资质",
    "provincial_rd_institution": "省级以上研发机构",
    "equity_financing": "合格机构股权融资",
}


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""))


def _same_name(a, b) -> bool:
    """两个企业名是否同一个（忽略全半角括号、空格、行政区划写法差异）。"""
    norm = lambda s: "".join(ch for ch in str(s or "") if ch not in " \u3000()（）")
    return bool(norm(a)) and norm(a) == norm(b)


def identity_line(ident: dict) -> str:
    """证据页头部的“企业主体识别”一句话。

    更名企业（申报名称与营业执照现用名不同）要写清楚：执照上那个名字是变更后
    的名称，不是“曾用名”；真正的曾用名是另一栏。真实样本：大冶纳森德瑞科技
    有限公司 → 营业执照现用名 武汉森德瑞科技有限公司。
    """
    ident = ident or {}
    declared = ident.get("declared_name") or ident.get("name") or "—"
    license_name = ident.get("name_from_license") or ""
    renamed = bool(license_name) and not _same_name(license_name, declared)
    parts = [f"申报名称：{esc(declared)}"]
    if license_name:
        parts.append(f"执照上的名称：{esc(license_name)}"
                     + ("（企业已更名，见《名称变更登记通知书》，两者为同一企业）" if renamed else ""))
    else:
        parts.append("执照上的名称：未读到")
    former = [a for a in (ident.get("aliases") or []) if not _same_name(a, license_name or declared)]
    if former:
        parts.append("曾用名：" + esc("、".join(former)))
    # 2026-11-01 定：统一社会信用代码不在结论单/看板/证据页展示（只进交接包底稿）。
    parts.append(f"主体识别置信度：{esc(ident.get('identity_confidence'))}")
    return "　".join(parts)


def pages_of(m: dict) -> list:
    out = []
    for pr in m.get("page_refs") or []:
        out.extend(pr.get("pages") or [])
    return sorted(set(out))


def page_span(m: dict) -> str:
    ps = pages_of(m)
    if not ps:
        return ""
    return f"第{ps[0]}页" if ps[0] == ps[-1] else f"第{ps[0]}-{ps[-1]}页"


_PREVIEW_RESULTS = {}


def _preview_once(source):
    """One attempt per immutable file during this report, including failures."""
    source = Path(source)
    stat = source.stat()
    cache = paths.CACHE_DIR / 'docx_previews'
    key = (str(source.resolve()), stat.st_size, stat.st_mtime_ns, str(cache))
    if key not in _PREVIEW_RESULTS:
        try:
            _PREVIEW_RESULTS[key] = docx_preview.create(source, cache)
        except Exception:
            _PREVIEW_RESULTS[key] = None
    result = _PREVIEW_RESULTS[key]
    if result is None:
        raise ValueError('preview_unavailable')
    return result


def file_ref(h: dict, file_id: str, page: int | None = None) -> str:
    """把 file_id 换成本机可点的 file:/// 链接，带页码锚点。"""
    info = (h.get("provenance") or {}).get("file_index", {}).get(file_id)
    if not info:
        return ""
    try:
        source = Path(info["path"])
        if source.suffix.lower() in ('.docx', '.doc'):
            try:
                preview = _preview_once(source)
                return Path(preview['path']).resolve().as_uri()
            except Exception:
                return source.resolve().as_uri()
        uri = source.as_uri()
    except Exception:
        return ""
    if page:
        uri += f"#page={page}"
    return uri


def original_ref(h: dict, file_id: str) -> str:
    info = (h.get('provenance') or {}).get('file_index', {}).get(file_id) or {}
    try:
        original = info.get('original_path') or (info.get('path') if Path(info.get('path') or '').suffix.lower() == '.docx' else '')
        return Path(original).resolve().as_uri() if original else ''
    except (OSError, ValueError):
        return ''


def first_source_ref(h, m):
    fid = next(iter(m.get('file_ids') or []), '')
    pages = next((pr.get('pages') or [] for pr in m.get('page_refs') or [] if pr.get('file_id') == fid), [])
    return file_ref(h, fid, next(iter(pages), None))


def _items_where(m):
    return {
        "material": m.get("material_name") or "未识别",
        "status": STATUS_CN.get(m.get("status"), m.get("status")),
        "files": [Path(f).name for f in (m.get("source_files") or [])],
        "where": page_span(m),
        "file_ids": m.get("file_ids") or [],
        "page_refs": m.get("page_refs") or [],
    }


def _expiry_is_only_high_tech_issue(m: dict) -> bool:
    """识别高企专项栏已完整说明的单纯过期问题，保留其他独立疑点。"""
    ht = m.get('high_tech') or {}
    issues = set(m.get('issues') or []) | set(ht.get('issues') or [])
    return bool(
        m.get('material_type') == 'high_tech_certificate'
        and m.get('status') == 'PRESENT_READABLE_MATCHED'
        and m.get('subject_status') not in MANUAL_SUBJECT
        and m.get('body_content_verified')
        and ht.get('has_certificate')
        and ht.get('name_matched') is True
        and ht.get('manual')
        and not ht.get('invalid')
        and ht.get('validity') == 'expired'
        and ht.get('expiry')
        and issues == {'EVIDENCE_EXPIRED'}
    )


def manual_items(h: dict) -> list:
    """「待人工确认」：形式审查不敢下结论的地方，逐条写清为什么不确定。

    只收两类：主体存疑（更名/关联/转让/无法判定）、材料内容与文件名对不上（疑似放错）。
    关键字段缺失这类格式问题另列为「格式提示」，避免把信号冲淡。
    """
    out = []
    app = h.get('application') or {}
    direct_pending = app.get('direct_pass_review_status') == 'pending_manual'
    direct_conditions = app.get('direct_pass_conditions') or []
    materials = h.get('materials') or []
    direct_materials = [m for m in materials
                        if (m.get('required_reason') or '').startswith('直通条件佐证')]
    # 高企证书已过期且它是本次唯一申报的直通条件时，过期详情已显示在
    # “高企佐证”列。不要再把同一原因作为审计报告占位项、证书说明和
    # 直通状态各计一条人工事项。其他独立疑点仍照常保留。
    direct_expiry_shown = (
        direct_pending
        and direct_conditions == ['high_tech_enterprise']
        and bool(direct_materials)
        and all(_expiry_is_only_high_tech_issue(m) for m in direct_materials)
    )
    original_review = h.get('ai_return_recheck')
    if original_review is not None and not original_review.get('complete'):
        original_result = original_review.get('original_result') or h.get('review_result')
        if original_result == 'RETURN_CORRECTION':
            original_note = '部分退回原因尚未完成核对，请人工查看已有材料；当前按原结论保留退回补正'
        else:
            original_note = '部分材料尚未完成核对，请人工查看已有材料；当前标记为待人工确认，不改变当前形式审查结论'
        out.append({'material': '退回原因原件复核', 'status': '未完成', 'files': [],
                    'where': '', 'file_ids': [], 'reasons': [original_note]})
    for m in materials:
        if m.get("waived"):
            continue
        reasons = []
        if m.get("subject_status") in MANUAL_SUBJECT:
            reasons.append(m.get("subject_note") or ISSUE_CN["SUBJECT_UNRESOLVED"])
        if "WRONG_MATERIAL_TYPE" in (m.get("issues") or []):
            reasons.append(m.get("note") or ISSUE_CN["WRONG_MATERIAL_TYPE"])
        note = m.get("note") or ""
        if direct_expiry_shown and m.get('material_type') == 'audit_report':
            # 这是因直通尚待核验写入的占位说明，审计报告本身无需核验。
            if (m.get('required_reason') or '').startswith('直通申报待核'):
                note = ''
        if (direct_expiry_shown
                and _expiry_is_only_high_tech_issue(m)):
            # 过期日期及人工确认提示已经由 ht_items() 展示。
            note = ''
        # 知识产权的说明（「已识别 N 份」/「自评填报 N 项」）不是「不确定」，
        # 不进待人工确认；它有自己的专节和汇总列。
        if m.get("material_type") == "intellectual_property_evidence":
            note = ""
        # 「以认定/备案公告名单为依据（非证书原件）；打分端如需证书原件，请要求企业补交」
        # 只是告诉打分端「看的是公告不是证书」，不是一个「不确定」。
        # 带证书编号的备案公告本来就算有效佐证（`已定下来的事.md` 第 10 条），
        # 所以这种纯说明不进「待人工确认」，否则会把已经判清楚的放行案例拖进人工。
        if note == NOTICE_FORM_NOTE:
            note = ""
        if m.get('substitute') and m.get('material_type') == 'audit_report':
            note = ''  # 财务替代事实记录不单独形成待人工确认项。
        if note and note not in reasons:
            reasons.append(note)
        if reasons:
            item = _items_where(m)
            item["reasons"] = list(dict.fromkeys([r for r in reasons if r]))
            out.append(item)

    # 自评表盖章：没盖章 / 看不清 / 没识别出来 → 进「待人工确认」（不阻断放行）。
    # 旧交接包里没有 seal_check 这个字段，这里就当没查过，不硬塞一条。
    seal = (h.get("application") or {}).get("seal_check")
    # 只有「没盖章 / 看不清 / 没识别出来」才转人工；明确判到有公章的，不进这一栏。
    if seal and (seal.get("status") or "unknown") != "yes":
        _st = seal.get("status") or "unknown"
        if _st == "no":
            _why = "自评表未见企业公章（视觉模型看自评表封面/末页，没看到清晰的圆形公章），需人工确认"
        elif _st == "unclear":
            _why = "自评表盖章看不清（视觉模型判读：印章不清晰），需人工确认"
        else:
            _why = "自评表盖章没能识别：%s（需人工确认）" % (seal.get("note") or "模型不可用")
        out.append({
            "material": "自评表（盖章）",
            "status": SEAL_CN.get(_st, SEAL_CN[""]),
            "files": [seal.get("file")] if seal.get("file") else [],
            "where": ("第%s页" % seal["page"]) if seal.get("page") else "",
            "file_ids": [seal.get("file_id")] if seal.get("file_id") else [],
            "reasons": [_why],
        })

    # 名单缺失：无法判定直通申报，退回补名单；单独列一条，不让页面上只看到“退回”没有原因。
    if "ROSTER_MISSING" in (h.get("issues") or []):
        out.append({
            "material": "企业名单 Excel",
            "status": "缺失",
            "files": [],
            "where": "",
            "file_ids": [],
            "reasons": [ISSUE_CN["ROSTER_MISSING"]],
        })

    # 旧交接包的附件免核仍保留提示，新规则已直接核验附件来源。
    _app = app
    if _app.get("audit_report_waived_from") == "attachment" and not _app.get('direct_pass_source'):
        _wm = next((m for m in (h.get("materials") or []) if m.get("waived")), None)
        out.append({
            "material": "《审计报告》（免于核验）",
            "status": WAIVED_CN,
            "files": [Path(f).name for f in ((_wm or {}).get("source_files") or [])],
            "where": "",
            "file_ids": list((_wm or {}).get("file_ids") or []),
            "reasons": [_app.get("audit_report_waive_note") or WAIVED_CN],
        })
    if direct_pending and not direct_expiry_shown:
        out.append({'material':'直通申报佐证','status':'待核实','files':[], 'file_ids':[], 'page_refs':[], 'where':'',
                    'reasons':['直通材料尚未确认；保留直通申报，复核后仍有疑点转人工，不进入评分流程']})
    for warning in h.get('boundary_warnings') or []:
        out.append({'material':'自评表范围', 'status':'待人工确认',
                    'files':[warning['file']], 'file_ids':[warning['file_id']],
                    'page_refs':[{'file_id':warning['file_id'], 'pages':warning['pending_pages']}],
                    'where':'第' + ','.join(map(str, warning['pending_pages'])) + '页',
                    'reasons':['请人工查看已有材料，确认自评表从哪一页开始、在哪一页结束；边界确认前相关页面不能作为其他材料']})
    for warning in h.get('conversion_warnings') or []:
        if warning.get('requires_manual') is False:
            continue
        out.append({'material':'Word 文件读取', 'status':'待人工确认',
                    'files':[Path(warning['original_path']).name],
                    'file_ids':[fid for fid, info in ((h.get('provenance') or {}).get('file_index') or {}).items()
                                if info.get('original_path') == warning['original_path']
                                or info.get('path') == warning['original_path']],
                    'page_refs':[], 'where':'',
                    'reasons':[WORD_INCOMPLETE_HINT]})
    return out


def format_items(h: dict) -> list:
    """「格式提示」：关键字段没填/读不到，不阻断放行，但回退补正时可以一并告知企业。

    只在「退回补正」的企业上出（2026-10-09 定）：放行的企业页面、看板、汇总表都不再显示这一栏。
    理由两条：① 这类提示**不阻断放行**，挂在放行页上纯是噪声；
    ② 扫描件上「没读到」不等于「没填」—— 真实样本：湖北佰晟自评表第 1 页明明写着
    「自评时间 2026 年 1 月 30 日」，红章压着数字，OCR 没读出来，却报了一条「关键字段缺失」。
    交接包里的 `KEY_FIELD_MISSING` 照旧保留，打分端要看仍有（见接口契约，只增不改不删）。
    """
    if h.get("review_result") == "PASS_FORMAL":
        return []
    out = []
    for m in h.get("materials") or []:
        if "KEY_FIELD_MISSING" in (m.get("issues") or []):
            item = _items_where(m)
            item["reasons"] = [ISSUE_CN["KEY_FIELD_MISSING"]]
            out.append(item)
    return out


def missing_items(h: dict) -> list:
    out = []
    original_review = h.get('ai_return_recheck') or {}
    recheck = h.get('ai_missing_recheck') or {}
    unresolved = set(recheck.get('unresolved_types') or [])
    for m in h.get("materials") or []:
        if (conversion_requires_manual(h) or h.get('boundary_warnings')) and m.get('status') == 'MISSING':
            continue
        if (m.get("required") and m.get("status") != "PRESENT_READABLE_MATCHED"
                and not m.get("substitute") and not m.get("waived")):
            label = m.get("material_name")
            if m.get("required_reason") and m["required_reason"] != "必备基础材料":
                label = f"{label}（{m['required_reason'].replace('直通条件佐证：', '直通·')}）"
            why = STATUS_CN.get(m.get("status"), m.get("status"))
            if original_review:
                why += '；原件复核%s，已查看 %s/%s 页' % (
                    '已完成' if original_review.get('complete') else '未完成，需人工确认',
                    original_review.get('pages_checked', 0), original_review.get('total_pages', 0))
            if m.get('material_type') in unresolved:
                why += '；图片复核已查看候选 %s/%s 页，未定位独立原件' % (
                    recheck.get('pages_checked', 0), recheck.get('total_pages', 0))
            out.append({"label": label,
                        "why": why,
                        "file_ids": m.get('file_ids') or [],
                        "page_refs": m.get('page_refs') or [],
                        "issues": [ISSUE_CN.get(i, i) for i in (m.get("issues") or [])]})
    if "ROSTER_MISSING" in (h.get("issues") or []):
        out.append({"label": "企业名单 Excel",
                    "why": "未提供或读不出企业名称列，无法判定直通申报",
                    "issues": [ISSUE_CN["ROSTER_MISSING"]]})
    return out


def ht_items(h: dict) -> list:
    """高企佐证的专项认定结果（有效期 / 企业名称 / 备案公告须带编号）。

    只摆事实：证书编号、材料上写的企业名、发证日期、有效期到哪天、是否过期。
    资格成不成立、能不能走直通，由人工/打分端定。
    """
    out = []
    for m in h.get("materials") or []:
        ht = m.get("high_tech")
        if not ht:
            continue
        if ht.get("has_certificate"):
            form = "证书"
        elif ht.get("notice_like"):
            form = "备案公告/名单"
        else:
            form = "其他"
        nums = ht.get("gr_numbers") or []
        if ht.get("invalid"):
            verdict = "❌ 佐证无效（页面读不到证书编号）"
        elif ht.get("validity") == "expired":
            verdict = "⚠️ 已过有效期（%s），资格需人工确认" % (ht.get("expiry") or "")
        elif ht.get("validity") == "valid":
            verdict = "有效期至 %s" % (ht.get("expiry") or "")
            if ht.get("expiry_source") == "issue_date":
                verdict += "（按发证日期 + 3 年）"
        elif ht.get("notice_like") and not ht.get("has_certificate"):
            verdict = "公告/名单未载明有效期"
        elif ht.get("expiry_source") == "none" and ht.get("issue_date"):
            verdict = "⚠️ 材料上未印有效期（转人工）"
        else:
            verdict = "⚠️ 有效期读不到（转人工）"
        if ht.get("name_matched") is False:
            verdict += "；材料上未见本企业名"
        out.append({
            "material": m.get("material_name"),
            "form": form,
            "number": nums[0] if nums else "",
            "number_n": len(nums),
            "cert_names": ht.get("cert_names") or [],
            "issue_date": ht.get("issue_date"),
            "expiry": ht.get("expiry"),
            "expiry_source": ht.get("expiry_source"),
            "validity": ht.get("validity"),
            "verdict": verdict,
            "note": ht.get("note"),
            "where": page_span(m),
            "file_ids": m.get("file_ids") or [],
        })
    return out


def nonstandard_items(h: dict) -> list:
    return [{"material": m.get("material_name"), "reason": m.get("nonstandard_reason"),
             "file_ids": m.get("file_ids") or [], "page_refs": m.get("page_refs") or [],
             "files": [Path(f).name for f in (m.get("source_files") or [])], "where": page_span(m)}
            for m in h.get("materials") or [] if m.get("nonstandard")]


def c8a_note(h: dict):
    """C8-a：申报了直通但没有任何一项干净佐证；返回统一补正说明。"""
    app = h.get("application") or {}
    conds = app.get("direct_pass_conditions") or []
    if h.get("review_result") != "RETURN_CORRECTION" or not conds:
        return None
    sts = app.get("direct_pass_evidence_status") or {}
    if any(sts.get(c) == "PRESENT_READABLE_MATCHED" for c in conds):
        return None
    return rules.C8A_NOTE


def summary_row(h: dict) -> dict:
    app = h.get("application") or {}
    conds = [COND_CN.get(c, c) for c in (app.get("direct_pass_conditions") or [])]
    miss = missing_items(h)
    man = manual_items(h)
    non = nonstandard_items(h)
    fmt = format_items(h)
    ht = ht_items(h)
    material_checklist = checklist.items(h)
    required_material_count = sum(1 for item in material_checklist if item.get("required"))
    material_checklist_text = checklist.summary(h)
    seal = (h.get("application") or {}).get("seal_check") or {}
    files = list((h.get("provenance") or {}).get("file_index", {}).keys())
    ip_rows = [m for m in (h.get("materials") or [])
               if m.get("material_type") == "intellectual_property_evidence"]
    app0 = h.get("application") or {}
    ip_cell = checklist.ip_status(h)
    miss_text = "；".join(f"{m['label']}（{m['why']}）" for m in miss)
    _c8a = c8a_note(h)
    if _c8a:
        miss_text = "直通申报待核实：" + _c8a + (("；" + miss_text) if miss_text else "")
    incomplete = h.get('review_result') == 'INCOMPLETE'
    return {
        "企业名称": h.get("company_name"),
        "企业注册地": h.get('_registration_place', '未匹配到名单'),
        "受理编号": h.get("submission_id"),
        "结论": ("待人工确认" if (conversion_requires_manual(h) or h.get('boundary_warnings')) and h.get('review_result') == 'PASS_FORMAL'
               else RESULT_CN.get(h.get("review_result"), h.get("review_result"))),
        "是否申请直通": ("是" if app.get("direct_pass_requested") else "否"),
        "直通判定来源": direct_source_label(app),
        "申报的直通条件": "、".join(conds),
        "缺失/不可用": h.get('_incomplete_reason', '') if incomplete else miss_text,
        "待人工确认条数": len(man),
        "待人工确认原因": "；".join(f"{m['material']}：{'／'.join(m['reasons'])}" for m in man),
        "格式提示条数": len(fmt),
        "高企佐证": "；".join("%s：%s" % (x["material"], x["verdict"]) for x in ht),
        "自评表盖章": (SEAL_CN.get(seal.get("status") or "", SEAL_CN[""]) if seal else "—"),
        "知识产权": '尚未审查' if incomplete else ip_cell,
        "必备材料项数": '' if incomplete else required_material_count,
        "必备材料核对": '审查未完成，尚不能判断材料是否齐全' if incomplete else material_checklist_text,
        "非标材料条数": len(non),
        "材料份数": len(files),
        "审查时间": h.get("reviewed_at"),
        "规则版本号": h.get("rule_version"),
        "_h": h,
        "_miss": miss,
        "_man": man,
        "_non": non,
        "_fmt": fmt,
        "_ht": ht,
        "_seal": seal,
    }


# ---------------------------------------------------------------- 小工具
def _uri(h, fid, page=None):
    return file_ref(h, fid, page)


def _docx_view_links(info):
    source = Path(info['path'])
    original = source.resolve().as_uri()
    try:
        preview = _preview_once(source)
        uri = Path(preview['path']).resolve().as_uri()
        reflow = preview.get('engine') not in ('word', 'libreoffice')
        label = source.name + ('（查看PDF·重排预览）' if reflow else '（查看PDF）')
        title = '重排阅读预览，页码与Word可能不同' if reflow else '由Word原件导出的PDF，原件同时保留'
        parts = ['<a class="openfile" href="%s" target="_blank" title="%s">📄 %s</a>' % (esc(uri), esc(title), esc(label))]
        if preview['status'] == 'partial':
            parts.append('<span class="note">%s</span>' % esc(WORD_INCOMPLETE_HINT))
    except Exception:
        parts = ['<span class="note">%s</span>' % esc(WORD_INCOMPLETE_HINT)]
    parts.append('<a class="openfile" href="%s" target="_blank" title="打开Word原文件">打开Word原文件：%s</a>' % (esc(original), esc(source.name)))
    return '　'.join(parts)


def _where_links(h, m) -> str:
    """把一条材料的原件位置渲染成可点的链接。"""
    parts = []
    for fid in m.get("file_ids") or []:
        pr = next((p for p in (m.get("page_refs") or []) if p.get("file_id") == fid), None)
        info = ((h.get("provenance") or {}).get("file_index", {}).get(fid) or {})
        if Path(info.get('path') or '').suffix.lower() in ('.docx', '.doc'):
            parts.append(_docx_view_links(info))
            continue
        name = (Path(info['original_path']).name + '（审查PDF）'
                if info.get('original_path') else Path(info.get('path') or '').name)
        pages = sorted(set((pr or {}).get("pages") or []))
        span = (f"第{pages[0]}页" if pages[0] == pages[-1] else f"第{pages[0]}-{pages[-1]}页") if pages else ''
        uri = _uri(h, fid, pages[0] if pages else None)
        if not uri:
            continue
        parts.append(f'<a class="openfile" href="{esc(uri)}" target="_blank" '
                     f'title="打开原件：{esc(name)} {esc(span)}">📄 {esc(name)} {esc(span)}</a>')
        original = original_ref(h, fid)
        if original:
            original_name = Path((h.get('provenance') or {}).get('file_index', {}).get(fid)['original_path']).name
            parts.append(f'<a class="openfile" href="{esc(original)}" target="_blank" '
                         f'title="下载Word原件">下载Word原件：{esc(original_name)}（原DOCX）</a>')
    return "　".join(parts) or '<span class="muted">—</span>'


def _manual_where_links(h, m) -> str:
    """待人工确认条目的来源文件：与「必备基础材料」同款，点开直达原件那一页。"""
    ids = [x for x in (m.get("file_ids") or []) if x]
    if not ids:
        index = (h.get('provenance') or {}).get('file_index') or {}
        for name in m.get('files') or []:
            matches = [fid for fid, info in index.items()
                       if Path(info.get('path') or '').name == Path(name).name
                       or Path(info.get('original_path') or '').name == Path(name).name]
            if len(matches) == 1: ids.append(matches[0])
    refs = {}
    for p in (m.get("page_refs") or []):
        fid = p.get("file_id")
        if fid:
            refs[fid] = sorted(set(p.get("pages") or []))
    fallback_pages = []
    if len(ids) == 1 and not refs:
        mm = re.search(r"第\s*(\d+)", str(m.get("where") or ""))
        if mm:
            fallback_pages = [int(mm.group(1))]
    names = m.get("files") or []
    parts = []
    for i, fid in enumerate(ids):
        info = ((h.get("provenance") or {}).get("file_index", {}) or {}).get(fid) or {}
        if Path(info.get('path') or '').suffix.lower() in ('.docx', '.doc'):
            parts.append(_docx_view_links(info))
            continue
        name = Path(info.get("path") or "").name
        if not name and i < len(names):
            name = str(names[i] or "")
        pages = refs.get(fid) or fallback_pages
        span = ""
        if pages:
            span = "第%d页" % pages[0] if pages[0] == pages[-1] else "第%d-%d页" % (pages[0], pages[-1])
        uri = file_ref(h, fid, pages[0] if pages else None)
        if not name or not uri:
            continue
        tip = "打开原件：" + name + ((" " + span) if span else "")
        label = "📄 " + name + ((" " + span) if span else "")
        parts.append('<a class="openfile" href="%s" target="_blank" title="%s">%s</a>'
                     % (esc(uri), esc(tip), esc(label)))
        original = original_ref(h, fid)
        if original:
            original_name = Path(info['original_path']).name
            parts.append('<a class="openfile" href="%s" target="_blank" title="下载Word原件">下载Word原件：%s（原DOCX）</a>'
                         % (esc(original), esc(original_name)))
    if parts:
        return "　".join(parts)
    text = "；".join(str(x) for x in names if x)
    if text:
        return esc(text) + ((" " + esc(m.get("where"))) if m.get("where") else "")
    return '<span class="muted">—</span>'


def _seal_html(h: dict, seal: dict) -> str:
    """自评表盖章那一格：结果标签本身就是链接，点一下直接跳到自评表那一页。

    有公章＝绿标签；未见公章＝红标签；看不清 / 没识别出来＝黄标签（内容也会进「待人工确认」）。
    """
    seal = seal or {}
    st = seal.get("status") or ""
    cn = SEAL_CN.get(st, SEAL_CN[""])
    cls = {"yes": "ok", "no": "bad"}.get(st, "warn")
    uri = file_ref(h, seal.get("file_id"), seal.get("page"))
    if uri:
        where = "自评表第%s页" % seal["page"] if seal.get("page") else "自评表"
        return (f'<a class="tag {cls}" href="{esc(uri)}" target="_blank" '
                f'title="点一下打开原件：{esc(where)}">{esc(cn)}</a>')
    return f'<span class="tag {cls}">{esc(cn)}</span>'


CSS = """
*{box-sizing:border-box}
body{margin:0;font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif;background:#f4f6f9;color:#1f2430;font-size:14px;line-height:1.6}
.wrap{max-width:1580px;margin:0 auto;padding:22px}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:17px;margin:26px 0 10px;padding-left:10px;border-left:4px solid #2b6cb0}
.sub{color:#5b667a;font-size:13px;margin-bottom:16px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:14px 0 18px}
.card{background:#fff;border-radius:10px;padding:14px 16px;box-shadow:0 1px 3px rgba(20,30,60,.08);border-top:3px solid #2b6cb0;cursor:pointer;transition:box-shadow .15s}
.card:hover{box-shadow:0 4px 12px rgba(20,30,60,.18)}
.card.on{outline:2px solid #2b6cb0;outline-offset:1px}
.card .n{font-size:28px;font-weight:700;line-height:1.2}
.card .t{color:#5b667a;font-size:13px}
.card.ok{border-top-color:#2f9e44}.card.bad{border-top-color:#e03131}.card.warn{border-top-color:#f08c00}
.card.ok .n{color:#2f9e44}.card.bad .n{color:#e03131}.card.warn .n{color:#f08c00}
.tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:10px 0}
.btn{border:1px solid #cbd5e1;background:#fff;border-radius:999px;padding:5px 14px;cursor:pointer;font-size:13px}
.btn.on{background:#2b6cb0;border-color:#2b6cb0;color:#fff}
.btn:hover{border-color:#2b6cb0}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 1px 3px rgba(20,30,60,.08)}
th,td{padding:8px 10px;text-align:left;border-bottom:1px solid #eef1f6;vertical-align:top;font-size:13px}
th{background:#eef3f9;font-weight:600;white-space:nowrap;position:sticky;top:0;z-index:1}
tr.pass{background:#f4fcf6}tr.back{background:#fff5f5}
tr.hid{display:none}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;white-space:nowrap}
.tag.ok{background:#e6f7ec;color:#1f7a3a}.tag.bad{background:#ffe9e9;color:#c92a2a}
.tag.warn{background:#fff4e0;color:#a06000}.tag.gray{background:#eef1f6;color:#5b667a}
a.tag{text-decoration:none}
a.tag:hover{text-decoration:underline;filter:brightness(.92)}
.muted{color:#98a2b3}
.nw{white-space:nowrap}
a{color:#2b6cb0}
.openfile{display:inline-block;background:#f0f5ff;border:1px solid #c7d7f5;border-radius:6px;padding:0 6px;margin:1px 0;text-decoration:none;font-size:12px}
.openfile:hover{background:#e0ebff}
.note{background:#fff;border-radius:10px;padding:14px 16px;box-shadow:0 1px 3px rgba(20,30,60,.08);margin:12px 0}
.kv{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;font-size:13px}
.kv b{color:#5b667a;font-weight:600;white-space:nowrap}
.foot{color:#8a94a6;font-size:12px;margin:26px 0 10px;border-top:1px solid #e3e8ef;padding-top:10px}
.tip{background:#fff9e6;border-left:4px solid #f08c00;padding:8px 12px;border-radius:6px;margin:8px 0;font-size:13px}
ul.plain{margin:4px 0;padding-left:18px}
@media print{.tools,.btn{display:none}body{background:#fff}}
"""

FILTER_JS = """
function _rows(){
  var t = document.getElementById('main-tbl');
  return t ? t.querySelectorAll('tbody tr') : [];
}
function _match(tr, k){
  if (k === 'all') return true;
  if (k === 'manual') return tr.dataset.manual === '1';
  if (k === 'nonstd') return tr.dataset.nonstd === '1';
  return tr.dataset.k === k;
}
function _paint(k){
  _rows().forEach(function(tr){ tr.classList.toggle('hid', !_match(tr, k)); });
  document.querySelectorAll('.tools .btn').forEach(function(b){
    b.classList.toggle('on', b.dataset.k === k);
  });
  document.querySelectorAll('.card').forEach(function(c){
    c.classList.toggle('on', c.dataset.f === k);
  });
}
function f(k, btn){
  _paint(k);
}
function fc(k){
  _paint(k);
  var t = document.getElementById('main-tbl');
  if (t) t.scrollIntoView({behavior:'smooth', block:'start'});
}
"""


def _style_table(ws, widths, freeze="A2"):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    head = PatternFill("solid", fgColor="EEF3F9")
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = head
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = freeze
    ws.auto_filter.ref = ws.dimensions
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)


def attach_registration_places(handoffs, roster_data):
    """Attach display metadata only; normalized exact, unique roster matches."""
    from precheck.identity import normalize_name
    places = {}
    for name, item in roster_data.get('companies', {}).items():
        key = normalize_name(name)
        places.setdefault(key, []).extend(
            [item.get('registration_place') or ''] * item.get('registration_match_count', 1))
    for h in handoffs:
        matches = places.get(normalize_name(h.get('company_name') or ''), [])
        h['_registration_place'] = ((str(matches[0]).strip() or '未填写')
                                    if len(matches) == 1 else '未匹配到名单')


def write_excel(handoffs, path: Path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "汇总"
    # 企业注册地紧跟企业名称，其后展示直通申报信息。
    # 这两列决定这家走直通还是走打分，是翻表时最先要看的，放靠后会漏看。
    cols = ["序号", "企业名称", "企业注册地", "是否申请直通", "申报的直通条件", "受理编号", "结论",
            "缺失/不可用", "高企佐证", "知识产权", "待人工确认条数", "待人工确认原因",
            "非标材料条数", "材料份数", "审查时间", "规则版本号", "证据页", "必备材料项数", "必备材料核对", "直通判定来源"]
    ws.append(cols)
    for i, h in enumerate(handoffs, 1):
        r = summary_row(h)
        ws.append([i, r["企业名称"], r["企业注册地"], r["是否申请直通"], r["申报的直通条件"], r["受理编号"], r["结论"],
                   r["缺失/不可用"], r["高企佐证"], r["知识产权"],
                   r["待人工确认条数"], r["待人工确认原因"],
                   r["非标材料条数"], r["材料份数"], r["审查时间"], r["规则版本号"], "点此打开",
                   r["必备材料项数"], r["必备材料核对"], r["直通判定来源"]])
        # Keep the established evidence link in column Q; new checklist columns follow it.
        ws.cell(row=i + 1, column=17).hyperlink = f"证据页/{r['企业名称']}.html"
    _style_table(ws, [5, 30, 28, 10, 24, 20, 10, 40, 34, 18, 10, 60, 10, 8, 20, 18, 10, 14, 70, 28])

    ws2 = wb.create_sheet("材料明细")
    ws2.append(["企业名称", "是否申请直通", "受理编号", "材料类型", "材料名称", "是否必备", "要求来源",
                "状态", "原件位置", "页码", "是否非标", "非标说明", "识别置信度", "已做的浅层核验"])
    for h in handoffs:
        r = summary_row(h)
        if h.get('review_result') == 'INCOMPLETE':
            ws2.append([h.get('company_name'), r['是否申请直通'], '', '', '', '', '',
                        '审查未完成', h.get('_incomplete_reason') or '请单独补审'])
            continue
        for item in checklist.items(h):
            ws2.append([h.get("company_name"), r["是否申请直通"], h.get("submission_id"),
                        item.get("key"), item.get("label"), "是" if item.get("required") else "否",
                        "必备材料" if item.get("required") else "不要求", item.get("status"),
                        item.get("detail") or "—", "—", "否", "", "", ""])
        for m in h.get("materials") or []:
            ws2.append([h.get("company_name"), r["是否申请直通"], h.get("submission_id"), m.get("material_type"),
                        m.get("material_name"), "是" if m.get("required") else "否",
                        m.get("required_reason"), (WAIVED_CN if m.get("waived")
                        else STATUS_CN.get(m.get("status"), m.get("status"))),
                        "；".join(Path(f).name for f in (m.get("source_files") or [])) or "—",
                        page_span(m) or "—", "是" if m.get("nonstandard") else "",
                        m.get("nonstandard_reason") or "", m.get("confidence"),
                        "、".join(m.get("shallow_checks") or [])])
            if m.get('file_ids'):
                ws2.cell(row=ws2.max_row, column=9).hyperlink = first_source_ref(h, m)
    _style_table(ws2, [24, 10, 20, 22, 20, 8, 22, 16, 64, 10, 8, 34, 10, 34])

    ws3 = wb.create_sheet("待人工确认")
    ws3.append(["企业名称", "受理编号", "结论", "材料", "材料状态", "为什么不确定（原因）", "文件", "页码", "看原件"])
    n = 1
    for h in handoffs:
        for m in manual_items(h):
            n += 1
            uri = first_source_ref(h, m)
            ws3.append([h.get("company_name"), h.get("submission_id"),
                        summary_row(h)["结论"], m["material"], m["status"],
                        "／".join(m["reasons"]), "；".join(m["files"]), m["where"], "点此打开"])
            ws3.cell(row=n, column=9).hyperlink = uri
            ws3.cell(row=n, column=7).hyperlink = uri
    _style_table(ws3, [26, 20, 10, 22, 16, 60, 40, 10, 10])

    ws_fmt = wb.create_sheet("格式提示")
    ws_fmt.append(["企业名称", "受理编号", "结论", "材料", "提示", "文件", "页码"])
    nf = 1
    for h in handoffs:
        for m in format_items(h):
            nf += 1
            ws_fmt.append([h.get("company_name"), h.get("submission_id"),
                           summary_row(h)["结论"], m["material"],
                           "／".join(m["reasons"]), "；".join(m["files"]), m["where"]])
            ws_fmt.cell(row=nf, column=6).hyperlink = first_source_ref(h, m)
    _style_table(ws_fmt, [26, 20, 10, 22, 34, 42, 10])

    ws4 = wb.create_sheet("口径与追溯")
    ws4.append(["项目", "内容"])
    rules = sorted({h.get("rule_version") for h in handoffs if h.get("rule_version")})
    times = sorted({h.get("reviewed_at") for h in handoffs if h.get("reviewed_at")})
    ws4.append(["规则版本号", "、".join(rules)])
    ws4.append(["接口契约版本", "、".join(sorted({h.get("schema_version") for h in handoffs if h.get("schema_version")}))])
    ws4.append(["本批审查时间", f"{times[0]} ～ {times[-1]}（北京时间）" if times else ""])
    ws4.append(["企业总数", len(handoffs)])
    ws4.append(["形式审查通过", sum(1 for h in handoffs if h.get("review_result") == "PASS_FORMAL" and not (conversion_requires_manual(h) or h.get('boundary_warnings')))])
    ws4.append(["退回补正", sum(1 for h in handoffs if h.get("review_result") == "RETURN_CORRECTION")])
    ws4.append(["审查未完成", sum(1 for h in handoffs if h.get('review_result') == 'INCOMPLETE')])
    ws4.append(["含待人工确认的企业", sum(1 for h in handoffs if manual_items(h))])
    ws4.append(["含非标材料的企业", sum(1 for h in handoffs if nonstandard_items(h))])
    ws4.append(["受理编号规则", "SUB-2026-<材料台账指纹前 8 位>，同一批材料重复跑编号不变"])
    ws4.append(["结论口径", "本题只做形式审查：材料齐不齐、能不能读、是不是这家企业的、在原件第几页"])
    ws4.append(["「是否申请直通」从哪来",
                "名单 Excel 填报或附件识别到直通佐证即填是，佐证存疑时同时保留待人工确认。"
                "两者都没有则填否。条件包括科技奖励／高新技术企业等荣誉／"
                "省级以上研发机构／合格机构股权融资。自评表勾选栏不读；"
                "Excel 每批必传，缺失或无法读取时拦截启动"])
    ws4.append(["不做的事", "不打分、不判断直通资格是否成立、不判断材料够不够支撑结论"])
    ws4.append(["待人工确认", "单独成列、单独成表，不计入形式审查通过；需业务人员核对后再定性"])
    ws4.append(["非标材料", "如以纳税申报表替代审计报告：形式审查通过并标记 nonstandard=true，是否可用由打分端决定"])
    ws4.append(["直通免审计报告",
                "名单 Excel 填报或附件识别为直通的企业按「四选一」处理：任一条件有可核验佐证即确认形式证据已找到，"
                "《审计报告》免于核验，不转人工、不计非标。若声明了直通却一项合格佐证都没有，"
                "则先复核直通佐证，仍有疑点交人工；不降级为非直通、不要求非直通评分材料"])
    ws4.append(["自评表盖章",
                "视觉模型看自评表封面页/末页有没有盖清晰的圆形企业公章；"
                "不单独成列，只在未见公章 / 看不清 / 读不到时列入「待人工确认」，不影响形式审查通过"])
    ws4.append(["生成时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
    _style_table(ws4, [24, 100])

    wb.save(str(path))


def write_dashboard(handoffs, path: Path, cluster_notes=None):
    rows = [summary_row(h) for h in handoffs]
    incomplete_n = sum(r['结论'] == '审查未完成' for r in rows)
    batch_label = ('部分完成' if incomplete_n < len(rows) else '审查未完成') if incomplete_n else '审查完成'
    total = len(rows)
    ok = sum(1 for r in rows if r["结论"] == "形式审查通过")
    bad = sum(1 for r in rows if r["结论"] == "退回补正")
    manual_n = sum(1 for r in rows if r["待人工确认条数"])
    nonstd_n = sum(1 for r in rows if r["非标材料条数"])
    files_n = sum(r["材料份数"] for r in rows)
    rules = sorted({r["规则版本号"] for r in rows if r["规则版本号"]})
    times = sorted({r["审查时间"] for r in rows if r["审查时间"]})
    tspan = f"{times[0]} ～ {times[-1]}" if times else ""

    body = []
    for i, r in enumerate(rows, 1):
        cls = "pass" if r["结论"] == "形式审查通过" else "back"
        k = "pass" if r["结论"] == "形式审查通过" else "back" if r['结论'] == '退回补正' else 'incomplete' if r['结论'] == '审查未完成' else 'manual'
        man = "1" if r["待人工确认条数"] else "0"
        if r["待人工确认条数"]:
            man_tag = (f'<a class="tag warn" href="证据页/{esc(r["企业名称"])}.html#manual" '
                       f'title="点一下跳转到这家企业的待人工确认明细">{r["待人工确认条数"]} 项待人工确认</a>')
        else:
            man_tag = '<span class="muted">—</span>'
        if r['_man']:
            man_tag += ''.join('<div class="note">%s<br>%s</div>' %
                              (esc('；'.join(m['reasons'])), _manual_where_links(r['_h'], m))
                              for m in r['_man'])
        for warning in r['_h'].get('conversion_warnings') or []:
            if warning.get('requires_manual') is False:
                original = Path(warning['original_path']).resolve().as_uri()
                man_tag += ('<div class="note muted">%s<br><a class="openfile" href="%s" target="_blank">打开Word原文件：%s</a></div>'
                            % (esc(WORD_INCOMPLETE_HINT), esc(original), esc(Path(warning['original_path']).name)))
        non = f'<span class="tag warn">{r["非标材料条数"]}</span>' if r["非标材料条数"] else '<span class="muted">—</span>'
        if r["格式提示条数"]:
            fmt_txt = f'<span class="tag gray">{r["格式提示条数"]}</span>'
        else:
            fmt_txt = DASH
        miss = esc(r["缺失/不可用"]) or '<span class="muted">—</span>'
        body.append(
            f'<tr class="{cls}" data-k="{k}" data-manual="{man}" data-nonstd="{1 if r["非标材料条数"] else 0}">'
            f'<td>{i}</td>'
            f'<td><a href="证据页/{esc(r["企业名称"])}.html">{esc(r["企业名称"])}</a></td>'
            f'<td>{esc(r["企业注册地"])}</td>'
            f'<td class="muted nw">{esc(r["受理编号"])}</td>'
            f'<td>{esc(r["是否申请直通"])}</td>'
            f'<td>{esc(r["申报的直通条件"]) or DASH}</td>'
            f'<td><a class="tag {"ok" if r["结论"] == "形式审查通过" else "warn" if r["结论"] == "待人工确认" else "bad"}" href="证据页/{esc(r["企业名称"])}.html" title="点一下打开这家企业的证据页">{esc(r["结论"])}</a></td>'
            f'<td>{esc(r["必备材料项数"])}</td>'
            f'<td>{esc(r["必备材料核对"])}</td>'
            f'<td>{miss}</td>'
            f'<td>{esc(r["高企佐证"]) or DASH}</td>'
            f'<td>{man_tag}</td>'
            f'<td>{non}</td>'
            f'<td>{fmt_txt}</td>'
            f'<td><a href="证据页/{esc(r["企业名称"])}.html" target="_blank">看材料详情</a></td>'
            f'<td>{esc(r["直通判定来源"])}</td>'
            f'</tr>')

    man_rows = []
    for r in rows:
        for m in r["_man"]:
            man_rows.append(
                f'<tr><td><b>{esc(r["企业名称"])}</b></td><td class="muted">{esc(r["受理编号"])}</td>'
                f'<td>{esc(m["material"])}</td><td>{esc(m["status"])}</td>'
                f'<td>{"／".join(esc(x) for x in m["reasons"])}</td>'
                f'<td>{_manual_where_links(r["_h"], m)}</td></tr>')
    man_table = (
        '<table><thead><tr><th>企业名称</th><th>受理编号</th><th>材料</th><th>材料状态</th>'
        '<th>为什么不确定</th><th>来源文件</th></tr></thead><tbody>'
        + ("".join(man_rows) or '<tr><td colspan="6" class="muted">本批无另列的待人工事项，材料专项提示请查看对应栏。</td></tr>')
        + '</tbody></table>')

    non_rows = []
    for r in rows:
        for m in r["_non"]:
            non_rows.append(
                f'<tr><td>{esc(r["企业名称"])}</td><td>{esc(m["material"])}</td>'
                f'<td>{esc(m["reason"])}</td><td>{_manual_where_links(r["_h"], m)}</td></tr>')
    non_html = ""
    if non_rows:
        non_html = ('<h2>五、非标材料提示（可以通过形式审查，但必须转告打分端）</h2>'
                    '<table><thead><tr><th>企业名称</th><th>材料</th><th>为什么算非标</th><th>文件</th>'
                    '</tr></thead><tbody>' + "".join(non_rows) + '</tbody></table>')

    fmt_rows = []
    fmt_co = set()
    for r in rows:
        for m in r["_fmt"]:
            fmt_co.add(r["企业名称"])
            fmt_rows.append(
                f'<tr><td>{esc(r["企业名称"])}</td><td>{esc(m["material"])}</td>'
                f'<td>{"／".join(esc(x) for x in m["reasons"])}</td>'
                f'<td>{_manual_where_links(r["_h"], m) or "—"} {esc(m["where"])}</td></tr>')
    # 只在真有格式提示时逐条列出；一条都没有就只留一句说明（放行企业本就该干净）。
    if fmt_rows:
        fmt_html = ('<h2>四、格式提示（不影响形式审查通过，退回补正时可一并告知企业）</h2>'
                    '<div class="note muted">共 ' + str(len(fmt_rows)) + ' 条，涉及 ' + str(len(fmt_co))
                    + ' 家企业：如社保证明没读到参保人数、信用报告没读到出具日期等，属于材料不够规范，不影响材料齐全性判定。</div>'
                    '<table><thead><tr><th>企业名称</th><th>材料</th><th>提示</th><th>来源文件</th></tr></thead><tbody>'
                    + "".join(fmt_rows) + '</tbody></table>')
    else:
        fmt_html = '<div class="note muted">格式提示：本批没有（只在退回补正时逐条列出，不影响形式审查通过）。</div>'

    notes_html = ""
    if cluster_notes:
        items = "".join(f'<li>{esc(n.get("why"))}</li>' for n in cluster_notes)
        notes_html = ('<h2>六、聚类提示（材料和公司名对不上，已单独标出，未擅自判定）</h2>'
                      f'<div class="tip"><ul class="plain">{items}</ul></div>')

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>形式审查看板 · {len(rows)} 家企业</title><style>{CSS}</style></head>
<body><div class="wrap">
<h1>武汉市创新型中小企业申报 · 形式审查看板（区县前置）</h1>
<div class="note"><b>{batch_label}</b>：已完成 {total - incomplete_n} 家，审查未完成 {incomplete_n} 家。默认按企业名单 Excel 顺序排列。{('请在程序结果页面单独补审失败企业。' if incomplete_n else '')}</div>
<div class="sub">只做形式审查：材料<b>齐不齐</b>、<b>能不能读</b>、<b>是不是这家企业的</b>、<b>在原件第几页</b>。
不打分、不判断直通资格是否成立。</div>

<div class="cards">
  <div class="card" data-f="all" onclick="fc('all')" title="点一下看全部企业"><div class="n">{total}</div><div class="t">企业总数</div></div>
  <div class="card ok" data-f="pass" onclick="fc('pass')" title="点一下只看形式审查通过的企业"><div class="n">{ok}</div><div class="t">形式审查通过</div></div>
  <div class="card bad" data-f="back" onclick="fc('back')" title="点一下只看退回补正的企业"><div class="n">{bad}</div><div class="t">退回补正</div></div>
  <div class="card warn" data-f="manual" onclick="fc('manual')" title="点一下只看有「待人工确认」的企业"><div class="n">{manual_n}</div><div class="t">含待人工确认</div></div>
  <div class="card warn" data-f="nonstd" onclick="fc('nonstd')" title="点一下只看有「非标材料」的企业"><div class="n">{nonstd_n}</div><div class="t">含非标材料</div></div>
  <div class="card" data-f="all" onclick="fc('all')" title="材料份数按企业加总；点一下看全部企业"><div class="n">{files_n}</div><div class="t">材料份数</div></div>
</div>

<div class="note kv">
  <b>审查时间</b><span>{esc(tspan)}（北京时间）</span>
  <b>规则版本号</b><span>{esc("、".join(rules))}</span>
  <b>受理编号</b><span>每家企业一个（SUB-2026-…），同一批材料重复跑编号不变</span>
  <b>配套文件</b><span><a href="汇总表.xlsx">汇总表.xlsx</a>（可转发、可存档）　·　
      <a href="证据页/index.html">证据页总目录</a>（逐家逐项看原件）</span>
</div>

<div class="tools">
  <span class="muted">筛选：</span>
  <button class="btn on" data-k="all" onclick="f('all',this)">全部</button>
  <button class="btn" data-k="pass" onclick="f('pass',this)">只看形式审查通过</button>
  <button class="btn" data-k="back" onclick="f('back',this)">只看退回补正</button>
  <button class="btn" data-k="incomplete" onclick="f('incomplete',this)">只看审查未完成</button>
  <button class="btn" data-k="manual" onclick="f('manual',this)">只看待人工确认</button>
  <button class="btn" data-k="nonstd" onclick="f('nonstd',this)">只看非标材料</button>
</div>

<table id="main-tbl"><thead><tr>
<th>#</th><th>企业名称</th><th>企业注册地</th><th>受理编号</th><th>申请直通</th><th>申报的直通条件</th>
<th>结论</th><th>必备材料项数</th><th>必备材料核对</th><th>缺什么 / 哪里不可用</th><th>高企佐证</th><th>待人工确认</th><th>非标</th><th>格式提示</th><th>详情</th><th>直通判定来源</th>
</tr></thead><tbody>{''.join(body)}</tbody></table>

<h2>一、结论口径</h2>
<div class="note">
<b>形式审查通过 = 必备材料清单中的要求项齐全可读、主体一致</b>；申请直通的，按「四选一」只要任一直通条件有合格佐证即可。<br>
未提供《审计报告》的，若另有《财务报表》或《纳税申报表》满足现有替代条件，可按财务替代材料处理，不因使用替代件单独要求人工确认。<br>
名单 Excel 填报或附件识别到直通佐证，申请直通填<b>是</b>，两者都没有则填<b>否</b>。按<b>「四选一」</b>核对佐证，直通材料缺失、过期或存疑时先复核，仍未确认交人工，申请直通继续填是，不进入非直通评分流程，也不要求补交非直通评分材料。其他基础材料仍按原规则审查。<br>
<b>退回补正 = 有必备材料缺失或不可用</b>，需企业补齐后重报。<br>
<b>待人工确认 = 形式审查不敢下结论的地方</b>（企业更名/曾用名、关联企业、专利转让、材料放错），
单独成栏、单独成表，不计入形式审查通过。<br>
<b>格式提示 = 关键字段没填或读不到</b>（如社保证明没读到参保人数）。不影响形式审查通过，只在退回补正时逐条列出。<br>
<b>非标材料 = 用纳税申报表等替代年度审计报告</b>，形式审查通过但必须标记，能不能用由打分端定。
<b>自评表盖章由视觉模型核对（自评表封面页 / 末页有没有盖清晰的圆形企业公章）</b>：不单独成列，
只在未见公章 / 看不清 / 读不到时才列入「待人工确认」，不影响形式审查通过。<br>
</div>

<h2>二、待人工确认明细（{sum(r['待人工确认条数'] for r in rows)} 条）</h2>
{man_table}

<h2>三、退回补正明细（{bad} 家）</h2>
<table><thead><tr><th>企业名称</th><th>受理编号</th><th>缺什么</th><th>材料状态</th></tr></thead><tbody>
{''.join(f'<tr><td>{esc(r["企业名称"])}</td><td class="muted">{esc(r["受理编号"])}</td><td>{esc(r["缺失/不可用"])}</td><td>{esc("；".join(m["why"] for m in r["_miss"]))}</td></tr>' for r in rows if r["_miss"]) or '<tr><td colspan="4" class="muted">无</td></tr>'}
</tbody></table>

{fmt_html}
{non_html}
{notes_html}

<div class="foot">
本页由形式审查智能体自动生成，生成时间 {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}。<br>
每条结论均可倒查：受理编号 → 本页 / 汇总表.xlsx → 证据页 → 原件 PDF 指定页。<br>
规则版本号 {esc("、".join(rules))}　·　审查时间 {esc(tspan)}
</div>
</div><script>{FILTER_JS}</script></body></html>"""
    path.write_text(doc, encoding="utf-8")


def _checklist_links(h, item):
    key = item.get('key')
    materials = h.get('materials') or []
    matches = [m for m in materials if
               ((m.get('required_reason') or '').startswith('直通条件佐证')
                if key == 'direct_evidence' else m.get('material_type') == key)]
    for m in list(matches):
        if m.get('substitute'):
            matches += [s for s in materials if s.get('material_type') in (m.get('substituted_by') or [])]
    ids, refs = [], []
    for m in matches:
        ids += m.get('file_ids') or []
        refs += m.get('page_refs') or []
    return _where_links(h, {'file_ids': list(dict.fromkeys(ids)), 'page_refs': refs})


def write_materials(h, path):
    """List only files attributed to this company, retaining archive directories."""
    index = (h.get('provenance') or {}).get('file_index') or {}
    items = []
    for fid, info in index.items():
        original_doc = next((d for d in h.get('_source_docs', []) if d.get('path') == info.get('path')), {})
        info = dict(original_doc, **info)
        source = Path(info.get('original_path') or info.get('path') or '')
        group = info.get('group') or ''
        if not group or group == '.':
            try:
                group = str(source.parent.relative_to(paths.UNPACKED_DIR))
            except ValueError:
                group = source.parent.name
        label = (info.get('source_archive') or '') + (' / ' + group if group and group != '.' else '')
        if info.get('ingest_error'):
            link = '<span class="tag warn">%s</span>' % esc(info['ingest_error'])
        elif not source.is_file():
            link = '<span class="tag warn">文件无法读取，请核对原资料位置</span>'
        elif source.suffix.lower() in ('.docx', '.doc'):
            link = _docx_view_links({'path': str(source)})
        else:
            link = _where_links(h, {'file_ids': [fid]})
        items.append(f'<tr><td>{esc(label or "原始资料")}</td><td>{esc(source.name)}</td><td>{link}</td></tr>')
    doc = f'''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>完整企业资料 · {esc(h.get('company_name'))}</title><style>{CSS}</style></head>
<body><div class="wrap"><a href="../证据页/{esc(h.get('company_name'))}.html">← 返回企业审查详情</a>
<h1>{esc(h.get('company_name'))} · 完整企业资料</h1>
<div class="note">压缩包已按目录展开。点击文件预览 PDF 或图片；Word 提供 PDF 阅读预览，原排版请对照原文件。
Word 阅读预览的页码可能与原文件不同。文件无法读取或转换时，请人工打开原文件。</div>
<table><thead><tr><th>来源 / 目录</th><th>文件</th><th>预览 / 原文件</th></tr></thead>
<tbody>{''.join(items) or '<tr><td colspan="3">未找到可展示的文件，请核对本企业原始资料。</td></tr>'}</tbody></table>
</div></body></html>'''
    path.write_text(doc, encoding='utf-8')


def write_evidence(h: dict, path: Path):
    if h.get('review_result') == 'INCOMPLETE':
        path.write_text(f'<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><title>审查未完成</title><style>{CSS}</style>'
                        f'<div class="wrap"><a href="../看板.html">返回看板</a><h1>{esc(h.get("company_name"))}</h1>'
                        f'<div class="tip">审查未完成：{esc(h.get("_incomplete_reason"))}</div>'
                        f'<p>本企业尚无正式审查结论。请在程序结果页面单独补审。</p>'
                        f'<a href="../资料页/{esc(h.get("company_name"))}.html" target="_blank">查看完整企业资料</a></div></html>', encoding='utf-8')
        return
    r = summary_row(h)
    base = h.get("materials") or []
    base_items = [m for m in base if m.get("required_reason") == "必备基础材料"]
    direct_items = [m for m in base if (m.get("required_reason") or "").startswith("直通条件佐证")]
    others = [m for m in base if m not in base_items and m not in direct_items]
    ident = h.get("identity") or {}

    def mt_row(m, show_badge=True):
        sub = bool(m.get("substitute"))
        waived = bool(m.get("waived"))
        st = STATUS_CN.get(m.get("status"), m.get("status"))
        ok = m.get("status") == "PRESENT_READABLE_MATCHED"
        cls = "ok" if (ok or waived) else ("warn" if sub else "bad")
        if (conversion_requires_manual(h) or h.get('boundary_warnings')) and m.get('status') == 'MISSING':
            cls, st = 'warn', (WORD_INCOMPLETE_HINT if conversion_requires_manual(h) else '待人工核对（自评表范围未确认）')
        if waived:
            label = WAIVED_CN
        elif sub:
            label = "已提供财务替代材料"
        else:
            label = st
        tag = f'<span class="tag {cls}">{esc(label)}</span>'
        extra = ""
        if m.get("nonstandard"):
            extra += f' <span class="tag warn">非标</span>'
        if m.get("subject_status") in MANUAL_SUBJECT:
            extra += f' <span class="tag warn">待人工确认</span>'
        why = esc(m.get("subject_note") or "") if m.get("subject_status") in MANUAL_SUBJECT else ""
        # “格式提示”类（关键字段缺失）不阻断放行，另有「格式提示」专节承载，
        # 不再混进材料行的“说明”里 —— 放行企业页面就不该出现这种噪声（2026-10-09 定）。
        issues = "；".join(ISSUE_CN.get(i, i) for i in (m.get("issues") or [])
                           if i != "KEY_FIELD_MISSING")
        # “说明”列：佐证形式提示（如“以备案公告名单为依据”）+ 非标材料原因
        note = "　".join(x for x in (m.get("note"), m.get("nonstandard_reason")) if x)
        tail = "　".join(x for x in (why, issues, note) if x)
        return (f'<tr><td>{esc(m.get("material_name"))}</td><td>{tag}{extra}</td>'
                f'<td>{_where_links(h, m)}</td>'
                f'<td class="muted">{tail or "—"}</td></tr>')

    def table(items, head):
        return (f'<table><thead><tr><th>材料</th><th>状态</th><th>原件位置（点开直达那一页）</th>'
                f'<th>说明</th></tr></thead><tbody>{"".join(mt_row(m) for m in items) or "<tr><td colspan=4 class=muted>—</td></tr>"}</tbody></table>')

    man = r["_man"]
    man_html = ('<div class="tip"><b>这家企业有 ' + str(len(man)) + ' 项需要人工确认，未混入形式审查通过结论。</b></div>'
                + ('<table><thead><tr><th>材料</th><th>为什么不确定</th><th>来源文件（点开直达那一页）</th></tr></thead><tbody>'
                   + "".join(f'<tr><td>{esc(m["material"])}</td><td>{"／".join(esc(x) for x in m["reasons"])}</td>'
                             f'<td>{_manual_where_links(h, m)}</td></tr>' for m in man)
                   + '</tbody></table>') if man else '<div class="note muted">无另列的待人工事项，材料专项提示请查看上方对应栏目。</div>')

    direct_html = ""
    if direct_items or r["是否申请直通"] == "是":
        direct_html = f'<h2>二、直通条件佐证（企业申报：{esc(r["申报的直通条件"]) or "—"}）</h2>' + table(direct_items, "")

    non = r["_non"]
    fmt = r["_fmt"]
    fmt_html = ""
    if fmt:
        fmt_html = ('<h2>五、格式提示（不影响形式审查通过）</h2>'
                    '<table><thead><tr><th>材料</th><th>提示</th><th>来源</th></tr></thead><tbody>'
                    + "".join(f'<tr><td>{esc(m["material"])}</td><td>{"／".join(esc(x) for x in m["reasons"])}</td>'
                              f'<td>{_manual_where_links(h, m)} {esc(m["where"])}</td></tr>'
                              for m in fmt)
                    + '</tbody></table>')
    non_html = ""
    if non:
        non_html = ('<h2>六、非标材料（形式审查通过，但已标记 nonstandard=true）</h2>'
                    '<table><thead><tr><th>材料</th><th>为什么算非标</th><th>文件</th><th>页码</th></tr></thead><tbody>'
                    + "".join(f'<tr><td>{esc(m["material"])}</td><td>{esc(m["reason"])}</td>'
                              f'<td>{_manual_where_links(h, m)}</td><td>{esc(m["where"])}</td></tr>' for m in non)
                    + '</tbody></table>')

    seal_where = ("自评表第%s页" % r["_seal"]["page"]) if (r["_seal"] or {}).get("page") else ""
    seal_cell = _seal_html(h, r["_seal"]) + (("　" + seal_where) if seal_where else "")
    # 盖章不单独成列：只在「有问题」（未见公章 / 看不清 / 没识别出来）时露出来，
    # 正常盖了章的这里不再显示（用户 2026-10-15 定）。
    seal_row = ""
    original_review = h.get('ai_return_recheck')
    original_html = ''
    if original_review:
        original_html = '<h2>退回原因原件复核</h2><div class="note">%s；已查看原件 %s/%s 页。</div>' % (
            '已完成' if original_review.get('complete') else '复核未完成，需人工确认',
            original_review.get('pages_checked', 0), original_review.get('total_pages', 0))
        for check in original_review.get('checks', []):
            original_html += '<div>%s：%s；%s → %s</div>' % (
                esc(rules.MATERIALS[check['material_type']]['label']),
                '原件已逐页核对' if check.get('checked') else '原件核对未完成',
                esc('、'.join(STATUS_CN.get(s, s) for s in check.get('original_statuses', []))),
                esc('、'.join(STATUS_CN.get(s, s) for s in check.get('final_statuses', []))))
        for hit in original_review.get('findings', []):
            original_html += '<div>原件定位：%s；<a href="%s">%s 第%s页</a></div>' % (
                esc(rules.MATERIALS[hit['material_type']]['label']),
                esc(file_ref(h, hit['file_id'], hit['page'])), esc(hit['file']), hit['page'])
    if r["_seal"] and (r["_seal"].get("status") or "unknown") != "yes":
        seal_row = f'  <b>自评表盖章</b><span>{seal_cell}</span>\n'
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>形式审查证据页 · {esc(h.get("company_name"))}</title><style>{CSS}</style></head>
<body><div class="wrap">
<div class="sub"><a href="../看板.html">← 返回看板</a>　<a href="index.html">证据页总目录</a></div>
<h1>{esc(h.get("company_name"))}</h1>
<p><a class="openfile" href="../资料页/{esc(h.get('company_name'))}.html" target="_blank">查看完整企业资料</a></p>
<div class="note kv">
  <b>审查结论</b><span><span class="tag {"ok" if r["结论"] == "形式审查通过" else "warn" if r["结论"] == "待人工确认" else "bad"}">{esc(r["结论"])}</span></span>
  <b>受理编号</b><span>{esc(h.get("submission_id"))}</span>
  <b>审查时间</b><span>{esc(h.get("reviewed_at"))}（北京时间）</span>
  <b>规则版本号</b><span>{esc(h.get("rule_version"))}</span>
  <b>接口契约</b><span>{esc(h.get("schema_version"))}</span>
  <b>是否申请直通</b><span>{esc(r["是否申请直通"])}{("　申报条件：" + esc(r["申报的直通条件"])) if r["申报的直通条件"] else ""}</span>
  <b>直通判定来源</b><span>{esc(r["直通判定来源"])}</span>
{seal_row}  <b>企业主体识别</b><span>{identity_line(ident)}</span>
  <b>材料份数</b><span>{esc(r["材料份数"])} 份</span>
</div>

<h2>一、必备材料核对（{esc(r["必备材料项数"])} 项）</h2>
<table><thead><tr><th>材料</th><th>状态</th><th>说明</th><th>预览原件</th></tr></thead><tbody>
{''.join('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (esc(x.get('label')), esc(x.get('status')), esc(x.get('detail')), _checklist_links(h, x)) for x in checklist.items(h))}
</tbody></table>
<div class="note">{esc(r["必备材料核对"])}</div>

<h2>二、材料明细</h2>
{table(base_items, "")}

{direct_html}

{original_html}

<h2>三、需要企业补正的内容</h2>
<div class="note">{("".join(f'<div>✗ 缺 <b>{esc(m["label"])}</b>（{esc(m["why"])}） {_where_links(h, m)}</div>' for m in r["_miss"]) or ('<span class="muted">' + esc(WORD_INCOMPLETE_HINT) + '</span>' if conversion_requires_manual(h) else '<span class="muted">自评表范围待人工核对，材料是否齐全暂未确认</span>' if h.get('boundary_warnings') else '<span class="muted">无，必备材料齐全</span>'))}</div>

<h2 id="manual">四、待人工确认（单独列出，不计入形式审查通过）</h2>
{man_html}

{fmt_html}

{non_html}

<h2>附、本企业在包内的全部材料</h2>
{table(others, "")}

<div class="foot">
本页只做形式审查，不打分、不判断直通资格是否成立。<br>
点「📄 文件名」会在本机 PDF 阅读器里打开原件并跳到对应页；若浏览器不支持跳页，打开后按文件名+页码手工定位。<br>
受理编号 {esc(h.get("submission_id"))}　·　规则版本号 {esc(h.get("rule_version"))}　·　审查时间 {esc(h.get("reviewed_at"))}
</div>
</div></body></html>"""
    path.write_text(doc, encoding="utf-8")


def write_index(handoffs, path: Path):
    rows = []
    for i, h in enumerate(handoffs, 1):
        r = summary_row(h)
        rows.append(f'<tr><td>{i}</td><td><a href="{esc(r["企业名称"])}.html">{esc(r["企业名称"])}</a></td>'
                    f'<td>{esc(r["是否申请直通"])}</td>'
                    f'<td class="muted">{esc(r["申报的直通条件"]) or DASH}</td>'
                    f'<td class="muted nw">{esc(r["受理编号"])}</td>'
                    f'<td><span class="tag {"ok" if r["结论"] == "形式审查通过" else "bad"}">{esc(r["结论"])}</span></td>'
                    f'<td>{esc(r["待人工确认条数"] or "")}</td><td>{esc(r["材料份数"])}</td></tr>')
    doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>证据页总目录</title><style>{CSS}</style></head><body><div class="wrap">
<div class="sub"><a href="../看板.html">← 返回看板</a></div>
<h1>证据页总目录（{len(handoffs)} 家）</h1>
<table><thead><tr><th>#</th><th>企业名称</th><th>申请直通</th><th>申报的直通条件</th><th>受理编号</th><th>结论</th><th>待人工确认</th><th>材料份数</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
</div></body></html>"""
    path.write_text(doc, encoding="utf-8")


def load_handoffs(run) -> list:
    hd = run.handoff
    out = []
    for f in sorted(hd.glob("*.json")):
        if f.name.startswith("_"):
            continue
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


def run(open_kanban: bool = False) -> dict:
    paths.ensure_dirs()
    run = paths.layout()
    if run is None or not run.handoff.exists():
        print("还没有可出报表的结果，先跑审查（run_review.py）。")
        return {}
    handoffs = load_handoffs(run)
    state = batch_state.load(run.root)
    if state:
        handoffs = batch_state.report_handoffs(run.root, state, handoffs)
        source_docs = {j['company']: j['docs'] for j in state['jobs']}
        for h in handoffs:
            h['_source_docs'] = source_docs.get(h['company_name'], [])
    if not handoffs:
        print("这个结果文件夹里没有交接包，先跑审查。")
        return {}

    import roster
    roster_data = {}
    roster_path = paths.find_roster()
    if state:
        roster_data = state.get('roster') or {}
    elif roster_path:
        try:
            roster_data = roster.read_roster(roster_path)
        except Exception as exc:
            print('企业注册地读取失败（%s），显示未匹配到名单。' % type(exc).__name__)
    attach_registration_places(handoffs, roster_data)
    by_name = {h['company_name']: h for h in handoffs}
    handoffs = [by_name[name] for name in roster.order_companies(list(by_name), roster_data)]

    notes_path = paths.CACHE_DIR / "cluster_notes.json"
    notes = state.get('cluster_notes', []) if state else (json.loads(notes_path.read_text(encoding='utf-8')) if notes_path.exists() else [])

    # 先清空证据页：同一轮里重出报表时，上一版的旧企业页不会留在这儿
    paths.reset_dir(run.evidence)
    material_dir = run.root / '资料页'
    material_dir.mkdir(exist_ok=True)
    for h in handoffs:
        write_evidence(h, run.evidence / f"{h.get('company_name')}.html")
        write_materials(h, material_dir / f"{h.get('company_name')}.html")
    write_index(handoffs, run.evidence / "index.html")
    write_excel(handoffs, run.xlsx)
    write_dashboard(handoffs, run.kanban, notes)

    print(f"这一轮的结果文件夹：{run.root}")
    print(f"  A 看板    ：{run.kanban}")
    print(f"  B 汇总表  ：{run.xlsx}")
    print(f"  C 证据页  ：{run.evidence}（{len(handoffs)} 家）")
    print(f"    结论单  ：{run.cards}（一家一页）")
    print(f"    数据包  ：{run.data_pkg}")
    if open_kanban:
        try:
            import os
            os.startfile(str(run.kanban))
        except Exception as exc:
            print(f"[warn] 自动打开看板失败：{type(exc).__name__}（可手动打开结果文件夹中的 看板.html）")
    paths.mark_run_done()
    return {"handoffs": len(handoffs)}


if __name__ == "__main__":
    run("--open" in sys.argv)
