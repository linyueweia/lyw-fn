#!/usr/bin/env bash
#==========================================================================
# boards/kickpi-k1/gates/dts-gate.sh —— 本板 DTB 门禁**唯一入口**（标准槽位）
#
# 为什么要有这个壳：框架规定「每块板 DTB 只有 `gates/dts-gate.sh` 一个入口」
# （契约 `[gates].dts` 也只会出现这一个名字）。K1 的实际判据是两组、由
# lyw-kf 时代的两支脚本分别承担：
#   · dts-net.sh   —— 网口（复位单持有 / assigned-clock-parents / PHY 无复位 …）
#   · dts-media.sh —— 媒体簇（GPU/VPU/RGA/NPU 逐节点对标官方 R5S）
# 合并前这两支各自被 CI 直接点名；合仓后如果让契约写两条，就变成
# 「同一件事在不同板上有不同入口约定」—— 新板照抄时会不知道该抄哪个。
# 所以壳固定一份，里面怎么编排是板级自由。
#
# 用法：dts-gate.sh <dtb>     （由 common/build-dtb.sh 传 $OUT/<dtb>）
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

set -uo pipefail
DTB="${1:?用法: dts-gate.sh <dtb>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
[[ -f "$DTB" ]] || { echo "✗ 找不到 DTB: $DTB"; exit 1; }

FAIL=0
for g in dts-net.sh dts-media.sh; do
    echo "── $g ──"
    if bash "$HERE/$g" "$DTB"; then :; else echo "✗ $g 未通过"; FAIL=1; fi
done
exit $FAIL
