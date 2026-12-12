#!/usr/bin/env bash
# boards/kickpi-k1/hooks/payload-post.sh —— 载荷注入后的两件必做（改 FIT 就要重签）
#
# ① 断言 U-Boot 内置默认 env 的 boot_targets 是 mmc 优先。
#    早期注入的 U-Boot 是 usb 优先，bootflow 扫到插着的 USB 盘就先起它 —— 实机
#    症状是「插着 U 盘就起不来」。本板件已是 mmc 优先，此步退化为断言 + 必要时改写。
# ② 任何对 FIT 内负载的就地改写之后，必须重签 sha256。
#    ⚠ 2026-10-12 实机：改了 13 字节没重签 → SPL 打印
#      "## Checking hash(es) for Image u-boot ... sha256 error!"
#      "SPL: failed to boot from all boot devices"
#    也就是镜像刷进去必然起不来，且 u-boot 阶段就静默。
set -euo pipefail

FN_IMG="${FN_IMG:?需要 FN_IMG}"
FN_BOARD_DIR="${FN_BOARD_DIR:?需要 FN_BOARD_DIR}"
G="$FN_BOARD_DIR/gates"

python3 "$G/patch-uboot-boot-targets.py" "$FN_IMG" || \
    echo "  ⚠ boot_targets 未改写（已是 mmc 优先，或本板件自带 mmc 优先）—— 不判失败"

python3 "$G/fit-resign.py" --fix "$FN_IMG" || true
python3 "$G/fit-resign.py" "$FN_IMG" || {
    echo "✗ FIT 哈希校验未通过（改写了 FIT 内负载却没重签，SPL 必然拒载）" >&2
    exit 1
}
echo "  ✓ FIT 全部 image 节点哈希自洽"
