# -*- coding: utf-8 -*-
"""全量运行形式审查：61 家企业 → 交接包 + 结论单 + 汇总表。

产物：
  3 审查结果/<日期>（第N次·X家）\          这一轮单独一个文件夹
      结论单/<企业>.md                     一家一页的结论（给人看）
      数据包（给打分端）/handoff/<企业>.json 交接包（给打分端，符合 formal_review.v1）
      数据包（给打分端）/handoff/_all.json   交接包合集
      数据包（给打分端）/汇总表.csv、汇总表.md 备用格式（给人看的正式汇总表是 汇总表.xlsx）
      数据包（给打分端）/本次运行统计.txt     本轮统计
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from precheck import paths, review, rules, selfdeclare, checklist
from precheck import company_batch
from precheck.atomic_cache import write_text
from report import WAIVED_CN, attach_registration_places
from precheck.review import conversion_requires_manual, WORD_INCOMPLETE_HINT
import roster

CACHE = paths.CACHE_DIR
OUT = paths.OUTPUT_DIR

MARK_CN = {
    "check": "✅ 已勾选",
    "cross": "➖ 划叉（不符合）",
    "none": "⬜ 未标记",
    "unknown": "⚠️ 看不清",
}

RESULT_CN = {"PASS_FORMAL": "形式审查通过", "RETURN_CORRECTION": "退回补正"}


def _same_name(a, b) -> bool:
    """两个企业名是否同一个（忽略括号全半角、空格差异）。"""
    norm = lambda s: "".join(ch for ch in str(s or "") if ch not in " \u3000()（）")
    return bool(norm(a)) and norm(a) == norm(b)


def _only_filter(argv) -> list:
    """--only "甲,乙" / --only 甲：只重跑指定企业（改规则后复核用，不影响别家结果）。"""
    out = []
    for i, a in enumerate(argv):
        if a == "--only" and i + 1 < len(argv):
            out += [x.strip() for x in argv[i + 1].split(",") if x.strip()]
        elif a.startswith("--only="):
            out += [x.strip() for x in a.split("=", 1)[1].split(",") if x.strip()]
    return out


def card_md(h, c):
    L = []
    L.append(f"# 形式审查结论单")
    L.append("")
    L.append(f"| 项目 | 内容 |")
    L.append(f"| --- | --- |")
    L.append(f"| 企业名称 | **{c['company']}** |")
    L.append(f"| 受理编号 | {c['submission_id']} |")
    shown_result = ('待人工确认' if (conversion_requires_manual(h) or h.get('boundary_warnings')) and c['review_result'] == 'PASS_FORMAL'
                    else RESULT_CN.get(c['review_result'], c['review_result']))
    L.append(f"| 审查结论 | **{shown_result}** |")
    L.append(f"| 是否申请直通 | {'是' if c['direct_pass_requested'] else '否'} |")
    _seal = c.get("seal_check") or {}
    # 盖章不单独列：只在「有问题」（未见 / 看不清 / 没识别出来）时写一行。
    if _seal and (_seal.get("status") or "unknown") != "yes":
        L.append("| 自评表盖章 | %s（%s 第 %s 页，视觉模型判读） |"
                 % (selfdeclare.seal_cn(_seal.get("status")),
                    _seal.get("file") or "—", _seal.get("page") or "—"))
    L.append(f"| 直通申报来源 | {review.direct_source_label(h.get('application') or {})} |")
    if c["direct_pass_requested"]:
        L.append(f"| 申报的直通条件 | {'、'.join(c['declared_conditions'])} |")
    L.append(f"| 审查时间 | {h['reviewed_at']} |")
    # 规则版本号也盖在结论单上：这份单子是要给企业/窗口看的（已定下来的事 第 3 条），
    # 出了争议得能一眼说出「这是哪一版规则出的」（已定下来的事 第 12 条）。
    L.append(f"| 规则版本号 | {h.get('rule_version') or ''} |")
    L.append("")

    # 更名企业：申报名称与营业执照现用名不同，结论单里必须让业务人员一眼看到
    ident = h.get("identity") or {}
    declared = ident.get("declared_name") or c["company"]
    lic = ident.get("name_from_license")
    if lic and not _same_name(lic, declared):
        L.append(f"> **企业更名提示**：营业执照现用名称为 **{lic}**，"
                 f"与申报名称 **{declared}** 不同；材料中已见《名称变更登记通知书》，"
                 f"本轮按同一企业处理。")
        L.append("")
    checklist_items = checklist.items(h)
    L.append("## 一、必备材料核对（%d 项）" % sum(1 for item in checklist_items if item.get("required")))
    L.append("")
    L.append("| 材料 | 状态 | 说明 |")
    L.append("| --- | --- | --- |")
    for item in checklist_items:
        L.append("| %s | %s | %s |" % (item.get("label", ""), item.get("status", ""), item.get("detail", "")))
    L.append("")
    L.append("必备材料核对：%s" % checklist.summary(h))
    L.append("")
    L.append("## 附、材料明细")
    L.append("")
    L.append("| 材料 | 状态 | 位置 | 备注 |")
    L.append("| --- | --- | --- | --- |")
    for b in c["base_items"]:
        if b.get("waived"):
            flag, st_cn = "✅", WAIVED_CN
        elif b.get("substitute"):
            flag, st_cn = "✅", "已提供财务替代材料"
        else:
            flag = "✅" if b["status"] == "PRESENT_READABLE_MATCHED" else "❌"
            st_cn = b["status_cn"]
            if (conversion_requires_manual(h) or h.get('boundary_warnings')) and b['status'] == 'MISSING':
                flag, st_cn = '⚠️', (WORD_INCOMPLETE_HINT if conversion_requires_manual(h) else '待人工核对（自评表范围未确认）')
        note = b["note"] or ("非标材料" if b["nonstandard"] else "")
        L.append(f"| {b['label']} | {flag} {st_cn} | {b['where']} | {note} |")
    L.append("")

    if c["direct_pass_requested"]:
        L.append("## 二、直通条件佐证")
        L.append("")
        L.append("| 申报条件 | 佐证状态 | 说明 |")
        L.append("| --- | --- | --- |")
        notes = c.get("direct_notes") or {}
        for k, v in c["direct_evidence"].items():
            st = review.STATUS_CN.get(v, v)
            flag = "✅" if v == "PRESENT_READABLE_MATCHED" else "❌"
            L.append(f"| {k} | {flag} {st} | {notes.get(k) or ''} |")
        L.append("")
    ht = c.get("high_tech_checks") or []
    if ht:
        L.append("## 二·附、高新技术企业佐证的认定（有效期 / 企业名称 / 备案公告须带编号）")
        L.append("")
        L.append("| 佐证形式 | 证书编号 | 材料上写的企业名 | 发证日期 | 有效期至 | 有效期依据 | 判定 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- |")
        for x in ht:
            if x.get("has_certificate"):
                form = "证书"
            elif x.get("notice_like"):
                form = "备案公告/名单"
            else:
                form = "证书/其他"
            nums = x.get("gr_numbers") or []
            num = (nums[0] + ("（共%d个）" % len(nums) if len(nums) > 1 else "")) if nums else "—"
            names = "、".join(x.get("cert_names") or []) or "—"
            src = {"printed": "票面印的到期日", "issue_date": "发证日期+3年",
                   "none": "材料上未印有效期"}.get(x.get("expiry_source"), "—")
            if x.get("invalid"):
                verdict = "❌ 佐证无效"
            elif x.get("validity") == "expired":
                verdict = "⚠️ 已过期（转人工）"
            elif x.get("validity") == "valid":
                verdict = "✅ 在有效期内"
            else:
                if x.get("notice_like") and not x.get("has_certificate"):
                    verdict = "— 公告/名单未载明"
                elif x.get("expiry_source") == "none" and x.get("issue_date"):
                    verdict = "⚠️ 材料上未印有效期（转人工）"
                else:
                    verdict = "⚠️ 有效期读不到（转人工）"
            if x.get("name_matched") is False:
                verdict += "；材料上未见本企业名"
            L.append("| %s | %s | %s | %s | %s | %s | %s |"
                     % (form, num, names, x.get("issue_date") or "—",
                        x.get("expiry") or "—", src, verdict))
        for x in ht:
            if x.get("note"):
                L.append("- %s：%s｜文件：%s" % (x["material"], x["note"], x["where"]))
        L.append("")
        L.append("> 比对的基准日＝运行智能体的当天（规则库 `HIGH_TECH_REF_DATE` 留空时）。"
                 "形式审查只陈述事实，不判断能不能走直通。")
        L.append("")
    ip = c.get("ip_check") or {}
    if ip.get("required"):
        L.append("## 三、知识产权（非直通企业应提供）")
        L.append("")
        if ip.get("found"):
            L.append(f"- 已识别 **{ip.get('sections') or 0} 份**（共 {ip.get('pages') or 0} 页）：{ip.get('where') or '—'}")
        else:
            L.append(f"- **未识别到**：{ip.get('note') or ''}")
        L.append("")

    original_review = c.get('ai_return_recheck')
    if original_review:
        L.extend(['## 退回原因原件复核', '',
                  '- 状态：%s；已查看原件 %s/%s 页。' % (
                      '已完成' if original_review.get('complete') else '复核未完成，需人工确认',
                      original_review.get('pages_checked', 0), original_review.get('total_pages', 0))])
        for check in original_review.get('checks', []):
            L.append('- 《%s》：%s；原状态 %s → 重审状态 %s。' % (
                rules.MATERIALS[check['material_type']]['label'],
                '原件已逐页核对' if check.get('checked') else '原件核对未完成',
                '、'.join(review.STATUS_CN.get(s, s) for s in check.get('original_statuses', [])),
                '、'.join(review.STATUS_CN.get(s, s) for s in check.get('final_statuses', []))))
        for hit in original_review.get('findings', []):
            L.append('- 原件定位：《%s》，%s 第 %s 页；事实修正后已重新运行审查规则。' % (
                rules.MATERIALS[hit['material_type']]['label'], hit['file'], hit['page']))
        if not original_review.get('complete'):
            if (original_review.get('original_result') or c.get('review_result')) == 'RETURN_CORRECTION':
                L.append('- 部分退回原因尚未完成核对，请人工查看已有材料；当前按原结论保留退回补正。')
            else:
                L.append('- 部分材料尚未完成核对，请人工查看已有材料；当前标记为待人工确认，不改变当前形式审查结论。')
        L.append('')
    ai = c.get("ai_missing_recheck")
    if ai:
        L.append("## 企业材料复核")
        L.append("")
        original = ai.get("original_result") or c["review_result"]
        L.append("- 原结论：%s；复核后：%s。" % (
            RESULT_CN.get(original, original), RESULT_CN.get(c["review_result"], c["review_result"])))
        L.append("- 已查看候选 %s/%s 页。" % (ai.get("pages_checked", 0), ai.get("total_pages", 0)))
        for hit in ai.get("findings", []):
            L.append("- 定位《%s》：%s 第 %s 页；定位后已交原审查规则重新核验。" %
                     (rules.MATERIALS[hit["material_type"]]["label"], hit.get("file", ""), hit["page"]))
        if ai.get("unresolved_types"):
            L.append("- 未定位到独立的%s原件；该项仍列在下方补正清单。未定位不等于确定未提交。" %
                     "、".join("《%s》" % rules.MATERIALS[mid]["label"] for mid in ai["unresolved_types"]))
        if ai.get("budget_exhausted"):
            L.append("- 已达到本次复核页数或时间上限，未对全部附件逐页调用 AI。")
        if ai.get("status") == "unavailable" or ai.get("errors"):
            L.append("- 部分材料尚未完成核对，请人工查看已有材料后确定是否缺件。")
        L.append("")
    manual_ai = c.get("ai_manual_recheck")
    if manual_ai:
        L.append("## AI 待人工事项复核")
        L.append("")
        L.append("- 针对待人工事项原件页复核：已查看 %s 页，候选共 %s 页。" %
                 (manual_ai.get("pages_checked", 0), manual_ai.get("total_pages", 0)))
        for hit in manual_ai.get("findings", []):
            L.append("- 复核《%s》：%s 第 %s 页；原件转录已交原规则重审。" %
                     (rules.MATERIALS[hit["material_type"]]["label"], hit.get("file", ""), hit["page"]))
        L.append("- 复核后：%s；%s。" % (RESULT_CN.get(c["review_result"], c["review_result"]),
                 "仍需人工确认" if manual_ai.get("final_manual_review_required") else "本轮待人工事项已由原规则核实"))
        if manual_ai.get("reason"):
            L.append("- "+manual_ai["reason"])
        if manual_ai.get("budget_exhausted") or manual_ai.get("errors") or manual_ai.get("status") == "unavailable":
            L.append("- 部分材料尚未完成核对，请人工查看已有材料后确定实际情况。")
        L.append("")
    L.append("## 四、需要企业补正的内容")
    L.append("")
    if c.get("direct_c8a_note"):
        L.append(f"- **直通申报待核实**：{c['direct_c8a_note']}")
    if c["missing"]:
        for m in c["missing"]:
            L.append(f"- 缺 **{m}** 或该材料不可用")
    if not c["missing"] and not c.get("direct_c8a_note"):
        L.append("- 无")
    L.append("")
    manual_lines = []
    for mi in c["manual_items"]:
        where = "、".join(Path(x).name for x in mi["where"]) or "—"
        parts = [x for x in (mi.get("subject") or "", mi.get("note") or "") if x]
        manual_lines.append(f"- **{mi['material']}**：{'｜'.join(parts) or '需人工确认'}｜文件：{where}")
    for si in c.get("substituted_items", []):
        manual_lines.append(f"- **{si['material']}**：{si['note']}｜文件：{si['where']}")
    if manual_lines:
        L.append("## 五、需人工确认（已标记，不改变自动结论）")
        L.append("")
        L.extend(manual_lines)
        L.append("")
    if c["nonstandard_items"]:
        L.append("## 六、非标材料提示（形式审查通过，但须转告打分端）")
        L.append("")
        for ni in c["nonstandard_items"]:
            L.append(f"- **{ni['material']}**：{ni['reason']}｜文件：{('、'.join(Path(x).name for x in ni['where']) or '—')}")
        L.append("")
    L.append("## 附、材料清单（全部）")
    L.append("")
    L.append("| 材料类型 | 材料名 | 状态 | 文件 |")
    L.append("| --- | --- | --- | --- |")
    for m in c["all_materials"]:
        L.append(f"| {m['type']} | {m['name']} | {m['status_cn']} | {m['where']} |")
    L.append("")
    L.append("---")
    L.append("")
    L.append("> 本单只做形式审查（材料齐不齐、能不能读、是不是这家企业的、在原件哪一页）。")
    L.append("> 不打分、不判断直通资格是否成立；非标材料是否可用由打分端决定。")
    return "\n".join(L)


def _ip_cell(c, h=None) -> str:
    """汇总表里的「知识产权」一格：直通企业不要求；非直通企业如实写认出来几项。"""
    if h is not None:
        return checklist.ip_status(h)
    ip = c.get("ip_check") or {}
    if not ip.get("required"):
        return "不要求（直通）"
    if ip.get("found"):
        return "已识别 %d 项" % (ip.get("sections") or 0)
    return "未识别到"


def execute_batch(run, state, jobs, workers, initial_errors=None):
    """Commit each company independently; failures never masquerade as handoffs."""
    from precheck import batch_state
    failures, ready = [], []
    for job in jobs:
        why = (initial_errors or {}).get(job['company']) or batch_state.verify_sources(job)
        if why:
            failures.append({'company': job['company'], 'error': why, 'type': 'SourceChanged'})
        else:
            ready.append(job)
    for index, h, c in company_batch.iter_reviews(ready, run.data_pkg / '复核记录', workers,
                                                failures=failures):
        co = ready[index]['company']
        try:
            card = card_md(h, c)
            write_text(run.cards / f'{co}.md', card)
            write_text(run.handoff / f'{co}.json', json.dumps(h, ensure_ascii=False, indent=1))
        except OSError:
            raise  # Output storage failures affect the batch infrastructure.
        except Exception as exc:
            failures.append({'company': co, 'error': '本企业结果生成失败，请单独补审。',
                             'type': type(exc).__name__})
        else:
            batch_state.finish(state, co)
            batch_state.save(run.root, state)
    for failure in failures:
        co = failure['company']
        batch_state.finish(state, co, failure['error'], failure['type'])
        write_text(run.cards / f'{co}.md', '# 审查未完成\n\n' + failure['error'] +
                   '\n\n本企业尚无正式审查结论，请在程序结果页面单独补审。\n')
    batch_state.save(run.root, state)
    successful = []
    for job in state['jobs']:
        co = job['company']
        if state['companies'][co]['status'] == 'completed':
            successful.append(json.loads((run.handoff / f'{co}.json').read_text(encoding='utf-8')))
    write_text(run.handoff / '_all.json', json.dumps(successful, ensure_ascii=False, indent=1))


def refresh_retry_job(job, roster_names):
    """Reload saved archive inputs for one failed company before its retry."""
    from precheck import batch_state
    import ingest

    docs = job.get('docs', [])
    archives = list(dict.fromkeys(
        doc.get('source_archive_path') or
        (doc.get('path') if doc.get('ingest_error') and
         Path(doc.get('path', '')).suffix.lower() == '.zip' else None)
        for doc in docs))
    archives = [path for path in archives if path]
    if not archives:
        batch_state.refresh_sources(job)
        return job

    archive_set = set(archives)
    refreshed = [doc for doc in docs if doc.get('source_archive_path') not in archive_set
                 and not (doc.get('ingest_error') and doc.get('path') in archive_set)]
    for archive in archives:
        source = Path(archive)
        previous = [doc for doc in docs if doc.get('source_archive_path') == archive
                    or (doc.get('ingest_error') and doc.get('path') == archive)]
        forced = next((doc['source_archive_company'] for doc in previous
                       if doc.get('source_archive_company')), None)
        source_names = {doc['source_company'] for doc in previous if doc.get('source_company')}
        source_names.update(name for doc in previous for name in doc.get('source_companies', []))
        context = {'source_archive_company': forced, 'source_companies': sorted(source_names)}
        if not source.is_file():
            refreshed.append(dict(context, **{'company': job['company'], 'path': str(source), 'name': source.name,
                              'ext': 'zip', 'source_archive_path': str(source),
                              'ingest_error': '原批次压缩包已无法读取，请恢复该文件后补审'}))
            continue
        current = ingest.collect(roster_names, [], entries=[source],
                                 archive_companies={str(source.resolve()): forced} if forced else None)
        matched = []
        for doc in current:
            if doc.get('company') == job['company'] or doc.get('source_company') in source_names:
                matched.append(ingest.prepare_review_doc(dict(doc, company=job['company']), paths.WORK_DIR))
        if not matched:
            matched.append(dict(context, **{'company': job['company'], 'path': str(source), 'name': source.name,
                            'ext': 'zip', 'source_archive_path': str(source),
                            'ingest_error': '原批次压缩包中未找到该企业可读取的材料'}))
        refreshed.extend(matched)
    job['docs'] = refreshed
    batch_state.refresh_sources(job)
    return job


def publish_summary(run, state):
    from precheck import batch_state
    from report import load_handoffs, summary_row
    handoffs = batch_state.report_handoffs(run.root, state, load_handoffs(run))
    attach_registration_places(handoffs, state.get('roster') or {})
    by_name = {h['company_name']: h for h in handoffs}
    handoffs = [by_name[n] for n in roster.order_companies(list(by_name), state.get('roster') or {})]
    rows = []
    for h in handoffs:
        r = summary_row(h)
        rows.append({'企业名称': r['企业名称'], '企业注册地': r['企业注册地'],
                     '结论': '放行' if r['结论'] == '形式审查通过' else r['结论'],
                     '是否申请直通': r['是否申请直通'], '申报的直通条件': r['申报的直通条件'],
                     '直通判定来源': r['直通判定来源'],
                     '缺失/不可用': r['缺失/不可用'], '待人工确认': str(r['待人工确认条数']),
                     '知识产权': r['知识产权'], '必备材料项数': r['必备材料项数'],
                     '必备材料核对': r['必备材料核对'], '非标材料': str(r['非标材料条数']),
                     '文件数': str(r['材料份数'])})
    if not rows:
        raise ValueError('本批没有企业任务，无法生成汇总表')
    import io
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader(); writer.writerows(rows)
    write_text(run.data_pkg / '汇总表.csv', '\ufeff' + stream.getvalue())
    cols = list(rows[0])
    md = [f'# 形式审查汇总表（{len(rows)} 家）', '',
          '| ' + ' | '.join(cols) + ' |', '| ' + ' | '.join('---' for _ in cols) + ' |']
    md += ['| ' + ' | '.join(str(row[k]).replace('|', '/') for k in cols) + ' |' for row in rows]
    write_text(run.data_pkg / '汇总表.md', '\n'.join(md) + '\n')
    counts = Counter(r['结论'] for r in rows)
    text = ('批次状态：%s\n企业总数：%s\n审查未完成：%s\n形式审查通过：%s\n退回补正：%s\n' %
            (batch_state.status(state), len(rows), counts.get('审查未完成', 0),
             counts.get('放行', 0), counts.get('退回补正', 0)))
    write_text(run.run_stats, text)
    print(text, flush=True)
    return rows


def main():
    from precheck import batch_state
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--retry-failed', type=Path)
    parser.add_argument('--only', action='append', default=[])
    args = parser.parse_args()
    only = [x.strip() for value in args.only for x in value.split(',') if x.strip()]
    settings = company_batch.load_settings(paths.WORK_DIR)
    initial_errors = {}
    if args.retry_failed:
        run = paths.RunLayout(args.retry_failed.resolve())
        state = batch_state.load(run.root)
        if not state:
            raise ValueError('未找到可补审的批次记录')
        jobs = batch_state.retry_jobs(state, only)
        if not jobs:
            print('没有需要补审的失败企业。', flush=True)
            return 0
        run.mkdirs()
        companies = (state.get('roster') or {}).get('companies') or {}
        roster_names = list(companies) if isinstance(companies, dict) else list(companies)
        jobs = [refresh_retry_job(job, roster_names) for job in jobs]
        print('仅补审失败企业：%s 家；已有成功结果保留。' % len(jobs), flush=True)
    else:
        docs_path = CACHE / 'docs_raw.json'
        if not docs_path.exists():
            raise FileNotFoundError('还没收集材料，请先导入材料。')
        docs = json.loads(docs_path.read_text(encoding='utf-8'))
        roster_path = paths.find_roster()
        roster_data = roster.read_roster(roster_path) if roster_path else {}
        available = bool(roster_data.get('companies'))
        declared_map = roster.declared_map(roster_data) if available else {}
        ip_map = roster.ip_map(roster_data) if available else {}
        companies = roster.order_companies(list(dict.fromkeys(d['company'] for d in docs)), roster_data)
        if only:
            companies = [c for c in companies if c in only]
        if not companies:
            raise ValueError('没有可审查的企业材料。')
        run = paths.RunLayout(paths.begin_run(len(companies))).mkdirs()
        paths.reset_dir(run.handoff)
        paths.reset_dir(run.cards)
        jobs = [{'company': co, 'docs': [d for d in docs if d['company'] == co],
                 'declared': declared_map.get(co, []) if available else None,
                 'declared_from': 'excel' if available else 'unknown',
                 'ip_declared': ip_map.get(co) if available else None} for co in companies]
        state = batch_state.create(run.root, jobs, roster_data)
        notes_file = paths.CACHE_DIR / 'cluster_notes.json'
        state['cluster_notes'] = json.loads(notes_file.read_text(encoding='utf-8')) if notes_file.exists() else []
        batch_state.save(run.root, state)
        failure_file = paths.CACHE_DIR / 'prebuild_failures.json'
        if failure_file.is_file():
            initial_errors = {f['company']: '文本识别阶段未完成：' + f['error']
                              for f in json.loads(failure_file.read_text(encoding='utf-8'))}
    print('这一轮的结果文件夹：%s' % run.root.name, flush=True)
    workers = settings['company_concurrency']
    print('企业复核并发上限：%s；本批实际最多同时 %s 家' % (workers, min(workers, len(jobs))), flush=True)
    execute_batch(run, state, jobs, workers, initial_errors)
    publish_summary(run, state)
    return 0


if __name__ == '__main__':
    sys.exit(main() or 0)
