import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
os.environ.setdefault('XSSJ_HOME', str(ROOT / '形式审查智能体-V1.7'))
from precheck import review


class ReturnOriginalTests(unittest.TestCase):
    def module(self):
        import importlib.util
        self.assertIsNotNone(importlib.util.find_spec('precheck.return_recheck'),
                             '尚未实现退回补正的原件复核关口')
        from precheck import return_recheck
        return return_recheck

    def data(self, suffix='.pdf', count=2):
        return [{'fid': 'a', 'doc': {'name': '附件'+suffix, 'path': '附件'+suffix},
                 'pages': [{'page': p, 'text': '不应发送的OCR内容'} for p in range(1, count+1)],
                 'info': {'naming_conflict': {'wrong': True}, 'sections': [
                     {'start': 1, 'end': count, 'material': 'high_tech_certificate'}]}}]

    def handoff(self):
        return {'review_result': 'RETURN_CORRECTION', 'issues': [], 'application': {},
                'materials': [{'required': True, 'material_type': 'product_description',
                               'status': 'MISSING', 'issues': ['MISSING_REQUIRED']}]}

    def test_all_bad_required_statuses_are_targeted(self):
        m = self.module()
        for status in ('MISSING', 'PRESENT_UNREADABLE', 'PRESENT_READABLE_UNMATCHED', 'INVALID'):
            h = self.handoff()
            h['materials'][0]['status'] = status
            self.assertEqual(m.targets(h)[0]['material_type'], 'product_description')

    def run_search(self, answers, suffix='.pdf', count=2):
        m = self.module()
        with tempfile.TemporaryDirectory() as tmp, patch.object(m.paths, 'CACHE_DIR', Path(tmp)), \
             patch.object(m, '_candidates', side_effect=lambda aa, cc: m.missing_recheck._candidates(aa, [t['material_type'] for t in cc])), \
             patch.object(m.missing_recheck, '_page_png', return_value=b'original-image') as render, \
             patch.object(m.vision, '_call', side_effect=answers) as call:
            r = m.search('甲科技有限公司', self.data(suffix, count), m.targets(self.handoff()),
                         {'enabled': True, 'model': 'test', 'base_url': 'test'})
            calls = call.call_args_list
            if calls:
                self.assertNotIn('不应发送的OCR内容', calls[0].kwargs['prompt'])
                self.assertEqual(calls[0].args[1], b'original-image')
            return r, render.call_count

    def negative(self):
        return json.dumps({'observations': [{'material_type': 'product_description',
                          'outcome': 'not_present', 'confidence': .99}]})

    def test_missing_only_complete_after_all_original_pages(self):
        r, _ = self.run_search([self.negative(), self.negative()])
        self.assertTrue(r['complete'])
        self.assertEqual(r['pages_checked'], 2)
        self.assertEqual(r['checks'][0]['pages_checked'], 2)

    def test_timeout_and_uncertain_negative_stay_incomplete(self):
        for answer in (TimeoutError(), '{"observations":[]}',
                       self.negative().replace('0.99', '0.5')):
            r, _ = self.run_search([answer, self.negative()])
            self.assertFalse(r['complete'])

    def test_docx_must_not_render_ocr_as_original(self):
        r, render_calls = self.run_search([], suffix='.docx')
        self.assertFalse(r['complete'])
        self.assertEqual(render_calls, 0)

    def test_corrected_classification_replaces_stale_ocr_only_on_confirmed_page(self):
        m = self.module()
        a = self.data()
        hit = {'file_id': 'a', 'page': 1, 'material_type': 'product_description',
               'evidence_text': '甲科技有限公司 主导产品说明：生产电工绝缘产品，用于电机绝缘。'}
        changed = m.apply_findings(a, [hit])
        self.assertEqual(changed[0]['pages'][0]['text'], hit['evidence_text'])
        self.assertEqual(changed[0]['info']['sections'][0]['material'], 'product_description')
        self.assertTrue(changed[0]['info']['sections'][0]['original_verified'])
        self.assertNotIn('original_verified', changed[0]['info']['sections'][1])
        self.assertEqual(a[0]['pages'][0]['text'], '不应发送的OCR内容')

    def test_incomplete_guard_never_allows_pass(self):
        m = self.module()
        h = {'review_result': 'RETURN_CORRECTION', 'manual_review_required': False, 'application': {}}
        c = {'review_result': 'RETURN_CORRECTION', 'manual_items': []}
        m.finalize(h, c, {'complete': False, 'checks': []})
        self.assertEqual(h['review_result'], 'RETURN_CORRECTION')
        self.assertTrue(h['manual_review_required'])
        self.assertFalse(h['application']['scoring_eligible'])
        self.assertIn('部分退回原因尚未完成核对', c['manual_items'][0]['note'])

    def test_old_ocr_cannot_veto_verified_original_product_page(self):
        m = self.module()
        a = self.data(count=1)
        a[0]['pages'][0]['text'] = '营业执照 统一社会信用代码 登记机关'
        hit = {'file_id': 'a', 'page': 1, 'material_type': 'product_description',
               'evidence_text': '甲科技有限公司 主导产品说明：生产电工绝缘产品，用于电机绝缘。'}
        changed = m.apply_findings(a, [hit])
        self.assertEqual(changed[0]['pages'][0]['text'], hit['evidence_text'])

    def test_all_tiff_frames_are_candidates_even_if_ocr_has_one_page(self):
        from PIL import Image
        m = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / '原件.tiff'
            Image.new('RGB', (30, 30), 'white').save(p, save_all=True,
                 append_images=[Image.new('RGB', (30, 30), 'red')])
            a = self.data('.tiff', 1)
            a[0]['doc']['path'] = str(p)
            candidates = m._candidates(a, m.targets(self.handoff()))
            self.assertEqual({p['page'] for _, _, p in candidates}, {1, 2})

    def test_extracted_word_pdf_cannot_count_as_original(self):
        m = self.module()
        a = self.data(count=1)
        a[0]['doc'].update(original_path='原件.docx', conversion_engine='extraction', conversion_status='partial')
        with tempfile.TemporaryDirectory() as tmp, patch.object(m.paths, 'CACHE_DIR', Path(tmp)), \
             patch.object(m, '_candidates', return_value=[(0, a[0], a[0]['pages'][0])]), \
             patch.object(m.missing_recheck, '_page_png') as render:
            r = m.search('甲科技有限公司', a, m.targets(self.handoff()), {})
        self.assertFalse(r['complete'])
        render.assert_not_called()


if __name__ == '__main__':
    unittest.main()
