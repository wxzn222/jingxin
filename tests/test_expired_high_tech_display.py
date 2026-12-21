import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

import report


def expired_handoff():
    return {
        'company_name': '湖北示例科技有限公司',
        'review_result': 'RETURN_CORRECTION',
        'manual_review_required': True,
        'application': {
            'direct_pass_requested': True,
            'direct_pass_conditions': ['high_tech_enterprise'],
            'direct_pass_review_status': 'pending_manual',
            'scoring_eligible': False,
            'seal_check': {'status': 'yes'},
        },
        'materials': [
            {'material_type': 'audit_report', 'material_name': '审计报告',
             'required': False, 'status': 'MISSING',
             'required_reason': '直通申报待核，不按非直通要求审计报告',
             'issues': [], 'note': '直通申报佐证尚未确认，请复核直通材料'},
            {'material_type': 'high_tech_certificate',
             'material_name': '高新技术企业证书',
             'required_reason': '直通条件佐证：高新技术企业资质',
             'status': 'PRESENT_READABLE_MATCHED',
             'subject_status': 'MATCHED_BY_LIST',
             'body_content_verified': True,
             'issues': ['EVIDENCE_EXPIRED'],
             'note': '证书已过有效期，请人工确认资格是否仍成立',
             'high_tech': {'has_certificate': True, 'name_matched': True,
                           'manual': True, 'validity': 'expired',
                           'expiry': '2026-12-08',
                           'issues': ['EVIDENCE_EXPIRED']}},
        ],
    }


class ExpiredHighTechDisplayTests(unittest.TestCase):
    def test_expiry_shown_once_without_changing_review_gates(self):
        h = expired_handoff()
        before = copy.deepcopy(h)
        row = report.summary_row(h)
        self.assertEqual(row['待人工确认条数'], 0)
        self.assertEqual(row['_man'], [])
        self.assertIn('已过有效期（2026-12-08）', row['高企佐证'])
        self.assertIn('资格需人工确认', row['高企佐证'])
        self.assertEqual(h, before)
        self.assertTrue(h['manual_review_required'])
        self.assertFalse(h['application']['scoring_eligible'])
        self.assertEqual(h['review_result'], 'RETURN_CORRECTION')

    def test_independent_seal_problem_still_shown(self):
        h = expired_handoff()
        h['application']['seal_check']['status'] = 'unclear'
        items = report.manual_items(h)
        self.assertEqual([item['material'] for item in items], ['自评表（盖章）'])

    def test_other_certificate_problems_not_hidden(self):
        for issue in ('SUBJECT_UNRESOLVED', 'WRONG_MATERIAL_TYPE', 'DIRECT_EVIDENCE_INVALID'):
            with self.subTest(issue=issue):
                h = expired_handoff()
                cert = h['materials'][1]
                cert['issues'].append(issue)
                if issue == 'SUBJECT_UNRESOLVED':
                    cert.update(subject_status='NEEDS_REVIEW', subject_note='企业主体需核对')
                items = report.manual_items(h)
                self.assertTrue(any(item['material'] == '高新技术企业证书' for item in items))
                self.assertTrue(any(item['material'] == '直通申报佐证' for item in items))

    def test_missing_other_direct_evidence_still_shown(self):
        h = expired_handoff()
        h['application']['direct_pass_conditions'].append('tech_award')
        self.assertTrue(any(item['material'] == '直通申报佐证'
                            for item in report.manual_items(h)))

    def test_incomplete_original_recheck_still_shown(self):
        h = expired_handoff()
        h['ai_return_recheck'] = {'complete': False, 'original_result': 'RETURN_CORRECTION'}
        self.assertEqual(report.manual_items(h)[0]['material'], '退回原因原件复核')

    def test_unreadable_validity_still_shown(self):
        h = expired_handoff()
        h['materials'][1]['high_tech']['validity'] = 'unknown'
        self.assertTrue(any(item['material'] == '高新技术企业证书'
                            for item in report.manual_items(h)))


if __name__ == '__main__':
    unittest.main()
