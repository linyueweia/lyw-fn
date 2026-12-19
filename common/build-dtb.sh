#!/usr/bin/env bash
#==========================================================================
# common/build-dtb.sh —— 在**飞牛官方内核树**里编板级 DTB（唯一实现）
#
# 铁律：DTB 必须与飞牛内核同树编译（unifreq/linux-6.18.y）。
#   厂商镜像里的 DTB 用 6.1 BSP 树编，SoC 级节点写的是 rockchip,iommu-v2 这类
#   厂商命名；飞牛 6.18 的 rk3588-base.dtsi 里是 rockchip,rk3588-iommu。
#   直接拿厂商 DTB 配飞牛内核 → iommu/时钟/电源域绑不上，表现为 GPU/NPU 无加速、
#   转码 timeout、甚至整机挂死 —— 而构建过程一句错都不报。
#
# 用法：
#   bash common/build-dtb.sh <board> [--kernel-dir DIR] [--out DIR] [--skip-gates]
#
# 板级差异只在契约里：[dtb].dts / [dtb].name / [kernel].repo+ref / [gates].dts
#==========================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOARD=""; KDIR=""; OUT=""; GATES=1
while [[ $# -gt 0 ]]; do
    case "$1" in
        --kernel-dir) KDIR="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --skip-gates) GATES=0; shift ;;
        -*) echo "未知参数 $1" >&2; exit 2 ;;
        *) BOARD="$1"; shift ;;
    esac
done
[[ -n "$BOARD" ]] || { echo "用法: build-dtb.sh <board> [--kernel-dir DIR]" >&2; exit 2; }

BD="$ROOT/boards/$BOARD"
[[ -d "$BD" ]] || { echo "✗ 没有这块板: $BD" >&2; exit 2; }
bget() { python3 "$ROOT/common/board.py" get "$BOARD" "$1"; }
fail() { echo "✗ $*" >&2; exit 1; }
ok()   { echo "  ✓ $*"; }

DTS_NAME="$(bget dtb.dts)"; [[ -n "$DTS_NAME" ]] || fail "契约缺 [dtb].dts"
DTB_NAME="$(bget dtb.name)"
KREPO="$(bget kernel.repo)"; KREF="$(bget kernel.ref)"; KDIR_CFG="$(bget kernel.dir)"
KERNEL_DIR="${KDIR:-${KDIR_CFG:-$ROOT/.kernel}}"
OUT="${OUT:-$ROOT/out/$BOARD}"
mkdir -p "$OUT"

echo "==== 1) 飞牛内核树（$KREPO @ $KREF）===="
if [[ ! -d "$KERNEL_DIR/.git" ]]; then
    if [[ "$KREF" =~ ^[0-9a-f]{7,40}$ ]]; then
        git clone --filter=blob:none --no-checkout "$KREPO" "$KERNEL_DIR" >/dev/null 2>&1 \
            || git clone --depth 1 "$KREPO" "$KERNEL_DIR" || fail "克隆 $KREPO 失败"
        git -C "$KERNEL_DIR" checkout -q "$KREF" || fail "checkout $KREF 失败"
    else
        git clone --depth 1 -b "$KREF" "$KREPO" "$KERNEL_DIR" || fail "克隆 $KREPO@$KREF 失败"
    fi
    ok "已克隆到 $KERNEL_DIR"
else
    ok "复用已有树 $KERNEL_DIR（$(git -C "$KERNEL_DIR" rev-parse --short HEAD 2>/dev/null || echo '?')）"
fi

DTS_DIR="$KERNEL_DIR/arch/arm64/boot/dts/rockchip"
[[ -d "$DTS_DIR" ]] || fail "内核树里没有 $DTS_DIR（不是 Rockchip arm64 树？）"

echo
echo "==== 2) 铺板级 DTS/DTSI ===="
cp "$BD/$DTS_NAME" "$DTS_DIR/$(basename "$DTS_NAME")" || fail "复制主 DTS 失败"
ok "主 DTS: $(basename "$DTS_NAME")"
# 板级公共 dtsi（如 h88k 的 rk3588-hlink.dtsi / fnos-accel.dtsi）一并带入：
# 主 DTS 里 #include 的是裸文件名，不放进去就直接编译失败。
shopt -s nullglob
for f in "$BD"/dts/*.dtsi; do
    cp -f "$f" "$DTS_DIR/$(basename "$f")"
    ok "dtsi: $(basename "$f")"
done
shopt -u nullglob

# 文本语法门先跑：dts-lint 是纯文本、约 1 秒，能在 `make dtbs`（几十分钟 + 拉全树）
# 之前拦掉括号/尖括号/属性分号这类纯文本错 —— 2026-10-28 run #62 就是这种错烧了 57 分钟。
python3 "$ROOT/common/dts-lint.py" "$BD/$DTS_NAME" || fail "DTS 文本语法门未通过（改完再编）"

MK="$DTS_DIR/Makefile"
# Makefile 条目必须是 <name>.dtb —— 写成 .dts 会静默不编（H88K 踩过）
if ! grep -q "\b${DTB_NAME}\b" "$MK"; then
    echo "dtb-\$(CONFIG_ARCH_ROCKCHIP) += $DTB_NAME" >> "$MK"
    ok "Makefile 追加 $DTB_NAME"
else
    ok "Makefile 已有 $DTB_NAME"
fi

echo
echo "==== 3) 编译 dtbs（$DTB_NAME）===="
( cd "$KERNEL_DIR" && make ARCH=arm64 defconfig >/dev/null && make ARCH=arm64 dtbs -j"$(nproc)" ) \
    2>&1 | tee "$OUT/build-dtb.log" | grep -E "Error|error:|警告|warning: .*\.dtsi?" | tail -20 || true
[[ -f "$DTS_DIR/$DTB_NAME" ]] || {
    echo "---- 本板 DTS 相关报错 ----" >&2
    grep -nE "Error|error:" "$OUT/build-dtb.log" | head -30 >&2 || true
    fail "没有生成 $DTB_NAME"
}
cp -f "$DTS_DIR/$DTB_NAME" "$OUT/$DTB_NAME"
ok "产物 $OUT/$DTB_NAME（$(stat -c%s "$OUT/$DTB_NAME") B, sha256 $(sha256sum "$OUT/$DTB_NAME" | cut -c1-16)…）"

echo
echo "==== 4) SoC 级口径抽检（同树编译的自证）===="
if command -v dtc >/dev/null; then
    D="$(mktemp)"; trap 'rm -f "$D"' EXIT
    dtc -I dtb -O dts "$OUT/$DTB_NAME" -o "$D" 2>/dev/null || true
    echo "  iommu 节点: $(grep -c 'iommu@' "$D" || true)"
    if grep -q 'rockchip,iommu-v2' "$D"; then
        echo "  ⚠ 出现 rockchip,iommu-v2（BSP 老串）：若本板门禁不允许，编译会红 —— 见各板判据"
    fi
    if grep -q 'rockchip,rk3588-iommu\|rockchip,rk3568-iommu' "$D"; then
        ok "SoC 级 iommu compatible 与飞牛内核同源"
    fi
else
    echo "  · 无 dtc，跳过抽检（CI 会装 device-tree-compiler）"
fi

# 标准 B 全量覆盖判据：基线节点不能丢，GPU/NPU/VPU/RGA/MPP-SRV 与电源/LED/PWM/USB/HDMI/
# 音频/时钟/存储/网络/温控必须在位（且加速器必须 okay）—— 与内核树同树编译后立即校验
echo
echo "==== 4.5) DTS 全量覆盖门禁（标准 B）===="
python3 "$ROOT/tools/dts-coverage.py" --check-dtb --board "$BOARD" \
    --dtb "$OUT/$DTB_NAME" --kernel-dir "$KERNEL_DIR" \
    || fail "DTS 全量覆盖门禁未通过（基线节点/加速器/外设缺失）"

echo
echo "==== 5) 板级 DTS 判据 ===="
if [[ "$GATES" == 1 ]]; then
    while IFS= read -r g; do
        [[ -z "$g" ]] && continue
        echo "  --- $g"
        bash "$BD/$g" "$OUT/$DTB_NAME" || fail "判据 $g 未通过"
    done < <(python3 "$ROOT/common/board.py" list "$BOARD" gates.dts)

    # NPU 钉核：契约声明了 [rknn].core_mask 就核对 DTB 的核形态（钉错 = 静默超时）
    RKM="$(bget rknn.core_mask)"
    if [[ -n "$RKM" ]]; then
        echo "  --- NPU 核形态 vs 契约 core_mask=$RKM"
        python3 "$ROOT/common/rknn-core-gate.py" "$OUT/$DTB_NAME" "$RKM" \
            || fail "NPU 核形态与契约不一致（钉错 core_mask 不会报错，只会 job timeout）"
    fi

    # 媒体簇对标：契约声明了 [gates].parity 就统一在这里跑（不写板级 wrapper）
    PREF="$(bget gates.parity)"
    if [[ -n "$PREF" ]]; then
        echo "  --- 媒体簇对标 $PREF"
        PAL="$(bget gates.parity_allowlist)"
        PARGS=(python3 "$ROOT/common/r5s-media-parity.py" "$OUT/$DTB_NAME" "$BD/$PREF")
        [[ -n "$PAL" ]] && PARGS+=(--allowlist "$BD/$PAL")
        "${PARGS[@]}" || fail "媒体簇与参照件不一致（差异须写进 ${PAL:-例外清单} 并附实机证据）"
    fi
else
    echo "  · 已按 --skip-gates 跳过"
fi

echo
echo "==== DTB 完成: $OUT/$DTB_NAME ===="
