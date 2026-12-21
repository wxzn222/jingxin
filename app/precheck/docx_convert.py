"""Make bounded, ordered PDF review pages from compound DOCX documents."""

import hashlib
import io
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from . import native_docx

VERSION = 'docx-review-v4'


def cache_version():
    return VERSION + '|' + native_docx.cache_version()
MAX_IMAGE_PIXELS = 25_000_000
PAGE_WIDTH, PAGE_HEIGHT = 595, 842
NS = {
    'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
}
MATERIAL_TITLES = ('自评表', '营业执照', '社保证明', '社会保险', '信用报告',
                   '主导产品', '高新技术企业证书', '审计报告', '知识产权')


def _toc_styles(archive):
    try:
        styles = ET.fromstring(archive.read('word/styles.xml'))
    except (KeyError, ET.ParseError):
        return set()
    ids = set()
    for style in styles.findall('.//w:style', NS):
        name = style.find('./w:name', NS)
        label = (name.attrib.get('{%s}val' % NS['w'], '') if name is not None else '').lower()
        if label.startswith('toc') or '目录' in label:
            ids.add(style.attrib.get('{%s}styleId' % NS['w']))
    return ids


def _blocks(path, include_toc=False):
    with zipfile.ZipFile(path) as archive:
        document = ET.fromstring(archive.read('word/document.xml'))
        relations = ET.fromstring(archive.read('word/_rels/document.xml.rels')) if 'word/_rels/document.xml.rels' in archive.namelist() else []
        targets = {item.attrib['Id']: item.attrib.get('Target', '') for item in relations}
        toc_styles = _toc_styles(archive)
        for paragraph in document.findall('.//w:body//w:p', NS):
            style = paragraph.find('./w:pPr/w:pStyle', NS)
            if not include_toc and style is not None and style.attrib.get('{%s}val' % NS['w']) in toc_styles:
                continue
            text = ''.join(item.text or '' for item in paragraph.findall('.//w:t', NS)).strip()
            if not include_toc and text == '目录':
                continue
            images = []
            for blip in paragraph.findall('.//a:blip', NS):
                rid = blip.attrib.get('{%s}embed' % NS['r'])
                target = targets.get(rid, '')
                if target:
                    member = target.lstrip('/')
                    if not member.startswith('word/'):
                        member = 'word/' + member
                    if member in archive.namelist():
                        images.append(archive.read(member))
            if text or images:
                yield text, images


def needs_conversion(path):
    try:
        with zipfile.ZipFile(path) as archive:
            if any(name.startswith('word/media/') for name in archive.namelist()):
                return True
        titles = set()
        with zipfile.ZipFile(path) as archive:
            document = ET.fromstring(archive.read('word/document.xml'))
            toc_styles = _toc_styles(archive)
            for paragraph in document.findall('.//w:body//w:p', NS):
                style = paragraph.find('./w:pPr/w:pStyle', NS)
                if style is not None and style.attrib.get('{%s}val' % NS['w']) in toc_styles:
                    continue
                text = ''.join(item.text or '' for item in paragraph.findall('.//w:t', NS)).strip()
                if _is_material_heading(text):
                    titles.update(title for title in MATERIAL_TITLES if title in text)
                if len(titles) >= 2:
                    return True
    except (OSError, ValueError, KeyError, ET.ParseError, zipfile.BadZipFile):
        return True
    return False


def _is_material_heading(text):
    return len(text) <= 70 and sum(title in text for title in MATERIAL_TITLES) == 1


def _paragraph_page(pdf, text):
    import pymupdf
    from .docx_preview import _wrap
    lines = list(_wrap(text, pymupdf.Font('china-s')))
    for start in range(0, len(lines), 53):
        page = pdf.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        for i, line in enumerate(lines[start:start+53]):
            page.insert_text((42, 52 + i * 14), line, fontname='china-s', fontsize=10)


def _image_page(pdf, image, heading):
    import pymupdf
    from PIL import Image

    page = pdf.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    if heading:
        page.insert_textbox((38, 20, PAGE_WIDTH - 38, 54), heading[:70],
                            fontname='china-s', fontsize=11)
    try:
        with Image.open(io.BytesIO(image)) as im:
            width, height = im.size
            if width * height > MAX_IMAGE_PIXELS:
                raise Image.DecompressionBombError('oversized')
            im = im.convert('RGB')
            im.thumbnail((2400, 3300))
            output = io.BytesIO()
            im.save(output, format='JPEG', quality=88)
            content = output.getvalue()
        page.insert_image(pymupdf.Rect(35, 65, PAGE_WIDTH - 35, PAGE_HEIGHT - 35),
                          stream=content, keep_proportion=True)
        return True
    except (Image.DecompressionBombError, OSError, MemoryError):
        page.insert_textbox((42, 90, PAGE_WIDTH - 42, 220),
                            'Image cannot be reviewed automatically. Manual check required.', fontsize=12)
        return False


def _fingerprint(path):
    digest = hashlib.sha256(VERSION.encode('ascii'))
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def convert(path, cache_dir):
    native = native_docx.export(path, Path(cache_dir) / 'native')
    if native.get('path'):
        return native
    result = _extract(path, cache_dir)
    return dict(result, status='partial', engine='extraction',
                warnings=['extraction_fallback'] + native.get('warnings', []),
                diagnostics=native.get('diagnostics', []))


def _extract(path, cache_dir):
    import pymupdf

    path = Path(path)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / (_fingerprint(path) + '.pdf')
    marker = target.with_suffix('.status')
    if target.is_file() and marker.is_file():
        return {'path': str(target), 'original_path': str(path),
                'status': marker.read_text(encoding='ascii')}
    pdf = pymupdf.open()
    text_buffer = []
    heading = ''
    partial = False
    try:
        for text, images in _blocks(path):
            if text:
                if text_buffer and _is_material_heading(text):
                    _paragraph_page(pdf, '\n'.join(text_buffer))
                    text_buffer.clear()
                text_buffer.append(text)
                if _is_material_heading(text):
                    heading = text
            if images:
                if text_buffer:
                    if len(text_buffer) != 1 or not _is_material_heading(text_buffer[0]):
                        _paragraph_page(pdf, '\n'.join(text_buffer))
                    text_buffer.clear()
                for image in images:
                    if not _image_page(pdf, image, heading):
                        partial = True
            elif sum(map(len, text_buffer)) > 1500:
                _paragraph_page(pdf, '\n'.join(text_buffer))
                text_buffer.clear()
        if text_buffer:
            _paragraph_page(pdf, '\n'.join(text_buffer))
        if not pdf.page_count:
            raise ValueError('empty_docx')
        temporary = target.with_suffix('.tmp')
        pdf.save(temporary, garbage=3, deflate=True)
        temporary.replace(target)
        status = 'partial' if partial else 'ok'
        marker.write_text(status, encoding='ascii')
        return {'path': str(target), 'original_path': str(path), 'status': status}
    finally:
        pdf.close()
