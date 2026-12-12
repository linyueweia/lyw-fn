#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI733 飞牛专用 U-Boot 载荷硬门禁 —— 单点源
============================================

被 tools/make-uboot-payload.sh 与 tools/verify-image.sh 共同调用。
门禁规则只在本文件维护，避免多处复制导致漏改（ai-ii 白名单踩过的坑）。

载荷定义
--------
整镜像 [17408, 16MiB) 切片，长度 16759808 B：
  - idbloader (RKNS@0x8000) 含板级专属 LPDDR4X 训练参数（DDR blob 闭源）
  - FIT / u-boot.itb (d00dfeed@0x800000) 含 U-Boot proper 及默认环境

载荷来源（2026-12-11 更正：不是实机验证件）
------------------------------------------------
桌面 iNextOSA_26.2.1_Ai-733_trixie_vendor_6.1.115_minimal.img 的整段切片。
该 iNextOS 镜像是本机编译产物，**从未在 AI733 实机确认能启动**；旧文档称它
"实机验证过"是错误声明，已更正。其特征串仅供自证"注入的是预期那颗"：
  DDR 9fa84341ce typ 24/09/06-09:51:11,fwver: v1.18
  U-Boot SPL 2017.09_armbian-2017.09-S6c80-Pac12-Hedea-V2618

业主 2026-12-11 反馈：之前所有固件刷机亮红灯、到不了挂根 —— DDR 训练在串口
初始化之前，失败即静默，根因就在 loader 层。真正可信的 loader 必须从能启动
本板的第三方 fnOS 固件（fnnas_rockchip_ai-733_k6.18.18_2026.09.23.zip）
前 16MB 提取。在拿到该真机件前，此载荷 status=UNVERIFIED，本门禁只保证
"载荷自洽、未混入已知坏件"，绝不声称能启动。

为什么不能用 ROCK 5 ITX / Armbian 2026.04 件
--------------------------------------------
LPDDR4X 训练参数板级专属，DDR blob 闭源、无法从 U-Boot 源码重编。
ROCK 5 ITX 的 ddr-v1.20-b8ce94f14b 用在 AI733 上会在 SPL 打印前失败，
表现就是「上电了但串口 0 字节」。

为什么允许 radxa,rock-5-itx 出现在 FIT 之后
--------------------------------------------
那是 Rockchip vendor U-Boot 2017.09 默认环境里的「板名检测表」，
与 radxa,e25 / radxa,rockpie 并列，供 preboot 判断用
（上下文含 "Force to boot from eMMC!" / "Turn on Blue LED on Radxa E25!"）。
它不是 DDR blob、不是 FIT 内 DTB、也不是 SPL 执行码。
DDR/SPL 段（< 0x7fbc00）内出现则一律判红。

飞牛专用化的另一半（不在本文件）
--------------------------------
本 loader 默认 soc=rockchip，而飞牛 boot.scr 靠
`if test $soc = 'rk3588'` 决定 serial_port=ttyS2。
build-ai733-fnos.sh 必须在 p1 /fnEnv.txt 显式写 soc=rk3588，
否则 console=,1500000 会让内核串口哑掉。
"""
import gzip
import hashlib
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SELF_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(SELF_DIR)

START = 17408
END = 16 * 1024 * 1024
SIZE = END - START                 # 16759808
RKNS_REL = 0x8000 - START          # 0x3c00
FIT_REL = 0x800000 - START         # 0x7fbc00：DDR/SPL 段与 FIT 之后的分界

EXPECTED_RAW_SHA = "f5ef1b748d0b34af6517acf680cbf85dec2d2af144459960fcf41600af404eb2"

DDR_TAG = b"ddr-v1.18-9fa84341ce"
SPL_TAG = b"U-Boot SPL 2017.09_armbian-2017.09-S6c80-Pac12-Hedea-V2618"

BAD_TAGS = (
    b"ddr-v1.20-b8ce94f14b",
    b"U-Boot SPL 2026.04",
    b"U-Boot 2026.04_armbian",
    b"2026.04_armbian",
)

# 反例：ROCK 5 ITX / DDR v1.20 / U-Boot 2026.04 旧载荷整段切片。
BLACKLIST_SHA = {
    "8a5bb3cd0f14fbdf9f9f6431e03564dfd1b895dd62d709549a74fde24f268163":
        "ROCK 5 ITX / DDR v1.20 / U-Boot 2026.04 旧载荷（上电串口 0 字节）",
}

# 飞牛 boot.scr 依赖的 U-Boot 默认环境契约：
# 证明这个 loader 确实能跑官方 distro_bootcmd → boot.scr → fnEnv 引导链。
ENV_CONTRACT = (
    b"bootcmd=run distro_bootcmd",
    b"boot_scripts=boot.scr.uimg boot.scr",
    b"boot_prefixes=/ /boot/",
    b"soc=rockchip",
    b"fdtfile=rockchip/rk3588-evb.dtb",
    b"fdt_addr_r=0x08300000",
    b"kernel_addr_r=0x00400000",
    b"ramdisk_addr_r=0x0a200000",
)


def check(data, verify_sha=True, verbose=True):
    """校验整段切片；失败抛 AssertionError。verify_sha=False 供负例自测使用。"""
    def ok(m):
        if verbose:
            print("  ✓ " + m)

    assert len(data) == SIZE, "载荷长度 %d，应为 %d" % (len(data), SIZE)
    ok("长度 %d B = [17408, 16MiB) 切片" % len(data))

    assert data[RKNS_REL:RKNS_REL + 4] == b"RKNS", "RKNS 不在 0x8000"
    assert data[FIT_REL:FIT_REL + 4] == bytes.fromhex("d00dfeed"), "FIT 不在 0x800000"
    ok("RKNS@0x8000 + FIT@0x800000 在位")

    sha = hashlib.sha256(data).hexdigest()
    if verify_sha:
        assert sha not in BLACKLIST_SHA, "命中反例黑名单: " + BLACKLIST_SHA[sha]
        assert sha == EXPECTED_RAW_SHA, "载荷 sha256 与锁定载荷不符: " + sha
        ok("sha256 = %s（锁定载荷；UNVERIFIED，未经真机验证）" % sha)

    ddr = data[:FIT_REL]
    assert DDR_TAG in ddr, "DDR/SPL 段缺 DDR v1.18 标记"
    assert SPL_TAG in ddr, "DDR/SPL 段缺 SPL 2017.09 V2618 标记"
    assert b"rock-5-itx" not in ddr, "DDR/SPL 段混入 ROCK 5 ITX"
    ok("DDR/SPL 段 = DDR v1.18 / SPL 2017.09 V2618（板级专属；UNVERIFIED）")

    for bad in BAD_TAGS:
        assert bad not in data, "混入 ROCK 5 ITX / Armbian 2026.04 特征: %r" % bad
    ok("全切片无 DDR v1.20 / U-Boot 2026.04 特征")

    occ = [m.start() for m in re.finditer(b"radxa,rock-5-itx", data)]
    assert len(occ) == 1 and occ[0] >= FIT_REL, (
        "radxa,rock-5-itx 应仅在 FIT 之后默认环境板名表出现 1 次，实际 %s"
        % [hex(x) for x in occ])
    ok("radxa,rock-5-itx 仅 1 处 @0x%x（FIT 后默认环境板名表，无害残留）" % occ[0])

    for s in ENV_CONTRACT:
        assert s in data, "缺飞牛 boot.scr 所需的默认环境项: %r" % s
    ok("默认环境具备飞牛 boot.scr 契约（distro_bootcmd / boot.scr / prefix=/ / 各 addr_r）")

    if verbose:
        print("")
        print("  " + "!" * 68)
        print("  !! UNVERIFIED —— 该 loader 未经真机验证能点亮 AI733")
        print("  !! 业主反馈：之前固件刷机亮红灯、到不了挂根，根因在 DDR/loader 层。")
        print("  !! 要真正点亮：从能启动本板的 fnOS 固件前 16MB 提取 loader 替换，")
        print("  !! 更新 EXPECTED_RAW_SHA + DDR_TAG + SPL_TAG 后重跑门禁。")
        print("  !! 本地全绿 ≠ 实机能起。")
        print("  " + "!" * 68)

    return sha


def self_test():
    gz = os.path.join(REPO_DIR, "uboot", "ai733-fnos-loader.bin.gz")
    with gzip.open(gz, "rb") as f:
        base = f.read()

    print("=== 门禁自测：正例 ===")
    check(base)
    print("  ✓ 正例通过")

    def mut(offset, replacement):
        b = bytearray(base)
        b[offset:offset + len(replacement)] = replacement
        return bytes(b)

    cases = [
        ("截断长度", base[:-1]),
        ("RKNS 魔数破坏", mut(RKNS_REL, b"XXXX")),
        ("FIT 魔数破坏", mut(FIT_REL, b"\x00\x00\x00\x00")),
        ("DDR v1.18 标记破坏", mut(base.find(DDR_TAG), b"ddr-v1.18-XXXXXXXXXX")),
        ("SPL 标记破坏", mut(base.find(SPL_TAG), b"U-Boot SPL 2026.04")),
        ("DDR 段注入 v1.20", mut(0x1000, b"ddr-v1.20-b8ce94f14b")),
        ("DDR 段注入 rock-5-itx", mut(0x2000, b"radxa,rock-5-itx")),
        ("默认环境 radxa 残留被删", mut(base.find(b"radxa,rock-5-itx"), b"radxa,rock-5-XXX")),
        ("env 契约 boot_scripts 破坏",
         mut(base.find(b"boot_scripts=boot.scr.uimg boot.scr"), b"boot_scripts=xxxxxxxxxxxx")),
    ]

    print("=== 门禁自测：负例（应全部判红）===")
    for name, d in cases:
        try:
            check(d, verify_sha=False, verbose=False)
        except AssertionError:
            print("  ✓ 判红: %s" % name)
        else:
            raise SystemExit("✗ 负例未判红: %s" % name)

    print("=== 门禁自测：反例黑名单 ===")
    for h, desc in BLACKLIST_SHA.items():
        assert h != EXPECTED_RAW_SHA
        print("  ✓ 已登记反例 %s… (%s)" % (h[:16], desc))
    print("✓ U-Boot 载荷门禁自测全部通过")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--self-test":
        self_test()
    elif len(sys.argv) == 2:
        with open(sys.argv[1], "rb") as f:
            data = f.read()
        check(data)
        print("✓ U-Boot 载荷硬门禁全部通过")
    else:
        raise SystemExit("用法: uboot-payload-gate.py <载荷切片> | --self-test")
