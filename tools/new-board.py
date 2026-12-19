#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""new-board.py —— 新增一块飞牛板的一键脚手架（骨架 + 原厂取证 + 差异报告 + 门禁）

面向场景：手上只有一块跑着**原厂系统**的板子（或一份原厂整机固件），要从零做成
lyw-fn 里能装配、能出固件、能过全量覆盖门禁的一块标准板。

它做的事（都是机械步骤，板级事实仍需人复核）：
  1) 建标准骨架：dts/ assets/ refs/ gates/ uboot/ docs/ + board.toml + workflow 条目；
  2) 取证：从原厂整机 img（自动解 .gz/.xz、解 GPT、扫 FDT）或已导出的真值 dtb 里，
     选出节点数最多、最完整的**内核真值 DTB**，归档 refs/ 并反编译；
  3) 出差异报告 docs/align-report.md：把真值里的板级事实（网口/存储/USB/PCIe/PMIC/
     灯/风扇/音频/RTC/按键/串口/加速器）逐项列成对照表，照它把事实填进板级 DTS；
  4) 生成可编译的最小 DTS 骨架（飞牛 6.18 树 SoC 基线 + 加速器全家桶 include）；
  5) 登记 firmware-names.tsv、生成每板 workflow、跑仓内全部静态门禁；
  6) 给了 --kernel-tree 时用同一棵树 cpp+dtc 现编并跑 dts-coverage 动态判据。

用法：
  # 场景 A：只有板子跑原厂系统 —— 先在板子上采集事实（生成采集脚本）
  python3 tools/new-board.py collect --out /tmp/collect-factory.sh

  # 场景 B：已有原厂固件整机 img / 已导出的真值 dtb
  python3 tools/new-board.py init <id> --soc rk3588 \
      --name "厂商 型号（RK3588）" --model-id vendor,board --model-name "Vendor Board" \
      --image factory.img.xz                 # 或 --dtb /path/fdt

  # 反复检查（补完 DTS 后）
  python3 tools/new-board.py check <id> [--kernel-tree /path/to/linux-6.18.y]
  python3 tools/new-board.py --selftest
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "common"))
import board as B  # noqa: E402

SOCS = {
    "rk3568": {
        "defconfig": "generic-rk3568_defconfig",
        "uboot_dtb": "rockchip/rk3568-generic.dtb",
        "dtsi": "rk3568.dtsi",
        "accel": ['#define DT_ENABLE_NPU 1', '#include "rk3568-ip.dtsi"'],
        "frag_extra": "CONFIG_PHY_ROCKCHIP_SNPS_PCIE3=y",
        "default_stdout": "serial2:1500000n8",
    },
    "rk3588": {
        "defconfig": "generic-rk3588_defconfig",
        "uboot_dtb": "rockchip/rk3588-generic.dtb",
        "dtsi": "rk3588.dtsi",
        "accel": ['#include "rk3588-rk806-single.dtsi"', '#include "rk3588-vngpu.dtsi"',
                  '#include "rk3588-vgnpu-supply.dtsi"'],
        "frag_extra": "",
        "default_stdout": "serial2:1500000n8",
    },
}

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
FDT_MAGIC = b"\xd0\x0d\xfe\xed"


def _load_mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _dc():
    return _load_mod("dts_coverage_nb", os.path.join(ROOT, "tools", "dts-coverage.py"))


def parse_fdt_bytes(data: bytes):
    """用 dts-coverage.parse_dtb 的同一套解析（临时文件落地，避免重复实现）。"""
    with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
        f.write(data)
        p = f.name
    try:
        return _dc().parse_dtb(p)
    finally:
        os.unlink(p)


def _pstr(props, key):
    return props.get(key, b"").rstrip(b"\0").decode("utf-8", "replace")


def _status(nodes, path):
    parts = [x for x in path.split("/") if x]
    cur = ""
    st = "okay"
    for part in parts:
        cur += "/" + part
        if cur in nodes and "status" in nodes[cur]["props"]:
            st = _pstr(nodes[cur]["props"], "status")
    return st


def gpt_partitions(path):
    """极简 GPT 解析：返回 [(name, start_byte, end_byte)]（不含保护 MBR）。"""
    with open(path, "rb") as f:
        f.seek(512)
        hdr = f.read(512)
        if len(hdr) < 92 or hdr[:8] != b"EFI PART":
            return []
        ent_lba, num, ent_size = struct.unpack_from("<QII", hdr, 72)
        if not ent_size or ent_size > 4096 or num > 512:
            return []
        f.seek(ent_lba * 512)
        raw = f.read(num * ent_size)
    parts = []
    for i in range(num):
        e = raw[i * ent_size:(i + 1) * ent_size]
        if len(e) < 128:
            break
        if e[:16] == b"\0" * 16:
            continue
        first, last = struct.unpack_from("<QQ", e, 32)
        name = e[56:128].decode("utf-16le", "replace").rstrip("\0")
        parts.append((name, first * 512, (last + 1) * 512))
    return parts


def _scan_fdts(data: bytes, start=0, end=None, min_nodes=50):
    """在字节区间里找 FDT，解析出 (nodes, model, compatible, size, offset, bytes)。"""
    end = len(data) if end is None else min(end, len(data))
    out = []
    pos = start
    while True:
        i = data.find(FDT_MAGIC, pos, end)
        if i < 0:
            break
        pos = i + 4
        if i + 40 > end:
            break
        try:
            tot = struct.unpack(">I", data[i:i + 8][4:8])[0]
        except struct.error:
            continue
        if tot < 40 or i + tot > len(data):
            continue
        try:
            nodes = parse_fdt_bytes(data[i:i + tot])
        except Exception:  # noqa: BLE001
            continue
        if len(nodes) < min_nodes:
            continue
        root = nodes.get("/", {}).get("props", {})
        out.append({
            "nodes": len(nodes),
            "model": _pstr(root, "model"),
            "compatible": _pstr(root, "compatible").replace("\0", ", "),
            "size": tot,
            "offset": i,
            "bytes": data[i:i + tot],
        })
    return out


def find_truth_dtb(image: str):
    """从原厂整机镜像里选真值 DTB：优先 boot 分区，节点数最多者胜出。"""
    tmp = tempfile.mkdtemp(prefix="nb-img-")
    try:
        path = image
        low = image.lower()
        if low.endswith(".gz"):
            path = os.path.join(tmp, "disk.img")
            with gzip.open(image, "rb") as src, open(path, "wb") as dst:
                shutil.copyfileobj(src, dst)
        elif low.endswith(".xz"):
            path = os.path.join(tmp, "disk.img")
            with lzma.open(image, "rb") as src, open(path, "wb") as dst:
                shutil.copyfileobj(src, dst)

        parts = gpt_partitions(path)
        size = os.path.getsize(path)
        ranges = []
        boot = [(n, s, e) for n, s, e in parts if "boot" in n.lower()]
        if boot:
            ranges += [(s, e) for _, s, e in boot]
        if not parts:
            ranges.append((0, min(size, 256 * 1024 * 1024)))
        else:
            # p1 兜底（boot 分区改名/未叫 boot 时）
            ranges.append((parts[0][1], parts[0][2]))

        best = None
        with open(path, "rb") as f:
            for s, e in ranges:
                f.seek(s)
                chunk = f.read(max(0, e - s))
                for c in _scan_fdts(chunk):
                    c["abs_offset"] = s + c["offset"]
                    if best is None or c["nodes"] > best["nodes"]:
                        best = c
        return best
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def truth_facts(nodes):
    """从真值 DTB 提取板级事实清单（供 align-report 对照）。"""
    def rows(pred, cols=()):
        out = []
        for p in sorted(nodes):
            if p.startswith("/__symbols") or p == "/":
                continue
            if path_skip(p):
                continue
            n = nodes[p]
            if pred(p, n):
                item = {"path": p, "status": _status(nodes, p)}
                for c in cols:
                    item[c] = _pstr(n["props"], c)
                out.append(item)
        return out

    def path_skip(p):
        return p.startswith(("/pinctrl", "/__symbols__", "/aliases", "/chosen"))

    def comp(p, n):
        return _pstr(n["props"], "compatible")

    cat = {}
    cat["串口"] = rows(lambda p, n: p.count("/") == 1 and p.startswith("/serial@"), ("compatible",))
    cat["网口"] = rows(lambda p, n: any(k in comp(p, n) for k in ("ethernet", "gmac", "stmmac", "dwmac")),
                       ("compatible", "phy-mode", "phy-handle", "snps,reset-gpio", "tx_delay", "rx_delay"))
    cat["存储 MMC/SD"] = rows(lambda p, n: p.count("/") == 1 and p.startswith("/mmc@"), ("compatible", "bus-width", "non-removable"))
    cat["USB"] = rows(lambda p, n: p.count("/") == 1 and (p.startswith("/usb") or p.startswith("/usbdp") or "usb" in comp(p, n).lower()),
                      ("compatible", "dr_mode", "phy-supply"))
    cat["PCIe/SATA"] = rows(lambda p, n: p.count("/") == 1 and (p.startswith("/pcie@") or p.startswith("/sata@")),
                            ("compatible", "num-lanes", "max-link-speed"))
    cat["PMIC/regulator"] = rows(lambda p, n: p.startswith("/regulator") or "/regulator" in comp(p, n) or "pmic" in comp(p, n).lower() or p.count("/") == 1 and p.startswith("/i2c@") and "/" in p,
                                 ("compatible", "regulator-name", "regulator-min-microvolt", "regulator-max-microvolt"))
    # PMIC 子 regulator：单独夹一层
    cat["PMIC/regulator"] = [r for r in rows(lambda p, n: ("regulator-name" in n["props"]) or "pmic@" in p or p.count("/") == 1 and p.startswith("/i2c@") and "pmic" in comp(p, n).lower(),
                                              ("compatible", "regulator-name", "regulator-min-microvolt", "regulator-max-microvolt"))]
    cat["LED/按键"] = rows(lambda p, n: ("gpio-leds" in comp(p, n) or "leds" in p or "keys" in p or "key" in p.lower() or "gpio-keys" in comp(p, n)),
                           ("compatible", "label", "linux,code", "gpios"))
    cat["PWM/风扇"] = rows(lambda p, n: p.count("/") == 1 and (p.startswith("/pwm@") or "pwm-fan" in comp(p, n) or "fan" in p.lower()),
                           ("compatible", "pwms", "cooling-levels"))
    cat["音频/I2C 外设"] = rows(lambda p, n: p.count("/") >= 2 and (p.split("/")[1].startswith("i2c@") or p.startswith("/i2s@") or "sound" in p),
                                ("compatible", "reg", "status"))
    cat["RTC/温度/ADC"] = rows(lambda p, n: p.count("/") >= 2 and ("rtc" in comp(p, n).lower() or "hym8563" in comp(p, n).lower() or "rtc" in p),
                               ("compatible", "reg"))
    cat["加速器（GPU/NPU/VPU/RGA/JPEG/MPP）"] = rows(
        lambda p, n: any(k in comp(p, n).lower() for k in ("gpu", "mali", "rknpu", "npu@", "vdec", "venc", "vdpu", "vepu", "rga", "jpeg", "mpp", "av1")),
        ("compatible",))
    return cat


def render_dts(bid, soc, model, model_id, stdout):
    sc = SOCS[soc]
    accel = "\n".join(sc["accel"])
    if soc == "rk3588":
        rails = [
            "",
            "\t/* TODO 供电轨：上面 rk806 片段依赖这两个固定轨，按真值/原理图改 */",
            "\tvcc5v0_sys: vcc5v0-sys {",
            '\t\tcompatible = "regulator-fixed";',
            '\t\tregulator-name = "vcc5v0_sys";',
            "\t\tregulator-always-on;",
            "\t\tregulator-boot-on;",
            "\t\tregulator-min-microvolt = <5000000>;",
            "\t\tregulator-max-microvolt = <5000000>;",
            "\t};",
            "",
            "\tvcc_1v1_nldo_s3: vcc-1v1-nldo-s3 {",
            '\t\tcompatible = "regulator-fixed";',
            '\t\tregulator-name = "vcc_1v1_nldo_s3";',
            "\t\tregulator-always-on;",
            "\t\tregulator-boot-on;",
            "\t\tregulator-min-microvolt = <1100000>;",
            "\t\tregulator-max-microvolt = <1100000>;",
            "\t\tvin-supply = <&vcc5v0_sys>;",
            "\t};",
            "",
            "\t/* TODO NPU 供电：真值多为 i2c 上的 rk8602，此处先占位保证骨架可编译 */",
            "\tvdd_npu_s0: vdd-npu-s0 {",
            '\t\tcompatible = "regulator-fixed";',
            '\t\tregulator-name = "vdd_npu_s0";',
            "\t\tregulator-always-on;",
            "\t\tregulator-boot-on;",
            "\t\tregulator-min-microvolt = <900000>;",
            "\t\tregulator-max-microvolt = <900000>;",
            "\t\tvin-supply = <&vcc5v0_sys>;",
            "\t};",
        ]
    else:
        rails = [
            "",
            "\t/* TODO 供电轨：占位固定轨保证骨架可编译；按实际 PMIC（如 rk809/rk817）替换 */",
            "\tvdd_logic: vdd-logic {",
            '\t\tcompatible = "regulator-fixed";',
            '\t\tregulator-name = "vdd_logic";',
            "\t\tregulator-min-microvolt = <1000000>;",
            "\t\tregulator-max-microvolt = <1000000>;",
            "\t\tregulator-always-on;",
            "\t\tregulator-boot-on;",
            "\t};",
            "",
            "\tvdd_gpu: vdd-gpu {",
            '\t\tcompatible = "regulator-fixed";',
            '\t\tregulator-name = "vdd_gpu";',
            "\t\tregulator-min-microvolt = <900000>;",
            "\t\tregulator-max-microvolt = <900000>;",
            "\t\tregulator-always-on;",
            "\t\tregulator-boot-on;",
            "\t};",
            "",
            "\tvdd_npu: vdd-npu {",
            '\t\tcompatible = "regulator-fixed";',
            '\t\tregulator-name = "vdd_npu";',
            "\t\tregulator-min-microvolt = <900000>;",
            "\t\tregulator-max-microvolt = <900000>;",
            "\t\tregulator-always-on;",
            "\t\tregulator-boot-on;",
            "\t};",
            "",
            "\tvdd_cpu: vdd-cpu {",
            '\t\tcompatible = "regulator-fixed";',
            '\t\tregulator-name = "vdd_cpu";',
            "\t\tregulator-min-microvolt = <1000000>;",
            "\t\tregulator-max-microvolt = <1000000>;",
            "\t\tregulator-always-on;",
            "\t\tregulator-boot-on;",
            "\t};",
        ]
    lines = [
        "// SPDX-License-Identifier: (GPL-2.0+ OR MIT)",
        "/*",
        f" * {model} —— 官方飞牛（unifreq/linux-6.18.y）板级设备树（新板骨架）",
        " * 生成：tools/new-board.py",
        " * 对照真值：refs/*.dts + docs/align-report.md（逐项把板级事实补进本文件）",
        " * 规则：SoC 通用部分全部来自飞牛内核树；本文件只写板级差异。",
        " */",
        "",
        "/dts-v1/;",
        "",
        "#include <dt-bindings/gpio/gpio.h>",
        "#include <dt-bindings/leds/common.h>",
        "#include <dt-bindings/input/input.h>",
        "#include <dt-bindings/phy/phy.h>",
        "#include <dt-bindings/pinctrl/rockchip.h>",
        f'#include "{sc["dtsi"]}"',
        "",
        "/* 标准 B：加速器节点（GPU/NPU/VPU/RGA/JPEG/MPP 等）拆在 IP dtsi，必须显式纳入 */",
        accel,
        "",
        "/ {",
        f'\tmodel = "{model}";',
        f'\tcompatible = "{model_id}", "rockchip,{soc}";',
        "",
        "\tchosen {",
        f'\t\tstdout-path = "{stdout}";',
        "\t};",
        "",
        "\t/* TODO 板级节点：电源轨 / LED / 风扇 / 网口 / 存储 / 串口 / 加速器开关 */",
        "\t/* 逐项对照 docs/align-report.md，并在 gates/dts-gate.sh 里钉死每条判据 */",
    ] + rails + [
        "};",
        "",
        "/* TODO 控制台串口：按真值 stdout-path 启用对应 uart（下面默认 serial2） */",
        "&uart2 {",
        '\tstatus = "okay";',
        "};",
    ]
    lines.append("")
    return "\n".join(lines)


def render_gate(bid, model, model_id, stdout_uart):
    return f"""#!/usr/bin/env bash
#==========================================================================
# {bid} DTB 硬门禁（新板骨架，随事实补齐逐步加条；每条都要有出处）
# 生成：tools/new-board.py；入口固定 gates/dts-gate.sh
#==========================================================================
set -euo pipefail

if [[ "${{1:-}}" == "--selftest" ]]; then
    W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
    cat >"$W/good.dts" <<'EOF'
/dts-v1/;
/ {{
    model = "{model}";
    compatible = "{model_id}", "rockchip,__SOC__";
    chosen {{ stdout-path = "{stdout_uart}"; }};
}};
EOF
    cp "$W/good.dts" "$W/bad.dts"
    sed -i 's/{model}/WRONG/' "$W/bad.dts"
    dtc -I dts -O dtb -o "$W/good.dtb" "$W/good.dts" 2>/dev/null
    dtc -I dts -O dtb -o "$W/bad.dtb" "$W/bad.dts" 2>/dev/null
    bash "$0" "$W/good.dtb" >/dev/null 2>&1 || {{ echo "✗ 正例被误判红"; exit 1; }}
    if bash "$0" "$W/bad.dtb" >/dev/null 2>&1; then echo "✗ 负例没红（判据不干活）"; exit 1; fi
    echo "✓ dts-gate 自测通过"
    exit 0
fi

DTB="${{1:?用法: $0 <dtb 路径>}}"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
dtc -I dtb -O dts "$DTB" -o "$WORK/board.dts" 2>/dev/null
DTS="$WORK/board.dts"
FAILS=0
fail() {{ echo "✗ $*" >&2; FAILS=$((FAILS+1)); }}
ok()   {{ echo "  ✓ $*"; }}

echo "==== {bid} DTB 门禁：$DTB ===="

grep -q 'model = "{model}"' "$DTS" && ok "model 在位" || fail "model 不符（应为 {model}）"
grep -q '{model_id}' "$DTS" && ok "compatible 在位" || fail "缺 compatible {model_id}"
grep -q 'stdout-path' "$DTS" && ok "chosen stdout-path 在位" || fail "缺 chosen stdout-path"
if sed -n '/^\\tchosen {{/,/^\\t}};/p' "$DTS" | grep -q 'bootargs'; then
    fail "/chosen 带 bootargs（挂根事故根因，bootargs 交给引导器）"
else
    ok "/chosen 无 bootargs"
fi
grep -q 'serial@{stdout_uart}' "$DTS" && ok "串口节点在位" || true

if [[ "$FAILS" -eq 0 ]]; then
    echo "✓ 全部门禁通过"
else
    echo "✗ 失败 $FAILS 条" >&2
    exit 1
fi
"""


def render_board_toml(bid, soc, name, model_id, model_name, dts_name, label):
    sc = SOCS[soc]
    frag_extra = sc["frag_extra"]
    uboot_frag = """
# 板级 U-Boot 设备树覆盖（可选）。默认用主线 generic DTB；确实需要板级 U-Boot 设备树时
# 才在这里写 / { model = ...; compatible = ...; }; 与 &uart2 / &sdhci 等追加节点。
"""
    def_frag = f"""# 叠加在 {sc['defconfig']} 之上：U-Boot 只负责找到 p1 的 boot.scr 并交接内核/DTB。
# 外设（网卡/风扇/灯/NPU/显示）一律由飞牛内核树里的板级 DTB 管，U-Boot 不重复配置。
CONFIG_PCI=y
CONFIG_PCIE_ROCKCHIP_DW_HOST=y
CONFIG_NVME_PCI=y
CONFIG_CMD_NVME=y
{frag_extra}
"""
    toml = f"""#==========================================================================
# {name}（{soc.upper()}）官方飞牛 fnOS 板级契约（new-board.py 新板骨架）
# 事实来源：refs/ 真值 DTB + docs/align-report.md
# 待办：补齐 DTS 事实表、assets/board.json、板级判据后再上机
#==========================================================================
id = "{bid}"
name = "{name}"
soc = "{soc}"
model_id = "{model_id}"
model_name = "{model_name}"

[base]
label = "{label}"
repo = "linyueweia/fnnas-base-images"
asset = "fnnas-official-arm64-image_rockchip.img.gz"
tag = "latest"

[dtb]
name = "{dts_name}.dtb"
dts = "dts/{dts_name}.dts"

[kernel]
repo = "https://github.com/unifreq/linux-6.18.y.git"
ref = "main"

[payload]
build = "uboot"
offset = 17408
window = 16777216
require_magic = ["RKNS@0x8000", "FIT@0x800000"]
pad = true

[uboot]
source = "https://github.com/u-boot/u-boot.git"
tag = "v2026.04"
rkbin = "https://github.com/rockchip-linux/rkbin.git"
rkbin_ref = "master"
defconfig = "{sc['defconfig']}"
defconfig_fragment = "uboot/defconfig.fragment"
dtb = "{sc['uboot_dtb']}"
uboot_fragment = "uboot/uboot.fragment"

[env]
files = ["fnEnv.txt"]
unset = ["initrdfile"]
[env.set]
soc = "{soc}"
extraargs = "cma=256M"

[assemble]
remove_extlinux = true
anchor_fstab = true
mask = ["nut-monitor", "nut-server", "exim4"]
must_not_mask = ["pwm-fancontrol"]

[board_json]
omit_reason = "新板骨架：待从 refs/ 真值与实机确认 LED/风扇后生成 assets/board.json，并改为 file"

[rknn]
omit_reason = "新板骨架：待确认 NPU 核形态并生成 board.json 后改为 core_mask = all/core0"

[gates]
dts = ["gates/dts-gate.sh"]
"""
    return toml, def_frag, uboot_frag


def render_uboot_readme(bid, soc, name):
    sc = SOCS[soc]
    return f"""# uboot/ — {name}（{soc.upper()}）U-Boot 源码配置

本目录不放预构建 U-Boot 二进制。由 `common/build-uboot.sh {bid}` 仓内按统一标准构建：

- 基线：主线 U-Boot `v2026.04`（与飞牛公开件同版本）
- 底层：rkbin DDR TPL + BL31（同 SoC 统一）
- 配置：`{sc['defconfig']}` + 本目录 `defconfig.fragment`
- 设备树：`{sc['uboot_dtb']}`（generic）
- 产物：`u-boot-rockchip.bin`（FIT@0x7f8000；注入镜像 0x8000 后满足 RKNS@0x8000 / FIT@0x800000）

`uboot/SHA256SUMS` 记录本目录源码配置件自校验（`tools/uboot-lint.py --update` 生成）。
"""


def render_docs_readme(bid, name, soc, truth):
    src = f"`{truth}`" if truth else "（尚未归档真值 DTB）"
    return f"""# {name}（{soc.upper()}）板级说明 —— 新板骨架

> 由 `tools/new-board.py` 生成。补完事实表前不要当已完成板使用。

## 板级事实

| 项 | 值 |
|---|---|
| SoC | {soc.upper()} |
| DTB 源 | `dts/{soc}-{bid}.dts`（飞牛内核树 `unifreq/linux-6.18.y` 现编） |
| 原厂真值 | {src} |
| 成熟度 | 新板骨架（待补齐并实机验收） |

## 本板目录

| 位置 | 内容 |
|---|---|
| `dts/{soc}-{bid}.dts` | 板级 DTS 源（标准 B：include 飞牛树基线 + 加速器 dtsi） |
| `refs/` | 原厂真值 DTB 与反编译、SHA256SUMS、来源说明 |
| `gates/dts-gate.sh` | DTB 硬门禁（唯一入口，随事实补齐加条） |
| `uboot/` | 自建 U-Boot 配置与说明 |
| `docs/align-report.md` | 原厂真值 → 板级事实对照表（逐项填） |

## 与标准骨架的差异

无。补齐事实时保持与范式一致：只写板级差异，不把 SoC 通用节点整棵抄进来。
"""


def render_refs_readme(bid, truth_name, truth_meta):
    return f"""# refs/ — {bid} 原厂取证归档

- `{truth_name}`：从原厂固件/原厂系统导出的真值 DTB（仅作对照，不参与装配）
- 模型：{truth_meta.get('model', '?')}
- compatible：{truth_meta.get('compatible', '?')}
- 节点数：{truth_meta.get('nodes', '?')}

用途：对照板级事实（网口/供电/灯/风扇/加速器/串口等）。禁止整棵抄进板级 DTS：
SoC 通用部分必须由飞牛内核树 6.18 现编。
"""


def render_align_report(bid, nodes):
    root = nodes.get("/", {}).get("props", {})
    model = _pstr(root, "model")
    comp = _pstr(root, "compatible").replace("\0", ", ")
    chosen = nodes.get("/chosen", {}).get("props", {}) if "/chosen" in nodes else {}
    stdout = _pstr(chosen, "stdout-path")
    cats = truth_facts(nodes)
    lines = [
        f"# {bid} 原厂真值 → 板级事实对照表",
        "",
        "> 由 `tools/new-board.py` 从真值 DTB 自动提取。左边是真值事实，右边要落到",
        "> `dts/` + `gates/dts-gate.sh` + `board.toml` + `assets/board.json` 里；逐项打勾，",
        "> 缺一项就是板上少一个功能（覆盖门禁会判红）。",
        "",
        "## 身份",
        "",
        f"- model：`{model}`",
        f"- compatible：`{comp}`",
        f"- chosen stdout-path：`{stdout}`（控制台 uart 必须在板级 DTS 里 okay）",
        f"- 节点总数：{len([p for p in nodes if not p.startswith('/__symbols')])}",
        "",
        "## 逐子系统对照",
        "",
    ]
    for title, items in cats.items():
        lines.append(f"### {title}（{len(items)}）")
        lines.append("")
        lines.append("| 节点 | status | compatible / 关键属性 | 已落到板级 DTS |")
        lines.append("|---|---|---|---|")
        for it in items[:80]:
            extra = it.get("compatible", "")
            for k, v in it.items():
                if k in ("path", "status", "compatible"):
                    continue
                if v:
                    extra += f" {k}={v}"
            extra = extra.replace("|", "/")[:100]
            lines.append(f"| `{it['path']}` | {it['status']} | {extra} | [ ] |")
        if len(items) > 80:
            lines.append(f"| … 共 {len(items)} 项，见 refs/ 反编译全文 | | | |")
        lines.append("")
    lines += [
        "## 必做清单（全绿才算骨架完成）",
        "",
        "- [ ] 按上表把板级节点补进板级 DTS（只写差异，SoC 通用部分由内核树给）",
        "- [ ] 加速器（GPU/NPU/VPU 编解码/RGA/MPP/JPEG/crypto）全部启用且绑定正确",
        "- [ ] 电源轨 / LED / 风扇写进 board.toml `[board_json]` 与 assets/board.json",
        "- [ ] `gates/dts-gate.sh` 每条事实至少一条判据，并带 `--selftest` 负例",
        "- [ ] `docs/README.md` 记录硬件事实与实机验证结果",
        "- [ ] 实机验收：dmesg 逐项确认网口 / 存储 / USB / 显示 / 音频 / 加速器",
        "",
    ]
    return "\n".join(lines)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, cwd=ROOT):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def compress_cmd_runner(label):
    def _run():
        rc, out = run(["python3", f"tools/{label}"])
        print(f"[{label}] rc={rc}")
        if out:
            print("\n".join("  " + x for x in out.splitlines()[-8:]))
        return rc
    return _run


def cmd_init(argv):
    import argparse

    ap = argparse.ArgumentParser(prog="new-board.py init")
    ap.add_argument("id")
    ap.add_argument("--soc", required=True, choices=sorted(SOCS))
    ap.add_argument("--name", required=True)
    ap.add_argument("--model-id", default="")
    ap.add_argument("--model-name", default="")
    ap.add_argument("--label", default="")
    ap.add_argument("--image", default="", help="原厂整机固件 img（支持 .gz/.xz）")
    ap.add_argument("--dtb", default="", help="已导出的真值 DTB（原厂系统 /sys/firmware/fdt 等）")
    ap.add_argument("--dts", default="", help="已有板级 DTS 源（不给则生成骨架）")
    ap.add_argument("--kernel-tree", default="", help="飞牛 6.18 内核树目录（可选，给了就现编校验）")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-gates", action="store_true")
    a = ap.parse_args(argv)

    bid = a.id
    if not ID_RE.match(bid):
        print(f"✗ 板 id={bid!r} 不合法（只允许小写字母/数字/连字符）", file=sys.stderr)
        return 2
    bd = os.path.join(ROOT, "boards", bid)
    if os.path.exists(bd) and not a.force:
        print(f"✗ boards/{bid} 已存在（--force 覆盖骨架，不建议）", file=sys.stderr)
        return 2

    # ── 取证 ────────────────────────────────────────────────────────────
    truth_bytes = None
    truth_meta = {}
    if a.image:
        print(f"[取证] 扫描原厂固件 {a.image} ...")
        best = find_truth_dtb(a.image)
        if not best:
            print("✗ 镜像里没找到完整内核 FDT（节点数 >= 50）；确认是整机 img，或改用 --dtb", file=sys.stderr)
            return 1
        truth_bytes = best["bytes"]
        print(f"  ✓ 真值 DTB：{best['nodes']} 节点 / {best['size']}B / model={best['model']!r}")
    elif a.dtb:
        if not os.path.isfile(a.dtb):
            print(f"✗ --dtb 文件不存在：{a.dtb}", file=sys.stderr)
            return 2
        truth_bytes = open(a.dtb, "rb").read()
        nodes_tmp = parse_fdt_bytes(truth_bytes)
        root = nodes_tmp.get("/", {}).get("props", {})
        truth_meta = {
            "nodes": len([p for p in nodes_tmp if not p.startswith("/__symbols")]),
            "model": _pstr(root, "model"),
            "compatible": _pstr(root, "compatible").replace("\0", ", "),
        }
        print(f"  ✓ 真值 DTB：{truth_meta['nodes']} 节点 / model={truth_meta['model']!r}")

    nodes = None
    if truth_bytes is not None:
        nodes = parse_fdt_bytes(truth_bytes)
        root = nodes.get("/", {}).get("props", {})
        model_truth = _pstr(root, "model")
        comp_list = [x for x in _pstr(root, "compatible").split("\0") if x] or \
                    [x.strip() for x in _pstr(root, "compatible").split(", ") if x.strip()]
        if not truth_meta:
            truth_meta = {
                "nodes": len([p for p in nodes if not p.startswith("/__symbols")]),
                "model": model_truth,
                "compatible": ", ".join(comp_list),
            }
        # 默认 model_id 取 compatible 第一串（非 rockchip 通用串）
        auto_id = next((x for x in comp_list if not x.startswith("rockchip,")), "")
    else:
        model_truth, auto_id = "", ""

    model_name = a.model_name or model_truth or a.name
    model_id = a.model_id or auto_id or f"vendor,{bid}"
    if not re.match(r"^[A-Za-z0-9_.-]+,[A-Za-z0-9_.-]+$", model_id):
        print(f"✗ model_id={model_id!r} 需形如 vendor,board", file=sys.stderr)
        return 2
    label = a.label or bid.upper()

    # ── 建目录骨架 ──────────────────────────────────────────────────────
    for d in ("dts", "assets", "refs", "gates", "uboot", "docs"):
        os.makedirs(os.path.join(bd, d), exist_ok=True)

    # 真值归档
    truth_name = f"{a.soc}-{bid}-factory.dtb"
    if truth_bytes is not None:
        tp = os.path.join(bd, "refs", truth_name)
        with open(tp, "wb") as f:
            f.write(truth_bytes)
        rc, _ = run(["dtc", "-I", "dtb", "-O", "dts", "-o",
                     os.path.join(bd, "refs", truth_name.replace(".dtb", ".dts")), tp])
        with open(os.path.join(bd, "refs", "SHA256SUMS"), "w", encoding="utf-8", newline="\n") as f:
            f.write(f"{sha256_file(tp)}  {truth_name}\n")
        with open(os.path.join(bd, "refs", "README.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(render_refs_readme(bid, truth_name, truth_meta))
        with open(os.path.join(bd, "docs", "align-report.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(render_align_report(bid, nodes))

    # DTS 骨架 / 已有源
    dts_name = f"{a.soc}-{bid}"
    dts_dst = os.path.join(bd, "dts", dts_name + ".dts")
    if a.dts:
        shutil.copyfile(a.dts, dts_dst)
    else:
        stdout = SOCS[a.soc]["default_stdout"]
        if nodes and "/chosen" in nodes:
            stdout = _pstr(nodes["/chosen"]["props"], "stdout-path") or stdout
        with open(dts_dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(render_dts(bid, a.soc, model_name, model_id, stdout))

    # gates
    m = re.search(r"serial(\d)", SOCS[a.soc]["default_stdout"])
    uart_n = m.group(1) if m else "2"
    gate = os.path.join(bd, "gates", "dts-gate.sh")
    with open(gate, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_gate(bid, model_name, model_id, uart_n).replace("__SOC__", a.soc))
    os.chmod(gate, 0o755)

    # uboot
    toml_txt, def_frag, ub_frag = render_board_toml(
        bid, a.soc, a.name, model_id, model_name, dts_name, label)
    with open(os.path.join(bd, "board.toml"), "w", encoding="utf-8", newline="\n") as f:
        f.write(toml_txt)
    with open(os.path.join(bd, "uboot", "defconfig.fragment"), "w", encoding="utf-8", newline="\n") as f:
        f.write(def_frag)
    with open(os.path.join(bd, "uboot", "uboot.fragment"), "w", encoding="utf-8", newline="\n") as f:
        f.write(ub_frag)
    with open(os.path.join(bd, "uboot", "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(render_uboot_readme(bid, a.soc, a.name))
    sums = []
    for fn in ("defconfig.fragment", "uboot.fragment"):
        fp = os.path.join(bd, "uboot", fn)
        sums.append(f"{sha256_file(fp)}  {fn}")
    with open(os.path.join(bd, "uboot", "SHA256SUMS"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(sums) + "\n")

    # docs
    with open(os.path.join(bd, "docs", "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(render_docs_readme(bid, a.name, a.soc, truth_name if truth_bytes else ""))

    # assets 占位（frame 只查目录）
    keep = os.path.join(bd, "assets", ".gitkeep")
    if not os.path.exists(keep):
        open(keep, "w").close()

    # firmware-names.tsv 登记
    tsv = os.path.join(ROOT, "tools", "firmware-names.tsv")
    txt = open(tsv, encoding="utf-8").read()
    if not re.search(rf"^{re.escape(bid)}\t", txt, re.M):
        with open(tsv, "a", encoding="utf-8", newline="\n") as f:
            if not txt.endswith("\n"):
                f.write("\n")
            f.write(f"{bid}\tfnos_Mainland-PE_arm_12_{label}\tnew\tnew\n")

    # workflow
    run(["python3", "tools/genboard.py", bid])

    print(f"\n✓ 骨架已生成：boards/{bid}/")
    print(f"  板级 DTS : boards/{bid}/dts/{dts_name}.dts")
    print(f"  契约     : boards/{bid}/board.toml")
    print(f"  对照表   : boards/{bid}/docs/align-report.md")
    if truth_bytes:
        print(f"  真值归档 : boards/{bid}/refs/{truth_name}")

    # 编译校验（给了内核树才做）
    if a.kernel_tree and not a.no_gates:
        kd = os.path.abspath(a.kernel_tree)
        dtsdir = os.path.join(kd, "arch", "arm64", "boot", "dts", "rockchip")
        if not os.path.isdir(dtsdir):
            print(f"  ! 内核树缺 {dtsdir}，跳过编译校验")
        else:
            outd = os.path.join(ROOT, "out", bid)
            os.makedirs(outd, exist_ok=True)
            pp = os.path.join(outd, dts_name + ".pp")
            dtbf = os.path.join(outd, dts_name + ".dtb")
            rc1, o1 = run(["cpp", "-nostdinc", "-D__DTS__", "-I", dtsdir,
                           "-I", os.path.join(bd, "dts"), "-I", os.path.join(kd, "include"),
                           "-undef", "-x", "assembler-with-cpp", dts_dst, "-o", pp])
            rc2 = 1
            if rc1 == 0:
                rc2, o2 = run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", dtbf, pp])
            if rc1 or rc2:
                print("  ✗ DTS 编译失败：")
                print("   ", (o1 if rc1 else o2)[-800:])
            else:
                print(f"  ✓ DTS 编译通过：out/{bid}/{dts_name}.dtb")
                rc3, o3 = run(["python3", "tools/dts-coverage.py", "--board", bid,
                               "--dtb", dtbf, "--kernel-dir", kd, "--check-dtb"])
                print(f"  dts-coverage 动态判据 rc={rc3}")
                if o3:
                    print("\n".join("    " + x for x in o3.splitlines()[-12:]))
                rc4, o4 = run(["bash", gate, dtbf])
                print(f"  板级 dts-gate rc={rc4}")
                if o4:
                    print("\n".join("    " + x for x in o4.splitlines()[-8:]))

    # 静态门禁
    if not a.no_gates:
        print("\n== 静态门禁")
        bad = 0
        checks = [
            ("board.py verify", ["python3", "common/board.py", "verify", bid]),
            ("framework-lint", ["python3", "tools/framework-lint.py"]),
            ("uboot-lint", ["python3", "tools/uboot-lint.py"]),
            ("dts-source-lint", ["python3", "tools/dts-source-lint.py"]),
            ("dts-coverage(静态)", ["python3", "tools/dts-coverage.py"]),
            ("contract-gate", ["python3", "tools/contract-gate.py"]),
            ("genboard --check", ["python3", "tools/genboard.py", "--check"]),
            ("firmware-name-lint", ["python3", "tools/firmware-name-lint.py"]),
        ]
        for lab, cmd in checks:
            rc, out = run(cmd)
            print(f"  {'✓' if rc == 0 else '✗'} {lab}")
            if rc != 0:
                bad += 1
                print("\n".join("      " + x for x in out.splitlines()[-10:]))

    print("\n下一步（按 docs/新板适配清单.md）：")
    print("  1) 对照 boards/%s/docs/align-report.md 补全板级 DTS（只写差异，SoC 通用给内核树）" % bid)
    print("  2) 生成 assets/board.json（LED/风扇/NPU），改 board.toml 的 [board_json]/[rknn]")
    print("  3) 给 gates/dts-gate.sh 加板级判据（每条带 --selftest 负例），跑 check")
    print("  4) 上真实板卡验收：dmesg / 网口 / 存储 / 转码 / NPU / 风扇 / 灯")
    return 0


def cmd_check(argv):
    import argparse

    ap = argparse.ArgumentParser(prog="new-board.py check")
    ap.add_argument("id")
    ap.add_argument("--kernel-tree", default="")
    a = ap.parse_args(argv)
    bid = a.id
    bd = os.path.join(ROOT, "boards", bid)
    if not os.path.isdir(bd):
        print(f"✗ boards/{bid} 不存在", file=sys.stderr)
        return 2
    bad = 0
    checks = [
        ("board.py verify", ["python3", "common/board.py", "verify", bid]),
        ("framework-lint", ["python3", "tools/framework-lint.py"]),
        ("uboot-lint", ["python3", "tools/uboot-lint.py"]),
        ("dts-source-lint", ["python3", "tools/dts-source-lint.py"]),
        ("dts-coverage(静态)", ["python3", "tools/dts-coverage.py"]),
        ("contract-gate", ["python3", "tools/contract-gate.py"]),
        ("genboard --check", ["python3", "tools/genboard.py", "--check"]),
        ("firmware-name-lint", ["python3", "tools/firmware-name-lint.py"]),
    ]
    for lab, cmd in checks:
        rc, out = run(cmd)
        print(f"[{'✓' if rc == 0 else '✗'}] {lab}")
        if rc:
            bad += 1
            print("\n".join("    " + x for x in out.splitlines()[-12:]))
    if a.kernel_tree:
        kd = os.path.abspath(a.kernel_tree)
        dts = B.get("dtb.dts", bid=bid)
        dtsdir = os.path.join(kd, "arch", "arm64", "boot", "dts", "rockchip")
        outd = os.path.join(ROOT, "out", bid)
        os.makedirs(outd, exist_ok=True)
        dtbf = os.path.join(outd, os.path.basename(dts).replace(".dts", ".dtb"))
        pp = dtbf.replace(".dtb", ".pp")
        rc1, o1 = run(["cpp", "-nostdinc", "-D__DTS__", "-I", dtsdir,
                       "-I", os.path.join(bd, "dts"), "-I", os.path.join(kd, "include"),
                       "-undef", "-x", "assembler-with-cpp", os.path.join(bd, dts), "-o", pp])
        rc2 = 1
        if rc1 == 0:
            rc2, o2 = run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", dtbf, pp])
        if rc1 or rc2:
            print("✗ DTS 编译失败"); print((o1 if rc1 else o2)[-800:]); bad += 1
        else:
            print(f"✓ DTS 编译通过：{os.path.relpath(dtbf, ROOT)}")
            rc3, o3 = run(["python3", "tools/dts-coverage.py", "--board", bid,
                           "--dtb", dtbf, "--kernel-dir", kd, "--check-dtb"])
            print(f"[{'✓' if rc3 == 0 else '✗'}] dts-coverage 动态判据")
            if rc3:
                bad += 1
                print("\n".join("    " + x for x in o3.splitlines()[-15:]))
            rc4, o4 = run(["bash", os.path.join(bd, "gates", "dts-gate.sh"), dtbf])
            print(f"[{'✓' if rc4 == 0 else '✗'}] gates/dts-gate.sh")
            if rc4:
                bad += 1
                print("\n".join("    " + x for x in o4.splitlines()[-10:]))
    return 1 if bad else 0


COLLECT_SCRIPT = r"""#!/bin/sh
# 在原厂系统（能 boot 的板子）上以 root 执行：采集硬件事实，把 tar.gz 拷回开发机
# 用法：sh collect-factory.sh [输出路径，默认 /tmp/factory-facts.tar.gz]
set -e
OUT="${1:-/tmp/factory-facts.tar.gz}"
D="$(mktemp -d)"
mkdir -p "$D/sys" "$D/proc" "$D/boot" "$D/dev"

# 1) 运行中设备树（最准的真值 DTB）与整棵 device-tree 属性
[ -e /sys/firmware/fdt ] && cp /sys/firmware/fdt "$D/sys/fdt"
[ -d /proc/device-tree ] && cp -a /proc/device-tree "$D/proc/device-tree"

# 2) 启动参数 / 内核版本 / 分区表 / 块设备
cp /proc/cmdline "$D/proc/cmdline" 2>/dev/null || true
uname -a > "$D/proc/uname.txt" 2>/dev/null || true
[ -e /proc/config.gz ] && cp /proc/config.gz "$D/proc/config.gz"
cat /proc/partitions > "$D/proc/partitions.txt" 2>/dev/null || true
lsblk -o NAME,SIZE,TYPE,FSTYPE,LABEL,PARTLABEL,UUID > "$D/proc/lsblk.txt" 2>/dev/null || true
(cat /proc/device-tree/model; echo) > "$D/proc/model.txt" 2>/dev/null || true

# 3) boot 分区与固件文件（含 u-boot/env/boot.scr/dtb 候选）
for p in /boot /boot/firmware /media/boot; do
    [ -d "$p" ] && cp -a "$p" "$D/boot/$(basename "$p")" 2>/dev/null || true
done
ls -lR /dev/disk/by-partlabel /dev/disk/by-uuid > "$D/dev/by-id.txt" 2>/dev/null || true

# 4) 外设拓扑（板级事实旁证）
{ ls -l /sys/bus/i2c/devices 2>/dev/null; ls -l /sys/class/gpio 2>/dev/null;
  ls -l /sys/class/leds 2>/dev/null; ls -l /sys/class/thermal 2>/dev/null;
  ls -l /sys/class/hwmon 2>/dev/null; } > "$D/proc/sysfs.txt" 2>/dev/null || true

tar -czf "$OUT" -C "$D" .
rm -rf "$D"
echo "采集完成：$OUT（拷回开发机，取其中的 sys/fdt 作为真值 DTB 交给 new-board.py --dtb）"
"""


def cmd_collect(argv):
    import argparse

    ap = argparse.ArgumentParser(prog="new-board.py collect")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(COLLECT_SCRIPT)
        os.chmod(a.out, 0o755)
        print(f"已生成采集脚本：{a.out}")
        print("用法：把脚本拷到原厂系统板子上，root 执行：sh collect-factory.sh /tmp/factory-facts.tar.gz")
    else:
        print(COLLECT_SCRIPT)
    return 0


def selftest():
    fails = []

    def ck(cond, msg):
        if cond:
            print(f"  ✓ {msg}")
        else:
            print(f"  ✗ {msg}")
            fails.append(msg)

    # 1) 非法 id
    import subprocess as sp
    r = sp.run([sys.executable, __file__, "init", "Bad_Id", "--soc", "rk3588", "--name", "x"],
               capture_output=True, text=True)
    ck(r.returncode != 0, "非法 id 被拒")

    # 2) 渲染 DTS 含基线 include 与加速器
    d3568 = render_dts("t1", "rk3568", "M", "v,m", "serial2:1500000n8")
    ck('#include "rk3568.dtsi"' in d3568 and '#include "rk3568-ip.dtsi"' in d3568,
       "RK3568 骨架含 SoC 基线与加速器 include")
    d3588 = render_dts("t2", "rk3588", "M", "v,m", "serial2:1500000n8")
    ck('#include "rk3588.dtsi"' in d3588 and "rk3588-vngpu.dtsi" in d3588,
       "RK3588 骨架含 SoC 基线与加速器 include")

    # 3) GPT 解析 + FDT 扫描（构造最小镜像，dtc 可用时）
    if shutil.which("dtc"):
        t = tempfile.mkdtemp(prefix="nb-selftest-")
        try:
            dts = os.path.join(t, "b.dts")
            dtb = os.path.join(t, "b.dtb")
            with open(dts, "w") as f:
                f.write('/dts-v1/;\n/ { model = "SelfTest"; compatible = "v,t", "rockchip,rk3588"; };\n')
            sp.run(["dtc", "-I", "dts", "-O", "dtb", "-o", dtb, dts], check=True,
                   capture_output=True)
            blob = open(dtb, "rb").read()
            # 制造一份伪 img：GPT 头在 512，boot 分区在 1MiB，FDT 放在 boot 分区内
            img = bytearray(1 << 20)
            img[512:520] = b"EFI PART"
            struct.pack_into("<QII", img, 512 + 72, 2, 4, 128)  # entries LBA 2, 4 条, 128B
            # 第一条分区：boot，起 1024 扇区，止 1024+256-1 扇区
            img[1024:1040] = bytes(range(16))
            struct.pack_into("<QQ", img, 1024 + 32, 1024, 1024 + 256 - 1)
            name = "boot".encode("utf-16le")
            img[1024 + 56:1024 + 56 + len(name)] = name
            boot_off = 1024 * 512
            # 把最小 dtb 重复很多次让节点数不够? parse 只有 1 个节点 <50，单独测扫描 min_nodes=1
            img[boot_off:boot_off + len(blob)] = blob
            p = os.path.join(t, "disk.img")
            open(p, "wb").write(img)
            parts = gpt_partitions(p)
            ck(len(parts) == 1 and parts[0][0] == "boot", "GPT 分区解析正确")
            cands = _scan_fdts(bytes(img), boot_off, boot_off + 256 * 512, min_nodes=1)
            ck(len(cands) == 1 and cands[0]["model"] == "SelfTest", "FDT 扫描能选出真值 DTB")
        finally:
            shutil.rmtree(t, ignore_errors=True)
    else:
        print("  · 无 dtc，跳过镜像自测")

    # 4) gate 渲染含 selftest 与 model
    g = render_gate("t1", "M", "v,m", "2")
    ck("--selftest" in g and 'model = "M"' in g, "板级门禁脚本可渲染且带自测")

    if fails:
        print(f"❌ new-board 自测失败 {len(fails)} 项")
        return 1
    print("✅ new-board 自测通过")
    return 0


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd in ("-h", "--help"):
        print(__doc__)
        return 0
    if cmd == "--selftest":
        return selftest()
    if cmd == "init":
        return cmd_init(argv[2:])
    if cmd == "check":
        return cmd_check(argv[2:])
    if cmd == "collect":
        return cmd_collect(argv[2:])
    print(f"✗ 未知子命令 {cmd}\n{__doc__}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
