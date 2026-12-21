# -*- coding: utf-8 -*-
"""exe 入口：一个可执行文件同时扮演「本机审查服务」和「流水线每一步」。

- 双击 / 无参数（或 --port / --no-open）-> 启动本机审查服务
- --step <模块名>                      -> 执行对应流水线步骤

打包后需要兜住三件事：
1. multiprocessing.freeze_support()，否则文本识别子进程会重新进入服务分支；
2. 无控制台运行时，把标准输出接到日志文件，保证 print 不报错；
3. 程序不能从临时目录运行，否则解压软件清理临时目录后会在半途缺文件。
"""
import io
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

_LOG_HANDLE = None
_LOG_PATH = None


def _app_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _log_path():
    global _LOG_PATH
    if _LOG_PATH is None:
        task_log = os.environ.get('XSSJ_TASK_LOG')
        if task_log:
            _LOG_PATH = Path(task_log)
            return _LOG_PATH
        root = Path(os.environ.get("XSSJ_HOME") or _app_root())
        d = root / "工作区" / "日志"
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            d = Path(os.environ.get("TEMP") or ".")
        _LOG_PATH = d / f"运行日志_{datetime.now():%Y%m%d}.txt"
    return _LOG_PATH


def _log_stream():
    global _LOG_HANDLE
    if _LOG_HANDLE is None:
        try:
            _LOG_HANDLE = open(_log_path(), "a", encoding="utf-8", buffering=1)
        except Exception:
            _LOG_HANDLE = open(os.devnull, "w", encoding="utf-8")
    return _LOG_HANDLE


def _rebuild_stream(fd):
    try:
        os.fstat(fd)
        return io.open(fd, "w", encoding="utf-8", errors="replace", closefd=False, buffering=1)
    except Exception:
        return None


def _is_pipe(fd):
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        handle = ctypes.windll.kernel32.GetStdHandle(-11 if fd == 1 else -12)
        return ctypes.windll.kernel32.GetFileType(handle) == 3  # FILE_TYPE_PIPE
    except Exception:
        return False


def _force_utf8_streams():
    """无控制台时把 print 导入日志文件；有管道时保持 UTF-8，避免中文乱码。"""
    frozen = getattr(sys, "frozen", False)
    for name, fd in (("stdout", 1), ("stderr", 2)):
        st = getattr(sys, name, None)
        if frozen and not _is_pipe(fd):
            st = _log_stream()
        elif st is None:
            st = _rebuild_stream(fd) or _log_stream()
        setattr(sys, name, st)
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _bootstrap():
    """打包成 exe 后：把 APP_ROOT 指到 exe 所在目录，并让内置模块可导入。"""
    if not getattr(sys, "frozen", False):
        return
    exe_dir = Path(sys.executable).resolve().parent
    os.environ.setdefault("XSSJ_HOME", str(exe_dir))
    mei = Path(getattr(sys, "_MEIPASS", exe_dir))
    for p in (str(mei), str(mei / "webshell")):
        if p not in sys.path:
            sys.path.insert(0, p)


def _message_box(title, text, error=True):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, str(text), str(title), (0x10 if error else 0x40) | 0x40000)
    except Exception:
        pass


_TEMP_RUN_NOTICE = """无法启动：程序位于临时文件夹。

请将压缩包完整解压到桌面、D 盘等固定文件夹，再双击「形式审查智能体.exe」。

不要在压缩包内直接双击运行，也不要在解压软件的临时预览窗口中运行。
"""


def _looks_like_temp_dir(exe):
    for key in ("TEMP", "TMP"):
        raw = os.environ.get(key)
        if not raw:
            continue
        try:
            exe.relative_to(Path(raw).resolve())
            return True
        except Exception:
            continue
    return False


def _write_out(text):
    for stream in (getattr(sys, "stdout", None), getattr(sys, "stderr", None)):
        if stream is None:
            continue
        try:
            stream.write(text + "\n")
            stream.flush()
            return
        except Exception:
            continue
    try:
        _log_stream().write(text + "\n")
        _log_stream().flush()
    except Exception:
        pass


def main():
    import runpy
    _force_utf8_streams()
    _bootstrap()
    argv = sys.argv[1:]
    if getattr(sys, "frozen", False) and _looks_like_temp_dir(Path(sys.executable).resolve()):
        _write_out(_TEMP_RUN_NOTICE)
        _message_box("形式审查智能体", _TEMP_RUN_NOTICE, True)
        return 3
    try:
        if argv[:1] == ["--step"]:
            name = argv[1]
            sys.argv = [name + ".py", *argv[2:]]
            runpy.run_module(name, run_name="__main__", alter_sys=False)
            return 0
        sys.argv = ["server.py", *(argv if "--port" in argv else ["--port", "8782", *argv])]
        runpy.run_module("server", run_name="__main__", alter_sys=False)
        return 0
    except SystemExit:
        raise
    except Exception:
        detail = traceback.format_exc()
        _write_out(detail)
        if argv[:1] == ['--step']:
            return 1
        _message_box(
            "形式审查智能体 - 启动失败",
            "程序启动失败。\n\n详细信息已写入：\n" + str(_log_path()) + "\n\n请联系系统管理员。",
            True,
        )
        return 1


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    _force_utf8_streams()
    sys.exit(main() or 0)
