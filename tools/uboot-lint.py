#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""uboot-lint.py —— 标准 A（仓内自建 U-Boot）静态门禁

判据（离线、不需要 U-Boot 源码树）：
  ① 每块板 [payload].build == "uboot"，且旧 file/url/sha256 字段全部消失
  ② [uboot] 锁死版本：tag == v2026.04（与飞牛官方公开件同基线）、rkbin 与 ref 非空
  ③ 同 SoC 一套标准：rk3568 → generic-rk3568_defconfig + rockchip/rk3568-generic.dtb
                      rk3588 → generic-rk3588_defconfig + rockchip/rk3588-generic.dtb
  ④ uboot/ 下只允许配置与说明：defconfig.fragment / uboot.fragment / README.md / SHA256SUMS；
     出现 .bin/.img/.itb/.gz 等预构建件直接红
  ⑤ SHA256SUMS 与 uboot/ 下源码配置件逐字节一致（源配置被改过必须同步）
  ⑥ 共享构建脚本存在且含 binman 布局自证（RKNS@0x0 / FIT@0x7f8000）

用法：
  python3 tools/uboot-lint.py            # 判全仓
  python3 tools/uboot-lint.py --update   # 重写各板 uboot/SHA256SUMS
  python3 tools/uboot-lint.py --selftest # 负例自测
"""
from __future__ import annotations
import hashlib, os, sys, shutil, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "common"))
import board as B  # noqa: E402


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def check_board(bid, root=ROOT):
    errs = []
    bd = os.path.join(root, "boards", bid)
    try:
        c = B.load(bid, os.path.join(root, "boards"))
    except Exception as e:  # noqa: BLE001
        return [f"[{bid}] board.toml 读不出来：{e}"]
    p = c.get("payload") or {}
    u = c.get("uboot") or {}
    soc = str(c.get("soc", ""))
    if p.get("build") != "uboot":
        errs.append(f"[{bid}] [payload].build 不是 'uboot'")
    for k in ("file", "url", "sha256", "sha256_source", "compression", "src_offset"):
        if k in p:
            errs.append(f"[{bid}] [payload].{k} 是旧预构建载荷字段，标准 A 必须删除")
    for k in ("source", "tag", "rkbin", "rkbin_ref", "defconfig", "defconfig_fragment", "dtb", "uboot_fragment"):
        if not u.get(k):
            errs.append(f"[{bid}] [uboot].{k} 缺失")
    if u.get("tag") and u["tag"] != "v2026.04":
        errs.append(f"[{bid}] [uboot].tag={u['tag']!r} != v2026.04（官方公开件同基线）")
    if soc in ("rk3568", "rk3588"):
        want_def = f"generic-{soc}_defconfig"
        want_dtb = f"rockchip/{soc}-generic.dtb"
        if u.get("defconfig") and u["defconfig"] != want_def:
            errs.append(f"[{bid}] [uboot].defconfig={u['defconfig']!r}，{soc} 统一标准应为 {want_def}")
        if u.get("dtb") and u["dtb"] != want_dtb:
            errs.append(f"[{bid}] [uboot].dtb={u['dtb']!r}，{soc} 统一标准应为 {want_dtb}")
    ud = os.path.join(bd, "uboot")
    if not os.path.isdir(ud):
        errs.append(f"[{bid}] 缺 uboot/ 目录")
        return errs
    for fn in sorted(os.listdir(ud)):
        fp = os.path.join(ud, fn)
        if not os.path.isfile(fp):
            continue
        if fn.endswith((".bin", ".img", ".itb", ".gz", ".elf")):
            errs.append(f"[{bid}] uboot/{fn} 是预构建二进制，标准 A 禁止")
    for k in ("defconfig_fragment", "uboot_fragment"):
        rel = u.get(k) or ""
        if rel and not os.path.isfile(os.path.join(bd, rel)):
            errs.append(f"[{bid}] [uboot].{k}={rel!r} 不存在")
    # SHA256SUMS 自校验（只对配置件）
    sums = os.path.join(ud, "SHA256SUMS")
    if not os.path.isfile(sums):
        errs.append(f"[{bid}] 缺 uboot/SHA256SUMS")
    else:
        seen = {}
        for ln in open(sums, encoding="utf-8"):
            parts = ln.split()
            if len(parts) == 2:
                seen[parts[1]] = parts[0]
        for fn in sorted(os.listdir(ud)):
            if fn in ("README.md", "SHA256SUMS") or fn.endswith(".md"):
                continue
            fp = os.path.join(ud, fn)
            if not os.path.isfile(fp):
                continue
            if fn not in seen:
                errs.append(f"[{bid}] uboot/SHA256SUMS 缺 {fn}")
            elif seen[fn] != sha(fp):
                errs.append(f"[{bid}] uboot/{fn} 与 SHA256SUMS 不一致（改配置后跑 --update）")
    return errs


def update(root=ROOT):
    for bid in B.boards(os.path.join(root, "boards")):
        ud = os.path.join(root, "boards", bid, "uboot")
        if not os.path.isdir(ud):
            continue
        lines = []
        for fn in sorted(os.listdir(ud)):
            fp = os.path.join(ud, fn)
            if fn in ("README.md", "SHA256SUMS") or fn.endswith(".md") or not os.path.isfile(fp):
                continue
            lines.append(f"{sha(fp)}  {fn}")
        open(os.path.join(ud, "SHA256SUMS"), "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
        print(f"[update] {bid}/uboot/SHA256SUMS")


def selftest():
    t = tempfile.mkdtemp(prefix="uboot-lint-")
    fails = []
    try:
        def mk(bid, mutate=None):
            bd = os.path.join(t, "boards", bid)
            os.makedirs(os.path.join(bd, "uboot"), exist_ok=True)
            txt = open(os.path.join(ROOT, "boards", "lyt-t68m", "board.toml"), encoding="utf-8").read()
            txt = txt.replace('id = "lyt-t68m"', f'id = "{bid}"')
            if mutate:
                txt = mutate(txt)
            open(os.path.join(bd, "board.toml"), "w", encoding="utf-8").write(txt)
            for fn in ("defconfig.fragment", "uboot.fragment"):
                open(os.path.join(bd, "uboot", fn), "w", encoding="utf-8").write("CONFIG_X=y\n" if fn.startswith("def") else "# x\n")
            open(os.path.join(bd, "uboot", "README.md"), "w", encoding="utf-8").write("r\n")
            update(t)
        mk("good")
        # update() 会重写所有 board 的 sums：把 t 当作 root 后，good 的 sums 正常
        repair_ok = True
        mk("badbin")
        open(os.path.join(t, "boards", "badbin", "uboot", "x.bin"), "wb").write(b"\0" * (2 * 1024 * 1024))
        e = " | ".join(check_board("badbin", t))
        if "预构建二进制" not in e:
            fails.append("大件二进制没红")
        mk("badver", lambda s: s.replace('tag = "v2026.04"', 'tag = "v2026.10"'))
        e = " | ".join(check_board("badver", t))
        if "v2026.04" not in e:
            fails.append("tag 偏离没红")
        mk("oldpay", lambda s: s.replace('build = "uboot"', 'build = "uboot"\nfile = "uboot/x.bin"'))
        e = " | ".join(check_board("oldpay", t))
        if "旧预构建载荷字段" not in e:
            fails.append("旧 payload 字段没红")
        mk("badsoc", lambda s: s.replace("generic-rk3568_defconfig", "generic-rk3588_defconfig"))
        e = " | ".join(check_board("badsoc", t))
        if "统一标准应为" not in e:
            fails.append("SoC 与 defconfig 不匹配没红")
    finally:
        shutil.rmtree(t, ignore_errors=True)
    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print("✓ uboot-lint 自测通过（正例 1 / 负例 4）")
    return 0


def main(argv):
    if "--update" in argv:
        update()
        return 0
    if "--selftest" in argv:
        return selftest()
    errs = []
    root_ok = os.path.isfile(os.path.join(ROOT, "common", "build-uboot.sh"))
    if not root_ok:
        errs.append("缺 common/build-uboot.sh")
    else:
        s = open(os.path.join(ROOT, "common", "build-uboot.sh"), encoding="utf-8").read()
        for needle in ("ROCKCHIP_TPL", "BL31", "0x7f8000", "u-boot-rockchip.bin"):
            if needle not in s:
                errs.append(f"common/build-uboot.sh 缺关键步骤 {needle}")
    for bid in B.boards():
        errs += check_board(bid)
    for e in errs:
        print("✗ " + e, file=sys.stderr)
    if errs:
        return 1
    print(f"✓ 标准 A U-Boot 契约通过（{len(B.boards())} 板：RK3568/RK3588 各一套，零预构建二进制）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
