# -*- coding: utf-8 -*-
"""材料类型识别与合并 PDF 分段。

识别原则：
    通常以正文关键词和页首标题为主、文件名辅助。
    公司/企业简介、介绍和产品说明等标题按已确认口径直接识别为产品说明；
    目录、自评表和真实营业执照仍保留原有材料边界。

分段原则：
    1) 优先看“页首标题带”上有没有足够强的新材料标题；
    2) 直通佐证、营业执照这类“页首不是标题”的材料（页首常是公告页眉或发证机关），
       允许用整页文本切段，保证每一项都单独成段、不被前一段吞掉；
    3) 目录/清单页单独成段，绝不当成材料本身（否则目录里写的“高新技术企业证书”
       会被当成证书，变成“拿目录冒充证书”的误放）。
    不看页内正文以外的信号——否则自评表中夹带的“知识产权/营业执照”等词会把一份表切成好几段。
"""

import re

from . import rules
from .textract import normalize

FILE_WEIGHT = 0.45           # 文件名权重：低于正文，避免被命名误导
HEAD_BOOST = 0.90            # 页首标题带额外权重（标题通常在这里）
HEAD_CHARS = 220             # 整份材料判定用的“页首段”字符数
TITLE_CHARS = 60             # 切段专用：只有页首这么窄的一块才算“标题带”
                             # 放太宽会把正文表格里的“统一社会信用代码”“科技奖励”
                             # 之类当作标题，把一份材料误切成好几段
SPLIT_MARGIN = 8             # 切段所需领先分数
SPLIT_MIN = 12               # 触发切段的最低标题分
MIN_SCORE = rules.MIN_MATERIAL_SCORE

# 通用合并命名（<企业名>-其他附件.pdf）：这类文件必然是多份材料拼合
GENERIC_NAME = re.compile(r"其他附件$")

# 允许“整页文本切段”的材料类型（页首标题带认不出来的那一类）。
# 版式型基础材料：营业执照/社保/信用报告是“整页一张图”，页首标题常被 OCR
#   打散（真实样本 p5 营业执照页首是“国家市场监督管理总局监制”）。
# 直通佐证四类：页首往往是公告页眉、发证机关或网站导航，也不是材料标题。
#   这块不放开，佐证页会被前一段（如主导产品说明）整段吞掉，出现“企业明明交了、
#   却判缺失”的误退（真实样本：合亚医药 第21页 高企备案公告被并进“主导产品说明
#   第20-25页”，导致整份材料判“高企证书缺失”而退回补正）。
# 知识产权：通常也拼在“其他附件”里，同理。
SPLIT_FULL_TYPES = {
    "business_license", "social_security", "credit_report",
    "award_certificate", "high_tech_certificate",
    "provincial_rd_institution", "equity_financing",
    "intellectual_property_evidence",
}
FULL_MIN = 40          # 整页切段的最低分（高阈值，防误切）
FULL_KEEP = 5          # 当前段在本页得分低于此值，才认为本页不属于当前段

# 版式型材料（信用报告 / 营业执照 / 社保）是「一整页一张图」，页页都带着自己的
# 抬头或编号（信用中国、统一社会信用代码…）。哪一页**完全找不到本材料的任何痕迹**，
# 就说明这页已经不是它了——哪怕这一页自己也只是「有点像别的材料」。
# 这种页的页首常是「证书号：…」这类表单行，标题带被清空，靠标题带永远切不开，
# 只能靠「上一段在这页零痕迹」这条判据。
# 真实样本：报刊编辑 第16页《公司及产品简介》、第17页《奖励证书》被前面的
# 信用报告 8-17 页整段吞掉 → 一份交了主导产品说明的材料被判「缺失」而误退。
# 主导产品说明也放进来：一篇《公司及产品简介》后面常常直接钉一张证书或认定文件，
# 那张纸在「简介」里当然找不到「产品」的字眼，就被顺延带成一整段
# （真实样本：报刊编辑 第16页产品简介 + 第17页奖励证书，被判成「主导产品说明 16-17页」）。
# 放开它有风险——简介的续页本来就可能没有「产品」二字，所以另外两道闸门照旧：
# 挑战者只认直通佐证那一类（且不含高企证书）、且要求上一段在这一页「零痕迹」。
DETACH_TYPES = {"credit_report", "business_license", "social_security",
                "product_description"}
DETACH_MIN = 20        # 断开阈值：比 FULL_MIN 低一档，但要求上一段在本页「零痕迹」
# 谁能把上一段「顶掉」：只认「本来就该单独成件」的直通佐证（认定文件、融资协议、
# 奖励证书）。两类必须排除：
#   1) 营业执照 / 社保 / 信用报告——信用报告正文页天然写着「统一社会信用代码、
#      法定代表人、注册资本」，放进挑战者会把一份完整的信用报告切成一堆假营业执照
#      （实测：295 份认字缓存里 20 多份中招）。
#   2) 高企证书——「高新技术企业」这个词在企业的自我介绍、宣传文案里到处都是
#      （真实样本：格泰科技第13页「…是国家高新技术企业」、矗鑫建设第15-19页公司简介），
#      光看词分不清是证书页还是简介页；真正的证书页页首写着「高新技术企业证书」，
#      由「页首标题识别」正常切开，用不着这条。
DETACH_CHALLENGERS = ({mid for mid, spec in rules.MATERIALS.items()
                       if spec.get("category") == "direct"} - {"high_tech_certificate"})

# 自评表正文（“四、创新能力”“六、自评结果”那几页）天然含这些打分项的词，
# 不能拿它们把一张自评表切碎（真实样本：合亚医药 自评表 第4-5页 被判成
# “知识产权佐证”60 分，把一份自评表切成两段）。
# ------------------------------------------------------------------ 高企证书指纹（第22轮）
# 证书页的页首常是「证书编号：GR…」这类带冒号的表单行 —— title_band() 遇冒号返回空串，
# 标题识别这条路走不通；整页强切要 >= FULL_MIN(40) 分，而证书页通常只有 34 分左右；
# 「高企证书」又（出于防误放）被排除在 DETACH_CHALLENGERS 之外 —— 三条路都堵死，
# 结果被上一段整段吞掉，出现「企业明明交了证书、却判高企证书缺失」的误退。
# 真实样本（2026-10-10 同事反馈）：柏仁 第17页 GR202442008605、策马 第16页 GR202442006370，
# 都被并进「主导产品说明 第16-17 / 15-16 页」。
# 所以单独开一条「指纹通道」：只认证书指纹，不认「高新技术企业」四个字
# （那四个字在简介、宣传文案里到处都是，认了就会出现「拿简介冒充证书」的误放）。
CERT_FINGER_MIN = 10      # 指纹通道的最低分（只兜底）。芬雷第16页（备案名单截图）整页
                          # 只有 11.4 分，定 12 会卡掉它 —— 定 10 后 61 家静态核对无其它影响。
_CERT_GR = re.compile(r"GR\d{8,}")
_CERT_NUMS = ("证书编号", "证书号")
_CERT_WHEN = ("发证时间", "发证日期", "批准机关", "认定机关", "有效期")


def cert_page_fingerprint(text: str) -> str:
    """这一页像不像《高新技术企业证书》/认定备案名单页；像就返回依据，不像返回空串。"""
    n = normalize(text or "")
    if not n:
        return ""
    if _CERT_GR.search(n):
        return "证书编号 GR…"
    if any(x in n for x in _CERT_NUMS) and any(x in n for x in _CERT_WHEN):
        return "证书表单（证书编号＋发证/有效期）"
    return ""


# ------------------------------------------------------------------ 说明页切段（第23轮）
# 版式型材料（信用报告/营业执照/社保）是「一整页一张图」，页页都带自己的抬头或编号。
# 但企业常把《公司及产品简介》这类**没有标题的说明正文**钉在信用报告后面：页首不是
# 标题、整页对任何材料都几乎零分，切段器无段可切，只能顺延并入信用报告 —— 一份交了
# 主导产品说明的材料被判「缺失」而误退（真实样本：格泰科技 第13-14页公司简介被并进
# 「信用报告 7-14 页」）。所以照「证书指纹」的思路再开一条：上一段在本页零痕迹、
# 且本页是成段正文（够长、几乎无「字段：值」表单行、不带证书编号）时单独切一段，
# 段名给「企业简介」，交给复核层当主导产品说明的疑似替代件。
NARRATIVE_AFTER = {"credit_report", "business_license", "social_security"}
NARRATIVE_MIN_CHARS = 120     # 成段正文才够长；短行、表格、名单都比这短
NARRATIVE_MAX_FORM_LINES = 1  # 「字段：值」行最多一条，再多就是表单/表格页，不是说明
_NARRATIVE_MARKERS = ("成立于", "专注于", "致力于", "研发", "生产", "简介", "概况",
                      "经营范围", "产品", "服务", "客户", "员工", "经营")


def narrative_page(text: str) -> bool:
    """这一页是不是《公司/产品简介》那类**没有标题**的成段正文。

    判据：够长、几乎不含「字段：值」的表单行、不带证书编号、且是自述性文字。
    名单页（企业名+编号）、证书页、表格页都会被这些条件挡掉。
    """
    t = (text or "").strip()
    if len(t) < NARRATIVE_MIN_CHARS:
        return False
    if _CERT_GR.search(normalize(t)):
        return False
    lines = [l for l in t.splitlines() if l.strip()]
    if sum(1 for l in lines if ("：" in l or ":" in l)) > NARRATIVE_MAX_FORM_LINES:
        return False
    return sum(1 for k in _NARRATIVE_MARKERS if k in t) >= 2


SELF_KEEP_TYPES = {"intellectual_property_evidence", "research_expense_evidence",
                   "financial_statement", "audit_report", "tax_filing_statement"}

# 目录/清单页：整页只是“XX材料清单 / 目录 + 一串条目”，本身不是材料实体。
# 必须单独认出来，否则目录里写着“6.高新技术企业证书”，这页会被当成高企证书本身，
# 出现“拿目录冒充证书”的误放（真实样本：合亚医药 第1页 佐证材料清单，
# 单独判定是“高新技术企业证书”53.2 分）。
TOC_MARKERS = ("佐证材料清单", "申报材料清单", "材料清单", "附件清单",
               "申报材料目录", "材料目录")
TOC_TITLE_ONLY = "目录"
TOC_MAX_CHARS = 900        # 目录页都很短；超长说明是正文，不是目录
TOC_MIN_ITEMS = 3          # 至少要有几条编号条目
TOC_MIN_KINDS = 2          # 条目至少指向 2 种不同材料，排除“专利清单”这类单一清单
_ENUM_ITEM = re.compile(r"^\s*(?:[一二三四五六七八九十]+|\d{1,2})\s*[.、．)）]")


def is_toc_page(text: str) -> bool:
    """判断整页是不是“目录/材料清单”页。

    这类页不是材料实体：既不能算某项材料齐全的证据，也不能被当成材料本身。
    判定要求三条同时成立：有清单/目录标题、有条目、条目指向 ≥2 种不同材料。
    """
    t = (text or "").strip()
    if not t or len(t) > TOC_MAX_CHARS:
        return False
    tnorm = normalize(t)
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    if not lines:
        return False
    titled = normalize(lines[0]).startswith(TOC_TITLE_ONLY)
    if not (titled or any(normalize(m) in tnorm for m in TOC_MARKERS)):
        return False
    items = [l for l in lines if _ENUM_ITEM.match(l)]
    if len(items) < TOC_MIN_ITEMS:
        return False
    kinds = set()
    for line in items:
        kind, score, _, _ = classify(line, "")
        if kind and score >= 8:
            kinds.add(kind)
    return len(kinds) >= TOC_MIN_KINDS


def head_of(text: str) -> str:
    return (text or "")[:HEAD_CHARS]


def _kw_score(text_norm: str, pairs) -> float:
    return sum(weight for kw, weight in pairs if normalize(kw) in text_norm)


# ------------------------------------------------------------------ 打分
def breakdown(text: str, filename: str = "") -> dict:
    """逐材料类型给出信号拆解：正文 / 标题带 / 文件名。"""
    tnorm = normalize(text or "")
    hnorm = normalize(head_of(text))
    fnorm = normalize(filename or "")
    out = {}
    for mid, spec in rules.MATERIALS.items():
        body = _kw_score(tnorm, spec["keywords"])
        head = _kw_score(hnorm, spec["keywords"])
        file_ = _kw_score(fnorm, spec["filename"])
        out[mid] = {
            "body": body, "head": head, "file": file_,
            "total": body + HEAD_BOOST * head + FILE_WEIGHT * file_,
            "hits": [k for k, _ in spec["keywords"] if normalize(k) in tnorm],
        }
    return out


def _rank(scores: dict):
    order = sorted(scores.items(), key=lambda kv: (-kv[1], rules.MATERIALS[kv[0]]["priority"]))
    best, best_score = order[0]
    if best_score <= 0:
        return None, 0.0, order
    return best, round(float(best_score), 1), order


PROFILE_TITLES = ('公司简介', '企业简介', '企业介绍', '公司介绍', '产品说明',
                  '产品介绍', '产品简介', '企业概况', '公司概况', '有限公司简介',
                  '公司及产品简介', '主导产品')


def product_profile_body(text, filename=''):
    """Accepted introduction titles suffice; lists, self assessments and licenses do not."""
    text = text or ''
    head = normalize(text[:220])
    misleading = ('目录', '清单', '提交要求', '填报要求', '申报指南')
    if (is_toc_page(text) or any(k in head for k in ('自评表', '自评价表', '自评报告'))
            or ('营业执照' in head and any(k in text for k in ('统一社会信用代码', '登记机关', '经营范围')))):
        return False
    titles = [normalize(line) for line in text.splitlines()[:3]
              if len(normalize(line)) <= TITLE_CHARS and ':' not in line and '：' not in line]
    titles.append(normalize(filename))
    return any(k in title for title in titles if not any(m in title for m in misleading)
               for k in PROFILE_TITLES)


def classify(text: str, filename: str = ""):
    """整份材料的类型判定，返回 (类型, 得分, 排序, 信号拆解)。"""
    bd = breakdown(text, filename)
    best, score, order = _rank({k: v["total"] for k, v in bd.items()})
    # 文件名明确写“主营业务及主导产品情况说明”时，正文常把“国家高新技术企业”
    # 写进简介，导致被误判成高企证书。文件名 + 正文双证据优先归主导产品说明。
    pd = bd["product_description"]
    if pd["file"] >= 8 and pd["body"] >= 6 and best != "product_description":
        best, score = "product_description", round(float(pd["total"]), 1)
        order = sorted(((k, v["total"]) for k, v in bd.items()),
                       key=lambda kv: (-kv[1], rules.MATERIALS[kv[0]]["priority"]))
    # 清单型知识产权佐证（软著明细/专利清单）：正文没证书名，靠「清单字段」兜底
    ip_ev = ip_ledger_evidence(text)
    if ip_ev and best != "intellectual_property_evidence":
        best = "intellectual_property_evidence"
        score = max(float(bd["intellectual_property_evidence"]["total"]), float(MIN_SCORE))
        order = sorted(((k, v["total"]) for k, v in bd.items()),
                       key=lambda kv: (-kv[1], rules.MATERIALS[kv[0]]["priority"]))
    if product_profile_body(text, filename):
        best = 'product_description'
        score = max(float(pd['total']), float(MIN_SCORE))
    return best, score, order, bd


# ------------------------------------------------------------------ 知识产权清单
# 企业交的知识产权佐证，绝大多数不是「证书」，而是从国家知识产权局导出的
# 明细表：只有「专利号 / 登记号 / 专利权人 / 取得方式」这些列，一个证书名都没有。
# 旧词表在这种表上只能靠文件名拿 3.6 分（< 12 分门槛），整份材料就消失了。
_IP_NUMBER = re.compile(r"(?:ZL|CN)?\s?\d{8,}\.?\d?\s?[A-Z]?|20\d{2}SR\d{6,}")


def ip_ledger_evidence(text: str) -> str:
    """这一页/这份材料像不像知识产权清单；像就返回依据，不像返回空串。"""
    n = normalize(text or "")
    if not n:
        return ""
    hits = [k for k in rules.IP_LEDGER_HINTS if k in n]
    if len(hits) >= 3:
        return "清单字段：" + "、".join(hits[:4])
    if len(hits) >= 2 and _IP_NUMBER.search(n):
        return "清单字段：" + "、".join(hits[:4])
    return ""


def title_band(page_text: str) -> str:
    """取页首的“标题带”。

    真标题行不带冒号（如“营业执照”“二、企业营业执照复印件”）；
    带冒号的是表单字段行（如“许可决定日期：”），说明本页是上一张表的续表，
    不是新材料的首页——这是区分合并 PDF 里“新文档”与“续页”的关键特征。
    """
    lines = [l.strip() for l in (page_text or "").splitlines() if l.strip()]
    if not lines or "：" in lines[0] or ":" in lines[0]:
        return ""
    band = ""
    for line in lines[:3]:
        if "：" in line or ":" in line:
            break
        band += line
        if len(band) >= TITLE_CHARS:
            break
    return band[:TITLE_CHARS]


def _head_scores(page_text: str) -> dict:
    """只取页首标题带打分——分段专用。标题带窄，只认真正的标题。"""
    hnorm = normalize(title_band(page_text))
    scores = {mid: _kw_score(hnorm, spec["keywords"]) for mid, spec in rules.MATERIALS.items()}
    if product_profile_body(page_text):
        scores['product_description'] = max(SPLIT_MIN, max(scores.values()) + SPLIT_MARGIN)
    return scores


def naming_conflict(content_kind, filename: str, bd: dict):
    """内容判定与文件名指向不一致时给出提示（人工复核项）。"""
    if not content_kind:
        return None
    if content_kind == 'product_description' and any(k in normalize(filename) for k in PROFILE_TITLES):
        return None
    fn_scores = {mid: v["file"] for mid, v in bd.items()}
    fn_kind, fn_score, _ = _rank(fn_scores)
    if not fn_kind or fn_score < 6 or fn_kind == content_kind:
        return None
    return {
        "filename_suggests": fn_kind,
        "filename_label": rules.MATERIALS[fn_kind]["label"],
        "content_label": rules.MATERIALS[content_kind]["label"],
        "message": (f"文件名指向《{rules.MATERIALS[fn_kind]['label']}》，"
                    f"正文内容更像《{rules.MATERIALS[content_kind]['label']}》，建议人工复核"),
    }


def toc_hints(path):
    """读取 PDF 书签，返回 {页码(1-based): 书签标题}。"""
    try:
        import pymupdf
        with pymupdf.open(path) as doc:
            toc = doc.get_toc()
    except Exception:
        return {}
    hints = {}
    for _level, title, pno in toc:
        if pno and pno >= 1:
            hints.setdefault(int(pno), title)
    return hints


def is_container(filename: str, toc: dict) -> bool:
    """判断该文件是否是“多份材料拼合”的容器。"""
    if GENERIC_NAME.search(re.sub(r"\.[A-Za-z]+$", "", filename or "")):
        return True
    return bool(toc) and len(toc) >= 2


# ------------------------------------------------------------------ 分段
def _segment_by_head(pages, fallback=None):
    sections = []
    current = None
    for i, pg in enumerate(pages):
        page_no = pg.get("page", i + 1)
        text = (pg.get("text") or "").strip()
        if len(text) < 8:
            # 极短的一页通常是空白页 / 无字图页，并进当前段。但如果这一页本身就是一个
            # 材料标题（如「二、营业执照」只有 6 个字），必须当场切段 —— 否则营业执照那
            # 张标题页会被并进上一份材料，「营业执照」就定位到别处去了（真实样本：广联航空）。
            _chs, _csc, _ = _rank(_head_scores(text))
            if not (_chs and _csc >= SPLIT_MIN):
                if current:
                    current["end"] = page_no
                continue
        if is_toc_page(text):
            # 目录/清单页本身不是材料：绝不能让它触发“新材料”，否则目录里写的
            # “6.高新技术企业证书”会被当成证书本身（拿目录冒充证书）。
            # 前面已经有材料段时并进去，保持页码连续（不然一份自评表会被目录
            # 切成两段）；目录出现在最前面、还没有段时，单独记一段备查。
            if current:
                current["end"] = page_no
            else:
                sections.append({"start": page_no, "end": page_no, "material": "cover_toc",
                                 "score": 0.0, "evidence": "目录/清单页（不计入材料）"})
            continue
        hs = _head_scores(text)
        challenger, cscore, _ = _rank(hs)
        if current is None:
            kind = challenger if cscore >= SPLIT_MIN else (fallback if fallback else challenger)
            current = {"start": page_no, "end": page_no, "material": kind,
                       "title_split": bool(cscore >= SPLIT_MIN),
                       "score": cscore, "evidence": "首段：页首标题识别"}
            sections.append(current)
            continue
        inc = hs.get(current["material"], 0.0) if current["material"] else 0.0
        band_split = (challenger and cscore >= SPLIT_MIN
                      and challenger != current["material"] and cscore > inc + SPLIT_MARGIN)

        band_signal = max(hs.values()) if hs else 0.0
        full = {k: v["total"] for k, v in breakdown(text).items()}
        f_ok = {k: v for k, v in full.items() if k in SPLIT_FULL_TYPES}
        f_chal, f_score = (max(f_ok.items(), key=lambda kv: kv[1]) if f_ok else (None, 0.0))
        inc_full = full.get(current["material"], 0.0) if current["material"] else 0.0
        inc_head = hs.get(current["material"], 0.0) if current["material"] else 0.0
        full_split = (band_signal < SPLIT_MIN and f_chal and f_chal != current["material"]
                      and f_score >= FULL_MIN and inc_full <= FULL_KEEP)
        # 「指纹通道」：这一页带证书指纹、且上一段在这一页零痕迹 -> 单独成段。
        cert_ev = ""
        if current["material"] != "high_tech_certificate":
            cert_ev = cert_page_fingerprint(text)
        cert_split = bool(cert_ev) and inc_full <= 0 and inc_head <= 0 and full.get("high_tech_certificate", 0.0) >= CERT_FINGER_MIN
        # 「知识产权清单」通道：单页软著明细/专利清单只有 3-6 分，够不着 FULL_MIN(40)，
        # 会被上一段整段吞掉（企业明明交了、却一条知识产权都认不出来）。
        ip_ev = ("" if current["material"] == "intellectual_property_evidence"
                 else ip_ledger_evidence(text))
        ip_split = bool(ip_ev) and inc_full <= 0 and inc_head <= 0
        detach = (current["material"] in DETACH_TYPES and f_chal in DETACH_CHALLENGERS
                  and inc_full <= 0 and inc_head <= 0 and f_score >= DETACH_MIN)
        # 「说明页」通道：上一段是版式型材料、本页对它零痕迹、且本页是成段正文时单独
        # 切一段记为「企业简介」（见上文「说明页切段」）。放在 detach 之后：真·直通
        # 佐证页仍按佐证归类，只有认不出别的材料时才落到这里。
        narrative_split = (current["material"] in NARRATIVE_AFTER
                           and inc_full <= 0 and inc_head <= 0
                           and narrative_page(text))
        # 信用报告天然含统一社会信用代码/法定代表人/注册资本等工商登记字段，
        # 不能因此被切成营业执照或社保证明（真实样本：标旗信用报告被切出假营业执照）
        if current["material"] == "credit_report" and f_chal in ("business_license", "social_security"):
            full_split = False
        # 自评表里夹带的“知识产权/研发费用/财务指标”是表格内容，不是新材料
        if current["material"] == "self_assessment" and f_chal in SELF_KEEP_TYPES:
            full_split = False

        if band_split:
            new_kind, new_sc, new_ev = challenger, cscore, "页首标题识别"
        elif full_split:
            new_kind, new_sc, new_ev = f_chal, f_score, "整页识别（版式型材料，页首标题被 OCR 打散）"
        elif cert_split:
            new_kind = "high_tech_certificate"
            new_sc = round(float(full.get("high_tech_certificate", 0.0)), 1)
            new_ev = "证书指纹页（%s；本页没有上一段的任何痕迹）" % cert_ev
        elif ip_split:
            new_kind = "intellectual_property_evidence"
            new_sc = round(max(float(full.get("intellectual_property_evidence", 0.0)),
                               float(MIN_SCORE)), 1)
            new_ev = "知识产权清单页（%s；本页没有上一段的任何痕迹）" % ip_ev
        elif detach:
            new_kind, new_sc, new_ev = f_chal, f_score, "已不是上一段（本页没有上一段的任何痕迹）"
        elif narrative_split:
            new_kind, new_sc, new_ev = ("company_profile", 0.0,
                                        "说明正文页（本页没有上一段的任何痕迹）")
        else:
            current["end"] = page_no
            continue
        current = {"start": page_no, "end": page_no, "material": new_kind,
                   "title_split": band_split,   # 靠「页首标题」切出来的更可信
                   "score": new_sc, "evidence": new_ev}
        sections.append(current)
    return sections


def _apply_toc(sections, toc):
    """书签是强提示：书签页若被并进别的段落，按书签重新切开。"""
    for pno in sorted(toc):
        title = toc[pno]
        kind, score, _, _ = classify(title, "")
        if not kind or score < 8:
            continue
        for idx, sec in enumerate(sections):
            if sec["start"] < pno <= sec["end"]:
                tail = {"start": pno, "end": sec["end"], "material": kind,
                        "score": round(float(score), 1), "evidence": f"书签：{title}", "title_split": True}
                sec["end"] = pno - 1
                sections.insert(idx + 1, tail)
                break
    return [s for s in sections if s["end"] >= s["start"]]


def segment_pages(pages, filename: str = "", toc=None):
    """把逐页文本切成材料段，返回带页码区间的材料段清单。"""
    if not pages:
        return []
    toc = toc or {}
    full_text = "\n".join(p.get("text") or "" for p in pages)
    doc_kind, doc_score, _, _ = classify(full_text, filename)

    sections = _segment_by_head(pages, fallback=doc_kind)
    if toc:
        sections = _apply_toc(sections, toc)
    if not sections:
        sections = [{"start": 1, "end": len(pages), "material": doc_kind,
                     "score": doc_score, "evidence": "整份判定", "title_split": False}]

    # 非容器文件：整份判定结果更可靠，用它统一材料名
    # （目录/清单页除外：那一页就是目录，不能被整份判定改写成某份材料）
    if (not is_container(filename, toc) and len({s["material"] for s in sections}) <= 1
            and sections[0].get("material") != "cover_toc"):
        sections[0]["material"] = doc_kind
        sections[0]["score"] = doc_score
        sections[0]["evidence"] = "整份判定（内容优先，文件名辅助）"

    for sec in sections:
        mid = sec.get("material")
        sec["label"] = rules.MATERIALS[mid]["label"] if mid else "未识别"
        sec["pages"] = sec["end"] - sec["start"] + 1
        sec["score"] = round(float(sec["score"] or 0), 1)
    from . import self_boundary
    return self_boundary.protect_sections(pages, sections, self_boundary.inspect_pages(pages, filename))


def analyze_file(path, filename: str, pages):
    """对单份文件给出完整识别结果：整份类型 + 材料段清单 + 命名冲突提示。"""
    from . import self_boundary
    full_text = "\n".join(p.get("text") or "" for p in pages)
    kind, score, order, bd = classify(full_text, filename)
    toc = toc_hints(path) if str(filename).lower().endswith(".pdf") else {}
    sections = segment_pages(pages, filename, toc)
    # A confirmed self-assessment continuation page is classified by the
    # document boundary, not by incidental words inside its table. Keep a
    # filename conflict if the filename actually points to another type.
    conflict_kind = kind
    boundary = self_boundary.inspect_pages(pages, filename)
    if (len(sections) == 1 and sections[0].get('material') == 'self_assessment'
            and set(boundary['confirmed_pages']) == {p['page'] for p in pages}
            and not boundary['pending_pages']):
        conflict_kind = 'self_assessment'
    return {
        "doc_type": kind,
        "doc_type_label": rules.MATERIALS[kind]["label"] if kind else "未识别",
        "doc_score": score,
        "doc_rank": [(k, round(float(v), 1)) for k, v in order[:4]],
        "is_container": is_container(filename, toc),
        "toc": {str(k): v for k, v in toc.items()},
        "sections": sections,
        "self_boundary": boundary,
        "naming_conflict": naming_conflict(conflict_kind, filename, bd),
    }
