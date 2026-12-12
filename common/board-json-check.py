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


def _selftest() -> int:
    """造两块假板：一块 timer 带 delay（该绿），一块 timer 不带（必须红，且话要说清楚）。

    为什么这条自测必须存在：AI733 的绿灯在实机上常亮不闪，而**所有门禁都是绿的** ——
    判 DTB 里有 trigger=timer、判 board.json 里 trigger=timer，两边都对。
    缺的那条判据是「timer 不带正 delay = 常亮」，它只能靠这个负例证明自己会红。
    """
    import contextlib
    import io as _io
    import shutil
    import tempfile

    TOML = """schema = 1
[board]
id = "bx"
[board_json]
model_id = "bx,rk3588"
model_name = "BX"
led = [%s]
"""
    fails = []
    t = tempfile.mkdtemp(prefix="bjc-")
    try:
        os.makedirs(os.path.join(t, "boards", "bx", "assets"))
        toml_line = ('{ name = "X", sysfs = "XLED", trigger = "timer", '
                     'delayon = 200, delayoff = 200 }')
        jp = os.path.join(t, "boards", "bx", "assets", "board.json")

        def run(led, line=toml_line):
            with open(os.path.join(t, "boards", "bx", "board.toml"), "w", encoding="utf-8") as f:
                f.write(TOML % line)
            with open(jp, "w", encoding="utf-8") as f:
                json.dump({"model": {"id": "bx,rk3588", "name": "BX"}, "led": led}, f)
            err, out = _io.StringIO(), _io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                rc = main(["x", jp, "bx", "--root", t])
            return rc, err.getvalue() + out.getvalue()

        rc, msg = run([{"name": "X", "sysfs": "XLED", "trigger": "timer",
                        "delayon": 200, "delayoff": 200}])
        if rc != 0:
            fails.append(f"正例（timer + delayon/delayoff 200/200）被误判红：{msg.strip()}")
        rc, msg = run([{"name": "X", "sysfs": "XLED", "trigger": "timer"}])
        if rc == 0:
            fails.append("负例（timer 不带 delay = 常亮）没被抓到 —— 这条判据等于不存在")
        elif "常亮" not in msg:
            fails.append(f"负例红了但没说清原因（应提到 0/0 = 常亮）：{msg.strip()}")
        # 这一条是实机代价换来的：我们曾把字段写成 delay_on/delay_off，
        # 飞牛 led-set.service 用 jq 取 .delayon/.delayoff 取到空串，静默不写 delay，
        # 而且日志照样打 "configured successfully" —— 只有判据能抓住这个错名。
        rc, msg = run([{"name": "X", "sysfs": "XLED", "trigger": "timer",
                        "delay_on": 200, "delay_off": 200}])
        if rc == 0:
            fails.append("负例（写成 delay_on/delay_off 的错字段名）没被抓到 —— "
                         "飞牛根本读不到它，灯会常亮")
        elif "delayon" not in msg:
            fails.append(f"错字段名红了但没指出正确键名：{msg.strip()}")
        rc, msg = run(
            [{"name": "X", "sysfs": "XLED", "trigger": "heartbeat"}],
            line='{ name = "X", sysfs = "XLED", trigger = "heartbeat" }')
        if rc != 0:
            fails.append(f"heartbeat 无参被误判红（heartbeat 不需要 delay）：{msg.strip()}")
    finally:
        shutil.rmtree(t, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print("✓ board-json-check 自测通过（正例 1 / 负例 2 / heartbeat 1）")
    return 0


def main(argv) -> int:
    if "--selftest" in argv:
        return _selftest()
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

    # LED 触发器的语义坑（2026-12-12 AI733 实机：DTB 写了 timer，灯照样常亮不闪）。
    # 两层，缺一层都不闪：
    #   ① timer 的 blink_delay_on/off 没有 DT 绑定，注册时是 0/0，而 0/0 的语义是「常亮」；
    #   ② 写 delay 的是**飞牛自己的** led-set.service（/usr/trim/bin/system_setled.sh），
    #      它用 jq 取 `.delayon` / `.delayoff`（**无下划线**）。我们曾按 `delay_on` 写，
    #      它取到空串 → 一个 delay 都不写 → 常亮，而日志照样打 "configured successfully"。
    # 所以这条判据同时查「有没有正 delay」与「键名对不对」，否则一声不响地错。
    for it in d.get("led") or []:
        if not isinstance(it, dict):
            continue
        if (it.get("trigger") or "") == "timer":
            wrong = sorted(k for k in ("delay_on", "delay_off") if k in it)
            if wrong:
                errs.append(
                    f"led[{it.get('sysfs')}] 用了 {wrong} —— 飞牛 led-set.service 读的是 "
                    "delayon/delayoff（无下划线），这两个键它看不见，LED 会停在 0/0 = 常亮")
            try:
                blink = int(it.get("delayon")) > 0 and int(it.get("delayoff")) > 0
            except (TypeError, ValueError):
                blink = False
            if not blink:
                errs.append(
                    f"led[{it.get('sysfs')}] trigger=timer 但 delayon/delayoff 不是正数"
                    f"（实际 {it.get('delayon')!r}/{it.get('delayoff')!r}）"
                    " —— 内核按 0/0 = 常亮处理，灯不会闪；要么给正整数，要么改用 heartbeat")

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
