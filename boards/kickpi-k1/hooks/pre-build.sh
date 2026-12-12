#!/usr/bin/env bash
# boards/kickpi-k1/hooks/pre-build.sh —— 用基镜像自带内核头文件编本板树外模块
#
# 为什么必须在「装配之前」编：模块 .ko 的 vermagic 绑死镜像内核 release，
# 而 release 只有把基镜像的 /usr/lib/modules/<rel> 挖出来才知道。
# 输出到 $FN_OUT/modules/built，由 hooks/rootfs.sh 注入 rootfs。
set -euo pipefail

FN_BOARD_DIR="${FN_BOARD_DIR:?}"
FN_OUT="${FN_OUT:?}"
BASE="${FN_BASE:-$FN_OUT/.base.img}"
[[ -f "$BASE" ]] || { echo "✗ pre-build: 基镜像还没就位（$BASE）" >&2; exit 1; }
OUTDIR="$FN_OUT/modules/built"
mkdir -p "$OUTDIR"

# 用仓内自带的 SWT6621S 源码包（离线可复现；不要去 clone 上游）
WIFI_SRC=""
if [[ -f "$FN_BOARD_DIR/modules/wifi-src.tar.gz" ]]; then
    WIFI_SRC="$FN_BOARD_DIR/modules/wifi-src.tar.gz"
fi
# 前置件先断言：这类「路径写错」不会在 gate 阶段暴露，要等 CI 真装配才炸
# （run #21：cp: cannot stat .../hooks/modules/src/maxio.c）
for f in "$FN_BOARD_DIR/modules/src/maxio.c" "$FN_BOARD_DIR/modules/wifi-src.tar.gz"; do
    [[ -f "$f" ]] || { echo "✗ 缺板级构建件：$f" >&2; exit 1; }
done
bash "$FN_BOARD_DIR/hooks/build-modules.sh" "$BASE" "$OUTDIR" "$WIFI_SRC"
echo "  ✓ 模块产物: $(ls -1 "$OUTDIR"/*.ko 2>/dev/null | wc -l) 个 .ko → $OUTDIR"
