#!/usr/bin/env bash
#==========================================================================
# G68 Plus DTB 硬门禁 —— 板级判据唯一入口（标准槽位）
#
# 判据来源（都有出处，不臆造）：
#   · 源 DTS = 飞牛 6.18 内核树自带的 rk3568-nsy-g68-plus.dts（本仓 dts/ 源）；
#   · 板级事实交叉 = 原厂 SPI 真值 dts（refs/*.factory-spi.dts，734 节点提取件）
#     与 lyw-os G68 已验证判据（同板硬件事实，6.1 线）。
# 只断言"确定的板级事实 + 已知事故防回归"；不照搬别的板口径（如 dc-a588 禁 fiq
# 是那块板的事，G68 官方 6.18 DTS 自带 fiq-debugger，属该树正常形态，不判）。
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
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
[[ -f "$DTB" ]] || { echo "✗ 找不到 DTB: $DTB"; exit 1; }

FAILS=0
fail() { echo "✗ $*" >&2; FAILS=$((FAILS+1)); }
ok()   { echo "  ✓ $*"; }

dtc -I dtb -O dts "$DTB" -o "$WORK/board.dts" 2>/dev/null || { echo "✗ dtc 反编译失败"; exit 1; }
DTS="$WORK/board.dts"
node() { sed -n "/$1 {/,/^\t};/p" "$DTS"; }
have() { grep -q "$1" "$DTS"; }

echo "==== G68 Plus DTB 硬门禁（飞牛 6.18 树口径）：$DTB ===="

# ① 身份：model + compatible（真值 = NSY-G68 AX3000 Router / nsy,g68-plus）
grep -q 'model = "NSY-G68 AX3000 Router"' "$DTS" \
    && ok "model = NSY-G68 AX3000 Router" || fail "model 不符"
grep -q 'nsy,g68-plus' "$DTS" \
    && ok "compatible 含 nsy,g68-plus" || fail "缺 compatible nsy,g68-plus"
grep -q 'rockchip,rk3568' "$DTS" \
    && ok "compatible 含 rockchip,rk3568（非 6.1 BSP 串）" || fail "缺 rockchip,rk3568"

# ② /chosen：无 bootargs（挂根交给引导器）+ stdout-path 在
CH="$(node '^\tchosen')"
echo "$CH" | grep -q 'bootargs' \
    && fail "/chosen 带 bootargs（会盖掉引导器拼的 root=，挂根失败）" \
    || ok "/chosen 无 bootargs"
echo "$CH" | grep -q 'stdout-path' \
    && ok "stdout-path 在位" || fail "缺 stdout-path"

# ③ 控制台链：uart2(fe660000) okay
node 'serial@fe660000' | grep -q 'status = "okay"' \
    && ok "uart2@fe660000 okay（串口 console 在位）" || fail "uart2 未 okay"

# ④ 双网口：gmac0 + gmac1 okay（RTL8367S DSA + 真 PHY，两条都 RGMII）
node 'ethernet@fe2a0000' | grep -q 'status = "okay"' \
    && ok "gmac0@fe2a0000 okay" || fail "gmac0 未 okay（少一个网口）"
node 'ethernet@fe010000' | grep -q 'status = "okay"' \
    && ok "gmac1@fe010000 okay" || fail "gmac1 未 okay（少一个网口）"
have 'realtek,rtl8365mb' \
    && ok "RTL8367S DSA 交换芯片节点在位（realtek,rtl8365mb）" \
    || fail "缺 RTL8367S DSA 节点（五口交换失效）"

# ⑤ PCIe 三控制器：3.0 两组 + 2.1 一组（MT7916 WiFi 走 PCIe）
for a in pcie3x1 pcie3x2 pcie2x1; do
    node "&$a" >/dev/null 2>&1
    grep -q "$a" "$DTS" && ok "$a 在位" || fail "缺 $a"
done
have 'mediatek,mt7916' && ok "MT7916 WiFi 节点在位" \
    || echo "  · DTS 未直接写 mt7916 串（WiFi 卡在 PCIe 上枚举，按真值属正常）"

# ⑥ 面板灯：led-power（gpio0 PC4），board.json 声明同名字段
have 'led-power' && ok "led-power 灯节点在位（board.json sysfs 对齐）" \
    || fail "缺 led-power 灯节点（board.json 声明对不上，飞牛 led-set 静默跳过）"

# ⑦ 存储供电 / 根挂载：无写死 /memory（由 u-boot 注入）
if grep -q 'device_type = "memory"' "$DTS"; then
    echo "  · DTS 含 /memory 节点（本板同 SoC 多板共用，仅提示不判红）"
else
    ok "无 /memory 节点（u-boot 现场注入）"
fi

echo
if [[ "$FAILS" -eq 0 ]]; then
    echo "✓ 全部硬门禁通过"
else
    echo "✗ 失败 $FAILS 条" >&2
    exit 1
fi
