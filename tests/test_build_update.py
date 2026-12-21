import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('build_update', ROOT / 'build_update.py')
packager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packager)


class BuildUpdateTests(unittest.TestCase):
    def fixture(self, root):
        source = root / 'runtime'
        files = {
            '形式审查智能体.exe': b'runtime-exe',
            '启动V1.7.bat': b'launcher', '使用说明.txt': b'document',
            'contract/formal_review.v1.schema.json': b'{}',
            '_internal/python311.dll': b'runtime-python',
            '_internal/base_library.zip': b'runtime-library',
            '_internal/same.dll': b'unchanged-but-required',
            '工作区/审查规则.json': json.dumps({'schema_version': 1, 'materials': {
                'test': {'keywords': [['test', 1]]}}}).encode(),
            '工作区/运行设置.json': b'{"company_concurrency": 8}',
        }
        for name, data in files.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return source, files

    def test_runtime_files_complete_and_data_preserved_on_overlay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, files = self.fixture(root)
            private = ['工作区/模型配置.json', '工作区/cache/a.txt',
                       '工作区/日志/a.log', '工作区/raw/a.pdf',
                       '工作区/unpacked/a.pdf', '工作区/上传/a.pdf',
                       '工作区/浏览器配置/state.json', '1 申报材料/本地企业.pdf',
                       '2 企业名单/名单.xlsx', '3 审查结果/历史.docx', 'secret.env']
            for name in private:
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'LOCAL_PRIVATE_SENTINEL')
            before = {p.relative_to(source).as_posix(): p.read_bytes()
                      for p in source.rglob('*') if p.is_file()}
            output = root / 'update.zip'
            packager.build(output, source=source)
            with zipfile.ZipFile(output) as archive:
                manifest = json.loads(archive.read('更新清单.json'))
                payload = {r['path']: r for r in manifest['files'] if r['origin'] == 'runtime'}
                self.assertEqual(set(payload), set(files))
                for name, data in files.items():
                    self.assertEqual(archive.read(name), data)
                    self.assertEqual(payload[name]['sha256'], hashlib.sha256(data).hexdigest())
                self.assertFalse(set(private) & set(archive.namelist()))
                self.assertFalse(any(b'LOCAL_PRIVATE_SENTINEL' in archive.read(n) for n in archive.namelist()))
                leader = root / 'leader'
                for name in private:
                    path = leader / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b'LEADER_KEEP')
                archive.extractall(leader)
                for name in private:
                    self.assertEqual((leader / name).read_bytes(), b'LEADER_KEEP')
                packager.verify_archive(output, source)
                (source / '_internal/same.dll').write_bytes(b'tampered')
                with self.assertRaises((ValueError, RuntimeError)):
                    packager.verify_archive(output, source)
            after = {p.relative_to(source).as_posix(): p.read_bytes()
                     for p in source.rglob('*') if p.is_file()}
            after['_internal/same.dll'] = before['_internal/same.dll']
            self.assertEqual(before, after)

    def test_unknown_or_sensitive_settings_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, _ = self.fixture(root)
            for settings in [{'company_concurrency': 8, 'api_key': 'SECRET'},
                             {'company_concurrency': True}, {'company_concurrency': 9}]:
                (source / '工作区/运行设置.json').write_text(json.dumps(settings))
                with self.assertRaises(ValueError):
                    packager.build(root / 'bad.zip', source=source)
                self.assertFalse((root / 'bad.zip').exists())

    def test_missing_runtime_and_output_inside_source_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, _ = self.fixture(root)
            with self.assertRaises(ValueError):
                packager.build(source / 'update.zip', source=source)
            (source / '形式审查智能体.exe').unlink()
            with self.assertRaises(FileNotFoundError):
                packager.build(root / 'bad.zip', source=source)

    def test_old_rebuild_cli_is_rejected(self):
        result = subprocess.run([sys.executable, str(ROOT / 'build_update.py'), '--rebuild'],
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)

    def test_unreadable_dependency_directory_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, _ = self.fixture(root)
            locked = source / '_internal/locked'
            locked.mkdir()
            (locked / 'required.dll').write_bytes(b'required')
            original_scandir = packager.os.scandir

            def denied(path):
                if Path(path) == locked:
                    raise PermissionError('dependency is unreadable')
                return original_scandir(path)

            with mock.patch.object(packager.os, 'scandir', side_effect=denied):
                with self.assertRaises(PermissionError):
                    packager.build(root / 'bad.zip', source=source)
            self.assertFalse((root / 'bad.zip').exists())


if __name__ == '__main__':
    unittest.main()
