# -*- coding: utf-8 -*-
"""聚类复核（第 3.5 步）：用「营业执照」当锚点，检查材料到底是不是这家企业的。

为什么单独一步：认字（run_prebuild）之前读执照要现场 OCR，很慢；
等认字缓存建好再复核，读哪一页都是瞬间的事。

复核结果只做两件事：
  · 执照名能在名单里对上 → 按名单上的全名把这家企业改过来（这是明确的更正）
  · 对不上                        → 只写一条提示，绝不擅自改名（可能是更名、曾用名、
                                     关联企业或材料混装，都要人来判断）

提示会出现在看板的「聚类提示」栏目里，不会影响放行/退回结论。
"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from precheck import identity, paths, textract
from ingest import clean_company, looks_like_company, match_roster, norm_key

LICENSE_HINT = ("营业执照",)
# 2026-11-01 定：营业执照只按「执照标题 + 企业名称」认页，代码不再参与判定。
# 下面这些字段只用来确认「这页确实是执照版式」，不拿来核内容。
LICENSE_FIELDS = ("统一社会信用代码", "法定代表人", "注册资本", "登记机关", "经营范围", "成立日期", "住所")
LICENSE_LAYOUT_FIELDS = tuple(f for f in LICENSE_FIELDS if f != "统一社会信用代码")
JUNK_IN_NAME = ("专利权人", "权利人", "申请人", "发明人", "法定代表人", "所有权人")


def _page_name(text: str) -> str | None:
    """从一页文字里抽企业名。抽不干净就放弃——宁可不判，也不乱判。"""
    if not text or not any(h in text for h in LICENSE_HINT):
        return None
    name = identity.clean_name(identity.build_anchor([text]).get("name") or "")
    if not looks_like_company(name):
        return None
    head = name[:8]
    if any(j in head for j in JUNK_IN_NAME):
        return None
    if re.search(r"[^\u4e00-\u9fa5A-Za-z（(]", name[:1]):
        return None
    core = re.sub(r"(?:有限责任公司|股份有限公司|有限公司)$", "", name)
    if len(core) < 4:                 # “设尔程有限公司”这种碎片，宁可不报
        return None
    return name


def anchor_name_of(doc: dict, max_pages: int = 6) -> str | None:
    """只认“真正像营业执照”的那一页。

    判据：页面同时出现「营业执照」和至少两个登记字段（统一社会信用代码 / 法定代表人 / 注册资本 / 登记机关 / 经营范围）。
    这样能避开“信用报告里提了一句营业执照”、“合同里提到对方营业执照”这种误抳。
    """
    try:
        pages = textract.get_pages(doc["path"])
    except Exception:
        return None
    strong = []
    for i, pg in enumerate(pages):
        txt = pg.get("text") or ""
        if "营业执照" not in txt or "统一社会信用代码" not in txt:
            continue                      # 真正的执照页一定同时有这两个字样
        score = sum(1 for f in LICENSE_FIELDS if f in txt)
        if score >= 2:
            strong.append((score, i, txt))
    strong.sort(key=lambda x: -x[0])
    for _score, _idx, txt in strong[:max_pages]:
        name = _page_name(txt)
        if name:
            return name
    # 代码读不出来的执照页也要能认：只要「营业执照」+ 两个版式字段 + 一个企业名
    for i, pg in enumerate(pages[:max_pages]):
        txt = pg.get("text") or ""
        if "营业执照" not in txt:
            continue
        if sum(1 for f in LICENSE_LAYOUT_FIELDS if f in txt) < 2:
            continue
        name = _page_name(txt)
        if name:
            return name
    return None


def verify(docs: list, roster_names=None) -> list:
    roster_names = roster_names or []
    buckets = defaultdict(list)
    for d in docs:
        buckets[d["company"]].append(d)

    notes = []
    for company, items in buckets.items():
        cands = [d for d in items if "执照" in d["name"]] or sorted(items, key=lambda d: -d["bytes"])[:3]
        anchor = None
        for d in cands[:4]:
            anchor = anchor_name_of(d)
            if anchor:
                break
        if not anchor:
            continue
        if norm_key(anchor) == norm_key(company):
            continue
        # 2026-11-01：文件夹名不是企业名（测试2 / data / 材料）时，营业执照是
        # 唯一可信来源 —— 直接按执照名更正，不再只写一条提示。
        if not identity.looks_like_company_name(company):
            target = (match_roster(anchor, roster_names) if roster_names else None) or anchor
            for d in items:
                d["company"] = target
            notes.append({"type": "RENAMED_FROM_LICENSE", "from": company, "to": target,
                          "license_name": anchor,
                          "why": f"文件夹名「{company}」不像企业名，已按营业执照更正为「{target}」"
                                 f"（共 {len(items)} 份材料）"})
            print(f"  聚类更正：{company} → {target}（文件夹名不像企业名，依营业执照）")
            continue
        # 同一家的几种写法，不报提示：
        #   · OCR 变体（“模具冲压”被认成“职具冷压”）
        #   · 简称与全称（“湖北地信科技集团” vs “…股份有限公司”）
        if identity.name_similarity(anchor, company) >= 0.80:
            continue
        na, nb = norm_key(anchor), norm_key(company)
        short, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
        if len(short) >= 6 and longer.startswith(short):
            continue

        hit = match_roster(anchor, roster_names) if roster_names else None
        if hit and norm_key(hit) != norm_key(company):
            for d in items:
                d["company"] = hit
            notes.append({"type": "RENAMED", "from": company, "to": hit, "license_name": anchor,
                          "why": f"营业执照上的企业名是「{anchor}」，按名单归到「{hit}」（共 {len(items)} 份材料）"})
            print(f"  聚类更正：{company} → {hit}（依营业执照）")
        else:
            notes.append({"type": "NAME_MISMATCH", "cluster": company, "license_name": anchor,
                          "why": f"文件夹/文件名写的是「{clean_company(company)}」，"
                                 f"营业执照上是「{anchor}」——可能是更名、曾用名或材料混装，"
                                 f"已标为待人工确认，未擅自合并"})
    return notes


def main():
    paths.ensure_dirs()
    doc_path = paths.CACHE_DIR / "docs_raw.json"
    if not doc_path.exists():
        print("还没有材料台账，先跑 ingest.py。")
        return
    docs = json.load(open(doc_path, encoding="utf-8"))

    names = []
    p = paths.find_roster()
    if p:
        try:
            from roster import read_roster
            names = list(read_roster(p)["companies"].keys())
        except Exception:
            pass

    print(f"用营业执照复核 {len({d['company'] for d in docs})} 家企业的材料归属…")
    failure_file = paths.CACHE_DIR / 'prebuild_failures.json'
    failures = json.loads(failure_file.read_text(encoding='utf-8')) if failure_file.exists() else []
    failed_names = {f['company'] for f in failures}
    notes = verify([d for d in docs if d['company'] not in failed_names], names)
    json.dump(notes, open(paths.CACHE_DIR / "cluster_notes.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    if notes:
        json.dump(docs, open(doc_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        renamed = [n for n in notes if n["type"] in ("RENAMED", "RENAMED_FROM_LICENSE")]
        mismatch = [n for n in notes if n["type"] == "NAME_MISMATCH"]
        print(f"复核完成：按名单更正 {len(renamed)} 家，提示待人工确认 {len(mismatch)} 条")
        for n in mismatch[:10]:
            print("  ·", n["why"])
    else:
        print("复核完成：材料归属与营业执照一致，没有要提示的。")


if __name__ == "__main__":
    main()
