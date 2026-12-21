import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
os.environ.setdefault('XSSJ_HOME', str(ROOT / '形式审查智能体-V1.7'))

from report import ISSUE_CN, manual_items, summary_row


class HumanManualWordingTests(unittest.TestCase):
    def test_unreadable_tells_human_to_read_existing_material(self):
        self.assertIn('人工查看已有材料', ISSUE_CN['UNREADABLE'])
        self.assertNotIn('提供', ISSUE_CN['UNREADABLE'])
        self.assertNotIn('原件照片', ISSUE_CN['UNREADABLE'])

    def test_incomplete_return_explains_conditional_original_decision(self):
        h = {
            'review_result': 'RETURN_CORRECTION',
            'ai_return_recheck': {'complete': False, 'original_result': 'RETURN_CORRECTION'},
            'materials': [], 'issues': [], 'application': {},
        }
        item = manual_items(h)[0]
        self.assertIn('部分退回原因尚未完成核对', item['reasons'][0])
        self.assertIn('按原结论保留退回补正', item['reasons'][0])

    def test_incomplete_non_return_does_not_say_return(self):
        h = {
            'review_result': 'PASS_FORMAL',
            'ai_return_recheck': {'complete': False, 'original_result': 'PASS_FORMAL'},
            'materials': [], 'issues': [], 'application': {},
        }
        item = manual_items(h)[0]
        self.assertIn('标记为待人工确认', item['reasons'][0])
        self.assertNotIn('退回补正', item['reasons'][0])

    def test_subject_and_wrong_type_are_actions_not_internal_codes(self):
        self.assertIn('请人工核对', ISSUE_CN['SUBJECT_CONFLICT'])
        self.assertIn('请人工查看材料正文', ISSUE_CN['WRONG_MATERIAL_TYPE'])
        self.assertNotIn('模型', ISSUE_CN['WRONG_MATERIAL_TYPE'])


if __name__ == '__main__':
    unittest.main()
