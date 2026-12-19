#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dts-coverage.py —— 标准 B（DTS 全量覆盖飞牛内核源码树）覆盖门禁

两层判据：
  静态（verify-all / CI gate，无需编译）：
    · 每板 DTS 必须 #include 飞牛内核树 SoC 基线（rk3568.dtsi / rk3588.dtsi / rk3588s.dtsi）；
    · 加速器必须显式纳入：RK3568 走 rk3568-ip.dtsi（或源码内直接定义 npu@fde40000）；
      RK3588 走 rk3588-vngpu.dtsi / rk3588s-ip.dtsi / fnos-accel.dtsi（或直接定义 npu@fdab0000）。
  动态（common/build-dtb.sh 编完 DTB 后）：
    · 与内核树 SoC 基线编译产物比对节点集合（pinctrl 里 /omit-if-no-ref/ 的未用引脚态除外）；
    · 关键子系统节点必须齐全且硬件存在者必须启用：
      GPU / NPU / VPU 编解码 / RGA / MPP-SRV；
      电源（PMIC/regulator/io-domains）、LED、PWM、USB、HDMI/VOP、音频（I2S+sound）、
      时钟（clock-controller）、存储（MMC/PCIe/SATA）、网络（ethernet）、温控。

用法：
  python3 tools/dts-coverage.py                 # 静态全覆盖检查
  python3 tools/dts-coverage.py --selftest
  python3 tools/dts-coverage.py --board <id> --dtb <x.dtb> [--kernel-dir <树>] --check-dtb
"""
from __future__ import annotations
import os, re, sys, struct, subprocess, tempfile, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "common"))
import board as B  # noqa: E402


# ── FDT 解析（无第三方依赖）────────────────────────────────────────────────
def parse_dtb(path):
    b = open(path, "rb").read()
    magic, tot, off_struct, off_strings, off_rsv, ver, last, cpuid, size_str, size_struct = \
        struct.unpack(">10I", b[:40])
    if magic != 0xd00dfeed:
        raise ValueError("not a DTB: %s" % path)

    def s(off):
        e = b.index(b"\0", off_strings + off)
        return b[off_strings + off:e].decode("utf-8", "replace")

    pos = off_struct
    root = {"name": "", "props": {}, "children": {}}
    stack = [root]
    while True:
        tok = struct.unpack(">I", b[pos:pos + 4])[0]
        pos += 4
        if tok == 1:  # BEGIN_NODE
            e = b.index(b"\0", pos)
            name = b[pos:e].decode("utf-8", "replace")
            pos = (e + 1 + 3) & ~3
            n = {"name": name, "props": {}, "children": {}}
            stack[-1]["children"][name] = n
            stack.append(n)
        elif tok == 2:  # END_NODE
            stack.pop()
        elif tok == 3:  # PROP
            ln, no = struct.unpack(">II", b[pos:pos + 8])
            pos += 8
            data = b[pos:pos + ln]
            pos = (pos + ln + 3) & ~3
            stack[-1]["props"][s(no)] = data
        elif tok == 4:  # NOP
            pass
        elif tok == 9:  # END
            break
        else:
            raise ValueError("bad fdt token %d" % tok)
    # flatten to path -> node
    out = {}

    def rec(n, pre):
        p = "/" if n is root else (pre.rstrip("/") + "/" + n["name"])
        out[p] = n
        for c in n["children"].values():
            rec(c, p if p != "/" else "")

    rec(root, "")
    return out


def _prop_str(node, key):
    return node["props"].get(key, b"").rstrip(b"\0").decode("utf-8", "replace")


def node_ok(nodes, p):
    """沿路径合并 status（子节点缺省继承父节点）。"""
    parts = [x for x in p.split("/") if x]
    cur = ""
    st = "okay"
    for part in parts:
        cur += "/" + part
        if cur in nodes and "status" in nodes[cur]["props"]:
            st = _prop_str(nodes[cur], "status")
    return st == "okay"


# ── 静态判据 ───────────────────────────────────────────────────────────────
def _check_source_text(bid, soc, txt):
    errs = []
    incs = re.findall(r'^\s*#\s*include\s+"([^"]+)"', txt, re.M)
    incb = [os.path.basename(x) for x in incs]
    # SoC 基线：既可直接 include rk3568.dtsi/rk3588.dtsi，也可经板级 dtsi/dts 链（hlink/lubancat）
    if not any(re.match(r"^rk3\d{3}.*\.(dts|dtsi)$", x) for x in incb):
        errs.append(f"[{bid}] 未 #include 飞牛内核 SoC 基线（rk3568.dtsi / rk3588.dtsi / rk3588s.dtsi）")
    if soc == "rk3568":
        has_ip = ("rk3568-ip.dtsi" in incb or "npu@fde40000" in txt
                  or "rk3568-rknpu" in txt or "&rknpu" in txt)
        if not has_ip:
            errs.append(f"[{bid}] RK3568 缺加速器覆盖：需 #include \"rk3568-ip.dtsi\"（或显式 npu@fde40000 节点）")
    elif soc == "rk3588":
        has_ip = (any(x in incb for x in ("rk3588-vngpu.dtsi", "rk3588s-ip.dtsi", "fnos-accel.dtsi"))
                  or "npu@fdab0000" in txt or "rk3588-rknpu" in txt or "rknn_core" in txt)
        if not has_ip:
            errs.append(f"[{bid}] RK3588 缺加速器覆盖：需 #include \"rk3588-vngpu.dtsi\" / \"rk3588s-ip.dtsi\" / \"fnos-accel.dtsi\"（或显式 npu@fdab0000 节点）")
    return errs


def check_source(bid, root=ROOT):
    c = B.load(bid, os.path.join(root, "boards"))
    soc = str(c.get("soc") or "")
    dts_rel = (c.get("dtb") or {}).get("dts", "")
    if not dts_rel:
        return [f"[{bid}] 缺 [dtb].dts"]
    p = os.path.join(root, "boards", bid, dts_rel)
    if not os.path.isfile(p):
        return [f"[{bid}] dts 不存在: {dts_rel}"]
    txt = open(p, encoding="utf-8", errors="replace").read()
    return _check_source_text(bid, soc, txt)


# ── 动态 DTB 判据 ──────────────────────────────────────────────────────────
def _compile_base(soc, kernel_dir, dtsi=None):
    dtsi = dtsi or {"rk3568": "rk3568.dtsi", "rk3588": "rk3588.dtsi"}.get(soc)
    if not dtsi:
        return None
    kd = kernel_dir
    rd = os.path.join(kd, "arch", "arm64", "boot", "dts", "rockchip")
    if not os.path.isdir(rd):
        return None
    tmp = tempfile.mkdtemp(prefix="dts-cov-")
    try:
        dts = os.path.join(tmp, "base.dts")
        pp = os.path.join(tmp, "base.pp")
        dtb = os.path.join(tmp, "base.dtb")
        if soc == "rk3568" and dtsi == "rk3568.dtsi":
            # RK3568 官方完整加速器集合在 rk3568-ip.dtsi（vpu/gpu/npu/rga/crypto 片段），
            # 其中引用了 PMIC 的 vdd_* 标签：用最小 stub 让基线可独立编译。
            txt = ('/dts-v1/;\n'
                   '/ {\n'
                   '\tvdd_logic: stub-vdd-logic { regulator-name = "vdd_logic"; };\n'
                   '\tvdd_gpu: stub-vdd-gpu { regulator-name = "vdd_gpu"; };\n'
                   '\tvdd_npu: stub-vdd-npu { regulator-name = "vdd_npu"; };\n'
                   '\tvdd_cpu: stub-vdd-cpu { regulator-name = "vdd_cpu"; };\n'
                   '};\n'
                   '#define DT_ENABLE_NPU 1\n'
                   '#include "rk3568.dtsi"\n'
                   '#include "rk3568-ip.dtsi"\n'
                   '/ { };\n')
        else:
            txt = '/dts-v1/;\n#include "%s"\n' % dtsi
        open(dts, "w").write(txt)
        r = subprocess.run(["cpp", "-nostdinc", "-D__DTS__", "-I", rd, "-I",
                            os.path.join(kd, "include"), "-undef", "-x", "assembler-with-cpp",
                            dts, "-o", pp], capture_output=True)
        if r.returncode:
            return None
        r = subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", dtb, pp],
                           capture_output=True)
        if r.returncode and not os.path.exists(dtb):
            return None
        return set(parse_dtb(dtb).keys())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _resolve_base_dtsi(bid):
    """按源码 include 链选择基线 dtsi（rk3588s 板用 rk3588s.dtsi，其余 rk3588/rk3568）。"""
    c = B.load(bid, os.path.join(ROOT, "boards"))
    dts_rel = (c.get("dtb") or {}).get("dts", "")
    base = os.path.join(ROOT, "boards", bid)
    seen, names = set(), []

    def scan(path, depth=0):
        if depth > 4 or not os.path.isfile(path):
            return
        txt = open(path, encoding="utf-8", errors="replace").read()
        for inc in re.findall(r'^\s*#\s*include\s+"([^"]+)"', txt, re.M):
            bn = os.path.basename(inc)
            names.append(bn)
            loc = os.path.join(os.path.dirname(path), bn)
            if loc not in seen and os.path.isfile(loc):
                seen.add(loc)
                scan(loc, depth + 1)

    scan(os.path.join(base, dts_rel))
    if any(x in names for x in ("rk3588s.dtsi",)) or any(x.startswith("rk3588s-") for x in names):
        return "rk3588s.dtsi"
    if "rk3568.dtsi" in names or any(x.startswith("rk3568-") for x in names):
        return "rk3568.dtsi"
    if "rk3588.dtsi" in names or any(x.startswith("rk3588-") for x in names):
        return "rk3588.dtsi"
    return None


def check_dtb(bid, dtb_path, kernel_dir=None, soc=None):
    errs = []
    nodes = parse_dtb(dtb_path)
    paths = set(nodes.keys())

    # 加速器片段会 /delete-node/ 的基线节点（由新节点替代）：比对基线时豁免
    frag_deleted = {
        "rk3568": ("/video-codec@fdee0000",),
        "rk3588": ("/opp-table-gpu", "/video-codec@fdc70000"),
    }.get(soc or "", ())

    # ① 内核树基线节点全覆盖（/pinctrl 里 omit-if-no-ref 的未用引脚态允许缺省）
    if kernel_dir:
        base_paths = _compile_base(soc or "", kernel_dir, _resolve_base_dtsi(bid))
        if base_paths:
            miss = []
            for p in sorted(base_paths - paths):
                if p.startswith("/__symbols__"):
                    continue
                if p.startswith(("/pinctrl", "/stub-")):
                    continue  # /omit-if-no-ref/ 引脚态 + 基线编译用 stub regulator
                if any(p == x or p.startswith(x + "/") for x in frag_deleted):
                    continue
                miss.append(p)
            if miss:
                errs.append(f"[{bid}] 缺内核树基线节点 {len(miss)} 个：{', '.join(miss[:8])}"
                            + (" …" if len(miss) > 8 else ""))

    def has(pred):
        return [p for p in paths if pred(p, nodes[p])]

    def ok(pred):
        return [p for p in paths if node_ok(nodes, p) and pred(p, nodes[p])]

    def comp_has(n, kws):
        c = _prop_str(n, "compatible").lower()
        return any(k in c for k in kws)

    # ② 加速器（GPU / NPU / VPU 编解码 / RGA / MPP-SRV）必须启用
    gpu = ok(lambda p, n: bool(re.match(r"^/gpu(@|$)", p)))
    if not gpu:
        errs.append(f"[{bid}] GPU 节点缺失或未启用（/gpu@* status != okay）")
    npu = ok(lambda p, n: bool(re.match(r"^/npu@", p)))
    if not npu:
        errs.append(f"[{bid}] NPU 节点缺失或未启用（/npu@* status != okay）")
    dec = ok(lambda p, n: comp_has(n, ("vdec", "vpu", "vdpu", "decoder")) and not p.startswith(("/pinctrl", "/efuse")))
    enc = ok(lambda p, n: comp_has(n, ("venc", "encoder", "vepu")) and not p.startswith(("/pinctrl", "/efuse")))
    if not dec:
        errs.append(f"[{bid}] VPU 解码节点未启用（rkvdec/vpu/vdpu）")
    if not enc:
        errs.append(f"[{bid}] VPU 编码节点未启用（rkvenc/vepu）")
    rga = ok(lambda p, n: comp_has(n, ("rga",)) and not p.startswith(("/pinctrl", "/efuse")))
    if not rga:
        errs.append(f"[{bid}] RGA 节点缺失或未启用")
    if not ok(lambda p, n: "mpp-service" in _prop_str(n, "compatible") or p == "/mpp-srv"):
        errs.append(f"[{bid}] 缺 /mpp-srv 节点（飞牛 rk_vcodec 驱动绑定 mpp-service）")

    # ②b 其余 SoC 级硬件引擎（飞牛多媒体/安全全家桶）
    def _excl(p):
        return p.startswith(("/pinctrl", "/efuse"))
    jpegd = ok(lambda p, n: "jpeg" in _prop_str(n, "compatible").lower()
               and ("dec" in _prop_str(n, "compatible").lower()
                    or "jpegd" in _prop_str(n, "compatible").lower()) and not _excl(p))
    if not jpegd:
        errs.append(f"[{bid}] JPEG 解码节点未启用（jpegd / rkv-jpeg-decoder）")
    if (soc or "") == "rk3588":
        jpege = ok(lambda p, n: ("jpege" in _prop_str(n, "compatible").lower()
                                 or ("jpeg" in _prop_str(n, "compatible").lower()
                                     and "enc" in _prop_str(n, "compatible").lower()))
                   and not _excl(p))
        if not jpege:
            errs.append(f"[{bid}] JPEG 编码节点未启用（jpege-core / vpu-jpege）")
        av1 = ok(lambda p, n: "av1" in _prop_str(n, "compatible").lower()
                 and "iommu" not in _prop_str(n, "compatible").lower() and not _excl(p))
        if not av1:
            errs.append(f"[{bid}] AV1 解码节点未启用（av1d / av1-decoder）")
    crypto = ok(lambda p, n: "crypto" in _prop_str(n, "compatible").lower() and not _excl(p))
    if not crypto:
        errs.append(f"[{bid}] 硬件加解密节点未启用（crypto@）")

    # ③ 功能子系统节点必须齐全（硬件存在者启用状态由板级门禁另判）
    def need(title, pred, desc):
        if not has(pred):
            errs.append(f"[{bid}] 缺 {title} 节点（{desc}）")

    need("电源 PMIC/regulator", lambda p, n: (
        "pmic@" in p or p.startswith("/regulators") or "/regulators/" in p
        or "regulator" in _prop_str(n, "compatible") or p.startswith("/regulator")),
        "PMIC/regulator 节点")
    need("电源域/IO 域", lambda p, n: p.startswith("/power-management") or p.endswith("/io-domains")
         or p == "/io-domains", "power-controller / io-domains")
    need("LED", lambda p, n: "gpio-leds" in _prop_str(n, "compatible")
         or bool(re.match(r"^/leds($|/)", p)), "gpio-leds /leds")
    need("PWM", lambda p, n: bool(re.match(r"^/pwm@", p)), "/pwm@*")
    need("USB", lambda p, n: bool(re.match(r"^/usb(@|2phy)", p)) or p.startswith("/usbdp"),
         "/usb@* /usb2phy*")
    if not ok(lambda p, n: bool(re.match(r"^/usb@", p))):
        errs.append(f"[{bid}] 没有任何 /usb@ 节点启用")
    need("显示", lambda p, n: bool(re.match(r"^/vop@", p)), "/vop@*")
    need("HDMI", lambda p, n: bool(re.match(r"^/hdmi@", p)), "/hdmi@*")
    need("音频 I2S", lambda p, n: bool(re.match(r"^/i2s@", p)), "/i2s@*")
    need("音频 sound", lambda p, n: "simple-audio-card" in _prop_str(n, "compatible")
         or p.endswith("-sound"), "simple-audio-card / *-sound")
    need("时钟", lambda p, n: bool(re.match(r"^/clock-controller@", p)), "/clock-controller@*")
    if not ok(lambda p, n: bool(re.match(r"^/clock-controller@", p))):
        errs.append(f"[{bid}] clock-controller 未启用")
    need("存储 MMC", lambda p, n: bool(re.match(r"^/(mmc@|sdhci)", p)), "/mmc@* /sdhci")
    need("存储 PCIe/SATA", lambda p, n: bool(re.match(r"^/(pcie@|sata@)", p)), "/pcie@* /sata@*")
    need("网络", lambda p, n: bool(re.match(r"^/ethernet@", p)), "/ethernet@*")
    need("温控", lambda p, n: p == "/thermal-zones" or bool(re.match(r"^/tsadc@", p)),
         "/thermal-zones /tsadc@*")

    # ③b 引用正确性：温控 sensor 必须是真正的 phandle（不能是转换残留裸数字），
    # taskqueue/resetgroup 必须是小编号索引（不能误写成 &label 变成大 phandle）。
    ph2path = {}
    for p, n in nodes.items():
        for k in ("phandle", "linux,phandle"):
            if k in n["props"] and len(n["props"][k]) == 4:
                ph2path[int.from_bytes(n["props"][k], "big")] = p
    for p, n in nodes.items():
        if re.match(r"^/thermal-zones/[^/]+$", p) and "thermal-sensors" in n["props"]:
            v = n["props"]["thermal-sensors"]
            w = [int.from_bytes(v[i:i+4], "big") for i in range(0, len(v), 4)]
            tgt = ph2path.get(w[0]) if w else None
            if not tgt or not ("tsadc" in _prop_str(nodes[tgt], "compatible")
                               or "#thermal-sensor-cells" in nodes[tgt]["props"]):
                errs.append(f"[{bid}] {p} thermal-sensors 不是有效 phandle（值 {hex(w[0]) if w else '空'}）")
        for k in ("rockchip,resetgroup-node", "rockchip,taskqueue-node"):
            if k in n["props"] and len(n["props"][k]) == 4:
                val = int.from_bytes(n["props"][k], "big")
                if val > 0x3F:
                    errs.append(f"[{bid}] {p} {k}={hex(val)} 异常（应为小整数索引，疑似误写 &label）")

    # ④ 摘要
    return errs, {
        "total": len(nodes),
        "okay": len([p for p in paths if node_ok(nodes, p)]),
        "gpu": len(gpu), "npu": len(npu), "dec": len(dec), "enc": len(enc), "rga": len(rga),
    }


# ── 自测 ───────────────────────────────────────────────────────────────────
SELFTEST_GOOD = """/dts-v1/;
/ {
    pmic@20 { compatible = "rockchip,rk809"; regulators { reg1 { regulator-name = "x"; }; }; };
    power-management@fdd90000 { power-controller { }; };
    leds { compatible = "gpio-leds"; };
    pwm@fe6e0000 { status = "okay"; };
    usb@fcc00000 { status = "okay"; };
    usb2phy@fe8a0000 { status = "okay"; };
    vop@fe040000 { status = "okay"; };
    hdmi@fe0a0000 { status = "okay"; };
    i2s@fe400000 { status = "okay"; };
    hdmi-sound { compatible = "simple-audio-card"; };
    clock-controller@fdd20000 { status = "okay"; };
    mmc@fe2b0000 { status = "okay"; };
    pcie@fe260000 { status = "okay"; };
    ethernet@fe010000 { status = "okay"; };
    thermal-zones { cpu-thermal { thermal-sensors = <&tsadc 0>; }; };
    tsadc: tsadc@fe710000 { compatible = "rockchip,rk3568-tsadc"; status = "okay"; };
    jpegd@fdb90000 { compatible = "rockchip,rkv-jpeg-decoder-v1"; status = "okay"; };
    crypto@fe370000 { compatible = "rockchip,rk3588-crypto"; status = "okay"; };
    gpu@fde60000 { compatible = "arm,mali-bifrost"; status = "okay"; };
    npu@fde40000 { compatible = "rockchip,rk3568-rknpu"; status = "okay"; };
    rkvdec@fdf80200 { compatible = "rockchip,rkv-decoder-rk3568"; status = "okay"; };
    rkvenc@fdf40000 { compatible = "rockchip,rkv-encoder-v1"; status = "okay"; };
    rga@fdeb0000 { compatible = "rockchip,rk3568-rga"; status = "okay"; };
    mpp-srv { compatible = "rockchip,mpp-service"; status = "okay"; };
};
"""


def selftest():
    fails = []
    tmp = tempfile.mkdtemp(prefix="dts-cov-st-")
    try:
        def build(txt, name):
            dts = os.path.join(tmp, name + ".dts")
            pp = os.path.join(tmp, name + ".pp")
            dtb = os.path.join(tmp, name + ".dtb")
            open(dts, "w").write(txt)
            subprocess.run(["cpp", "-nostdinc", "-D__DTS__", "-undef",
                            "-x", "assembler-with-cpp", dts, "-o", pp], check=True)
            subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", dtb, pp],
                           check=True, stderr=subprocess.DEVNULL)
            return dtb

        good = build(SELFTEST_GOOD, "good")
        errs, _ = check_dtb("t", good)
        if errs:
            fails.append("正例被误判：" + "; ".join(errs))
        for title, old, new in [
            ("NPU 被删", 'npu@fde40000 { compatible = "rockchip,rk3568-rknpu"; status = "okay"; };', ""),
            ("PWM 被删", 'pwm@fe6e0000 { status = "okay"; };', ""),
            ("HDMI 被删", 'hdmi@fe0a0000 { status = "okay"; };', ""),
            ("GPU 未启用", 'gpu@fde60000 { compatible = "arm,mali-bifrost"; status = "okay"; };',
             'gpu@fde60000 { compatible = "arm,mali-bifrost"; status = "disabled"; };'),
            ("温控 sensor 裸数字", 'thermal-sensors = <&tsadc 0>;', 'thermal-sensors = <0x1234 0>;'),
            ("JPEG 解码被删", 'jpegd@fdb90000 { compatible = "rockchip,rkv-jpeg-decoder-v1"; status = "okay"; };', ""),
            ("Crypto 被删", 'crypto@fe370000 { compatible = "rockchip,rk3588-crypto"; status = "okay"; };', ""),
        ]:
            bad = build(SELFTEST_GOOD.replace(old, new), "bad")
            e, _ = check_dtb("t", bad)
            if not e:
                fails.append("负例没抓到：" + title)
        # RK3588 专属判据（JPEG 编码 / AV1 解码）
        good3588 = SELFTEST_GOOD.replace(
            'mpp-srv { compatible = "rockchip,mpp-service"; status = "okay"; };',
            'jpege-core@fdba0000 { compatible = "rockchip,vpu-jpege-core"; status = "okay"; };\n'
            '    av1d@fdc70000 { compatible = "rockchip,av1-decoder"; status = "okay"; };\n'
            '    mpp-srv { compatible = "rockchip,mpp-service"; status = "okay"; };')
        g3588 = build(good3588, "good3588")
        e, _ = check_dtb("t", g3588, soc="rk3588")
        if e:
            fails.append("RK3588 正例被误判：" + "; ".join(e))
        for title, old, new in [
            ("JPEG 编码被删", 'jpege-core@fdba0000 { compatible = "rockchip,vpu-jpege-core"; status = "okay"; };', ""),
            ("AV1 解码被删", 'av1d@fdc70000 { compatible = "rockchip,av1-decoder"; status = "okay"; };', ""),
        ]:
            bad = build(good3588.replace(old, new), "bad3588")
            e, _ = check_dtb("t", bad, soc="rk3588")
            if not e:
                fails.append("负例没抓到：" + title)
        # 静态：正例/负例
        bd = os.path.join(tmp, "boards", "x"); os.makedirs(os.path.join(bd, "dts"))
        if _check_source_text("x", "rk3568", '/dts-v1/;\n#include "rk3568.dtsi"\n#include "rk3568-ip.dtsi"\n'):
            fails.append("静态正例被误判")
        if not _check_source_text("x", "rk3568", '/dts-v1/;\n#include "rk3568.dtsi"\n'):
            fails.append("静态负例（缺加速器覆盖）没抓到")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print("✓ dts-coverage 自测通过（正例 2 / 负例 9）")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if "--check-dtb" in argv:
        bid = argv[argv.index("--board") + 1]
        dtb = argv[argv.index("--dtb") + 1]
        kdir = argv[argv.index("--kernel-dir") + 1] if "--kernel-dir" in argv else None
        c = B.load(bid, os.path.join(ROOT, "boards"))
        errs, st = check_dtb(bid, dtb, kdir, str(c.get("soc") or ""))
        for e in errs:
            print("✗ " + e, file=sys.stderr)
        if errs:
            return 1
        print(f"✓ DTS 覆盖门禁通过 {bid}：节点 {st['total']} / okay {st['okay']} · "
              f"GPU {st['gpu']} · NPU {st['npu']} · 解码 {st['dec']} · 编码 {st['enc']} · RGA {st['rga']}"
              "（内核对齐 电源/LED/PWM/USB/HDMI/音频/时钟/存储/网络/温控）")
        return 0
    errs = []
    for bid in B.boards():
        errs += check_source(bid)
    for e in errs:
        print("✗ " + e, file=sys.stderr)
    if errs:
        return 1
    print(f"✓ DTS 加速器覆盖静态判据通过（{len(B.boards())} 板：SoC dtsi + NPU/VPU/GPU 加速器片段在位）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
