"""Admit identifiable intellectual-property originals, never company-made inventories."""
import re

from . import identity

RIGHT = re.compile(r'(?:ZL\s*)?\d{8,}\.?\d?\s?[A-Z]?|20\d{2}SR\d{6,}', re.I)
ORIGINAL = ('专利证书', '发明专利证书', '实用新型专利证书', '外观设计专利证书',
            '软件著作权登记证书', '计算机软件著作权登记证书', '商标注册证',
            '集成电路布图设计登记证书', '植物新品种权证书')
OFFICIAL = ('国家知识产权局', '中国版权保护中心', '国家版权局', '商标局',
            '中国商标网', '专利公布公告', '专利检索及分析', '官方查询')
LIST = ('知识产权清单', '专利清单', '软著明细', '知识产权明细', '专利汇总', '知识产权汇总')
OWNER = ('专利权人', '著作权人', '注册人', '权利人', '申请人')


def admissible(text, company_names):
    """Require a particular registered right and enterprise ownership on official proof."""
    body = text or ''
    names = [n for n in company_names if n]
    if not any(identity.normalize_name(n) in identity.normalize_name(body) for n in names):
        return False
    if not RIGHT.search(body) or not any(k in body for k in OWNER):
        return False
    if any(k in body[:100] for k in LIST) and not any(k in body for k in ORIGINAL + OFFICIAL):
        return False
    return any(k in body for k in ORIGINAL + OFFICIAL)
