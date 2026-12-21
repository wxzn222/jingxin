import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'tests'))

from precheck import checklist, review, return_recheck, rules
import report
from run_review import card_md
from test_required_routes import COMPANY, analysed

CERT = ('高新技术企业证书 企业名称：' + COMPANY +
        ' 证书编号GR202542000001 发证时间2025年12月19日 有效期三年。')
IP = ('实用新型专利证书 专利权人：' + COMPANY +
      ' 专利号ZL202420000001.1 发明名称：控制器 国家知识产权局')


def rows_with(mid=None, text=None, without_audit=False):
    rows = analysed(with_ip=IP)
    if without_audit:
        rows = [a for a in rows if a['info']['doc_type'] != 'audit_report']
    if mid:
        doc = {'name': mid + '.jpg', 'path': mid + '.jpg'}
        rows.append({'doc': doc, 'fid': 'attachment',
                     'pages': [{'page': 1, 'text': text or ''}],
                     'info': {'doc_type': mid, 'naming_conflict': None,
                              'sections': [{'start': 1, 'end': 1, 'material': mid,
                                            'score': 95, 'title_split': True}]}})
    return rows


def run(rows, declared=(), **kwargs):
    seal = {'ok': True, 'status': 'yes',
            'source': {'file': 'self_assessment.jpg', 'page': 1}}
    options = dict(_skip_missing_ai=True, _skip_manual_ai=True)
    options.update(kwargs)
    with patch('precheck.vision.config', return_value={'enabled': False}):
        return review.review_company(COMPANY, [a['doc'] for a in rows],
            declared=list(declared), declared_from='excel', _analysed=rows,
            _seal_override=seal, now=datetime(2026, 12, 20, tzinfo=review.CN_TZ), **options)


class AttachmentDirectTests(unittest.TestCase):
    def test_excel_declaration_stays_yes_without_proof(self):
        h, _ = run(rows_with(), ['high_tech_enterprise'])
        self.assertTrue(h['application']['direct_pass_requested'])
        self.assertEqual(report.summary_row(h)['是否申请直通'], '是')
        self.assertTrue(h['manual_review_required'])

    def test_valid_attachment_sets_yes_and_waives_normal_requirements(self):
        rows = [a for a in rows_with('high_tech_certificate', CERT, True)
                if a['info']['doc_type'] != 'intellectual_property_evidence']
        h, c = run(rows)
        app = h['application']
        self.assertTrue(app['direct_pass_requested'])
        self.assertEqual(app['direct_pass_source'], 'attachment')
        self.assertEqual(app['direct_pass_excel_conditions'], [])
        self.assertEqual(app['direct_pass_attachment_conditions'], ['high_tech_enterprise'])
        self.assertEqual(app['direct_pass_review_status'], 'evidence_confirmed')
        self.assertTrue(app['audit_report_waived'])
        self.assertEqual(app['audit_report_waived_from'], 'attachment')
        self.assertFalse(app['scoring_eligible'])
        self.assertFalse(h['manual_review_required'])
        self.assertEqual(h['review_result'], 'PASS_FORMAL')
        self.assertFalse(c['missing'])
        self.assertFalse(any(x['required'] for x in checklist.items(h)
                             if x['key'] in ('audit_report', 'intellectual_property_evidence')))
        self.assertFalse(any('免于核验' in x['material'] for x in report.manual_items(h)))

    def test_questionable_attachments_stay_yes_and_require_manual(self):
        bodies = [CERT.replace('2025年12月19日', '2000年12月19日'),
                  CERT.replace(COMPANY, '北京远方实业有限公司'),
                  '高新技术企业证书 ' + COMPANY,
                  '']
        for body in bodies:
            with self.subTest(body=body):
                h, c = run(rows_with('high_tech_certificate', body, True))
                self.assertEqual(report.summary_row(h)['是否申请直通'], '是')
                self.assertEqual(h['application']['direct_pass_review_status'], 'pending_manual')
                self.assertTrue(h['manual_review_required'])
                self.assertFalse(h['application']['scoring_eligible'])
                self.assertFalse(h['application']['audit_report_waived'])
                self.assertFalse(any('审计报告' in x or '知识产权' in x for x in c['missing']))

    def test_no_declaration_or_attachment_stays_normal(self):
        h, _ = run(rows_with())
        self.assertFalse(h['application']['direct_pass_requested'])
        self.assertEqual(report.summary_row(h)['是否申请直通'], '否')
        self.assertEqual(h['application']['review_route'], 'normal')
        self.assertTrue(h['application']['scoring_eligible'])

    def test_each_of_four_attachment_types_can_establish_direct_route(self):
        cases = {
            'award_certificate': ('tech_award', '省级科学技术进步奖 获奖证书 ' + COMPANY + ' 获奖项目电子控制系统研发'),
            'high_tech_certificate': ('high_tech_enterprise', CERT),
            'provincial_rd_institution': ('provincial_rd_institution', '省级企业技术中心认定文件 ' + COMPANY + ' 工程技术研究中心认定通过'),
            'equity_financing': ('equity_financing', '股权融资投资协议 ' + COMPANY + ' 合格机构投资者认购股权，投资款已到账'),
        }
        for mid, (condition, body) in cases.items():
            with self.subTest(mid=mid):
                h, _ = run(rows_with(mid, body, True))
                self.assertIn(condition, h['application']['direct_pass_conditions'])
                self.assertEqual(h['application']['direct_pass_review_status'], 'evidence_confirmed')

    def test_unresolved_subject_cannot_confirm_direct_evidence(self):
        h, _ = run(rows_with('award_certificate', '省级科技进步奖 获奖证书 获奖项目电子控制系统研发', True))
        self.assertTrue(h['application']['direct_pass_requested'])
        self.assertEqual(h['application']['direct_pass_review_status'], 'pending_manual')
        self.assertTrue(h['manual_review_required'])

    def test_self_assessment_or_contents_mention_does_not_infer_direct(self):
        rows = rows_with()
        rows[0]['pages'][0]['text'] += '\n荣誉情况 高新技术企业证书 省级科技奖励 股权融资'
        h, _ = run(rows)
        self.assertFalse(h['application']['direct_pass_requested'])

    def test_sources_and_yes_flag_render_consistently(self):
        h, c = run(rows_with('high_tech_certificate', CERT, True))
        summary = report.summary_row(h)
        self.assertEqual(summary['是否申请直通'], '是')
        self.assertEqual(summary['直通判定来源'], '附件识别')
        self.assertIn('| 直通申报来源 | 附件识别 |', card_md(h, c))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report.write_dashboard([h], root / '看板.html', [])
            report.write_evidence(h, root / '证据页.html')
            report.write_excel([h], root / '汇总表.xlsx')
            dashboard = (root / '看板.html').read_text('utf-8')
            self.assertIn('<td>是</td>', dashboard)
            self.assertIn('附件识别', dashboard)
            self.assertIn('附件识别', (root / '证据页.html').read_text('utf-8'))
            from openpyxl import load_workbook
            wb = load_workbook(root / '汇总表.xlsx')
            values = list(wb['汇总'].values)
            self.assertEqual(values[1][values[0].index('是否申请直通')], '是')
            self.assertEqual(values[1][values[0].index('直通判定来源')], '附件识别')
            wb.close()

    def test_original_recheck_preserves_attachment_origin(self):
        rows = rows_with('high_tech_certificate', CERT.replace('2025年12月19日', '2000年12月19日'), True)
        findings = [{'material_type': 'high_tech_certificate', 'file_id': 'attachment',
                     'file': 'high_tech_certificate.jpg', 'page': 1, 'evidence_text': CERT}]
        def corrected(company, analysed_rows, handoff):
            return {'complete': True, 'checks': return_recheck.targets(handoff),
                    'findings': findings, 'original_result': handoff['review_result']}
        with patch.object(return_recheck, 'recheck', side_effect=corrected):
            h, _ = run(rows, _skip_missing_ai=False)
        self.assertEqual(h['application']['direct_pass_source'], 'attachment')
        self.assertEqual(h['application']['direct_pass_excel_conditions'], [])
        self.assertEqual(h['application']['direct_pass_review_status'], 'evidence_confirmed')

    def test_excel_and_attachments_are_both_recorded_and_schema_valid(self):
        h, _ = run(rows_with('high_tech_certificate', CERT), ['tech_award'])
        self.assertEqual(h['application']['direct_pass_source'], 'both')
        self.assertEqual(h['application']['direct_pass_excel_conditions'], ['tech_award'])
        self.assertIn('high_tech_enterprise', h['application']['direct_pass_conditions'])
        import jsonschema
        schema = json.loads((ROOT / 'contract/formal_review.v1.schema.json').read_text('utf-8'))
        jsonschema.validate(h, schema)


if __name__ == '__main__':
    unittest.main()
