import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from precheck import textract


class ImageFramesTests(unittest.TestCase):
    def test_all_tiff_frames_are_extracted(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / '多页材料.tiff'
            with Image.new('RGB', (20, 20), 'red') as one, Image.new('RGB', (20, 20), 'blue') as two:
                one.save(p, save_all=True, append_images=[two])
            with patch.object(textract, '_ocr_array', side_effect=['第一页', '第二页']) as ocr:
                pages = textract.extract(p)
            self.assertEqual([p['page'] for p in pages], [1, 2])
            self.assertEqual([p['text'] for p in pages], ['第一页', '第二页'])
            self.assertEqual(ocr.call_count, 2)


if __name__ == '__main__':
    unittest.main()
