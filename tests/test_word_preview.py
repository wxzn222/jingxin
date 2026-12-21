import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import report
from precheck import docx_preview, native_docx


class WordPreviewTests(unittest.TestCase):
    def test_legacy_doc_uses_native_pdf_or_explains_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / '公司简介.doc'
            source.write_bytes(b'legacy Word')
            with patch.object(native_docx, 'export', return_value={'path': 'preview.pdf', 'status': 'partial'}):
                self.assertEqual(docx_preview.create(source, td)['path'], 'preview.pdf')
            with patch.object(native_docx, 'export', return_value={'status': 'unavailable'}):
                links = report._docx_view_links({'path': str(source)})
            self.assertIn('该 Word 文件无法完整读取，请人工打开原文件，核对其中的材料内容。', links)
            self.assertIn(source.as_uri(), links)


if __name__ == '__main__':
    unittest.main()
