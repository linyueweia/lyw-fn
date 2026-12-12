#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""payload-inject.py —— 把 u-boot 载荷精确写进镜像的 [17408B, window) 窗口。

为什么这段单独成文件
--------------------
四个板仓原先各写一份内联 python heredoc，其中三份只断言「RKNS/FIT 在」，
没有一份断言**镜像尺寸不变**（写超了会把镜像撑大，写偏了会把 GPT 备份表
踩掉）。这里统一成一条硬约束：

  · 起点只能是 17408（LBA34 = GPT 主分区项区结束），否则先报错；
  · 写入长度必须正好 = window - offset，多一字节少一字节都失败；
  · 写完镜像文件大小必须不变（写到末尾之外会撑大镜像，GPT 备份表会错位）；
  · GPT 头 / RKNS / FIT 三个魔数必须在位（写错窗口的典型症状是它们消失）。

用法
----
  payload-inject.py --img IMG --payload P [--window 16777216] [--offset 17408]
                    [--require "RKNS@0x8000" --require "FIT@0x800000"]
                    [--pad]        # 载荷短于窗口时补 0xFF 到窗口尾（T68M/K1 的 32MiB 件）
"""
from __future__ import annotations

import argparse
import os
import sys

MAGICS = {"GPT": (512, b"EFI PART"), "RKNS": (0x8000, b"RKNS"), "FIT": (0x800000, b"\xd0\x0d\xfe\xed")}


def die(msg):
    print(f"✗ {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--img", required=True)
    ap.add_argument("--payload", required=True)
    ap.add_argument("--offset", type=int, default=17408)
    ap.add_argument("--window", type=int, required=True)
    ap.add_argument("--require", action="append", default=[])
    ap.add_argument("--pad", action="store_true", help="载荷短于窗口时补 0xFF 填满")
    ap.add_argument("--src-offset", type=int, default=0,
                    help="载荷文件里有效数据的起点（32MiB 全量前缀件要 17408，头部是 GPT 区）")
    ap.add_argument("--trim", action="store_true", help="载荷长于窗口时截到窗口尾（32MiB 件从 LBA34 写会溢出 17408B 进 p1）")
    a = ap.parse_args()

    if a.offset != 17408:
        die(f"--offset={a.offset}：窗口起点必须是 17408（LBA34），否则会踩分区项区")
    need = a.window - a.offset
    if need <= 0:
        die(f"window={a.window} 必须大于 offset={a.offset}")

    size0 = os.path.getsize(a.img)
    payload = open(a.payload, "rb").read()
    if a.src_offset:
        if len(payload) <= a.src_offset:
            die(f"载荷 {len(payload)} B 不足以跳过 src-offset={a.src_offset}")
        payload = payload[a.src_offset:]
    if len(payload) > need:
        if not a.trim:
            die(f"载荷 {len(payload)} B 超出窗口 {need} B —— 会覆盖基镜像的分区数据"
                f"（确认多余的尾巴是填充而非有效数据后再加 --trim）")
        print(f"  · 载荷 {len(payload)} B 截到窗口尾 {need} B（多出的 {len(payload)-need} B 是填充）",
              file=sys.stderr)
        payload = payload[:need]
    if len(payload) < need:
        if not a.pad:
            die(f"载荷 {len(payload)} B < 窗口 {need} B —— 窗口没填满，u-boot 会在半截处开始执行"
                f"（要么换足量载荷，要么显式 --pad）")
        payload = payload + b"\xff" * (need - len(payload))

    with open(a.img, "r+b") as f:
        f.seek(a.offset)
        f.write(payload)

    size1 = os.path.getsize(a.img)
    if size1 != size0:
        die(f"注入后镜像尺寸变了 {size0} → {size1}（写到了镜像末尾之外，GPT 备份表会错位）")

    head = open(a.img, "rb").read(a.window + 8)
    for name, (off, magic) in MAGICS.items():
        got = head[off:off + len(magic)]
        if got != magic:
            die(f"{name} 魔数不在位（0x{off:x} 处读到 {got!r}）—— 窗口位置或载荷格式不对")
    for spec in a.require:
        name, _, arg = spec.partition("@")
        off = int(arg, 0)
        if head[off:off + 4] != MAGICS[name][1]:
            die(f"要求的 {name} 魔数不在 0x{off:x}")

    print(f"  ✓ 载荷 {len(payload)} B → [0x{a.offset:x}, 0x{a.window:x})；"
          f"GPT/RKNS/FIT 在位，镜像尺寸不变（{size1} B）")
    return 0


def run(argv):
    """跑一次 main()，返回 (rc, 输出)。selftest 靠它把同一份判据打红/打绿。"""
    import contextlib
    import io
    old = sys.argv
    sys.argv = ["payload-inject.py"] + argv
    buf = io.StringIO()
    rc = 0
    try:
        with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
            main()
    except SystemExit as e:
        rc = int(e.code or 0)
    finally:
        sys.argv = old
    return rc, buf.getvalue()


def selftest() -> int:
    """负例自测：每一条硬约束都必须「坏了会红」。

    这里刻意造**假镜像**（不需要 root、不需要真基镜像），因为真镜像跑一次要
    losetup + 下载 100+ MiB；而这段逻辑的判据全是纯文件字节运算，假件足够证明它会红。
    """
    import shutil
    import tempfile

    tmp = tempfile.mkdtemp(prefix="fn-payload-")
    fails = []

    OFFSET, WINDOW = 17408, 16777216
    NEED = WINDOW - OFFSET
    RKNS_AT, FIT_AT = 0x8000 - OFFSET, 0x800000 - OFFSET

    def payload(path, size=NEED, rkns=True, fit=True, shift=0):
        """shift=0：载荷就是窗口内容；shift=17408：载荷是「带 GPT 头的整段前缀件」。"""
        b = bytearray(size)
        if rkns and shift + RKNS_AT + 4 <= size:
            b[shift + RKNS_AT:shift + RKNS_AT + 4] = b"RKNS"
        if fit and shift + FIT_AT + 4 <= size:
            b[shift + FIT_AT:shift + FIT_AT + 4] = b"\xd0\x0d\xfe\xed"
        open(path, "wb").write(b)

    def image(path, size):
        """假镜像：GPT 主头魔数在位，其余为零。"""
        with open(path, "wb") as f:
            f.truncate(size)
            f.seek(512)
            f.write(b"EFI PART")

    stat = {"pos": 0, "neg": 0}

    def case(label, argv, want_rc, want_sub=""):
        stat["pos" if want_rc == 0 else "neg"] += 1
        rc, out = run(argv)
        if rc != want_rc:
            fails.append(f"{label}：期望 rc={want_rc}，实得 rc={rc}（{out.strip()[:160]}）")
        elif want_sub and want_sub not in out:
            fails.append(f"{label}：期望输出含 {want_sub!r}，实得 {out.strip()[:160]!r}")

    try:
        good = os.path.join(tmp, "good.bin")
        payload(good)
        img = os.path.join(tmp, "img.bin")
        image(img, 48 << 20)
        base = ["--img", img, "--payload", good, "--offset", str(OFFSET), "--window", str(WINDOW)]

        case("正例（足量载荷）", base, 0, "镜像尺寸不变")
        if os.path.getsize(img) != 48 << 20:
            fails.append("正例跑完镜像尺寸变了")

        case("起点不是 17408", ["--img", img, "--payload", good,
                             "--offset", "16384", "--window", str(WINDOW)], 1, "17408")

        small = os.path.join(tmp, "small.bin")
        payload(small, size=NEED - 4_000_000)          # 短了 4MB，但仍含两个魔数
        case("载荷短于窗口且没 --pad", ["--img", img, "--payload", small,
                                   "--window", str(WINDOW)], 1, "没填满")
        case("载荷短 + --pad", ["--img", img, "--payload", small, "--pad",
                             "--window", str(WINDOW)], 0)

        big = os.path.join(tmp, "big.bin")
        payload(big, size=32 << 20)                    # 32MiB，窗口口径（魔数按窗口算）
        case("32MiB 件直接喂（会长出窗口）", ["--img", img, "--payload", big,
                                       "--window", str(WINDOW)], 1, "超出窗口")
        case("32MiB 件 + --trim", ["--img", img, "--payload", big, "--trim",
                                 "--window", str(WINDOW)], 0, "截到窗口尾")
        # 32MiB 板的真实形态：window=33554432，载荷是「带 GPT 头的整段前缀件」
        full = os.path.join(tmp, "full.bin")
        payload(full, size=32 << 20, shift=OFFSET)
        case("整段前缀件 + --src-offset 17408（不 trim 也正好）",
             ["--img", img, "--payload", full, "--src-offset", str(OFFSET),
              "--window", str(32 << 20)], 0)
        case("整段前缀件不带 --src-offset（头部 GPT 区被当载荷写进去）",
             ["--img", img, "--payload", full, "--window", str(32 << 20)], 1)

        nor = os.path.join(tmp, "norkns.bin")
        payload(nor, rkns=False)
        case("载荷缺 RKNS 魔数", ["--img", img, "--payload", nor,
                              "--window", str(WINDOW)], 1, "RKNS")

        nofit = os.path.join(tmp, "nofit.bin")
        payload(nofit, fit=False)
        case("载荷缺 FIT 魔数", ["--img", img, "--payload", nofit,
                             "--window", str(WINDOW)], 1, "FIT")

        # 最狠的一条：窗口比镜像还长 —— 写下去会把镜像撑大，GPT 备份表错位
        tiny = os.path.join(tmp, "tiny.img")
        image(tiny, 4 << 20)
        case("窗口超出镜像末尾（尺寸必变）", ["--img", tiny, "--payload", good,
                                     "--window", str(WINDOW)], 1, "尺寸变了")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print(f"✓ payload-inject 自测通过（正例 {stat['pos']} / 负例 {stat['neg']}）")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    sys.exit(main())
