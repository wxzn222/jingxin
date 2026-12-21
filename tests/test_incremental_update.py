import json
import subprocess
import tempfile
import unittest
import zipfile
import sys
from pathlib import Path

import test_build_update as fixtures
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update_release as release


class IncrementalTests(unittest.TestCase):
    def setup_case(self, root):
        source, _ = fixtures.BuildUpdateTests().fixture(root)
        registry = root / 'records'
        candidate = release.snapshot(source)
        release.save_candidate(registry, candidate, 'test known release')
        return source, registry, candidate

    def confirm(self, registry, candidate):
        report = {'format': 'formal-review-installed-report-v1', 'status': 'matched',
                  'version': candidate['version'], 'manifest_sha256': candidate['manifest_sha256']}
        path = registry.parent / 'report.json'
        path.write_text(json.dumps(report))
        release.confirm_report(registry, path)

    def test_missing_baseline_never_generates_or_promotes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, registry, _ = self.setup_case(root)
            with self.assertRaisesRegex(ValueError, '正式基准'):
                release.generate(root / 'delta.zip', source=source, registry=registry)
            self.assertFalse((root / 'delta.zip').exists())
            self.assertFalse((registry / '正式基准.json').exists())

    def test_no_change_and_generation_do_not_promote_baseline(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, registry, candidate = self.setup_case(root)
            self.confirm(registry, candidate)
            baseline = (registry / '正式基准.json').read_bytes()
            self.assertIsNone(release.generate(root / 'none.zip', source=source, registry=registry))
            self.assertFalse((root / 'none.zip').exists())
            (source / '_internal/same.dll').write_bytes(b'changed')
            release.generate(root / 'delta.zip', source=source, registry=registry)
            self.assertEqual((registry / '正式基准.json').read_bytes(), baseline)
            self.assertIsNone(release.generate(root / 'duplicate.zip', source=source, registry=registry))
            self.assertFalse((root / 'duplicate.zip').exists())
            with zipfile.ZipFile(root / 'delta.zip') as z:
                payload = [n for n in z.namelist() if n.startswith('payload/')]
                self.assertEqual(payload, ['payload/_internal/same.dll'])
                manifest = json.loads(z.read('更新清单.json'))
                self.assertEqual(manifest['base']['version'], candidate['version'])
                self.assertEqual(manifest['deleted'], [])
                self.assertEqual(len(manifest['base']['files']), 9)

    def test_changed_installer_does_not_reuse_stale_package(self):
        from unittest import mock
        import shutil
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, registry, candidate = self.setup_case(root)
            self.confirm(registry, candidate)
            (source / '_internal/same.dll').write_bytes(b'changed')
            helpers = root / 'tools'
            shutil.copytree(release.TOOLS, helpers)
            with mock.patch.object(release, 'TOOLS', helpers):
                release.generate(root / 'first.zip', source=source, registry=registry)
                script = helpers / 'install_update.ps1'
                script.write_bytes(script.read_bytes() + b'\n# revised installer\n')
                self.assertIsNotNone(release.generate(root / 'revised.zip', source=source, registry=registry))
                with zipfile.ZipFile(root / 'revised.zip') as archive:
                    self.assertIn(b'# revised installer', archive.read('安装更新.ps1'))

    def test_removals_and_unconfirmed_reports_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, registry, candidate = self.setup_case(root)
            self.confirm(registry, candidate)
            (source / '_internal/same.dll').unlink()
            with self.assertRaisesRegex(ValueError, '删除'):
                release.generate(root / 'bad.zip', source=source, registry=registry)
            invalid = root / 'invalid.json'
            invalid.write_text('{"status":"unmatched"}')
            with self.assertRaises(ValueError):
                release.confirm_report(registry, invalid)

    def test_old_installer_readme_is_part_of_reconstructed_baseline(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, registry, candidate = self.setup_case(root)
            release.save_candidate(registry, candidate, '历史包：old-full.zip')
            patch = root / 'old-patch.zip'
            data = (source / '形式审查智能体.exe').read_bytes()
            manifest = {'format': 'formal-review-update-v1', 'files': ['形式审查智能体.exe'],
                        'sha256': {'形式审查智能体.exe': release.hash_file(source / '形式审查智能体.exe')}}
            with zipfile.ZipFile(patch, 'w') as z:
                z.writestr('形式审查智能体.exe', data)
                z.writestr('更新清单.json', json.dumps(manifest))
                z.writestr('使用说明.txt', b'old-generated-instructions')
                z.writestr('工作区/模型配置.json', b'DO_NOT_READ_OR_IMPORT')
            record = release.confirm_history_package(patch, registry)
            self.assertNotEqual(record['version'], candidate['version'])
            self.assertEqual(record['files']['使用说明.txt']['size'], len(b'old-generated-instructions'))
            self.assertNotIn('工作区/模型配置.json', record['files'])

    def test_full_option_and_readonly_probe(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, registry, candidate = self.setup_case(root)
            self.assertIsNotNone(release.generate(root / 'full.zip', source=source, registry=registry, mode='full'))
            self.assertFalse((registry / '正式基准.json').exists())
            probe = release.make_probe(root / 'probe', registry)
            command = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                       '-File', str(probe / '识别版本.ps1'), '-TargetFolder', str(source)]
            result = subprocess.run(command, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout.decode(errors='replace'))
            self.assertEqual(json.loads((probe / '版本识别结果.json').read_text(encoding='utf-8-sig'))['status'], 'matched')
            (source / '_internal/python311.dll').unlink()
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)

    def test_installer_preflight_apply_verify_and_private_data(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, registry, candidate = self.setup_case(root)
            self.confirm(registry, candidate)
            leader = root / 'leader'
            import shutil
            shutil.copytree(source, leader)
            private = leader / '工作区/模型配置.json'
            private.write_bytes(b'LEADER_SECRET_KEEP')
            business = leader / '1 申报材料/company.pdf'
            business.parent.mkdir()
            business.write_bytes(b'LEADER_COMPANY_KEEP')
            (source / '_internal/same.dll').write_bytes(b'changed')
            (source / '_internal/new.dll').write_bytes(b'new')
            release.generate(root / 'delta.zip', source=source, registry=registry)
            stage = root / 'stage'
            with zipfile.ZipFile(root / 'delta.zip') as z:
                z.extractall(stage)
            command = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                       '-File', str(stage / '安装更新.ps1'), '-TargetFolder', str(leader)]
            def run(*args):
                return subprocess.run(command + list(args), capture_output=True)
            result = run('-CheckOnly')
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors='replace'))
            original = (leader / '_internal/same.dll').read_bytes()
            (leader / '_internal/python311.dll').write_bytes(b'BAD_BASE')
            self.assertNotEqual(run().returncode, 0)
            self.assertEqual((leader / '_internal/same.dll').read_bytes(), original)
            (leader / '_internal/python311.dll').write_bytes(b'runtime-python')
            (leader / '_internal/new.dll').write_bytes(b'CONFLICT')
            self.assertNotEqual(run().returncode, 0)
            (leader / '_internal/new.dll').unlink()
            # Report cannot be committed: roll back modified AND newly added files.
            (stage / '安装确认.json').mkdir()
            self.assertNotEqual(run().returncode, 0)
            self.assertEqual((leader / '_internal/same.dll').read_bytes(), original)
            self.assertFalse((leader / '_internal/new.dll').exists())
            self.assertEqual(release.snapshot(leader), candidate)
            self.assertEqual(private.read_bytes(), b'LEADER_SECRET_KEEP')
            (stage / '安装确认.json').rmdir()
            result = run()
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors='replace'))
            self.assertEqual(run('-VerifyTarget').returncode, 0)
            for name, record in release.snapshot(source)['files'].items():
                self.assertEqual(release.hash_file(leader / name), record['sha256'])
            self.assertEqual(private.read_bytes(), b'LEADER_SECRET_KEEP')
            self.assertEqual(business.read_bytes(), b'LEADER_COMPANY_KEEP')
            self.assertTrue((stage / '安装确认.json').is_file())
            self.assertNotEqual(run().returncode, 0)


if __name__ == '__main__':
    unittest.main()
