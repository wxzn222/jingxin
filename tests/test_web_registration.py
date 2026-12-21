import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'app/webshell'))
import run_review
import server
from ui_page import PAGE_HTML
from precheck import paths, repeat_review


class WebRegistrationTests(unittest.TestCase):
    def test_review_csv_reaches_web_result_with_registration(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache = root / 'cache'
            cache.mkdir()
            names = ['甲（武汉）有限公司', '乙有限公司', '丙有限公司']
            (cache / 'docs_raw.json').write_text(json.dumps(
                [{'company': n} for n in names]), encoding='utf-8')
            roster_path = root / 'names.csv'
            with roster_path.open('w', encoding='utf-8-sig', newline='') as f:
                csv.writer(f).writerows([
                    ['企业名称', '企业注册地'], ['甲(武汉)有限公司', '湖北省 武汉市 江岸区'],
                    ['乙有限公司', '']])
            run = paths.RunLayout(root / 'results').mkdirs()
            h = lambda n: dict(company_name=n, review_result='PASS_FORMAL',
                               application={'direct_pass_requested': False, 'direct_pass_conditions': []})
            c = dict(missing=[], manual_items=[], nonstandard_items=[])
            with patch.object(run_review, 'CACHE', cache), \
                 patch.object(paths, 'find_roster', return_value=roster_path), \
                 patch.object(paths, 'begin_run', return_value=run.root), \
                 patch.object(run_review.company_batch, 'load_settings', return_value={'company_concurrency': 8}), \
                 patch.object(run_review.company_batch, 'iter_reviews', return_value=[
                     (i, h(n), c.copy()) for i, n in enumerate(names)]), \
                 patch.object(run_review, 'card_md', return_value='test'), \
                 patch.object(sys, 'argv', ['run_review.py']):
                run_review.main()
            result = server.read_result(run.root)
            self.assertEqual([r.get('企业注册地') for r in result['rows']],
                             ['湖北省 武汉市 江岸区', '未填写', '未匹配到名单'])

    def test_web_table_has_column_and_escapes_registration_value(self):
        self.assertIn('<th>企业名称</th><th>企业注册地</th>', PAGE_HTML)
        self.assertIn("esc(x['企业注册地']", PAGE_HTML)
        self.assertIn('<th>必备材料项数</th><th>必备材料核对</th>', PAGE_HTML)
        self.assertIn("x['必备材料核对'] == null ? ''", PAGE_HTML)

    def test_old_complete_result_without_registration_is_not_reused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run = paths.RunLayout(root / 'output/old').mkdirs()
            run.kanban.write_text('old', encoding='utf-8')
            run.xlsx.write_bytes(b'old')
            (run.evidence / 'index.html').write_text('old', encoding='utf-8')
            (run.handoff / '_all.json').write_text('[]', encoding='utf-8')
            (run.data_pkg / '汇总表.csv').write_text('企业名称,结论\n甲,放行\n', encoding='utf-8-sig')
            repeat_review.save(root / 'cache', 'key', run.root)
            self.assertIsNone(repeat_review.lookup(root / 'cache', 'key', root / 'output'))
            (run.data_pkg / '汇总表.csv').write_text('企业名称,企业注册地,结论\n甲,甲区,放行\n', encoding='utf-8-sig')
            self.assertEqual(repeat_review.lookup(root / 'cache', 'key', root / 'output'), run.root)
