#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""硬件真值门禁 —— 以「能启动板子的飞牛 fnOS 固件」提取树为硬件事实最高仲裁。

真值件：rk3588-ai-733-fnos-hardware-truth.dtb（来自
fnnas_rockchip_ai-733_k6.18.18_2026.09.23.zip），不是官方飞牛主线适配，
但它在本板实机启动成功，因此锁定为 AI733 的硬件事实基准。

为什么不逐属性全等：
  fnOS 真值是 linux-6.18 headless 精简树（mali-csf / rk3588-iommu）；
  iNextOS 板级树是 vendor-6.1 完整树（mali-bifrost / iommu-v2）。
  同一块板跨内核的 dtsi 绑定、phandle、时钟/reset 编号天然不同；逐属性全等会把
  6.1 必需的节点全判红。本门禁只校验「跨内核稳定的硬件事实」：
    ① 真值树自身身份与启动链自洽（AI733 / 无 bootargs / stdout-path=serial2）；
    ② 板级树身份与真值一致，且不得残留 EVB7 公版模板 compatible；
    ③ 关键硬件节点存在、物理基址一致（PCIe 地址窗口归各线 board-parity）；
    ④ /chosen 无 bootargs；
    ⑤ console 按线路裁定：AI-II=ttyFIQ0，AI-FF=ttyS2，禁止互抄。

用法：
  python3 hardware-truth-gate.py <truth.dtb> <board.dtb> [--console ttyFIQ0|ttyS2]
  python3 hardware-truth-gate.py --selftest

退出码：0=通过；1=硬件事实冲突；2=用法错误
"""
import os
import struct
import sys
import tempfile

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE, FDT_END_NODE, FDT_PROP, FDT_NOP, FDT_END = 1, 2, 3, 4, 9

# 跨内核稳定的关键硬件节点。真值树缺失的节点跳过；真值有而板级缺 = 失败。
# PCIe 的 reg/ranges 是内核 dtsi 编排（6.18 ECAM/IO vs 6.1 APB/32bit），只验节点在位。
HW_NODES = [
    ("pcie@fe170000", None), ("pcie@fe180000", None), ("pcie@fe190000", None),
    ("ethernet@fe1b0000", None), ("ethernet@fe1c0000", None),
    ("i2c@feac0000", None), ("i2c@fec80000", None),
    ("serial@feb50000", None), ("serial@fd890000", None),
    ("usb@fc800000", None), ("usb@fc840000", None),
    ("usb@fc880000", None), ("usb@fc8c0000", None),
    ("sata@fe210000", None),
    ("mmc@fe2c0000", None), ("mmc@fe2d0000", None), ("mmc@fe2e0000", None),
    ("tsadc@fec00000", None),
    ("pwm@fd8b0000", None), ("pwm@fd8b0010", None), ("pwm@fd8b0030", None),
    ("pwm-fan", "pwm-fan"),
    # 真值树用厂商节点名，mainline/手写 DTS 用语义节点名 + 同一 compatible。
    ("mcu_s105@40", "innohi,mcu_s105"),
    ("pcf8563@51", "nxp,pcf8563"),
    ("gpu@fb000000", None), ("npu@fdab0000", None),
]
HW_KEYS = [k for k, _c in HW_NODES]
ADDR_SKIP = {"pcie@fe170000", "pcie@fe180000", "pcie@fe190000"}
MIN_TRUTH_HITS = 18
CONSOLE_KEYS = {"fiq-debugger", "serial@feb50000"}


# ---------------------------------------------------------------- FDT 最小实现
def parse_fdt(path):
    """返回 (nodes, phandles, offsets)。与 ai-ii board-parity-check.py 同口径。"""
    with open(path, "rb") as f:
        d = f.read()
    if len(d) < 40:
        raise ValueError("文件太短，不是 DTB")
    (magic, total, off_struct, off_strings, off_rsv,
     version, last_comp, boot_cpu, size_strings, size_struct) = struct.unpack(">10I", d[:40])
    if magic != FDT_MAGIC:
        raise ValueError("DTB 魔数错误：0x%08x" % magic)
    if off_struct + size_struct > len(d) or off_strings + size_strings > len(d):
        raise ValueError("DTB 结构块/字符串块越界（截断？）")
    nodes, stack, offsets, p = {}, [], {}, off_struct
    while True:
        if p + 4 > len(d):
            raise ValueError("结构块意外结束（缺 FDT_END）")
        tok = struct.unpack(">I", d[p:p + 4])[0]
        p += 4
        if tok == FDT_BEGIN_NODE:
            end = d.index(b"\x00", p)
            name = d[p:end].decode("utf-8", "replace")
            p = (end + 4) & ~3
            cur = "/" if not stack else stack[-1].rstrip("/") + "/" + name
            stack.append(cur)
            nodes[cur] = {}
        elif tok == FDT_END_NODE:
            if not stack:
                raise ValueError("END_NODE 多于 BEGIN_NODE")
            stack.pop()
        elif tok == FDT_PROP:
            ln, nameoff = struct.unpack(">II", d[p:p + 8])
            p += 8
            val = d[p:p + ln]
            nend = d.index(b"\x00", off_strings + nameoff)
            nm = d[off_strings + nameoff:nend].decode()
            if stack:
                nodes[stack[-1]][nm] = val
                offsets[(stack[-1], nm)] = p
            p = (p + ln + 3) & ~3
        elif tok == FDT_NOP:
            continue
        elif tok == FDT_END:
            break
        else:
            raise ValueError("未知 token %d @ %d" % (tok, p - 4))
    phandles = {}
    for pth, props in nodes.items():
        for key in ("phandle", "linux,phandle"):
            if key in props and len(props[key]) >= 4:
                phandles[struct.unpack(">I", props[key][:4])[0]] = pth
    return nodes, phandles, offsets


def build_dtb(tree):
    """仅用于 --selftest：扁平路径树 → 合法 DTB 字节流。"""
    strings, stroff, struct_items = bytearray(), {}, bytearray()

    def add_str(s):
        if s not in stroff:
            stroff[s] = len(strings)
            strings.extend(s.encode() + b"\x00")
        return stroff[s]

    def pad4(buf):
        return buf + b"\x00" * ((4 - len(buf) % 4) % 4)

    root_props, root_children = {}, {}
    for path, props in tree.items():
        if path == "/":
            root_props = props
            continue
        parts = [x for x in path.strip("/").split("/") if x]
        cur = root_children
        for i, part in enumerate(parts):
            if part not in cur:
                cur[part] = ({}, {})
            node = cur[part]
            if i == len(parts) - 1:
                node[0].update(props)
            cur = node[1]

    def emit(children, props):
        buf = bytearray()
        for pname in sorted(props):
            val = props[pname]
            buf += struct.pack(">III", FDT_PROP, len(val), add_str(pname)) + pad4(val)
        for name in sorted(children):
            cprops, cchildren = children[name]
            buf += struct.pack(">I", FDT_BEGIN_NODE) + pad4(name.encode() + b"\x00")
            buf += emit(cchildren, cprops)
            buf += struct.pack(">I", FDT_END_NODE)
        return bytes(buf)

    struct_items += struct.pack(">I", FDT_BEGIN_NODE) + b"\x00"
    struct_items += b"\x00" * ((4 - len(struct_items) % 4) % 4)
    struct_items += emit(root_children, root_props)
    struct_items += struct.pack(">I", FDT_END_NODE)
    struct_items += struct.pack(">I", FDT_END)
    total = 40 + len(struct_items) + len(strings)
    hdr = struct.pack(">10I", FDT_MAGIC, total, 40, 40 + len(struct_items), 0,
                      17, 16, 0, len(strings), len(struct_items))
    return hdr + bytes(struct_items) + bytes(strings)


# ---------------------------------------------------------------- 小工具
def _s(v):
    return v.split(b"\x00")[0].decode("utf-8", "replace") if isinstance(v, bytes) else ""


def _strings(v):
    return [x.decode("utf-8", "replace") for x in v.split(b"\x00") if x] if isinstance(v, bytes) else []


def _cell(v, idx=0):
    if not isinstance(v, bytes) or len(v) < (idx + 1) * 4:
        return None
    return struct.unpack(">I", v[idx * 4:idx * 4 + 4])[0]


def _find(nodes, key, compat=None):
    if key.startswith("/"):
        return key if key in nodes else None
    hits = [p for p in nodes if p.rsplit("/", 1)[-1] == key]
    if not hits and compat:
        hits = [p for p, props in nodes.items() if compat in _strings(props.get("compatible"))]
    return sorted(hits, key=lambda p: (p.count("/"), p))[0] if hits else None


def _base_addr(reg):
    if not isinstance(reg, bytes) or len(reg) < 8 or len(reg) % 4:
        return None
    cells = struct.unpack(">%dI" % (len(reg) // 4), reg)
    return (cells[0] << 32) | cells[1]


def _status(nodes, path):
    if not path:
        return "okay(默认)"
    return _s(nodes[path].get("status")) or "okay(默认)"


# ---------------------------------------------------------------- 判据
def truth_verdict(T, expect="ttyS2"):
    """真值树（基准件）自身自洽性。

    expect = 该基准件的控制台口径：
      ttyS2   —— fnOS 能启动树：/chosen 必有 stdout-path=serial2:1500000n8，
                 fiq-debugger 必须关（否则 uart2 被独占成 ttyFIQ0）。
      ttyFIQ0 —— armbian 提取件：引导参数由 U-Boot/armbianEnv 给（可以没有
                 /chosen），fiq-debugger 必须 okay 且 serial-id=2 / 1500000。
    """
    fails = []
    root = T.get("/", {})
    compat = _strings(root.get("compatible"))
    if "ai733,rk3588" not in compat or "rockchip,rk3588" not in compat:
        fails.append("真值树根 compatible 不是 ai733,rk3588 + rockchip,rk3588：%s" % compat)
    if _s(root.get("model")) != "AI733 RK3588 Board":
        fails.append("真值树 model 不是 AI733 RK3588 Board：%s" % _s(root.get("model")))
    chosen = T.get("/chosen", {})
    if "bootargs" in chosen:
        fails.append("真值树 /chosen 带 bootargs（不应出现）")
    sp = _s(chosen.get("stdout-path"))
    fiq = _find(T, "fiq-debugger")
    if expect == "ttyS2":
        if "feb50000" not in sp and "serial2" not in sp:
            fails.append("真值树 stdout-path 未指向 uart2：%s" % sp)
        if "1500000" not in sp:
            fails.append("真值树 stdout-path 波特率不是 1500000：%s" % sp)
        if fiq and _status(T, fiq) == "okay":
            fails.append("真值树仍有使能的 fiq-debugger（与 ttyS2 真值冲突）")
    elif expect == "ttyFIQ0":
        if sp and "feb50000" not in sp and "serial2" not in sp:
            fails.append("真值树 stdout-path 指向了非 uart2：%s" % sp)
        if not fiq:
            fails.append("真值树缺 fiq-debugger（ttyFIQ0 口径）")
        else:
            if _status(T, fiq) != "okay":
                fails.append("真值树 fiq-debugger status=%s（ttyFIQ0 口径应为 okay）" % _status(T, fiq))
            if _cell(T[fiq].get("rockchip,serial-id")) != 2:
                fails.append("真值树 fiq serial-id=%s（应为 2/uart2）" % _cell(T[fiq].get("rockchip,serial-id")))
            if _cell(T[fiq].get("rockchip,baudrate")) != 1500000:
                fails.append("真值树 fiq baudrate=%s（应为 1500000）" % _cell(T[fiq].get("rockchip,baudrate")))
    else:
        fails.append("未知真值 console 口径：%s（只接受 ttyS2 / ttyFIQ0）" % expect)
    return fails


def board_identity_verdict(B):
    fails, warns = [], []
    root = B.get("/", {})
    compat = _strings(root.get("compatible"))
    model = _s(root.get("model"))
    if model != "AI733 RK3588 Board":
        fails.append("板级 model=%s（真值=AI733 RK3588 Board）" % model)
    if "ai733,rk3588" not in compat or "rockchip,rk3588" not in compat:
        fails.append("板级 compatible 缺 ai733,rk3588 / rockchip,rk3588：%s" % compat)
    if "rockchip,rk3588-evb7-lp4-v10" in compat:
        fails.append("板级 compatible 残留 EVB7 公版模板名（Debian 取证件是证据，不是硬件真值）")
    if "bootargs" in B.get("/chosen", {}):
        fails.append("板级 /chosen 带 bootargs（U-Boot 不会注入 root=，也会盖掉现场值）")
    return fails, warns


def console_verdict(B, console):
    fails = []
    if console is None:
        return ["未指定 --console，拒绝在无控制台口径下放行（必须显式 ttyFIQ0 或 ttyS2）"]
    fiq = _find(B, "fiq-debugger")
    uart = _find(B, "serial@feb50000")
    sp = _s(B.get("/chosen", {}).get("stdout-path"))
    if console == "ttyFIQ0":
        if not fiq:
            fails.append("ttyFIQ0 口径缺 /fiq-debugger")
        else:
            if _status(B, fiq) != "okay":
                fails.append("ttyFIQ0 口径 fiq-debugger status=%s（应为 okay）" % _status(B, fiq))
            sid = _cell(B[fiq].get("rockchip,serial-id"))
            baud = _cell(B[fiq].get("rockchip,baudrate"))
            if sid != 2:
                fails.append("ttyFIQ0 口径 fiq serial-id=%s（应为 2/uart2）" % sid)
            if baud != 1500000:
                fails.append("ttyFIQ0 口径 fiq baudrate=%s（应为 1500000）" % baud)
        if uart and _status(B, uart) != "disabled":
            fails.append("ttyFIQ0 口径 uart2 必须 disabled（否则与 FIQ 同脚争用）")
        if sp and "feb50000" not in sp:
            fails.append("ttyFIQ0 口径若写 stdout-path，必须指向 uart2，实为 %s" % sp)
    elif console == "ttyS2":
        if fiq and _status(B, fiq) == "okay":
            fails.append("ttyS2 口径 fiq-debugger 仍使能（会独占 uart2 注册 ttyFIQ0）")
        if not uart:
            fails.append("ttyS2 口径缺 /serial@feb50000")
        elif _status(B, uart) != "okay":
            fails.append("ttyS2 口径 uart2 status=%s（应为 okay）" % _status(B, uart))
        if "feb50000" not in sp and "serial2" not in sp:
            fails.append("ttyS2 口径缺 stdout-path=serial2:1500000n8：%s" % sp)
        if "1500000" not in sp:
            fails.append("ttyS2 口径 stdout-path 波特率不是 1500000：%s" % sp)
    else:
        fails.append("未知 --console=%s（只接受 ttyFIQ0 / ttyS2）" % console)
    return fails


def hardware_verdict(T, B):
    fails, warns = [], []
    hits = 0
    for key, compat in HW_NODES:
        tp = _find(T, key, compat)
        if tp is None:
            continue
        hits += 1
        bp = _find(B, key, compat)
        if bp is None:
            fails.append("硬件节点 %-22s 真值有、板级缺失" % key)
            continue
        if key not in ADDR_SKIP:
            ta, ba = _base_addr(T[tp].get("reg")), _base_addr(B[bp].get("reg"))
            if ta is not None and ba is not None and ta != ba:
                fails.append("硬件节点 %-22s 物理基址冲突 真值=0x%x 板级=0x%x" % (key, ta, ba))
        if key not in CONSOLE_KEYS:
            ts, bs = _status(T, tp), _status(B, bp)
            if ts.replace("(默认)", "") != bs.replace("(默认)", ""):
                warns.append("%-22s status 真值=%s / 板级=%s（内核策略差异，非硬件冲突）" % (key, ts, bs))
    if hits < MIN_TRUTH_HITS:
        fails.append("真值树只命中 %d 个关键节点（最低 %d），拒绝空交集假绿" % (hits, MIN_TRUTH_HITS))
    return fails, warns, hits


def verdict(T, B, console, truth_console="ttyS2"):
    fails = list(truth_verdict(T, truth_console))
    f, w = board_identity_verdict(B)
    fails += f
    fails += console_verdict(B, console)
    f, w2, hits = hardware_verdict(T, B)
    fails += f
    return fails, w + w2, hits


def check(truth_path, board_path, console=None, truth_console="ttyS2"):
    T = parse_fdt(truth_path)[0]
    B = parse_fdt(board_path)[0]
    return verdict(T, B, console, truth_console)


# ---------------------------------------------------------------- 自测
def _selftest_tree(console):
    tree = {
        "/": {"model": b"AI733 RK3588 Board\x00",
              "compatible": b"ai733,rk3588\x00rockchip,rk3588\x00"},
        "/chosen": {"stdout-path": b"serial2:1500000n8\x00"},
    }
    for key in HW_KEYS:
        path = "/" + key
        props = {"status": b"okay\x00"}
        if key not in ("pwm-fan", "mcu_s105@40", "pcf8563@51"):
            props["reg"] = struct.pack(">IIII", 0, 0x10000000 + HW_KEYS.index(key) * 0x1000, 0, 0x1000)
        tree[path] = props
    if console == "ttyFIQ0":
        tree["/chosen"] = {}
        tree["/fiq-debugger"] = {"status": b"okay\x00",
                                 "rockchip,serial-id": struct.pack(">I", 2),
                                 "rockchip,baudrate": struct.pack(">I", 1500000)}
        tree["/serial@feb50000"]["status"] = b"disabled\x00"
    return tree


def selftest():
    print("[selftest] hardware-truth-gate（fnOS 硬件真值 / 双 console 口径）")
    ok = True
    paths = []
    try:
        truth_tree = _selftest_tree("ttyS2")  # 真值永远是 fnOS 的 ttyS2 + stdout-path
        for console in ("ttyS2", "ttyFIQ0"):
            pos = _selftest_tree(console)
            neg_bootargs = {k: dict(v) for k, v in pos.items()}
            neg_bootargs["/chosen"] = dict(neg_bootargs["/chosen"])
            neg_bootargs["/chosen"]["bootargs"] = b"root=PARTUUID=614e0000-0000\x00"
            neg_evb = {k: dict(v) for k, v in pos.items()}
            neg_evb["/"] = dict(neg_evb["/"])
            neg_evb["/"]["compatible"] = b"ai733,rk3588\x00rockchip,rk3588-evb7-lp4-v10\x00"
            neg_addr = {k: dict(v) for k, v in pos.items()}
            neg_addr["/ethernet@fe1b0000"] = dict(neg_addr["/ethernet@fe1b0000"])
            cells = list(struct.unpack(">4I", pos["/ethernet@fe1b0000"]["reg"]))
            cells[1] += 0x1000
            neg_addr["/ethernet@fe1b0000"]["reg"] = struct.pack(">4I", *cells)
            neg_node = {k: dict(v) for k, v in pos.items()}
            del neg_node["/mcu_s105@40"]
            cases = [
                ("pos", pos, console, True, "正例 %s 应放行" % console),
                ("bootargs", neg_bootargs, console, False, "负例 bootargs 应拦下"),
                ("evb7", neg_evb, console, False, "负例 EVB7 兼容串应拦下"),
                ("addr", neg_addr, console, False, "负例 物理基址冲突应拦下"),
                ("missing", neg_node, console, False, "负例 关键节点缺失应拦下"),
            ]
            for name, tree, con, want_pass, title in cases:
                fd1, tpath = tempfile.mkstemp(suffix=".dtb")
                fd2, bpath = tempfile.mkstemp(suffix=".dtb")
                with os.fdopen(fd1, "wb") as f:
                    f.write(build_dtb(truth_tree))
                with os.fdopen(fd2, "wb") as f:
                    f.write(build_dtb(tree))
                paths += [tpath, bpath]
                fails, _, _ = verdict(parse_fdt(tpath)[0], parse_fdt(bpath)[0], con)
                good = (not fails) if want_pass else bool(fails)
                print("  %s %s%s" % ("✅" if good else "❌", title,
                                      "" if good else "  fails=%s" % fails[:2]))
                ok &= good

        # ---- 双真值口径：armbian 件没有 /chosen、fiq-debugger 是 okay ----
        # 同一份板级树，配 armbian 基准（truth-console=ttyFIQ0）必须放行；
        # 拿它去套 fnOS 的 ttyS2 口径必须判红（防把两套 console 口径混用）。
        arm = _selftest_tree("ttyFIQ0")
        arm.pop("/chosen", None)
        board = _selftest_tree("ttyFIQ0")
        fd1, tpath = tempfile.mkstemp(suffix=".dtb")
        fd2, bpath = tempfile.mkstemp(suffix=".dtb")
        with os.fdopen(fd1, "wb") as f:
            f.write(build_dtb(arm))
        with os.fdopen(fd2, "wb") as f:
            f.write(build_dtb(board))
        paths += [tpath, bpath]
        T, B = parse_fdt(tpath)[0], parse_fdt(bpath)[0]
        fails, _, _ = verdict(T, B, "ttyFIQ0", "ttyFIQ0")
        print("  %s armbian 基准（无 /chosen + fiq okay）应放行" % ("✅" if not fails else "❌"))
        ok &= not fails
        fails2, _, _ = verdict(T, B, "ttyFIQ0", "ttyS2")
        print("  %s armbian 基准套 ttyS2 口径应判红（口径不可混用）" % ("✅" if fails2 else "❌"))
        ok &= bool(fails2)
    finally:
        for p in paths:
            try:
                os.unlink(p)
            except OSError:
                pass
    print("[selftest] %s" % ("通过" if ok else "失败"))
    return 0 if ok else 1


def main(argv):
    if "--selftest" in argv[1:]:
        return selftest()
    if len(argv) < 3 or argv[1].startswith("-"):
        print(__doc__)
        return 2
    console = None
    truth_console = "ttyS2"
    if "--truth-console" in argv:
        i = argv.index("--truth-console")
        if i + 1 >= len(argv):
            print("✗ --truth-console 缺参数")
            return 2
        truth_console = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    if "--console" in argv:
        i = argv.index("--console")
        if i + 1 >= len(argv):
            print("✗ --console 缺参数")
            return 2
        console = argv[i + 1]
    fails, warns, hits = check(argv[1], argv[2], console, truth_console)
    for w in warns:
        print("  🟡 %s" % w)
    if fails:
        print("\n[gate] ❌ 硬件事实门禁未通过（%d 条，真值命中 %d 节点）" % (len(fails), hits))
        for f in fails:
            print("  · %s" % f)
        return 1
    print("[gate] ✅ 硬件事实一致（真值命中 %d 节点 / console=%s）" % (hits, console))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
