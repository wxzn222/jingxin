import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import report
import roster


class DetailNavigationTests(unittest.TestCase):
    def test_roster_order_then_unmatched_in_input_order(self):
        names = ['乙公司', '外公司', '甲公司', '另一公司']
        data = {'companies': {'甲公司': {}, '乙公司': {}}}
        self.assertEqual(roster.order_companies(names, data),
                         ['甲公司', '乙公司', '外公司', '另一公司'])

    def test_link_without_page_refs_and_missing_has_no_fake_link(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / '图片.png'
            p.write_bytes(b'image')
            h = {'provenance': {'file_index': {'f': {'path': str(p)}}}}
            links = report._where_links(h, {'file_ids': ['f']})
            self.assertIn(p.as_uri(), links)
            self.assertNotIn('第', links)
            self.assertNotIn('href=', report._where_links(h, {'file_ids': []}))

    def test_checklist_and_complete_material_page_link_to_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / '压缩包_解包' / '子目录' / '证书.png'
            p.parent.mkdir(parents=True)
            p.write_bytes(b'image')
            h = {'company_name': '甲有限公司', 'review_result': 'PASS_FORMAL',
                 'application': {'direct_pass_requested': True,
                     'direct_pass_review_status': 'evidence_confirmed'},
                 'materials': [{'material_type': 'high_tech_certificate',
                     'material_name': '高新技术企业证书', 'status': 'PRESENT_READABLE_MATCHED',
                     'required_reason': '直通条件佐证：高新技术企业资质',
                     'file_ids': ['f'], 'page_refs': []}],
                 'provenance': {'file_index': {'f': {'path': str(p)}}}}
            page = root / '企业.html'
            report.write_evidence(h, page)
            text = page.read_text(encoding='utf-8')
            checklist = text.split('一、必备材料核对')[1].split('二、材料明细')[0]
            self.assertIn(p.as_uri(), checklist)
            self.assertIn('查看完整企业资料', text)
            report.write_materials(h, root / '资料.html')
            content = (root / '资料.html').read_text(encoding='utf-8')
            self.assertIn(p.as_uri(), content)
            self.assertIn('证书.png', content)

    def test_failed_company_not_shown_as_missing_materials(self):
        h = {'company_name': '甲有限公司', 'review_result': 'INCOMPLETE',
             '_incomplete_reason': '企业审查超时', 'materials': [],
             'application': {}, 'provenance': {'file_index': {}}}
        row = report.summary_row(h)
        self.assertEqual(row['结论'], '审查未完成')
        self.assertNotIn('缺失', row['必备材料核对'])
        self.assertIn('超时', row['缺失/不可用'])

    def test_dashboard_company_name_opens_detail(self):
        with tempfile.TemporaryDirectory() as td:
            page = Path(td) / '看板.html'
            handoff = {'company_name': '甲有限公司', 'review_result': 'INCOMPLETE',
                       'materials': [], 'application': {},
                       'provenance': {'file_index': {}}}
            report.write_dashboard([handoff], page)
            html = page.read_text(encoding='utf-8')
            self.assertIn('href="证据页/甲有限公司.html">甲有限公司</a>', html)


if __name__ == '__main__':
    unittest.main()
