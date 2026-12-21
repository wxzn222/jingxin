import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
os.environ.setdefault('XSSJ_HOME', str(ROOT / '形式审查智能体-V1.7'))
from precheck import review, return_recheck

COMPANY = '武汉测试科技有限公司'


def analysed(with_ip=None, with_direct=False):
    types = {
        'self_assessment': '创新型中小企业自评表 企业名称：'+COMPANY+' 自评时间2026年11月，企业基本情况完整。',
        'business_license': '营业执照 企业名称：'+COMPANY+' 统一社会信用代码91420100MA12345678 经营范围电子产品。',
        'social_security': '社会保险参保证明 企业名称：'+COMPANY+' 2026年缴纳职工社会保险。',
        'credit_report': '信用中国信用报告 企业名称：'+COMPANY+' 2026年信用信息情况。',
        'product_description': '主导产品情况说明 企业名称：'+COMPANY+' 本企业研发生产电子控制器，提供设备控制与运行监测服务，产品应用于工业设备。',
        'audit_report': '审计报告 企业名称：'+COMPANY+' 会计师事务所审计意见，本年度财务报表真实完整。',
    }
    if with_ip is not None:
        types['intellectual_property_evidence'] = with_ip
    if with_direct:
        types['high_tech_certificate'] = '高新技术企业证书 企业名称：'+COMPANY+' 证书编号GR202542000001 发证时间2025年12月19日 有效期三年。'
    out = []
    for i, (mid, body) in enumerate(types.items()):
        doc = {'name': mid+'.jpg', 'path': mid+'.jpg'}
        out.append({'doc': doc, 'fid': str(i), 'pages': [{'page': 1, 'text': body}],
                    'info': {'doc_type': mid, 'naming_conflict': None, 'sections': [
                        {'start': 1, 'end': 1, 'material': mid, 'score': 95, 'title_split': True}]}})
    return out


def run(rows, direct=False):
    seal = {'ok': True, 'status': 'yes', 'source': {'file': 'self_assessment.jpg', 'page': 1}}
    with patch('precheck.vision.config', return_value={'enabled': False}):
        return review.review_company(COMPANY, [a['doc'] for a in rows],
            declared=['high_tech_enterprise'] if direct else [], declared_from='excel',
            _analysed=rows, _skip_missing_ai=True, _skip_manual_ai=True, _seal_override=seal)


class RequiredRoutesTests(unittest.TestCase):
    def test_normal_missing_ip_returns_and_targets_original(self):
        h, c = run(analysed())
        self.assertEqual(h['review_result'], 'RETURN_CORRECTION')
        self.assertIn('知识产权佐证', '；'.join(c['missing']))
        self.assertIn('intellectual_property_evidence', [x['material_type'] for x in return_recheck.targets(h)])

    def test_company_made_ip_list_does_not_satisfy_requirement(self):
        body = '知识产权清单 企业名称：'+COMPANY+' 专利号：ZL202420000001.1 发明名称：电子控制器 专利权人：'+COMPANY
        h, _ = run(analysed(body))
        self.assertEqual(h['review_result'], 'RETURN_CORRECTION')

    def test_ip_certificate_satisfies_requirement(self):
        body = '实用新型专利证书 专利权人：'+COMPANY+' 专利号：ZL202420000001.1 发明名称：电子控制器 国家知识产权局 授权公告日：2025年5月1日'
        h, _ = run(analysed(body))
        ip = next(m for m in h['materials'] if m['material_type'] == 'intellectual_property_evidence')
        self.assertEqual(ip['status'], 'PRESENT_READABLE_MATCHED')
        self.assertTrue(ip['required'])
        self.assertEqual(h['review_result'], 'PASS_FORMAL')

    def test_list_then_certificate_uses_certificate(self):
        rows = analysed('知识产权清单 企业名称：'+COMPANY+' 专利号：ZL202420000001.1 专利权人：'+COMPANY)
        proof = '实用新型专利证书 专利权人：'+COMPANY+' 专利号：ZL202420000002.1 发明名称：控制器 国家知识产权局'
        rows.append({'doc': {'name': '证书.jpg', 'path': '证书.jpg'}, 'fid': 'proof',
                     'pages': [{'page': 1, 'text': proof}], 'info': {'doc_type': 'intellectual_property_evidence',
                     'naming_conflict': None, 'sections': [{'start': 1, 'end': 1,
                     'material': 'intellectual_property_evidence', 'score': 95, 'title_split': True}]}})
        h, _ = run(rows)
        self.assertEqual(h['review_result'], 'PASS_FORMAL')
        ip = next(m for m in h['materials'] if m['material_type'] == 'intellectual_property_evidence')
        self.assertIn('证书.jpg', ip['source_files'])

    def test_other_company_certificate_does_not_count(self):
        body = '实用新型专利证书 专利权人：北京他方科技有限公司 专利号：ZL202420000001.1 国家知识产权局'
        h, _ = run(analysed(body))
        self.assertEqual(h['review_result'], 'RETURN_CORRECTION')

    def test_official_query_with_named_right_counts(self):
        body = '国家知识产权局专利查询记录 专利权人：'+COMPANY+' 专利号：ZL202420000003.1 发明名称：控制器'
        h, _ = run(analysed(body))
        self.assertEqual(h['review_result'], 'PASS_FORMAL')

    def test_direct_missing_evidence_returns_without_audit_or_ip(self):
        h, c = run(analysed(), direct=True)
        self.assertEqual(h['review_result'], 'RETURN_CORRECTION')
        self.assertIn('直通条件佐证', '；'.join(c['missing']))
        self.assertNotIn('审计报告', '；'.join(c['missing']))
        self.assertNotIn('知识产权', '；'.join(c['missing']))
        self.assertIn('high_tech_certificate', [x['material_type'] for x in return_recheck.targets(h)])


if __name__ == '__main__':
    unittest.main()
