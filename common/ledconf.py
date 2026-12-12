#!/usr/bin/env python3
"""从 board.json 的 led[] 推导「需要预加载的 ledtrig 模块」，生成两件并落进 rootfs。

    <rootfs>/etc/modules-load.d/fnos-ledtrig.conf
    <rootfs>/etc/systemd/system/led-set.service.d/10-after-ledtrig-module.conf

## 为什么这是通用件，而不是某一板的板级件

飞牛自带 `led-set.service` → `/usr/trim/bin/system_setled.sh`，它读 `/boot/board.json`
的 `led[]` 去设 LED（trigger / delayon / delayoff / default …）。也就是说 **LED 由飞牛管**，
本仓不再自带任何灯脚本。但飞牛那套缺两环，且缺了会静默失败：

1. **它不 modprobe 触发器模块**。`echo "$trigger" > .../trigger` 返回非 0 时，它只打
   `Warning: Skipping trigger '<t>' ... due to missing kernel module` 然后整条跳过，
   而服务状态仍是 success —— 灯停在 trigger=none，看起来就是"不亮/常亮"。
2. **它与 `systemd-modules-load.service` 之间没有 ordering**（两者都只是 sysinit.target
   的 Wants），并行启动时 led-set 可能抢在前面。

所以「凡 trigger 在内核里是模块」的板，都必须补这两件。这是**由 board.json 决定的**，
不是由板名决定的 —— 于是把它做成构建期自动生成：声明什么 trigger，就加载什么模块，
板级零声明。将来任何板（含新板）只要 board.json 写了 timer/oneshot/netdev…，自动生效。

## 名单出处

官方内核 `config-6.18.18.c1202-trim`（TF 飞牛 /boot 下实测）：

    =m : timer oneshot transient backlight gpio camera netdev pattern tty
    =y : disk-activity disk-read disk-write mtd nand-disk heartbeat cpu cpu0..cpu7
         activity default-on panic

名单之外的 trigger 一律判红 —— 不猜。内核换了就得改这张表，而不是让它静默降级。
"""

import json
import os
import sys

MODULES = {
    "timer": "ledtrig-timer",
    "oneshot": "ledtrig-oneshot",
    "transient": "ledtrig-transient",
    "backlight": "ledtrig-backlight",
    "gpio": "ledtrig-gpio",
    "camera": "ledtrig-camera",
    "netdev": "ledtrig-netdev",
    "pattern": "ledtrig-pattern",
    "tty": "ledtrig-tty",
}

BUILTIN = {
    "none", "default-on", "heartbeat", "cpu", "activity", "panic",
    "disk-activity", "disk-read", "disk-write", "mtd", "nand-disk",
}

MLOAD = "etc/modules-load.d/fnos-ledtrig.conf"
DROPIN = "etc/systemd/system/led-set.service.d/10-after-ledtrig-module.conf"

MLOAD_BODY = """\
# 由构建期从板级 board.json 的 led[].trigger 生成（common/ledconf.py），不要手改。
# 飞牛的 led-set.service 写 trigger 时这些模块必须已在位，否则它 EINVAL 跳过整条 LED。
%s
"""

DROPIN_BODY = """\
[Unit]
# 由构建期生成（common/ledconf.py）：上面的 ledtrig 模块是 =m，必须早于 led-set 加载。
# 上游 led-set.service 与 systemd-modules-load.service 之间没有 ordering，并行会抢。
After=systemd-modules-load.service
"""


def triggers_of(data):
    """取出 led[] 里所有 trigger 的类型名（'netdev eth0 link' → 'netdev'）。"""
    out = []
    for it in data.get("led") or []:
        if not isinstance(it, dict):
            continue
        raw = (it.get("trigger") or "none").strip()
        kind = raw.split()[0] if raw else "none"
        out.append((it.get("sysfs") or it.get("name") or "?", kind))
    return out


def plan(path):
    """返回 (需要加载的模块列表, 未知触发器列表)。"""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    need, unknown = [], []
    for sysfs, kind in triggers_of(data):
        if kind in MODULES:
            need.append(MODULES[kind])
        elif kind in BUILTIN:
            continue
        else:
            unknown.append((sysfs, kind))
    return sorted(set(need)), unknown


def write(rootfs, mods):
    for rel, body in ((MLOAD, MLOAD_BODY % " ".join(mods)), (DROPIN, DROPIN_BODY)):
        p = os.path.join(rootfs, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(p, 0o644)
        print("  ✓ %s ← %s" % (rel, " ".join(mods)))


def selftest():
    import shutil
    import tempfile

    fails = []
    t = tempfile.mkdtemp(prefix="ledconf-")
    try:
        def board(led):
            p = os.path.join(t, "board.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"led": led}, f)
            return p

        def run(led, tag):
            root = os.path.join(t, "root-" + tag)
            os.makedirs(root, exist_ok=True)
            p = board(led)
            need, unknown = plan(p)
            # 自测第一次写的版本在这里无条件 write(root, need)，于是"内建"的用例
            # 也落下一个空的 modules-load.conf，被下面的断言抓住 —— 生成器不许
            # 为"不需要模块"的板凭空造一个文件（多一个文件就多一处将来会忘的东西）。
            if need and not unknown:
                write(root, need)
            return need, unknown, root

        # 1) timer = 模块 → 必须生成两件，内容是 ledtrig-timer
        need, unknown, root = run([{"sysfs": "L", "trigger": "timer"}], "timer")
        if need != ["ledtrig-timer"]:
            fails.append("timer 没推成 ledtrig-timer：%r" % (need,))
        for rel, must in ((MLOAD, "ledtrig-timer"), (DROPIN, "After=systemd-modules-load.service")):
            fp = os.path.join(root, rel)
            if not os.path.isfile(fp):
                fails.append("timer 板没生成 %s —— 灯会在开机时静默不闪" % rel)
            elif must not in open(fp, encoding="utf-8").read():
                fails.append("%s 内容缺 %r" % (rel, must))

        # 2) heartbeat / disk-activity = 内建 → 一件都不生成（多写等于凭空造依赖）
        for trig in ("heartbeat", "disk-activity", "default-on"):
            need, unknown, root = run([{"sysfs": "L", "trigger": trig}], trig)
            if need:
                fails.append("%s 是内建，不该要求模块，却推出 %r" % (trig, need))
            if os.path.exists(os.path.join(root, MLOAD)):
                fails.append("%s 是内建，不该生成 modules-load" % trig)

        # 3) 带参 trigger 只看第一个词：'netdev eth0 link rx' → ledtrig-netdev
        need, unknown, _ = run([{"sysfs": "L", "trigger": "netdev eth0 link rx"}], "netdev")
        if need != ["ledtrig-netdev"]:
            fails.append("带参 netdev 解析错：%r" % (need,))

        # 4) 名单外的 trigger 必须判红，不许静默当内建
        need, unknown, _ = run([{"sysfs": "L", "trigger": "wombat"}], "wombat")
        if not unknown:
            fails.append("名单外 trigger 'wombat' 没被判红 —— 它会静默不生效")

        # 5) 没有 led 段 → 无事可做
        need, unknown, _ = run([], "empty")
        if need or unknown:
            fails.append("无 led 段却推出了东西：%r %r" % (need, unknown))
    finally:
        shutil.rmtree(t, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print("✓ ledconf 自测通过（timer 生成 / 内建不生成 / 带参解析 / 名单外判红 / 空段）")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if len(argv) != 3:
        print("usage: ledconf.py <board_dir> <rootfs_mnt> | --selftest", file=sys.stderr)
        return 2

    board_dir, rootfs = argv[1], argv[2]
    bj = os.path.join(board_dir, "assets", "board.json")
    if not os.path.isfile(bj):
        print("· %s 无 assets/board.json → 该板不走飞牛 led-set，跳过" % board_dir)
        return 0

    need, unknown = plan(bj)
    if unknown:
        for sysfs, kind in unknown:
            print("✗ led[%s] 的 trigger=%r 不在已知名单（既不是内建也不是本仓的模块）"
                  % (sysfs, kind), file=sys.stderr)
        print("  补名单或改 trigger：common/ledconf.py 的 MODULES / BUILTIN", file=sys.stderr)
        return 1

    if not need:
        print("✓ LED trigger 全是内建（%s）→ 不需要预加载，led-set 自己就能设"
              % ", ".join(k for _, k in triggers_of(json.load(open(bj, encoding="utf-8")))))
        return 0

    print("· 需要预加载的触发器模块：%s" % " ".join(need))
    write(rootfs, need)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
