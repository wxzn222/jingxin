# -*- coding: utf-8 -*-
"""诊断：所有被判定缺失的必备材料，列出候选段落（按该类型关键词命中排序）。"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from precheck import paths, rules, segment, textract, review

CACHE = paths.CACHE_DIR


def brief(t, n=70):
    t = " ".join(x.strip() for x in (t or "").splitlines() if x.strip())
    return t[:n]


def main():
    docs = json.load(open(CACHE / "docs_raw.json", encoding="utf-8"))
    decl = json.load(open(CACHE / "direct_declared.json", encoding="utf-8"))
    companies = list(dict.fromkeys(d["company"] for d in docs))
    out = []
    for co in companies:
        mine = [d for d in docs if d["company"] == co]
        h, c = review.review_company(co, mine, decl.get(co, []), "unknown")
        if h["review_result"] == "PASS_FORMAL":
            continue
        out.append(f"### {co}  缺: {'；'.join(c['missing'])}")
        # 收集所有段落
        segs = []
        for d in mine:
            pages = textract.get_pages(d["path"])
            info = segment.analyze_file(d["path"], d["name"], pages)
            for s in info["sections"]:
                txt = "\n".join(p.get("text") or "" for p in pages[s["start"] - 1:s["end"]])
                segs.append((d["name"], s, txt))
        # 对每个缺失的必备项找候选
        miss_types = [mid for mid, lab in rules.BASE_REQUIRED if lab in c["missing"]]
        for mid in miss_types:
            spec = rules.MATERIALS[mid]
            scored = []
            for name, s, txt in segs:
                n = textract.normalize(txt)
                sc = sum(w for kw, w in spec["keywords"] if textract.normalize(kw) in n)
                fn = sum(w for kw, w in spec["filename"] if textract.normalize(kw) in textract.normalize(name))
                if sc + fn > 0:
                    scored.append((sc + fn, name, s, txt))
            scored.sort(reverse=True, key=lambda x: x[0])
            out.append(f"  [{mid}] 候选:")
            for sc, name, s, txt in scored[:4]:
                out.append(f"     {sc:5.1f} {name} p{s['start']}-{s['end']} 判为[{s['material']}] | {brief(txt)}")
            if not scored:
                out.append("     （无任何关键词命中）")
        out.append("")
    paths.OUTPUT_DIR / "_diag_missing.txt".write_text("\n".join(out), encoding="utf-8")
    print("done", len(out))


if __name__ == "__main__":
    main()