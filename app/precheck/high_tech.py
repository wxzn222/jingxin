# -*- coding: utf-8 -*-
"""高新技术企业佐证的三条认定规则（2026-10-09 定）。

只回答「这份佐证在形式上站不站得住」，不判直通资格是否成立、不评分、不退回资格。

1. 有效期
   · 材料上印着「有效期至 YYYY-MM-DD」的，照用；
   · 没印到期日、但有「发证时间 / 发证日期」的 → **按发证日期 + 3 年**（2026-10-13 定：
     高企资格自颁发之日起三年；证书票面通常只写「有效期：三年」，本来就没有到期日）；
   · 三年这条**只适用于高新技术企业证书**（本模块只处理高企），其他佐证证书不套用；
   · 既没有到期日、也没有发证日期 → 转人工（无从判定）。
2. 企业名称
   · 材料上写明的企业名摘出来给人看（cert_names）；申报名在这份佐证里找不到时，
     先按 identity 的口径看是不是 OCR 变体（高度近似），不是才提示转人工。
   · **绝不自动判「主体不符」**，只报「主体一致」或「待人工确认」。
3. 佐证形式（没有证书、交国家火炬中心备案公告/备案名单的）
   · 认「备案公告 / 备案名单」，但**必须带证书编号**（GR + 12 位数字），
     而且这个编号要**挨着本企业名出现**——备案名单里躺着几百家企业的编号，
     不能只看「这页有没有编号」就放行；
   · 只有「备案公示」（公示页只列企业名、不带编号）→ 该佐证视为无效，退回补正。
   · 材料里本来就有《高新技术企业证书》（有证书原件/扫描件）的，不受本条约束。

所有匹配都在 textract.normalize() 之后的文本上做：OCR 常把 "GR202542011498"
读成 "G R 202542011498"、把 "（武汉）" 读成全角括号，先折掉空白和标点才认得出来。
"""

import re
from datetime import date

from . import identity
from .textract import normalize

# 高企资格自颁发之日起有效期为三年（《高新技术企业认定管理办法》）。证书票面一般只印
# 「有效期：三年」+「发证时间」，本来就没有到期日，所以没印到期日时按「发证日期 + 3 年」
# 推算（2026-10-13 定；此前 2026-10-10 一度改为不推算、一律转人工，导致大量误报）。
# 「GR + 12 位数字」是高企证书编号的唯一形态
_GR = re.compile(r"GR\d{12}")
# 材料里有这张纸 → 视为交了证书原件，不再按「公告/名单须带编号」这一条要求
CERT_TITLE = "高新技术企业证书"
# 「备案名单 / 公告」类页面的字样。出现这些就按名单页看待，避免把「单行备案名单截图」
# （整页只有一个 GR 编号 + 一个「证书编号」表头）误当成证书原件（真实样本：东峻工贸 第23页）。
_LIST_KW = ("备案名单", "公示名单", "公告名单", "认定名单", "备案公告",
            "公示公告", "备案公示", "认定报备", "认定备案", "火炬中心")

# 日期：带年/月/日的，或去标点后的 8 连数字（用前后不挨数字来排除长条码）
_RE_D1 = re.compile(r"(20\d{2})\s*[-年./]\s*(\d{1,2})\s*[-月./]\s*(\d{1,2})")
_RE_D2 = re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)")

_ISSUE_LABEL = re.compile(r"(?:发证时间|发证日期|颁发日期|认定时间|批准日期|发证期)")
_EXPIRE_LABEL = re.compile(r"有效期")
_NAME_LABEL = re.compile(r"(?:企业名称|单位名称)\s*[：:]\s*")
_NAME_TAIL = ("公司", "企业", "中心", "研究院", "学院", "大学", "院", "厂", "所",
              "集团", "社", "部", "站", "场", "行", "店", "工作室", "院有限公司")


def _mkdate(y, m, d):
    try:
        return date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def _plus_years(d, years=3):
    """日期 + 整年（高企资格自颁发之日起三年）；2 月 29 日落到 2 月 28 日。"""
    try:
        return d.replace(year=d.year + years)
    except ValueError:
        return d.replace(year=d.year + years, day=28)


def _norm_dates(text, start=0):
    """返回 [(位置, 日期), ...]，按位置排序。"""
    out = []
    for m in _RE_D1.finditer(text or "", start):
        dt = _mkdate(m.group(1), m.group(2), m.group(3))
        if dt:
            out.append((m.start(), dt))
    for m in _RE_D2.finditer(text or "", start):
        dt = _mkdate(m.group(1), m.group(2), m.group(3))
        if dt:
            out.append((m.start(), dt))
    out.sort()
    return out


def _date_after(text, label_re):
    """标签后面的第一个日期（OCR 常常把日期甩到标签后面几行）。"""
    m = label_re.search(text or "")
    if not m:
        return None
    for _pos, dt in _norm_dates(text, m.end()):
        return dt
    return None


def printed_expiry(text):
    """证书上直接印着的「有效期至 YYYY-MM-DD」；没印返回 None。

    「有效期」后 20 个字符内的**最后一个**日期才是到期日（如
    「有效期 2025-12-19 至 2028-12-19」，要的是后面那个）。
    「有效期：三年」这种票面另外还印「发证时间」时，标签与那个日期之间会先出现「三年」，
    那不是到期日 —— 跳过，否则会把发证日期当成到期日、把还没过期的证书误判成「已过期」。
    """
    m = _EXPIRE_LABEL.search(text or "")
    if not m:
        return None
    t = text or ""
    hits = []
    for pos, dt in _norm_dates(t, m.end()):
        if pos - m.end() > 20:
            break
        if re.search(r"三年|叁年|3\s*年", t[m.end():pos]):
            continue
        hits.append(dt)
    return hits[-1] if hits else None


def issue_date(text):
    """证书上的「发证时间 / 发证日期」。"""
    return _date_after(text, _ISSUE_LABEL)


def all_dates(text):
    seen = []
    for _pos, dt in _norm_dates(text or ""):
        if dt not in seen:
            seen.append(dt)
    return seen


def cert_names(text):
    """材料上写明的企业名（「企业名称：XXX」那一行），给人看用。"""
    out = []
    for m in _NAME_LABEL.finditer(text or ""):
        tail = (text or "")[m.end():m.end() + 70]
        cand = re.split(r"[\n\r]", tail, 1)[0]
        cand = re.sub(r"[\s\u3000]+", "", cand)
        cand = re.sub(r"^(?:名称|企业|单位)[：:]*", "", cand)
        cand = re.sub(r"(?:证书编号|发证时间|发证日期|批准机关|有效期).*$", "", cand)
        if 4 <= len(cand) <= 40 and cand.endswith(_NAME_TAIL):
            if cand not in out:
                out.append(cand)
    return out


def _name_positions(norm_text, names):
    out = {}
    for nm in names:
        if nm and nm not in out:
            pos, start = [], 0
            while True:
                i = norm_text.find(nm, start)
                if i < 0:
                    break
                pos.append(i)
                start = i + 1
            out[nm] = pos
    return out


def name_number_pairs(norm_text, names, gap=26):
    """本企业名与证书编号挨在一起出现的所有 (企业名, 编号)。

    备案名单的行就是「企业名 + 编号」，折掉标点后两者相邻，所以取编号前后各 gap
    个字符当窗口即可；窗口里有本企业名，就算配上了。
    """
    pairs = []
    npos = _name_positions(norm_text, names)
    for m in _GR.finditer(norm_text):
        lo, hi = max(0, m.start() - gap), m.end() + gap
        for nm, poss in npos.items():
            if any(lo <= p < hi for p in poss):
                pairs.append([nm, m.group(0)])
                break
    return pairs


def tolerant_name(raw_text, names):
    """申报名不在这份材料里时，按 identity 的口径看是不是 OCR 变体。

    真实样本：湖北矗鑫建设有限公司 的证书被 OCR 成「湖北赢鑫建设有限公司」，
    与 identity 的 MATCHED_OCR 同口径（相似度 ≥ 0.80 视为同一主体），
    不能因为字面不同就报「对不上」。
    """
    for cand in identity.find_names(raw_text or ""):
        v = normalize(cand)
        if not v:
            continue
        for nm in names:
            if identity.name_similarity(nm, v) >= 0.80:
                return cand
    return None


def looks_like_name_list(norm_text):
    """这一页是不是「备案名单 / 公告」类（列着「企业名 + 证书编号」的表）。"""
    n = norm_text or ""
    return (any(k in n for k in _LIST_KW)
            or ("序号" in n and "企业名称" in n))


def looks_like_certificate(norm_text):
    """这一页是不是《高新技术企业证书》本身（而不是备案公告/名单页）。

    OCR 常把证书标题读成「高新技术企业」而漏掉「证书」二字（真实样本：柏仁 第17页、
    策马 第16页），若只认字面标题，会把真证书当成公告/名单页，跳过第 21 条
    「材料上没印有效期 -> 转人工」。证书页的形态是：整页只出现一个证书编号、
    且带「证书编号 / 证书号」栏；备案公告/名单页整页是一串「企业名 + 编号」，
    不会只有一个编号。

    例外：备案名单**只截到一行**时，整页也只有一个编号 + 一个「证书编号」表头，
    形态与证书页一模一样（真实样本：东峻工贸 第23页）。所以先认「名单 / 公告」字样：
    只要带备案名单/公告字样、或表头是「序号 + 企业名称」，一律不算证书页。
    """
    n = norm_text or ""
    if CERT_TITLE in n:
        return True
    if looks_like_name_list(n):
        return False
    grs = _GR.findall(n)
    return len(grs) == 1 and bool(re.search(r"证书编号|证书号", n))


def certify(text, declared_names=(), anchor_names=(), ev_form="", base_date=None):
    """给一份高企佐证做形式认定，返回一个纯事实字典（不判资格成立与否）。

    键：
      form              certificate / notice（notice = 公告/名单类页面）
      has_certificate   材料里有没有《高新技术企业证书》这张纸
      notice_like       是否按「公告/名单」看待（证书类不受「须带编号」约束）
      gr_numbers        材料里出现的所有证书编号
      paired            本企业名挨着编号出现的 [(企业名, 编号), ...]
      cert_names        材料上写明的企业名（给人看）
      name_matched      申报名是否出现在这份佐证里（None = 没法判）
      validity          valid / expired / unknown
      expiry / expiry_source   有效期截止日 + 来源（printed = 票面印的到期日；
                               issue_date = 按发证日期 + 3 年推算；none = 无到期日也读不到发证日期）
      issue_date        发证日期
      invalid           是否判「该佐证无效」（会挡住放行）
      manual            是否建议转人工
      issues            建议写进交接包的原因码
      note              给人看的一句话
    """
    base = base_date or date.today()
    names = []
    for nm in list(declared_names or []) + list(anchor_names or []):
        v = normalize(nm or "")
        if v and v not in names:
            names.append(v)

    raw = text or ""
    n = normalize(raw)
    out = {
        "form": "notice" if ev_form == "notice" else "certificate",
        "has_certificate": False,
        "notice_like": False,
        "gr_numbers": [],
        "paired": [],
        "cert_names": cert_names(raw),
        "name_matched": None,
        "validity": "unknown",
        "expiry": None,
        "expiry_source": None,
        "issue_date": None,
        "invalid": False,
        "manual": False,
        "issues": [],
        "note": None,
        "checked_on": base.isoformat(),
    }
    notes = []

    if not n.strip():
        out["manual"] = True
        out["note"] = "这份高企佐证没有可读文字，读不出证书编号和有效期 → 转人工"
        return out

    out["gr_numbers"] = [m.group(0) for m in _GR.finditer(n)]
    out["has_certificate"] = looks_like_certificate(n)   # 漏掉「证书」二字的证书页也算证书页
    out["paired"] = name_number_pairs(n, names)
    # 「公告/名单类」：写明是公告/名单的页面，或没有证书但通篇是「企业名+证书编号」的名单
    # （真实样本：楚检科交的是备案名单的一小段截图，没有表头，但编号和名字都在）
    notice_like = (out["form"] == "notice") or bool(out["gr_numbers"])
    out["notice_like"] = notice_like

    # ---- 规则 2：企业名称对应 ----
    if names:
        out["name_matched"] = any(nm in n for nm in names)
        if out["name_matched"] is False and tolerant_name(raw, names):
            out["name_matched"] = True          # OCR 变体，与 identity 同口径

    # ---- 规则 3：没有证书、交公告/名单的，必须带证书编号 ----
    if notice_like and not out["has_certificate"]:
        if not out["gr_numbers"]:
            if len(n) >= 30 and ("高新技术企业" in n or "高企" in n):
                out["invalid"] = True
                out["issues"].append("DIRECT_EVIDENCE_INVALID")
                notes.append("交的是备案/公示类页面，整页读不到高企证书编号（GR+12位数字）；"
                             "只有不带编号的备案公示不行，须补交带证书编号的备案公告或证书")
            else:
                out["manual"] = True
                notes.append("这份佐证里读不到「高新技术企业」字样，也没有证书编号 → 转人工")
        elif not out["paired"]:
            out["manual"] = True
            notes.append("页面里有证书编号，但没找到与本企业名相邻的那一条"
                         "（名单很长或识别不清都可能），需人工确认编号是否属于本企业")

    # ---- 规则 1：有效期 ----
    # 2026-10-13 定：票面印了「有效期至」的照用；没印到期日但有「发证日期」的，按法定
    # 「自颁发之日起三年」推算（证书票面通常只写「有效期：三年」，本来就没有到期日，
    # 此前一律转人工导致大量误报）。既没到期日、也没发证日期的才转人工。
    exp = printed_expiry(raw)
    iss = issue_date(raw)
    if exp:
        out["expiry"] = exp.isoformat()
        out["expiry_source"] = "printed"
        out["validity"] = "valid" if exp >= base else "expired"
    elif iss:
        due = _plus_years(iss)
        out["issue_date"] = iss.isoformat()
        out["expiry"] = due.isoformat()
        out["expiry_source"] = "issue_date"    # 发证日期 + 3 年（程序推定，非票面印的）
        out["validity"] = "valid" if due >= base else "expired"
    else:
        out["expiry"] = None
        out["expiry_source"] = "none"          # 无到期日，也读不到发证日期
        out["validity"] = "unknown"

    if out["validity"] == "expired":
        out["manual"] = True
        out["issues"].append("EVIDENCE_EXPIRED")
        if out["expiry_source"] == "issue_date":
            notes.append("证书已过有效期（按发证日期 %s + 3 年，即 %s）；"
                         "请人工/打分端确认资格是否仍成立"
                         % (out["issue_date"], out["expiry"]))
        else:
            notes.append("证书已过有效期（按材料上印的到期日 %s），请人工/打分端确认资格是否仍成立"
                         % out["expiry"])
    # 既没到期日、也没发证日期：公告/名单类页面不据此下结论（名单往往只在表头写发证日期）；
    # 证书类一律转人工。
    elif out["validity"] == "unknown" and (not notice_like or out["has_certificate"]):
        out["manual"] = True
        notes.append("既没印有效期、也读不到发证日期，无法判断是否过期 → 转人工")

    # ---- 名称对不上：转人工，不自动判「主体不符」----
    if out["name_matched"] is False:
        out["manual"] = True
        who = "、".join(out["cert_names"][:2]) or "未见本企业名"
        notes.append("这份佐证上没找到申报企业名（材料上写的是：%s）→ 转人工核对" % who)

    out["note"] = "；".join(notes) if notes else None
    out["issues"] = sorted(set(out["issues"]))
    return out
