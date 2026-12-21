# -*- coding: utf-8 -*-
"""按《接口契约》formal_review.v1 schema 校验全部交接包（含合集）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from precheck import paths

import jsonschema

ROOT = paths.APP_ROOT
SCHEMA = json.load(open(ROOT / "contract" / "formal_review.v1.schema.json", encoding="utf-8"))
_run = paths.layout()
HD = _run.handoff if _run else None
if HD is None or not HD.exists():
    print("还没跑过审查（找不到结果文件夹），先跑 run_review.py。")
    sys.exit(1)

ok, bad = 0, []
for f in sorted(HD.glob("*.json")):
    if f.name.startswith("_"):
        continue
    data = json.load(open(f, encoding="utf-8"))
    try:
        jsonschema.validate(data, SCHEMA)
        ok += 1
    except jsonschema.ValidationError as e:
        bad.append((f.name, e.message, list(e.absolute_path)))

allw = {"type": "array", "items": SCHEMA}
all_bad = False
try:
    jsonschema.validate(json.load(open(HD / "_all.json", encoding="utf-8")), allw)
    print("合集 _all.json: 校验通过")
except jsonschema.ValidationError as e:
    all_bad = True
    print("合集 _all.json 校验失败:", e.message, list(e.absolute_path))

print(f"单份交接包：校验通过 {ok} / {ok + len(bad)}")
for name, msg, path in bad:
    print(f"  ✗ {name}: {msg} @ {path}")

# 校验失败必须让上层看得见（以前无论对错都返回 0，这个闸门等于是虚的）：
# 交接包不合契约，打分端会直接跑不起来，不能悄悄放过去。
if bad or all_bad:
    print("")
    print("！交接包校验没通过：上面的条目不符合《形式审查-打分 接口契约》schema。")
    print("  这一轮的数据包不要直接交给打分端，请把上面的报错发给技术人员。")
    sys.exit(2)
