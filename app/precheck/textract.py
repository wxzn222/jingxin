# -*- coding: utf-8 -*-
"""材料文本抽取：原生文字层优先，扫描页回落 OCR；结果按文件指纹落盘缓存。

对外只暴露两个函数：
    get_pages(path)          -> [{"page":1, "text":"...", "src":"native|ocr|none", "chars":N}, ...]
    prebuild(paths, workers, progress, tick) -> 并行预热缓存（带实时进度回调）
"""

import hashlib
import json
import os
import re
import unicodedata
from concurrent.futures import (FIRST_COMPLETED, ProcessPoolExecutor,
                                as_completed, wait)
from pathlib import Path

from . import rules
from .atomic_cache import read_text, write_text

TEXT_CACHE_DIR = rules.TEXT_CACHE_DIR
TEXT_CACHE_DIR.mkdir(parents=True, exist_ok=True)

NATIVE_MIN_CHARS = 60      # 页面原生文字低于此值即认定无文字层，转 OCR
DOCX_TEXT_MIN = 60        # docx 正文字数低于此值即认为正文为空，转 OCR 内嵌图片
OCR_DPI = 150

_OCR = None
_WARNED = set()


# ------------------------------------------------------------------ 文本规范化
_PUNCT = re.compile(r"[\s\u3000!-/:-@\[-`{-~\u2018\u2019\u201c\u201d\u2026\u2014\uFF01-\uFF5E]+")

def normalize(text: str) -> str:
    """折叠空白与标点，用于关键词命中判断，避免 OCR 空格/全半角差异干扰。"""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    return _PUNCT.sub("", text)


def _fingerprint(path: Path) -> str:
    digest = hashlib.sha256(('text-v2:' + path.suffix.lower()).encode())
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _cache_path(path: Path) -> Path:
    return TEXT_CACHE_DIR / f"{_fingerprint(path)}.json"


def _valid_pages(pages):
    return (isinstance(pages, list) and bool(pages) and
            all(isinstance(p, dict) and p.get('src') not in ('error', 'unsupported', 'none')
                and not p.get('error') and isinstance(p.get('text'), str)
                and isinstance(p.get('page'), int) for p in pages))


def has_cache(path):
    try:
        return _valid_pages(json.loads(read_text(_cache_path(Path(path)))))
    except (OSError, ValueError, TypeError):
        return False


# ------------------------------------------------------------------ 进度上报
# 进度表是一张跨进程共享的小字典（multiprocessing.Manager().dict()）：
#   key = 文件路径，value = (已认到第几页, 这份共几页)
# 父进程每秒读一次用来画进度条；拿不到进度表时全程静默，不影响认字本身。
def _prog_set(progress, key, done, total) -> None:
    if progress is None:
        return
    try:
        progress[key] = (int(done), int(total))
    except Exception:
        pass


def _prog_drop(progress, key) -> None:
    if progress is None:
        return
    try:
        progress.pop(key, None)
    except Exception:
        pass


def _notify(on_page, done: int, total: int) -> None:
    """页级回调；回调坏了不许影响认字本身。"""
    if on_page is None:
        return
    try:
        on_page(done, total)
    except Exception:
        pass


# ------------------------------------------------------------------ OCR
def _ocr_engine():
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        try:
            _OCR = RapidOCR(intra_op_num_threads=2)
        except TypeError:
            _OCR = RapidOCR()
    return _OCR


def _ocr_array(arr) -> str:
    try:
        res, _ = _ocr_engine()(arr)
    except Exception as exc:                     # OCR 失败不应中断整批
        key = type(exc).__name__
        if key not in _WARNED:
            _WARNED.add(key)
            print(f"[warn] OCR 失败: {key}: {exc}")
        raise RuntimeError('OCR_RETRY_REQUIRED') from exc
    if not res:
        return ""
    return "\n".join(line[1] for line in res)


def _pix_to_array(pix):
    import numpy as np
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n == 4:
        arr = arr[:, :, :3]
    return arr


# ------------------------------------------------------------------ 坏文字层
# PDF 自带文字层坏掉（字体没带 ToUnicode 映射）时，解出来是别的文字系统的乱码。
# 真实样本（2026-10-10 同事反馈）：策马服装 第8-14 页《信用中国·公共信用信息报告》
# 被解成 `ࡣыչள…` 这种印度/西里尔文字（src=native），程序信了文字层 ->
# 既认不出信用报告（判「缺失」），又把这 7 页并进上一段「社保证明」。
# 这类页是有图的，丢掉文字层、按页图重新认字就恢复正常（实测重认回来就是标准报告）。
GARBAGE_RATE = 0.4        # 非中非英字符占比超过它就当「坏文字层」
GARBAGE_MIN_CHARS = 20    # 太短的一页不判（免得把『Ⅰ Ⅱ』这类符号页误伤）


def _looks_broken(text: str) -> bool:
    """文字层是不是坏的：既不是中文、也不是常见英文/符号的字符占了多数。"""
    s = (text or "").strip()
    if len(s) < GARBAGE_MIN_CHARS:
        return False
    bad = total = 0
    for ch in s:
        if ch.isspace():
            continue
        total += 1
        code = ord(ch)
        ok = ((0x20 <= code < 0x7F)
              or (0x4E00 <= code <= 0x9FFF)      # 中日韩汉字
              or (0x3000 <= code <= 0x303F)      # 中文标点
              or (0xFF00 <= code <= 0xFFEF)      # 全角
              or (0x2010 <= code <= 0x2027)      # 破折号/省略号等
              or (0x2460 <= code <= 0x24FF)      # ① ② ③
              or (0x25A0 <= code <= 0x27BF))     # ■ ● ★ ✔ 等符号
        if not ok:
            bad += 1
    return total >= GARBAGE_MIN_CHARS and bad / total >= GARBAGE_RATE

def _page_text_from_pdf(doc, index: int):
    page = doc[index]
    native = page.get_text("text") or ""
    if len(native.strip()) >= NATIVE_MIN_CHARS and not _looks_broken(native):
        return native.strip(), "native"
    pix = page.get_pixmap(dpi=OCR_DPI)
    text = _ocr_array(_pix_to_array(pix)).strip()
    if text or not native.strip():
        return text, "ocr"
    return native.strip(), "native"      # 认字也没结果：退回文字层，行为与改动前一致


# ------------------------------------------------------------------ 各类型抽取
_MUPDF_QUIET = False


def _quiet_mupdf():
    """PDF 里带电子签章时 muPDF 会往控制台吐一堆英文告警，会吓到人，关掉它。"""
    global _MUPDF_QUIET
    if _MUPDF_QUIET:
        return
    try:
        import pymupdf
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_display_warnings(False)
    except Exception:
        pass
    _MUPDF_QUIET = True


def _extract_pdf(path: Path, on_page=None):
    import pymupdf
    _quiet_mupdf()
    pages = []
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise RuntimeError("PDF 已加密，需人工处理")
        total = doc.page_count
        _notify(on_page, 0, total)      # 先把总页数报出去，进度条才知道分母
        for i in range(total):
            try:
                text, src = _page_text_from_pdf(doc, i)
            except Exception as exc:
                text, src = f"[页面解析失败: {type(exc).__name__}]", "none"
            pages.append({"page": i + 1, "text": text, "src": src, "chars": len(text)})
            _notify(on_page, i + 1, total)
    return pages


def _extract_image(path: Path, on_page=None):
    import numpy as np
    from PIL import Image
    pages = []
    with Image.open(path) as im:
        total = getattr(im, 'n_frames', 1)
        _notify(on_page, 0, total)
        for i in range(total):
            im.seek(i)
            text = _ocr_array(np.array(im.convert('RGB'))).strip()
            pages.append({'page': i + 1, 'text': text, 'src': 'ocr', 'chars': len(text)})
            _notify(on_page, i + 1, total)
    return pages


def _extract_docx(path: Path, on_page=None):
    import docx
    _notify(on_page, 0, 1)
    d = docx.Document(str(path))
    chunks = [p.text for p in d.paragraphs if p.text.strip()]
    for tbl in d.tables:                        # 自评表等大量内容在表格里
        for row in tbl.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                chunks.append(" | ".join(cells))
    text = "\n".join(chunks).strip()
    src = "native"
    if len(text) < DOCX_TEXT_MIN:               # 正文是空白页、内容只有贴图时
        embedded = _ocr_docx_media(path)
        if embedded:
            text = (text + "\n" + embedded).strip()
            src = "native+ocr"
    _notify(on_page, 1, 1)
    return [{"page": 1, "text": text, "src": src, "chars": len(text)}]


def _ocr_docx_media(path: Path) -> str:
    """docx 正文为空、内容全是贴图时，把内嵌图片抽出来做 OCR。"""
    import io
    import zipfile
    import numpy as np
    from PIL import Image
    out = []
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist()
                     if n.startswith("word/media/")
                     and Path(n).suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")]
            for n in sorted(names):
                with Image.open(io.BytesIO(z.read(n))) as im:
                    txt = _ocr_array(np.array(im.convert("RGB"))).strip()
                if txt:
                    out.append(txt)
    except Exception as exc:
        print(f"[warn] docx 内嵌图片 OCR 失败 {path.name}: {type(exc).__name__}")
        raise RuntimeError("OCR_RETRY_REQUIRED") from exc
    return "\n".join(out)


def _extract_doc(path: Path, on_page=None):
    """老版 .doc 无解析库：对原始字节做 GBK / UTF-16 双路解码，取中文密度高者。"""
    _notify(on_page, 0, 1)
    data = path.read_bytes()
    cands = []
    for enc in ("gbk", "utf-16-le"):
        try:
            cands.append(data.decode(enc, errors="ignore"))
        except Exception:
            pass
    def score(s: str) -> float:
        cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
        return cjk
    best = max(cands, key=score) if cands else ""
    runs = re.findall(r"[\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9（）()、，。：:；;%\-]{1,60}", best)
    text = "\n".join(runs)
    _notify(on_page, 1, 1)
    return [{"page": 1, "text": text, "src": "doc-heuristic", "chars": len(text)}]


_EXTRACTORS = {
    "pdf": _extract_pdf,
    "jpg": _extract_image, "jpeg": _extract_image, "png": _extract_image,
    "bmp": _extract_image, "tif": _extract_image, "tiff": _extract_image,
    "docx": _extract_docx,
    "doc": _extract_doc,
}


# ------------------------------------------------------------------ 对外接口
def extract(path: Path, on_page=None):
    ext = Path(path).suffix.lower().lstrip(".")
    fn = _EXTRACTORS.get(ext)
    if fn is None:
        _notify(on_page, 1, 1)
        return [{"page": 1, "text": "", "src": "unsupported", "chars": 0}]
    return fn(Path(path), on_page)


def _run_one(path_str: str, progress=None):
    path = Path(path_str)
    cpath = _cache_path(path)
    if cpath.exists():
        _prog_drop(progress, path_str)
        try:
            saved = json.loads(read_text(cpath))
            if _valid_pages(saved):
                return path_str, saved, True
        except Exception:
            pass
    _prog_set(progress, path_str, 0, 0)
    try:
        pages = extract(path, lambda done, total: _prog_set(progress, path_str, done, total))
    except Exception as exc:
        pages = [{"page": 1, "text": "", "src": "error", "chars": 0,
                  "error": f"{type(exc).__name__}: {exc}"}]
    finally:
        _prog_drop(progress, path_str)
    try:
        if _valid_pages(pages):
            write_text(cpath, json.dumps(pages, ensure_ascii=False))
    except Exception:
        pass
    return path_str, pages, False


def get_pages(path) -> list:
    _, pages, _ = _run_one(str(path))
    return pages


def prebuild(paths, workers: int = 10, verbose: bool = True,
             progress=None, tick=None, poll: float = 1.0):
    """并行预热文本缓存；已缓存的文件直接跳过。

    progress : 跨进程共享的进度表，用来画实时进度条（拿不到就传 None）。
    tick     : 回调 tick(已完成份数, 刚完成那份的页数)。每完成一份调一次；
               一份都没完成时，每 poll 秒也会调一次，好让进度条一直动。
    """
    todo = []
    for p in paths:
        p = Path(p)
        if not has_cache(p):
            todo.append(str(p))
    if not todo:
        if verbose:
            print("文本缓存已是最新，无需抽取")
        if tick:
            tick(0, 0)
        return 0
    if verbose:
        print(f"待抽取 {len(todo)} 份材料，并发 {workers}", flush=True)
    done = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        pending = {pool.submit(_run_one, s, progress) for s in todo}
        while pending:
            finished, pending = wait(pending, timeout=poll,
                                     return_when=FIRST_COMPLETED)
            for fut in finished:
                done += 1
                try:
                    just_pages = len(fut.result()[1])
                except Exception:
                    just_pages = 0        # 单份材料失败不该带崩整批
                if tick:
                    tick(done, just_pages)
                elif verbose and (done % 25 == 0 or done == len(todo)):
                    print(f"  已抽取 {done}/{len(todo)}", flush=True)
            if not finished and tick:
                tick(done, 0)             # 这一拍还没人完成，也要刷新进度条
    return done


def build_document_text(pages) -> str:
    return "\n".join(p["text"] for p in pages if p.get("text"))
