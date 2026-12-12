#!/usr/bin/env python3
"""led-gate.py —— 「DTB 里明明有 GPIO 灯，board.json 却没适配」必须判红。

## 为什么要这条判据

2026-12-12 之前，本仓对「没适配 LED 的板」是**静默放过**的：没有 board.json 的板，
生成器打一行「该板不走飞牛 led-set，跳过」就 rc=0 走了。后果是：

  · DTB 里已经写死的灯（K1 的 work-led=heartbeat、T68M 的 green:power/red:state）
    只按 DTB 初态亮着，飞牛 led-set 根本管不到它；
  · 用户看到「灯亮着」以为适配好了，其实 OTA 换固件、改基镜像、换内核之后行为不可控；
  · 这种板子编出来是绿的，装到机器上也「看起来正常」—— 静默的欠债。

「跳过 ≠ 通过」。有灯硬件就必须表态：要么 board.json 里写清怎么管，要么说清为什么不管。

## 判据分三种情形（每条都是误伤/漏判的边界）

  ① **有实质 GPIO 灯、却没声明** → 红。
     实质灯 = `compatible="gpio-leds"` 节点下，带 `label` 或 `linux,default-trigger`
     的子节点，且**节点名不是 fan**。
     为什么要「带 label 或 trigger」这个限定：厂商 DTB 常把一堆没用到的 GPIO 也塞进
     `/leds`（K1 的 gpio1a4/gpio4c4/gpio1b2… 十来个，全是 `default-state="off"` 的裸节点）。
     要求把它们全声明出来就是逼人臆造 —— 那就从「漏判」变成「造错」。
     为什么要排除 fan：K1 的 `fan` 节点挂在 `/leds` 下（`default-state="on"`），它是风扇，
     不是面板灯。把它当灯声明，飞牛会拿它去设 trigger —— 风扇启停变成闪烁。

  ② **声明了 DTB 里不存在的灯名** → 红。
     飞牛 led-set 对不存在的 `/sys/class/leds/<name>` 是**静默跳过**（`echo` 失败只打一行
     Warning，整条 LED 跳过而服务仍 success），所以名字写错在机器上看起来就是「灯不亮」，
     日志里还写着 configured successfully。名字只能从 DTB 的 label/节点名来，不能猜。

  ③ **DTB 里没有 gpio-leds、但声明了灯** → **不判红**，只提示。
     h88k 的 `blue:net` / `amber:sata` 就是这样：它 DTS 里一个 LED 节点都没有，
     那两个灯是**网卡 / SATA 驱动自己注册**到 LED class 的。拿 DTB 去否它就会把一块
     已经实机验机的板判红。判据不认识的东西不许判红 —— 只说明「无法从 DTB 验证」。

## 用法

    led-gate.py <dtb> <board.json | -    >        # '-' = 该板没有 board.json
    led-gate.py --selftest

退出码：0 = 通过；1 = 红；2 = 用法错误；3 = 缺 fdtget（device-tree-compiler）
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

# 排除的节点名：挂在 /leds 下但不是面板灯的东西
NOT_A_PANEL_LED = {"fan"}

LED_ROOT_CANDIDATES = ("/leds", "/gpio-leds")


def _fdtget(args):
    """跑 fdtget，返回 (rc, stdout)。subprocess 直调，不经 shell —— MSYS 不会改写 /leds。"""
    p = subprocess.run(["fdtget"] + args, capture_output=True, text=True)
    return p.returncode, p.stdout.strip()


def read_leds(dtb):
    """从 DTB 读出 /leds 下全部 GPIO LED 节点：[{node,label,trigger,path}]。

    只认 `compatible = "gpio-leds"` 的节点 —— 其它（如 pinctrl 里同名 pin 组）不是 LED。
    """
    roots = []
    for path in LED_ROOT_CANDIDATES:
        rc, val = _fdtget(["-t", "s", dtb, path, "compatible"])
        if rc == 0 and val == "gpio-leds":
            roots.append(path)
    out = []
    for path in roots:
        rc, listing = _fdtget(["-l", dtb, path])
        if rc != 0:
            continue
        for node in listing.splitlines():
            node = node.strip()
            if not node:
                continue
            sub = "%s/%s" % (path, node)
            _, label = _fdtget(["-t", "s", dtb, sub, "label"])
            _, trig = _fdtget(["-t", "s", dtb, sub, "linux,default-trigger"])
            out.append({"node": node, "label": label or None,
                        "trigger": trig or None, "path": sub})
    return out


def is_panel_led(item):
    """实质面板灯：不是 fan，且带 label 或默认触发器（裸 GPIO 测试节点不算）。"""
    if item["node"].lower() in NOT_A_PANEL_LED:
        return False
    return bool(item["label"] or item["trigger"])


def led_name(item):
    """内核 LED class 的名字：有 label 用 label，否则节点名。"""
    return item["label"] or item["node"]


def judge(leds, declared, has_board_json):
    """纯判据。返回 (reds, notes) —— 两个字符串列表。

    提成纯函数是为了让 --selftest 打**同一份**判据：自测另写一份实现，
    那测的就不是门禁里跑的东西了（本仓踩过：mj 的 eval 坏了而自测仍绿）。
    """
    reds, notes = [], []
    panel = [x for x in leds if is_panel_led(x)]
    all_names = {led_name(x) for x in leds}

    declared = [d for d in declared if d]

    if not leds:
        if declared:
            notes.append(
                "DTB 里没有 compatible=gpio-leds 的节点，但 board.json 声明了 %s —— "
                "无法用 DTB 交叉验证。两种可能：① 灯由驱动注册到 LED class（h88k 的 "
                "blue:net / amber:sata 来自网卡与 SATA 驱动）；② 本板 DTS 漏了 gpio-leds 节点。"
                "按「判据不认识的不判红」放行，但要实机 ls /sys/class/leds 确认那些名字真的在"
                % ", ".join(declared))
        else:
            notes.append("DTB 无 gpio-leds 节点，board.json 也未声明 LED —— 该板无 GPIO 面板灯")
        return reds, notes

    # ① 有实质灯，却没声明
    if panel and not declared:
        where = "board.json 不存在" if not has_board_json else "board.json 未声明 led 段（或为空）"
        reds.append(
            "%s，但 DTB 里有 %d 个 GPIO 面板灯：%s —— 没适配。"
            "这些灯只按 DTB 里写死的初态/触发器亮，飞牛 led-set 管不到；"
            "OTA 换基镜像或换内核后行为不可控。要么在 board.json 的 led[] 里声明怎么管，"
            "要么在 board.toml 里写清为什么不管"
            % (where, len(panel),
               ", ".join("%s(trigger=%s)" % (led_name(x), x["trigger"] or "-") for x in panel)))
        return reds, notes

    # ② 声明了 DTB 里没有的灯名
    if declared:
        miss = [d for d in declared if d not in all_names]
        if miss:
            reds.append(
                "board.json 声明的 LED 名 %s 在 DTB 里不存在（DTB 里可用的是：%s）。"
                "飞牛 led-set 对不存在的 /sys/class/leds/<名> 是**静默跳过** —— "
                "日志照样 configured successfully，灯就是不亮。名字只能取自 DTB 的 label 或节点名"
                % (", ".join(miss), ", ".join(sorted(all_names)) or "（无）"))
        extra = [d for d in declared if d in all_names
                 and d not in {led_name(x) for x in panel}]
        if extra:
            notes.append(
                "board.json 声明的 %s 在 DTB 里存在但不是实质面板灯（无 label/无默认触发器，"
                "或是 fan）—— 允许，但如果它其实是风扇，飞牛会拿它做闪烁" % ", ".join(extra))

    if not reds:
        notes.append("DTB 的 %d 个 GPIO 面板灯与 board.json 声明一致：%s"
                     % (len(panel), ", ".join(led_name(x) for x in panel)))
    return reds, notes


# ── 自测：正例绿、负例红，且读层不能永远返回空 ────────────────────────────
def _selftest():
    fails = []

    def sp(m):
        print("  ✓ " + m)

    def sf(m):
        print("  ✗ " + m)
        fails.append(m)

    def want(label, got_red, expect_red):
        if bool(got_red) == expect_red:
            sp(label)
        else:
            sf("%s（期望%s，实得%s）" % (label, "红" if expect_red else "绿",
                                        "红" if got_red else "绿"))

    def L(node, label=None, trig=None):
        return {"node": node, "label": label, "trigger": trig, "path": "/leds/" + node}

    print("==== led-gate 负例自测 ====")
    print("--- ① 有实质灯没声明 → 必须红")
    k1 = [L("gpio1a4"), L("gpio1b0"), L("fan"), L("work-led", trig="heartbeat"), L("gpio1d4")]
    reds, _ = judge(k1, [], has_board_json=False)
    want("K1 形态（work-led 未声明，board.json 都没有）", reds, True)
    reds, _ = judge(k1, [], has_board_json=True)
    want("K1 形态（有 board.json 但 led 段为空）", reds, True)
    reds, _ = judge([L("work-led", trig="heartbeat")], ["work-led"], has_board_json=True)
    want("K1 形态已适配（声明 work-led）", reds, False)

    print("--- ② 声明了 DTB 里没有的灯名 → 必须红")
    t68m = [L("power", "green:power"), L("state", "red:state")]
    reds, _ = judge(t68m, ["green:power", "red:state"], has_board_json=True)
    want("T68M 用 label 名声明（正确）", reds, False)
    reds, _ = judge(t68m, ["power", "state"], has_board_json=True)
    want("T68M 错用节点名而非 label（red:state 才是 sysfs）", reds, True)
    reds, _ = judge(t68m, ["green:power", "green:led"], has_board_json=True)
    want("T68M 有一个名字臆造", reds, True)

    print("--- ③ 全是噪音节点（裸 GPIO + fan）→ 不许判红，否则逼人臆造")
    noise = [L("gpio1a4"), L("gpio4c4"), L("fan")]
    reds, _ = judge(noise, [], has_board_json=False)
    want("只有 get-default-state=off 的裸节点和 fan", reds, False)

    print("--- ④ DTB 无 gpio-leds 但声明了灯（h88k 驱动注册）→ 不许判红")
    reds, notes = judge([], ["blue:net", "amber:sata"], has_board_json=True)
    want("h88k 形态", reds, False)
    if notes and "驱动" in notes[0]:
        sp("h88k 形态有「DRIVER 注册、无法从 DTB 验证」的说明")
    else:
        sf("h88k 形态没有说明，等于静默放行")
    reds, _ = judge([], [], has_board_json=False)
    want("无灯也无声明", reds, False)

    print("--- ⑤ 读层不能永远返回空（否则上面全绿都是假的）")
    if not shutil.which("fdtget"):
        sf("缺 fdtget（device-tree-compiler）—— 读层无法自测，CI 必须装 device-tree-compiler")
    else:
        t = tempfile.mkdtemp()
        try:
            dts = os.path.join(t, "t.dts")
            dtb = os.path.join(t, "t.dtb")
            with open(dts, "w", encoding="utf-8") as f:
                f.write('/dts-v1/;\n/ {\n\tleds {\n\t\tcompatible = "gpio-leds";\n'
                        '\t\twork-led {\n\t\t\tlinux,default-trigger = "heartbeat";\n'
                        '\t\t\tgpios = <0>;\n\t\t};\n\t\tfan {\n\t\t\tdefault-state = "on";\n'
                        '\t\t\tgpios = <1>;\n\t\t};\n\t};\n};\n')
            r = subprocess.run(["dtc", "-I", "dts", "-O", "dtb", dts, "-o", dtb],
                               capture_output=True, text=True)
            if r.returncode != 0:
                sf("dtc 编不出测试 DTB：%s" % r.stderr.strip()[:120])
            else:
                got = read_leds(dtb)
                names = [x["node"] for x in got]
                if names == ["work-led", "fan"]:
                    sp("fdtget 读层读到 work-led + fan（顺序与输出一致）")
                else:
                    sf("读层读到 %r，期望 ['work-led', 'fan']" % names)
                trig = next((x["trigger"] for x in got if x["node"] == "work-led"), None)
                if trig == "heartbeat":
                    sp("读层取到 work-led 的 linux,default-trigger=heartbeat")
                else:
                    sf("读层没取到 trigger（实得 %r）—— 实质灯会被漏判成噪音" % trig)
                reds, _ = judge(got, [], has_board_json=False)
                want("读出来的真 DTB 直接过判据 → 红", reds, True)
        finally:
            shutil.rmtree(t, ignore_errors=True)

    print()
    if fails:
        print("✗ led-gate 自测失败：%d 项" % len(fails))
        return 1
    print("✓ led-gate 自测通过（未适配红 / 名字错红 / 噪音不误伤 / 驱动灯不误伤 / 读层非空）")
    return 0


def main(argv):
    if "--selftest" in argv:
        return _selftest()
    args = [a for a in argv[1:] if not a.startswith("--")]
    if len(args) != 2:
        print("用法: led-gate.py <dtb> <board.json|->  |  led-gate.py --selftest",
              file=sys.stderr)
        return 2
    dtb, bj = args
    if not os.path.exists(dtb):
        print("✗ LED 判据无法执行：DTB 不存在 %s" % dtb, file=sys.stderr)
        return 1
    if not shutil.which("fdtget"):
        print("✗ LED 判据无法执行：缺 fdtget（装 device-tree-compiler）。"
              "工具缺失不能静默降级成通过", file=sys.stderr)
        return 3

    declared, has_bj = [], bj != "-" and os.path.exists(bj)
    if has_bj:
        try:
            d = json.load(open(bj, encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print("✗ LED 判据无法读 board.json: %s" % e, file=sys.stderr)
            return 1
        declared = [x.get("sysfs") for x in (d.get("led") or []) if isinstance(x, dict)]

    leds = read_leds(dtb)
    reds, notes = judge(leds, declared, has_bj)
    for n in notes:
        print("  · " + n)
    for r in reds:
        print("  ❌ " + r, file=sys.stderr)
    return 1 if reds else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
