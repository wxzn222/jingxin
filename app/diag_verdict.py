# -*- coding: utf-8 -*-
"""带归属判定的诊断：python src/diag_verdict.py "企业名" """
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from precheck import identity, paths, rules, segment, textract

CACHE = paths.CACHE_DIR


def brief(t, n=80):
    t = " ".join(x.strip() for x in (t or "").splitlines() if x.strip())
    return t[:n]


def main():
    co = sys.argv[1]
    docs = json.load(open(CACHE / "docs_raw.json", encoding="utf-8"))
    mine = [d for d in docs if d["company"] == co]
    analysed = []
    for d in mine:
        pages = textract.get_pages(d["path"])
        info = segment.analyze_file(d["path"], d["name"], pages)
        analysed.append((d, pages, info))
    texts = ["\n".join(p.get("text") or "" for p in pg) for _d, pg, _i in analysed]
    pkg_t = any(identity.has_transfer_hint(t) for t in texts)
    pkg_a = any(identity.has_alias_hint(t) for t in texts)
    anchor = identity.build_anchor(texts, co)
    print("企业:", co)
    print("锚点:", anchor["name"], "| USCC:", anchor["uscc"], "| brand:", anchor["brand"])
    print("包内转让迹象:", pkg_t, "| 包内更名迹象:", pkg_a)
    for d, pages, info in analysed:
        for s in info["sections"]:
            txt = "\n".join(p.get("text") or "" for p in pages[s["start"] - 1:s["end"]])
            st, conf, why = identity.judge(anchor, txt, kind=s["material"] or "",
                                           package_has_transfer=pkg_t, package_has_alias=pkg_a)
            mark = "OK " if st in identity.COUNTABLE else ("INH" if conf <= 0 else "!! ")
            print(f"  {mark} p{s['start']}-{s['end']} [{s['material']}] {st} {conf:.2f} | {why[:70]}")
            if mark == "!! ":
                print(f"       文本: {brief(txt)}")


if __name__ == "__main__":
    main()