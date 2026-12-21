# -*- coding: utf-8 -*-
"""预热全量文字缓存（原生文字层直读，扫描件走 OCR）。可反复执行，已缓存的自动跳过。

这一步通常是最慢的：扫描件按约 2 秒/页 OCR。第一次跑一批几百页的材料要几十分钟，
第二次跑同样的材料只要几秒（缓存命中）。

跑的时候画一条实时进度条：

    [██████████░░░░░░░░░░]  48%  已认字 12/25 份 · 页 96/201 · 已用 03:12 · 预计还要 03:30

进度靠一张跨进程共享的小表（multiprocessing.Manager）拿到「每份材料认到第几页」，
所以哪怕一份 200 页的扫描件要认 6 分钟，进度条也在动，不会看着像卡死。
"""

import json
import os
import shutil
import sys
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from precheck import paths, textract

POLL_SECONDS = 0.8      # 进度条刷新间隔（秒）
LOG_EVERY = 25          # 每完成多少份，留一行永久记录（方便往上翻）
PIPE_EVERY = 2.0        # 输出被重定向时（网页版就是），每隔几秒留一行进度
BAR_MIN, BAR_MAX = 10, 36
_NOTE_PREFIX = "　← "
PROGRESS_FILE = paths.CACHE_DIR / "ocr_progress.json"


def _dw(s: str) -> int:
    """按显示宽度算字符：中文占 2 列，不这么算进度条会歪。"""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def _pad(s: str, width: int) -> str:
    """截断并补空格到指定显示宽度，保证原地刷新不留残影。"""
    s = s.replace("\r", " ").replace("\n", " ")
    if _dw(s) > width:
        out, w = "", 0
        for c in s:
            cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
            if w + cw > width:
                break
            out += c
            w += cw
        s = out
    return s + " " * max(0, width - _dw(s))


def _hms(sec: float) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _clip(s: str, limit: int) -> str:
    """把长文件名剪到 limit 列以内，文件名太长会把进度条挤变形。"""
    if _dw(s) <= limit:
        return s
    out, w = "", 0
    for c in s:
        cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
        if w + cw > limit - 1:
            break
        out += c
        w += cw
    return out + "…"


def _estimate_pages(path: Path) -> int:
    """预估页数：PDF 直接问页数（只读目录，很快），图片 / Word 按 1 页算。"""
    if path.suffix.lower() == ".pdf":
        try:
            import pymupdf
            with pymupdf.open(path) as doc:
                return max(1, doc.page_count)
        except Exception:
            return 1
    return 1


class ProgressBar:
    """第 3 步的实时进度条；不是真控制台（比如输出被重定向）时不画，只留文字记录。"""

    def __init__(self, files_total: int, pages_total: int):
        self.files_total = max(1, files_total)
        self.pages_total = max(1, pages_total)
        self.tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
        try:
            "██░░".encode(sys.stdout.encoding or "utf-8")
            self.full, self.empty = "█", "░"
        except Exception:
            self.full, self.empty = "#", "-"
        self.t0 = time.time()
        self.samples = []
        self.done_files = 0
        self.done_pages = 0
        self.drawn = False
        self.last_pipe = 0.0

    # ---------------------------------------------------------- 剩余时间
    def _eta(self, pages_done: int) -> str:
        """只按最近 90 秒的速度估，避免前松后紧估得离谱。"""
        now = time.time()
        self.samples.append((now, pages_done))
        while len(self.samples) > 2 and now - self.samples[0][0] > 90:
            self.samples.pop(0)
        t0, p0 = self.samples[0]
        span = now - t0
        if pages_done >= self.pages_total:
            return "00:00"
        if span < 5 or pages_done <= p0:
            return "--:--"
        return _hms((self.pages_total - pages_done) * span / (pages_done - p0))

    def _width(self) -> int:
        try:
            cols = shutil.get_terminal_size((100, 25)).columns
        except Exception:
            cols = 100
        return max(60, min(cols - 1, 110))

    def _line(self, inflight: dict) -> str:
        pages_done = self._pages_done(inflight)
        pct = pages_done / self.pages_total
        if not inflight and self.done_files >= self.files_total:
            pct = 1.0
        width = self._width()
        tail = (f" {int(pct * 100):3d}%  已认字 {self.done_files}/{self.files_total} 份"
                f" · 页 {pages_done}/{self.pages_total}"
                f" · 已用 {_hms(time.time() - self.t0)}"
                f" · 预计还要 {self._eta(pages_done)}")
        # 右边顺手报一份「正在认字」的文件名；位置不够就把文件名剪短，再不够就不显示。
        note = ""
        if inflight:
            room = width - 2 - BAR_MIN - _dw(tail) - _dw(_NOTE_PREFIX)
            if room >= 8:
                note = _NOTE_PREFIX + _clip(sorted(Path(p).name for p in inflight)[0], room)
        bar_len = max(BAR_MIN, min(BAR_MAX, width - 2 - _dw(tail) - _dw(note)))
        filled = int(round(bar_len * pct))
        line = f"[{self.full * filled}{self.empty * (bar_len - filled)}]{tail}"
        if note and _dw(line) + _dw(note) <= width:
            line += note
        return line

    def draw(self, inflight: dict) -> None:
        if not self.tty:
            # 输出被重定向时（双击网页版就是这个情况）不画进度条，改成每隔几秒留一行
            # 「已认字 a/b 份，页 x/y」——网页那边就靠这一行显示「已认到第几页」和剩余时间。
            now = time.time()
            if now - self.last_pipe < PIPE_EVERY:
                return
            self.last_pipe = now
            print(self._pipe_line(inflight), flush=True)
            return
        sys.stdout.write("\r" + _pad(self._line(inflight), self._width()))
        sys.stdout.flush()
        self.drawn = True

    def _pages_done(self, inflight: dict) -> int:
        """这一批已经认到第几页（已完成的份 + 正在认的那几份认到第几页）。"""
        return min(self.done_pages + sum(d for d, _ in inflight.values()), self.pages_total)

    def _pipe_line(self, inflight: dict) -> str:
        """给网页 / 日志看的一行进度；带 [进度] 前缀，网页靠它认出这是进度播报。"""
        return (f"[进度] 已认字 {self.done_files}/{self.files_total} 份，"
                f"页 {self._pages_done(inflight)}/{self.pages_total}")

    def note(self, text: str) -> None:
        """留一行永久记录：先把进度条擦掉，再正常打印。"""
        if self.tty and self.drawn:
            sys.stdout.write("\r" + " " * self._width() + "\r")
        print(text, flush=True)
        self.drawn = False

    def finish(self) -> None:
        if self.tty and self.drawn:
            sys.stdout.write("\n")
            sys.stdout.flush()
        self.drawn = False


def _write_progress(files_done, files_total, pages_done, pages_total):
    """写一份跨进程可读的页级进度，供网页端兜底计算剩余时间。"""
    payload = {
        "run_dir": os.environ.get("XSSJ_RUN_DIR", ""),
        "files_done": int(files_done),
        "files_total": int(files_total),
        "pages_done": int(pages_done),
        "pages_total": int(pages_total),
        "ts": time.time(),
    }
    tmp = PROGRESS_FILE.with_suffix(".json.tmp")
    try:
        PROGRESS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, PROGRESS_FILE)
    except Exception:
        pass


def _shared_progress():
    """跨进程共享的进度表；起不来就退化成只按份数算进度，不影响认字。"""
    try:
        import multiprocessing as mp
        manager = mp.Manager()
        return manager.dict(), manager
    except Exception as exc:
        print(f"[提示] 逐页进度不可用（{type(exc).__name__}），进度条改按份数显示。", flush=True)
        return None, None


def legacy_main():
    docs_path = paths.CACHE_DIR / "docs_raw.json"
    if not docs_path.exists():
        print("还没收集材料，先跑 ingest.py。")
        return
    docs = json.load(open(docs_path, encoding="utf-8"))
    all_paths = [Path(d["path"]) for d in docs]
    todo = [p for p in all_paths if not textract.has_cache(p)]
    print(f"材料总数 {len(all_paths)}，需要认字 {len(todo)} 份", flush=True)
    if not todo:
        print("认字缓存已是最新，跳过（这一步不花时间）")
        return

    print("正在数页数、估算工作量…", flush=True)
    pages_total = sum(_estimate_pages(p) for p in todo)
    print(f"需要认字 {len(todo)} 份、约 {pages_total} 页；扫描件约 2 秒/页，这一步第一次最慢。",
          flush=True)

    progress, manager = _shared_progress()
    bar = ProgressBar(len(todo), pages_total)
    t0 = time.time()
    _write_progress(0, len(todo), 0, pages_total)

    def tick(done_files: int, just_pages: int):
        bar.done_files = done_files
        bar.done_pages += just_pages
        snap = {}
        if progress is not None:
            try:
                snap = dict(progress)
            except Exception:
                snap = {}
        bar.draw(snap)
        _write_progress(done_files, len(todo), bar._pages_done(snap), pages_total)
        if done_files and done_files % LOG_EVERY == 0 and done_files < len(todo):
            bar.note(f"  [{_hms(time.time() - t0)}] 已认字 {done_files}/{len(todo)} 份，"
                     f"页 {bar.done_pages}/{pages_total}")

    try:
        textract.prebuild([str(p) for p in todo], workers=12,
                          progress=progress, tick=tick, poll=POLL_SECONDS)
    finally:
        bar.finish()
        if progress is not None:
            try:
                progress.close()
            except Exception:
                pass
        if manager is not None:
            try:
                manager.shutdown()
            except Exception:
                pass

    _write_progress(len(todo), len(todo), pages_total, pages_total)
    dt = time.time() - t0
    print(f"认字完成：{len(todo)} 份、{pages_total} 页，用时 {_hms(dt)}（{dt:.0f} 秒）", flush=True)


def main():
    """Warm caches in bounded company processes, rather than one unbounded pool."""
    from precheck import company_batch
    from precheck.atomic_cache import write_text
    docs_path = paths.CACHE_DIR / 'docs_raw.json'
    docs = json.loads(docs_path.read_text(encoding='utf-8'))
    companies = list(dict.fromkeys(d['company'] for d in docs))
    jobs = [{'company': co, 'docs': [d for d in docs if d['company'] == co],
             'phase': 'prebuild'} for co in companies]
    workers = company_batch.load_settings(paths.WORK_DIR)['company_concurrency']
    failures = []
    print('材料总数 %s；按企业隔离执行文本识别，单家超时不阻断其他企业。' % len(docs), flush=True)
    for index, h, _ in company_batch.iter_reviews(jobs, paths.CACHE_DIR / '识别记录', workers,
                                                 failures=failures):
        print('文本识别完成：%s（%s 页）' % (companies[index], h['pages_done']), flush=True)
    write_text(paths.CACHE_DIR / 'prebuild_failures.json', json.dumps(failures, ensure_ascii=False))
    print('文本识别阶段结束：成功 %s 家，未完成 %s 家。' % (len(jobs) - len(failures), len(failures)), flush=True)


if __name__ == "__main__":
    main()
