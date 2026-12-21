# -*- coding: utf-8 -*-
"""诊断：某企业每份材料的识别与归属，逐段列出。用法 python src/diag_company.py "企业名" """
import json, sys, textwrap
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from precheck import identity, paths, rules, segment, textract

CACHE = paths.CACHE_DIR


def brief(t, n=90):
    t = " ".join(x.strip() for x in (t or "").splitlines() if x.strip())
    return textwrap.shorten(t, width=n, placeholder="…") if t else "(空)"


def run(co):
    docs = json.load(open(CACHE / "docs_raw.json", encoding="utf-8"))
    mine = [d for d in docs if d["company"] == co]
    print("企业:", co, " 文件数:", len(mine))
    texts = []
    for d in mine:
        pages = textract.get_pages(d["path"])
        info = segment.analyze_file(d["path"], d["name"], pages)
        texts.append("\n".join(p.get("text") or "" for p in pages))
        print("=" * 74)
        print("文件:", d["name"])
        print("  整份判定:", info["doc_type"], info["doc_type_label"], "分", info["doc_score"], "| rank", info["doc_rank"][:3])
        if info["naming_conflict"]:
            print("  ⚠ ", info["naming_conflict"]["message"])
        for s in info["sections"]:
            txt = "\n".join(p.get("text") or "" for p in pages[s["start"] - 1:s["end"]])
            print(f"   p{s['start']}-{s['end']} [{s['material']}/{s['label']}] 分{s['score']} 依据={s['evidence']}  {brief(txt)}")
    anchor = identity.build_anchor(texts, co)
    print("=" * 74)
    print("锚点:", anchor["name"], "| USCC:", anchor["uscc"], "| 候选:", list(anchor["candidates"].items())[:5])


if __name__ == "__main__":
    run(sys.argv[1])