import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from precheck import segment, review, checklist, manual_recheck


class UpdatedRulesTests(unittest.TestCase):
    def test_combined_pdf_splits_short_profile_title_after_license(self):
        for title in ('公司简介', '产品介绍'):
            pages = [
                {'page': 1, 'text': '创新型中小企业自评表\n企业名称：武汉测试科技有限公司'},
                {'page': 2, 'text': '营业执照\n统一社会信用代码：91420100123456789A\n成立日期：2020年1月1日\n登记机关：武汉市市场监督管理局\n注册资本：100万元'},
                {'page': 3, 'text': title},
            ]
            sections = segment.segment_pages(pages, '测试企业-其他附件.pdf')
            by_page = {p: s['material'] for s in sections for p in range(s['start'], s['end'] + 1)}
            self.assertEqual(by_page, {1: 'self_assessment', 2: 'business_license', 3: 'product_description'})

    def test_similar_title_is_not_an_introduction(self):
        for title in ('产品介绍材料目录', '公司简介提交要求', '企业介绍材料清单'):
            self.assertFalse(segment.product_profile_body(title))
            self.assertFalse(segment.product_profile_body('附件提交要求', title + '.pdf'))

    def test_profile_body_may_mention_a_list(self):
        self.assertTrue(segment.product_profile_body('公司简介\n我公司荣誉清单包括多项奖励。'))

    def test_profile_titles_are_sufficient(self):
        for title in ('公司简介', '企业简介', '企业介绍', '公司介绍', '产品说明', '产品介绍'):
            for text, name in ((title + '\n武汉测试科技有限公司', '附件.pdf'),
                               ('武汉测试科技有限公司\n本企业成立于2020年。', title + '.pdf')):
                with self.subTest(title=title, name=name):
                    kind, score, _, bd = segment.classify(text, name)
                    self.assertEqual(kind, 'product_description')
                    self.assertGreaterEqual(score, segment.MIN_SCORE)
                    self.assertIsNone(segment.naming_conflict(kind, name, bd))

    def test_real_license_is_not_overridden_by_profile_filename(self):
        text = '营业执照\n统一社会信用代码：91420100123456789A\n名称：武汉测试科技有限公司\n登记机关：武汉市市场监督管理局\n经营范围：技术服务'
        self.assertEqual(segment.classify(text, '公司简介.pdf')[0], 'business_license')

    def test_profile_title_is_body_evidence(self):
        self.assertTrue(review._material_body_verified('product_description',
            '公司简介\n武汉测试科技有限公司', ['武汉测试科技有限公司']))

    def test_profile_filename_is_verified_evidence(self):
        self.assertTrue(review._material_body_verified('product_description',
            '武汉测试科技有限公司\n本企业成立于2020年。', ['武汉测试科技有限公司'], filename='企业介绍.pdf'))

    def test_self_assessment_and_contents_remain_protected(self):
        for text in ('自评表\n主导产品：公司简介\n企业介绍',
                     '材料目录\n1.公司简介\n2.营业执照\n3.审计报告'):
            self.assertFalse(segment.product_profile_body(text, '公司简介.pdf'))

    def test_substitution_independent_subject_issue_is_still_targeted(self):
        material = {'material_type': 'audit_report', 'substitute': True,
                    'issues': ['SUBJECT_UNRESOLVED'], 'page_refs': [{'file_id': 'f', 'pages': [1]}]}
        targets = manual_recheck.targets({'manual_review_required': True, 'materials': [material]})
        self.assertEqual(targets[0]['reason'], 'SUBJECT_UNRESOLVED')

    def test_substitution_has_no_manual_target_or_checklist_warning(self):
        material = {'material_type': 'audit_report', 'substitute': True,
                    'status': 'MISSING', 'issues': [], 'page_refs': [{'file_id': 'f', 'pages': [1]}]}
        h = {'manual_review_required': True, 'materials': [material]}
        self.assertEqual(manual_recheck.targets(h), [])
        item = next(x for x in checklist.items(h) if x['key'] == 'audit_report')
        self.assertEqual(item['status'], '已提供')
        self.assertNotIn('人工', item['detail'])

    def test_word_warning_constant(self):
        self.assertEqual(getattr(review, 'WORD_INCOMPLETE_HINT', None),
            '该 Word 文件无法完整读取，请人工打开原文件，核对其中的材料内容。')


if __name__ == '__main__':
    unittest.main()
