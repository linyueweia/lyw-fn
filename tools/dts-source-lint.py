#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dts-source-lint.py —— 标准 B（DTS 全量覆盖内核源码树）静态门禁

判据：
  ① 每板 [dtb].dts 必须是源码形态：文件里必须有 `#include "rk3….dtsi"`（继承
     飞牛内核树 rk3568.dtsi / rk3588.dtsi 或其板级 dtsi），禁止 dtc 反编译 dump；
  ② 禁止 dump 指纹：compatible 里出现 `\\0` 字符串拼接（如 "kickpi,k1\\0rockchip,rk3568"）、
     或整份文件里没有任何 `#include`；
  ③ 允许的 include 链：本地 dtsi 必须真实存在于 boards/<id>/dts/，内核树 dtsi 以 rk3 开头；
  ④ DTS 语法门（common/dts-lint.py）必须通过。

用法：
  python3 tools/dts-source-lint.py
  python3 tools/dts-source-lint.py --selftest
"""
from __future__ import annotations
import os, re, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "common"))
import board as B  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "tools"))
import importlib.util
spec = importlib.util.spec_from_file_location("dts_lint", os.path.join(ROOT, "common", "dts-lint.py"))
dts_lint = importlib.util.module_from_spec(spec); spec.loader.exec_module(dts_lint)  # type: ignore


def check_dts(bid, path, board_dir):
    errs = []
    txt = open(path, encoding="utf-8", errors="replace").read()
    incs = re.findall(r'^\s*#\s*include\s+"([^"]+)"', txt, re.M)
    rk_incs = [x for x in incs if os.path.basename(x).startswith("rk3")]
    if not rk_incs:
        errs.append(f"[{bid}] {os.path.basename(path)} 没有 #include \"rk3….dtsi\" —— 不是源码形态（疑似 dump）")
    if re.search(r'compatible\s*=\s*"[^"\n]*\\0', txt):
        errs.append(f"[{bid}] {os.path.basename(path)} compatible 里含 \\0 拼接 —— 这是 dtc 反编译 dump 的指纹")
    if "/dts-v1/;" not in txt and "/plugin/;" not in txt:
        errs.append(f"[{bid}] {os.path.basename(path)} 缺 /dts-v1/;")
    for inc in incs:
        if inc.startswith("rk3"):
            continue
        if "/" not in inc and not os.path.isfile(os.path.join(board_dir, "dts", inc)):
            # 允许内核树里别的 dts（rk3588s-lubancat-4.dts 等）与 dt-bindings
            if not os.path.basename(inc).startswith("rk3"):
                errs.append(f"[{bid}] include {inc!r} 在 boards/{bid}/dts/ 下不存在")
    for ln, col, msg in dts_lint.lint(path):
        errs.append(f"[{bid}] {os.path.basename(path)}:{ln}:{col} {msg}")
    return errs


def check_board(bid, root=ROOT):
    bd = os.path.join(root, "boards", bid)
    c = B.load(bid, os.path.join(root, "boards"))
    dts = (c.get("dtb") or {}).get("dts", "")
    if not dts:
        return [f"[{bid}] 缺 [dtb].dts"]
    p = os.path.join(bd, dts)
    if not os.path.isfile(p):
        return [f"[{bid}] dts 不存在: {dts}"]
    return check_dts(bid, p, bd)


def selftest():
    fails = []
    t = tempfile.mkdtemp(prefix="dts-src-")
    try:
        good = os.path.join(t, "good.dts")
        open(good, "w").write('/dts-v1/;\n#include "rk3568.dtsi"\n&gmac0 { status = "okay"; };\n')
        if check_dts("t", good, t):
            fails.append("正例被误判：" + str(check_dts("t", good, t)))
        dump = os.path.join(t, "dump.dts")
        open(dump, "w").write('/dts-v1/;\n/ {\n\tcompatible = "x,y\\0rockchip,rk3568";\n}\n')
        e = " ".join(check_dts("t", dump, t))
        if "没有 #include" not in e or "\\0 拼接" not in e:
            fails.append("dump 负例没抓到：" + e)
    finally:
        import shutil; shutil.rmtree(t, ignore_errors=True)
    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print("✓ dts-source-lint 自测通过（正例 1 / 负例 1）")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    errs = []
    for bid in B.boards():
        errs += check_board(bid)
    for e in errs:
        print("✗ " + e, file=sys.stderr)
    if errs:
        return 1
    print(f"✓ 标准 B DTS 源码形态通过（{len(B.boards())} 板：全部 #include 飞牛内核 SoC dtsi，无 dump）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
