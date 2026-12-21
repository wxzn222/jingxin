# -*- coding: utf-8 -*-
"""形式审查主引擎：认字 → 认材料 → 认企业 → 核清单 → 出结论。

对外只产出三样（对应《接口契约》§4）：
  1. review_result    放行 / 退回补正           —— 给人看、给流程用
  2. materials[]      材料地图                  —— 给打分端定位原件
  3. extracted_fields 顺手提取的字段（可空）    —— 可选增强，缺失不影响交接

本模块只做形式审查：不算分、不判直通资格是否成立、不判材料够不够支撑结论。
"""

import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import high_tech, identity, ip_evidence, rules, segment, selfdeclare, textract

RULE_VERSION = "formal-rules-2026-25-attachment-direct+" + rules.rule_digest()
WORD_INCOMPLETE_HINT = '该 Word 文件无法完整读取，请人工打开原文件，核对其中的材料内容。'
                                        # 2026-10-13 再升一版：高企证书没印到期日时按
                                        # 「发证日期 + 3 年」推算（此前 10-10 一律转人工，
                                        # 因票面只印「有效期：三年」而大量误报）；新增
                                        # 「说明页切段」通道（信用报告不再吞掉主导产品说明）。
                                        # 2026-10-10：证书页指纹通道 + 坏文字层改走认字。
                                        # -06 的差别：勾选栏「数墨」判读整套删掉，四个方框
                                        # 只由视觉大模型判；模型不可用时整页标「待人工确认」
                                        # （SELF_DECLARE_UNREADABLE），绝不当成「没申报直通」。
                                        # 更早几版（-05 每家都发截图/熔断，-04 淡墨带/短标题页
                                        # 切段/挑段优先级）见 已定下来的事.md 第 12、18、19、20 条。
SCHEMA_VERSION = "formal_review.v1"
CN_TZ = timezone(timedelta(hours=8))
INHERIT_CONF = 0.60          # 无主体信息、随包归属的材料，置信度不虚高
MIN_TEXT = 6

# 直通佐证的“佐证形式”：证书原件 vs 认定/备案公告名单。
# 企业在申报窗口期内常常还没拿到纸质证书，交的是认定机构公告加备案名单
# （真实样本：合亚医药交的是《湖北省2025年第四批高新技术企业备案公告》
#  + 备案名单第700行“合亚医药科技(武汉)有限公司 GR202542005412”）。
# 形式审查端认它，但必须把“这是公告不是证书”告诉打分端，别让人以为看的是证书原件。
NOTICE_FORM_KW = ("备案的公告", "备案公告", "公示公告", "认定报备", "认定备案",
                  "备案名单", "公示名单", "公告名单", "认定名单", "火炬中心")
NOTICE_FORM_NOTE = ("以认定/备案公告名单为依据（非证书原件）；"
                    "打分端如需证书原件，请要求企业补交")

# 免于核验《审计报告》的硬伤集（2026-10-15 定）：一份直通佐证只要沾上下面任何一条，
# 就不算「干净」，不能拿来给企业免《审计报告》。
# 「主体存疑（SUBJECT_UNRESOLVED）」不算硬伤 —— 它只进「待人工确认」，不挡免核验。
AUDIT_WAIVE_HARD_ISSUES = (
    "EVIDENCE_EXPIRED", "DIRECT_EVIDENCE_INVALID", "WRONG_MATERIAL_TYPE",
    "SUBJECT_CONFLICT", "UNREADABLE", "KEY_FIELD_MISSING",
)
# 包里这四类材料都算「直通佐证」：勾选栏没勾、但包里确实交了，也认。
AUDIT_WAIVE_DIRECT_TYPES = (
    "award_certificate", "high_tech_certificate",
    "provincial_rd_institution", "equity_financing",
)
# 「免于核验」的说法只写一处：结论单 / 看板 / 证据页都从这里取。
AUDIT_WAIVE_NOTE = ("企业已按直通条件申报并提交对应合格佐证，"
                    "《审计报告》免于核验（不影响形式审查通过、不计非标、不转人工）。")

# 前端（看板 / 证据页）上这一格的说法，和 report.py 共用同一份。
WAIVED_CN = "免于核验（已申报直通并已提交佐证）"


def direct_source_label(application):
    source = application.get('direct_pass_source', application.get('declared_from'))
    return {'excel': '名单 Excel（申报系统导出表）', 'attachment': '附件识别',
            'both': '名单 Excel及附件识别', 'self_assessment': '自评表',
            'unknown': '来源未确认'}.get(source, '来源未确认')


def _evidence_form(mid: str, text: str) -> str:
    """直通佐证的佐证形式：'notice' = 公告/名单类；'' = 证书原件或其它。"""
    spec = rules.MATERIALS.get(mid)
    if not spec or spec.get("category") != "direct":
        return ""
    n = textract.normalize(text or "")
    if not n:
        return ""
    return "notice" if any(textract.normalize(k) in n for k in NOTICE_FORM_KW) else ""

YEAR_RE = re.compile(r"(20\d{2})\s*年")

STATUS_CN = {
    "PRESENT_READABLE_MATCHED": "齐全",
    "PRESENT_READABLE_UNMATCHED": "存在·主体存疑",
    "PRESENT_UNREADABLE": "存在·不可读",
    "MISSING": "缺失",
    "INVALID": "无效",
}

SUBJECT_CN = {
    "MATCHED": "主体一致",
    "MATCHED_BY_LIST": "主体一致（本企业列在名单/公布件中）",
    "MATCHED_TRANSFERRED": "主体一致（经转让/变更取得，附证明）",
    "MATCHED_ALIAS": "主体一致（企业更名/曾用名）",
    "PACKAGE_INHERIT": "随包归属（本件无主体信息，按同包企业计入）",
    "POSSIBLE_ALIAS": "疑似关联企业或曾用名",
    "POSSIBLE_TRANSFER": "疑似经转让取得，未见转让证明",
    "NEEDS_REVIEW": "无法判定主体",
    "OTHER_ENTITY": "确属他方主体",
}


# ------------------------------------------------------------------ 基础工具
def file_id_of(rel: str) -> str:
    h = hashlib.sha1(rel.replace("\\", "/").encode("utf-8")).hexdigest()
    return "f_" + h[:10]


def rel_path(path) -> str:
    p = Path(path)
    for root in (rules.RAW_DIR, rules.UNPACKED_DIR):
        try:
            return str(p.relative_to(root)).replace("\\", "/")
        except ValueError:
            continue
    return p.name


def _squash(text):
    return re.sub(r"\s+", "", text or "")


def conversion_requires_manual(handoff):
    # Older handoffs have no flag: preserve their conservative behaviour.
    return any(w.get('requires_manual', True) is not False
               for w in handoff.get('conversion_warnings') or [])


def _material_body_verified(mid, text, company_names, filename=''):
    """Accepted profile titles suffice; other materials still need body content."""
    if mid == 'product_description' and segment.product_profile_body(text, filename):
        return True
    body = segment.normalize(text or '')
    for name in sorted((n for n in company_names if n), key=len, reverse=True):
        body = body.replace(segment.normalize(name), '')
    spec = rules.MATERIALS.get(mid) or {}
    keywords = spec.get('keywords') or []
    if not any(segment.normalize(k) in body for k, _ in keywords):
        return False
    remaining = body
    for keyword, _ in sorted(keywords, key=lambda pair: len(pair[0]), reverse=True):
        remaining = remaining.replace(segment.normalize(keyword), '')
    remaining = re.sub(r'20\d{2}(?:年\d{1,2}月(?:\d{1,2}日)?|[-./]\d{1,2}[-./]\d{1,2})', '', remaining)
    remaining = re.sub(r'(?:第|共)?\d+页', '', remaining)
    if mid == 'product_description':
        for label in ('说明', '简介', '企业名称', '公司名称', '编制日期', '日期', '盖章'):
            remaining = remaining.replace(label, '')
        return len(remaining) >= 20 and any(word in remaining for word in (
            '研发', '生产', '制造', '提供', '服务', '制作', '用于', '应用',
            '开发', '销售', '经营', '运输', '施工', '加工', '设计', '安装'))
    return len(remaining) >= MIN_TEXT


def detected_year(text):
    ys = sorted(set(YEAR_RE.findall(text or "")))
    return ys[-1] if ys else None


def extract_fields(text):
    out = {}
    for key, rx in rules.FIELD_PATTERNS.items():
        m = re.search(rx, text or "")
        out[key] = m.group(0).strip() if m else None
    return out


def _has_format_field(mid, text):
    for key, _msg in rules.FORMAT_CHECKS.get(mid, []):
        if key == "统一社会信用代码" and identity.find_uscc(text or ""):
            return True
        rx = rules.FIELD_PATTERNS.get(key)
        if rx and re.search(rx, text or ""):
            return True
    return False


def ht_base_date(now):
    """高企有效期比对的基准日：规则库 HIGH_TECH_REF_DATE 有值就用它，留空（默认）
    就用审查当天 —— 2026-10-16 定：按运行智能体当天的日期判。"""
    s = (getattr(rules, "HIGH_TECH_REF_DATE", "") or "").strip()
    if s:
        try:
            return datetime.strptime(s, "%Y-%m-%d").date()
        except ValueError:
            pass
    return now.date()


def conditions_using(mid):
    """某个材料类型被哪些直通条件当作佐证。"""
    out = []
    for cid, spec in rules.DIRECT_CONDITIONS.items():
        for emid, _label in spec["evidence"]:
            if emid == mid:
                out.append(cid)
    return out


SOFT_SUBJECT = ("POSSIBLE_ALIAS", "POSSIBLE_TRANSFER", "NEEDS_REVIEW", "OTHER_ENTITY")


def _pick_subject(recs_):
    subs = [r["status"] for r in recs_]
    for s in SOFT_SUBJECT:
        if s in subs:
            return s
    return subs[0] if subs else None


def _pick_subject_note(recs_):
    pick = _pick_subject(recs_)
    for r in recs_:
        if r["status"] == pick:
            return r["why"]
    return None


def where_of(m):
    """给人看的“位置”：真实文件名 + 页码区间。"""
    if not m.get("page_refs"):
        return "—"
    pages = sorted({p for r in m["page_refs"] for p in r["pages"]})
    names = "、".join(Path(f).name for f in m.get("source_files", [])) or "—"
    return f"{names} 第{pages[0]}-{pages[-1]}页" if pages else names


def _merge(recs):
    """同一文件内、同类型、页码连续的材料段 → 合并成一条材料地图记录。"""
    merged = []
    for r in recs:
        if merged:
            p = merged[-1]
            if (p["mid"] == r["mid"] and p["fid"] == r["fid"]
                    and p["records"][-1]["end"] + 1 == r["start"]):
                p["records"].append(r)
                continue
        merged.append({"mid": r["mid"], "fid": r["fid"], "records": [r]})
    return merged


# ------------------------------------------------------------------ 主流程
def _identity_confidence(anchor, company, recs):
    """主体识别置信度：**只按企业名称**分级（统一社会信用代码不参与）。"""
    a = identity.normalize_name(anchor.get("name") or "")
    c = identity.normalize_name(company)
    lic = identity.normalize_name(anchor.get("license_name") or "")
    if a and a == c and lic and lic == c:
        return 1.0
    if (a and a == c) or (lic and lic == c):
        return 0.90
    if any(r["status"] in ("MATCHED_ALIAS", "MATCHED_TRANSFERRED") for r in recs):
        return 0.80
    if any(r["status"] == "MATCHED_OCR" for r in recs):
        return 0.75
    return 0.60


def review_company(company, docs, declared=None, declared_from="unknown",
                   ip_declared=None, now=None, _analysed=None, _skip_missing_ai=False,
                   _skip_manual_ai=False, _seal_override=None):
    """审查一家企业，返回 (handoff, conclusion)。

    handoff    —— 符合《接口契约》formal_review.v1 的交接包
    conclusion —— 给人看的结论单数据
    """
    declared_known = declared is not None
    excel_declared = list(dict.fromkeys(declared or []))
    declared = list(excel_declared)
    now = now or datetime.now(CN_TZ)

    # ---------- 第 2、3 步：认字 + 认材料 ----------
    analysed = _analysed if _analysed is not None else []
    for d in (docs if _analysed is None else []):
        pages = textract.get_pages(d["path"])
        info = segment.analyze_file(d["path"], d["name"], pages)
        analysed.append({
            "doc": d, "pages": pages, "info": info,
            "fid": file_id_of(rel_path(d["path"])),
        })

    if _analysed is None:
        from . import self_boundary
        analysed = self_boundary.resolve(company, analysed)

    boundaries = [dict(a["info"]["self_boundary"], file_id=a["fid"], file=a["doc"]["name"])
                  for a in analysed if a["info"].get("self_boundary")
                  and (a["info"]["self_boundary"]["confirmed_pages"] or a["info"]["self_boundary"]["pending_pages"])]
    boundary_warnings = [b for b in boundaries if b["pending_pages"]]

    def fulltext(a):
        return "\n".join(p.get("text") or "" for p in a["pages"])

    # 包内是否存在转让/变更证明（用于专利类佐证）
    pkg_transfer = any(
        identity.has_transfer_hint(a["doc"]["name"]) or identity.has_transfer_hint(fulltext(a))
        for a in analysed
    )
    # 包内是否存在更名/曾用名迹象：正文含更名词，或文件名里同时出现两个企业名
    pkg_alias = any(
        identity.has_alias_hint(a["doc"]["name"]) or identity.has_alias_hint(fulltext(a))
        for a in analysed
    )
    if not pkg_alias:
        for a in analysed:
            ns = {identity.normalize_name(n) for n in identity.find_names(a["doc"]["name"])}
            if len(ns) >= 2:
                pkg_alias = True
                break

    # ---------- 第 4 步：认企业（营业执照为锚） ----------
    def anchor_rank(a):
        order = ["business_license", "self_assessment", "credit_report", "social_security"]
        t = a["info"]["doc_type"]
        return order.index(t) if t in order else 99

    ranked = sorted(analysed, key=anchor_rank)

    # 营业执照那一段的原文：用来标“执照上的名称”，也是更名的判定基准。
    # 注意取的是“材料段”，不是整份文件——合并 PDF 的整份类型永远不是营业执照。
    license_text = "\n".join(
        "\n".join(p.get("text") or "" for p in a["pages"][s["start"] - 1:s["end"]])
        for a in analysed for s in a["info"]["sections"]
        if s.get("material") == "business_license"
    )

    # 更名/曾用名：申报名称 + 执照名称 + 包内《名称变更登记通知书》里的“变更前名称”
    # 指向同一主体。只有确实是同一字号族的才纳入，避免把无关企业的名字当别名。
    # 真实样本：申报名“大冶纳森德瑞科技有限公司”，执照名“武汉森德瑞科技有限公司”，
    # 登记通知书写明“变更前企业名称：大冶纳森德瑞科技有限公司”，三者是一家。
    alias_pool = [company]

    # 《名称变更登记通知书》里的“变更前名称”：最硬的更名证据，精确抽取
    rename_from = []
    for a in analysed:
        for n in identity.changed_from_names(fulltext(a)):
            if n and (identity.same_brand_family(company, n)
                      or identity.name_similarity(company, n) >= 0.6):
                rename_from.append(n)
    alias_pool += rename_from

    # 执照上的名称：只有包里确有更名/变更证明时，才把它当作“更名后名称”采信。
    # 没有证明而执照名与申报名不一致的，多半是执照那页 OCR 打错，
    # 不能当成“已核实的曾用名”（真实样本：东风模具冲压 → 执照被 OCR 成东风职具冷压）。
    if rename_from or identity.has_alias_hint(license_text):
        for n in identity.find_names(license_text):
            if n and identity.same_brand_family(company, n):
                alias_pool.append(n)

    anchor = identity.build_anchor([fulltext(a) for a in ranked], company,
                                   license_text=license_text, alias_names=alias_pool)
    anchor_fid = next((a["fid"] for a in ranked if a["info"]["doc_type"] == "business_license"), None)

    # ---------- 逐段判归属 ----------
    recs = []
    for a in analysed:
        pages = a["pages"]
        for s in a["info"]["sections"]:
            txt = "\n".join(p.get("text") or "" for p in pages[s["start"] - 1:s["end"]])
            mid = s.get("material")
            st, conf, why = identity.judge(anchor, txt, kind=mid or "",
                                           package_has_transfer=pkg_transfer,
                                           package_has_alias=pkg_alias)
            inherited = (st == "NEEDS_REVIEW" and conf <= 0.0)
            recs.append({
                "mid": mid, "fid": a["fid"], "file": a["doc"]["name"],
                "start": s["start"], "end": s["end"],
                "score": s.get("score") or 0.0, "text": txt,
                "status": "PACKAGE_INHERIT" if inherited else st,
                "conf": INHERIT_CONF if inherited else conf,
                "why": why, "inherited": inherited,
                "empty": len(_squash(txt)) < MIN_TEXT,
                "evidence": s.get("evidence") or "",
                "title_split": bool(s.get("title_split")),
                "naming_conflict": None if s.get("original_verified") else a["info"].get("naming_conflict"),
                "pages_total": len(pages),
            })

    # Excel 填报与实际直通附件共同确定路径，附件存在疑点也保留直通并交人工。
    # 只取已归类的独立材料段，自评表、目录中的条件描述不作为附件。
    attachment_conditions = list(dict.fromkeys(
        cid for r in recs for cid in conditions_using(r['mid'])
        if r['mid'] in AUDIT_WAIVE_DIRECT_TYPES))
    declared = list(dict.fromkeys(excel_declared + attachment_conditions))
    direct_source = ('both' if excel_declared and attachment_conditions else
                     'attachment' if attachment_conditions else
                     'excel' if declared_known else 'unknown')
    # 保持旧 declared_from 枚举兼容，精确来源由新增 direct_pass_source 记录。
    declared_from = "excel" if declared_known else "unknown"
    sa = {"ok": False, "reason": "自评表勾选栏已停用：直通取自名单 Excel及实际附件"}
    sa_marks = {}



    def countable(r):
        return not r['empty'] and (r["status"] in identity.COUNTABLE or r["status"] == "PACKAGE_INHERIT")

    # ---------- 第 5 步：核清单 → 材料地图 ----------
    materials = []
    seq = 0
    # 非标判定：只有当企业“没交审计报告、改用纳税申报表”时才算非标
    # （《接口契约》§6）。单独出现财务报表不算非标。
    pkg_has_audit = any(r["mid"] == "audit_report" for r in recs)

    # 高企佐证里要转人工的项（有效期读不到/已过期/名称对不上），汇总后提到企业级
    ht_manual = []

    def make_entry(mid, group_records, required, reason, role):
        nonlocal seq
        seq += 1
        recs_ = group_records
        texts = "\n".join(r["text"] for r in recs_)
        stat = "PRESENT_READABLE_MATCHED"
        hard_conflict = any(r["status"] == "OTHER_ENTITY" for r in recs_)
        if recs_:
            if any(countable(r) for r in recs_):
                stat = "PRESENT_READABLE_MATCHED"
            elif all(r["empty"] for r in recs_):
                stat = "PRESENT_UNREADABLE"
            elif hard_conflict:
                stat = "PRESENT_READABLE_UNMATCHED"
            else:
                # 主体存疑（关联企业/曾用名/疑似转让/无法判定）：材料形式有效，
                # 放行并在 issues 里标 SUBJECT_UNRESOLVED，交人工确认；不阻断。
                stat = "PRESENT_READABLE_MATCHED"
        conf = max((r["conf"] for r in recs_), default=0.0)
        checks = []
        if recs_ and not all(r["empty"] for r in recs_):
            checks.append("readable")
        if mid and max((r["score"] for r in recs_), default=0) >= rules.MIN_MATERIAL_SCORE:
            checks.append("type_classified")
        if stat == "PRESENT_READABLE_MATCHED" and recs_ and any(countable(r) for r in recs_):
            checks.append("subject_matched")
        yr = detected_year(texts)
        if yr:
            checks.append("period_identified")
        if mid and _has_format_field(mid, texts):
            checks.append("key_field_present")
        if recs_:
            checks.append("pages_complete")
        m_issues = []
        for r in recs_:
            if r["naming_conflict"]:
                m_issues.append("WRONG_MATERIAL_TYPE")
                break
        if stat == "PRESENT_UNREADABLE":
            m_issues.append("UNREADABLE")
        subj = [r["status"] for r in recs_]
        if any(s in ("POSSIBLE_ALIAS", "POSSIBLE_TRANSFER", "NEEDS_REVIEW") for s in subj):
            m_issues.append("SUBJECT_UNRESOLVED")
        if any(s == "OTHER_ENTITY" for s in subj):
            m_issues.append("SUBJECT_CONFLICT")
        if mid in rules.FORMAT_CHECKS and not _has_format_field(mid, texts):
            m_issues.append("KEY_FIELD_MISSING")
        nonstd = bool((mid == "tax_filing_statement" and not pkg_has_audit)
                      or (mid == "financial_statement" and not pkg_has_audit))
        if nonstd:
            m_issues.append("NONSTANDARD_EVIDENCE")
        # 佐证形式：证书原件 vs 认定/备案公告名单（后者放行，但必须让打分端知道）
        ev_form = _evidence_form(mid, texts) if recs_ else ""
        # 材料里本来就有《高新技术企业证书》的，不再按「公告/名单」讲：真实样本
        # （标旗）交的是证书扫描件 + 一张公示截图，说成「以公告名单为依据」会误导。
        if (ev_form == "notice" and mid == "high_tech_certificate"
                and high_tech.looks_like_certificate(textract.normalize(texts))):
            ev_form = ""
        if ev_form == "notice":
            checks.append("evidence_form_notice")
        note = NOTICE_FORM_NOTE if ev_form == "notice" else None

        # 高企佐证的三条认定：有效期 / 企业名称 / 备案公告须带证书编号（见 high_tech.py）
        # 只陈述事实，不判直通资格是否成立；拿不准一律转人工。
        ht = None
        if mid == "high_tech_certificate" and recs_:
            ht = high_tech.certify(
                texts,
                [company] + list((anchor.get("aliases") or {}).values()),
                [anchor.get("name") or "", anchor.get("license_name") or ""],
                ev_form=ev_form, base_date=ht_base_date(now),
            )
            if ht["invalid"]:
                stat = "INVALID"
            m_issues.extend(ht["issues"])
            if ht["manual"]:
                ht_manual.append(ht)
            if ht["note"]:
                note = ht["note"] if not note else (note + "；" + ht["note"])
        fids = list(dict.fromkeys(r["fid"] for r in recs_)) or ["f_UNKNOWN"]
        page_refs = []
        for r in recs_:
            hit = next((p for p in page_refs if p["file_id"] == r["fid"]), None)
            if hit:
                hit["pages"].extend(range(r["start"], r["end"] + 1))
            else:
                page_refs.append({"file_id": r["fid"],
                                  "pages": list(range(r["start"], r["end"] + 1))})
        entry = {
            "material_id": f"MAT-{seq:03d}",
            "material_type": rules.contract_type(mid) if mid else "unreadable",
            "material_name": rules.MATERIALS[mid]["label"] if mid in rules.MATERIALS else "未识别",
            "required": required,
            "required_reason": reason,
            "role": role,
            "status": stat if recs_ else "MISSING",
            "file_ids": fids,
            "page_refs": page_refs,
            "nonstandard": nonstd,
            "nonstandard_reason": (rules.NONSTANDARD.get(mid)
                                   or "未提供年度审计报告，以纳税申报表/自制报表证明营收利润") if nonstd else None,
            "detected_year": yr,
            "shallow_checks": checks,
            "issues": sorted(set(m_issues)),
            "confidence": round(float(conf), 2),
            "subject_status": _pick_subject(recs_),
            "subject_note": _pick_subject_note(recs_),
            "source_files": list(dict.fromkeys(r["file"] for r in recs_)),
            "other_reason": rules.other_reason(mid) if mid else None,
            "note": note,
            "high_tech": ht,
            "body_content_verified": _material_body_verified(
                mid, texts, [company, anchor.get('name'), anchor.get('license_name')]
                + list((anchor.get('aliases') or {}).values()),
                filename='\n'.join(r['file'] for r in recs_)),
        }
        if mid and rules.contract_type(mid) == "other":
            entry["material_type"] = "other"
        entry["extracted_fields"] = extract_fields(texts) if recs_ else None
        return entry

    def attach(mid, required, reason, role):
        group = [r for r in recs if r["mid"] == mid]
        if not group:
            return None
        groups = _merge(group)
        if required and len(groups) > 1:
            # 必备材料只认一份：优先“主体一致”的、其次识别分最高的；
            # 其余同名段落进材料地图但不参与齐全性判定（真实样本：营业执照只交一份，
            # 但审计报告附注页被误切成 business_license，若都算必备会出现“缺营业执照×3”）
            def rank(m):
                ok = sum(1 for r in m["records"] if countable(r))
                titled = sum(1 for r in m["records"] if r.get("title_split"))
                # 必备材料只认一份时：先比“主体一致”，再比“这一段的材料名是靠页首标题认出来的”
                # （企业自己编的「二、营业执照」这种标题最可信），最后才比识别分 ——
                # 只按分排序会把审计报告附注里的“公司基本情况”页当成营业执照（真实样本：广联航空）。
                return (ok, titled, max((r["score"] for r in m["records"]), default=0))
            groups = sorted(groups, key=rank, reverse=True)
        best, rest = groups[0], groups[1:]
        materials.append(make_entry(mid, best["records"], required, reason, role))
        for m in rest:
            materials.append(make_entry(mid, m["records"], False, None, "supplementary"))

    def near_miss(mid):
        """必备材料未直接命中时，找“疑似替代件”：文件名指向它，或内容是公司简介。"""
        cands = []
        for r in recs:
            if r["empty"]:
                continue
            nc = r.get("naming_conflict")
            if nc and nc.get("filename_suggests") == mid:
                cands.append(r)
        if mid == "product_description":
            cands += [r for r in recs if r["mid"] == "company_profile" and not r["empty"]]
        seen, out = set(), []
        for r in cands:
            k = (r["fid"], r["start"])
            if k not in seen:
                seen.add(k)
                out.append(r)
        return out

    # 五项共用材料；审计报告仅非直通必备。
    for mid, label in rules.BASE_REQUIRED:
        baseline_required = mid != 'audit_report' or not declared
        if any(r["mid"] == mid for r in recs):
            attach(mid, baseline_required, "必备基础材料", "primary")
        elif near_miss(mid):
            near = near_miss(mid)
            entry = make_entry(mid, near, baseline_required, "必备基础材料", "primary")
            entry["issues"] = sorted(set(entry["issues"]) | {"WRONG_MATERIAL_TYPE"})
            entry["confidence"] = round(min(entry["confidence"], 0.60), 2)
            entry["note"] = ("疑似替代件：找到的这份材料内容更像《"
                             + "》《".join(sorted({rules.MATERIALS[r["mid"]]["label"] for r in near if r["mid"] in rules.MATERIALS}))
                             + "》，需人工确认能否作为《" + label + "》")
            materials.append(entry)
        else:
            seq += 1
            materials.append({
                "material_id": f"MAT-{seq:03d}",
                "material_type": rules.contract_type(mid),
                "material_name": label, "required": baseline_required,
                "required_reason": "必备基础材料", "role": "primary",
                "status": "MISSING", "file_ids": [], "page_refs": [],
                "nonstandard": False, "nonstandard_reason": None,
                "detected_year": None,
                "shallow_checks": [], "issues": ["MISSING_REQUIRED"],
                "confidence": 0.0, "subject_status": None, "subject_note": None,
                "source_files": [], "other_reason": None, "extracted_fields": None,
            })

    # 1b) 审计报告（第 6 项必备）的特殊规则（2026-10-14）
    #     未提供审计报告时：若包里另有够份量的《财务报表》或《纳税申报表》，
    #     视为以之替代年度审计报告 —— 放行但转人工复核（非标材料）；
    #     两者也没有，才维持 MISSING，按缺件退回补正。
    audit_entry = next((m for m in materials
                        if m["material_type"] == "audit_report"
                        and m["required_reason"] == "必备基础材料"), None)
    if audit_entry is not None and not declared and audit_entry["status"] == "MISSING":

        def _substantial(mid):
            """替代件要够份量：>= AUDIT_SUB_MIN_PAGES 页，或整段靠页首标题认出来的单页件。"""
            rs = [r for r in recs if r["mid"] == mid and not r["empty"]]
            if not rs:
                return False
            pages = sum(max(0, r["end"] - r["start"] + 1) for r in rs)
            return (pages >= rules.AUDIT_SUB_MIN_PAGES
                    or any(r.get("title_split") for r in rs))

        sub_ids = [mid for mid in rules.AUDIT_SUBSTITUTES if _substantial(mid)]
        if sub_ids:
            labels = [rules.MATERIALS[mid]["label"] for mid in sub_ids]
            # status 保持 MISSING：契约把 status 冻结成五个枚举值，不新增；
            # substitute 保留替代事实，从 blocking 和仅因替代产生的人工项中摘除。
            audit_entry["substitute"] = True
            audit_entry["substituted_by"] = sub_ids
            # 已经有合规替代件了，就不该再挂「必备材料缺失」
            audit_entry["issues"] = [i for i in audit_entry["issues"] if i != "MISSING_REQUIRED"]
            audit_entry["note"] = (
                "未提供《审计报告》；已提供《" + "》《".join(labels)
                + "》作为财务数据证明，按已提供财务替代材料处理。")

    # 2) 直通佐证（Excel 条件与实际附件条件合并核验）
    for cond in declared:
        spec = rules.DIRECT_CONDITIONS.get(cond)
        if not spec:
            continue
        for emid, elabel in spec["evidence"]:
            reason = f"直通条件佐证：{spec['label']}"
            if any(r["mid"] == emid for r in recs):
                attach(emid, False, reason, "primary")
            else:
                seq += 1
                materials.append({
                    "material_id": f"MAT-{seq:03d}",
                    "material_type": rules.contract_type(emid),
                    "material_name": elabel, "required": False,
                    "required_reason": reason, "role": "primary",
                    "status": "MISSING", "file_ids": [], "page_refs": [],
                    "nonstandard": False, "nonstandard_reason": None,
                    "detected_year": None, "shallow_checks": [],
                    "issues": ["MISSING_DIRECT_PASS_EVIDENCE"],
                    "confidence": 0.0, "subject_status": None, "subject_note": None,
                    "source_files": [], "other_reason": None, "extracted_fields": None,
                })

    # 3) 其余材料一并进地图（非必备，供打分端定位）
    used_mids = set()
    for mid, _l in rules.BASE_REQUIRED:
        used_mids.add(mid)
    for cond in declared:
        spec = rules.DIRECT_CONDITIONS.get(cond)
        if spec:
            for emid, _l in spec["evidence"]:
                used_mids.add(emid)
    for mid in dict.fromkeys(r["mid"] for r in recs):
        if mid in used_mids or mid is None:
            continue
        attach(mid, False, None, "supplementary")
    for mid in dict.fromkeys(r["mid"] for r in recs):
        if mid is None and any(r["mid"] is None for r in recs):
            pass
    if any(r["mid"] is None for r in recs):
        attach(None, False, None, "supplementary")

    # ---------- 直通佐证状态 ----------
    direct_status = {}
    for cond in declared:
        spec = rules.DIRECT_CONDITIONS.get(cond)
        if not spec:
            continue
        sts = []
        for emid, _l in spec["evidence"]:
            for m in materials:
                if m["material_type"] == rules.contract_type(emid) and m["required_reason"] == f"直通条件佐证：{spec['label']}":
                    sts.append(m["status"])
        if not sts:
            direct_status[cond] = "MISSING"
        elif any(s == "PRESENT_READABLE_MATCHED" for s in sts):
            direct_status[cond] = "PRESENT_READABLE_MATCHED"
        elif all(s == "PRESENT_READABLE_UNMATCHED" for s in sts) or "PRESENT_READABLE_UNMATCHED" in sts:
            direct_status[cond] = "PRESENT_READABLE_UNMATCHED"
        elif "PRESENT_UNREADABLE" in sts:
            direct_status[cond] = "PRESENT_UNREADABLE"
        else:
            direct_status[cond] = sts[0]

    # 直通是「四选一」：公司级 any，不是「申报几项核几项」（2026-11-01 定，按附件1）。
    # 只要有一项拿到干净佐证就成立；其余勾了但没交的，不再阻断。
    confirmed_direct_materials = [m for m in materials if
        (m.get('required_reason') or '').startswith('直通条件佐证')
        and m['status'] == 'PRESENT_READABLE_MATCHED'
        and 'readable' in m.get('shallow_checks', [])
        and 'subject_matched' in m.get('shallow_checks', [])
        and m.get('subject_status') in identity.COUNTABLE
        and not ('SUBJECT_UNRESOLVED' in m.get('issues', []))
        and m.get('body_content_verified', False)
        and not (set(m.get('issues') or []) & set(AUDIT_WAIVE_HARD_ISSUES))
        and not (m.get('high_tech') or {}).get('manual')]
    direct_ok = bool(confirmed_direct_materials)
    c8a_note = None
    if declared and not direct_ok:
        # 保留直通申请身份，先复核；仍未确认交人工，不切换评分路径。
        c8a_note = '直通申报佐证尚未确认，请复核直通材料；仍有疑点转人工确认。'
        if audit_entry is not None:
            audit_entry['required'] = False
            audit_entry['required_reason'] = '直通申报待核，不按非直通要求审计报告'
            audit_entry.pop('substitute', None)
            audit_entry.pop('substituted_by', None)
            audit_entry['issues'] = [i for i in audit_entry['issues'] if i != 'MISSING_REQUIRED']
            audit_entry['note'] = c8a_note
    if declared and audit_entry is not None:
        audit_entry['required'] = False
        audit_entry['issues'] = [i for i in audit_entry['issues'] if i != 'MISSING_REQUIRED']

    # 1c) 直通成立 → 《审计报告》免于核验（2026-11-01 定）
    #     Excel 或附件确认的直通均按四选一核验。
    #     免核验优先于「以财务报表/纳税申报表替代」：不转人工、不计非标。
    if (audit_entry is not None and audit_entry["status"] == "MISSING" and direct_ok):
        _clean = next(iter(confirmed_direct_materials), None)
        if _clean is not None:
            audit_entry.pop("substitute", None)
            audit_entry.pop("substituted_by", None)
            audit_entry["waived"] = True
            audit_entry["waived_from"] = 'excel' if excel_declared else 'attachment'
            audit_entry["issues"] = [i for i in audit_entry["issues"] if i != "MISSING_REQUIRED"]
            audit_entry["note"] = AUDIT_WAIVE_NOTE
            audit_entry["waived_by"] = {
                "material": _clean["material_name"],
                "files": _clean["source_files"],
                "file_ids": _clean["file_ids"],
                "where": where_of(_clean),
            }

    # 非直通知识产权须有可辨权属的证书、登记证明或官方查询记录。
    ip_recs = [r for r in recs if r["mid"] == "intellectual_property_evidence"]
    ip_pages = sum(max(0, r["end"] - r["start"] + 1) for r in ip_recs)
    ip_declared = {k: int(v) for k, v in (ip_declared or {}).items() if v}
    ip_declared_total = ip_declared.get("class1", 0) + ip_declared.get("class2", 0)
    ip_entry = None
    ip_note = None
    if not declared:
        ip_entry = next((m for m in materials
                         if m["material_type"] == "intellectual_property_evidence"), None)
        if ip_entry is None:
            seq += 1
            ip_entry = {
                "material_id": f"MAT-{seq:03d}",
                "material_type": "intellectual_property_evidence",
                "material_name": "知识产权佐证", "required": True,
                "required_reason": "非直通必备材料",
                "role": "primary",
                "status": "MISSING", "file_ids": [], "page_refs": [],
                "nonstandard": False, "nonstandard_reason": None,
                "detected_year": None, "shallow_checks": [],
                "issues": ["MISSING_REQUIRED"],
                "confidence": 0.0, "subject_status": None, "subject_note": None,
                "source_files": [], "other_reason": None, "extracted_fields": None,
            }
            materials.append(ip_entry)
        else:
            ip_entry["required"] = True
            ip_entry["role"] = "primary"
            ip_entry["required_reason"] = "非直通必备材料"
        confirmed_ip = [r for r in ip_recs if countable(r) and ip_evidence.admissible(
            r['text'], [company, anchor.get('name'), anchor.get('license_name')]
            + list((anchor.get('aliases') or {}).values()))]
        ip_entry['evidence_confirmed'] = bool(confirmed_ip)
        if confirmed_ip:
            proof = confirmed_ip[0]
            proof_entry = next((m for m in materials if m['material_type'] == 'intellectual_property_evidence'
                                and proof['file'] in (m.get('source_files') or [])), None)
            if proof_entry is not None and proof_entry is not ip_entry:
                ip_entry['file_ids'] = proof_entry['file_ids']
                ip_entry['page_refs'] = proof_entry['page_refs']
                ip_entry['source_files'] = proof_entry['source_files']
                ip_entry['subject_status'] = proof_entry['subject_status']
                ip_entry['subject_note'] = proof_entry['subject_note']
                ip_entry['issues'] = proof_entry['issues']
            ip_entry['status'] = 'PRESENT_READABLE_MATCHED'
            ip_entry['body_content_verified'] = True
        if not confirmed_ip:
            ip_entry['status'] = 'MISSING'
            ip_entry['issues'] = sorted(set(ip_entry['issues']) | {'MISSING_REQUIRED'})
            ip_entry['body_content_verified'] = False
        if confirmed_ip:
            ip_note = "已核对知识产权佐证 %d 份" % len(confirmed_ip)
        elif ip_recs:
            ip_note = "发现知识产权相关材料，但未见可确认权属的证书、登记证明或官方查询记录"
        elif ip_declared_total:
            ip_note = "自评填报 %d 项，包内未识别到佐证" % ip_declared_total
        else:
            ip_note = "包内未见知识产权佐证"
        ip_entry["note"] = ip_note

    # ---------- 结论 ----------
    conversion_warnings = [
        {'file': d.get('name'), 'original_path': d.get('original_path') or d.get('path'),
         'status': d.get('conversion_status')}
        for d in docs if d.get('conversion_status') in ('partial', 'failed')]
    conversion_fids = {a['fid'] for a in analysed
                       if a['doc'].get('conversion_status') in ('partial', 'failed')}
    blocking = []
    for m in materials:
        if (m["required"] and m["status"] != "PRESENT_READABLE_MATCHED"
                and not m.get("substitute")
                and not m.get("waived")
                and not (m['status'] == 'PRESENT_UNREADABLE'
                         and conversion_fids.intersection(m.get('file_ids', [])))
                and not ((conversion_warnings or boundary_warnings) and m['status'] == 'MISSING')):
            blocking.append(m)
    if declared and not direct_ok:
        direct_blockers = [m for m in materials if (m.get('required_reason') or '').startswith('直通条件佐证')]
        blocking.extend(m for m in direct_blockers if m['status'] != 'PRESENT_READABLE_MATCHED')
        if direct_blockers and not any(m in blocking for m in direct_blockers):
            blocking.append(direct_blockers[0])
    manual = bool(conversion_warnings or boundary_warnings) or bool(declared and not direct_ok) or any(
        ("SUBJECT_UNRESOLVED" in m["issues"])
        or ("SUBJECT_CONFLICT" in m["issues"] and m["required"])
        or ("WRONG_MATERIAL_TYPE" in m["issues"] and m["required"])
        for m in materials
    )

    review_result = "RETURN_CORRECTION" if blocking else "PASS_FORMAL"
    # 企业名还是个兜底名（测试2 / data / 材料）：连是谁都不知道，绝不自动放行。
    name_suspect = not identity.looks_like_company_name(company)
    if name_suspect:
        review_result = "RETURN_CORRECTION"
    # 名单 Excel 缺失：不知道企业是否申报直通，不能把「拿不准」混进放行。
    roster_missing = not declared_known
    if roster_missing:
        review_result = "RETURN_CORRECTION"
        manual = True

    company_issues = []
    for m in materials:
        for iss in m["issues"]:
            if iss == "SUBJECT_CONFLICT" and not m["required"]:
                continue
            company_issues.append(iss)

    if name_suspect:
        company_issues.append("CLUSTER_NAME_SUSPECT")
    if roster_missing:
        company_issues.append(rules.ISSUE_ROSTER_MISSING)
    if ht_manual:
        # 高企佐证有拿不准的地方（过期/读不到有效期/名称对不上）：放行但转人工，
        # 原因写在材料的 note 与 high_tech 明细里，另在结论单单独列一段。
        manual = True


    # ---------- 第 3 步补二：自评表有没有盖公章（视觉模型看封面/末页）----------
    # 「盖章」没法靠认字判断：红章压着字，认字连「（盖章）」三个字都常读不出
    # （真实样本：东风模具封面页整页没读出「盖章」，章却盖得好好的）。
    # 只把自评表封面页/末页整页发给视觉模型，问一句「有没有清晰的圆形企业公章」；
    # 与勾选栏共用同一份模型配置。模型判不出来一律转人工，绝不当成「没盖章」。
    seal_docs = [
        {"path": a["doc"]["path"], "pages": a["pages"],
         "spans": [(s["start"], s["end"]) for s in a["info"]["sections"]
                   if s.get("material") == "self_assessment"]}
        for a in analysed
    ]
    seal = _seal_override or selfdeclare.scan_seal(seal_docs)
    seal_status = seal.get("status") or ""
    seal_checked = bool(seal.get("ok"))
    seal_src = seal.get("source") or {}
    seal_info = {
        # 附加字段（契约 additionalProperties 允许）：自评表盖章的判读事实，只陈述不判定
        "status": seal_status or "unknown",
        "status_cn": selfdeclare.seal_cn(seal_status),
        "checked": seal_checked,
        "why": seal.get("why") or "",
        "note": seal.get("reason") or "",
        "file": seal_src.get("file"),
        "page": seal_src.get("page"),
        "file_id": next((a["fid"] for a in analysed
                         if Path(a["doc"]["path"]).name == seal_src.get("file")), None),
    }
    # 没盖章 / 看不清 / 没识别出来：形式审查不敢下结论，转人工（不阻断放行）。
    seal_manual = (not seal_checked) or seal_status in ("no", "unclear")
    if seal_manual:
        manual = True
    # Conversion faults alone must not hold an application with verified evidence.
    # All required materials and every other review gate must already be clear.
    other_manual = bool(boundary_warnings or (declared and not direct_ok) or ht_manual
                        or seal_manual or roster_missing or name_suspect) or any(
        'SUBJECT_UNRESOLVED' in m['issues']
        or (m['required'] and bool({'SUBJECT_CONFLICT', 'WRONG_MATERIAL_TYPE'} & set(m['issues'])))
        for m in materials)
    required_verified = all((m['status'] == 'PRESENT_READABLE_MATCHED'
                             and 'readable' in m.get('shallow_checks', [])
                             and m.get('body_content_verified', False)) or m.get('waived')
                            for m in materials if m.get('required'))
    conversion_hint_only = bool(required_verified and not other_manual
                                and review_result == 'PASS_FORMAL')
    for warning in conversion_warnings:
        warning['requires_manual'] = not conversion_hint_only
    if conversion_warnings:
        manual = other_manual or not conversion_hint_only
    company_issues = sorted(set(company_issues))

    submission_id = "SUB-2026-" + file_id_of(company)[2:10].upper()

    handoff = {
        "schema_version": SCHEMA_VERSION,
        "submission_id": submission_id,
        "company_name": company,
        "review_result": review_result,
        "reviewed_at": now.isoformat(timespec="seconds"),
        "rule_version": RULE_VERSION,
        "identity": {
            "name": anchor["name"] or company,
            "declared_name": company,
            "name_from_license": anchor.get("license_name") or None,
            "aliases": sorted(anchor.get("aliases") or {}),
            "unified_social_credit_code": anchor.get("uscc") or None,
            "identity_confidence": _identity_confidence(anchor, company, recs),
            "anchor_file_id": anchor_fid,
        },
        "application": {
            "direct_pass_requested": bool(declared),
            "review_route": "direct" if declared else "normal",
            "direct_pass_review_status": ("evidence_confirmed" if direct_ok else "pending_manual") if declared else "not_requested",
            "scoring_eligible": not bool(declared) and review_result == 'PASS_FORMAL' and not manual,
            "direct_pass_conditions": declared,
            "declared_from": declared_from,
            "direct_pass_source": direct_source,
            "direct_pass_excel_conditions": excel_declared,
            "direct_pass_attachment_conditions": attachment_conditions,
            "direct_pass_evidence_status": direct_status,
            # 附加字段：这家企业的《审计报告》是不是按直通申报免于核验的
            "audit_report_waived": bool(audit_entry is not None and audit_entry.get("waived")),
            # 免核验来源跟随 Excel 填报或附件识别。
            "audit_report_waived_from": (audit_entry.get("waived_from")
                                         if audit_entry is not None else None),
            "audit_report_waive_note": None,
            # 附加字段保留（契约不删字段）：勾选栏已停用，恒为空
            "self_assessment_marks": {},
            # 附加字段：自评表盖章判读（视觉模型看封面/末页有没有清晰的圆形公章）
            "seal_check": seal_info,
        },
        "materials": materials,
        "company_basic_info": {
            "company_name": company,
            "files_in_package": len(docs),
            "materials_found": len([m for m in materials if m["status"] != "MISSING"]),
        },
        "issues": company_issues,
        "manual_review_required": bool(manual),
        "conversion_warnings": conversion_warnings,
        "self_assessment_boundaries": boundaries,
        "boundary_warnings": boundary_warnings,
        "provenance": {
            "source_archive": (docs[0].get("group") or company) if docs else company,
            "source_entry": None,
            "processing_trace_id": None,
            "file_index": {
                a["fid"]: {"path": str(Path(a["doc"]["path"])), "pages": len(a["pages"]),
                           **({'original_path': a['doc']['original_path']}
                              if a['doc'].get('original_path') else {})}
                for a in analysed
            },
        },
    }

    conclusion = {
        "company": company,
        "submission_id": submission_id,
        "review_result": review_result,
        "seal_check": seal_info,
        "direct_pass_requested": bool(declared),
        "declared_conditions": [rules.DIRECT_CONDITIONS[c]["label"] for c in declared if c in rules.DIRECT_CONDITIONS],
        "direct_c8a": bool(c8a_note),
        "direct_c8a_note": c8a_note,

        "direct_evidence": {
            rules.DIRECT_CONDITIONS[c]["label"]: direct_status.get(c) for c in declared if c in rules.DIRECT_CONDITIONS
        },
        "self_assessment": {
            "read_ok": False,
            "note": "自评表勾选栏已停用：直通取自名单 Excel及实际附件",
            "where": None,
            "page": None,
            "rows": [],
        },
        "ip_check": {
            "required": not bool(declared),
            "found": bool(ip_entry and ip_entry.get('evidence_confirmed')),
            "sections": len(ip_recs),
            "pages": ip_pages,
            "declared": ip_declared,
            "declared_total": ip_declared_total,
            "note": ip_note,
            "where": where_of(ip_entry) if ip_entry is not None else "",
        },
        "direct_notes": {
            m["required_reason"].replace("直通条件佐证：", ""): m.get("note")
            for m in materials
            if (m.get("required_reason") or "").startswith("直通条件佐证") and m.get("note")
        },
        "base_items": [
            {
                "label": m["material_name"],
                "status": m["status"],
                "status_cn": STATUS_CN.get(m["status"], m["status"]),
                "where": where_of(m),
                "nonstandard": m["nonstandard"],
                "note": (m["subject_note"] if m["status"] == "PRESENT_READABLE_UNMATCHED"
                         else (m.get("note") if (m.get("substitute") or m.get("waived")) else None)),
                "substitute": bool(m.get("substitute")),
                "waived": bool(m.get("waived")),
                "waived_reason": m.get("waived_reason"),
            }
            for m in materials if m["required_reason"] == "必备基础材料"
        ],
        "missing": [
            m["material_name"] if m["required_reason"] == "必备基础材料"
            else f'{m["material_name"]}（{m["required_reason"]}）'
            for m in blocking
        ],
        "manual_items": [
            {"material": m["material_name"], "subject": SUBJECT_CN.get(m["subject_status"], m["subject_status"]),
             "note": m["subject_note"], "where": m["source_files"]}
            for m in materials if m["subject_status"] in ("POSSIBLE_ALIAS", "POSSIBLE_TRANSFER", "NEEDS_REVIEW", "OTHER_ENTITY")
        ],
        "high_tech_checks": [
            {"material": m["material_name"], "where": where_of(m),
             **{k: m["high_tech"].get(k) for k in (
                 "form", "has_certificate", "notice_like", "validity",
                 "expiry", "expiry_source", "issue_date", "gr_numbers",
                 "paired", "cert_names", "name_matched",
                 "invalid", "manual", "note")}}
            for m in materials if m.get("high_tech")
        ],
        "substituted_items": [
            {"material": m["material_name"], "note": m["note"],
             "where": "、".join(Path(f).name for f in m["source_files"])}
            # 这一栏原意是“疑似替代件”；佐证形式的说明已经写在直通佐证表格的
            # “说明”列里，不再重复塞进“需人工确认”。
            for m in materials if m.get("note") and m.get("note") != NOTICE_FORM_NOTE
                                 and not m.get("waived")
                                 and not m.get("substitute")
                                 and m["material_type"] != "intellectual_property_evidence"
        ],
        "nonstandard_items": [
            {"material": m["material_name"], "reason": m["nonstandard_reason"], "where": m["source_files"]}
            for m in materials if m["nonstandard"]
        ],
        "all_materials": [
            {"type": m["material_type"], "name": m["material_name"],
             "status": m["status"],
             "status_cn": (WAIVED_CN if m.get("waived")
                           else STATUS_CN.get(m["status"], m["status"])),
             "where": where_of(m),
             "nonstandard": m["nonstandard"]}
            for m in materials
        ],
    }
    # 盖章也进「待人工确认」：放行不受影响，但结论单/汇总表要能单独看到盖章情况
    if seal_manual:
        conclusion["manual_items"].append({
            "material": "自评表（盖章）",
            "subject": None,
            "note": ("自评表未见企业公章" if seal_status == "no"
                     else "自评表盖章看不清" if seal_status == "unclear"
                     else "自评表盖章没能识别：%s" % (seal.get("reason") or "模型不可用")),
            "where": [seal_info.get("file") or ""],
        })

    for warning in boundary_warnings:
        conclusion["manual_items"].append({"material": "自评表范围", "subject": None,
            "note": "自评表边界仍不清楚，相关页不能作为其他佐证，须人工核对。",
            "where": [warning["file"] + " 第" + ",".join(map(str, warning["pending_pages"])) + "页"]})

    for warning in conversion_warnings:
        if warning.get('requires_manual') is False:
            continue
        conclusion['manual_items'].append({
            'material': '合并DOCX', 'subject': None,
            'note': WORD_INCOMPLETE_HINT,
            'where': [warning['original_path']],
        })

    if name_suspect:
        conclusion["missing"].append("企业主体无法确认（材料里没有可用的企业名称，请人工核对）")
    if roster_missing:
        conclusion["missing"].append("企业名单 Excel（未提供或读不出企业名称列，无法判定直通申报）")
        conclusion["manual_items"].append({
            "material": "企业名单 Excel",
            "subject": None,
            "note": "未提供或读不出企业名称列，无法判定直通申报；请补名单后重跑",
            "where": [],
        })
    if ip_note:
        conclusion["ip_note"] = ip_note
    initial_return = handoff['review_result'] == 'RETURN_CORRECTION'
    if not _skip_missing_ai and not initial_return:
        from . import missing_recheck
        ai_report = missing_recheck.recheck(company, analysed, handoff)
        if ai_report is not None:
            if ai_report.get("findings"):
                analysed = missing_recheck.apply_findings(analysed, ai_report["findings"])
                handoff, conclusion = review_company(
                    company, docs, declared=excel_declared if declared_known else None,
                    declared_from=declared_from, ip_declared=ip_declared, now=now,
                    _analysed=analysed,
                    _skip_missing_ai=True, _skip_manual_ai=True)
            unresolved = []
            for mid in ai_report["requested_types"]:
                matched = any(m["material_type"] == mid and m["status"] == "PRESENT_READABLE_MATCHED"
                              for m in handoff["materials"])
                exempt = any(m["material_type"] == mid and (m.get("waived") or m.get("substitute"))
                             for m in handoff["materials"])
                if not matched and not exempt:
                    unresolved.append(mid)
            ai_report["unresolved_types"] = unresolved
            ai_report["final_result"] = handoff["review_result"]
            handoff["ai_missing_recheck"] = ai_report
            conclusion["ai_missing_recheck"] = ai_report
    if not _skip_manual_ai and not initial_return and handoff.get("manual_review_required"):
        from . import manual_recheck
        manual_report = manual_recheck.recheck(company, analysed, handoff)
        previous_missing = handoff.get("ai_missing_recheck")
        if manual_report and manual_report.get("findings"):
            analysed = manual_recheck.apply_findings(analysed, manual_report["findings"])
            handoff, conclusion = review_company(
                company, docs, declared=excel_declared if declared_known else None,
                declared_from=declared_from, ip_declared=ip_declared, now=now,
                _analysed=analysed,
                _skip_missing_ai=True, _skip_manual_ai=True,
                _seal_override=manual_recheck.seal_override(manual_report["findings"]))
            if previous_missing:
                previous_missing["final_result"] = handoff["review_result"]
                handoff["ai_missing_recheck"] = previous_missing
                conclusion["ai_missing_recheck"] = previous_missing
        if manual_report is not None:
            manual_report["final_result"] = handoff["review_result"]
            manual_report["final_manual_review_required"] = handoff["manual_review_required"]
            manual_report["remaining_checks"] = manual_recheck.targets(handoff)
            handoff["ai_manual_recheck"] = manual_report
            conclusion["ai_manual_recheck"] = manual_report
    if not _skip_missing_ai and (initial_return or handoff['review_result'] == 'RETURN_CORRECTION'):
        from . import return_recheck, manual_recheck
        original_report = return_recheck.recheck(company, analysed, handoff)
        if original_report.get('findings'):
            analysed = return_recheck.apply_findings(analysed, original_report['findings'])
            handoff, conclusion = review_company(
                company, docs, declared=excel_declared if declared_known else None,
                declared_from=declared_from, ip_declared=ip_declared, now=now,
                _analysed=analysed, _skip_missing_ai=True, _skip_manual_ai=True,
                _seal_override=manual_recheck.seal_override(original_report['findings']) or _seal_override)
        # New blocking categories created by corrected facts have not been reviewed yet.
        requested = {t['material_type'] for t in original_report.get('checks', [])}
        extra = [t for t in return_recheck.targets(handoff) if t['material_type'] not in requested]
        if extra:
            original_report['complete'] = False
            original_report['status'] = 'incomplete'
            original_report['new_checks'] = extra
        return_recheck.finalize(handoff, conclusion, original_report)
    handoff['application']['scoring_eligible'] = (
        not handoff['application']['direct_pass_requested']
        and handoff['review_result'] == 'PASS_FORMAL'
        and not handoff['manual_review_required'])
    return handoff, conclusion
