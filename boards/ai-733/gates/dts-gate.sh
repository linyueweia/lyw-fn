#!/usr/bin/env bash
#==========================================================================
# AI733(fnOS / 官方飞牛 6.18 内核线) DTB 硬门禁
#
# 判据锚点（2026-12-11 变更）：
#   **实机确认能启动**的第三方 fnOS 固件提取树
#   fnnas_rockchip_ai-733_k6.18.18_2026.09.23.zip → factory/…-hardware-truth.dtb
#   （ai-ii 仓归档）。手写树只做到「能编、门禁绿」，实机起不来 —— 门禁必须
#   锚在「能启动」上，否则判据会把人逼回不可启动的配置。
#
# 判据只绑语义，不绑字面量：
#   · 节点名在 vendor / fnOS 两棵树里不一致的（mcu@40 vs mcu_s105@40、
#     rtc@51 vs pcf8563@51），按「两者之一 + 属性正确」判，不写死路径；
#   · 原厂树有、能启动树删掉的私有节点（wireless-wlan / gpio-innohi /
#     gmac 下的 phy@1）不再要求存在 —— 它们不影响启动，强求反而是倒退；
#   · 真正影响启动的三件事必须钉死：控制台 / 存储供电 / 根分区挂载。
#==========================================================================
set -euo pipefail

# ── 判据自测：每类判据配一个负例，改坏必须判红（负例不响 = 判据没在干活）──
if [[ "${1:-}" == "--selftest" ]]; then
    GOOD="${2:?用法: verify-ai733-dts.sh --selftest <一份能通过门禁的 dtb>}"
    TMPD="$(mktemp -d)"
    trap 'rm -rf "$TMPD"' EXIT
    RC=0; NEGS=0
    SELF_ARGS=()
    case "$(basename "$GOOD")" in *hardware-truth*|*armbian*) SELF_ARGS+=(--truth) ;; esac
    if bash "$0" "$GOOD" "${SELF_ARGS[@]}" >/dev/null 2>&1; then
        echo "  ✅ 正例放行"
    else
        echo "  ❌ 正例被自己的判据拦下"; RC=1
    fi
    # 负例基座：把 pwm-fan 归一成 okay。真值树本身是 disabled，直接拿它做基座，
    # "风扇被关"这条负例就是空转（本来就红，判不出判据有没有干活）。
    BASE="$TMPD/base.dtb"
    cp -f "$GOOD" "$BASE"
    fdtput -t s "$BASE" /pwm-fan status okay >/dev/null 2>&1 || true
    if bash "$0" "$BASE" >/dev/null 2>&1; then
        echo "  ✅ 负例基座（pwm-fan 归一）可放行"
    else
        echo "  ❌ 负例基座不可放行（负例会假绿）"; RC=1
    fi
    neg() {  # neg <标题> <改坏命令...>
        local title="$1"; shift
        NEGS=$((NEGS+1))
        cp -f "$BASE" "$TMPD/case.dtb"
        "$@" >/dev/null 2>&1 || { echo "  ❌ 负例构造失败: $title"; RC=1; return; }
        if bash "$0" "$TMPD/case.dtb" >/dev/null 2>&1; then
            echo "  ❌ 漏放: $title"; RC=1
        else
            echo "  ✅ 判红: $title"
        fi
    }
    neg "TF 供电电压被清零（fixed_uV=0）" \
        fdtput -t x "$TMPD/case.dtb" /vcc-3v3-sd-s0 regulator-min-microvolt 0
    neg "TF 供电使能脚错位（pin18→pin17）" \
        fdtput -t x "$TMPD/case.dtb" /vcc-3v3-sd-s0 gpio 0xc9 0x11 0x0
    neg "风扇节点被关（hwmon 路径不存在，曲线写不进去）" \
        fdtput -t s "$TMPD/case.dtb" /pwm-fan status disabled
    neg "风扇节点带内核温标（与 pwm-fancontrol 抢 pwm1）" \
        fdtput -t x "$TMPD/case.dtb" /pwm-fan rockchip,temp-trips 0x3e80 0 0x55f0 1 0x6d60 2 0x84d0 3 0xa410 4 0xa410 5
    neg "NPU 主节点被关" \
        fdtput -t s "$TMPD/case.dtb" /npu@fdab0000 status disabled
    neg "NPU 分核节点被开（与主节点抢时钟）" \
        fdtput -t s "$TMPD/case.dtb" /npu@fdac0000 status okay
    neg "DTB 自带 /memory（锁死内存容量）" \
        bash -c "fdtput -c '$TMPD/case.dtb' /memory && fdtput -t x '$TMPD/case.dtb' /memory reg 0 0 0 0x80000000"
    neg "GPU 混入 panfrost 串 arm,mali-bifrost" \
        fdtput -t s "$TMPD/case.dtb" /gpu@fb000000 compatible rockchip,rk3588-mali-csf arm,mali-valhall arm,mali-bifrost
    LED_NODE="$(fdtget -p "$BASE" /gpio-leds/led-green >/dev/null 2>&1 && echo /gpio-leds/led-green || true)"
    if [[ -n "$LED_NODE" ]] && [[ "$(fdtget -t s "$BASE" "$LED_NODE" linux,default-trigger 2>/dev/null)" =~ timer|heartbeat ]]; then
        neg "面板绿灯改回常亮（default-on）" \
            fdtput -t s "$TMPD/case.dtb" "$LED_NODE" linux,default-trigger default-on
    else
        echo "  · 跳过「面板绿灯常亮」负例：基座不是本仓产物（trigger 本就不是会闪的）"
    fi
    neg "/chosen 写死 bootargs（盖掉 boot.scr 的 root=）" \
        fdtput -t s "$TMPD/case.dtb" /chosen bootargs root=PARTUUID=614e0000-0000
    echo
    [[ "$RC" -eq 0 ]] && { echo "✓ 判据自测全部通过（正例 1 / 负例 $NEGS）"; exit 0; }
    echo "✗ 判据自测失败"; exit 1
fi

DTB="${1:?用法: verify-ai733-dts.sh <dtb 路径> [--truth]}"
# 口径：board = 本仓产物（pwm-fan 必须 okay）；truth = refs/ 下的原厂/实机提取树
# （原厂 fnOS 把 pwm-fan 关着，本仓刻意启用，见 dts 头注释 ⑥）。同一份判据
# 对两份基准必须都能过，不能因为基准不同就各写一套 —— 所以只切"该不该要求
# 节点使能"这一条，其余判据完全共用。
PROFILE=board
case "${2:-}" in --truth|--profile=truth|--profile\ truth) PROFILE=truth ;; esac
case "$(basename "$DTB")" in *hardware-truth*|*armbian*) PROFILE=truth ;; esac

command -v fdtget >/dev/null || { echo "✗ 缺 fdtget"; exit 1; }
[[ -f "$DTB" ]] || { echo "✗ DTB 不存在: $DTB"; exit 1; }

FAILS=0
fail() { echo "✗ $*" >&2; FAILS=$((FAILS+1)); }
ok()   { echo "  ✓ $*"; }

sget() { fdtget -t s "$DTB" "$@" 2>/dev/null || true; }
xget() { fdtget -t x "$DTB" "$@" 2>/dev/null || true; }
props() { fdtget -p "$DTB" "$1" 2>/dev/null | tr '\n' ' ' || true; }
has_prop() { grep -qw "$2" <<<"$(props "$1")"; }
has_node() { fdtget -p "$DTB" "$1" >/dev/null 2>&1; }
hex2int() { printf '%d' "0x$1" 2>/dev/null || echo 0; }

# 在多个候选路径里取第一个存在的（vendor / fnOS 命名差异）
pick_node() {
    local p
    for p in "$@"; do
        if has_node "$p"; then echo "$p"; return 0; fi
    done
    return 1
}

expect_status() {
    local n="$1" want="$2" got
    got="$(sget "$n" status)"
    [[ "$got" == "$want" ]] && ok "$n status=$want" || fail "$n status=${got:-<无>}，期望 $want"
}

echo "==== AI733 DTB 硬门禁（fnOS / 6.18）：$DTB ===="

# ── ⓪ 面板绿灯必须闪（不是常亮）──────────────────────────────────────
# 原厂 dump 给 led-green 的是 "default-on" → 实机表现为「绿灯亮着但不闪」
# （2026-12-12 用户反馈）。常亮不能反映系统在跑，改成 timer（500ms/500ms）。
# 只对本仓产物要求：refs/ 下的原厂/实机真件保留 default-on 才是它的真实形态。
LEDN="$(pick_node /gpio-leds/led-green /leds/led-green || true)"
if [[ -n "$LEDN" && "$PROFILE" == "board" ]]; then
    TRIG="$(sget "$LEDN" linux,default-trigger)"
    case "$TRIG" in
        timer|heartbeat) ok "面板绿灯 $LEDN trigger=$TRIG（会闪）" ;;
        ""|default-on)   fail "面板绿灯 $LEDN trigger=${TRIG:-<无>}（常亮不闪；期望 timer 或 heartbeat）" ;;
        *)               fail "面板绿灯 $LEDN trigger=$TRIG（不是已知会闪的 trigger）" ;;
    esac
fi

# ── ① 身份与控制台（起不来的第一现场）──────────────────────────────
MODEL="$(sget / model)"
[[ "$MODEL" == "AI733 RK3588 Board" ]] && ok "model=$MODEL" || fail "model=${MODEL:-<无>}（期望 AI733 RK3588 Board）"
COMPAT="$(sget / compatible | tr '\n' ' ')"
[[ "$COMPAT" == *"ai733,rk3588"* ]] && ok "compatible 含 ai733,rk3588" || fail "compatible 缺 ai733,rk3588: $COMPAT"

if has_prop /chosen bootargs; then
    fail "/chosen 带 bootargs（会盖掉 boot.scr 的 root=，进急救 shell）"
else
    ok "/chosen 无 bootargs"
fi
STDOUT="$(sget /chosen stdout-path)"
[[ "$STDOUT" == "serial2:1500000n8" ]] && ok "stdout-path=$STDOUT" || fail "stdout-path=${STDOUT:-<无>}（期望 serial2:1500000n8）"
UART2="$(pick_node /serial@feb50000)" && expect_status "$UART2" okay || fail "缺 uart2(/serial@feb50000)"

# /memory 由 u-boot fixup 注入；若存在则不能是 0 大小
if has_node /memory@0; then
    REG="$(xget /memory@0 reg)"
    SZ="$(awk '{print $2}' <<<"$REG")"
    [[ -n "$SZ" && "$(hex2int "$SZ")" -gt 0 ]] \
        && ok "/memory@0 size>0（u-boot 仍会按实插容量 fixup）" || fail "/memory@0 大小为 0"
fi

# ── ② 存储三条链（TF / eMMC / SDIO）—— 起不来的第二现场 ────────────
expect_status /mmc@fe2c0000 okay || true   # TF
expect_status /mmc@fe2d0000 okay || true   # SDIO(WiFi)
expect_status /mmc@fe2e0000 okay || true   # eMMC

# TF 供电：regulator-fixed 必须 (a) 有电压范围（否则 fixed_uV=0 → mmc_ocr -EINVAL）
#                 (b) 有使能 GPIO（否则卡根本不上电）
SDREG="$(pick_node /vcc-3v3-sd-s0 /vcc-3v3-sd-s0-regulator)" || SDREG=""
if [[ -n "$SDREG" ]]; then
    VMIN="$(xget "$SDREG" regulator-min-microvolt)"
    VMAX="$(xget "$SDREG" regulator-max-microvolt)"
    if [[ -n "$VMIN" && -n "$VMAX" && "$(hex2int "$VMIN")" -eq "$(hex2int "$VMAX")" \
          && "$(hex2int "$VMIN")" -ge 1800000 ]]; then
        ok "$SDREG 电压固定 $(hex2int "$VMIN")uV"
    else
        fail "$SDREG 电压范围缺失/非法（fixed_uV=0 会让 dw_mmc 直接 return，TF 卡不初始化）"
    fi
    GP="$(xget "$SDREG" gpio)"
    read -r -a GA <<<"$GP"
    if [[ ${#GA[@]} -eq 3 && "$(hex2int "${GA[1]}")" -eq 18 && "${GA[2]}" == "0" ]]; then
        ok "$SDREG 使能脚 = GPIO0_PC2（pin18, active-high）"
    else
        fail "$SDREG 缺使能 GPIO / 引脚不对（期望 <gpio0 18 0>，实得: ${GP:-<无>}）—— TF 卡不上电"
    fi
    has_prop "$SDREG" enable-active-high && ok "$SDREG enable-active-high" || fail "$SDREG 缺 enable-active-high"
    PH="$(xget "$SDREG" phandle | awk '{print $1}')"
    VMMC="$(xget /mmc@fe2c0000 vmmc-supply | awk '{print $1}')"
    [[ -n "$PH" && "$PH" == "$VMMC" ]] && ok "sdmmc.vmmc-supply → $SDREG" \
        || fail "sdmmc.vmmc-supply=${VMMC:-<无>} 未指向 $SDREG(phandle=$PH)"
else
    fail "缺 TF 供电节点 /vcc-3v3-sd-s0（sdmmc 无 vmmc，卡不上电）"
fi

# SDIO pwrseq：WL_REG_ON 必须 active-low + 有上电延时
PWR="$(pick_node /sdio-pwrseq)" || PWR=""
if [[ -n "$PWR" ]]; then
    RS="$(xget "$PWR" reset-gpios)"; read -r -a RA <<<"$RS"
    if [[ ${#RA[@]} -eq 3 && "$(hex2int "${RA[1]}")" -eq 18 && "${RA[2]}" == "1" ]]; then
        ok "$PWR reset=$RS（GPIO_PC2, active-low）"
    else
        fail "$PWR reset-gpios=${RS:-<无>}（期望 pin18 + ACTIVE_LOW=1）"
    fi
    [[ -n "$(xget "$PWR" post-power-on-delay-ms)" ]] && ok "$PWR 有 post-power-on-delay-ms" \
        || fail "$PWR 缺 post-power-on-delay-ms"
    has_prop /mmc@fe2d0000 mmc-pwrseq && ok "sdio 绑定 mmc-pwrseq" || fail "sdio 未绑定 mmc-pwrseq"
else
    fail "缺 sdio-pwrseq（AP6398S 无法上电）"
fi

# ── ③ 网口：原厂真值是 disabled，不得编造 PHY 时序 ─────────────────
for n in /ethernet@fe1b0000 /ethernet@fe1c0000; do
    expect_status "$n" disabled || true
    has_prop "$n" phy-mode && fail "$n 出现 phy-mode（原厂没有，属编造）" || ok "$n 无 phy-mode"
    has_prop "$n" tx_delay && fail "$n 出现 tx_delay（A588 真值，不是 AI733）" || ok "$n 无 tx_delay"
    has_prop "$n" phy-handle && fail "$n 出现 phy-handle（原厂 disabled 无运行时配置）" || ok "$n 无 phy-handle"
done

# ── ④ PCIe / SATA（原厂使能组合）──────────────────────────────────
expect_status /pcie@fe170000 okay || true
expect_status /pcie@fe180000 okay || true
expect_status /pcie@fe190000 disabled || true
expect_status /sata@fe210000 okay || true

# ── ⑤ 加速器 of_match（飞牛发行包口径，禁 vendor 串）───────────────
GPU="$(sget /gpu@fb000000 compatible | tr '\n' ' ')"
[[ "$GPU" == *"rockchip,rk3588-mali-csf"* ]] && ok "GPU 含 rockchip,rk3588-mali-csf" || fail "GPU compatible 不符: $GPU"
[[ "$GPU" == *"arm,mali-valhall"* ]] && ok "GPU 含 arm,mali-valhall" || fail "GPU 缺 arm,mali-valhall"
[[ "$GPU" == *"arm,mali-bifrost"* ]] && fail "GPU 出现 arm,mali-bifrost（panfrost 会抢）" || ok "GPU 无 arm,mali-bifrost"
[[ "$GPU" == *"arm,mali-valhall-csf"* ]] && fail "GPU 出现 arm,mali-valhall-csf（panthor 会抢）" || ok "GPU 无 arm,mali-valhall-csf"
NPU="$(sget /npu@fdab0000 compatible | tr '\n' ' ')"
[[ "$NPU" == *"rockchip,rk3588-rknpu"* ]] && ok "NPU = rockchip,rk3588-rknpu" || fail "NPU compatible 不符: $NPU"

# NPU 必须是「单节点三核 + 四 bank IOMMU」：6.18 的 rknpu 驱动按主节点一次
# 注册三核（reg 三段 = 12 个 cell）；分核节点 npu@fdac/fdad 一旦 okay，
# 主节点 probe 时同一路时钟/复位被抢，直接 -EBUSY（能启动树全 disabled）。
NPU_REG="$(xget /npu@fdab0000 reg)"
expect_status /npu@fdab0000 okay
[[ "$(wc -w <<<"$NPU_REG")" -eq 12 ]] && ok "NPU 单节点三核（reg 三段 12 cell）" \
    || fail "NPU reg 段数不对（期望三段：pc/cna/core，实得 $(wc -w <<<"$NPU_REG") cell）"
for n in /npu@fdac0000 /npu@fdad0000; do
    has_node "$n" && expect_status "$n" disabled
done
IOMMU="/iommu@fdab9000"
if has_node "$IOMMU"; then
    expect_status "$IOMMU" okay
    IREG="$(xget "$IOMMU" reg)"
    [[ "$(wc -w <<<"$IREG")" -eq 16 ]] && ok "$IOMMU 四 bank（reg 四段 16 cell）" \
        || fail "$IOMMU reg 段数不对（期望四段，实得 $(wc -w <<<"$IREG") cell）"
    PH="$(xget "$IOMMU" phandle | awk '{print $1}')"
    NI="$(xget /npu@fdab0000 iommus | awk '{print $1}')"
    [[ -n "$PH" && "$PH" == "$NI" ]] && ok "NPU 绑定 $IOMMU" \
        || fail "NPU iommus=${NI:-<无>} 未指向 $IOMMU(phandle=$PH)"
else
    fail "缺 $IOMMU（NPU 无 IOMMU，大块内存申请必失败）"
fi

# 不写 /memory：容量由 u-boot fdt_fixup_memory 注入；写死会把 4G/8G/16G 板
# 全部锁成同一个尺寸（换内存颗粒的板直接只有一半可用）。
if has_node /memory; then
    fail "DTB 自带 /memory 节点（应由 u-boot fixup 注入，写死会锁死内存容量）"
else
    ok "无 /memory 节点（容量由 u-boot 注入）"
fi

# ── ⑥ 散热 / 风扇 / RTC / MCU（存在即校验，不做无意义强求）─────────
expect_status /tsadc@fec00000 okay || true

if has_node /pwm-fan; then
    if [[ "$PROFILE" == truth ]]; then
        echo "  · pwm-fan status=$(sget /pwm-fan status)（真值树口径：原厂未启，本仓刻意启用）"
    else
        expect_status /pwm-fan okay
    fi
    [[ -n "$(xget /pwm-fan pwms)" ]] && ok "pwm-fan 绑定 pwms(PWM1 m1)" || fail "pwm-fan 缺 pwms"
    LV="$(xget /pwm-fan cooling-levels)"
    [[ "$(wc -w <<<"$LV")" -eq 6 ]] && ok "pwm-fan 6 档 cooling-levels" || fail "pwm-fan cooling-levels=$LV（期望 6 档）"
    # 飞牛侧调速权在用户态 pwm-fancontrol；内核再带 temp-trips 就会两边抢 pwm1
    has_prop /pwm-fan rockchip,temp-trips \
        && fail "pwm-fan 带 rockchip,temp-trips（会与 pwm-fancontrol 抢 pwm1）" \
        || ok "pwm-fan 无 temp-trips（调速权在用户态）"
else
    fail "缺 pwm-fan（风扇无人驱动）"
fi

RTC="$(pick_node /i2c@fec80000/pcf8563@51 /i2c@fec80000/rtc@51)" || RTC=""
if [[ -n "$RTC" ]]; then
    [[ "$(sget "$RTC" compatible)" == "nxp,pcf8563" ]] && ok "RTC=$RTC nxp,pcf8563" || fail "RTC compatible 不符"
    F="$(xget "$RTC" clock-frequency)"
    [[ "$(hex2int "$F")" -eq 32768 ]] && ok "RTC clock-frequency=32768" || fail "RTC clock-frequency=${F:-<无>}"
else
    echo "  · 无 pcf8563 RTC 节点（能启动树未启，跳过）"
fi

MCU="$(pick_node /i2c@feac0000/mcu_s105@40 /i2c@feac0000/mcu@40)" || MCU=""
if [[ -n "$MCU" ]]; then
    [[ "$(sget "$MCU" compatible)" == "innohi,mcu_s105" ]] && ok "MCU=$MCU innohi,mcu_s105" || fail "MCU compatible 不符"
    # 飞牛口径：MCU 节点只该有 compatible/reg/status。Debian(厂商) 内核契约
    # （wdt_timeout / wdt_auto / ir_pwr_code* / mcu,system-power-controller）
    # 官方飞牛内核没有 innohi 驱动消费，写进来只会让后人误以为"已配好"。
    # 关机真正靠 rootfs 的 systemd-shutdown hook 发 i2c 帧（见 verify-image.sh）。
    for p in wdt_timeout wdt_auto ir_pwr_code0 ir_pwr_code1 ir_pwr_code2 "mcu,system-power-controller"; do
        if fdtget -t x "$DTB" "$MCU" "$p" >/dev/null 2>&1; then
            fail "MCU 夹带 Debian 专属属性 $p（飞牛官方内核无 innohi 驱动，不生效）"
        fi
    done
    ok "MCU 无 Debian 专属契约属性（飞牛真值口径）"
else
    echo "  · 无 mcu_s105 节点（能启动树未启，跳过）"
fi

# ── ⑦ 反断言：私有显示链路必须保持关闭（开着会 vop bind -19）────────
# 能启动树：hdmi0 disabled、hdmi1 okay（板级只留一路可探测输出）、edp 不存在。
# 只钉 hdmi0 —— 它是原厂私有显示链路的入口，开了就 vop bind 失败。
if has_node /hdmi@fde80000; then
    [[ "$(sget /hdmi@fde80000 status)" == "disabled" ]] \
        && ok "/hdmi@fde80000 保持 disabled（私有显示链路）" \
        || fail "/hdmi@fde80000 status=$(sget /hdmi@fde80000 status)（私有显示链路，必须 disabled）"
fi

# ── ⑧ 板载 ES8388 模拟音频（board profile：真值树漏配，本仓按主线补齐）──
if [[ "$PROFILE" == board ]]; then
    ES8="$(pick_node /i2c@fec90000/es8388@11 /i2c@fec80000/es8388@11 || true)"
    if [[ -n "$ES8" ]]; then
        [[ "$(sget "$ES8" status)" == "okay" ]] && ok "$ES8 status=okay" \
            || fail "$ES8 未启用（ES8388 不上电/不 probe）"
        [[ "$(sget "$ES8" compatible)" == *everest,es8328* ]] \
            && ok "ES8388 compatible 匹配主线 es8328" \
            || fail "ES8388 compatible 未带 everest,es8328（主线驱动不认）"
        [[ -n "$(xget "$ES8" AVDD-supply)" && -n "$(xget "$ES8" PVDD-supply)" ]] \
            && ok "ES8388 四路 supply 在位（es8328 probe 必需）" \
            || fail "ES8388 缺 regulator supply（probe 会 -ENODEV）"
    else
        fail "缺 ES8388 节点"
    fi
    if has_node /analog-sound; then
        [[ "$(sget /analog-sound compatible)" == "simple-audio-card" ]] \
            && ok "analog-sound = simple-audio-card" || fail "analog-sound 不是 simple-audio-card"
        has_node /analog-sound/simple-audio-card,cpu \
            && has_node /analog-sound/simple-audio-card,codec \
            && ok "analog-sound cpu/codec DAI 齐全" || fail "analog-sound 缺 cpu/codec DAI"
    else
        fail "缺 analog-sound 声卡节点（模拟音频无 ALSA card）"
    fi
fi

echo
if [[ "$FAILS" -eq 0 ]]; then
    echo "✓ AI733 DTB 硬门禁全部通过"
    exit 0
fi
echo "✗ AI733 DTB 硬门禁失败 $FAILS 条"
exit 1
