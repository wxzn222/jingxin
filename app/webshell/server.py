# -*- coding: utf-8 -*-
"""形式审查智能体 · 网页入口（本机小服务）

领导怎么用：双击「双击开始.bat」→ 浏览器自己打开页面 → 放材料 → 点开始 → 看进度 → 看结果。

这一层只是"门面"，只干四件事：

  1. 把浏览器上传的材料收进一个暂存文件夹（工作区\\上传\\<时间>\\）；
  2. 用环境变量 XSSJ_INBOX 把暂存文件夹指给原来的流水线，然后调用 run_all.py；
  3. 把子进程的输出 + 认字缓存的进度，汇总成网页上那条进度条；
  4. 跑完把「汇总表.csv」搬上网页，并给出「打开看板 / 汇总表 / 证据页」的按钮。

规则、切段、认企业、核清单、三件套、给打分端的数据包：一律没有改动。
只用 Python 自己带的东西（http.server），不用装任何新依赖，不联网。
"""

from __future__ import annotations

import csv
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent          # …/程序/webshell
CODE_DIR = HERE.parent                          # …/程序
for _p in (str(HERE), str(CODE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from batch_input import resolve_roster
from precheck import paths                      # noqa: E402
from ui_page import PAGE_HTML                   # noqa: E402
from login_page import LOGIN_HTML               # noqa: E402
from net import ServerClient                    # noqa: E402

DEFAULT_PORT = 8765
PORT_TRIES = 25
MAX_PUT_BYTES = 4 * 1024 ** 3


# ------------------------------------------------ 登录会话 + 汇总服务器客户端
CLIENT = ServerClient()


class Session:
    """本机这次是谁在用；桌面程序同一时刻只有一个会话。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.user = None
        self.token = None

    def set(self, user, token):
        with self.lock:
            self.user, self.token = user, token

    def get(self):
        with self.lock:
            return self.user

    def token_get(self):
        with self.lock:
            return self.token

    def clear(self):
        with self.lock:
            self.user, self.token = None, None


SESSION = Session()

def _run_all_cmd():
    # 打包成 exe 后没有 .py 文件可调，改由 exe 自己用 --step 分发。
    if getattr(sys, "frozen", False):
        return [sys.executable, "--step", "run_all"]
    return [sys.executable, str(CODE_DIR / "run_all.py")]


STEP_TITLES = [
    "材料接收与登记",
    "企业名单校验",
    "材料文本识别",
    "申报主体核验",
    "材料完整性审查",
    "审查数据校验",
    "审查成果生成",
]

STEP_DETAILS = [
    "正在接收并登记材料",
    "正在校验企业名单",
    "正在识别材料文本",
    "正在核验申报主体",
    "正在执行材料完整性审查",
    "正在校验审查数据",
    "正在生成审查成果",
]

RE_STEP = re.compile(r"第\s*(\d)\s*步／共\s*(\d)\s*步")
RE_TICK = re.compile(r"已认字\s*(\d+)/(\d+)\s*份，页\s*(\d+)/(\d+)")
RE_TOTAL = re.compile(r"材料总数\s*(\d+)")
RE_TODO = re.compile(r"需要认字\s*(\d+)\s*份、约\s*(\d+)\s*页")
RE_SKIP = re.compile(r"认字缓存已是最新")
RE_PROGRESS = re.compile(r"^\[进度\]")          # 认字进度播报：只用来更新进度，不刷屏
ETA_WINDOW = 60.0                               # 剩余时间只按最近 60 秒的实际速度算

HTTPD = None


def _stop_httpd():
    """关闭本机服务，让桌面程序真正退出。"""
    global HTTPD
    server = HTTPD
    if server is not None:
        try:
            server.shutdown()
        except Exception:
            pass



def _hidden_flags():
    if sys.platform != "win32":
        return 0
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _message_box(title, text, error=False):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, str(text), str(title), (0x10 if error else 0x40) | 0x40000)
    except Exception:
        pass


def _edge_exe():
    for key in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(key)
        if not base:
            continue
        p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if p.exists():
            return str(p)
    return ""


def _open_app_window(url):
    """优先用 Edge --app 打开无地址栏的独立窗口；失败时回退到默认浏览器。"""
    edge = _edge_exe()
    if edge:
        args = [edge, f"--app={url}", "--window-size=1280,900",
                "--no-first-run", "--no-default-browser-check",
                "--disable-sync", "--disable-extensions"]
        try:
            profile = paths.WORK_DIR / "浏览器配置"
            profile.mkdir(parents=True, exist_ok=True)
            args.append(f"--user-data-dir={profile}")
        except Exception:
            pass
        try:
            subprocess.Popen(args, creationflags=_hidden_flags())
            return True
        except Exception:
            pass
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return False


# ---------------------------------------------------------------- 小工具
def hms(sec: float) -> str:
    sec = max(0, int(sec))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"


def mins(sec: float) -> str:
    sec = max(0, sec)
    if sec < 90:
        return f"{int(sec)} 秒"
    if sec < 5400:
        return f"{sec / 60:.0f} 分钟"
    return f"{sec / 3600:.1f} 小时"


def dir_stat(root) -> tuple[int, int]:
    if not root:
        return 0, 0
    root = Path(root)
    if not root.exists():
        return 0, 0
    n = 0
    size = 0
    try:
        for p in root.rglob("*"):
            try:
                if p.is_file():
                    n += 1
                    size += p.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return n, size


def count_materials(root) -> tuple[int, int]:
    """数「有内容」的材料：0 字节的空壳、没传完的 .part 都不算。

    为什么单独数一遍：从压缩软件窗口里往外拖，浏览器有时候给的是一个 0 字节的空壳，
    这种文件收下来也没用，不能算「这一批有材料」。
    """
    if not root:
        return 0, 0
    root = Path(root)
    if not root.exists():
        return 0, 0
    n = 0
    size = 0
    try:
        for p in root.rglob("*"):
            try:
                if p.is_file() and not p.name.endswith(".part"):
                    sz = p.stat().st_size
                    if sz > 0:
                        n += 1
                        size += sz
            except OSError:
                continue
    except OSError:
        pass
    return n, size


def ocr_counts() -> tuple[int, int]:
    """(已经认过字的份数, 这一批的份数)。"""
    total = 0
    try:
        total = len(json.loads((paths.CACHE_DIR / "docs_raw.json").read_text(encoding="utf-8")))
    except Exception:
        total = 0
    done = 0
    try:
        done = sum(1 for _ in paths.TEXT_CACHE_DIR.glob("*.json"))
    except Exception:
        done = 0
    if total and done > total:
        done = total
    return done, total



def read_ocr_progress(run_root=None):
    """读 run_prebuild 落下的页级进度；超过 15 秒没更新视为无效。"""
    p = paths.CACHE_DIR / "ocr_progress.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        age = time.time() - float(data.get("ts") or 0)
    except Exception:
        return None
    if age < -5 or age > 15:
        return None
    try:
        got = str(data.get("run_dir") or "")
        if run_root and got and Path(got) != Path(run_root):
            return None
        files_done = int(data.get("files_done") or 0)
        files_total = int(data.get("files_total") or 0)
        pages_done = int(data.get("pages_done") or 0)
        pages_total = int(data.get("pages_total") or 0)
        ts = float(data.get("ts") or 0)
    except Exception:
        return None
    if pages_total <= 0:
        return None
    return {"files_done": files_done, "files_total": files_total,
            "pages_done": pages_done, "pages_total": pages_total, "ts": ts}


_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


def safe_rel(rel: str):
    """把浏览器给过来的相对路径洗成安全的相对路径；不合法返回 None。"""
    if not rel:
        return None
    rel = unquote(rel).replace("\\", "/").strip()
    parts = []
    for seg in rel.split("/"):
        seg = _BAD_CHARS.sub("_", seg.strip()).rstrip(" .")
        if not seg or seg in (".", ".."):
            continue
        parts.append(seg[:110])
    if not parts:
        return None
    out = Path(*parts)
    if len(str(out)) > 180:
        return None
    return out


def pointer_run():
    """「3 审查结果」里最近一次的结果文件夹（读 recent 指针，不新建）。"""
    try:
        name = (paths.CACHE_DIR / "current_run.txt").read_text(encoding="utf-8").strip()
    except Exception:
        return None
    if not name:
        return None
    p = paths.OUTPUT_DIR / name
    return p if p.exists() else None


def read_result(run_root):
    """把一次运行的结果读成网页要的形状（数据来源就是数据包里的汇总表.csv）。"""
    if not run_root:
        return None
    root = Path(run_root)
    if not root.exists():
        return None
    csv_path = root / "数据包（给打分端）" / "汇总表.csv"
    rows = []
    try:
        with open(csv_path, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                rows.append({k: (v or "") for k, v in r.items() if k})
    except Exception:
        rows = []

    def _num(key):
        s = 0
        for r in rows:
            try:
                s += int(r.get(key) or 0)
            except ValueError:
                pass
        return s

    pass_n = sum(1 for r in rows if (r.get("结论") or "").strip().startswith("放行"))
    back_n = sum(1 for r in rows if "退回" in (r.get("结论") or ""))
    direct_n = sum(1 for r in rows if (r.get("是否申请直通") or "").strip().startswith("是"))
    failed_n = sum(r.get('结论') == '审查未完成' for r in rows)
    return {
        "status": ('部分完成' if failed_n < len(rows) else '审查未完成') if failed_n else '审查完成',
        "failed": failed_n,
        "completed": len(rows) - failed_n,
        "run_dir": str(root),
        "run_name": root.name,
        "rows": rows,
        "total": len(rows),
        "pass": pass_n,
        "back": back_n,
        "direct": direct_n,
        "manual": _num("待人工确认"),
        "nonstandard": _num("非标材料"),
        "has_kanban": (root / "看板.html").exists(),
        "has_xlsx": (root / "汇总表.xlsx").exists(),
        "has_evidence": (root / "证据页" / "index.html").exists(),
    }


def last_result_info(exclude=None):
    root = pointer_run()
    if root is None or (exclude and str(root) == str(exclude)):
        return None
    info = read_result(root)
    if not info or not info["total"]:
        return None
    return {"run_name": info["run_name"], "run_dir": info["run_dir"],
            "total": info["total"], "pass": info["pass"], "back": info["back"],
            "failed": info['failed'], 'status': info['status']}


def resolve_run(run: str):
    """网页传回来的结果目录：必须是「3 审查结果」里的，别的路径一概不认。"""
    if run:
        try:
            p = Path(run).resolve()
            if p.parent.resolve() == paths.OUTPUT_DIR.resolve() and p.is_dir():
                return p
        except Exception:
            pass
    return pointer_run()
# ---------------------------------------------------------------- 会话状态
class Shell:
    """一次网页会话的状态：材料暂存目录、子进程、进度、结果。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.session_dir = None       # 浏览器上传的落点
        self.path_mode_dir = None     # 直接用本机文件夹（不拷贝）
        self.proc = None
        self.phase = "idle"           # idle / running / done / error
        self.step = 0
        self.rc = None
        self.started = None
        self.finished = None
        self.detail = ""
        self.log = []
        self.tick = None
        self.tick_at = 0.0
        self.total_docs = None
        self.ocr_todo = None
        self.ocr_pages = None
        self.ocr_skip = False
        self.ocr_base = None
        self.ocr_t0 = None
        self.ocr_t1 = None            # 认字真正开始那一刻（拿到「约 N 页」之后）
        self.ocr_hist = []            # 最近一分钟的 (时刻, 已认到第几页)，用来算实际速度
        self.run_root = None
        self.reused_result = False

    # ---------------------------------------------------------- 材料目录
    def _new_session_locked(self):
        base = paths.WORK_DIR / "上传"
        base.mkdir(parents=True, exist_ok=True)
        d = base / f"{datetime.now():%Y-%m-%d %H-%M-%S}"
        d.mkdir(parents=True, exist_ok=True)
        self.session_dir = d
        self.path_mode_dir = None
        return d

    def _adopt_latest_locked(self):
        """重启程序后，接手最近一次上传的暂存区，免得刚传完的材料「不见了」。"""
        base = paths.WORK_DIR / "上传"
        try:
            if not base.exists():
                return None
            dirs = sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name)
        except OSError:
            return None
        if not dirs:
            return None
        self.session_dir = dirs[-1]
        self.path_mode_dir = None
        return self.session_dir

    def _staging_locked(self):
        """这一批材料到底在哪个文件夹：直接读的那个 / 本次网页会话的 / 重启后接手的最近一次。

        「清单」「快照」「开始」三处都走这一个口子，
        保证网页上看到的那几个文件，就是要拿去审的那几个文件。
        """
        if self.path_mode_dir is not None:
            return self.path_mode_dir
        return self.session_dir or self._adopt_latest_locked()

    def roster_status(self):
        with self.lock:
            inbox = self._staging_locked()
        if inbox is None:
            return {'ok':False, 'name':'', 'msg':'企业名单Excel（必传）：尚未上传'}
        return resolve_roster(inbox, paths.CACHE_DIR)

    def clear_recognition_cache(self):
        import shutil
        with self.lock:
            if self.phase == 'running':
                return {'ok':False, 'msg':'处理期间不可清理缓存。'}
            # Only recognition subdirectories; never delete uploads, evidence or run pointers.
            for name in ('text', 'vision', 'missing_recheck', 'manual_recheck'):
                target = paths.CACHE_DIR / name
                if target.is_dir(): shutil.rmtree(target)
            (paths.CACHE_DIR / 'completed_reviews.json').unlink(missing_ok=True)
            return {'ok':True, 'msg':'识别缓存已清空，下次将重新识别；企业材料和历史结果已保留。'}

    def new_session(self):
        with self.lock:
            if self.phase == "running":
                return {"ok": False, "msg": "当前正在处理，请待处理完成后再更换批次。"}
            d = self._new_session_locked()
            return {"ok": True, "dir": str(d)}

    def staging_for_put(self, rel):
        with self.lock:
            if self.phase == "running":
                return None, "当前正在处理，暂不可上传材料。"
            if self.path_mode_dir is not None:
                d = self._new_session_locked()
            else:
                d = self.session_dir or self._adopt_latest_locked() or self._new_session_locked()
        p = safe_rel(rel)
        if p is None:
            return None, "文件名不合法。"
        out = Path(d) / p
        try:
            out.resolve().relative_to(Path(d).resolve())
        except Exception:
            return None, "路径不合法。"
        return out, ""

    def use_path(self, raw):
        raw = (raw or "").strip().strip('"').strip("'")
        if not raw:
            return {"ok": False, "msg": "请填写文件夹路径。"}
        p = Path(raw)
        try:
            p = p.expanduser().resolve()
        except Exception:
            pass
        if not p.exists() or not p.is_dir():
            return {"ok": False, "msg": f"未找到该文件夹：{raw}"}
        n, _ = dir_stat(p)
        if not n:
            return {"ok": False, "msg": "该文件夹中无文件。"}
        with self.lock:
            if self.phase == "running":
                return {"ok": False, "msg": "当前正在处理，请待处理完成后再更换。"}
            self.path_mode_dir = p
        return {"ok": True, "dir": str(p), "files": n}

    # ---------------------------------------------------------- 暂存区清单 / 删单个文件
    def staged_list(self):
        """本批次已经收到本机、尚未执行的材料（供网页恢复清单使用）。"""
        with self.lock:
            if self.path_mode_dir is not None:
                return {"ok": True, "mode": "path", "dir": str(self.path_mode_dir), "items": []}
            d = self._staging_locked()
        if d is None or not Path(d).exists():
            return {"ok": True, "mode": "upload", "dir": "", "items": []}
        items = []
        try:
            for f in sorted(Path(d).rglob("*")):
                if f.is_file() and not f.name.endswith(".part"):
                    try:
                        sz = f.stat().st_size
                    except OSError:
                        continue
                    if sz <= 0:
                        continue          # 0 字节的空壳不算材料，不往网页上列
                    items.append({"rel": f.relative_to(d).as_posix(), "size": sz})
        except OSError:
            pass
        return {"ok": True, "mode": "upload", "dir": str(d), "items": items}

    def remove_staged(self, rel):
        """把已经上传的某个文件从暂存区删掉（网页上点「删除」）。"""
        with self.lock:
            if self.phase == "running":
                return {"ok": False, "msg": "当前正在处理，请待处理完成后再删除。"}
            if self.path_mode_dir is not None:
                return {"ok": False, "msg": "当前为「直接读取文件夹」模式，请在对应文件夹中删除。"}
            d = self.session_dir
        if d is None:
            return {"ok": True, "files": 0, "bytes": 0}
        p = safe_rel(rel)
        if p is None:
            return {"ok": False, "msg": "文件名不合法。"}
        base = Path(d).resolve()
        target = Path(d) / p
        try:
            target.resolve().relative_to(base)
        except Exception:
            return {"ok": False, "msg": "路径不合法。"}
        try:
            if target.exists():
                target.unlink()
            part = target.with_name(target.name + ".part")
            if part.exists():
                part.unlink()
        except OSError as exc:
            return {"ok": False, "msg": f"删除失败：{exc}"}
        try:                                   # 顺手把空掉的文件夹收掉
            cur = target.parent
            while cur != Path(d) and cur.exists() and not any(cur.iterdir()):
                cur.rmdir()
                cur = cur.parent
        except OSError:
            pass
        n, size = dir_stat(d)
        return {"ok": True, "files": n, "bytes": size}
    # ---------------------------------------------------------- 起流程
    def start(self, force=False):
        with self.lock:
            if self.phase == "running":
                return {"ok": False, "msg": "上一批次仍在处理，请待其结束后再操作。"}
            inbox = self._staging_locked()
            if inbox is None:
                return {"ok": False, "empty": True, "msg":
                        "本机尚未接收到材料。请先导入材料："
                        "将文件夹或压缩包拖拽至上方虚线框，或点击「选择文件夹／选择压缩包／选择 PDF／选择名单 Excel」。"}
            n, _ = count_materials(inbox)
            if not n:
                return {"ok": False, "empty": True, "msg":
                        "本机接收到的材料为空。"
                        "若上方清单中有文件显示 0 B，则为未成功保存的空文件："
                        "请点击该项「删除」移除后，再使用「选择文件夹／选择压缩包／选择 PDF／选择名单 Excel」重新选择。"}
            roster = resolve_roster(inbox, paths.CACHE_DIR)
            if not roster['ok']:
                return roster
            paths.ensure_dirs()
            env = dict(os.environ)
            env["XSSJ_HOME"] = str(paths.APP_ROOT)
            env["XSSJ_INBOX"] = str(inbox)
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            env.pop("XSSJ_RUN_DIR", None)
            self.phase = "running"
            self.step = 1
            self.rc = None
            self.started = time.time()
            self.finished = None
            self.detail = "正在启动审查服务…"
            self.log = []
            self.tick = None
            self.tick_at = 0.0
            self.total_docs = self.ocr_todo = self.ocr_pages = None
            self.ocr_skip = False
            self.ocr_base = None
            self.ocr_t0 = None
            self.ocr_t1 = None
            self.ocr_hist = []
            self.run_root = None
            self.reused_result = False
            try:
                self.proc = subprocess.Popen(
                    _run_all_cmd() + (['--force-review'] if force else []),
                    cwd=str(paths.APP_ROOT), env=env,
                    creationflags=_hidden_flags(),
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    encoding="utf-8", errors="replace", bufsize=1)
            except Exception as exc:
                self.phase = "error"
                self.detail = f"启动失败：{exc}"
                return {"ok": False, "msg": self.detail}
            proc = self.proc
        threading.Thread(target=self._pump, args=(proc,), daemon=True).start()
        return {"ok": True}

    def retry_failed(self, run='', company=''):
        from precheck import batch_state
        with self.lock:
            if self.phase == 'running':
                return {'ok': False, 'msg': '审查任务正在执行，请等待结束后补审。'}
            root = Path(run).resolve() if run else (self.run_root or pointer_run())
            if root is None or root.parent.resolve() != paths.OUTPUT_DIR.resolve() or not root.is_dir():
                return {'ok': False, 'msg': '未找到可补审的结果批次。'}
            state = batch_state.load(root)
            if not state or not batch_state.retry_jobs(state, [company] if company else None):
                return {'ok': False, 'msg': '该批次没有所选的未完成企业。'}
            env = dict(os.environ, XSSJ_HOME=str(paths.APP_ROOT), XSSJ_RUN_DIR=str(root),
                       PYTHONUNBUFFERED='1', PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
            command = _run_all_cmd() + ['--retry-failed', str(root)]
            if company:
                command += ['--only', company]
            self.phase, self.step, self.rc = 'running', 5, None
            self.started, self.finished = time.time(), None
            self.detail, self.log = '正在补审未完成企业，已有结果保留…', []
            self.run_root, self.reused_result = root, False
            self.tick = None
            self.ocr_skip = True
            try:
                self.proc = subprocess.Popen(command, cwd=str(paths.APP_ROOT), env=env,
                    creationflags=_hidden_flags(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    encoding='utf-8', errors='replace', bufsize=1)
            except Exception as exc:
                self.phase, self.detail = 'error', '补审启动失败：%s' % type(exc).__name__
                return {'ok': False, 'msg': self.detail}
            proc = self.proc
        threading.Thread(target=self._pump, args=(proc,), daemon=True).start()
        return {'ok': True}

    def _pump(self, proc):
        try:
            for line in proc.stdout:
                self._feed(line)
        except Exception:
            pass
        try:
            proc.stdout.close()
        except Exception:
            pass
        rc = proc.wait()
        with self.lock:
            self.rc = rc
            self.phase = "done" if rc == 0 else "error"
            self.finished = time.time()
            self.run_root = pointer_run()
            self.detail = "审查完成" if rc == 0 else "审查任务执行异常"
        if not self.reused_result:
            self._report(self.run_root)

    def _report(self, run_root):
        """跑完把这一批的统计发到市级汇总服务器；发不出去先记本机，下次登录补发。"""
        if not CLIENT.enabled or run_root is None:
            return
        info = read_result(run_root)
        if not info or not info.get("total"):
            return
        user = SESSION.get() or {}
        payload = {
            "run_name": info["run_name"],
            "companies": info["total"],
            "passed": info["pass"],
            "returned": info["back"],
            "manual": info["manual"],
            "nonstandard": info["nonstandard"],
        }
        ok, why = CLIENT.report(SESSION.token_get(), payload)
        with self.lock:
            if ok:
                self.log.append("[上报] 这一批的统计已发到市级汇总服务器。")
            else:
                CLIENT.save_pending(payload, user.get("user", ""))
                self.log.append("[上报] 汇总服务器没收到，已记在本机，下次登录自动补发：" + str(why))

    def _feed(self, line):
        line = (line or "").rstrip("\r\n")
        with self.lock:
            if line.startswith('本批材料、Excel及审查版本均未变化，打开已完成结果：'):
                self.reused_result = True
            if RE_PROGRESS.match(line):
                # 认字进度播报：只拿来更新进度和剩余时间，不往运行记录里堆
                # （不然一分钟几十行，把真正有用的几行挤没了）
                m = RE_TICK.search(line)
                if m:
                    self.tick = tuple(int(x) for x in m.groups())
                    self.tick_at = time.time()
                return
            display_line = line
            if re.search(r'AI|模型|视觉判读|视觉识别', line, re.I):
                if '缺件' in line: display_line = '企业材料完整性复核：正在核对原附件。'
                elif '人工' in line: display_line = '企业待核事项复核：正在核对原附件。'
                else: display_line = '企业材料复核：正在核对原附件。'
            self.log.append(display_line)
            if len(self.log) > 600:
                del self.log[:300]
            m = RE_STEP.search(line)
            if m:
                self.step = int(m.group(1))
                if self.step == 3 and self.ocr_base is None:
                    self.ocr_base, _ = ocr_counts()
                    self.ocr_t0 = time.time()
            elif "最后一步" in line:
                self.step = 7
            m = RE_TICK.search(line)
            if m:
                self.tick = tuple(int(x) for x in m.groups())
                self.tick_at = time.time()
            m = RE_TOTAL.search(line)
            if m:
                self.total_docs = int(m.group(1))
            m = RE_TODO.search(line)
            if m:
                self.ocr_todo, self.ocr_pages = int(m.group(1)), int(m.group(2))
                self.ocr_t1 = time.time()      # 从这一刻开始认字，剩余时间拿它当起点
            if RE_SKIP.search(line):
                self.ocr_skip = True

    def _last_locked(self):
        for line in reversed(self.log):
            if line.strip():
                return line.strip()[:160]
        return ""

    def _ocr_rate_locked(self, pages_done, now):
        """按最近一分钟的实际速度估「每秒认几页」；样本不够就返回 None。

        宁可不报数字，也不乱报：刚起步那几十秒大部分时间花在加载认字引擎上，
        拿这一点样本算出来的速度会把剩余时间估得离谱。
        """
        if not pages_done:
            return None
        hist = self.ocr_hist
        if not hist or hist[-1][1] != pages_done:
            hist.append((now, pages_done))
        while len(hist) > 2 and now - hist[0][0] > ETA_WINDOW:
            hist.pop(0)
        if len(hist) < 2:
            return None
        t0, p0 = hist[0]
        span = now - t0
        if span < 5.0 or pages_done <= p0:
            return None
        return (pages_done - p0) / span

    # ---------------------------------------------------------- 状态快照
    def snapshot(self):
        now = time.time()
        with self.lock:
            staging = self._staging_locked()
            nfiles, nbytes = count_materials(staging)
            run_root = self.run_root or pointer_run()
            info = {
                "phase": self.phase,
                "step": self.step,
                "steps_total": len(STEP_TITLES),
                "step_titles": STEP_TITLES,
                "rc": self.rc,
                "detail": self.detail,
                "percent": None,
                "percent_hint": "",
                "eta_seconds": None,
                "pages_done": None,
                "pages_total": None,
                "log_tail": self.log[-14:],
                "staged_files": nfiles,
                "staged_bytes": nbytes,
                "path_mode": bool(self.path_mode_dir),
                "inbox": str(staging) if staging else "",
                "elapsed_text": hms((self.finished or now) - self.started) if self.started else "",
                "run_dir": str(run_root) if run_root else "",
                "last_result": last_result_info(exclude=self.run_root),
                "result": None,
                "app_root": str(paths.APP_ROOT),
            }
            if self.phase == "running":
                if self.step == 3 and not self.ocr_skip:
                    done, total = ocr_counts()
                    base = self.ocr_base or 0
                    todo = self.ocr_todo or max(0, total - base)
                    did = max(0, done - base)
                    pages_done = pages_total = None
                    prog = read_ocr_progress(run_root)
                    if self.tick and self.tick[3] and (not prog or self.tick_at >= prog["ts"]):
                        pages_done, pages_total = self.tick[2], self.tick[3]
                    elif prog:
                        pages_done, pages_total = prog["pages_done"], prog["pages_total"]
                    # 进度优先按「页」算：一批只有一份 200 页的扫描件时，
                    # 按「份」算会一直卡在 0/1 看着像死机，按「页」算一直在动。
                    if pages_total:
                        info["percent"] = min(1.0, pages_done / pages_total)
                    elif todo > 0:
                        info["percent"] = min(1.0, did / todo)
                    if todo > 0:
                        info["detail"] = f"材料文本识别：{did}/{todo} 份"
                    else:
                        info["detail"] = "正在识别材料文本…"
                    if pages_total:
                        info["detail"] += f"（已完成 {pages_done}/{pages_total} 页）"
                    elif self.ocr_pages:
                        info["detail"] += f"（本批次约 {self.ocr_pages} 页）"
                    # 剩余时间：页速优先；页速样本不足时，按已完成份数兜底。
                    eta = None
                    eta_basis = ""
                    if pages_total:
                        rate = self._ocr_rate_locked(pages_done, now)
                        if pages_done >= pages_total:
                            eta = 0.0
                            eta_basis = "pages"
                        elif rate:
                            eta = (pages_total - pages_done) / rate
                            eta_basis = "pages"
                    if eta is None and did >= 2 and self.ocr_t1:
                        span = now - self.ocr_t1
                        if span >= 20:
                            eta = max(0.0, (todo - did) * span / did)
                            eta_basis = "files"
                    info["eta_seconds"] = eta
                    info["pages_done"] = pages_done
                    info["pages_total"] = pages_total
                    if eta is None:
                        if pages_total:
                            info["percent_hint"] = (
                                f"正在按实际速度估算剩余时间"
                                f"（已完成 {pages_done}/{pages_total} 页）")
                        elif did > 0:
                            info["percent_hint"] = (
                                f"已完成 {did}/{todo} 份，正在估算剩余时间")
                        else:
                            info["percent_hint"] = "正在识别材料文本，剩余时间将在识别稳定后显示"
                    else:
                        if eta_basis == "files":
                            info["percent_hint"] = (
                                f"预计剩余时间按已完成份数估算（{did}/{todo} 份）")
                        else:
                            info["percent_hint"] = (
                                f"预计剩余时间依据实际速度实时修正"
                                f"（已完成 {pages_done}/{pages_total} 页）")
                elif self.step == 3:
                    info["detail"] = "本批次已完成材料文本识别，无需重复处理"
                else:
                    info["detail"] = STEP_DETAILS[self.step - 1] if 1 <= self.step <= len(STEP_DETAILS) else "正在执行…"
                    info["percent_hint"] = ""
            elif self.phase == "done":
                result = read_result(run_root)
                info["detail"] = result['status'] if result else "审查完成"
            elif self.phase == "error":
                info["detail"] = self.detail or "审查任务执行异常"
            if self.phase in ("done", "error") and run_root is not None:
                info["result"] = read_result(run_root)
            return info

    # ---------------------------------------------------------- 打开产物
    def open_thing(self, what, run="", company=""):
        root = resolve_run(run) or self.run_root or pointer_run()
        if root is None:
            return {"ok": False, "msg": "尚未生成审查结果。"}
        root = Path(root)
        table = {
            "folder": root,
            "kanban": root / "看板.html",
            "xlsx": root / "汇总表.xlsx",
            "evidence": root / "证据页" / "index.html",
            "cards": root / "结论单",
        }
        if what in ("company", "materials"):
            result = read_result(root)
            names = {row.get('企业名称') for row in (result or {}).get('rows', [])}
            if company not in names or Path(company).name != company:
                return {"ok": False, "msg": "未找到该企业的审查详情。"}
            section = "证据页" if what == "company" else "资料页"
            table[what] = root / section / (company + ".html")
        if what not in table:
            return {"ok": False, "msg": "未知操作。"}
        target = table[what]
        if not target.exists():
            return {"ok": False, "msg": f"文件不存在：{target}"}
        try:
            os.startfile(str(target))          # 只在本机打开，不联网
        except Exception as exc:
            return {"ok": False, "msg": f"打开失败：{exc}"}
        return {"ok": True, "target": str(target)}
# ---------------------------------------------------------------- HTTP 接口
class Handler(BaseHTTPRequestHandler):
    server_version = "Xingshizhencha"
    shell = None                     # main 里注入

    def log_message(self, fmt, *args):
        pass                         # 静音：控制台只留我们自己要说的话

    # ---------- 回包 ----------
    def _send(self, body: bytes, code=200, ctype="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), code,
                   "application/json; charset=utf-8")

    def _plain(self, text, code=200):
        self._send(text.encode("utf-8"), code)

    # ---------- 路由 ----------
    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        if p in ("/login", "/login.html"):
            return self._send(LOGIN_HTML.encode("utf-8"), 200, "text/html; charset=utf-8")
        if p == "/api/ping":
            return self._json({"ok": True, "app_root": str(paths.APP_ROOT)})
        if p == "/favicon.ico":
            return self._send(b"", 204, "image/x-icon")
        if CLIENT.enabled and SESSION.get() is None:
            if p.startswith("/api/"):
                return self._json({"ok": False, "need_login": True, "msg": "请先登录。"}, 401)
            return self._send(LOGIN_HTML.encode("utf-8"), 200, "text/html; charset=utf-8")
        if p in ("/", "/index.html"):
            return self._send(PAGE_HTML.encode("utf-8"), 200, "text/html; charset=utf-8")
        if p == "/api/me":
            return self._json({"ok": True, "user": SESSION.get(),
                               "login_required": CLIENT.enabled, "server": CLIENT.url})
        if p == "/api/state":
            return self._json(self.shell.snapshot())
        if p == '/api/result':
            return self._json({'ok': True, 'result': read_result(pointer_run())})
        if p == '/api/roster':
            return self._json(self.shell.roster_status())
        if p == "/api/staged":
            return self._json(self.shell.staged_list())
        if p == "/api/open":
            q = parse_qs(u.query)
            return self._json(self.shell.open_thing((q.get("what") or [""])[0],
                                                    (q.get("run") or [""])[0],
                                                    (q.get("company") or [""])[0]))
        return self._plain("未找到该地址", 404)

    def do_PUT(self):
        u = urlparse(self.path)
        if CLIENT.enabled and SESSION.get() is None:
            return self._json({"ok": False, "need_login": True, "msg": "请先登录。"}, 401)
        if u.path != "/api/put":
            return self._plain("未找到该地址", 404)
        return self._put((parse_qs(u.query).get("rel") or [""])[0])

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = u.path
        if p == "/api/exit":
            if self.shell.snapshot().get("phase") == "running":
                return self._json({"ok": False, "msg": "审查任务正在执行，暂时不能退出。"}, 409)
            threading.Timer(0.35, _stop_httpd).start()
            return self._json({"ok": True})
        if p == "/api/login":
            return self._login()
        if p == "/api/logout":
            SESSION.clear()
            return self._json({"ok": True})
        if CLIENT.enabled and SESSION.get() is None:
            return self._json({"ok": False, "need_login": True, "msg": "请先登录。"}, 401)
        if p == '/api/clear-cache':
            return self._json(self.shell.clear_recognition_cache())
        if p == "/api/start":
            return self._json(self.shell.start(force=(q.get('force') or [''])[0] == '1'))
        if p == '/api/retry-failed':
            return self._json(self.shell.retry_failed((q.get('run') or [''])[0],
                                                     (q.get('company') or [''])[0]))
        if p == "/api/new-session":
            return self._json(self.shell.new_session())
        if p == "/api/remove":
            return self._json(self.shell.remove_staged((q.get("rel") or [""])[0]))
        if p == "/api/use-path":
            return self._json(self.shell.use_path((q.get("p") or [""])[0]))
        if p == "/api/open":
            return self._json(self.shell.open_thing((q.get("what") or [""])[0],
                                                    (q.get("run") or [""])[0],
                                                    (q.get("company") or [""])[0]))
        return self._plain("未找到该地址", 404)

    def _body_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def _login(self):
        body = self._body_json()
        j = CLIENT.login((body.get("user") or "").strip(), body.get("pw") or "")
        if not j.get("ok"):
            return self._json({"ok": False, "msg": j.get("msg") or "登录失败。"}, 401)
        SESSION.set({"user": j.get("user"), "name": j.get("name"),
                     "role": j.get("role"), "org": j.get("org")}, j.get("token"))
        CLIENT.flush_pending(j.get("token"))
        return self._json({"ok": True, "user": j.get("user"), "name": j.get("name"),
                           "role": j.get("role"), "org": j.get("org")})

    # ---------- 存一个文件 ----------
    def _put(self, rel):
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if "chunked" in te or n < 0:
            return self._json({"ok": False, "msg":
                               "本次上传采用分块方式，本程序仅支持整份上传。"
                               "请改用页面上的「选择文件夹／选择压缩包／选择 PDF／选择名单 Excel」重新上传。"}, 411)
        if n <= 0:
            return self._json({"ok": False, "msg":
                               "该文件为空（0 字节），未保存至本机。"
                               "通常为从压缩软件窗口直接拖拽产生的空文件；"
                               "请先将文件解压，或改用「选择压缩包／选择 PDF／选择名单 Excel」。"}, 400)
        if n > MAX_PUT_BYTES:
            return self._json({"ok": False, "msg": "单个文件超过 4 GB 上限。。"}, 413)
        target, why = self.shell.staging_for_put(rel)
        if target is None:
            return self._json({"ok": False, "msg": why}, 409 if "处理" in why else 400)
        tmp = target.with_name(target.name + ".part")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            left = n
            with open(tmp, "wb") as fh:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    fh.write(chunk)
                    left -= len(chunk)
            if left:
                tmp.unlink(missing_ok=True)
                return self._json({"ok": False, "msg": "文件传输中断。。"}, 400)
            tmp.replace(target)
        except Exception as exc:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            return self._json({"ok": False, "msg": f"保存失败：{exc}"}, 500)
        return self._json({"ok": True, "bytes": n})


# ---------------------------------------------------------------- 启动
def _probe(port) -> bool:
    """这个端口上是不是已经有一个本程序在跑了。"""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=0.35) as r:
            return bool(json.loads(r.read().decode("utf-8")).get("ok"))
    except Exception:
        return False


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print("正在启动形式审查服务…", flush=True)
    argv = list(sys.argv[1:] if argv is None else argv)
    port = DEFAULT_PORT
    open_browser = True
    i = 0
    while i < len(argv):
        if argv[i] == "--port" and i + 1 < len(argv):
            port = int(argv[i + 1])
            i += 2
            continue
        if argv[i] == "--no-open":
            open_browser = False
        i += 1

    # 双击了两次？直接把已经开着的那个页面调出来，不重复起。
    for p in range(port, port + 4):
        if _probe(p):
            url = f"http://127.0.0.1:{p}/"
            print("=" * 62)
            print("  形式审查智能体已在运行，正在打开应用程序窗口。")
            print(f"  页面地址：{url}")
            print("=" * 62)
            if open_browser:
                _open_app_window(url)
            return 0

    shell = Shell()
    handler = type("ShellHandler", (Handler,), {"shell": shell})
    httpd = None
    for p in range(port, port + PORT_TRIES):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", p), handler)
            port = p
            break
        except OSError:
            continue
    if httpd is None:
        print("端口均被占用，无法启动形式审查服务。")
        _message_box("形式审查智能体", "未能启动本地审查服务：端口均被占用。\n请关闭其他程序后重新启动。", True)
        return 1
    httpd.daemon_threads = True
    global HTTPD
    HTTPD = httpd

    url = f"http://127.0.0.1:{port}/"
    print("=" * 62)
    print("  武汉市创新型中小企业申报形式审查系统")
    print("=" * 62)
    print(f"  页面地址：{url}")
    print("  仅在本机运行，不连接网络；材料仅作读取，不作修改。")
    print(f"  本批次结果将保存至：{paths.OUTPUT_DIR}")
    print()
    print("  · 应用程序窗口将自动打开；如未打开，请重新启动程序。")
    print("  · 审查期间请保持应用程序窗口开启。")
    print("  · 结束使用：点击页面右上角「退出系统」，或关闭应用程序窗口。")
    print("=" * 62, flush=True)

    if open_browser:
        threading.Timer(0.7, lambda: _open_app_window(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
