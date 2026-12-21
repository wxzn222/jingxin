# -*- coding: utf-8 -*-
"""A 方案：用云端视觉大模型读自评表「六、自评结果」的四个勾选格。

为什么要有它
------------
selfdeclare 原来那套「先定位勾选栏 → 再数框里的墨」在真实样本上翻过车：
报刊编辑那份自评表，勾选栏的竖线没被剔掉，整条竖带粘成一个墨块，
最后把右边的「17 分」分数列当成了勾选框 —— 读出来的四个勾选，
和原件正好相反（原件是 勾/勾/空/勾，程序读成 空/空/勾/空）。

视觉模型直接看那一小块表，不依赖「先精确找到格子」，所以这类错它不犯。

发出去的是什么（这条最重要）
----------------------------
只发「六、自评结果」表头到第 4 行之间、覆盖条件文字列与勾选栏列的那一小条截图。
里面只有标准条款文字和四个方框：**没有企业名称、没有分数、没有其它材料内容**。
默认策略（mode=always）：**每家都发这一小条截图**，由模型判读四个方框；
本机只负责用认字结果定位这一小块（数墨判读已在 2026-10-10 删除）。
**模型不可用时勾选栏整页转人工**（标 SELF_DECLARE_UNREADABLE），绝不当成「没申报直通」。

怎么开、怎么关
--------------
没有配置文件、或写着 "enabled": false，视觉判读就没开 —— 这时勾选栏读不出来，
整批企业一律标「待人工确认」（**不会**退回数墨，数墨已经删掉）。
要开就在「工作区」下放一个 `模型配置.json`：

    {
      "enabled": true,
      "base_url": "https://你的服务地址/v1",
      "api_key": "你的钥匙",
      "model": "你的模型名",
      "mode": "always",        // always / auto＝每次都问（勾选栏只由模型判）；off＝关
      "timeout": 120
    }

也可以用环境变量 XSSJ_LLM_BASE_URL / XSSJ_LLM_API_KEY / XSSJ_LLM_MODEL /
XSSJ_LLM_MODE / XSSJ_LLM_TIMEOUT（环境变量优先）。

注意：**这个文件里有钥匙**；绿色包按第 14 条随包发（领导解压即可用），
**往单位外面发之前必须删掉它** —— 删掉不影响别的功能，只是勾选栏会转人工。
"""

import base64
import hashlib
import json
import os
import re
import urllib.error
import urllib.request

from . import paths
from .atomic_cache import read_text, write_text

# ---------------------------------------------------------------- 常量
CONFIG_NAME = "模型配置.json"        # 放「工作区」里；不存在＝没开
CACHE_SUB = "vision"                 # 工作区\cache\vision\<指纹>.json
DEFAULT_TIMEOUT = 120
CROP_DPI = 200                       # 发出去的截图分辨率（够看清方框里的笔画）

MODE_AUTO = "auto"
MODE_ALWAYS = "always"
MODE_OFF = "off"

# 四个直通条件行，顺序＝表格里从上到下的顺序（与 selfdeclare.CONDITION_ROWS 一致）
CONDITION_ROWS = (
    ("tech_award", "近3年是否获得国家级、省级科技奖励"),
    ("high_tech_enterprise",
     "获得高新技术企业、国家级技术创新示范企业、知识产权优势企业和知识产权示范企业等荣誉"),
    ("provincial_rd_institution", "拥有经认定的省部级以上研发机构"),
    ("equity_financing", "近三年新增股权融资总额（合格机构投资者的实缴额）500万元以上"),
)

VALID = ("check", "cross", "none", "unknown")
CN = {
    "check": "勾选（申请）",
    "cross": "划叉（不符合）",
    "none": "未标记",
    "unknown": "看不清（待人工确认）",
}
WHY = {
    "check": "视觉模型看图判读：方框里打了勾（√）",
    "cross": "视觉模型看图判读：方框里打了叉（×）",
    "none": "视觉模型看图判读：方框是空的（没画）",
    "unknown": "视觉模型也看不清这个方框",
}

_ENV = {
    "base_url": "XSSJ_LLM_BASE_URL",
    "api_key": "XSSJ_LLM_API_KEY",
    "model": "XSSJ_LLM_MODEL",
    "mode": "XSSJ_LLM_MODE",
    "timeout": "XSSJ_LLM_TIMEOUT",
}

_cfg_cache = None


# ---------------------------------------------------------------- 配置
def config_path():
    return paths.WORK_DIR / CONFIG_NAME


def config(refresh=False):
    """读配置：`工作区\\模型配置.json` ＋ 环境变量（环境变量优先）。"""
    global _cfg_cache
    if _cfg_cache is not None and not refresh:
        return _cfg_cache

    cfg = {}
    p = config_path()
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                for k in ("base_url", "api_key", "model", "mode", "timeout", "enabled"):
                    if raw.get(k) not in (None, ""):
                        cfg[k] = raw[k]
        except Exception as exc:
            cfg["_file_error"] = "%s: %s" % (type(exc).__name__, exc)
    for k, env in _ENV.items():
        v = os.environ.get(env)
        if v:
            cfg[k] = v

    try:
        cfg["timeout"] = float(cfg.get("timeout") or DEFAULT_TIMEOUT)
    except Exception:
        cfg["timeout"] = DEFAULT_TIMEOUT

    mode = str(cfg.get("mode") or MODE_ALWAYS).strip().lower()
    cfg["mode"] = mode if mode in (MODE_AUTO, MODE_ALWAYS, MODE_OFF) else MODE_ALWAYS

    missing = [k for k in ("base_url", "api_key", "model") if not cfg.get(k)]
    cfg["enabled"] = bool(
        cfg.get("enabled", True) and not missing and cfg["mode"] != MODE_OFF
    )
    if cfg["enabled"]:
        cfg["why"] = ""
    elif cfg.get("_file_error"):
        cfg["why"] = "模型配置读不了（%s）" % cfg["_file_error"]
    elif cfg["mode"] == MODE_OFF:
        cfg["why"] = "配置里写着 mode=off，视觉判读已关（自评表盖章将转人工）"
    elif not p.is_file():
        cfg["why"] = "没有放「%s」，视觉判读没开（自评表盖章将转人工）" % CONFIG_NAME
    else:
        cfg["why"] = "模型配置缺字段：%s" % "、".join(missing)

    _cfg_cache = cfg
    return cfg


# ---------------------------------------------------------------- 小工具
def _png_of(pdf_path, page_index, clip_px, page_px, dpi=CROP_DPI):
    """按 150dpi 灰度图的像素坐标裁一小块，渲成 PNG 字节。"""
    import pymupdf

    w_px, h_px = page_px
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_index]
        rect = page.rect
        sx = rect.width / float(w_px)
        sy = rect.height / float(h_px)
        x0, y0, x1, y1 = clip_px
        clip = pymupdf.Rect(x0 * sx, y0 * sy, x1 * sx, y1 * sy)
        pix = page.get_pixmap(dpi=dpi, clip=clip)
    return pix.tobytes("png")


def _cache_dir():
    d = paths.CACHE_DIR / CACHE_SUB
    d.mkdir(parents=True, exist_ok=True)
    return d


def observation_key(png, task, prompt, cfg):
    identity = '|'.join((task, prompt, str(cfg.get('model') or ''),
                         str(cfg.get('base_url') or ''))).encode('utf-8')
    return hashlib.sha256(identity + b'\0' + png).hexdigest()


def _cache_get(key):
    p = _cache_dir() / ("%s.json" % key)
    if p.is_file():
        try:
            return json.loads(read_text(p))
        except Exception:
            return None
    return None


def _cache_put(key, value):
    try:
        write_text(_cache_dir() / ("%s.json" % key),
            json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def _prompt():
    lines = "\n".join("%d. %s" % (i + 1, txt)
                      for i, (_k, txt) in enumerate(CONDITION_ROWS))
    return (
        "这是一张《创新型中小企业自评表》里「六、自评结果」表格的截图。"
        "表格中间是四行条件文字，每行最右边有一个方框。请判断这四个方框里画了什么。\n"
        "从上到下四行分别是：\n" + lines + "\n"
        "方框状态只有三种：打了勾（√）、打了叉（×）、空的（什么都没有）。\n"
        "只输出 JSON，不要任何解释，格式严格如下：\n"
        '{"1":"check","2":"cross","3":"none","4":"check"}\n'
        "取值只能是 check（打勾）、cross（打叉）、none（空框）、unknown（看不清）。"
    )


def _call(cfg, png, prompt=None):
    """把这一小条截图发给视觉模型，返回模型输出的文字。"""
    b64 = base64.b64encode(png).decode("ascii")
    body = {
        "model": cfg["model"],
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt or _prompt()},
            {"type": "image_url",
             "image_url": {"url": "data:image/png;base64," + b64}},
        ]}],
        "temperature": 0,
    }
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + str(cfg["api_key"])},
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg["timeout"]) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        raise RuntimeError("HTTP %s %s" % (exc.code, detail)) from None
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    return (msg.get("content") or "").strip()


def _parse(text):
    """从模型输出里抠出 {"1": "...", ...}，映射成四个条件的 mark。"""
    if not text:
        return {}
    blob = None
    m = re.search(r"\{[^{}]*\}", text, re.S)
    if m:
        try:
            blob = json.loads(m.group(0))
        except Exception:
            blob = None
    if not isinstance(blob, dict):
        return {}
    out = {}
    for i, (key, _txt) in enumerate(CONDITION_ROWS):
        v = str(blob.get(str(i + 1), "")).strip().lower()
        if v in VALID:
            out[key] = v
    return out if len(out) == len(CONDITION_ROWS) else {}


# ---------------------------------------------------------------- 对外
def read_marks(pdf_path, page_index, clip_px, page_px, cfg=None):
    """问一次视觉模型。返回 dict：

        {"ok": bool, "reason": str, "marks": {cond: mark}, "raw": str, "cached": bool}

    任何一步出问题都返回 ok=False；调用方据此把勾选栏标成「待人工确认」，不影响整批。
    """
    cfg = cfg or config()
    if not cfg.get("enabled"):
        return {"ok": False, "reason": cfg.get("why") or "视觉判读没开", "marks": {}}

    try:
        png = _png_of(pdf_path, page_index, clip_px, page_px)
    except Exception as exc:
        return {"ok": False, "reason": "裁图失败：%s" % type(exc).__name__, "marks": {}}

    key = observation_key(png, 'marks', _prompt(), cfg)
    hit = _cache_get(key)
    if hit and hit.get('ok'):
        hit["cached"] = True
        return hit

    try:
        text = _call(cfg, png)
    except Exception as exc:
        return {"ok": False, "reason": "模型调用失败：%s" % exc, "marks": {}}

    marks = _parse(text)
    res = {
        "ok": bool(marks),
        "reason": "" if marks else "模型返回看不懂：%s" % (text[:60] or "（空）"),
        "marks": marks,
        "raw": text,
        "cached": False,
    }
    if marks:
        _cache_put(key, res)
    return res


# ---------------------------------------------------------------- 自评表盖章（2026-10-14）
# 与勾选栏同一条通道、同一把钥匙；区别只在发出去的是「自评表封面/末页整页」，
# 而不是「六、自评结果」那一小条表格，问的问题也只有一句：
# 这一页有没有盖清晰的圆形企业公章。
#
# 为什么要整页发（与勾选栏那条“不发企业名称”的约束不同，这点要写进对外说明）：
# 「有没有盖章」没有文字锚点 —— 红章压着字，认字连「（盖章）」三个字都常常读不出
# （真实样本：东风模具封面页整页没读出「盖章」，章却盖得好好的），
# 只能把这一页整页交给视觉模型看。整页里会带上企业名称，所以只发企业自己的自评表页，
# 只发同一个模型服务，不发别的材料。
SEAL_DPI = 150

# 视觉模型单图上限 10 MiB。大幅面扫描件（真实样本：艾欧创想 页 1466×2131 pt，
# 150dpi 整页渲出 11.0 MiB）会被接口直接拒收（InvalidParameter.OversizeImage），
# 盖章判读因此拿不到结果、白白转人工。所以按 DPI 阶梯往下降，直到 PNG 落进上限。
# 章在纸面上也就 3~4 厘米，110dpi 还有 170 像素，圆形轮廓和印文都看得清。
SEAL_MAX_BYTES = 8 * 1024 * 1024
SEAL_DPI_LADDER = (SEAL_DPI, 120, 110, 90, 72, 60, 50)

SEAL_PROMPT = (
    "这是《创新型中小企业自评表》的一页扫描件。请判断：这一页上有没有盖清晰的"
    "圆形企业公章。\n"
    "判断口径：\n"
    "· 只认企业公章这种圆形印章；法定代表人或经办人的手写签名、手写文字、"
    "方形的个人私章都不算。\n"
    "· 扫描件偏暗、印成黑白的，只要能看清圆形印章的轮廓和印章文字，就算有。\n"
    "· 印章被裁掉、被遮挡、或模糊到无法辨认，算 unclear。\n"
    "· 页面上的普通表格线条、方框、下划线不算印章。\n"
    "只输出 JSON，不要任何解释，格式严格如下：\n"
    '{"seal":"yes","why":"企业名称处盖有清晰的圆形红色公章"}\n'
    "seal 取值只能是 yes（有清晰公章）、no（这一页没有公章）、unclear（看不清）。"
)
from . import rules
SEAL_PROMPT = rules.prompt("seal") or SEAL_PROMPT

SEAL_VALID = ("yes", "no", "unclear")

SEAL_CN = {
    "yes": "有企业公章",
    "no": "未见企业公章",
    "unclear": "盖章看不清（待人工确认）",
}


def _parse_seal(text):
    """从模型输出里抠出 {"seal": "...", "why": "..."}。"""
    if not text:
        return {}
    m = re.search(r"\{[^{}]*\}", text, re.S)
    if not m:
        return {}
    try:
        blob = json.loads(m.group(0))
    except Exception:
        return {}
    if not isinstance(blob, dict):
        return {}
    v = str(blob.get("seal", "")).strip().lower()
    if v not in SEAL_VALID:
        return {}
    return {"seal": v, "why": str(blob.get("why") or "").strip()}


def _seal_png(pdf_path, page_index, page_px):
    """整页渲成 PNG；太大就降一档 DPI 重渲（模型单图上限 10 MiB）。"""
    w_px, h_px = page_px
    png = b""
    dpi = SEAL_DPI
    for dpi in SEAL_DPI_LADDER:
        png = _png_of(pdf_path, page_index, (0, 0, w_px, h_px), (w_px, h_px),
                      dpi=dpi)
        if len(png) <= SEAL_MAX_BYTES:
            break
    return png, dpi


def read_seal(pdf_path, page_index, page_px, cfg=None):
    """把自评表的一页整页发给视觉模型，判「有没有清晰的圆形企业公章」。

    返回 {"ok", "seal": yes|no|unclear, "why", "reason", "raw", "cached"}。
    ok=False 表示模型不可用或返回看不懂 —— 调用方绝不能据此断言「没盖章」。
    """
    cfg = cfg or config()
    if not cfg.get("enabled"):
        return {"ok": False, "seal": "", "why": "",
                "reason": cfg.get("why") or "视觉判读没开"}

    w_px, h_px = page_px
    try:
        png, _dpi = _seal_png(pdf_path, page_index, (w_px, h_px))
    except Exception as exc:
        return {"ok": False, "seal": "", "why": "",
                "reason": "渲图失败：%s" % type(exc).__name__}

    key = observation_key(png, 'seal', SEAL_PROMPT, cfg)
    hit = _cache_get(key)
    if hit and hit.get('ok') and hit.get('seal') != 'unclear':
        hit["cached"] = True
        return hit

    try:
        text = _call(cfg, png, prompt=SEAL_PROMPT)
    except Exception as exc:
        return {"ok": False, "seal": "", "why": "", "reason": "模型调用失败：%s" % exc}

    got = _parse_seal(text)
    res = {
        "ok": bool(got),
        "seal": got.get("seal", ""),
        "why": got.get("why", ""),
        "reason": "" if got else "模型返回看不懂：%s" % (text[:60] or "（空）"),
        "raw": text,
        "cached": False,
    }
    if got and got.get('seal') != 'unclear':
        _cache_put(key, res)
    return res
