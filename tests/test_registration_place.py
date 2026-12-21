import copy
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import roster
import report


class RegistrationPlaceTests(unittest.TestCase):
    def test_roster_reads_named_column_not_contact_address(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'names.csv'
            with p.open('w', encoding='utf-8-sig', newline='') as f:
                csv.writer(f).writerows([
                    ['通讯地址', '企业名称', '企业注册地'],
                    ['其他地址', '甲有限公司', '湖北省 武汉市 青山区'],
                    ['另一地址', '乙有限公司', ''],
                ])
            companies = roster.read_roster(p)['companies']
            self.assertEqual(companies['甲有限公司']['registration_place'], '湖北省 武汉市 青山区')
            self.assertEqual(companies['乙有限公司']['registration_place'], '')

    def test_registration_join_never_guesses_or_crosses_companies(self):
        hs = [{'company_name': n} for n in ['甲（武汉）有限公司', '乙有限公司', '甲武有限公司']]
        data = {'companies': {'甲(武汉)有限公司': {'registration_place': '湖北省 武汉市 青山区'},
                              '乙有限公司': {'registration_place': ''}}}
        report.attach_registration_places(hs, data)
        self.assertEqual([h['_registration_place'] for h in hs],
                         ['湖北省 武汉市 青山区', '未填写', '未匹配到名单'])
        data['companies']['甲（武汉）有限公司'] = {'registration_place': '不同地区'}
        report.attach_registration_places(hs, data)
        self.assertEqual(hs[0]['_registration_place'], '未匹配到名单')

    def test_duplicate_excel_rows_do_not_pick_last_location(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'names.csv'
            with p.open('w', encoding='utf-8-sig', newline='') as f:
                csv.writer(f).writerows([
                    ['企业名称', '企业注册地'], ['甲有限公司', '甲区'], ['甲有限公司', '乙区']])
            hs = [{'company_name': '甲有限公司'}]
            report.attach_registration_places(hs, roster.read_roster(p))
            self.assertEqual(hs[0]['_registration_place'], '未匹配到名单')

    def test_registration_header_excludes_similar_columns_and_data(self):
        from unittest.mock import patch
        cases = [
            ([['企业名称', '企业注册地是否变更'], ['甲有限公司', '否']], '未填写'),
            ([['企业名称', '企业注册地', '通讯地址'],
              ['甲有限公司', '湖北省 武汉市 洪山区', '企业注册地同上']], '湖北省 武汉市 洪山区'),
        ]
        for rows, expected in cases:
            with self.subTest(rows=rows), patch.object(roster, 'read_rows', return_value=rows):
                hs = [{'company_name': '甲有限公司'}]
                report.attach_registration_places(hs, roster.read_roster('names.csv'))
                self.assertEqual(hs[0]['_registration_place'], expected)

    def test_dashboard_and_excel_column_and_evidence_link(self):
        h = {'company_name': '武汉测试科技有限公司', 'review_result': 'PASS_FORMAL',
             'application': {'direct_pass_requested': False, 'declared_from': 'excel'},
             'materials': [], 'identity': {}, 'provenance': {'file_index': {}}}
        before = copy.deepcopy(h)
        place = '湖北省 武汉市 <青山区>'
        report.attach_registration_places([h], {'companies': {h['company_name']: {'registration_place': place}}})
        self.assertEqual({k: v for k, v in h.items() if k != '_registration_place'},
                         {k: v for k, v in before.items() if k != '_registration_place'})
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            report.write_dashboard([h], p / '看板.html')
            text = (p / '看板.html').read_text(encoding='utf-8')
            self.assertIn('<th>企业名称</th><th>企业注册地</th>', text)
            self.assertIn('湖北省 武汉市 &lt;青山区&gt;', text)
            report.write_excel([h], p / '汇总表.xlsx')
            from openpyxl import load_workbook
            wb = load_workbook(p / '汇总表.xlsx')
            ws = wb['汇总']
            self.assertEqual(ws.cell(1, 3).value, '企业注册地')
            self.assertEqual(ws.cell(2, 3).value, place)
            self.assertEqual(ws.cell(1, 17).value, '证据页')
            self.assertEqual(ws.cell(2, 17).hyperlink.target, f"证据页/{h['company_name']}.html")
            self.assertEqual(ws.cell(1, 18).value, '必备材料项数')
            self.assertEqual(ws.cell(1, 19).value, '必备材料核对')
            self.assertEqual(ws.cell(1, 20).value, '直通判定来源')
            self.assertEqual(ws.auto_filter.ref, 'A1:T2')
            wb.close()
