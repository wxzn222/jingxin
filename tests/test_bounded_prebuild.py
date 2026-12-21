import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from precheck import company_worker, paths
import run_prebuild


class BoundedPrebuildTests(unittest.TestCase):
    def test_unreadable_extraction_is_task_failure(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'request.json'
            p.write_text(json.dumps({'task_id': 't', 'phase': 'prebuild',
                'company': '甲', 'docs': [{'path': 'bad.pdf'}]}), encoding='utf-8')
            with patch.object(sys, 'argv', ['worker', str(p)]), patch('precheck.textract.get_pages',
                    return_value=[{'page': 1, 'src': 'error', 'error': 'bad PDF'}]):
                with self.assertRaisesRegex(RuntimeError, '无法读取'):
                    company_worker.run()
            self.assertFalse((p.parent / 'result.json').exists())

    def test_prebuild_does_not_invoke_model_or_review(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'request.json'
            p.write_text(json.dumps({'task_id': 't', 'phase': 'prebuild',
                'company': '甲', 'docs': [{'path': 'good.pdf'}]}), encoding='utf-8')
            with patch.object(sys, 'argv', ['worker', str(p)]), patch('precheck.textract.get_pages',
                    return_value=[{'page': 1, 'src': 'native', 'text': '材料'}]), patch('precheck.review.review_company') as review:
                self.assertEqual(company_worker.main(), None)
                review.assert_not_called()
            result = json.loads((p.parent / 'result.json').read_text(encoding='utf-8'))
            self.assertEqual(result['handoff']['company_name'], '甲')


if __name__ == '__main__':
    unittest.main()
