import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
os.environ['XSSJ_HOME'] = str(ROOT / '形式审查智能体-V1.7')

from precheck import missing_recheck, review, segment, textract
from report import summary_row
from run_review import card_md


class ReviewClarityTests(unittest.TestCase):
    def test_summary_row_exposes_material_checklist_and_required_count(self):
        h = {
            'company_name': '甲有限公司', 'review_result': 'PASS_FORMAL',
            'application': {'direct_pass_requested': False, 'declared_from': 'excel'},
            'materials': [], 'provenance': {'file_index': {}},
            'material_checklist': [
                {'key': 'self_assessment', 'label': '自评表', 'status': '已提供',
                 'detail': '文件：自评表.pdf', 'required': True},
                {'key': 'intellectual_property_evidence', 'label': '知识产权佐证',
                 'status': '缺失', 'detail': '未找到合格佐证', 'required': True},
            ],
        }
        row = summary_row(h)
        self.assertIn('必备材料项数', row)
        self.assertEqual(row['必备材料项数'], 7)
        self.assertIn('自评表：已提供', row['必备材料核对'])
        self.assertIn('知识产权佐证：缺失', row['必备材料核对'])

    def test_card_md_renders_all_checklist_groups_and_exempt_items(self):
        h = {
            'company_name': '甲有限公司', 'reviewed_at': '2026-11-06',
            'rule_version': 'test', 'review_result': 'PASS_FORMAL',
            'application': {'direct_pass_requested': True, 'declared_from': 'excel'},
            'materials': [], 'provenance': {'file_index': {}},
            'material_checklist': [
                {'key': 'audit_report', 'label': '审计报告', 'status': '不要求',
                 'detail': '直通申报免列', 'required': False},
                {'key': 'direct_evidence', 'label': '直通佐证', 'status': '已提供',
                 'detail': '科技奖励证书', 'required': True},
            ],
        }
        c = {'company': '甲有限公司', 'submission_id': 'S1',
             'review_result': 'PASS_FORMAL', 'direct_pass_requested': True,
             'declared_conditions': [], 'base_items': [], 'direct_evidence': {},
             'missing': [], 'manual_items': [], 'nonstandard_items': [],
             'all_materials': [], 'substituted_items': []}
        card = card_md(h, c)
        self.assertIn('必备材料核对', card)
        self.assertIn('审计报告：不要求', card)
        self.assertIn('直通佐证：已提供', card)
    def test_self_assessment_continuation_does_not_conflict_with_filename(self):
        root = ROOT / '形式审查智能体-V1.7'
        docs = json.loads((root / '工作区/cache/docs_raw.json').read_text(encoding='utf-8'))
        for name in ('自评表2.jpg', '自评表3.jpg'):
            doc = next(d for d in docs if d['name'] == name)
            pages = textract.get_pages(doc['path'])
            info = segment.analyze_file(doc['path'], name, pages)
            self.assertEqual(info['sections'][0]['material'], 'self_assessment')
            self.assertIsNone(info['naming_conflict'], name)

    def test_unavailable_original_review_retains_return_and_requires_manual(self):
        root = ROOT / '形式审查智能体-V1.7'
        docs = json.loads((root / '工作区/cache/docs_raw.json').read_text(encoding='utf-8'))
        with patch('precheck.vision.config', return_value={'enabled': False, 'why': 'test'}):
            handoff, conclusion = review.review_company(
                '武汉市浩达电工器材有限公司', docs,
                declared=['high_tech_enterprise'], declared_from='excel')
        self.assertEqual(handoff['review_result'], 'RETURN_CORRECTION')
        self.assertFalse(handoff['ai_return_recheck']['complete'])
        self.assertTrue(handoff['manual_review_required'])
        self.assertIn('product_description', [t['material_type'] for t in handoff['ai_return_recheck']['checks']])
        self.assertEqual(sum('部分退回原因尚未完成核对' in item['note']
                             for item in conclusion['manual_items']), 1)
        row = summary_row(handoff)
        self.assertIn('已查看 0/', row['缺失/不可用'])
        self.assertIn('部分退回原因尚未完成核对', row['待人工确认原因'])
        card = card_md(handoff, conclusion)
        self.assertIn('部分退回原因尚未完成核对', card)
        self.assertIn('主导产品说明', card)

    def test_real_other_document_keeps_filename_conflict(self):
        from precheck import rules
        breakdown = {'self_assessment': {'file': 10}, 'business_license': {'file': 0}}
        for mid in rules.MATERIALS:
            breakdown.setdefault(mid, {'file': 0})
        conflict = segment.naming_conflict('business_license', '自评表2.jpg', breakdown)
        self.assertEqual(conflict['filename_suggests'], 'self_assessment')

    def test_original_certificate_repairs_false_expiry_and_audit_demand(self):
        from precheck import return_recheck
        docs = json.loads((ROOT / '形式审查智能体-V1.7/工作区/cache/docs_raw.json').read_text(encoding='utf-8'))
        company = '武汉市浩达电工器材有限公司'
        analysed = []
        for i, doc in enumerate(docs):
            pages = textract.get_pages(doc['path'])
            info = segment.analyze_file(doc['path'], doc['name'], pages)
            if doc['name'] == '高新技术企业.jpg':
                pages = [{'page': 1, 'text': '高新技术企业证书\n企业名称：'+company+
                          '\n证书编号GR200042000001\n发证时间2000年12月19日\n有效期三年'}]
                info['sections'] = [{'start': 1, 'end': 1, 'material': 'high_tech_certificate', 'score': 95}]
                info['naming_conflict'] = None
                cert_fid = str(i)
            analysed.append({'doc': doc, 'pages': pages, 'info': info, 'fid': str(i)})
        seal = {'ok': True, 'status': 'yes', 'source': {'file': '自评表1.jpg', 'page': 1}}
        with patch('precheck.vision.config', return_value={'enabled': False}):
            initial, _ = review.review_company(company, docs, declared=['high_tech_enterprise'],
                declared_from='excel', _analysed=analysed, _skip_missing_ai=True,
                _skip_manual_ai=True, _seal_override=seal)
            self.assertFalse(initial['application']['audit_report_waived'])
            def original_report(co, aa, hh):
                return {'complete': True, 'checks': return_recheck.targets(hh), 'findings': [{
                    'material_type': 'high_tech_certificate', 'file_id': cert_fid,
                    'file': '高新技术企业.jpg', 'page': 1,
                    'evidence_text': '高新技术企业证书\n企业名称：'+company+
                         '\n证书编号GR202542000001\n发证时间2025年12月19日\n有效期三年'}]}
            with patch.object(return_recheck, 'recheck', side_effect=original_report):
                h, c = review.review_company(company, docs, declared=['high_tech_enterprise'],
                    declared_from='excel', _analysed=analysed, _seal_override=seal)
        self.assertTrue(h['application']['audit_report_waived'])
        self.assertFalse(any('审计报告' in item for item in c['missing']))
        cert = next(m for m in h['materials'] if m.get('high_tech'))['high_tech']
        self.assertTrue(cert['has_certificate'])
        self.assertEqual(cert['expiry'], '2028-12-19')
        self.assertEqual(cert['issue_date'], '2025-12-19')
        self.assertNotIn('GR200042000001', cert['gr_numbers'])
        self.assertEqual(h['review_result'], 'RETURN_CORRECTION')  # 独立产品说明仍缺失

    def test_found_product_recalculates_pass_but_partial_review_forces_return(self):
        from precheck import return_recheck
        docs = json.loads((ROOT / '形式审查智能体-V1.7/工作区/cache/docs_raw.json').read_text(encoding='utf-8'))
        company = '武汉市浩达电工器材有限公司'
        analysed = [{'doc': d, 'pages': textract.get_pages(d['path']),
                     'info': segment.analyze_file(d['path'], d['name'], textract.get_pages(d['path'])),
                     'fid': str(i)} for i, d in enumerate(docs)]
        extra = dict(docs[-1], name='产品附件.jpg')
        analysed.append({'doc': extra, 'fid': 'product-test',
            'pages': [{'page': 1, 'text': ''}],
            'info': {'doc_type': None, 'naming_conflict': None,
                     'sections': [{'start': 1, 'end': 1, 'material': None, 'score': 0}]}})
        hit = {'material_type': 'product_description', 'file_id': 'product-test',
               'file': '产品附件.jpg', 'page': 1,
               'evidence_text': company+'\n主导产品说明\n本企业生产电工绝缘器材，包括绝缘板、绝缘管等，'
                                '主要用于电机和电气设备的绝缘保护，提供加工与定制服务。'}
        seal = {'ok': True, 'status': 'yes', 'source': {'file': '自评表1.jpg', 'page': 1}}
        for complete in (True, False):
            with self.subTest(complete=complete), patch('precheck.vision.config', return_value={'enabled': False}), \
                 patch.object(return_recheck, 'recheck', return_value={
                     'complete': complete, 'checks': [{'material_type': 'product_description'}],
                     'findings': [hit], 'pages_checked': 1, 'total_pages': 2,
                     'original_result': 'RETURN_CORRECTION'}):
                h, c = review.review_company(company, docs+[extra], declared=['high_tech_enterprise'],
                    declared_from='excel', _analysed=analysed, _seal_override=seal)
                self.assertEqual(c['missing'], [])
                self.assertEqual(h['review_result'], 'PASS_FORMAL' if complete else 'RETURN_CORRECTION')
                self.assertEqual(h['manual_review_required'], not complete)
                self.assertEqual('部分退回原因尚未完成核对' in summary_row(h)['待人工确认原因'], not complete)

    def test_credit_report_license_excerpt_cannot_supply_product_description(self):
        root = ROOT / '形式审查智能体-V1.7'
        docs = json.loads((root / '工作区/cache/docs_raw.json').read_text(encoding='utf-8'))
        doc = next(d for d in docs if '信用中国' in d['name'])
        pages = textract.get_pages(doc['path'])
        analysed = [{'doc': doc, 'pages': pages,
                     'info': segment.analyze_file(doc['path'], doc['name'], pages),
                     'fid': 'credit-report'}]
        finding = [{'file_id': 'credit-report', 'page': 5,
                    'material_type': 'product_description',
                    'evidence_text': '武汉市浩达电工器材有限公司；行政许可决定文书名称：营业执照；许可内容：绝缘材料、电工器材的生产销售'}]
        changed = missing_recheck.apply_findings(analysed, finding)
        self.assertEqual(changed[0]['info']['sections'], analysed[0]['info']['sections'])
        self.assertEqual(changed[0]['pages'][4]['text'], analysed[0]['pages'][4]['text'])


if __name__ == '__main__':
    unittest.main()
