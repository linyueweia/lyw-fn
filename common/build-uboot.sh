#!/usr/bin/env bash
#==========================================================================
# common/build-uboot.sh —— 仓内自建 U-Boot（标准 A：RK3568 / RK3588 各一套）
#
# 飞牛官方公开的 Rockchip U-Boot（help.fnnas.com 按设备发的 u-boot-rockchip-spi.bin）
# 实测版本串统一为 U-Boot 2026.04-TRIM-…，FIT 内为 U-Boot + TF-A(BL31) + rkbin DDR，
# 配置口令 bootcmd="bootflow scan -lb"。本脚本按同一口径在仓内复现：
#
#   U-Boot v2026.04 主线
#     + 每 SoC 基础 defconfig（generic-rk3568 / generic-rk3588）
#     + 每板 boards/<id>/uboot/defconfig.fragment
#     + rkbin DDR TPL / BL31
#     -> binman 产出 u-boot-rockchip.bin（eMMC 布局，FIT@0x7f8000）
#        + u-boot-rockchip-spi.bin（SPI 变体，FIT@0x60000）
#
# 产物是 Rockchip 标准件：RKNS@0x0 / FIT@0x7f8000，必须落到启动介质 0x8000（LBA64）。
# 装配器（assemble.sh）把它封装进 [17408, window) 窗口时前置 0x3c00 字节，
# 使 RKNS 落镜像 0x8000、FIT 落 0x800000，满足 require_magic 双魔数。
#
# 用法：
#   bash common/build-uboot.sh <board> [--source-dir DIR] [--rkbin-dir DIR]
#                                      [--out DIR] [--jobs N]
# 环境变量：
#   CROSS_COMPILE（默认 aarch64-linux-gnu-）
#   UB_SRC（缓存目录，默认 .uboot-src）  RKBIN_DIR（默认 .rkbin）
#==========================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOARD=""; SRC_DIR=""; RKBIN_DIR=""; OUT_DIR=""; JOBS="$(nproc 2>/dev/null || echo 4)"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --source-dir) SRC_DIR="$2"; shift 2 ;;
        --rkbin-dir) RKBIN_DIR="$2"; shift 2 ;;
        --out) OUT_DIR="$2"; shift 2 ;;
        --jobs) JOBS="$2"; shift 2 ;;
        -*) echo "未知参数 $1" >&2; exit 2 ;;
        *) BOARD="$1"; shift ;;
    esac
done
[[ -n "$BOARD" ]] || { echo "用法: build-uboot.sh <board> [--source-dir DIR] [--rkbin-dir DIR]" >&2; exit 2; }

bget() { python3 "$ROOT/common/board.py" get "$BOARD" "$1"; }
python3 "$ROOT/common/board.py" verify "$BOARD" >/dev/null || { python3 "$ROOT/common/board.py" verify "$BOARD" >&2; exit 1; }

[[ "$(bget payload.build)" == "uboot" ]] || { echo "✗ $BOARD 契约不是 [payload].build=\"uboot\"" >&2; exit 1; }
SOC="$(bget soc)"
UB_SRC_URL="$(bget uboot.source)"; UB_TAG="$(bget uboot.tag)"
RKBIN_URL="$(bget uboot.rkbin)"; RKBIN_REF="$(bget uboot.rkbin_ref)"
DEFCONFIG="$(bget uboot.defconfig)"
FRAG_REL="$(bget uboot.defconfig_fragment)"
DTS_FRAG_REL="$(bget uboot.uboot_fragment)"
DTB_NAME="$(bget uboot.dtb)"
BD="$ROOT/boards/$BOARD"
FRAG="$BD/$FRAG_REL"
DTS_FRAG="$BD/$DTS_FRAG_REL"
CROSS="${CROSS_COMPILE:-aarch64-linux-gnu-}"
OUT_DIR="${OUT_DIR:-$ROOT/build/uboot/$BOARD}"
SRC_DIR="${SRC_DIR:-$ROOT/.uboot-src/u-boot}"
RKBIN_DIR="${RKBIN_DIR:-$ROOT/.rkbin}"

[[ -f "$FRAG" ]] || { echo "✗ 缺板级配置片段: $FRAG" >&2; exit 1; }
[[ -f "$DTS_FRAG" ]] || DTS_FRAG=""

# 工具检查（统一 PATH，确保 make/binman 与这里用的是同一个 python3）
export PATH="/usr/bin:/bin:/usr/local/bin:$PATH"
command -v "${CROSS}gcc" >/dev/null || { echo "✗ 缺交叉编译器 ${CROSS}gcc（apt install gcc-aarch64-linux-gnu）" >&2; exit 1; }
for t in bison flex bc python3 swig; do
    command -v "$t" >/dev/null || { echo "✗ 缺构建依赖: $t（apt install bison flex bc swig）" >&2; exit 1; }
done
# U-Boot binman 打包 FIT（BL31/TEE ELF）硬依赖 pyelftools；缺它会在编译末尾才报
# "Failed to read ELF file: Python: No module named 'elftools'"，这里提前拦住。
python3 -c 'import elftools' >/dev/null 2>&1 \
    || { echo "✗ 缺 python3-pyelftools（apt install python3-pyelftools）；binman 无法解析 BL31 ELF" >&2; exit 1; }

step() { echo; echo "==== $* ===="; }
step "0) 准备源码（$BOARD / $SOC）"
if [[ -z "$SRC_DIR" || ! -f "$SRC_DIR/Makefile" ]]; then
    SRC_DIR="$ROOT/.uboot-src/u-boot"
    if [[ ! -d "$SRC_DIR/.git" ]]; then
        mkdir -p "$(dirname "$SRC_DIR")"
        git clone --depth 1 --branch "$UB_TAG" "$UB_SRC_URL" "$SRC_DIR"
    fi
fi
echo "  U-Boot 源码: $SRC_DIR（目标 tag $UB_TAG）"
if [[ -d "$SRC_DIR/.git" ]]; then
    have="$(git -C "$SRC_DIR" describe --tags --always 2>/dev/null || true)"
    echo "  当前: $have"
fi

if [[ -z "$RKBIN_DIR" || ! -d "$RKBIN_DIR/bin/rk35" ]]; then
    RKBIN_DIR="$ROOT/.rkbin"
    if [[ ! -d "$RKBIN_DIR/bin/rk35" ]]; then
        git clone --depth 1 --branch "$RKBIN_REF" "$RKBIN_URL" "$RKBIN_DIR"
    fi
fi

case "$SOC" in
    rk3568)
        TPL="$RKBIN_DIR/bin/rk35/rk3568_ddr_1560MHz_v1.26.bin"
        BL31="$RKBIN_DIR/bin/rk35/rk3568_bl31_v1.46.elf"
        ;;
    rk3588)
        TPL="$RKBIN_DIR/bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24.bin"
        BL31="$RKBIN_DIR/bin/rk35/rk3588_bl31_v1.56.elf"
        ;;
    *) echo "✗ 不支持的 SoC: $SOC（只做 RK3568 / RK3588 两套标准）" >&2; exit 1 ;;
esac
[[ -f "$TPL" ]]  || { echo "✗ 缺 rkbin DDR TPL: $TPL" >&2; exit 1; }
[[ -f "$BL31" ]] || { echo "✗ 缺 rkbin BL31: $BL31" >&2; exit 1; }
echo "  TPL: $(basename "$TPL")  BL31: $(basename "$BL31")"

OBJ="$OUT_DIR/obj"
rm -rf "$OBJ"; mkdir -p "$OUT_DIR"

step "1) 生成配置（$DEFCONFIG + $FRAG_REL）"
# 可选的板级 U-Boot 设备树片段：默认空（用 generic DTB，与飞牛官方 HinLink HNAS 同法）
BASE_DTS_NAME="$(basename "$DTB_NAME" .dtb)"
BASE_DTS="$SRC_DIR/arch/arm/dts/$BASE_DTS_NAME.dts"
DTS_BACKUP=""
cleanup_dts() { [[ -n "$DTS_BACKUP" && -f "$DTS_BACKUP" ]] && cp -f "$DTS_BACKUP" "$BASE_DTS" 2>/dev/null || true; rm -f "$DTS_BACKUP" 2>/dev/null || true; }
trap cleanup_dts EXIT
if [[ -n "$DTS_FRAG" ]] && grep -qvE '^\s*(#|$)' "$DTS_FRAG"; then
    [[ -f "$BASE_DTS" ]] || { echo "✗ 主线树没有 $DTB_NAME，无法叠加 uboot.fragment" >&2; exit 1; }
    DTS_BACKUP="$OUT_DIR/.base.dts.bak"
    cp -f "$BASE_DTS" "$DTS_BACKUP"
    { echo; echo "/* ---- 板级覆盖：boards/$BOARD/$DTS_FRAG_REL ---- */"; cat "$DTS_FRAG"; } >> "$BASE_DTS"
    echo "  已叠加 U-Boot 板级 DTS 片段"
fi

make -C "$SRC_DIR" O="$OBJ" CROSS_COMPILE="$CROSS" "$DEFCONFIG" >/dev/null
# 把 fragment 合并进 .config（scripts/config 逐键设置），再 olddefconfig 收敛
while IFS= read -r line; do
    line="${line%%#*}"
    line="$(echo "$line" | tr -d ' \t\r')"
    [[ -z "$line" ]] && continue
    case "$line" in
        CONFIG_*=y) "$SRC_DIR/scripts/config" --file "$OBJ/.config" --enable "${line%%=*}" ;;
        CONFIG_*=n) "$SRC_DIR/scripts/config" --file "$OBJ/.config" --disable "${line%%=*}" ;;
        CONFIG_*=*) "$SRC_DIR/scripts/config" --file "$OBJ/.config" --set-val "${line%%=*}" "${line#*=}" ;;
    esac
done < "$FRAG"
make -C "$SRC_DIR" O="$OBJ" CROSS_COMPILE="$CROSS" olddefconfig >/dev/null
grep -q '^CONFIG_BOOTSTD=y' "$OBJ/.config" || { echo "✗ 配置缺 CONFIG_BOOTSTD（飞牛 boot.scr 链需要 bootflow）" >&2; exit 1; }

step "2) 编译（make -j$JOBS）"
make -C "$SRC_DIR" O="$OBJ" CROSS_COMPILE="$CROSS" -j"$JOBS" \
    ROCKCHIP_TPL="$TPL" BL31="$BL31" >"$OUT_DIR/build.log" 2>&1 || {
    echo "✗ 编译失败，末尾日志：" >&2; tail -40 "$OUT_DIR/build.log" >&2; exit 1; }

step "3) 产物与布局自证"
cp -f "$OBJ/u-boot-rockchip.bin" "$OUT_DIR/u-boot-rockchip.bin"
if [[ -f "$OBJ/u-boot-rockchip-spi.bin" ]]; then
    cp -f "$OBJ/u-boot-rockchip-spi.bin" "$OUT_DIR/u-boot-rockchip-spi.bin"
fi
python3 - "$OUT_DIR/u-boot-rockchip.bin" <<'PY'
import sys
p=sys.argv[1]; b=open(p,'rb').read()
assert b[:4]==b'RKNS', f"RKNS 不在 0x0（实际 {b[:4]!r}）"
fit=0x7f8000
assert b[fit:fit+4]==b'\xd0\x0d\xfe\xed', f"FIT 不在 0x7f8000（实际 {b[fit:fit+4].hex()}）"
print(f"  ✓ {p.split('/')[-1]} {len(b)} B：RKNS@0x0 / FIT@0x7f8000")
PY
sha256sum "$OUT_DIR/u-boot-rockchip.bin" | awk '{print $1}' > "$OUT_DIR/payload.sha256"
python3 - "$OUT_DIR/payload.json" "$BOARD" "$SOC" "$UB_TAG" "$DEFCONFIG" "$DTB_NAME" "$OUT_DIR/u-boot-rockchip.bin" <<'PY'
import sys, json, hashlib, os
out,bid,soc,tag,defc,dtb,binp=sys.argv[1:]
h=hashlib.sha256(open(binp,'rb').read()).hexdigest()
json.dump({"board":bid,"soc":soc,"uboot_tag":tag,"defconfig":defc,"dtb":dtb,
           "artifact":os.path.basename(binp),"size":os.path.getsize(binp),"sha256":h},
          open(out,'w'),ensure_ascii=False,indent=2)
print(f"  sha256={h[:16]}… -> {out}")
PY
echo
echo "✅ U-Boot 构建完成：$OUT_DIR/u-boot-rockchip.bin"
