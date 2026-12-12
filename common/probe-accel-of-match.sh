#!/usr/bin/env bash
#==========================================================================
# 从飞牛基镜像里把厂商加速器模块的 of_match 串抓出来 —— DTB 口径的裁判
#
# 为什么要有这一步（2026-11-30 教训）：
#   GPU 该写哪个 compatible，不能靠"某块参考板怎么写"，也不能靠注释传抄；
#   唯一判据是镜像里 rkgpu_bifrost_csf.ko / rknpu.ko / rk_vcodec.ko 的
#   of_match 表。本脚本把它打出来，并断言 DTB 里的 GPU 串至少命中一条，
#   否则镜像里 GPU 驱动会 0 绑定（有 /dev/dri 需求时表现为无硬件加速）。
#
# 用法: probe-accel-of-match.sh <base.img> [dtb]
#   第二个参数可选：给了就额外做 GPU 串交叉断言。
#==========================================================================
set -euo pipefail

ORIG_ARGS=("$@")     # need_root 重启自己时带原始参数（与 assemble.sh 同一约定）
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

IMG="${1:?用法: probe-accel-of-match.sh <base.img> [dtb]}"
DTB="${2:-}"

# 要挂载基镜像读内核模块，只有 root 能做。独立工具 → 自己提权，
# 不指望调用方记得加 sudo。
# shellcheck source=common/lib/need-root.sh
source "$ROOT/common/lib/need-root.sh"
need_root "${ORIG_ARGS[@]}"

WORK="$(mktemp -d)"
LOOP=""
cleanup() {
    set +e
    mountpoint -q "$WORK" && umount "$WORK"
    [[ -n "$LOOP" ]] && losetup -d "$LOOP"
    rmdir "$WORK" 2>/dev/null
}
trap cleanup EXIT

echo "==== 加速器模块 of_match 实证：$IMG ===="
LOOP="$(losetup -fP --show "$IMG")"
# 飞牛 rootfs 是 btrfs（可能带 subvol），先按默认挂，失败再试 subvolid=5
mount -o ro "${LOOP}p2" "$WORK" 2>/dev/null || mount -o ro,subvolid=5 "${LOOP}p2" "$WORK"

MODBASE="$(find "$WORK" -type d -name trim -path '*updates*' | head -1)"
if [[ -z "$MODBASE" ]]; then
    echo "::warning::基镜像里没找到 updates/trim 模块目录，跳过 of_match 取证"
    exit 0
fi
echo "  模块目录: ${MODBASE#$WORK}"

# 全量模块清单（只按文件名，扫一次，后面所有"模块在不在"都用它判）
KO_LIST="$(mktemp)"
find "$WORK" -name '*.ko*' 2>/dev/null | sed 's#.*/##' | sort -u > "$KO_LIST"
# 内置驱动（=y）不在 .ko 清单里，但在 modules.builtin 里登记；两处都查，
# 否则会把"编进内核"误判成"没有驱动"（fnOS 的 thermal/pwm-fan 就是 =y）。
BUILTIN="$(find "$WORK" -name 'modules.builtin' -path '*lib/modules/*' 2>/dev/null | head -1)"
trap 'cleanup; rm -f "$KO_LIST"' EXIT
mod_has() {
    grep -qxE "$1(\\.(xz|gz|zst))?" "$KO_LIST" && return 0
    [[ -n "$BUILTIN" ]] && grep -q "/$1$" "$BUILTIN" && return 0
    return 1
}


# ---------- 顺带清点用户态资源（只报信息，不判红）----------
# DTB 对了也可能"WiFi 开不了 / GPU 无加速"：那属于固件与用户态库缺失，
# 和 DTB 无关。这里把判据一次性打出来，省得刷机后再猜。
echo "  --- 用户态资源清点"
FW="$(find "$WORK" -path '*/firmware/brcm/*' -name 'brcmfmac*pcie*.bin' 2>/dev/null | head -5)"
if [[ -n "$FW" ]]; then
    echo "$FW" | sed "s#$WORK##" | sed 's/^/      FW /'
else
    echo "::warning::rootfs 里没有 brcmfmac*pcie*.bin —— AP6275P 的 wlan0 起不来，与 DTB 无关"
fi
for pat in 'libmali*' 'librknn*' 'librga*' 'librockchip_mpp*'; do
    n="$(find "$WORK" -name "$pat" 2>/dev/null | wc -l | tr -d ' ')"
    echo "      $pat ×$n"
done
# 蓝牙链路前提：hci_bcm 模块 + BCM43752 固件
HCI=0; mod_has hci_bcm.ko && HCI=1
echo "      hci_bcm.ko ×$HCI"
if [[ "$HCI" = 0 ]]; then
    echo "::warning::镜像里没有 hci_bcm.ko —— 蓝牙不可用（内核需 BT_HCIUART_BCM）"
fi
HCD="$(find "$WORK" -path '*/firmware/brcm/*' \( -iname '*4375*' -o -iname 'BCM43752*' \) 2>/dev/null | head -3)"
if [[ -n "$HCD" ]]; then
    echo "$HCD" | sed "s#$WORK##" | sed 's/^/      BT-FW /'
else
    echo "::warning::rootfs 里没有 BCM4375/43752 的 .hcd 固件 —— 蓝牙能上电但加载不了 patchram"
fi

# ---------- 板级驱动可用性（硬门禁）----------
# DTB 里使能了的功能，镜像里必须真有驱动模块，否则就是"开了个没人认领的节点"：
#   tsadc 缺席   → 7 个 thermal zone 全部注册失败，无温度监控/降频/过温断电；
#   pwm_fan 缺席 → 风扇恒不转（NAS 长期高负载有风险）；
#   rtc-pcf8563 缺席 → 无 RTC，且 SDIO pwrseq 的 ext_clock 永远 EPROBE_DEFER，
#                      AP6398S 会因为拿不到 32.768kHz 而起不来。
# 这三条不是"可选优化"，是 DTB 已经承诺的运行时契约，缺了就判红。
echo "  --- 板级驱动可用性"
echo "      模块清单 $(wc -l < "$KO_LIST") 条；modules.builtin=${BUILTIN:+已找到}${BUILTIN:-缺失}"
MISS=0
need_mod() {
    if mod_has "$1"; then
        echo "      ✓ $1 —— $2"
    else
        echo "::error::镜像缺 $1 —— $2 起不来（DTB 已使能该节点）"
        MISS=1
    fi
}
need_mod rockchip_thermal.ko 'tsadc 温度监控 / 降频 / 过温断电'
need_mod pwm-fan.ko 'PWM 风扇调速'
need_mod rtc-pcf8563.ko '板载 RTC + WiFi/BT 的 32.768kHz ext_clock'
[[ "$MISS" = 0 ]] || { echo "::error::板级驱动缺失，DTB 与镜像不自洽"; exit 1; }

FOUND=0
for ko in rkgpu_bifrost_csf.ko rknpu.ko rk_vcodec.ko rga3.ko; do
    f="$(find "$MODBASE" -name "$ko" | head -1)"
    if [[ -z "$f" ]]; then
        echo "  · $ko 不在镜像里"
        continue
    fi
    FOUND=$((FOUND+1))
    echo "  --- $ko"
    # of_match 串都是 compatible 字面量，按常见前缀抓
    strings -a "$f" \
        | grep -aE '^(arm,mali[a-z0-9-]*|rockchip,(rk3588-)?(mali[a-z0-9-]*|rknpu|rkv[a-z0-9-]*|vpu[a-z0-9-]*|rga[0-9_a-z-]*|mpp[a-z0-9-]*|av1[a-z0-9-]*))$' \
        | sort -u | sed 's/^/      /' || echo "      （未匹配到已知前缀，见下方原始串）"
done
[[ "$FOUND" -gt 0 ]] || { echo "::warning::一个加速器模块都没找到，跳过断言"; exit 0; }

# ---------- 交叉断言：DTB 的 GPU compatible 必须命中模块 of_match ----------
if [[ -n "$DTB" && -f "$DTB" ]]; then
    GPU_KO="$(find "$MODBASE" -name 'rkgpu_bifrost_csf.ko' | head -1)"
    if [[ -n "$GPU_KO" ]]; then
        GPU_STR="$(strings -a "$GPU_KO" | grep -aE '^(arm,mali[a-z0-9-]*|rockchip,rk3588-mali[a-z0-9-]*)$' | sort -u)"
        DTB_DTS="$(mktemp)"
        # dtc 把多串 compatible 打印成一行 "a\0b\0c"（字面反斜杠+0），
        # 直接 grep "\"a\"" 会漏。先把 \0 还原成 ", " 再比对。
        dtc -I dtb -O dts "$DTB" 2>/dev/null | sed 's/\\0/", "/g' > "$DTB_DTS"
        hit=0
        while read -r s; do
            [[ -n "$s" ]] || continue
            if grep -q "\"$s\"" "$DTB_DTS"; then
                echo "  ✓ DTB gpu compatible 命中模块 of_match: $s"
                hit=1
            fi
        done <<< "$GPU_STR"
        if [[ "$hit" = 0 ]]; then
            echo "::error::DTB 的 gpu compatible 与 $GPU_KO 的 of_match 没有任何交集 —— GPU 会 0 绑定"
            echo "  模块侧串："; echo "$GPU_STR" | sed 's/^/    /'
            echo "  DTB 侧 gpu 节点："
            sed -n '/gpu@fb000000 {/,/};/p' "$DTB_DTS" | grep -E 'compatible|status' | sed 's/^/    /'
            rm -f "$DTB_DTS"
            exit 1
        fi
        rm -f "$DTB_DTS"
    fi
fi
echo "==== 取证完成 ===="
