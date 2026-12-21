# -*- coding: utf-8 -*-
"""从自评表「六、自评结果」的勾选栏，读出企业申报了哪些直通条件。

**2026-11-01 起：勾选栏判读已停用。**
直通申报只认名单 Excel（申报系统导出表的四类条件列），本文件的
`scan_documents()` 不再被调用，保留仅为兼容旧调用方；
自评表只剩两件事要核：**交了没有**、**有没有盖公章**（`scan_seal()`）。

为什么要单独做这一步
--------------------
《申报审核智能体项目说明》里，企业是用自评表上的勾选栏表态的：
在「直通条件」四行里，符合的画“√”，不符合的画“×”，没画视为不符合。
区里交上来的名单 Excel 只覆盖一部分企业，没有名单时，
“这家到底申没申请直通”就只能从自评表上读。

判定口径（2026-10-10 起）：勾选栏一律由视觉大模型判读
------------------------------------------------------
四个方框是勾、是叉、还是空，**只以视觉模型的判读为准**。
本机不再“数墨”猜（数墨在真实样本上翻过两次车：广联航空四个空框被数成“勾”导致误退，
湖北弗思特打了勾被数成“叉”导致漏申报直通）。

本机只干一件事——**定位**：用认字结果找到那一小条表格的位置
（「六、自评结果」表头到第 4 行底部、条件文字列到勾选栏列），
然后把这一小条截图发给模型。截图里只有标准条款文字和四个方框，
**没有企业名称、没有分数、没有别的材料内容**。

模型只回答“第几个方框是勾 / 叉 / 空”；材料类型、企业主体、缺件判定、
放行结论一律与它无关。

读不出来绝不猜：模型不可用时（没钥匙 / 断网 / 连续失败），
四个格子一律 mark="unknown"、整页 ok=False，由结论单标“待人工确认”
（SELF_DECLARE_UNREADABLE）——**绝不能当成“没申报直通”放行**。

对外只暴露一个函数：
    scan_documents(documents) -> dict
"""

import unicodedata
from pathlib import Path

from . import rules

# ---------------------------------------------------------------- 常量
# 四个直通条件在自评表上的行，顺序就是表格里从上到下的顺序
CONDITION_ROWS = (
    ("tech_award", ("科技奖励",)),
    ("high_tech_enterprise", ("高新技术企业", "商新技术企业", "新技术企业")),
    ("provincial_rd_institution", ("研发机构",)),
    ("equity_financing", ("股权融资", "股权投")),
)

OCR_DPI = 150           # 定位用（和材料认字同一个分辨率；发给模型的截图按这个坐标系换算）

VISION_FAIL_STREAK = 3  # 视觉模型连着失败这么多次 -> 本次运行不再调用
                        # （断网 / 钥匙失效时，不让整批企业一家一家干等超时）

MARK_NONE = "none"
MARK_CHECK = "check"
MARK_CROSS = "cross"
MARK_UNKNOWN = "unknown"

MARK_CN = {
    MARK_NONE: "未标记",
    MARK_CHECK: "勾选（申请）",
    MARK_CROSS: "划叉（不符合）",
    MARK_UNKNOWN: "看不清（待人工确认）",
}


# ---------------------------------------------------------------- 小工具
def _norm(text) -> str:
    return unicodedata.normalize("NFKC", text or "")


def _gray_of(pdf_path, index: int, dpi: int):
    """把 PDF 的某一页渲成灰度图，返回 (灰度数组, 宽, 高)。"""
    import numpy as np
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    with pymupdf.open(pdf_path) as doc:
        pix = doc[index].get_pixmap(dpi=dpi)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n >= 3:
        arr = arr[:, :, :3]
    return np.asarray(arr).astype("float32").mean(axis=2), pix.width, pix.height


def _ocr_engine():
    from . import textract
    return textract._ocr_engine()


def _ocr_lines(gray):
    """对灰度图认字，返回带坐标的文字行。"""
    import numpy as np

    res, _ = _ocr_engine()(np.stack([gray] * 3, axis=2).astype("uint8"))
    out = []
    for box, text, score in (res or []):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        out.append({
            "x0": float(min(xs)), "x1": float(max(xs)),
            "y0": float(min(ys)), "y1": float(max(ys)),
            "text": _norm(text),
        })
    return out


def _find_result_page(pages):
    """在材料里找出「六、自评结果」那张表所在的页；返回页码（0 起）或 None。

    两个坑（都有真实样本）：
      1. 标题印在某页最底下，表格在下一页 —— 东峻第 3 页只剩「六、自评结果」一行字，
         表在第 4 页。按「有标题就算」会把第 3 页认成自评结果页，四个勾选格全找不到。
      2. 「四、创新能力」里也有「近 3 年是否获得…科技奖励」「…研发机构」这类字，
         光数关键词会把上一页误认成自评结果页。
    所以先认表格自己的标志：左列的「直通条件」、或那句「…打√…打×…」说明。
    都没有，才退回「有标题且认到 2 行以上」的老办法。
    """
    fallback = None
    for i, page in enumerate(pages or []):
        text = _norm(page.get("text") or "")
        hits = sum(1 for _, keys in CONDITION_ROWS if any(k in text for k in keys))
        if hits < 2:
            continue
        if ("直通条件" in text) or ("打√" in text) or ("打×" in text):
            return i
        if "自评结果" in text and fallback is None:
            fallback = i
    return fallback


# ---------------------------------------------------------------- 主流程
def scan_documents(documents, cache_dir=None):
    """在材料里找自评表，读出四个直通条件行上的勾选情况。

    documents : [{"path": 路径, "pages": [逐页文本, ...]}, ...]
    返回 dict：
        ok         是否成功读到（四个格子都拿到了视觉模型的判读才算 True）
        reason     没读到的原因
        source     是哪一份材料的第几页
        marks      {条件: {mark, cn, why, label}}
        declared   勾了的条件（= 申请了这些直通条件）
        uncertain  看不清、要人工看一眼的条件
    """
    page = None
    for doc in documents or []:
        path = Path(doc["path"])
        if path.suffix.lower() != ".pdf":
            continue
        idx = _find_result_page(doc.get("pages"))
        if idx is not None:
            page = (path, idx, doc.get("pages") or [])
            break
    if page is None:
        return {"ok": False, "reason": "材料里没找到「六、自评结果」那一页",
                "marks": {}, "declared": [], "uncertain": []}

    pdf_path, index, pages = page
    try:
        result = _scan_page(pdf_path, index)
    except Exception as exc:                      # 读不动也不能带崩整批
        return {"ok": False, "reason": "自评表勾选栏读取失败：%s" % type(exc).__name__,
                "marks": {}, "declared": [], "uncertain": []}
    result["source"] = {"file": pdf_path.name, "page": index + 1}
    result["reason"] = result.get("reason") or ""
    return result


def _vision_clip(row_lines, width, height, y_head):
    """要发给视觉模型的那一小条截图（150dpi 灰度图的像素坐标）。

    范围＝「六、自评结果」表头到第 4 行底部、条件文字列到勾选栏列。
    里面只有标准条款文字和四个方框：没有企业名称、没有分数、没有别的材料内容。
    """
    xs0 = [min(l["x0"] for l in ls) for ls in row_lines.values() if ls]
    ys1 = [max(l["y1"] for l in ls) for ls in row_lines.values() if ls]
    if not xs0 or not ys1:
        return None
    x0 = max(0, int(min(xs0) - 0.03 * width))
    y0 = max(0, int(y_head - 0.012 * height))
    x1 = min(int(width), int(0.95 * width))
    y1 = min(int(height), int(max(ys1) + 0.025 * height))
    if x1 - x0 < 80 or y1 - y0 < 60:
        return None
    return (x0, y0, x1, y1)


_vision_fail_streak = 0   # 本次运行里「连续」失败几次了（成功一次就清零）


def _vision_marks(pdf_path, index, marks, row_lines, width, height, y_head):
    """把那一小条表格截图发给视觉模型，由它判四个方框；结果写进 marks。

    返回 (ok, engine, note)：
        ok=True  -> 模型判读成功，marks 已按模型结果填好；
        ok=False -> 模型不可用（没钥匙 / 断网 / 连续失败 / 定位不到那一小条），
                    调用方要把整页标成「待人工确认」，绝不当成「没申报直通」。

    边界（写死在这里，不许扩大）：只发「六、自评结果」表头到第 4 行、
    条件文字列到勾选栏列那一小条截图；模型只回答「第几个方框是勾 / 叉 / 空」，
    材料类型、企业主体、缺件判定、放行结论一律与它无关。
    """
    from . import vision

    cfg = vision.config()
    if not cfg.get("enabled"):
        return False, "不可用", cfg.get("why") or "视觉判读没开"

    global _vision_fail_streak
    if _vision_fail_streak >= VISION_FAIL_STREAK:
        return False, "不可用", ("视觉模型连着失败 %d 次，本次运行不再调用"
                                 % _vision_fail_streak)

    clip = _vision_clip(row_lines, width, height, y_head)
    if not clip:
        return False, "不可用", "没定位到要发给模型的那一小条表格（四行条件文字没认全）"

    print("  · 自评表勾选栏：只把这一小条表格截图发给视觉模型判读")
    res = vision.read_marks(pdf_path, index, clip, (width, height), cfg=cfg)
    if not res.get("ok"):
        _vision_fail_streak += 1
        print("  · 自评表勾选栏：视觉模型没成功（%s）" % res.get("reason"))
        return False, "不可用", res.get("reason") or ""

    got = res.get("marks") or {}
    for key, _keys in CONDITION_ROWS:
        if got.get(key) not in vision.VALID:
            _vision_fail_streak += 1
            return False, "不可用", "视觉模型没把四个方框都判出来"

    _vision_fail_streak = 0
    for key, _keys in CONDITION_ROWS:
        v = got[key]
        marks[key] = {
            "mark": v,
            "cn": vision.CN[v],
            "why": vision.WHY[v],
            "label": rules.DIRECT_CONDITIONS.get(key, {}).get("label", key),
        }
    print("  · 自评表勾选栏：视觉模型判读完成")
    return True, "视觉模型", ""


def _scan_page(pdf_path, index):
    gray, width, height = _gray_of(pdf_path, index, OCR_DPI)
    lines = _ocr_lines(gray)

    head = [l for l in lines if "自评结果" in l["text"]]
    if head:
        y_head = head[0]["y0"]
    else:
        # 表头可能印在上一页最底下，这一页直接从「直通条件」那四行开始
        # （真实样本：东峻，第 3 页只剩「六、自评结果」一行字、表在第 4 页）。
        # 这时用四行条件文字自己定锚点，别整页放弃。
        cand = [l for l in lines
                if any(k in l["text"] for _key, keys in CONDITION_ROWS for k in keys)]
        if len(cand) < 3:
            return {"ok": False, "reason": "这一页没认出「六、自评结果」标题",
                    "marks": {}, "declared": [], "uncertain": []}
        y_head = max(0.0, min(l["y0"] for l in cand) - 0.03 * height)

    # 四个条件行各自的文字行 —— 只用来圈定「要发给模型的那一小条截图」的位置，
    # 不再从这里数墨判勾。
    row_lines = {}
    for key, keys in CONDITION_ROWS:
        row_lines[key] = [l for l in lines
                          if any(k in l["text"] for k in keys)
                          and y_head - 10 < l["y0"] < y_head + 0.30 * height
                          and l["x0"] < 0.80 * width]

    def unknown_marks(why):
        return {key: {"mark": MARK_UNKNOWN, "cn": MARK_CN[MARK_UNKNOWN], "why": why,
                      "label": rules.DIRECT_CONDITIONS.get(key, {}).get("label", key)}
                for key, _keys in CONDITION_ROWS}

    marks = unknown_marks("还没判")
    ok, engine, note = _vision_marks(pdf_path, index, marks, row_lines,
                                     width, height, y_head)
    all_keys = [k for k, _ in CONDITION_ROWS]
    if not ok:
        # 勾选栏只由视觉模型判读，读不到就整页转人工 —— 绝不猜、绝不当成「没申报直通」。
        why = "勾选栏只由视觉模型判读，这次没读成：%s" % (note or "模型不可用")
        return {"ok": False, "reason": why, "marks": unknown_marks(why),
                "declared": [], "uncertain": all_keys,
                "engine": engine, "vision_note": note}

    declared = [k for k in all_keys if marks[k]["mark"] == MARK_CHECK]
    uncertain = [k for k in all_keys if marks[k]["mark"] == MARK_UNKNOWN]
    return {"ok": True, "marks": marks, "declared": declared, "uncertain": uncertain,
            "page_index": index, "engine": engine, "vision_note": note}


# ---------------------------------------------------------------- 自评表盖章（2026-10-14）
# 「自评表有没有盖章」没法靠认字判断：红章压着字，认字连「（盖章）」三个字都常读不出
# （真实样本：东风模具封面页整页没读出「盖章」，红章却盖得好好的），
# 所以照样交给视觉模型 —— 把自评表**封面页和末页整页**发过去，只问一句
# 「这一页有没有盖清晰的圆形企业公章」。与勾选栏共用同一份模型配置、同一把钥匙。
#
# 定位为什么不能只按「段首页 / 段尾页」：
# 自评表是官方固定模板，封面一定有「企业名称（盖章）」、末页一定有「真实性声明 / 企业公章」，
# 「盖章」两个字常被红章压住读不出来，所以改用这两处**文字锚点**在文档里找页。
# 切段偶尔会整体偏移（真实样本：宝武轻材段给 1-5，封面实际在第 3 页、真实性声明在第 6 页），
# 只按段边界取页会把两页空白页发过去，把「有章」误判成「没章」。
# 锚点在段范围前后留几页余量里找，按离段首 / 段尾最近的一处取；一个都没找到才退回段首页 / 段尾页。
# 多数企业两处都盖（封面一处、真实性声明一处）；先问封面，封面说没有才去问末页。


# 本次运行里「连续」失败几次了（成功一次就清零）——断网/钥匙失效时不让整批一家一家干等超时
_seal_fail_streak = 0


def _seal_pages(pages, spans):
    """自评表要拿去问模型的那几页：封面（自评表首页）＋ 末页（真实性声明）。

    先在自评表段范围前后留几页余量，按文字锚点找封面页（认「自评表」）与
    末页（认「真实性声明」），各取离段首 / 段尾最近的一处；锚点认不到才
    退回段首页 / 段尾页 —— 免得切段整体偏移时问到空白页，把「有章」判成「没章」。
    """
    n = len(pages or [])
    if not n or not spans:
        return []
    first = min(a for a, _b in spans)
    last = max(b for _a, b in spans)
    lo = max(1, first - 2)
    hi = min(n, last + 4)

    def nearest(key, anchor):
        hit = [p for p in range(lo, hi + 1)
               if key in ((pages[p - 1].get("text") or ""))]
        if not hit:
            return None
        return min(hit, key=lambda p: (abs(p - anchor), p))

    cover = nearest("自评表", first)
    truth = nearest("真实性声明", last)
    out = []
    for pno in (cover, truth, first, last):
        if pno and 1 <= pno <= n and pno not in out:
            out.append(pno)
    return out


def _merge_seal(seen):
    """把封面/末页两次判读合成一个结论：只要有「有」就算有，其次看「看不清」。"""
    got = [r for r in seen if r.get("ok")]
    if not got:
        return {"ok": False, "status": "", "why": "",
                "reason": (seen[0].get("reason") if seen else "") or "模型没给出判读"}
    for want in ("yes", "unclear"):
        for r in got:
            if r.get("seal") == want:
                return {"ok": True, "status": want, "why": r.get("why") or "",
                        "reason": "", "page": r.get("page"),
                        "cached": bool(r.get("cached"))}
    r = got[0]
    return {"ok": True, "status": "no", "why": r.get("why") or "",
            "reason": "", "page": r.get("page"), "cached": bool(r.get("cached"))}


def seal_cn(status):
    """盖章判读结果的中文说法（口径唯一来源：vision.SEAL_CN）。"""
    from . import vision
    return vision.SEAL_CN.get(status or "", "未识别（待人工确认）")


def scan_seal(documents):
    """在自评表封面/末页上问视觉模型：有没有盖清晰的圆形企业公章。

    documents : [{"path": 路径, "pages": [逐页文本, ...], "spans": [(起, 止), ...]}, ...]
        spans 是自评表在**这一份文件**里占的页码区间（1 起、闭区间）；
        没给 spans（这份文件里没有自评表）就跳过
        —— 免得把别的材料上的红章当成自评表的章。

    返回 {"ok", "status": yes|no|unclear, "why", "reason", "source": {file, page}, "tried"}
    ok=False → 模型不可用或材料里没找到自评表，调用方**不得**据此断言「没盖章」。
    """
    from . import vision

    cfg = vision.config()
    if not cfg.get("enabled"):
        return {"ok": False, "status": "", "why": "",
                "reason": cfg.get("why") or "视觉判读没开", "source": None, "tried": []}

    global _seal_fail_streak
    if _seal_fail_streak >= VISION_FAIL_STREAK:
        return {"ok": False, "status": "", "why": "",
                "reason": "视觉模型连着失败 %d 次，本次运行不再调用" % _seal_fail_streak,
                "source": None, "tried": []}

    for doc in documents or []:
        path = Path(doc["path"])
        spans = doc.get("spans")
        if path.suffix.lower() != ".pdf" or not spans:
            continue
        pages = doc.get("pages") or []
        seen, tried = [], []
        for pno in _seal_pages(pages, spans):
            try:
                _gray, width, height = _gray_of(path, pno - 1, OCR_DPI)
                res = vision.read_seal(path, pno - 1, (width, height), cfg=cfg)
            except Exception as exc:              # 读不动也不能带崩整批
                return {"ok": False, "status": "", "why": "",
                        "reason": "自评表盖章识别失败：%s" % type(exc).__name__,
                        "source": None, "tried": tried}
            res["page"] = pno
            seen.append(res)
            tried.append(pno)
            if res.get("ok"):
                _seal_fail_streak = 0
            else:
                _seal_fail_streak += 1
                if _seal_fail_streak >= VISION_FAIL_STREAK:
                    break                         # 连着失败就熔断，别再一家一家等超时
            if res.get("ok") and res.get("seal") == "yes":
                break                             # 封面已确认盖了章，末页不用再问
        if not seen:
            continue
        merged = _merge_seal(seen)
        merged["tried"] = tried
        merged["source"] = {"file": path.name,
                            "page": merged.pop("page", None) or tried[0]}
        return merged
    return {"ok": False, "status": "", "why": "",
            "reason": "材料里没找到自评表（没有可定位的自评表页）",
            "source": None, "tried": []}
