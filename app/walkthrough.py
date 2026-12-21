# -*- coding: utf-8 -*-
"""走查脚本：拿一家企业，把每一步的中间结果打印出来，便于人工核对。

用法: python src/walkthrough.py "企业名称"
"""
import json
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from precheck import identity, paths, rules, segment, textract

CACHE = paths.CACHE_DIR
OUT = paths.OUTPUT_DIR

BAR = "=" * 78


def brief(text, n=160):
    t = " / ".join(x.strip() for x in (text or "").splitlines() if x.strip())
    return textwrap.shorten(t, width=n, placeholder=" …") if t else "（无文字）"


def run(company: str):
    docs = json.load(open(CACHE / "docs_raw.json", encoding="utf-8"))
    mine = [d for d in docs if d["company"] == company]
    if not mine:
        print(f"找不到企业：{company}")
        return
    lines = []
    def emit(s=""):
        lines.append(s)
        print(s)

    emit(BAR); emit(f"走查：{company}"); emit(BAR)

    # ---------------- 第 1 步：拆包 ----------------
    emit(); emit("【第 1 步】拆包 —— 企业交来的文件")
    total = 0
    for i, d in enumerate(mine, 1):
        kb = round(d["bytes"] / 1024, 1)
        emit(f"  {i}. {d['name']}   （{kb} KB，{d['ext'].upper()}）")
        total += 1
    emit(f"  共 {total} 个文件")

    # ---------------- 第 2 步：认字 + 第 3 步：认材料 ----------------
    emit(); emit("【第 2、3 步】认字 → 认材料")
    analysis = []
    for d in mine:
        pages = textract.get_pages(d["path"])
        n_src = {}
        for p in pages:
            n_src[p["src"]] = n_src.get(p["src"], 0) + 1
        full = textract.build_document_text(pages)
        info = segment.analyze_file(d["path"], d["name"], pages)
        analysis.append((d, pages, full, info))

        emit()
        emit(f"  ▸ 文件：{d['name']}")
        emit(f"    认字：{len(pages)} 页（{n_src}），共 {len(full)} 字")
        emit(f"    文字稿开头：{brief(full)}")
        emit(f"    认材料 → 【{info['doc_type_label']}】  对外类型 {rules.contract_type(info['doc_type'])}  得分 {info['doc_score']}")
        emit(f"      打分前几名：{info['doc_rank'][:3]}")
        if len(info["sections"]) > 1:
            emit(f"      这份文件里切出 {len(info['sections'])} 段材料：")
            for s in info["sections"]:
                emit(f"        第 {s['start']}-{s['end']} 页 → {s['label']}（依据：{s['evidence']}）")
        if info["naming_conflict"]:
            emit(f"      ⚠ 命名与内容不符：{info['naming_conflict']['message']}")

    # ---------------- 第 4 步：认企业 ----------------
    emit(); emit("【第 4 步】认企业 —— 这些材料是不是同一家的")
    license_info = next((x for x in analysis if x[3]["doc_type"] == "business_license"), None)
    fallback = company
    if license_info:
        anchor = identity.build_anchor(license_info[2], fallback)
        emit(f"  锚点取自营业执照：{license_info[0]['name']}")
    else:
        anchor = identity.build_anchor("", fallback)
        emit("  未找到营业执照，锚点退化为名单里的企业名")
    emit(f"    企业全名：{anchor['name']}")
    emit(f"    统一社会信用代码：{anchor['uscc'] or '（未读到）'}")
    emit(f"    辅助字段：{anchor['aux'] or '（无）'}")
    emit()
    pkg_transfer = any(identity.has_transfer_hint(f) for _d, _p, f, _i in analysis)
    pkg_alias = any(identity.has_alias_hint(f) for _d, _p, f, _i in analysis)
    for d, pages, full, info in analysis:
        for s in info["sections"]:
            txt = "\n".join(p.get("text") or "" for p in pages[s["start"] - 1:s["end"]])
            verdict, conf, why = identity.judge(anchor, txt, kind=s.get("material") or "",
                                                package_has_transfer=pkg_transfer,
                                                package_has_alias=pkg_alias)
            emit(f"  ▸ {d['name']}  第{s['start']}-{s['end']}页  [{s['label']}]")
            emit(f"      {identity.STATUS_LABEL.get(verdict, verdict)}（{conf:.2f}）—— {why}")

    # ---------------- 汇总 ----------------
    emit(); emit("【小结】")
    emit("  以上为单企业走查。完整结论单见 output/结论单/，交接包见 output/handoff/。")
    OUT.mkdir(exist_ok=True)
    path = OUT / f"走查-{company}.md"
    path.write_text("# 走查记录（中间结果）\n\n```\n" + "\n".join(lines) + "\n```\n", encoding="utf-8")
    print(); print(f"已保存：{path}")


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "标旗（武汉）信息技术有限公司")