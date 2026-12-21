import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

APP = Path(__file__).resolve().parents[1] / 'app'
sys.path[:0] = [str(APP), str(APP / 'webshell')]
import server
from precheck import batch_state, paths


class PartialWebTests(unittest.TestCase):
    def test_previous_results_can_be_reopened_for_retry_after_restart(self):
        from ui_page import PAGE_HTML
        self.assertIn("fetch('/api/result'", PAGE_HTML)
        self.assertIn("renderResult(j.result)", PAGE_HTML)

    def test_csv_with_failed_companies_is_readable_result(self):
        with tempfile.TemporaryDirectory() as td:
            run = paths.RunLayout(td).mkdirs()
            with (run.data_pkg / '汇总表.csv').open('w', encoding='utf-8-sig', newline='') as f:
                w = csv.DictWriter(f, fieldnames=['企业名称', '结论'])
                w.writeheader()
                w.writerows([{'企业名称': '甲', '结论': '审查未完成'}, {'企业名称': '乙', '结论': '放行'}])
            result = server.read_result(td)
            self.assertEqual(result['status'], '部分完成')
            self.assertEqual(result['failed'], 1)
            self.assertEqual(result['completed'], 1)
            self.assertEqual(result['pass'], 1)

    def test_retry_launches_saved_batch_without_needing_current_upload(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / '本批'
            paths.RunLayout(root).mkdirs()
            state = batch_state.create(root, [{'company': '甲', 'docs': []}, {'company': '乙', 'docs': []}], {})
            batch_state.finish(state, '甲', error='超时')
            batch_state.finish(state, '乙')
            batch_state.save(root, state)
            shell = server.Shell()
            with patch.object(paths, 'OUTPUT_DIR', Path(td)), patch.object(server.subprocess, 'Popen') as popen, patch.object(server.threading, 'Thread'):
                self.assertFalse(shell.retry_failed(str(root), '乙')['ok'])
                response = shell.retry_failed(str(root), '甲')
                self.assertTrue(response['ok'])
                args = popen.call_args[0][0]
                self.assertIn('--retry-failed', args)
                self.assertIn(str(root), args)
                self.assertIn('--only', args)
                self.assertEqual(shell.phase, 'running')

    def test_company_name_opens_its_detail_from_result_table(self):
        from ui_page import PAGE_HTML
        self.assertIn('class="company-detail"', PAGE_HTML)
        self.assertIn("openThing('company', detail.dataset.company)", PAGE_HTML)
        self.assertIn('class="ghost company-materials"', PAGE_HTML)
        self.assertIn("openThing('materials', materials.dataset.company)", PAGE_HTML)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / '本批'
            run = paths.RunLayout(root).mkdirs()
            (run.data_pkg / '汇总表.csv').write_text(
                '企业名称,结论\n甲有限公司,放行\n', encoding='utf-8-sig')
            detail = run.evidence / '甲有限公司.html'
            detail.write_text('detail', encoding='utf-8')
            materials_dir = root / '资料页'
            materials_dir.mkdir()
            materials_page = materials_dir / '甲有限公司.html'
            materials_page.write_text('materials', encoding='utf-8')
            shell = server.Shell()
            with patch.object(paths, 'OUTPUT_DIR', Path(td)), patch.object(server.os, 'startfile', create=True) as start:
                result = shell.open_thing('company', str(root), '甲有限公司')
                self.assertTrue(result['ok'])
                start.assert_called_once_with(str(detail))
                self.assertFalse(shell.open_thing('company', str(root), '../其他')['ok'])
                self.assertTrue(shell.open_thing('materials', str(root), '甲有限公司')['ok'])
                start.assert_called_with(str(materials_page))


if __name__ == '__main__':
    unittest.main()
