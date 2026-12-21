import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


APP = Path(__file__).resolve().parents[1] / "app"


class ExternalRulesTests(unittest.TestCase):
    def run_rules(self, config):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory) / "工作区"
            work.mkdir()
            (work / "审查规则.json").write_text(
                json.dumps(config, ensure_ascii=False), encoding="utf-8"
            )
            env = dict(os.environ, XSSJ_HOME=directory, PYTHONPATH=str(APP))
            return subprocess.run(
                [sys.executable, "-c", "from precheck import rules; print(rules.MATERIALS['self_assessment']['keywords'][0]); print(rules.C8A_NOTE); print(rules.BASE_REQUIRED); print(rules.rule_digest())"],
                env=env, capture_output=True, text=True,
            )

    def test_external_words_and_notice_are_loaded(self):
        result = self.run_rules({
            "schema_version": 1,
            "materials": {"self_assessment": {"keywords": [["测试自评表", 20]]}},
            "notices": {"c8a": "请人工确认"},
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("测试自评表", result.stdout)
        self.assertIn("请人工确认", result.stdout)

    def test_invalid_material_id_fails_closed(self):
        result = self.run_rules({"schema_version": 1, "materials": {"made_up": {"keywords": [["x", 5]]}}})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("made_up", result.stderr)

    def test_required_materials_can_be_configured(self):
        result = self.run_rules({
            "schema_version": 1,
            "required_materials": ["self_assessment", "business_license"],
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("business_license", result.stdout)


if __name__ == "__main__":
    unittest.main()
