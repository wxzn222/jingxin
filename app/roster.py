# -*- coding: utf-8 -*-
"""读企业名单（每批必传）。

名单用于材料归堆并提供直通填报信息，审查时还会结合实际附件。每批重新读、
重新写台账；本批没有可用名单时把旧台账清空，绝不沿用上一批的直通申报信息。

能认的表：.xlsx / .xls / .csv。表头在第几行、列怎么排都能自动找。
最常见的两种名单：
  1. 申报系统导出表（列很多，含直通线索列）——如「创新型中小企业导出Excel」
  2. 区里手写的简单名单（只有企业名称一列）
读不出直通线索就只当名单用，不会瞎猜。
"""

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

NAME_HEADERS = ("企业名称", "单位名称", "公司名称", "申报单位", "企业", "名称")
USCC_HEADERS = ("统一社会信用代码", "社会信用代码", "信用代码")

# 直通条件的线索列。mode：
#   flag —— 填了就算（"否"/"0"/空 不算）。用于「是否…」「第几轮」这类列
#   text —— 填的内容里要含关键词
# col_all 必须全部命中，col_any 至少命中一个，col_none 命中就不算这一列
COND_RULES = [
    ("tech_award", {
        "col_all": ("科技奖励",), "col_any": ("国家级", "省级", "是否"), "mode": "flag",
    }),
    # 附件1 认这四类荣誉，导出表第 81 列会把它们写在一起（如
    # 「高新技术企业,知识产权优势企业」）。级别（国家级）要看佐证，不在 Excel 层面认定。
    ("high_tech_enterprise", {
        "col_all": ("荣誉情况",), "col_any": ("具体",), "mode": "text",
        "keywords": ("高新技术企业", "高企", "技术创新示范企业",
                     "知识产权优势企业", "知识产权示范企业"),
        "cond": "高新",
    }),
    ("provincial_rd_institution", {
        "col_all": ("研发机构",), "mode": "flag",
    }),
    ("equity_financing", {
        "col_all": (), "col_any": ("投资第几轮", "投资轮次", "融资轮次", "股权融资", "股权融资轮次"),
        "col_none": ("总额", "实缴", "估值", "占比", "比重"), "mode": "flag",
    }),
]

NO_VALUES = {"否", "无", "×", "x", "n", "no", "false", "/", "-", "", "0", "0.0", "nan", "none", "空"}

# 知识产权自评列（导出表 62-73 列）。只做交叉核对，不当证据：
# 自评填了 N 项、包内却一份佐证都没认出来 → 结论单上提示「自评 N 项、未识别到」。
IP_COL_RULES = [
    ("class1", ("I类知识产权总数", "Ⅰ类知识产权总数")),
    ("class1_high", ("I类高价值知识产权", "Ⅰ类高价值知识产权")),
    ("class1_self", ("自主研发的I类", "自主研发的Ⅰ类")),
    ("invention", ("发明专利",)),
    ("new_plant", ("植物新品种",)),
    ("new_drug", ("国家新药",)),
    ("layout", ("集成电路布图",)),
    ("class2", ("Ⅱ类知识产权总数", "II类知识产权总数")),
    ("software", ("软件著作权",)),
    ("utility", ("实用新型专利",)),
    ("design", ("外观设计",)),
]


# ---------------------------------------------------------------- 读表
def _rows_xls(path: Path):
    import xlrd
    wb = xlrd.open_workbook(str(path))
    sh = wb.sheet_by_index(0)
    return [[str(sh.cell_value(r, c)).strip() for c in range(sh.ncols)] for r in range(sh.nrows)]


def _rows_xlsx(path: Path):
    from openpyxl import load_workbook
    wb = load_workbook(str(path), read_only=True, data_only=True)
    sh = wb.worksheets[0]
    out = []
    for row in sh.iter_rows(values_only=True):
        out.append(["" if v is None else str(v).strip() for v in row])
    wb.close()
    return out


def _rows_csv(path: Path):
    for enc in ("utf-8-sig", "gbk", "utf-8"):
        try:
            with open(path, encoding=enc, newline="") as f:
                return [[(c or "").strip() for c in row] for row in csv.reader(f)]
        except UnicodeDecodeError:
            continue
    raise RuntimeError("CSV 编码认不出来")


def read_rows(path: Path):
    ext = Path(path).suffix.lower()
    if ext == ".xls":
        return _rows_xls(path)
    if ext == ".xlsx":
        return _rows_xlsx(path)
    if ext == ".csv":
        return _rows_csv(path)
    raise RuntimeError(f"不支持的名单格式：{ext}")


def _find_header(rows, limit=8):
    """找表头行与企业名称列。"""
    for r in range(min(limit, len(rows))):
        for c, v in enumerate(rows[r]):
            val = str(v).strip()
            if not val:
                continue
            if val in NAME_HEADERS or (len(val) <= 6 and val.endswith("名称")):
                return r, c
    return 0, 0


def _header_labels(rows, header_row, width):
    """每列的合并表头（主表头 + 子表头拼起来），用于认列。"""
    labels = {}
    for c in range(width):
        parts = []
        for r in range(0, min(header_row + 2, len(rows))):
            if c < len(rows[r]):
                v = str(rows[r][c]).strip()
                if v and v not in parts:
                    parts.append(v)
        labels[c] = " ".join(parts)
    return labels


# ---------------------------------------------------------------- 判值
def _is_no(val: str) -> bool:
    v = str(val or "").strip().lower()
    if v in NO_VALUES:
        return True
    try:
        return float(v) == 0.0
    except ValueError:
        return False


def _cell_hit(rule: dict, val: str) -> bool:
    v = str(val or "").strip()
    if not v:
        return False
    if rule["mode"] == "text":
        return any(k in v for k in rule.get("keywords", ()))
    return not _is_no(v)


def _col_matches(rule: dict, label: str) -> bool:
    if not label:
        return False
    alls = rule.get("col_all") or ()
    if any(k not in label for k in alls):
        return False
    anys = rule.get("col_any") or ()
    if anys and not any(k in label for k in anys):
        return False
    if any(k in label for k in (rule.get("col_none") or ())):
        return False
    return True


# ---------------------------------------------------------------- 对外
def order_companies(names, roster_data):
    """Excel row order, with unmatched companies last in their input order."""
    from precheck.identity import normalize_name
    ranks = {}
    for i, name in enumerate(roster_data.get('companies', {})):
        ranks.setdefault(normalize_name(name), i)
    return sorted(names, key=lambda name: ranks.get(normalize_name(name), len(ranks)))


def read_roster(path) -> dict:
    """读名单 → {"companies": {企业名: {...}}, "has_conditions": bool, "source": ...}。"""
    path = Path(path)
    rows = [r for r in read_rows(path) if any(str(c).strip() for c in r)]
    if not rows:
        raise RuntimeError("名单是空的")
    width = max(len(r) for r in rows)
    header_row, name_col = _find_header(rows)
    labels = _header_labels(rows, header_row, width)
    registration_cols = [c for c, label in enumerate(rows[header_row])
                         if str(label).strip() == '企业注册地']
    registration_col = registration_cols[0] if len(registration_cols) == 1 else None

    uscc_col = next((c for c, lb in labels.items()
                     if c != name_col and any(h in lb for h in USCC_HEADERS)), None)

    cond_cols = {}          # cond_id -> [(列号, 列名)]
    for cond_id, rule in COND_RULES:
        cols = [(c, lb) for c, lb in labels.items() if c != name_col and _col_matches(rule, lb)]
        if cols:
            cond_cols[cond_id] = cols

    # 知识产权数量列：一条规则只认一列，避免「发明专利」把「I类知识产权总数」也吃掉
    ip_cols = {}
    used_cols = set()
    for key, keys in IP_COL_RULES:
        for c, lb in labels.items():
            if c == name_col or c in used_cols or not lb:
                continue
            if any(k in lb for k in keys):
                ip_cols[key] = c
                used_cols.add(c)
                break

    companies = {}
    for r in rows[header_row + 1:]:
        name = str(r[name_col]).strip() if name_col < len(r) else ""
        if not name or name.endswith("名称") or name in ("合计", "总计", "小计"):
            continue
        conds = []
        for cond_id, rule in COND_RULES:
            for c, _lb in cond_cols.get(cond_id, []):
                if c < len(r) and _cell_hit(rule, r[c]):
                    conds.append(cond_id)
                    break
        ip = {}
        for key, c in ip_cols.items():
            ip[key] = _to_int(r[c]) if c < len(r) else 0
        companies[name] = {
            "registration_match_count": companies.get(name, {}).get("registration_match_count", 0) + 1,
            "registration_place": (str(r[registration_col]).strip()
                                   if registration_col is not None and registration_col < len(r) else ""),
            "uscc": (str(r[uscc_col]).strip() if uscc_col is not None and uscc_col < len(r) else "") or None,
            "conditions": conds,
            "ip": ip,
            "row": r,
        }

    return {
        "companies": companies,
        "has_conditions": bool(cond_cols),
        "cond_columns": {k: [c for c, _ in v] for k, v in cond_cols.items()},
        "columns": {c: lb for c, lb in labels.items() if lb},
        "name_col": name_col,
        "header_row": header_row,
        "source": str(path),
    }


def _to_int(val) -> int:
    try:
        return int(float(str(val).strip() or 0))
    except (TypeError, ValueError):
        return 0


def ip_map(roster: dict) -> dict:
    """只保留自评知识产权不为 0 的企业：{企业名: {类别: 数量}}。"""
    out = {}
    for name, info in roster["companies"].items():
        ip = {k: v for k, v in (info.get("ip") or {}).items() if v}
        if ip:
            out[name] = ip
    return out


def declared_map(roster: dict) -> dict:
    """只保留「申报了直通」的企业：{企业名: [条件id, ...]}。"""
    return {name: info["conditions"]
            for name, info in roster["companies"].items() if info["conditions"]}


def main():
    """读本批名单；带 --write 时重建直通 / 知识产权台账。"""
    import json
    from precheck import paths

    paths.ensure_dirs()
    out = paths.CACHE_DIR / "direct_declared.json"
    ip_out = paths.CACHE_DIR / "roster_ip.json"

    def write_json(path, value):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=1)

    p = paths.find_roster()
    if not p:
        print("本批没有可用的企业名单 Excel/CSV。")
        print("请把申报系统导出的表格随材料一起上传；缺名单的企业会按 ROSTER_MISSING 退回。")
        if "--write" in sys.argv:
            # 关键：本批无名单时清空旧台账，避免上一批的直通信息被误用
            write_json(out, {})
            write_json(ip_out, {})
            print("已清空上一批的直通 / 知识产权台账。")
        return None

    r = read_roster(p)
    full = {name: info["conditions"] for name, info in r["companies"].items()}
    print(f"名单文件：{p.name}")
    print(f"企业数：{len(full)}    表头第 {r['header_row'] + 1} 行    企业名列第 {r['name_col'] + 1} 列")
    print(f"直通线索列：{r['cond_columns'] or '没找到（审查时按实际附件补充判断）'}")

    if not r["has_conditions"]:
        print("⚠ 这份名单里没有“申请直通”的四类线索列；")
        print("  本批按实际附件补充判断直通，不沿用上一批台账。")

    js = declared_map(r)
    print(f"其中申报直通的企业：{len(js)} 家")
    for k, v in list(js.items())[:8]:
        print(f"  {k}  →  {'、'.join(v)}")
    if "--write" in sys.argv:
        write_json(out, full)
        print(f"已重建直通申报台账：{out}")
        write_json(ip_out, ip_map(r))
        print(f"已重建知识产权自评台账：{ip_out}（{len(ip_map(r))} 家自评不为 0）")
    return r

if __name__ == "__main__":
    main()
