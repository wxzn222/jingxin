# -*- coding: utf-8 -*-
"""形式审查规则库：材料类型词典、必备清单、直通条件、字段抽取正则。

整条流水线唯一的“业务口径”来源。调整审核口径只需改本文件，不必动逻辑代码。

【命名口径】材料类型一律使用《接口契约》§1 冻结的 19 个标准名。
内部若识别得更细（如承诺书、企业简介、封面目录、身份证），统一对外归入 other，
并把细分名写进 other_reason，既保住识别精度，又不破坏契约枚举。
"""

import hashlib
import json
import re

from . import paths

ROOT = paths.APP_ROOT
RAW_DIR = paths.RAW_DIR / "data"               # 原始附件包（解包后的散文件）
UNPACKED_DIR = paths.UNPACKED_DIR              # 内层 zip 解包结果
CACHE_DIR = paths.CACHE_DIR
TEXT_CACHE_DIR = paths.TEXT_CACHE_DIR          # 每份材料的逐页文本缓存
OUTPUT_DIR = paths.OUTPUT_DIR
EXCEL_PATH = paths.EXCEL_PATH

# ---------------------------------------------------------------- 材料类型
# 判别原则：内容优先、文件名为辅。score = 正文关键词 + 页首标题带加权 + 文件名弱权重。
# 字段说明：
#   label       中文名（给人看）
#   type        对外材料类型（《接口契约》§1 冻结枚举）
#   other_reason 仅当 type == "other" 时，记录细分名
#   category    base 必备基础 / direct 直通佐证 / finance 财务 / other 其他
#   priority    同分时的排序，数字小者优先
#   keywords    正文关键词及权重（内容判据，主）
#   filename    文件名关键词及权重（弱特征，辅）

MATERIALS = {
    "self_assessment": {
        "label": "自评表",
        "type": "self_assessment",
        "category": "base",
        "priority": 10,
        "keywords": [
            ("创新型中小企业自评表", 14), ("自评表", 10), ("自评时间", 8),
            ("企业基本情况", 6), ("经济效益和经营情况", 6),
            ("湖北省创新型中小企业", 8), ("自评报告", 8), ("所属领域", 4),
            # 自评表后半张表（「六、自评结果」那一页）的栏目词。只认“自评表/自评时间”
            # 这几个词时，这一页会被误判成别的材料：真实样本 湖北东峻工贸 第4页页首是
            # 表格行标题“近3年是否获得国家级、省级科技奖励”，被切成“科技奖励佐证”，
            # 连带自评表只剩 1-3 页。实测这 9 个词在 237 个 PDF 中共出现 63 页，
            # 全部落在自评表上，无一例外。
            ("六、自评结果", 16), ("自评结果", 10), ("直通条件", 12),
            ("评分结果", 12), ("真实性声明", 12), ("企业公章", 8),
            ("创新能力指标", 8), ("成长性指标", 8), ("专业化指标", 8),
        ],
        "filename": [("自评", 8)],
    },
    "business_license": {
        "label": "营业执照",
        "type": "business_license",
        "category": "base",
        "priority": 12,
        "keywords": [
            ("营业执照", 14), ("统一社会信用代码", 10), ("经营范围", 7),
            ("法定代表人", 6), ("注册资本", 6), ("市场监督管理局", 6),
            ("登记机关", 5), ("营业期限", 5), ("住所", 5),
        ],
        "filename": [("营业执照", 10), ("执照", 5)],
    },
    "social_security": {
        "label": "社保证明",
        "type": "social_security",
        "category": "base",
        "priority": 12,
        "keywords": [
            ("社会保险参保证明", 14), ("参保证明", 10), ("单位专用", 8),
            ("缴费人数", 7), ("参保人数", 7), ("参保险种", 6),
            ("单位编号", 6), ("社会保险", 6), ("社保", 5),
        ],
        "filename": [("社保", 10), ("参保", 8)],
    },
    "credit_report": {
        "label": "信用报告",
        "type": "credit_report",
        "category": "base",
        "priority": 12,
        "keywords": [
            ("信用中国", 14), ("公共信用信息报告", 12), ("信用信息报告", 10),
            ("信用报告", 10), ("失信被执行人", 6), ("行政处罚", 5),
        ],
        "filename": [("信用", 10)],
    },
    "product_description": {
        "label": "主导产品说明",
        "type": "product_description",
        "category": "base",
        "priority": 8,
        "keywords": [
            ("主营业务及主导产品", 14), ("主营业务及主导", 12), ("主导情况说明", 12),
            ("企业主营业务", 8), ("主营产品", 8),
            ("主营业务", 6), ("主导产品", 6), ("主要经营", 6),
            ("情况说明", 4), ("经营范围", 4),
            # 「XX公司及产品简介」「产品简介」是最常见的一张纸说明的标题。
            # 实测 295 份认字缓存里只在这一类页面上出现（真实样本：报刊编辑 第16页）。
            ("产品简介", 14),
        ],
        "filename": [("主导产品", 10), ("产品说明", 8), ("主营业务", 6), ("情况说明", 6)],
    },
    # ---- 直通条件佐证 ----
    "award_certificate": {
        "label": "科技奖励佐证",
        "type": "award_certificate",
        "category": "direct",
        "priority": 10,
        "keywords": [
            ("科学技术奖", 12), ("科技奖励", 12), ("科技进步奖", 12),
            ("技术发明奖", 10), ("自然科学奖", 10), ("发明奖", 8),
            ("获奖证书", 8), ("省人民政府", 5), ("奖金", 4),
            # 证书类页面的通用落款话术（真实样本：报刊编辑 第17页「为表彰…特颁发此证书」）。
            # 实测 295 份认字缓存里只出现在证书页上。
            ("特颁发此证书", 14),
        ],
        "filename": [("奖励", 10), ("获奖", 8)],
    },
    "high_tech_certificate": {
        "label": "高新技术企业证书",
        "type": "high_tech_certificate",
        "category": "direct",
        "priority": 12,
        "keywords": [
            ("高新技术企业证书", 16), ("高新技术企业", 12),
            ("高企", 8), ("GR20", 6), ("认定管理办法", 5),
        ],
        "filename": [("高新", 10), ("高企", 8)],
    },
    "provincial_rd_institution": {
        "label": "省级以上研发机构佐证",
        "type": "provincial_rd_institution",
        "category": "direct",
        "priority": 12,
        "keywords": [
            ("工程技术研究中心", 12), ("企业技术中心", 12),
            ("研发机构", 10), ("重点实验室", 10), ("工程研究中心", 10),
            ("技术创新中心", 8), ("新型研发机构", 8), ("省级", 4), ("国家级", 4),
        ],
        "filename": [("研发机构", 10), ("技术中心", 8), ("实验室", 8)],
    },
    "equity_financing": {
        "label": "股权融资佐证",
        "type": "equity_financing",
        "category": "direct",
        "priority": 12,
        "keywords": [
            ("投资协议", 12), ("增资协议", 12), ("股权融资", 12),
            ("认购协议", 10), ("验资报告", 10), ("投后估值", 8),
            ("股权变更", 8), ("投资款", 8), ("公司章程", 6), ("股东", 5),
        ],
        "filename": [("融资", 10), ("增资", 8), ("验资", 8), ("投资", 8)],
    },
    # ---- 打分材料：只定位、不判分 ----
    "financial_statement": {
        "label": "财务报表",
        "type": "financial_statement",
        "category": "finance",
        "priority": 9,
        "keywords": [
            ("资产负债表", 10), ("利润表", 8), ("现金流量表", 8),
            ("财务报表", 8), ("所有者权益变动表", 6),
        ],
        "filename": [("财务报表", 8), ("资产负债表", 8)],
    },
    "audit_report": {
        "label": "审计报告",
        "type": "audit_report",
        "category": "finance",
        "priority": 10,
        "keywords": [
            ("审计报告", 14), ("会计师事务所", 10), ("审计意见", 8),
            ("无保留意见", 8), ("财务报表附注", 6),
        ],
        "filename": [("审计", 10)],
    },
    "tax_filing_statement": {
        "label": "纳税申报表",
        "type": "tax_filing_statement",
        "category": "finance",
        "priority": 10,
        "keywords": [
            ("企业所得税", 12), ("纳税申报", 12), ("增值税", 8),
            ("研发费用加计扣除", 8), ("申报表", 7), ("纳税调整", 6),
            ("国家税务总局", 6),
        ],
        "filename": [("纳税", 10), ("申报表", 6)],
    },
    "research_expense_evidence": {
        "label": "研发费用佐证",
        "type": "research_expense_evidence",
        "category": "finance",
        "priority": 9,
        "keywords": [
            ("研发费用辅助账", 12), ("研发支出辅助账", 10),
            ("研发费用归集", 10), ("加计扣除优惠明细表", 10),
            ("研发项目立项", 6),
        ],
        "filename": [("研发费用", 8), ("研发支出", 8)],
    },
    "intellectual_property_evidence": {
        "label": "知识产权佐证",
        "type": "intellectual_property_evidence",
        "category": "finance",
        "priority": 8,
        "keywords": [
            ("发明专利", 10), ("实用新型专利", 10), ("专利证书", 10),
            ("软件著作权", 10), ("外观设计专利", 8),
            ("集成电路布图设计", 8), ("植物新品种", 8), ("知识产权", 6),
            # 清单型佐证（企业最常交的就是「软著明细」「专利清单」）：
            # 这类表格正文只有专利号/登记号/专利权人，一个证书名都没有，
            # 旧词表只能靠文件名拿 3.6 分，低于 12 分门槛就被丢掉。
            ("专利号", 8), ("申请号", 8), ("登记号", 8), ("专利类型", 8),
            ("取得方式", 6), ("发明名称", 6), ("专利权人", 6),
            ("软著", 8), ("商标", 8), ("实用新型", 6), ("外观设计", 6),
            ("布图设计", 6),
        ],
        "filename": [("专利", 8), ("知识产权", 8), ("软著", 8), ("商标", 8)],
    },
    # 以下三类：契约 §1【N7】已标注“待打分端补充判定要点”，暂不设关键词，
    # 以免用猜测的规则把材料误塞进去。补充后在此填 keywords 即可生效。
    "innovation_achievement_evidence": {
        "label": "创新成果佐证", "type": "innovation_achievement_evidence",
        "category": "finance", "priority": 8, "keywords": [], "filename": [],
    },
    "growth_evidence": {
        "label": "成长性佐证", "type": "growth_evidence",
        "category": "finance", "priority": 8, "keywords": [], "filename": [],
    },
    "specialization_evidence": {
        "label": "专业化佐证", "type": "specialization_evidence",
        "category": "finance", "priority": 8, "keywords": [], "filename": [],
    },
    # ---- 归入 other 的细分类型：识别更细，对外统一报 other ----
    "commitment": {
        "label": "承诺书", "type": "other", "other_reason": "承诺书",
        "category": "other", "priority": 8,
        "keywords": [("承诺书", 14), ("本单位承诺", 10), ("真实性承诺", 10)],
        "filename": [("承诺书", 10)],
    },
    "company_profile": {
        "label": "企业简介", "type": "other", "other_reason": "企业简介",
        "category": "other", "priority": 3,
        "keywords": [("企业简介", 8), ("公司简介", 8), ("企业概况", 6)],
        "filename": [],
    },
    "id_card": {
        "label": "身份证明", "type": "other", "other_reason": "法定代表人身证",
        "category": "other", "priority": 5,
        "keywords": [("居民身份证", 12), ("身份号码", 8)],
        "filename": [("身份证", 10), ("法人身份", 10)],
    },
    "cover_toc": {
        "label": "封面/目录", "type": "other", "other_reason": "封面或目录",
        "category": "other", "priority": 1,
        "keywords": [("目录", 6), ("申报材料", 5)],
        "filename": [],
    },
}

# 兜底类型：任何判不出来或读不出来的，落到这里
FALLBACK_OTHER = {"type": "other", "label": "其他"}
FALLBACK_UNREADABLE = {"type": "unreadable", "label": "无法识别"}

# 必备基础材料（六件套），顺序即结论单展示顺序
BASE_REQUIRED = [
    ("self_assessment", "自评表"),
    ("business_license", "营业执照"),
    ("social_security", "社保证明"),
    ("credit_report", "信用报告"),
    ("product_description", "主导产品说明"),
    # 第 6 项（2026-10-14）：审计报告。
    # 未提供审计报告时，企业若另有够份量的《财务报表》或《纳税申报表》，
    # 视为以之替代年度审计报告 —— 放行但转人工复核；两者都没有才按缺件退回（见 review.py）。
    ("audit_report", "审计报告"),
]

# “未提供审计报告”时可以顶替它的财务材料
AUDIT_SUBSTITUTES = ("financial_statement", "tax_filing_statement")
# 替代件门槛（2026-10-14 定）：至少 2 页，或整段靠页首标题认出来的单页件。
# 目的：别把信用报告正文里一条“增值税专用发票最高开票限额”之类的记录
# 误当成《纳税申报表》，从而把本该退回的企业放进放行。
AUDIT_SUB_MIN_PAGES = 2

# 直通条件 → 需额外提供的佐证材料（条件名取自契约 §2，与材料名刻意不同）
DIRECT_CONDITIONS = {
    "tech_award": {
        "label": "获得科技奖励",
        "evidence": [("award_certificate", "科技奖励证书/文件")],
        "excel_rule": "国家级或省级科技奖励为“是”",
    },
    "high_tech_enterprise": {
        "label": "高新技术企业资质",
        "evidence": [("high_tech_certificate", "高新技术企业证书")],
        "excel_rule": "荣誉情况含“高新技术企业”",
    },
    "provincial_rd_institution": {
        "label": "省级以上研发机构",
        "evidence": [("provincial_rd_institution", "研发机构认定文件")],
        "excel_rule": "省部级以上研发机构为“是”",
    },
    "equity_financing": {
        "label": "合格机构股权融资",
        "evidence": [("equity_financing", "投资协议/增资/验资等佐证")],
        "excel_rule": "近三年新增股权融资轮次>0",
    },
}

# 非直通企业要求知识产权佐证；旧原因码保留供历史交接数据兼容。
ISSUE_IP_NOT_FOUND = "INTELLECTUAL_PROPERTY_NOT_FOUND"
# 名单 Excel 提供填报条件，审查结合实际附件判断直通；缺名单仍须补齐。
ISSUE_ROSTER_MISSING = "ROSTER_MISSING"

# C8-a：Excel 声明了直通，但一项合格佐证都没有 → 原件复核后退回。
# 这段口径同时用于结论单、网页汇总、Excel 和看板，避免四处各写一套。
C8A_NOTE = (
    "直通申报佐证尚未确认，保留直通申报身份。请复核直通材料的有效期、企业主体及对应条件；"
    "仍有疑点交人工确认。未经确认不进入非直通评分流程。"
)

# 清单型知识产权佐证的判据词（正文里出现两个以上 + 带编号，就当清单页）。
IP_LEDGER_HINTS = ("专利号", "申请号", "登记号", "专利类型", "取得方式",
                   "发明名称", "专利权人", "软著名称", "登记日期", "申请日")

# 非标材料：未纳入标准清单，形式审查只做识别与标记，交打分端专项处理
NONSTANDARD = {
    "tax_filing_statement": "以纳税申报表替代年度审计报告证明营收/利润/研发费用",
    "financial_statement": "以企业自制财务报表替代审计报告",
}

# ---------------------------------------------------------------- 字段抽取
FIELD_PATTERNS = {
    "统一社会信用代码": r"统一社会信用代码[：:\s]*([0-9A-HJ-NPQRTUWXY]{15,20})",
    "公司名称": r"(?:单位名称|企业名称)[：:\s]*([\u4e00-\u9fa5A-Za-z0-9（）()·\-]{4,40})",
    "参保人数": r"(?:缴费总人数|参保人数|缴费人数)[：:\s]*(\d{1,6})",
    "信用报告日期": r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日",
    "自评时间": r"自评时间[：:\s]*([0-9]{4}[-年][0-9]{1,2}[-月]?[0-9]{0,2}日?)",
}

# 格式规范性检查项：只产出提示与人工复核项，不直接判不合格
# 2026-11-01 定：营业执照只核「名称」，统一社会信用代码不再作为核验项；
# 自评表只看交没交 + 盖章，勾选栏/自评时间等正文内容一律不看。
FORMAT_CHECKS = {
    "social_security": [("参保人数", "社保证明须载明参保/缴费人数")],
    "credit_report": [("信用报告日期", "信用报告须载明出具日期")],
}

# 高企证书有效期比对的基准日（2026-10-16 定）：默认留空 = 按「运行智能体的当天」判。
# 若某轮申报要求按「申报截止日仍然有效」判，在这里填日期即可（填了就不再用运行当天）。
# 真实样本：艾欧创想的高企证书 2026-10-16 到期 —— 按运行当天(10-16)算在有效期内；
# 按截止日 10-23 算则已过期。
HIGH_TECH_REF_DATE = ""

# 单份材料的最低可信分，低于该分标记为“疑似”
MIN_MATERIAL_SCORE = 12

# 页眉/标题带高度比例：仅此区域内的标题可触发分段
TITLE_BAND_RATIO = 0.30


RULE_FILE = paths.WORK_DIR / "审查规则.json"


def _pairs(value, name):
    if not isinstance(value, list) or any(
        not isinstance(item, list) or len(item) != 2
        or not isinstance(item[0], str) or not item[0].strip()
        or type(item[1]) is not int or item[1] < 0 or item[1] > 100
        for item in value
    ):
        raise ValueError(f"{name} 必须是 [关键词, 0-100整数权重] 的列表")
    return [tuple(item) for item in value]


def _load_external():
    global C8A_NOTE, HIGH_TECH_REF_DATE, MIN_MATERIAL_SCORE, TITLE_BAND_RATIO
    if not RULE_FILE.is_file():
        return "embedded"
    try:
        data = json.loads(RULE_FILE.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("schema_version 必须为 1")
        if set(data) - {"schema_version", "materials", "required_materials", "direct_evidence", "audit_substitutes", "policy", "notices", "prompts"}:
            raise ValueError("存在未知的顶层字段")
        material_changes = data.get("materials", {})
        if not isinstance(material_changes, dict):
            raise ValueError("materials 必须是对象")
        for mid, changes in material_changes.items():
            if mid not in MATERIALS:
                raise ValueError(f"未知材料类型：{mid}")
            if not isinstance(changes, dict) or set(changes) - {"keywords", "filename"}:
                raise ValueError(f"{mid} 只允许修改 keywords、filename")
            for key, value in changes.items():
                MATERIALS[mid][key] = _pairs(value, f"{mid}.{key}")
        if "required_materials" in data:
            required = data["required_materials"]
            if (not isinstance(required, list) or not required or len(set(required)) != len(required)
                    or any(mid not in MATERIALS or MATERIALS[mid]["category"] not in ("base", "finance") for mid in required)):
                raise ValueError("required_materials 含无效或重复的材料类型")
            BASE_REQUIRED[:] = [(mid, MATERIALS[mid]["label"]) for mid in required]
        if "direct_evidence" in data:
            mapping = data["direct_evidence"]
            if not isinstance(mapping, dict) or set(mapping) != set(DIRECT_CONDITIONS):
                raise ValueError("direct_evidence 必须包含全部直通条件")
            for condition, evidence in mapping.items():
                if (not isinstance(evidence, list) or not evidence
                        or any(not isinstance(item, list) or len(item) != 2
                                   or not isinstance(item[0], str) or item[0] not in MATERIALS
                                   or MATERIALS[item[0]]["category"] != "direct"
                                   or not isinstance(item[1], str) or not item[1].strip()
                                   for item in evidence)
                        or len({item[0] for item in evidence}) != len(evidence)):
                    raise ValueError(f"{condition} 的佐证材料无效")
                DIRECT_CONDITIONS[condition]["evidence"] = [tuple(item) for item in evidence]
        if "audit_substitutes" in data:
            ids = data["audit_substitutes"]
            if (not isinstance(ids, list) or not ids or len(set(ids)) != len(ids)
                    or any(mid not in MATERIALS or MATERIALS[mid]["category"] != "finance" for mid in ids)):
                raise ValueError("audit_substitutes 含无效或重复的材料类型")
            globals()["AUDIT_SUBSTITUTES"] = tuple(ids)
        policy = data.get("policy", {})
        if not isinstance(policy, dict) or set(policy) - {
            "audit_sub_min_pages", "min_material_score", "title_band_ratio", "high_tech_ref_date"
        }:
            raise ValueError("policy 含未知字段")
        if "audit_sub_min_pages" in policy:
            value = policy["audit_sub_min_pages"]
            if type(value) is not int or not 1 <= value <= 20:
                raise ValueError("audit_sub_min_pages 必须是 1-20 的整数")
            globals()["AUDIT_SUB_MIN_PAGES"] = value
        if "min_material_score" in policy:
            value = policy["min_material_score"]
            if type(value) is not int or not 1 <= value <= 100:
                raise ValueError("min_material_score 必须是 1-100 的整数")
            MIN_MATERIAL_SCORE = value
        if "title_band_ratio" in policy:
            value = policy["title_band_ratio"]
            if type(value) not in (float, int) or not 0.05 <= value <= 0.8:
                raise ValueError("title_band_ratio 必须在 0.05-0.8 之间")
            TITLE_BAND_RATIO = float(value)
        if "high_tech_ref_date" in policy:
            value = policy["high_tech_ref_date"]
            if not isinstance(value, str) or (value and not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", value)):
                raise ValueError("high_tech_ref_date 必须为空或 YYYY-MM-DD")
            HIGH_TECH_REF_DATE = value
        notices = data.get("notices", {})
        if not isinstance(notices, dict) or set(notices) - {"c8a", "nonstandard"}:
            raise ValueError("notices 含未知字段")
        if "c8a" in notices:
            if not isinstance(notices["c8a"], str) or not notices["c8a"].strip():
                raise ValueError("c8a 提示不能为空")
            C8A_NOTE = notices["c8a"]
        if "nonstandard" in notices:
            value = notices["nonstandard"]
            if not isinstance(value, dict) or set(value) - set(NONSTANDARD):
                raise ValueError("nonstandard 含未知材料类型")
            if any(not isinstance(v, str) or not v.strip() for v in value.values()):
                raise ValueError("nonstandard 提示不能为空")
            NONSTANDARD.update(value)
        prompts = data.get("prompts", {})
        if not isinstance(prompts, dict) or set(prompts) - {"seal", "return_review"}:
            raise ValueError("prompts 含未知字段")
        if any(not isinstance(v, str) or not v.strip() for v in prompts.values()):
            raise ValueError("复核提示不能为空")
        if "seal" in prompts and (not isinstance(prompts["seal"], str) or not prompts["seal"].strip()):
            raise ValueError("seal 提示不能为空")
        return hashlib.sha256(RULE_FILE.read_bytes()).hexdigest()[:12]
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(f"外置审查规则无效：{RULE_FILE}：{exc}") from exc


_RULE_DIGEST = _load_external()


def rule_digest():
    return _RULE_DIGEST


def prompt(name):
    if _RULE_DIGEST == "embedded":
        return None
    data = json.loads(RULE_FILE.read_text(encoding="utf-8-sig"))
    return (data.get("prompts") or {}).get(name)


def contract_type(mid: str) -> str:
    """把内部材料 id 映射为《接口契约》冻结的对外枚举名。"""
    spec = MATERIALS.get(mid)
    return spec["type"] if spec else "other"


def other_reason(mid: str) -> str | None:
    """当对外类型为 other 时，给出细分名，写进 other_reason。"""
    spec = MATERIALS.get(mid)
    return spec.get("other_reason") if spec else None
