# -*- coding: utf-8 -*-
"""一键跑完整条形式审查流水线。双击「双击开始.bat」跑的就是本文件。

流水线（每一步都会在窗口里报进度，不会卡着不动）：

  第 1 步  收材料、解压缩包、按企业归类      ingest.py
  第 2 步  读企业名单（每批必传）              roster.py
  第 3 步  认字（扫描件走 OCR，第一次最慢）    run_prebuild.py
  第 4 步  用营业执照复核材料归属          verify_clusters.py
  第 5 步  核清单、出结论（放行 / 退回补正）   run_review.py
  第 6 步  校验交接包 + 出 A/B/C 三件套        validate_handoff.py、report.py

结果都落在「3 审查结果」里，顶层只放给人看的四样（跑完自动打开看板）：
  看板.html          一页纸看板
  汇总表.xlsx        能转发、能存档
  证据页/<企业>.html  点「看原件」跳到 PDF 指定页
  结论单/<企业>.md    一家一页的结论
  数据包（给打分端）/  交接包 + 备用表格 + 运行日志（业务上不用打开）
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from precheck import paths
from precheck import docx_convert, manual_recheck, missing_recheck, repeat_review, review, vision
from precheck import batch_state

STEPS = [
    ("第 1 步／共 6 步　材料接收与登记", ["ingest.py"]),
    ("第 2 步／共 6 步　企业名单校验", ["roster.py", "--write"]),
    ("第 3 步／共 6 步　材料文本识别", ["run_prebuild.py"]),
    ("第 4 步／共 6 步　申报主体核验", ["verify_clusters.py"]),
    ("第 5 步／共 6 步　材料完整性审查", ["run_review.py"]),
    ("第 6 步／共 6 步　审查数据校验", ["validate_handoff.py"]),
]


def _hidden_flags():
    if sys.platform != "win32":
        return 0
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)



def _py_cmd(script, extra):
    """流水线步骤的启动命令；打包成 exe 后由 exe 自己用 --step 分发。"""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--step", script[:-3], *extra]
    return [sys.executable, str(HERE / script), *extra]



def _child_stdio():
    """让子进程和当前进程走同一路输出。

    exe 无控制台运行时，输出可能被重定向到日志文件或管道。Windows 下如果
    不显式把 stdout/stderr 传给子进程，第二层子进程会丢掉这路输出；网页端
    就收不到 run_prebuild 的 [进度] 行，剩余时间永远是空的。
    """
    out = getattr(sys, "stdout", None)
    try:
        if out is not None and out.fileno() >= 0:
            return {"stdout": out, "stderr": out}
    except Exception:
        pass
    return {}


def banner(txt):
    line = "─" * 68
    print(f"\n{line}\n{txt}\n{line}", flush=True)


def _repeat_key(inbox):
    cfg = vision.config(refresh=True)
    model_version = "|".join((str(cfg.get('enabled')), str(cfg.get('mode') or ''),
                              str(cfg.get('base_url') or ''), str(cfg.get('model') or ''),
                              vision._prompt(), vision.SEAL_PROMPT,
                              missing_recheck.VERSION, manual_recheck.VERSION))
    return repeat_review.batch_fingerprint(inbox, review.RULE_VERSION,
                                           docx_convert.cache_version(), model_version)


def main():
    paths.ensure_dirs()
    if '--retry-failed' in sys.argv:
        return retry_failed()
    from batch_input import resolve_roster
    roster = resolve_roster(paths.INBOX_DIR, paths.CACHE_DIR)
    if not roster.get('ok'):
        print(roster.get('msg') or roster.get('error') or '请上传本批企业名单Excel。', flush=True)
        return 2
    repeat_key = _repeat_key(paths.INBOX_DIR)
    if '--force-review' not in sys.argv:
        previous = repeat_review.lookup(paths.CACHE_DIR, repeat_key, paths.OUTPUT_DIR)
        if previous is not None:
            paths.RUN_POINTER.write_text(previous.name, encoding='utf-8')
            paths.RUN_DONE.write_text(previous.name, encoding='utf-8')
            print(f'本批材料、Excel及审查版本均未变化，打开已完成结果：{previous}', flush=True)
            return 0
    run = paths.RunLayout(paths.begin_run())
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["XSSJ_RUN_DIR"] = str(run.root)      # 后面每一步都写进同一个结果文件夹

    print("=" * 68)
    print("  武汉市创新型中小企业申报 · 形式审查智能体（区县前置）")
    print("=" * 68)
    print(f"  投料目录：{paths.INBOX_DIR}")
    print(f"  名单目录：{paths.ROSTER_DIR}")
    print(f"  结果目录：{paths.OUTPUT_DIR}")
    print(f"  这一轮的结果文件夹：{run.root.name}")
    print(f"  开始时间：{datetime.now():%Y-%m-%d %H:%M:%S}")
    print()
    print("  提示：材料只放不改；本程序不打分、不判断直通资格是否成立。")

    log = [f"运行开始 {datetime.now():%Y-%m-%d %H:%M:%S}"]
    t_all = time.time()
    validate_failed = False

    for title, argv in STEPS:
        banner(title)
        t0 = time.time()
        try:
            rc = subprocess.call(_py_cmd(argv[0], argv[1:]),
                                 cwd=str(paths.APP_ROOT), env=env,
                                 creationflags=_hidden_flags(), **_child_stdio())
        except KeyboardInterrupt:
            print("\n已手动中断。")
            return 130
        dt = time.time() - t0
        log.append(f"{title} -> 返回码 {rc}，用时 {dt:.1f}s")
        print(f"　（本步用时 {dt:.0f} 秒）", flush=True)
        if rc != 0 and argv[0] == "validate_handoff.py":
            # 交接包不合契约：看板/汇总表照出（业务上还要用），但整体返回码带错，
            # 并在最后明确提示，绝不把不合契约的数据包当成正常结果交出去。
            validate_failed = True
            print("\n！交接包校验没通过（不影响看板，但这份数据包不要直接交打分端）。")
        elif rc != 0:
            print(f"\n步骤执行失败（返回码 {rc}），结果可能不完整。请将运行日志提供给系统管理员。")
            log.append(f"中止：{title} 返回码 {rc}")
            _write_log(log, paths.current_run_dir() or run.root)
            return rc
        if argv[0] == "ingest.py" and not _has_materials():
            banner("没有找到材料")
            print("  「1 申报材料」里没有材料（PDF / Word / 图片 / 压缩包都行）。")
            print("  请将企业材料放入「1 申报材料」后，重新执行审查。")
            log.append("中止：投料目录里没有材料")
            _write_log(log, paths.current_run_dir() or run.root)
            return 0

    banner("最后一步　生成审查成果")
    rc = subprocess.call(_py_cmd("report.py", [] if '--no-open-report' in sys.argv else ["--open"]),
                         cwd=str(paths.APP_ROOT), env=env,
                         creationflags=_hidden_flags(), **_child_stdio())
    log.append(f"出三件套 -> 返回码 {rc}")
    run = paths.RunLayout(paths.current_run_dir() or run.root)   # 名字里补上了家数

    total = time.time() - t_all
    print()
    print("=" * 68)
    print(f"  审查执行完成，总用时 {total / 60:.1f} 分钟（{total:.0f} 秒）")
    print(f"  本批次结果目录：{run.root}")
    print("    看板.html          审查总览（已自动打开）")
    print("    汇总表.xlsx        能转发、能存档")
    print("    证据页\\            逐家逐项，点击「查看原件」定位 PDF 指定页")
    print("    结论单\\            一家一页的结论")
    print("    数据包（给打分端）\\  交接包与运行日志（业务上无需打开）")
    print(f"  历史结果目录：{paths.OUTPUT_DIR}")
    print()
    print("  下一批次材料导入方式：")
    print("    · 每批都要把申报系统导出的企业名单 Excel 和材料一起放进来。")
    print("    · 如需为新批次单独生成结果，请先清空「1 申报材料」中的本批次材料，再导入新批次。")
    print("    · 如未清空，新材料将与原有材料一并重新审查，")
    print("      结果将包含原有企业（已有文本识别缓存，无需重复识别）。")
    print("=" * 68)
    if validate_failed:
        print("  ！注意：审查数据校验未通过，数据包不得直接提交打分端。")
        print("  看板、汇总表、证据页、结论单都是好的，可以先看；把报错发给技术人员修。")
    log.append(f"运行结束，总用时 {total:.1f}s"
               + ("；交接包校验未通过" if validate_failed else ""))
    _write_log(log, run.root)
    state = batch_state.load(run.root)
    if state:
        print('批次状态：%s；失败企业可在结果页面单独补审。' % batch_state.status(state), flush=True)
    if rc == 0 and not validate_failed and (not state or batch_state.status(state) == '审查完成'):
        repeat_review.save(paths.CACHE_DIR, repeat_key, run.root)
    return 2 if validate_failed else rc


def retry_failed():
    """Resume a saved batch without re-ingesting or re-reading another roster."""
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--retry-failed', required=True, type=Path)
    parser.add_argument('--only', action='append', default=[])
    args = parser.parse_args()
    root = args.retry_failed.resolve()
    if root.parent != paths.OUTPUT_DIR.resolve() or not batch_state.load(root):
        raise ValueError('补审目录不是已保存的本机结果批次')
    paths.RUN_POINTER.write_text(root.name, encoding='utf-8')
    env = dict(os.environ, XSSJ_RUN_DIR=str(root), PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    commands = [('run_review.py', sys.argv[1:]), ('validate_handoff.py', []), ('report.py', [])]
    for name, arguments in commands:
        rc = subprocess.call(_py_cmd(name, arguments), cwd=str(paths.APP_ROOT), env=env,
                             creationflags=_hidden_flags(), **_child_stdio())
        if rc:
            print('补审结果处理失败，请查看日志；原已完成企业结果保留。', flush=True)
            return rc
    print('批次状态：%s' % batch_state.status(batch_state.load(root)), flush=True)
    return 0


def _write_log(log, root=None):
    try:
        run = paths.RunLayout(root) if root else paths.layout()
        if run is None:
            return
        run.data_pkg.mkdir(parents=True, exist_ok=True)
        run.run_log.write_text("\n".join(log) + "\n", encoding="utf-8")
    except Exception:
        pass


def _has_materials() -> bool:
    """投料目录里到底有没有材料（ingest 之后查台账）。"""
    p = paths.CACHE_DIR / "docs_raw.json"
    try:
        return bool(json.load(open(p, encoding="utf-8")))
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main())
