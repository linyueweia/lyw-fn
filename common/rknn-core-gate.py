#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rknn-core-gate.py —— NPU 钉核声明与 DTB 核形态的一致性判据

为什么要有这条
--------------
`common/fix-rknn-core.sh` 按 `/boot/board.json` 的 `npu[0].core_mask` 把 rknnlite
的默认 core_mask 钉成 `NPU_CORE_ALL` 或 `NPU_CORE_0`。**钉错了不会报错，只会静默超时**：

  · DTB 只启用 core0，却钉 ALL → 驱动挑 core1/2，完成中断永不触发
    → 每次等满 142s → RKNPU job timeout → soft reset 死循环（H88K 2026-10-28 实测）；
  · DTB 三核全开，却钉 CORE_0 → 只跑单核，推理吞吐掉 ~22%（9.41 → 7.32 inf/s）。

所以「契约里的 core_mask」必须与「DTB 实际暴露的核」绑在一起判 —— 这条判据就是那根绑带。
它同时管住另一个坑：两块板各抄一份钉核脚本、注释还互相矛盾（合并前的真实状态）。

用法
----
  rknn-core-gate.py <dtb> <all|core0> [--quiet]
  退出码 0 = 一致；1 = 不一致或读不到

判据（只认 DTB 实际内容，不认 DTS 注释里的说法）
  · all   ⇒ 三核必须都可用：主节点 reg ≥ 3 段，**或** 分核节点 fdac/fdad 都 okay
  · core0 ⇒ 只能一核可用：主节点 reg == 1 段，**且** 分核节点不存在或 disabled
"""
from __future__ import annotations

import subprocess
import sys

MAIN = "/npu@fdab0000"
CORE1 = "/npu@fdac0000"
CORE2 = "/npu@fdad0000"


def fdtget(args):
    try:
        r = subprocess.run(["fdtget"] + args, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    except FileNotFoundError:
        raise SystemExit("✗ 需要 fdtget（apt-get install device-tree-compiler）")


def reg_segments(dtb, node):
    v = fdtget(["-t", "x", dtb, node, "reg"])
    if not v:
        return 0
    # reg 是 <addr_hi addr_lo size_hi size_lo> 的重复；RK3588 上每段 4 个 u32
    n = len(v.split())
    return n // 4


def status(dtb, node):
    return (fdtget(["-t", "s", dtb, node, "status"]) or "").strip()


def check(dtb, want):
    segs = reg_segments(dtb, MAIN)
    if segs == 0:
        return [f"读不到 {MAIN} 的 reg —— 不是 RK3588 的 NPU DTB？"]

    st1, st2 = status(dtb, CORE1), status(dtb, CORE2)
    live = segs >= 3 or (st1 == "okay" and st2 == "okay")
    if want == "all":
        if not live:
            return [f"契约声明 core_mask=all，但 DTB 只暴露 {segs} 段 reg、"
                    f"分核 fdac={st1 or '<无>'}/fdad={st2 or '<无>'} —— "
                    f"钉 ALL 会挑到不存在的核 → job timeout 死循环"]
        return []
    if want == "core0":
        if live:
            return [f"契约声明 core_mask=core0，但 DTB 暴露了 {segs} 段 reg"
                    f"（分核 fdac={st1 or '<无>'}/fdad={st2 or '<无>'}）—— "
                    f"三核可用却只钉单核，推理吞吐白掉 ~22%"]
        return []
    return [f"core_mask={want!r} 只接受 all / core0"]


def selftest():
    """用 dtc 造三份最小 DTB 做正/负例；没有 dtc 就明确跳过（不报绿）。"""
    import os
    import shutil
    import tempfile

    if not shutil.which("dtc"):
        print("· 跳过：本机无 dtc（CI 装了 device-tree-compiler，必跑）")
        return 0

    tmp = tempfile.mkdtemp(prefix="fn-rknn-")
    fails = 0

    def build(name, body):
        src = os.path.join(tmp, name + ".dts")
        dtb = os.path.join(tmp, name + ".dtb")
        open(src, "w", encoding="utf-8").write(
            "/dts-v1/;\n/ {\n" + body + "\n};\n")
        r = subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", dtb, src],
                           capture_output=True)
        return dtb if r.returncode == 0 else None

    def case(label, dtb, want, expect_ok):
        nonlocal fails
        errs = check(dtb, want) if dtb else ["构造失败"]
        good = not errs
        mark = "✅" if good == expect_ok else "❌"
        if good != expect_ok:
            fails += 1
        print(f"  {mark} {label}" + ("" if good == expect_ok else f"（{errs[:1]}）"))

    try:
        tri = build("tri", """
    npu@fdab0000 {
        reg = <0x0 0xfdab0000 0x0 0x10000>, <0x0 0xfdac0000 0x0 0x10000>,
              <0x0 0xfdad0000 0x0 0x10000>;
        interrupts = <0 110 4 0>, <0 111 4 0>, <0 112 4 0>;
    };
    npu@fdac0000 { status = "disabled"; };
    npu@fdad0000 { status = "disabled"; };""")
        one = build("one", f"""
    npu@fdab0000 {{ reg = <0x0 0xfdab0000 0x0 0x10000>; }};
    npu@fdac0000 {{ status = "disabled"; }};
    npu@fdad0000 {{ status = "disabled"; }};""")
        split = build("split", """
    npu@fdab0000 { reg = <0x0 0xfdab0000 0x0 0x10000>; };
    npu@fdac0000 { status = "okay"; };
    npu@fdad0000 { status = "okay"; };""")

        case("三核聚合 + 契约 all → 放行", tri, "all", True)
        case("三核聚合 + 契约 core0 → 判红（白掉 22% 吞吐）", tri, "core0", False)
        case("单核 + 契约 core0 → 放行", one, "core0", True)
        case("单核 + 契约 all → 判红（挑不到核 → job timeout）", one, "all", False)
        case("三节点分开全开 + 契约 all → 放行", split, "all", True)
        case("契约值非法 → 判红", tri, "auto", False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print("✗ rknn-core-gate 自测失败")
        return 1
    print("✓ rknn-core-gate 自测通过（6 例）")
    return 0


def main():
    if "--selftest" in sys.argv[1:]:
        return selftest()
    argv = [a for a in sys.argv[1:] if a != "--quiet"]
    if len(argv) < 2:
        print("用法: rknn-core-gate.py <dtb> <all|core0> [--quiet]", file=sys.stderr)
        return 2
    dtb, want = argv[0], argv[1]
    errs = check(dtb, want)
    if "--quiet" not in sys.argv:
        for e in errs:
            print(f"  ✗ {e}", file=sys.stderr)
        if not errs:
            print(f"  ✓ NPU 核形态与契约一致：core_mask={want}")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
