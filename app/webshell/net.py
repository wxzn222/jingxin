# -*- coding: utf-8 -*-
"""和市级汇总服务器通信：读配置、登录、上报（只用标准库，不联网也不崩）。"""

from __future__ import annotations

import json
import socket
import urllib.request
from pathlib import Path

from precheck import paths

CONFIG_PATH = paths.WORK_DIR / "服务器配置.json"
PENDING_PATH = paths.WORK_DIR / "待上报.jsonl"


class ServerClient:
    """把本机和「市级汇总后台」连起来。没配服务器就整体不启用，程序照常离线跑。"""

    def __init__(self):
        self.url = ""
        self.enabled = False
        self.timeout = 10
        self._load()

    def _load(self):
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        except Exception:
            cfg = {}
        self.url = (cfg.get("url") or "").strip().rstrip("/")
        self.timeout = int(cfg.get("timeout", 10) or 10)
        self.enabled = bool(cfg.get("enabled", True)) and bool(self.url)

    @property
    def host(self) -> str:
        try:
            return socket.gethostname()
        except Exception:
            return ""

    def _post(self, path, obj, token=None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8"})
        if token:
            req.add_header("X-Token", token)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def login(self, user, pw):
        if not self.enabled:
            return {"ok": True, "offline": True, "token": "", "user": user or "本机",
                    "name": user or "本机", "role": "user", "org": ""}
        try:
            return self._post("/api/login", {"user": user, "pw": pw,
                                             "client": "exe", "host": self.host})
        except Exception as exc:
            return {"ok": False, "msg": "无法连接汇总服务器（" + self.url + "）：" + str(exc)
                    + "。请检查网络连接，或联系管理员确认服务器地址。"}

    def report(self, token, payload):
        if not self.enabled:
            return True, "未配置服务器，跳过上报"
        if not token:
            return False, "本机登录已失效"
        try:
            j = self._post("/api/report", payload, token=token)
            return bool(j.get("ok")), j.get("msg", "")
        except Exception as exc:
            return False, str(exc)

    # ---------- 上报失败先存本地，下次登录成功再补发 ----------
    def save_pending(self, payload, user):
        try:
            PENDING_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(PENDING_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"user": user, "payload": payload}, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def flush_pending(self, token):
        if not self.enabled or not token or not PENDING_PATH.exists():
            return 0
        sent = 0
        rest = []
        try:
            lines = PENDING_PATH.read_text(encoding="utf-8-sig").splitlines()
        except Exception:
            return 0
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
                ok, _ = self.report(token, item.get("payload") or {})
                if ok:
                    sent += 1
                else:
                    rest.append(line)
            except Exception:
                rest.append(line)
        try:
            if rest:
                PENDING_PATH.write_text("\n".join(rest) + "\n", encoding="utf-8")
            elif PENDING_PATH.exists():
                PENDING_PATH.unlink()
        except Exception:
            pass
        return sent
