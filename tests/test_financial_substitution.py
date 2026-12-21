import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
os.environ.setdefault('XSSJ_HOME', str(ROOT / '形式审查智能体-V1.7'))
from precheck import checklist, review
from report import manual_items
from run_review import card_md


class FinancialSubstitutionTests(unittest.TestCase):
    def run_review(self, material='financial_statement', pages=2, title_split=False):
        company = '武汉测试科技有限公司'
        text = company + '\n资产负债表 营业收入 利润总额 研发费用\n' + '财务数据说明' * 30
        doc = {'path': str(ROOT / '测试财务.pdf'), 'name': '测试财务.pdf'}
        analysed = [{'doc': doc, 'fid': 'finance',
                     'pages': [{'page': i + 1, 'text': text} for i in range(pages)],
                     'info': {'doc_type': material, 'naming_conflict': None,
                              'sections': [{'start': 1, 'end': pages, 'material': material,
                                            'score': 95, 'title_split': title_split}]}}]
        with patch('precheck.vision.config', return_value={'enabled': False}):
            return review.review_company(company, [doc], declared=[], declared_from='excel',
                _analysed=analysed, _skip_missing_ai=True, _skip_manual_ai=True,
                _seal_override={'ok': True, 'status': 'yes',
                    'source': {'file': '自评表.pdf', 'page': 1}})

    def test_accepted_financial_substitutes_do_not_require_manual_review(self):
        for mid in ('financial_statement', 'tax_filing_statement'):
            with self.subTest(mid=mid):
                h, c = self.run_review(mid)
                audit = next(m for m in h['materials'] if m['material_type'] == 'audit_report')
                self.assertTrue(audit['substitute'])
                self.assertFalse(h['manual_review_required'])
                self.assertFalse(any(x['material'] == '审计报告' for x in manual_items(h)))
                item = next(x for x in checklist.items(h) if x['key'] == 'audit_report')
                self.assertEqual(item['status'], '已提供')
                self.assertNotIn('人工', item['detail'])
                self.assertFalse(any(x['material'] == '审计报告' for x in c['substituted_items']))
                self.assertNotIn('需人工复核', card_md(h, c))

    def test_incidental_single_page_does_not_replace_audit(self):
        h, _ = self.run_review(pages=1)
        audit = next(m for m in h['materials'] if m['material_type'] == 'audit_report')
        self.assertFalse(audit.get('substitute'))
        self.assertIn('MISSING_REQUIRED', audit['issues'])

    def test_substitution_does_not_hide_independent_subject_issue(self):
        h, _ = self.run_review()
        audit = next(m for m in h['materials'] if m['material_type'] == 'audit_report')
        audit['subject_status'] = 'NEEDS_REVIEW'
        audit['subject_note'] = '企业主体需核对'
        self.assertTrue(any('企业主体需核对' in x['reasons'] for x in manual_items(h)))


if __name__ == '__main__':
    unittest.main()
