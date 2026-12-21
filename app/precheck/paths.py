# -*- coding: utf-8 -*-
"""统一路径：所有路径都跟着“程序自己所在的文件夹”走，换电脑、换盘符都不用改代码。

绿色包目录约定：

    形式审查\
        1 申报材料\          ← 企业材料（pdf / 压缩包 / 文件夹；兼容旧名）
        2 企业名单\          ← 命令行独立运行时的兜底；网页请随材料上传（兼容旧名）
        3 审查结果\          ← 跑完的产物（看板、Excel、证据页、结论单、数据包）
        工作区\              ← 程序自己用（解包、认字缓存），可随时删
        程序\                ← 代码
        双击开始.bat

开发目录里已经存在 `work` / `output` 时沿用旧名，保证历史缓存不失效。

「3 审查结果」按「跑第几次」分文件夹，一次运行的东西全在同一个文件夹里：

    3 审查结果\
        2026-10-06 19-33（第1次·61家）\
            看板.html                双击这个，一眼看完
            汇总表.xlsx              能转发、能存档
            证据页/                  逐家逐项的证据，点「看原件」跳 PDF 指定页
            结论单/                  一家一页的结论（给人看）
            数据包（给打分端）/        系统之间交接用，业务上不用打开
                handoff/             formal_review.v1 交接包（逐家 + _all.json）
                汇总表.csv / .md      备用格式
                本次运行统计.txt       本轮统计
                运行日志.txt          逐步运行日志
        2026-10-07 09-10（第2次·17家）\
            ……
"""

import os
import shutil
import sys
from datetime import datetime
from pathlib import Path


def _app_root() -> Path:
    env = os.environ.get("XSSJ_HOME")
    if env:
        p = Path(env).expanduser()
        if p.is_absolute():
            return p
        return (Path.cwd() / p).resolve()
    # 本文件在 <app>/程序/precheck/paths.py 或 <app>/src/precheck/paths.py
    return Path(__file__).resolve().parents[2]


APP_ROOT = _app_root()


CONTRACT_SCHEMA_NAME = "formal_review.v1.schema.json"


def contract_schema_path() -> Path:
    """Return the interface schema in both source and PyInstaller layouts."""
    relative = Path("contract") / CONTRACT_SCHEMA_NAME
    candidates = [APP_ROOT / relative]
    mei = getattr(sys, "_MEIPASS", None)
    if mei:
        candidates.append(Path(mei) / relative)
    candidates.append(APP_ROOT / "_internal" / relative)
    seen = set()
    checked = []
    for candidate in candidates:
        candidate = candidate.resolve()
        if candidate in seen:
            continue
        seen.add(candidate)
        checked.append(str(candidate))
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "缺少接口契约文件 %s，已检查：%s"
        % (CONTRACT_SCHEMA_NAME, "；".join(checked))
    )


def _pick(cn: str, en: str) -> Path:
    """开发目录沿用旧英文名，绿色包用中文名。"""
    legacy = APP_ROOT / en
    if legacy.exists():
        return legacy
    return APP_ROOT / cn


def _pick_any(cn_names, en: str) -> Path:
    """兼容旧目录名：优先英文旧名，再按顺序找中文目录，最后返回第一个中文名。"""
    legacy = APP_ROOT / en
    if legacy.exists():
        return legacy
    for cn in cn_names:
        p = APP_ROOT / cn
        if p.exists():
            return p
    return APP_ROOT / cn_names[0]


INBOX_DIR = Path(os.environ.get("XSSJ_INBOX") or _pick_any(("1 申报材料", "1 把材料放这里"), "inbox"))
ROSTER_DIR = Path(os.environ.get("XSSJ_ROSTER") or _pick_any(("2 企业名单", "2 企业名单（可选）"), "roster"))
OUTPUT_DIR = Path(os.environ.get("XSSJ_OUT") or _pick("3 审查结果", "output"))
WORK_DIR = Path(os.environ.get("XSSJ_WORK") or _pick("工作区", "work"))

RAW_DIR = WORK_DIR / "raw"                 # 原始压缩包/文件的落点
UNPACKED_DIR = WORK_DIR / "unpacked"       # 解包结果
CACHE_DIR = WORK_DIR / "cache"             # 中间结果
TEXT_CACHE_DIR = CACHE_DIR / "text"        # 每份材料的逐页文本缓存

# 旧版脚本仍在用的名字
ROOT = APP_ROOT
EXCEL_PATH = APP_ROOT / "创新型中小企业导出Excel 的副本.xls"

ALL_DIRS = (INBOX_DIR, ROSTER_DIR, OUTPUT_DIR, WORK_DIR,
            RAW_DIR, UNPACKED_DIR, CACHE_DIR, TEXT_CACHE_DIR)

# ---------------- 结果目录（3 审查结果）是按“跑第几次”分开的 ----------------
# 每跑一次，就在「3 审查结果」下面新建一个文件夹，这一次的东西全在它里面：
#
#     3 审查结果\
#         2026-10-06 19-33（第1次·61家）\
#             看板.html  汇总表.xlsx  证据页\  结论单\  数据包（给打分端）\
#         2026-10-07 09-10（第2次·17家）\
#             ……
#
# 上一次的结果原样留着，不会被这一次覆盖，也不会两批混在一起。
RUN_POINTER = CACHE_DIR / "current_run.txt"   # 这一次的结果在哪个文件夹
RUN_DONE = CACHE_DIR / "run_done.txt"         # 上一次已经跑完了


class RunLayout:
    """一次运行的结果文件夹：这一轮所有产物都落在同一个文件夹里。"""

    def __init__(self, root):
        self.root = Path(root)
        self.kanban = self.root / "看板.html"
        self.xlsx = self.root / "汇总表.xlsx"
        self.evidence = self.root / "证据页"
        self.cards = self.root / "结论单"
        self.data_pkg = self.root / "数据包（给打分端）"
        self.handoff = self.data_pkg / "handoff"
        self.run_log = self.data_pkg / "运行日志.txt"
        self.run_stats = self.data_pkg / "本次运行统计.txt"

    def mkdirs(self):
        for d in (self.evidence, self.cards, self.handoff):
            d.mkdir(parents=True, exist_ok=True)
        return self

    def __repr__(self):
        return f"RunLayout({self.root})"


def run_dirs():
    """已经跑出来的每一次结果文件夹，按时间先后排（名字里带日期，直接排就对）。"""
    if not OUTPUT_DIR.exists():
        return []
    return sorted((p for p in OUTPUT_DIR.iterdir() if p.is_dir()), key=lambda p: p.name)


def _read_text(p) -> str:
    try:
        return Path(p).read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def _write_text(p, text: str) -> None:
    try:
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        Path(p).write_text(text, encoding="utf-8")
    except Exception:
        pass


def begin_run(companies: int | None = None) -> Path:
    """开一次新的结果文件夹；同一次运行里的后续步骤会复用同一个。

    规则：
      · 绿色包一键跑时，run_all 先开好文件夹并把路径传给后面每一步（环境变量），
        所以一次双击只会产生一个文件夹；
      · 上一次没跑完的话，这一次接着往那个文件夹里写（不会留一堆半成品）；
      · 知道企业数之后，把文件夹名补成「（第N次·61家）」。
    """
    env = os.environ.get("XSSJ_RUN_DIR")
    root = Path(env) if env else None
    if root is None or not root.exists():
        last = _read_text(RUN_POINTER)
        done = _read_text(RUN_DONE)
        if last and last != done and (OUTPUT_DIR / last).exists():
            root = OUTPUT_DIR / last          # 上一次没跑完，接着写
        else:
            n = len(run_dirs()) + 1
            root = OUTPUT_DIR / f"{datetime.now():%Y-%m-%d %H-%M}（第{n}次）"
            root.mkdir(parents=True, exist_ok=True)
    if companies:
        root = _rename_with_count(root, companies)
    os.environ["XSSJ_RUN_DIR"] = str(root)
    _write_text(RUN_POINTER, root.name)
    return root


def _rename_with_count(root: Path, companies: int) -> Path:
    """把「（第1次）」补成「（第1次·61家）」，已经带家数的就不动。"""
    name = root.name
    if "家）" in name or not name.endswith("）") or "（第" not in name:
        return root
    target = OUTPUT_DIR / f"{name[:-1]}·{companies}家）"
    try:
        root.rename(target)
        return target
    except Exception:
        return root


def current_run_dir() -> Path | None:
    """这一次（或最近一次）的结果文件夹；读不到就返回 None，不新建。"""
    env = os.environ.get("XSSJ_RUN_DIR")
    if env and Path(env).exists():
        return Path(env)
    last = _read_text(RUN_POINTER)
    if last and (OUTPUT_DIR / last).exists():
        return OUTPUT_DIR / last
    dirs = run_dirs()
    return dirs[-1] if dirs else None


def layout() -> RunLayout | None:
    root = current_run_dir()
    return RunLayout(root) if root else None


def mark_run_done() -> None:
    root = current_run_dir()
    if root:
        _write_text(RUN_DONE, root.name)


def reset_dir(p) -> Path:
    """清空一个自动生成的目录：换一批材料重跑时，上一轮的旧结果不会混进来。"""
    p = Path(p)
    if p.exists():
        for item in p.iterdir():
            try:
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink()
            except Exception:
                pass
    p.mkdir(parents=True, exist_ok=True)
    return p


def ensure_dirs() -> None:
    for d in ALL_DIRS:
        d.mkdir(parents=True, exist_ok=True)


TABLE_EXTS = (".xlsx", ".xls", ".csv")
_ROSTER_HINTS = ("名单", "导出", "创新型中小企业", "企业信息")
_ROSTER_CACHE = {}


def _cached_roster_ok(p: Path) -> bool:
    """这份表能不能当名单读（要真的能读出「企业名称」列）。结果按大小+时间缓存。"""
    try:
        st = p.stat()
    except OSError:
        return False
    key = (str(p), st.st_size, int(st.st_mtime))
    if key in _ROSTER_CACHE:
        return _ROSTER_CACHE[key]
    ok = False
    if p.suffix.lower() in TABLE_EXTS and not p.name.startswith("~$"):
        try:
            from roster import read_roster
            ok = len(read_roster(p)["companies"]) >= 1
        except Exception:
            ok = False
    _ROSTER_CACHE[key] = ok
    return ok


def find_roster() -> Path | None:
    """找本批可用的 Excel / CSV 名单；找不到返回 None（按无名单退回）。

    2026-11-01 定：每批必须随材料上传申报导出表。网页上传 / 直接读文件夹时，
    XSSJ_INBOX 指向本批暂存目录，**只认这一批里的表**；不能因为本批没传，
    就回退到固定目录里上一批留下的旧 Excel。命令行独立运行时才允许最后兜底
    「2 企业名单」目录。

    文件是不是名单，用「能不能读出企业名称列」来验证，不靠文件名猜。
    """
    from batch_input import resolve_roster
    current = resolve_roster(INBOX_DIR, CACHE_DIR)
    if current['ok']:
        return Path(current['path'])
    if os.environ.get('XSSJ_INBOX'):
        return None
    # 1) 独立命令行兼容原名单目录
    if INBOX_DIR.exists():
        cands = [p for p in INBOX_DIR.rglob("*")
                 if p.is_file() and p.suffix.lower() in TABLE_EXTS
                 and not p.name.startswith("~$")]
        cands.sort(key=lambda p: (0 if any(k in p.name for k in _ROSTER_HINTS) else 1,
                                  -p.stat().st_mtime))
        for cand in cands:
            if _cached_roster_ok(cand):
                return cand

    # 网页/指定文件夹模式：本批没传名单就是没传，绝不拿旧表顶替
    if os.environ.get("XSSJ_INBOX"):
        return None

    # 2) 只有命令行独立运行时，才把固定目录当兜底
    if ROSTER_DIR.exists():
        hits = [p for p in ROSTER_DIR.glob("*")
                if p.is_file() and p.suffix.lower() in TABLE_EXTS
                and not p.name.startswith("~$")]
        hits.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for hit in hits:
            if _cached_roster_ok(hit):
                return hit
    return None

if __name__ == "__main__":
    for k in ("APP_ROOT", "INBOX_DIR", "ROSTER_DIR", "OUTPUT_DIR", "WORK_DIR", "TEXT_CACHE_DIR"):
        print(f"{k:16s} {globals()[k]}")
    print("roster:", find_roster())
