#!/usr/bin/env bash
#==========================================================================
# AI733 飞牛专用 U-Boot 载荷：解压仓库权威件 → 指纹校验 → 身份硬门禁 → 输出切片
#
# 旧实现（已废弃）：拿 uboot/idbloader.img + u-boot.itb 在 16MiB 零缓冲里现场拼。
#   那两件是 ROCK 5 ITX / Armbian 2026.04 件（DDR v1.20-b8ce94f14b），
#   LPDDR4X 训练参数板级专属，用在 AI733 上 SPL 打印前就死 → 上电串口 0 字节。
#
# 新实现：uboot/ai733-fnos-loader.bin.gz 是从实机验证过的 iNextOS 成品镜像
#   整段切下的 [17408, 16MiB) 载荷（DDR v1.18 / SPL 2017.09 V2618），
#   gzip 入库（768931 B），本脚本只负责解压 + 门禁，不再重新拼装二进制。
#   DDR blob 闭源，无法从 U-Boot 源码重编；"飞牛专用化"体现在
#   ① 载荷被锁定为 AI733 实机件并硬门禁 ② build-ai733-fnos.sh 在 fnEnv.txt
#   显式写 soc=rk3588，让飞牛 boot.scr 生成 console=ttyS2,1500000。
#
# 门禁规则单点源：tools/uboot-payload-gate.py（本脚本与 verify-image.sh 共用）
#==========================================================================
set -euo pipefail
OUT="${1:?用法: make-uboot-payload.sh <输出文件>}"
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GZ="${PAYLOAD_GZ:-$SELF_DIR/uboot/ai733-fnos-loader.bin.gz}"
SUMS="$SELF_DIR/uboot/SHA256SUMS"
GATE="$SELF_DIR/tools/uboot-payload-gate.py"

[[ -f "$GZ"   ]] || { echo "✗ 缺权威载荷 $GZ"; exit 1; }
[[ -f "$SUMS" ]] || { echo "✗ 缺 $SUMS"; exit 1; }
[[ -f "$GATE" ]] || { echo "✗ 缺门禁 $GATE"; exit 1; }
for t in gzip sha256sum python3; do command -v "$t" >/dev/null || { echo "✗ 缺工具: $t"; exit 1; }; done

echo "==== 生成 AI733 飞牛专用 U-Boot 载荷 ===="
echo "  gzip 件: $GZ ($(stat -c%s "$GZ") B)"

echo "---- 1) 仓库件指纹校验（防误换/损坏）----"
( cd "$SELF_DIR/uboot" && sha256sum -c SHA256SUMS )

echo "---- 2) 解压为整段 [17408,16MiB) 切片 ----"
mkdir -p "$(dirname "$OUT")"
gzip -dc "$GZ" > "$OUT"
echo "  ✓ 输出 $OUT ($(stat -c%s "$OUT") B)"

echo "---- 3) 身份 + 引导契约硬门禁 ----"
python3 "$GATE" "$OUT"

echo "  ✓ 飞牛专用 U-Boot 载荷就绪"
