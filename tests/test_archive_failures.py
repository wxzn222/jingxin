import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import ingest
from precheck import paths


class ArchiveFailureTests(unittest.TestCase):
    def test_broken_company_zip_is_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inbox, unpacked = root / 'in', root / 'unpacked'
            inbox.mkdir(); unpacked.mkdir()
            (inbox / '甲有限公司-其他附件.zip').write_bytes(b'broken ZIP')
            with patch.object(paths, 'INBOX_DIR', inbox), patch.object(paths, 'UNPACKED_DIR', unpacked), patch.object(ingest, '_load_manifest', return_value={}), patch.object(ingest, '_save_manifest'):
                docs = ingest.collect(['甲有限公司'], [])
            self.assertEqual([d['company'] for d in docs], ['甲有限公司'])
            self.assertIn('ingest_error', docs[0])

    def test_unsupported_archive_contents_are_visible_for_company(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inbox, unpacked = root / 'in', root / 'unpacked'
            inbox.mkdir(); unpacked.mkdir()
            with zipfile.ZipFile(inbox / '甲有限公司-其他附件.zip', 'w') as z:
                z.writestr('文件.txt', '无可识别材料')
            with patch.object(paths, 'INBOX_DIR', inbox), patch.object(paths, 'UNPACKED_DIR', unpacked), patch.object(ingest, '_load_manifest', return_value={}), patch.object(ingest, '_save_manifest'):
                docs = ingest.collect(['甲有限公司'], [])
            self.assertEqual(docs[0]['company'], '甲有限公司')
            self.assertIn('ingest_error', docs[0])


if __name__ == '__main__':
    unittest.main()
