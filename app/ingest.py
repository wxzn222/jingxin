# -*- coding: utf-8 -*-
"""通用入口（第 1 步）：把投料目录里的材料收拢、解包、按企业聚类。

领导怎么用：将材料放入「1 申报材料」，剩下交给程序。支持三种投料方式，可混放：

  1. 多家打包成的大压缩包（里面是 `<企业名>-其他附件.pdf`、`<企业名>-其他附件.zip`，
     或每家企业一个文件夹）——最常见
  2. 散装文件（PDF / Word / 图片，可多份）
  3. 文件夹（文件夹名就是企业名）

产出（都在工作区里，不用人看）：
  work/cache/docs_raw.json    材料台账：每份材料属于哪家企业、在哪、多大

企业聚类的两条路子（对应「有名单 / 没名单」两种模式）：
  有名单：以名单里的企业全名为准，材料按名字往名单上靠
  没名单：先按文件夹名 / 文件名里的企业名归堆，再用「营业执照」做锚点复核（见 verify_clusters.py），
          对不上的一律只提示、不擅自改名（避免把改名企业、关联企业判死）
"""

import hashlib
import json
import re
import shutil
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from precheck import docx_convert, identity, paths, textract

SUPPORTED = {"pdf", "docx", "doc", "jpg", "jpeg", "png", "bmp", "tif", "tiff"}
ARCHIVE = {"zip"}
# 名单表格：单独读，**不算材料**（不能进材料份数）
TABLE_EXTS = {"xls", "xlsx", "csv"}

# 这些文件夹名只是容器，不是企业名
GENERIC_DIRS = {
    "data", "材料", "申报材料", "申报", "附件", "其他附件", "扫描件", "文档",
    "pdf", "doc", "word", "图片", "新建文件夹", "汇总", "全部材料",
}
# 归档后缀：文件名末尾挂的这些都是系统加的，不是企业名的一部分
TAIL_SUFFIX = (
    "-其他附件", "—其他附件", "_其他附件", "（其他附件）", "(其他附件)",
    "-附件", "_附件", "（附件）", "(附件)",
    "-申报材料", "_申报材料", "-材料", "（申报材料）", "(申报材料)",
    "-申报书", "_申报书",
)
# 只有这些结尾才能当企业名。注意不能收“企业”——
# 真实投料里大量出现文件夹叫“创新型中小企业”“创新新中小企业”（申报项目名），
# 收了就会把材料归到一个根本不存在的“企业”下面。
NAME_TAIL_WEAK = ("中心", "研究院", "研究所", "设计院", "学院", "医院", "学校",
                  "集团", "厂", "合作社", "事务所", "工作室", "协会", "商会")
# 名字里含这些词的，不是企业名（是项目名/表名/材料名）
GENERIC_NAME_WORDS = ("创新", "中小企业", "科技型", "专精特新", "申报", "附件",
                      "材料", "资料", "名单", "汇总", "表格", "说明", "认定", "培育", "示范")
# 名字前面不许出现这些字：出现了说明抽到的是半截标题，不是企业名
BAD_NAME_HEAD = re.compile(r"^(?:[^\u4e00-\u9fa5A-Za-z（(]|专利权人|权利人|申请人|发明人|法定代表人|股东|所有权人|证书号|地址|住所)")
BOX_JUNK = re.compile(r"[()（）\[\]【】<>《》]")


# ---------------------------------------------------------------- 文件名处理
def safe_component(name: str) -> str:
    out = "".join(("_" if c in '<>:"/\\|?*' else c) for c in str(name))
    out = out.replace("\x00", "_").strip(" .")
    return out or "_"


def is_junk(parts) -> bool:
    return any(p.startswith(("__MACOSX", "._", "~$")) or p == ".DS_Store" for p in parts)


def decode_zip_name(info) -> str:
    """还原压缩包内的文件名。

    有的包没打 UTF-8 标记位，Python 会按 cp437 解成乱码。
    真正名字可能是 GBK（老国产压缩软件）也可能是 UTF-8（某些新工具），
    所以拿回原始字节后先试 UTF-8、失败再按 GBK。
    """
    raw = info.filename
    if info.flag_bits & 0x800:
        return raw
    try:
        b = raw.encode("cp437")
    except UnicodeEncodeError:
        return raw
    for enc in ("utf-8", "gbk", "big5"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw


def clean_company(name: str) -> str:
    """把 `湖北某某科技有限公司-其他附件` 洗成 `湖北某某科技有限公司`。"""
    n = (name or "").strip()
    n = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", n)
    for suf in sorted(TAIL_SUFFIX, key=len, reverse=True):
        while n.endswith(suf):
            n = n[: -len(suf)].strip()
    n = re.sub(r"^[\s\d_\-—.、]+", "", n)
    n = re.sub(r"[\s_\-—.]+$", "", n)
    return n.strip() or (name or "").strip()


def looks_like_company(name: str) -> bool:
    """这个名字像不像一家企业？

    宁可严一点：认错会把材料归到错的企业下，
    而认不出来只是多一条待人工确认。
    """
    if not name or len(name) < 4:
        return False
    if BAD_NAME_HEAD.match(name):
        return False
    if name.endswith("公司"):                      # 有限公司 / 股份有限公司 / 有限责任公司
        return True
    if name.endswith(NAME_TAIL_WEAK):
        return not any(w in name for w in GENERIC_NAME_WORDS)
    return False


# ---------------------------------------------------------------- 解包
def extract_zip(src: Path, dest: Path, log: list, depth: int = 0, errors=None) -> int:
    """把 zip 解到 dest，返回解出的文件数。内层 zip 顺手一起解。"""
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(src) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            parts = [p for p in decode_zip_name(info).replace("\\", "/").split("/") if p and p != ".."]
            if not parts or is_junk(parts):
                continue
            tgt = dest
            for part in parts:
                tgt = tgt / safe_component(part)
            tgt.parent.mkdir(parents=True, exist_ok=True)
            try:
                with z.open(info) as a, open(tgt, "wb") as b:
                    shutil.copyfileobj(a, b)
                n += 1
            except Exception as exc:                       # 单个坏条目不该拖垮整批
                log.append(f"跳过损坏条目 {parts[-1]}：{type(exc).__name__}")
                if errors is not None:
                    errors.append({'path': str(tgt), 'error': '压缩条目无法读取（可能加密或损坏）'})
    if depth >= 3:
        return n
    for inner in sorted(dest.rglob("*.zip")):
        sub = inner.parent / (inner.stem + "_解包")
        try:
            n += extract_zip(inner, sub, log, depth + 1, errors)
            inner.unlink()
        except Exception as exc:
            log.append(f"内层压缩包解不开 {inner.name}：{type(exc).__name__}（可手工解压后重跑）")
            if errors is not None:
                errors.append({'path': str(inner), 'error': '内层压缩包无法读取（可能加密或损坏）'})
    return n


def iter_files(root: Path):
    for p in sorted(root.rglob("*")):
        if p.is_file() and not is_junk(p.relative_to(root).parts) and p.suffix.lower().lstrip(".") in SUPPORTED:
            yield p


def iter_archives(root: Path):
    """翻出文件夹里藏着的压缩包（<企业名>-其他附件.zip 那种，一家一个包）。

    以前文件夹这条分支只收散装 pdf/word/图片，压缩包会被无声丢掉 —— 真实那批投 61 家
    （34 个 PDF + 27 个 ZIP），只有 34 家进了台账，另外 27 家没审也不报错。
    """
    for p in sorted(root.rglob("*")):
        if p.is_file() and not is_junk(p.relative_to(root).parts) and p.suffix.lower().lstrip(".") in ARCHIVE:
            yield p


# ---------------------------------------------------------------- 归类
# 文件名开头常挂的材料名。带着它的整串不是企业名：
# 「6、信用报告-湖北高邦建设工程有限公司」曾经被整串当成企业名，凭空多出一家假公司。
MATERIAL_HEAD_WORDS = (
    "信用报告", "信用中国", "营业执照", "社保", "社会保险", "审计", "财务报表",
    "纳税", "专利", "知识产权", "软著", "自评表", "主导产品", "产品说明",
    "公司简介", "高新技术企业", "科技奖励", "研发机构", "股权融资", "验资",
    "章程", "股东", "身份证", "承诺书", "明细", "证书", "证明材料", "附件", "材料",
)
# 正文里捞企业全名（用于「湖北某某有限公司专利登记副本」这类结尾带材料名的文件名）
NAME_IN_TEXT = re.compile(r"[\u4e00-\u9fa5（）()]{2,40}(?:有限责任公司|股份有限公司|有限公司)")


def _is_material_head(name: str) -> bool:
    return any(name.startswith(w) for w in MATERIAL_HEAD_WORDS)


def company_from_filename(stem: str) -> str | None:
    cleaned = clean_company(stem)
    cands = [cleaned]
    cands += [clean_company(x) for x in re.split(r"[-— _\s、，,]+", cleaned) if x.strip()]
    for c in cands:
        if looks_like_company(c) and not _is_material_head(c):
            return c
    m = NAME_IN_TEXT.search(cleaned)
    if m and looks_like_company(m.group(0)):
        return m.group(0)
    return None


def company_from_relpath(f: Path, root: Path, fallback: str) -> str:
    """从文件位置推断企业名。

    规则（从最里层文件夹往外找，再退到文件名）：
      1. 路径上任何一层文件夹名像企业名 → 用它（压缩包里按企业建文件夹的常见）
      2. 都不像 → 从文件名里找企业名（`东风模具冲压技术有限公司-其他附件.pdf`）
      3. 还不行 → 用投料包的名字兜底（后面会被标成待人工确认）
    """
    try:
        rel = f.relative_to(root)
    except ValueError:
        rel = Path(f.name)
    folders = []
    for part in rel.parts[:-1]:
        c = clean_company(part[:-3] if part.endswith("_解包") else part)
        folders.append(c)
    for c in reversed(folders):
        if looks_like_company(c) and c not in GENERIC_DIRS:
            return c
    by_name = company_from_filename(Path(rel.name).stem)
    if by_name:
        return by_name
    # 投料包的名字就是企业名的情况很常见（如「长江云通有限公司-其他附件.zip」），
    # 比里面一个不知道是什么的文件夹名更可信。
    if looks_like_company(fallback):
        return fallback
    for c in reversed(folders):
        if c and c not in GENERIC_DIRS:
            return c
    return fallback


def norm_key(s: str) -> str:
    return identity.normalize_name(s)


def match_roster(cand: str, roster_names: list) -> str | None:
    """把候选名往名单上靠：先全等，再唯一包含，最后模糊。"""
    if not cand or not roster_names:
        return None
    key = norm_key(cand)
    for r in roster_names:
        if norm_key(r) == key:
            return r
    hits = [r for r in roster_names if key and (norm_key(r) in key or key in norm_key(r))]
    if len(hits) == 1:
        return hits[0]
    best, score = "", 0.0
    for r in roster_names:
        s = _ratio(key, norm_key(r))
        if s > score:
            best, score = r, s
    return best if score >= 0.86 else None


def _ratio(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio()


# ---------------------------------------------------------------- 主流程
def load_roster_names() -> list:
    p = paths.find_roster()
    if not p:
        return []
    try:
        from roster import read_roster
        return list(read_roster(p)["companies"].keys())
    except Exception as exc:
        print(f"[提醒] 名单读不出来（{type(exc).__name__}），本次按「无名单」处理")
        return []


MANIFEST_PATH = None          # 运行时指向工作区/cache/ingest_manifest.json


def _load_manifest() -> dict:
    try:
        with open(MANIFEST_PATH, encoding="utf-8") as stream:
            return json.load(stream)
    except Exception:
        return {}


def _save_manifest(m: dict):
    try:
        with open(MANIFEST_PATH, "w", encoding="utf-8") as stream:
            json.dump(m, stream, ensure_ascii=False, indent=1)
    except Exception:
        pass


def _sig(p: Path) -> str:
    digest = hashlib.sha256()
    with p.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def collect(roster_names=None, log=None, *, entries=None, archive_companies=None) -> list:
    global MANIFEST_PATH
    log = log if log is not None else []
    roster_names = roster_names or []
    if entries is None:
        paths.ensure_dirs()
    else:
        paths.UNPACKED_DIR.mkdir(parents=True, exist_ok=True)
        paths.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH = paths.CACHE_DIR / "ingest_manifest.json"
    docs = []
    if entries is None:
        if not paths.INBOX_DIR.exists():
            return docs
        entries = [e for e in sorted(paths.INBOX_DIR.iterdir())
                   if not e.name.startswith("~$") and not e.name.startswith(".")]
    else:
        entries = sorted((Path(e).resolve() for e in entries), key=lambda p: p.name)
    if not entries:
        return docs

    # 不再一开始就清空：压缩包没变就沿用上次解包的结果，
    # 这样重跑时认字缓存（按文件路径+大小+修改时间算）还能命中。
    manifest = _load_manifest()
    paths.UNPACKED_DIR.mkdir(parents=True, exist_ok=True)

    def expand_archive(entry: Path, source: str, key_name: str = None, force_company: str = None):
        """把一个压缩包解出来，并把里面的文件登记进 docs。

        key_name：台账里认「同一个压缩包」用的名字。顶层投料包用文件名；
        文件夹里翻出来的内层压缩包用「相对投料的路径」，免得两家公司各有一个
        同名 zip 时串号。force_company：外面那层文件夹已经是企业名时，包里
        所有材料都算这家的（别再让包里的小文件夹名把企业带偏）。
        """
        sig = _sig(entry)
        base = safe_component(clean_company(entry.stem))
        tag = hashlib.md5(sig.encode("utf-8")).hexdigest()[:6]
        key = f"{key_name or entry.name}#{sig}"
        rec = manifest.get(key)
        if rec is None:                    # 兼容老台账（只按文件名记的那种）
            old = manifest.get(entry.name) or {}
            rec = old if old.get("sig") == sig else None
        name = str((rec or {}).get("dest") or "")
        dest = paths.UNPACKED_DIR / name if name and Path(name).name == name else None
        errors = list((rec or {}).get('errors') or [])
        if dest is not None and dest.exists() and any(dest.rglob("*")) and (rec or {}).get('version') == 2:
            log.append(f"压缩包没变，沿用上次解包结果：{entry.name}")
        else:
            # 解好的文件夹要留着，别删：看板 / 证据页里的「看原件」直接指着它。
            # 干净名字没被占就用它；被别的批次占着就另起一个带指纹的名字，绝不覆盖。
            clean_dest = paths.UNPACKED_DIR / base
            dest = (paths.UNPACKED_DIR / f"{base}-{tag}"
                    if clean_dest.exists() and any(clean_dest.rglob("*"))
                    else clean_dest)
            try:
                errors = []
                extract_zip(entry, dest, log, errors=errors)
            except Exception as exc:
                log.append(f"压缩包打不开 {entry.name}：{type(exc).__name__}（可能是加密或损坏）")
                company = force_company or clean_company(entry.stem)
                docs.append(dict(_mk(entry, company, '.', source),
                                 source_archive_path=str(entry.resolve()),
                                 source_archive_company=force_company, source_company=company,
                                 ingest_error='原始压缩包无法读取（可能加密或损坏）'))
                return
        manifest[key] = {"sig": sig, "dest": dest.name, 'version': 2, 'errors': errors}
        fallback = clean_company(entry.stem)
        # 压缩包名本身就是企业名时（`<企业名>-其他附件.zip`），里面所有材料都算这家的：
        # 包里几份材料常叫「6.信用中国报告-<企业名>.pdf」这类名字，直接按文件名认
        # 会把材料名当成企业名、凭空多出一家假公司。
        if force_company is None and looks_like_company(fallback) and fallback not in GENERIC_DIRS:
            force_company = fallback
        count_before = len(docs)
        for f in iter_files(dest):
            company = force_company or company_from_relpath(f, dest, fallback)
            rel = f.relative_to(dest)
            group = str(rel.parent).replace("\\", "/") if len(rel.parts) > 1 else "."
            docs.append(dict(_mk(f, company, group, source),
                             source_archive_path=str(entry.resolve()),
                             source_archive_company=force_company, source_company=company))
        for error in errors:
            broken = Path(error['path'])
            company = force_company or company_from_relpath(broken, dest, fallback)
            docs.append(dict(_mk(entry, company, str(broken.parent.relative_to(dest)), source),
                             source_archive_path=str(entry.resolve()),
                             source_archive_company=force_company, source_company=company,
                             name=broken.name, ingest_error=error['error']))
        if len(docs) == count_before:
            company = force_company or fallback
            docs.append(dict(_mk(entry, company, '.', source),
                             source_archive_path=str(entry.resolve()),
                             source_archive_company=force_company, source_company=company,
                             ingest_error='压缩包中未找到可读取的 PDF、Word 或图片材料'))

    for entry in entries:
        ext = entry.suffix.lower().lstrip(".")

        if entry.is_dir():
            # 文件夹名 → 文件名 → 最后才兜底整包算一家（和压缩包那条路一致）。
            # 以前这里只看文件夹名：投料包叫 data、里面平铺着「企业名-其他附件.pdf」时，
            # 几十家企业会被并成一家叫 data 的“企业”，结论直接错。
            fallback = clean_company(entry.name)
            top = fallback if (looks_like_company(fallback)
                               and fallback not in GENERIC_DIRS) else None
            for f in iter_files(entry):
                rel = f.relative_to(entry)
                if top:
                    company = top
                else:
                    inner = [clean_company(p) for p in rel.parts[:-1]]
                    company = next((c for c in reversed(inner)
                                    if looks_like_company(c) and c not in GENERIC_DIRS), None)
                    if not company:
                        company = company_from_filename(Path(rel.name).stem) or fallback
                group = str(rel.parent).replace("\\", "/") if len(rel.parts) > 1 else "."
                docs.append(_mk(f, company, group, entry.name))
            # 文件夹里还可能有「一家一个压缩包」的（<企业名>-其他附件.zip）：
            # 一并解出来，别让它们悄悄漏掉。
            for z in iter_archives(entry):
                expand_archive(z, entry.name,
                               key_name=str(z.relative_to(entry.parent)),
                               force_company=top)

        elif ext in ARCHIVE:
            expand_archive(entry, entry.name,
                           force_company=(archive_companies or {}).get(str(entry.resolve())))

        elif ext in SUPPORTED:
            company = company_from_filename(entry.stem) or clean_company(paths.INBOX_DIR.name)
            dest_dir = paths.UNPACKED_DIR / safe_component(company)
            dest_dir.mkdir(parents=True, exist_ok=True)
            tgt = dest_dir / safe_component(entry.name)
            same = (tgt.exists()
                    and tgt.stat().st_size == entry.stat().st_size
                    and abs(tgt.stat().st_mtime - entry.stat().st_mtime) < 2)
            if not same:
                shutil.copy2(entry, tgt)
            docs.append(_mk(tgt, company, ".", entry.name))

        elif ext in TABLE_EXTS:
            # 名单表由 paths.find_roster() 单独读，不进材料台账、不计入材料份数
            log.append(f"名单表已单独读取，不计入材料份数：{entry.name}")
        else:
            log.append(f"不认识的文件，已忽略：{entry.name}（支持 pdf/word/图片/zip）")

    # 这里原来会「清掉已经不在投料目录里的旧解包文件夹」——去掉了。
    # 那些文件夹是看板 / 证据页「看原件」的落点，删掉旧报告就是一堆死链。
    # 拿磁盘换可追溯，划算；真要清，人工去 工作区\unpacked 里挑着删。
    _save_manifest(manifest)

    if roster_names:
        for d in docs:
            d["company"] = match_roster(d["company"], roster_names) or d["company"]

    return docs


def _mk(f: Path, company: str, group: str, source: str) -> dict:
    return {
        "company": company,
        "group": group,
        "name": f.name,
        "path": str(f),
        "ext": f.suffix.lower().lstrip("."),
        "bytes": f.stat().st_size,
        "source_archive": source,
    }


def prepare_review_doc(doc: dict, cache_dir: Path) -> dict:
    if doc.get('ext') != 'docx':
        return doc
    source = Path(doc['path'])
    try:
        if not docx_convert.needs_conversion(source):
            return doc
        converted = docx_convert.convert(source, Path(cache_dir) / 'converted')
        return dict(doc, path=converted['path'], ext='pdf',
                    original_path=converted['original_path'],
                    conversion_status=converted['status'],
                    conversion_engine=converted.get('engine', 'extraction'),
                    conversion_warnings=converted.get('warnings', []))
    except Exception as exc:
        return dict(doc, original_path=str(source), conversion_status='failed',
                    conversion_error=type(exc).__name__)


def run(force: bool = False) -> dict:
    """跑一次投料：有材料就重建台账；没材料就沿用上次结果（不清空）。"""
    paths.ensure_dirs()
    roster_names = load_roster_names()
    cache = paths.CACHE_DIR
    out = cache / "docs_raw.json"
    log = []

    docs = collect(roster_names, log)
    if not docs:
        if out.exists() and not force:
            print("投料目录是空的，沿用上一次的材料台账（不清空、不重跑）")
            return {"docs": json.load(open(out, encoding="utf-8")), "log": log, "reused": True}
        print("投料目录是空的，也没有历史台账。请将企业材料放入「1 申报材料」后重新执行。")
        return {"docs": [], "log": log, "reused": False}

    # 不做自动合并：真实样本里“2024年审计报告”和“2025年审计报告”只差年份，
    # 合并会把两份不同年份的报告拼成一份，反而导致识别出错。
    docs = [prepare_review_doc(d, paths.WORK_DIR) for d in docs]
    docs.sort(key=lambda d: (d["company"], d["group"], d["name"]))
    json.dump(docs, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    companies = sorted({d["company"] for d in docs})
    summary = {
        "companies": companies,
        "files": len(docs),
        "by_company": dict(sorted(Counter(d["company"] for d in docs).items(), key=lambda kv: -kv[1])),
    }
    json.dump(summary, open(cache / "clusters.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    print(f"收到材料 {len(docs)} 份，归到 {len(companies)} 家企业")
    for line in log:
        print("  ·", line)
    if len(companies) <= 15:
        print("  企业清单：")
        for c in companies:
            print(f"    {c}（{len([d for d in docs if d['company'] == c])} 份）")
    return {"docs": docs, "log": log, "reused": False, "summary": summary}


if __name__ == "__main__":
    paths.ensure_dirs()
    run(force="--force" in sys.argv)
