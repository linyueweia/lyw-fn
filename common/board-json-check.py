#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""board-json-check.py —— p1 /boot/board.json 的唯一判据（数据驱动）。

board.json 是飞牛用户态的唯一板级配置源：pwm-fancontrol 从它取风扇曲线，
灯控服务从它取 LED 映射。装配期必须把**板目录里那一份**原样拷进去，
并且逐字段核对 —— 一旦缺 fan 段，飞牛每次开机都会：

    Error: No fan configuration found in /boot/board.json  →  pwm-fancontrol failed

历史上正是「内联副本 + 判据同源」一起漏掉 fan 段，两头都绿。

期望值全部来自 boards/<id>/board.toml 的 [board_json]，所以本脚本里
没有任何板名，也没有任何板级常量。

用法：
  board-json-check.py <board.json> <board-id> [--root R] [--quiet]
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv) -> int:
    quiet = "--quiet" in argv
    root = ROOT
    for i, a in enumerate(argv):
        if a == "--root":
            root = argv[i + 1]
    args = [a for a in argv[1:] if not a.startswith("--")]
    # --root 的值会落进 args，剔掉它
    if "--root" in argv:
        j = argv.index("--root")
        if j + 1 < len(argv):
            args = [x for x in args if x != argv[j + 1]]
    if len(args) < 2:
        print("用法: board-json-check.py <board.json> <board-id> [--root R]", file=sys.stderr)
        return 2
    path, bid = args[0], args[1]

    sys.path.insert(0, os.path.join(root, "common"))
    from board import load  # noqa: E402

    c = load(bid, os.path.join(root, "boards"))
    spec = c.get("board_json") or {}
    errs = []

    try:
        d = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        print(f"✗ board.json 不存在: {path}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"✗ board.json 非法 JSON: {e}", file=sys.stderr)
        return 1

    model = d.get("model") or {}
    want_id = spec.get("model_id") or c.get("model_id", "")
    want_name = spec.get("model_name") or c.get("model_name", "")
    if want_id and model.get("id") != want_id:
        errs.append(f"model.id 应为 {want_id!r}（实际 {model.get('id')!r}）")
    if want_name and model.get("name") != want_name:
        errs.append(f"model.name 应为 {want_name!r}（实际 {model.get('name')!r}）")
    if not model.get("name"):
        errs.append("model.name 不能为空")

    for sect in spec.get("require", []) or []:
        if not d.get(sect):
            errs.append(f"缺 {sect} 段（飞牛用户态按它取配置，缺了对应服务必然 failed）")

    # NPU 钉核：npu[0].core_mask 必须与契约一致（运行时 fix-rknn-core.sh 读它）
    for want in spec.get("npu", []) or []:
        got = d.get("npu") or []
        key = "core_mask"
        hit = next((x for x in got if isinstance(x, dict) and x.get(key) == want.get(key)), None)
        if not hit:
            errs.append(f"npu 缺 {key}={want.get(key)!r}（缺了运行时脚本退回默认 all，"
                        f"只启用 core0 的 DTB 上会随机挑核 → job timeout）")

    for want in spec.get("led", []) or []:
        got = d.get("led") or []
        hit = next((x for x in got if x.get("sysfs") == want.get("sysfs")), None)
        if not hit:
            errs.append(f"led 缺 sysfs={want.get('sysfs')!r}")
            continue
        for k, v in want.items():
            if hit.get(k) != v:
                errs.append(f"led[{want.get('sysfs')}].{k} 应为 {v!r}（实际 {hit.get(k)!r}）")

    for want in spec.get("fan", []) or []:
        got = d.get("fan") or []
        if len(got) != 1:
            errs.append(f"fan 段应恰好 1 项（实际 {len(got)} 项）")
            break
        for k, v in want.items():
            if got[0].get(k) != v:
                errs.append(f"fan[0].{k} 应为 {v!r}（实际 {got[0].get(k)!r}）")

    if errs:
        for e in errs:
            print(f"✗ {e}", file=sys.stderr)
        return 1
    if not quiet:
        print(f"  ✓ board.json 判据通过（model={model.get('name')}，"
              f"led={len(d.get('led') or [])} fan={len(d.get('fan') or [])}）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
