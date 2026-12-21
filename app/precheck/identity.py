# -*- coding: utf-8 -*-
"""企业归属识别：判断一份材料属于哪家企业、能不能算作这家企业的佐证。

锚点策略（2026-11-01 定）：
    以营业执照为锚，**只取企业全名**；
    其余材料抽主体信息向锚点靠；证据不足不下结论，交人工。
    统一社会信用代码不参与归堆、不参与主体判定、不参与置信度——
    只在交接包里留作底稿（打分端备查）。

设计原则（重要）：
    程序**不判真假**，只给形式状态。默认动作是「确认」或「转人工」，
    绝不对存疑材料直接下「主体不符」的结论——误报会把人工复核压垮。
    只有「主体本应唯一的材料」上出现明确的他方主体，才允许判 OTHER_ENTITY。

四类必须防住的误报（均来自真实样本）：
    1. 名单/公布类文件：一份文件列几百家企业，本企业在其中即算匹配
    2. 企业更名/曾用名：新老名称指向同一法人主体
    3. 专利转让：证书上是原权利人，配套有转让/变更证明
    4. 关联企业：字号相同（如“湖北广鼎…”与“武汉广鼎…”）
"""

import difflib
import re
import unicodedata

# ---------------------------------------------------------------- 基础抽取
USCC_RE = re.compile(r"[0-9A-HJ-NPQRTUWXY]{18}")
USCC_CTX_RE = re.compile(r"统一社会信用代码[：:\s]*([0-9A-HJ-NPQRTUWXY]{18})")

NAME_RE = re.compile(r"[\u4e00-\u9fa5（）()]{2,24}(?:有限公司|有限责任公司|股份有限公司)")
NAME_CTX_RE = re.compile(
    r"(?:企\s*业\s*名\s*称|单\s*位\s*名\s*称|公\s*司\s*名\s*称|名\s*称)\s*[：:]?\s*"
    r"([\u4e00-\u9fa5A-Za-z0-9（）()·\-]{4,40})"
)
NAME_TAIL = ("有限公司", "有限责任公司", "股份有限公司", "公司", "中心", "研究院", "学院", "院", "厂", "所", "集团")

AUX_FIELDS = {
    "法定代表人": re.compile(r"法定代表人[：:\s]*([\u4e00-\u9fa5]{2,4})"),
    "住所": re.compile(r"住所[：:\s]*([\u4e00-\u9fa5A-Za-z0-9（）()号\-]{6,40})"),
}
ADDR_HINT = re.compile(r"[省市区县路号镇街道村园]")

# 企业更名 / 知识产权转移 的迹象词。
# 必须覆盖登记机关的实际写法：真实样本《登记通知书》写的是
# “变更前企业名称：“大冶纳森德瑞科技有限公司””，旧词表一个都没匹配上，
# 结果这家实为企业更名（且已交变更证明）却被判成“他方主体”退回补正。
ALIAS_HINTS = ("名称变更", "企业名称变更", "变更前企业名称", "变更前名称",
               "变更前单位名称", "原企业名称", "原名称", "原单位名称", "曾用名",
               "更名", "迁址变更", "名称核准变更", "变更登记通知书")

# 《名称变更登记通知书》里的旧名写法
OLD_NAME_RE = re.compile(
    r"(?:变更前(?:企业|单位)?名称|原(?:企业|单位)?名称|曾用名)\s*[：:]?\s*[“\"'（(]?"
    r"([\u4e00-\u9fa5（）()]{2,24}(?:有限公司|有限责任公司|股份有限公司))"
)
TRANSFER_HINTS = ("著录项目变更", "专利权转移", "著录事项变更", "权利转移", "转让合同",
                  "变更手续合格通知书", "手续合格通知书", "专利申请权转让")

# 行政区划前缀，用于取“字号”
ADMIN_PREFIX = (
    "中国", "北京", "天津", "上海", "重庆", "内蒙古", "广西", "西藏", "宁夏", "新疆",
    "河北", "山西", "辽宁", "吉林", "黑龙江", "江苏", "浙江", "安徽", "福建", "江西",
    "山东", "河南", "湖北", "湖南", "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海",
    "武汉", "黄石", "十堰", "宜昌", "襄阳", "鄂州", "荆门", "孝感", "荆州", "黄冈",
    "咸宁", "随州", "恩施", "仙桃", "潜江", "天门", "神农架",
    "大冶", "老河口", "枣阳", "宜城", "钟祥", "汉川", "应城", "安陆", "广水",
    "麻城", "武穴", "赤壁", "石首", "洪湖", "松滋", "当阳", "枝江", "宜都", "丹江口", "利川",
    "深圳", "广州", "杭州", "南京", "苏州", "成都", "西安", "长沙", "郑州", "合肥",
    "南昌", "福州", "厦门", "青岛", "大连", "宁波", "无锡", "佛山", "东莞",
)

_WS = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    if not name:
        return ""
    s = unicodedata.normalize("NFKC", name)
    s = _WS.sub("", s)
    return s.replace("（", "(").replace("）", ")")


def squash(text: str) -> str:
    return _WS.sub("", unicodedata.normalize("NFKC", text or ""))


def brand_of(name: str) -> str:
    """取“字号”（去掉行政区划前缀后的前两字）——用于识别关联企业/更名。"""
    n = normalize_name(name)
    for p in sorted(ADMIN_PREFIX, key=len, reverse=True):
        if n.startswith(p):
            n = n[len(p):]
            break
    n = n.lstrip("省市区县")
    return n[:2]


ORG_TAIL = ("股份有限公司", "有限责任公司", "有限公司", "公司")


def core_brand(name: str) -> str:
    """去掉行政区划前缀与组织形式后缀后的“字号+行业”串。

    与 brand_of 的区别：brand_of 只取前两字，“大冶纳森德瑞”与“武汉森德瑞”的
    前两字（纳森 / 森德）不同，认不出是同一家；core_brand 保留整个字号串，
    才能用“后缀包含”判同族（森德瑞科技 ⊂ 纳森德瑞科技）。
    """
    n = normalize_name(name)
    for p in sorted(ADMIN_PREFIX, key=len, reverse=True):
        if n.startswith(p):
            n = n[len(p):]
            break
    n = n.lstrip("省市区县")
    for tail in ORG_TAIL:
        if n.endswith(tail):
            n = n[: -len(tail)]
            break
    return n


def same_brand_family(a: str, b: str, min_common: int = 3) -> bool:
    """两个企业名是否同族（同一字号）。

    判据：① 字号前两字相同；或 ② 一个的核心字号是另一个的后缀且不短于 3 字
    （真实样本：武汉森德瑞科技 / 大冶纳森德瑞科技）。
    只用来产生“疑似更名/关联”候选，是否采信还要看包里有没有更名证明。
    """
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return False
    if brand_of(na) == brand_of(nb):
        return True
    ca, cb = core_brand(na), core_brand(nb)
    if not ca or not cb:
        return False
    short, longer = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
    return len(short) >= min_common and longer.endswith(short)


def changed_from_names(text: str) -> list:
    """从《名称变更登记通知书》一类文件里抽出“变更前名称”。"""
    return [m.group(1) for m in OLD_NAME_RE.finditer(text or "")]


# 像企业名的结尾（与 ingest.looks_like_company 保持同一口径，但放在这里，
# 避免 review 反过来 import ingest 造成循环依赖）。
COMPANY_TAILS = ("公司", "中心", "研究院", "研究所", "设计院", "学院", "医院",
                 "学校", "集团", "厂", "合作社", "事务所", "工作室", "协会", "商会")
JUNK_CLUSTER_NAMES = {"data", "材料", "申报材料", "附件", "其他附件", "扫描件",
                      "文档", "汇总", "全部材料", "新建文件夹", "测试", "测试1",
                      "测试2", "测试3", "123", "111", "abc"}


def looks_like_company_name(name: str) -> bool:
    """这个名字像不像一家企业的全名。兜底名（测试2 / data）一律 False。"""
    n = (name or "").strip()
    if len(n) < 4:
        return False
    if n.lower() in JUNK_CLUSTER_NAMES:
        return False
    if n.isdigit():
        return False
    return n.endswith(COMPANY_TAILS)


def name_similarity(a: str, b: str) -> float:
    """两个企业名归一化后的相似度，用于识别 OCR 变体。"""
    return difflib.SequenceMatcher(None, normalize_name(a), normalize_name(b)).ratio()


def is_enterprise_uscc(code: str) -> bool:
    """是否是“企业”统一社会信用代码。

    企业码以 9 开头（91 企业 / 92 个体 / 93 农合）；18 位纯数字是身份证号，
    1/5/Y 开头是机关事业单位。真实样本里社保表整页员工身份证号、审计报告里
    税务机关代码，都被旧版误当成“他方企业主体”，必须排除。
    """
    return bool(code) and code[0] == "9" and not code.isdigit()


def find_uscc(text: str):
    return [c for c in dict.fromkeys(USCC_RE.findall(text or "")) if is_enterprise_uscc(c)]


def find_uscc_labeled(text: str):
    return [c for c in dict.fromkeys(USCC_CTX_RE.findall(text or "")) if is_enterprise_uscc(c)]


LABEL_JUNK = re.compile(r"^[名称简称企业单位公司型类]{1,2}(?=[\u4e00-\u9fa5（）()]{2})")

# 明显不是企业名的碎片（真实样本：营业执照“企业类型：其他有限责任公司”被抽成“型其他有限责任公司”）
JUNK_NAME_RE = re.compile(r"^(?:其他|类型|企业类型|公司类型|登记类型|注册类型|备注)")


def clean_name(n: str) -> str:
    """去掉粘连在名字前面的字段标签残字，如“称湖北楚检科科技有限公司”。"""
    n = (n or "").strip().strip("：:")
    for _ in range(2):
        stripped = LABEL_JUNK.sub("", n, count=1)
        if stripped == n:
            break
        n = stripped
    return n


CORE_STRIP_RE = re.compile(r"(有限责任公司|股份有限公司|有限公司)$")


def find_names(text: str):
    ctx = list(NAME_CTX_RE.findall(text or ""))
    flat = NAME_RE.findall(text or "")
    ctx_norm = {normalize_name(clean_name(c)) for c in ctx}
    seen, res = set(), []
    for raw in ctx + flat:
        n = clean_name(raw)
        if not n.endswith(NAME_TAIL):
            continue
        if JUNK_NAME_RE.match(n):
            continue
        if normalize_name(n) not in ctx_norm:
            # 无“名称：”标签的裸匹配要更严：OCR 常把“深圳市前海商务秘书有限公司”
            # 读成“市前海商务秘书有限公司”、把“（襄）有限公司”当企业名。
            core = CORE_STRIP_RE.sub("", n)
            if n.startswith(("（", "(", "-")) or "（" in core or "(" in core:
                continue
            if len(core) < 3:
                continue
        k = normalize_name(n)
        if k and k not in seen:
            seen.add(k)
            res.append(n)
    return res


def find_aux(text: str):
    out = {}
    for k, rx in AUX_FIELDS.items():
        m = rx.search(text or "")
        if not m:
            continue
        v = m.group(1).strip()
        if k == "住所" and not ADDR_HINT.search(v):
            continue
        out[k] = v
    return out


def has_transfer_hint(text: str) -> bool:
    t = text or ""
    return any(h in t for h in TRANSFER_HINTS)


def has_alias_hint(text: str) -> bool:
    t = text or ""
    return any(h in t for h in ALIAS_HINTS)


def build_anchor(texts, fallback_name: str = "", license_text: str = "", alias_names=()):
    """建锚点。

    texts 按可信度排序（营业执照在前，其后是信用报告、社保证明、自评表）。
    营业执照的 OCR 版面常被打散，单靠它容易抽错名字，因此：
      - 统一社会信用代码：取第一个带“统一社会信用代码”标签的
      - 企业全名：在所有材料抽出的候选名里，挑与“已知申报企业名”最像的那个
        已知申报企业名来自申报名单，是最可靠的基准。
    """
    if isinstance(texts, str):
        texts = [texts]
    texts = [t for t in (texts or []) if t]

    # 营业执照那一段自己的名字：用于界面展示“执照上的名称”，也是更名判定的基准
    lic_counter = {}
    for n in find_names(license_text or ""):
        lic_counter[n] = lic_counter.get(n, 0) + 1
    # “变更前名称”不是执照现名（真实样本：登记通知书里写着“变更前企业名称：
    # 大冶纳森德瑞科技有限公司”，而执照现名是“武汉森德瑞科技有限公司”），
    # 从执照名候选里剔掉。
    old_norms = {normalize_name(x) for x in changed_from_names(license_text or "")}
    for n in list(lic_counter):
        if normalize_name(n) in old_norms:
            del lic_counter[n]
    license_raw = ""
    if lic_counter:
        fbn = normalize_name(fallback_name)

        def lsim(n):
            return difflib.SequenceMatcher(None, fbn, normalize_name(n)).ratio()

        # 挑与申报名称最像的候选：执照那页 OCR 常把同一个名字打散、打错
        license_raw = max(lic_counter, key=lambda n: (round(lsim(n), 3), lic_counter[n], len(n)))

    uscc = ""
    aux = {}
    counter = {}
    for t in texts:
        if not uscc:
            labeled = find_uscc_labeled(t)
            if labeled:
                uscc = labeled[0]
            elif find_uscc(t):
                uscc = find_uscc(t)[0]
        if not aux:
            aux = find_aux(t)
        for n in find_names(t):
            counter[n] = counter.get(n, 0) + 1

    name = ""
    if counter:
        fb = normalize_name(fallback_name)
        if fb:
            def sim(n):
                return difflib.SequenceMatcher(None, fb, normalize_name(n)).ratio()
            best = max(counter, key=lambda n: (sim(n), counter[n], len(n)))
            name = best if sim(best) >= 0.80 else fallback_name
        else:
            name = max(counter, key=lambda n: (counter[n], len(n)))
    if not name:
        name = fallback_name

    # “执照上的名称”回显。执照那页 OCR 常把同一个名字打错（真实样本：
    # 东风模具冲压 → 执照被读成东风职具冷压）。只有当包里已有更名/变更证明、
    # 且执照名正是那份证明指向的另一个名称时，才如实回显执照名（真更名）；
    # 否则按申报名称回显，避免证据页出现一看就像乱码的企业名。
    decl_norm = normalize_name(fallback_name)
    confirmed_norms = {normalize_name(n) for n in (alias_names or [])}
    license_name = ""
    if license_raw:
        raw_norm = normalize_name(license_raw)
        if raw_norm != decl_norm and raw_norm in confirmed_norms:
            license_name = license_raw
        else:
            license_name = fallback_name or license_raw

    aliases = {}
    for n in (alias_names or []):
        nn = normalize_name(n)
        if nn and nn != normalize_name(name):
            aliases[nn] = n

    return {
        "name": name,
        "name_norm": normalize_name(name),
        "brand": brand_of(name),
        "uscc": uscc,
        "aux": aux,
        "from_license": bool(license_name),
        "license_name": license_name,
        "aliases": aliases,
        "candidates": counter,
    }


# ---------------------------------------------------------------- 判定
# 主体本应唯一的材料：上面出现他方主体，才算真“不符”
UNIQUE_SUBJECT_KINDS = {
    "business_license", "social_security",
    "audit_report", "tax_filing_statement", "self_assessment",
}
# 天然可能带他方名字的材料：名单、证书、报表等，一律不判“不符”
OTHER_NAME_OK_KINDS = {
    # 这些材料天然会写到别的企业名：信用报告含股东/关联方/历史名称，
    # 证书含原权利人，知识产权含转让方——一律只做“待人工确认”，不判冲突。
    "credit_report", "intellectual_property_evidence", "award_certificate",
    "high_tech_certificate", "provincial_rd_institution",
    "financial_statement", "equity_financing", "other", "unreadable", "",
}

# 对外状态
STATUS_LABEL = {
    "MATCHED": "主体一致",
    "MATCHED_BY_LIST": "主体一致（本企业在名单中）",
    "MATCHED_TRANSFERRED": "主体一致（经转让取得）",
    "MATCHED_ALIAS": "主体一致（企业曾用名/更名）",
    "MATCHED_OCR": "主体一致（名称近似，判为 OCR 变体）",
    "POSSIBLE_ALIAS": "疑似关联企业或曾用名 → 转人工",
    "POSSIBLE_TRANSFER": "疑似经转让取得，需核对转让证明 → 转人工",
    "NEEDS_REVIEW": "无法判定主体 → 转人工",
    "OTHER_ENTITY": "确属他方主体 → 不计入，转人工",
}
# 哪些状态算“这份材料能计入该企业”
COUNTABLE = {"MATCHED", "MATCHED_BY_LIST", "MATCHED_TRANSFERRED", "MATCHED_ALIAS", "MATCHED_OCR"}


def judge(anchor: dict, text: str, kind: str = "", package_has_transfer: bool = False,
          package_has_alias: bool = False):
    """判断一段文本能否算作锚点企业的材料。返回 (状态, 置信度, 依据)。

    2026-11-01 定：**只按企业名称判**。统一社会信用代码不再参与判定，
    避免「名字写的是测试2、代码对上了」也判成主体一致（真实事故）。
    """
    body = squash(text)
    a_name = anchor.get("name_norm") or ""
    aliases = anchor.get("aliases") or {}

    if a_name and a_name in body:
        aux = find_aux(text)
        aux_hit = [k for k, v in aux.items() if anchor.get("aux", {}).get(k) == v and v]
        if aux_hit:
            return "MATCHED", 0.90, f"企业全名一致，且{'、'.join(aux_hit)}一致"
        if kind in ("high_tech_certificate", "award_certificate", "provincial_rd_institution"):
            return "MATCHED_BY_LIST", 0.85, "本企业名出现在该文件中（含名单/公布类）"
        return "MATCHED", 0.80, "企业全名一致（无辅助字段佐证）"

    # 更名：申报名称、执照名称、《名称变更登记通知书》里的“变更前名称”指向同一主体。
    # 企业已交变更证明的，直接视为一致（真实样本：大冶纳森德瑞 → 武汉森德瑞）。
    for al_norm, al_raw in aliases.items():
        if al_norm and al_norm in body:
            return "MATCHED_ALIAS", 0.80, f"与申报主体为同一企业（更名/曾用名：{al_raw}）"

    other_names = find_names(text)
    others = [n for n in other_names
              if normalize_name(n) != a_name and normalize_name(n) not in aliases]

    if not others:
        return "NEEDS_REVIEW", 0.0, "材料本身不含主体信息，无法判定归属"

    # OCR 变体：与申报企业名高度相似，视同同一主体（真实样本：东风“职具冷压”= 模具冲压）
    if others:
        best = max(others, key=lambda n: name_similarity(a_name, n))
        sim = name_similarity(a_name, best)
        na, nb = normalize_name(a_name), normalize_name(best)
        short, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
        prefix_same = len(short) >= 6 and longer.startswith(short)
        if (sim >= 0.80 or prefix_same) and best.endswith(NAME_TAIL):
            how = "简称与全称一致" if prefix_same and sim < 0.80 else "OCR 变体"
            return "MATCHED_OCR", 0.70, f"名称与申报企业高度近似，判为同一主体（{how}）：{best}（相似度 {sim:.2f}）"

    # 关联企业 / 曾用名：字号相同
    same_brand = [n for n in others if same_brand_family(a_name, n)]
    if same_brand:
        if has_alias_hint(text) or package_has_alias:
            return "MATCHED_ALIAS", 0.75, f"字号相同，且包内/文中有更名或曾用名迹象：{same_brand[0]}"
        return "POSSIBLE_ALIAS", 0.50, f"字号相同，疑似关联企业或曾用名：{same_brand[0]}"

    # 专利等天然带他方名字的材料
    if kind == "intellectual_property_evidence" or package_has_transfer:
        if package_has_transfer or has_transfer_hint(text):
            who = (others or [""])[0]
            return "MATCHED_TRANSFERRED", 0.75, (
                f"材料上的主体为{who}（可能为原权利人/转出方），"
                f"包内存在与之配套的转让或变更证明 → 视为本企业材料")
        return "POSSIBLE_TRANSFER", 0.50, (f"证书权利人可能为他方（{others[0] if others else '未知'}），"
                                           f"未见转让/变更证明 → 转人工")
    if kind in OTHER_NAME_OK_KINDS:
        who = (others or ["未知"])[0]
        return "NEEDS_REVIEW", 0.30, f"该材料可能天然含他方信息（{who}）→ 转人工"

    # 主体本应唯一的材料
    if kind in UNIQUE_SUBJECT_KINDS:
        who = others[0]
        return "OTHER_ENTITY", 0.0, f"该材料主体应唯一，但出现他方主体：{who}"

    return "NEEDS_REVIEW", 0.20, "证据不足，无法判定归属 → 转人工"
