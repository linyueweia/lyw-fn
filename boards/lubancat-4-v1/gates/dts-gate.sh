#!/usr/bin/env bash
#==========================================================================
# LubanCat-4 V1（RK3588S，官方飞牛内核树）DTB 硬门禁 —— 板级判据逐条断言，红一条即 fail
#
# 判据来源（全部有出处，见 docs/README.md 与 refs/README.md）：
#   · 官方飞牛内核（unifreq 6.18）口径：无 fiq-debugger、无 /memory
#     （u-boot fdt_fixup_memory 注入）、GPU/NPU/媒体走树内 rk3588-vngpu.dtsi
#     全家桶（dc-a588/h88k 同款，飞牛厂商模块 of_match）
#   · gmac1：**沿用飞牛树自带定义**（rgmii-rxid + tx_delay=0x00/rx_delay=0x1b，
#     用户口径"飞牛官方内核树有定义就用树里的"）—— 三条一起钉死，
#     任何一个值漂移（比如某次 rebase 混进野火 vendor 的 tx 0x1b）都会红。
#     四方考证（vendor 0x1b / 主线提交版 0x1b / 主线合入版 rgmii 无 delay /
#     飞牛树 0x00+0x1b）见 docs/README.md。
#   · mini PCIe 通道二选一（pcie2x1l2 与 sata0 共用 combphy0_ps）：
#     本板口径 = msata SSD → sata0 okay + pcie2x1l2 disabled，**成对断言**
#     （只开一个不关另一个 = PHY 模式冲突，两件一起红才放行）
#   · SYS 灯 = GPIO4_B5 低有效 heartbeat（树自带版 label=sys_status_led，
#     与 board.json 的 sysfs 同名同源）
#   · 风扇 = pwm-fan（pwm0），board.json 16C 起转 / 42C 全速
#   · PMIC rk806 + system-power-controller（poweroff 真断电）+ hym8563 RTC
#   · 无 /memory、无 fiq-debugger、/chosen 无 bootargs（挂根事故 never again）
#   · 2026-12-17 TF 实机取证：rk8602@42 fcs selector / i2s5_8ch /
#     sram 去重 + rkvdec sram + rkvenc OPP 表（启动日志报错清零的防回归）
#==========================================================================
if [[ "${1:-}" == "--selftest" ]]; then
    # 判据自测（负例必须红）：空 DTB 缺 model/compatible/节点，必须被本门禁拦下
    if ! command -v dtc >/dev/null 2>&1; then echo "✗ 需要 dtc"; exit 1; fi
    W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
    printf '/dts-v1/;\n/ { };\n' >"$W/empty.dts"
    dtc -I dts -O dtb -o "$W/empty.dtb" "$W/empty.dts" 2>/dev/null
    if bash "$0" "$W/empty.dtb" >/dev/null 2>&1; then
        echo "✗ --selftest 负例（空 DTB）没被判红 —— 判据不干活"; exit 1
    fi
    echo "✓ dts-gate 自测通过（负例：空 DTB 被拒）"
    exit 0
fi

set -euo pipefail

DTB="${1:?用法: dts-gate.sh <dtb 路径>}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

fail() { echo "✗ $*" >&2; FAILS=$((FAILS+1)); }
ok()   { echo "  ✓ $*"; }
FAILS=0

dtc -I dtb -O dts "$DTB" -o "$WORK/board.dts" 2>/dev/null
DTS="$WORK/board.dts"
have() { grep -q "$1" "$DTS"; }
node() { sed -n "/$1 {/,/^\t};/p" "$DTS"; }

echo "==== LubanCat-4 V1 DTB 硬门禁（官方飞牛内核树版）：$DTB ===="

# ---------- ① 身份 ----------
grep -q 'model = "Embedfire LubanCat-4 V1"' "$DTS" && ok "model = Embedfire LubanCat-4 V1" || fail "model 不符"
grep -q 'embedfire,rk3588s-lubancat-4-v1' "$DTS" && ok "compatible = embedfire,rk3588s-lubancat-4-v1" || fail "缺 compatible"

# ---------- ② /chosen：无 bootargs + stdout-path ----------
CH="$(node '^\tchosen')"
if echo "$CH" | grep -q 'bootargs'; then
    fail "/chosen 仍带 bootargs（挂根事故根因，厂商 SDK 硬编码 root=PARTUUID）"
else
    ok "/chosen 无 bootargs（root 交给引导器现场取 UUID）"
fi
echo "$CH" | grep -q 'stdout-path' && ok "stdout-path 在位" || fail "缺 stdout-path"

# ---------- ③ 控制台链：uart2 okay，无 fiq-debugger ----------
if node 'serial@feb50000' | grep -q 'status = "okay"'; then
    ok "uart2@feb50000 okay（串口 console 在位）"
else
    fail "uart2 未 okay（/dev/ttyS2 不出现）"
fi
if grep -q 'fiq-debugger' "$DTS"; then
    fail "出现 fiq-debugger（官方飞牛链路不应有；vendor 遗留）"
else
    ok "无 fiq-debugger（官方飞牛树口径）"
fi

# ---------- ④ gmac1：飞牛树自带定义三条钉死 ----------
GM="$(node 'ethernet@fe1c0000')"
echo "$GM" | grep -q 'rgmii-rxid' && ok "gmac1 rgmii-rxid（飞牛树口径）" || fail "gmac1 非 rgmii-rxid"
echo "$GM" | grep -q 'tx_delay = <0x00>' && ok "gmac1 tx_delay=0x00（飞牛树口径）" || fail "gmac1 tx_delay 漂移（应为 0x00）"
echo "$GM" | grep -q 'rx_delay = <0x1b>' && ok "gmac1 rx_delay=0x1b（飞牛树口径）" || fail "gmac1 rx_delay 漂移（应为 0x1b）"
echo "$GM" | grep -q 'status = "okay"' && ok "gmac1 okay（单千兆 JL2101）" || fail "gmac1 未 okay"

# ---------- ⑤ mini PCIe 通道：msata 决策成对断言 ----------
node 'sata@fe210000' | grep -q 'status = "okay"' \
    && ok "sata0@fe210000 okay（msata SSD 走 SATA 3.0，用户口径）" \
    || fail "sata0 未 okay（mini PCIe 的 msata SSD 不会出现）"
node 'pcie@fe190000' | grep -q 'status = "disabled"' \
    && ok "pcie2x1l2@fe190000 disabled（与 sata0 共用 combphy0_ps，必须二选一）" \
    || fail "pcie2x1l2 被启用（与 sata0 抢 combphy0_ps，PHY 模式冲突）"
node 'phy@fee00000' | grep -q 'status = "okay"' \
    && ok "combphy0_ps okay（mini PCIe 通道的 combo PHY）" \
    || fail "combphy0_ps 未 okay（sata0 的 phy 挂不上）"
# 两块 PCIe 控制器都禁用后，两个 arm,smmu-v3 必须一起 disabled（2026-12-17 实机）。
# 根因：mmu600_pcie(@fc900000) 在 rk3588-base.dtsi 默认启用且无 power-domains/clocks；
# 飞牛 6.18 arm-smmu-v3 绑定它后，PD_PCIE 因无 PCIe 消费者被 genpd 下电 →
# 关机 arm_smmu_device_shutdown() 写掉电寄存器卡死 → reboot 永不出现
# "reboot: Restarting system"（整机表现为关机不启动）。实机禁用后 reboot 26.8s 回来。
node 'pcie@fe180000' | grep -q 'status = "disabled"' \
    && ok "pcie2x1l1@fe180000 disabled（本板未用该控制器）" \
    || fail "pcie2x1l1 被启用（本板 PCIe 控制器必须全 disabled，否则 PD_PCIE 上电且 SMMU 不能关）"
node 'iommu@fc900000' | grep -q 'status = "disabled"' \
    && ok "mmu600_pcie iommu@fc900000 disabled（否则 reboot 变关机：关机写掉电 SMMU 寄存器卡死）" \
    || fail "mmu600_pcie 未 disabled（PCIe 全 disabled → PD_PCIE off → arm_smmu_device_shutdown 挂死，reboot 变关机）"
node 'iommu@fcb00000' | grep -q 'status = "disabled"' \
    && ok "mmu600_php iommu@fcb00000 disabled（无消费者 SMMU 同源风险）" \
    || fail "mmu600_php 未 disabled（无 PCIe/PHY 消费者仍绑 arm-smmu-v3，关机风险同源）"

# ---------- ⑥ GPU / NPU / 媒体：飞牛厂商模块 of_match 口径（vngpu 全家桶） ----------
# 判据一律按【节点块】取，不做全树字符串计数（dc-a588 教训：全局计数会把
# disabled 的节点算进去，误报"已配好"）。
GPU_NODE="$(node 'gpu@fb000000')"
if echo "$GPU_NODE" | grep -q 'status = "okay"'; then
    ok "gpu@fb000000 okay"
else
    fail "gpu@fb000000 未 okay"
fi
if echo "$GPU_NODE" | grep -q 'rockchip,rk3588-mali-csf'; then
    ok "gpu compatible 含 rockchip,rk3588-mali-csf（飞牛 CSF 模块 match 得上）"
else
    fail "gpu compatible 缺 rockchip,rk3588-mali-csf（rkgpu_bifrost_csf.ko 0 绑定，无 /dev/dri）"
fi
if echo "$GPU_NODE" | grep -q 'arm,mali-valhall'; then
    ok "gpu compatible 含 arm,mali-valhall（of_match 第二条，官方 T6 同款）"
else
    fail "gpu compatible 缺 arm,mali-valhall"
fi
for forbid in "arm,mali-bifrost" "arm,mali-valhall-csf" "rockchip,rk3588-mali\""; do
    if echo "$GPU_NODE" | grep -q "$forbid"; then
        fail "gpu compatible 含 \"$forbid\"（会被 panfrost/panthor 抢占）"
    else
        ok "gpu compatible 无 \"$forbid\""
    fi
done

# NPU：三核一体（vngpu 口径），分核节点与独立 bank MMU 必须缺席/disabled
if node 'npu@fdab0000' | grep -q 'status = "okay"'; then
    ok "npu@fdab0000 okay（三核一体，rockchip,rk3588-rknpu）"
else
    fail "npu@fdab0000 未 okay（NPU 整体不工作）"
fi
for a in fdac0000 fdad0000; do
    node "npu@$a" 2>/dev/null | grep -q 'status = "disabled"' \
        && ok "npu@$a disabled（分核节点不得启用）" \
        || { node "npu@$a" >/dev/null 2>&1 && fail "npu@$a 未 disabled" || ok "npu@$a 不存在（vngpu 口径不分核）"; }
done
NPU_MMU="$(node 'iommu@fdab9000')"
MMU_OK=1
for a in fdab9000 fdaba000 fdaca000 fdada000; do
    echo "$NPU_MMU" | grep -q "$a" || MMU_OK=0
done
echo "$NPU_MMU" | grep -q 'status = "okay"' || MMU_OK=0
[[ "$MMU_OK" = 1 ]] && ok "npu iommu@fdab9000 okay + 四 bank（core0/1/2 共用页表）" \
    || fail "npu iommu 非四 bank / 未 okay（core1/2 完成中断不会触发）"

# 电源域↔供电轨绑定（2026-12-17 实机根因）：pd_npu/pd_gpu 必须各带 domain-supply。
# 缺了域上电 val=0 → rknpu pm_runtime -110 → NPU probe 失败；飞牛官方三板都有。
PD_NPU="$(node 'power-domain@8')"
echo "$PD_NPU" | grep -q 'domain-supply' \
    && ok "pd_npu(@8) 带 domain-supply（域上电拿得到 vdd_npu_s0，无 nputop val=0 / -110）" \
    || fail "pd_npu(@8) 缺 domain-supply（rknpu 将 pm_runtime -110 probe 失败）"
PD_GPU="$(node 'power-domain@12')"
echo "$PD_GPU" | grep -q 'domain-supply' \
    && ok "pd_gpu(@12) 带 domain-supply（GPU 上电同源，无 debugfs 重复注册）" \
    || fail "pd_gpu(@12) 缺 domain-supply"

# 媒体簇：mpp-srv 顶层 + 编解码核命名（飞牛 rk_vcodec.ko / rga3.ko of_match）
node 'mpp-srv' | grep -q 'status = "okay"' && ok "mpp-srv okay（/dev/mpp_service）" \
    || fail "mpp-srv 未 okay（rk_vcodec 无顶层服务节点）"
for s in "rockchip,rkv-decoder-v2" "rockchip,rkv-encoder-v2-core" \
         "rockchip,rga3_core0" "rockchip,rga3_core1" "rockchip,rga2_core0"; do
    N=$(grep -c "$s" "$DTS" || true)
    [[ "$N" -ge 1 ]] && ok "$s ×$N" || fail "缺 $s（对应硬件不会起来）"
done

# ---------- ⑥a 2026-12-17 TF 实机取证修复：NPU 供电轨 / 启动报错清零 ----------
# 任意深度节点块提取（反编译 DTS 无注释、按花括号配平）
block() {
    python3 - "$DTS" "$1" <<'PY'
import sys, re
t = open(sys.argv[1], errors="replace").read()
m = re.search(r"^[\t ]*" + sys.argv[2] + r" \{", t, re.M)
if not m:
    sys.exit(0)
i = t.index("{", m.start()); d = 0
for j in range(i, len(t)):
    if t[j] == "{":
        d += 1
    elif t[j] == "}":
        d -= 1
        if d == 0:
            print(t[m.start():j + 1]); break
PY
}

# (1) vdd_npu_s0 的 rk8602@42 selector 属性名：fan53555 只认 fcs,*。
#     写错键 → 使能写到 VSEL1、vdd_npu_s0 实际未上电 → nputop val=0 / RKNPU -110。
RK8602="$(block 'rk8602@42')"
if echo "$RK8602" | grep -q 'regulator-name = "vdd_npu_s0"' \
    && echo "$RK8602" | grep -q 'fcs,suspend-voltage-selector = <0x01>'; then
    ok "rk8602@42(vdd_npu_s0) 用 fcs,suspend-voltage-selector = <1>（fan53555 驱动认键）"
else
    fail "rk8602@42(vdd_npu_s0) 缺 fcs,suspend-voltage-selector（vdd_npu_s0 未使能 → nputop val=0 / RKNPU -110）"
fi
if echo "$RK8602" | grep -q 'rockchip,suspend-voltage-selector'; then
    fail "rk8602@42 残留 rockchip,suspend-voltage-selector（驱动不认，使能写到 VSEL1）"
else
    ok "rk8602@42 无 rockchip,suspend-voltage-selector 错键"
fi

# (2) hdmi0-sound 的 cpu DAI = i2s5_8ch，不一起开会 asoc parse error / defer
node 'i2s@fddf0000' | grep -q 'status = "okay"' \
    && ok "i2s@fddf0000(i2s5_8ch) okay（hdmi0-sound DAI 就位）" \
    || fail "i2s@fddf0000 未 okay（hdmi0-sound parse error / deferred probe pending）"

# (3) mmio-sram 重叠（-22）+ rkvdec sram 指回 base 池 + rkvenc OPP 表（opp/devfreq）
#     用 phandle 相等验证真正指向，不靠节点顺序/字符串。
GATE_OUT="$(python3 - "$DTS" <<'PY'
import sys, re
t = open(sys.argv[1], errors="replace").read()

def blk(pat):
    m = re.search(r"^[\t ]*" + pat + r" \{", t, re.M)
    if not m:
        return ""
    i = t.index("{", m.start()); d = 0
    for j in range(i, len(t)):
        if t[j] == "{":
            d += 1
        elif t[j] == "}":
            d -= 1
            if d == 0:
                return t[m.start():j + 1]
    return ""

def subph(b, name):
    m = re.search(r"^[\t ]*" + name + r" \{.*?phandle = <(0x[0-9a-f]+)>;", b, re.M | re.S)
    return m.group(1) if m else None

def prop(b, key):
    m = re.search(key + r" = <(0x[0-9a-f]+)>;", b)
    return m.group(1) if m else None

out = []
sram = blk("sram@ff001000")
if "rkvdec-sram" in sram:
    out.append("FAIL|system_sram2 仍有 rkvdec-sram 副本（与 base codec-sram 重叠，mmio-sram -22）")
else:
    out.append("OK|system_sram2 无重复 rkvdec-sram（mmio-sram probe 无 -22）")
s0 = subph(sram, "codec-sram@0")
s1 = subph(sram, "codec-sram@78000")
if not (s0 and s1):
    out.append("FAIL|system_sram2 缺 base 两段 codec-sram 池")
else:
    out.append("OK|system_sram2 保留 base codec-sram@0/@78000 两段池")
d0 = prop(blk("rkvdec-core@fdc38000"), r"rockchip,sram")
d1 = prop(blk("rkvdec-core@fdc48000"), r"rockchip,sram")
if d0 and d1 and d0 == s0 and d1 == s1:
    out.append("OK|rkvdec0/1 rockchip,sram 分别指回 codec-sram@0/@78000")
else:
    out.append("FAIL|rkvdec0/1 rockchip,sram 未指回 base 池（d0=%s d1=%s s0=%s s1=%s）" % (d0, d1, s0, s1))
m = re.search(r"phandle = <(0x[0-9a-f]+)>;", blk("venc-opp-table"))
vt = m.group(1) if m else None
v0 = prop(blk("rkvenc-core@fdbd0000"), r"operating-points-v2")
v1 = prop(blk("rkvenc-core@fdbe0000"), r"operating-points-v2")
if vt and v0 == vt and v1 == vt:
    out.append("OK|rkvenc0/1 operating-points-v2 均指回 venc-opp-table")
else:
    out.append("FAIL|rkvenc0/1 缺 operating-points-v2 或未指回 venc-opp-table（v0=%s v1=%s vt=%s）" % (v0, v1, vt))
print("\n".join(out))
PY
)"
while IFS='|' read -r st msg; do
    [[ -z "$msg" ]] && continue
    if [[ "$st" == OK ]]; then ok "$msg"; else fail "$msg"; fi
done <<< "$GATE_OUT"

# ---------- ⑥b 显示链：VOP + IOMMU + HDMI0（飞牛 /dev/dri 硬件加速前提） ----------
# 实机 2026-12-17：base 树 VOP disabled → rockchip-drm "No available vop" →
# 无 /dev/dri → libhwinfo/mediasrv 检测不到 GPU → UI 弹「没有可用的硬件加速设备」。
# 口径同 DC-A588/H88K（fnos-display.dtsi），三处缺一即红。
node 'vop@fdd90000' | grep -q 'status = "okay"' \
    && ok "vop@fdd90000 okay（rockchip-drm 出 /dev/dri/card0 的前提）" \
    || fail "VOP 未 okay（display-subsystem probe 失败，无 /dev/dri，硬件加速检测不到）"
node 'iommu@fdd97e00' | grep -q 'status = "okay"' \
    && ok "VOP IOMMU iommu@fdd97e00 okay" \
    || fail "VOP IOMMU 未 okay（VOP probe 会因缺 iommu 而 defer）"
node 'hdmi@fde80000' | grep -q 'status = "okay"' \
    && ok "HDMI0 hdmi@fde80000 okay" \
    || fail "HDMI0 未 okay（显示链 endpoint 无输出目标）"
have 'hdmi-connector' && ok "hdmi-connector 在位（显示链闭合）" \
    || fail "缺 hdmi-connector"

# ---------- ⑦ 存储 ----------
# dtc 反编译不带 label，节点实名是 mmc@fe2e0000（sdhci）/ mmc@fe2c0000（sdmmc）
node 'mmc@fe2e0000' | grep -q 'mmc-hs400-enhanced-strobe' && ok "eMMC hs400es（factory 真值口径）" \
    || fail "sdhci 缺 hs400es"
node 'mmc@fe2c0000' | grep -q 'status = "okay"' && ok "sdmmc okay（TF 卡）" || fail "sdmmc 未 okay"

# ---------- ⑧ USB：1 OTG（Type-C）+ USB3 Host + USB2 HUB 四路 ----------
node 'usb@fc000000' | grep -q 'dr_mode = "otg"' && ok "USB Type-C 口 fc000000 = otg（官方 factory 同款）" \
    || fail "usb@fc000000 应为 otg（官方 factory 真值）"
node 'usb@fcd00000' | grep -q 'dr_mode = "host"' && ok "USB3.0 Host fcd00000 = host" \
    || fail "usb@fcd00000 应为 host"
for a in fc800000 fc840000; do
    node "usb@$a" | grep -q 'status = "okay"' && ok "USB2 控制器 $a okay（CH334F HUB 四路）" \
        || fail "usb@$a 未 okay（USB2 HUB 少路）"
done

# ---------- ⑨ PMIC / RTC ----------
have 'system-power-controller' && ok "PMIC rk806 system-power-controller（poweroff 真断电）" \
    || fail "缺 system-power-controller"
have 'haoyu,hym8563' && ok "RTC hym8563 在位" || fail "缺 RTC hym8563"

# ---------- ⑩ LED / 风扇 ----------
LED="$(node 'sys-status-led')"
echo "$LED" | grep -qE 'gpios = <0x[0-9a-f]+ 0x0d 0x01' \
    && ok "SYS 灯 = GPIO4_B5 低有效（pin13 flags1；sys_status_led 与 board.json 同名）" \
    || fail "SYS 灯 GPIO/极性不符（应为 GPIO4_B5 active-low）"
echo "$LED" | grep -q 'linux,default-trigger = "heartbeat"' \
    && ok "SYS 灯初始 trigger = heartbeat（飞牛 led-set 首启接管）" \
    || fail "SYS 灯缺 heartbeat 触发器"
node 'pwm-fan' | grep -q 'compatible = "pwm-fan"' && ok "pwm-fan 在位" \
    || fail "缺 pwm-fan（风扇无调速）"
node 'pwm@fd8b0000\|pwm@fd8b0000' >/dev/null 2>&1 || true
node 'fan: pwm-fan' >/dev/null 2>&1 || true
# 反编译后 phandle/参数全是十六进制：50000=0xc350、通道 0=0x00、pwm0 的 phandle 任意
# 2026-12-18 实机：2Pin 风扇 200kHz(0x1388) 时 10% 占空比也像满速，改 20kHz(0xc350)，
# 与 ai-733/dc-a588/h88k 三块验证板一致；禁回 0x1388 防回归。
have 'pwms = <0x[0-9a-f]* 0x00 0xc350 0x00>' && ok "风扇 PWM = pwm0（20kHz，2Pin 风扇通行频率）" \
    || fail "pwm-fan 的 pwms 不是 pwm0/20kHz（期望 0xc350=50000ns）"
if have 'pwms = <0x[0-9a-f]* 0x00 0x1388 0x00>'; then
    fail "pwm-fan 的 pwms 回落成 0x1388=5000ns(200kHz)（2Pin 风扇 10% 也像满速）"
fi

node 'ir-receiver' | grep -q 'compatible = "gpio-ir-receiver"' \
    && ok "红外接收 = gpio-ir-receiver（GPIO0_PC0 原厂 pwm7m0 脚）" \
    || fail "缺 gpio-ir-receiver 红外节点"
node 'ir-receiver' | grep -q 'gpios = ' && ok "红外 GPIO 在位" || fail "红外节点缺 gpios"

# ---------- ⑪ /memory 不得出现 ----------
if grep -q 'device_type = "memory"' "$DTS"; then
    fail "出现 /memory 节点（官方口径由 u-boot fdt_fixup_memory 注入）"
else
    ok "无 /memory 节点（官方口径）"
fi

echo
if [[ "$FAILS" -eq 0 ]]; then
    echo "✓ 全部硬门禁通过"
else
    echo "✗ 失败 $FAILS 条" >&2
    exit 1
fi
