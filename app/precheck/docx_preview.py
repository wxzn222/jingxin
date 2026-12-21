"""Reading-only DOCX preview. Never used for classification or evidence page numbers."""
import hashlib
import json
import uuid
import zipfile
from pathlib import Path
from . import docx_convert, native_docx

VERSION = 'docx-reading-preview-v2'
WIDTH, HEIGHT = 595, 842


def _wrap(text, font, width=511, fontsize=10):
    widths = {}
    for paragraph in text.split('\n'):
        line, used = '', 0
        for ch in paragraph.replace('\t', '    '):
            if ch not in widths:
                widths[ch] = font.text_length(ch, fontsize=fontsize)
            advance = widths[ch]
            if line and used + advance > width:
                yield line
                line, used = '', 0
            line += ch
            used += advance
        yield line


def _decorate(page, name, index, partial=False):
    page.insert_text((42, 30), 'DOCX重排阅读预览', fontname='china-s', fontsize=11)
    # Keep the filename separate from the body and avoid truncating the body.
    title = name if len(name) <= 40 else name[:37] + '...'
    page.insert_text((42, 47), title, fontname='china-s', fontsize=9)
    note = ('该 Word 文件无法完整读取，请人工打开原文件，核对其中的材料内容。' if partial else '排版可能与Word不同，原始格式请查看Word原件。')
    page.insert_text((42, 809), note, fontname='china-s', fontsize=9)
    page.insert_text((510, 809), str(index), fontsize=9)


def create(source, cache_dir):
    native = native_docx.export(source, Path(cache_dir) / 'native')
    if native.get('path'):
        return native
    if Path(source).suffix.lower() == '.doc':
        raise ValueError('legacy_word_preview_requires_office')
    return dict(_reflow(source, cache_dir), engine='reflow')


def _reflow(source, cache_dir):
    import pymupdf
    source = Path(source)
    content = source.read_bytes()
    key = hashlib.sha256(VERSION.encode('ascii') + content).hexdigest()
    cache_dir = Path(cache_dir); cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / (key + '.pdf'); marker = target.with_suffix('.json')
    if target.is_file() and marker.is_file():
        try:
            status = json.loads(marker.read_text(encoding='utf-8'))['status']
            if status in ('ok', 'partial'):
                return {'path': str(target), 'status': status}
        except (ValueError, KeyError, OSError):
            pass
    pdf = pymupdf.open()
    font = pymupdf.Font('china-s')
    lines = []
    partial = False
    def flush():
        while lines:
            chunk = lines[:50]; del lines[:50]
            page = pdf.new_page(width=WIDTH, height=HEIGHT)
            for i, line in enumerate(chunk):
                page.insert_text((42, 78 + i * 14), line, fontname='china-s', fontsize=10)
            _decorate(page, source.name, len(pdf))
    temporary = target.with_name(key + '.' + uuid.uuid4().hex + '.tmp')
    try:
        for text, images in docx_convert._blocks(source, include_toc=True):
            if text:
                lines.extend(_wrap(text, font))
            if images:
                flush()
                for image in images:
                    ok = docx_convert._image_page(pdf, image, '')
                    partial |= not ok
                    _decorate(pdf[-1], source.name, len(pdf), partial=not ok)
        flush()
        if not len(pdf):
            raise ValueError('empty_docx')
        with zipfile.ZipFile(source) as archive:
            xml = archive.read('word/document.xml')
            unsupported = any(tag in xml for tag in (b'<w:pict', b'<w:object', b'<w:altChunk', b'<m:oMath'))
        if unsupported:
            partial = True
            page = pdf.new_page(width=WIDTH, height=HEIGHT)
            page.insert_text((42, 90), '该 Word 文件无法完整读取，请人工打开原文件，核对其中的材料内容。', fontname='china-s', fontsize=9)
            _decorate(page, source.name, len(pdf), partial=True)
        pdf.set_metadata({'title': source.name + ' - DOCX重排阅读预览'})
        pdf.save(temporary, garbage=3, deflate=True)
        temporary.replace(target)
        status = 'partial' if partial else 'ok'
        marker.write_text(json.dumps({'status': status}), encoding='utf-8')
        return {'path': str(target), 'status': status}
    finally:
        pdf.close()
        if temporary.exists():
            temporary.unlink()
