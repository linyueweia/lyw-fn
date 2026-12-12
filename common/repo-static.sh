#!/usr/bin/env bash
#==========================================================================
# common/repo-static.sh —— 仓内静态材料门禁（所有板共用一份）
#
# 为什么需要它：镜像门禁只扫**镜像**，拦不住「仓库里躺着的危险材料」。
# 而危险材料恰恰是同一类坑的复现源头 —— 有人手一抖把它拷进 p1，就复现了。
#
# 拦五类（每条都有实机/取证背书）：
#   ① 厂商 eMMC 劫持路径（/dev/mmcblk0pN、root=…mmcblk0）
#      —— 2026-10 取证 A3：K1 仓里 extlinux.conf 写着 root=/dev/mmcblk0p2，
#         那是本板 Android 布局的厂商 eMMC 分区，拷进 boot 分区就去挂厂商系统了。
#   ② 厂商 eMMC PARTUUID（614e0000-0000-4b53-8000-1d28000054a9）
#   ③ extlinux 残留（extlinux.conf / extlinux/ 目录）
#      —— 会抢 bootflow：官方引导链是 boot.scr，多一份 extlinux 就是两份真相。
#         镜像内的清理由契约 [assemble].remove_extlinux 负责，仓里不许留。
#   ④ 整链大件残留在仓位（idbloader.img / u-boot.itb / *.bin > 1MiB）
#      —— 载荷一律走 [payload].url + sha256 pin（按 commit 钉死，仓体不膨胀），
#         仓里再放一份 = 两份真相，改一份忘另一份（H88K board.json 内联副本的教训）。
#   ⑤ 固定 /tmp 文件名（/tmp/_xxx）
#      —— 共享 /tmp 上会撞属主 → Permission denied；并发构建互相覆盖。用 mktemp。
#
# 扫描范围（这两点都是被假阳性逼出来的，不是随手划的）：
#   · 只扫**会被装进镜像的材料**：boards/<id>/{assets,uboot,dts,patches,modules,hooks}
#     + templates/。判据脚本（common/*.py / boards/*/gates/）本身就要写这些危险串
#     （它是裁判），扫它等于「把法官抓起来」；common/make-base.sh 属基镜像产线，不在这里。
#   · 大件规则只认整链件扩展名（.bin/.img/.itb），源码包（wifi-src.tar.gz）不算。
# 不扫：docs/（复盘证据必须原样保留）、refs/（厂商真件就是拿来对照的）。
# 用法：bash common/repo-static.sh            （由 tools/verify-all.sh 调用）
#      bash common/repo-static.sh --board k1  （只查一块板，调试用）
#==========================================================================
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EMMC_UUID="614e0000-0000-4b53-8000-1d28000054a9"
FAIL=0
bad() { echo "  ✗ $*"; FAIL=1; }

ONLY=""
[[ "${1:-}" == "--board" ]] && ONLY="${2:-}"

# 会被装配/引导消费的材料（判据脚本本身不在此列）
MAT_DIRS=()
for b in "$ROOT"/boards/*/; do
    [[ -d "$b" ]] || continue
    bid="$(basename "$b")"
    [[ -n "$ONLY" && "$bid" != "$ONLY" ]] && continue
    for d in assets uboot dts patches modules hooks; do
        [[ -d "$b/$d" ]] && MAT_DIRS+=("$b/$d")
    done
done
MAT_DIRS+=("$ROOT/templates")
echo "== 仓内静态材料门禁 =="

TEXT_FILES=()
BIG_FILES=()
for d in "${MAT_DIRS[@]}"; do
    while IFS= read -r f; do
        case "$f" in */docs/*|*/refs/*|*/.git/*) continue ;; esac
        TEXT_FILES+=("$f")
    done < <(find "$d" -type f \( -name '*.conf' -o -name '*.txt' -o -name '*.cfg' \
                 -o -name '*.sh' -o -name '*.py' -o -name '*.yml' -o -name '*.yaml' \
                 -o -name '*.toml' -o -name '*.service' -o -name '*.timer' \
                 -o -name '*.network' \) 2>/dev/null)
    while IFS= read -r f; do
        case "$f" in */docs/*|*/refs/*|*/.git/*) continue ;; esac
        BIG_FILES+=("$f")
    done < <(find "$d" -type f \( -name '*.bin' -o -name '*.img' -o -name '*.itb' \) \
                 -size +1M 2>/dev/null)
done

# ── ①② 厂商 eMMC 劫持路径 / PARTUUID ─────────────────────────────────────
HIT12=0
for f in "${TEXT_FILES[@]}"; do
    # 只判「真正会被消费的引用」：注释里写 /dev/mmcblk0* 作为警示不算
    if awk '/\/dev\/mmcblk0p[0-9]|root=[^ ]*mmcblk0/ && $0 !~ /^[[:space:]]*#/ {found=1} END{exit !found}' "$f"; then
        bad "${f#$ROOT/} 含 /dev/mmcblk0pN（厂商 eMMC 劫持路径）"; HIT12=1
    fi
    if grep -qi "$EMMC_UUID" "$f" 2>/dev/null; then
        bad "${f#$ROOT/} 含厂商 eMMC PARTUUID"; HIT12=1
    fi
done
[[ $HIT12 -eq 0 ]] && echo "  ✓ 无 eMMC 劫持路径 / 厂商 PARTUUID"

# ── ③ extlinux 残留 ───────────────────────────────────────────────────────
HIT3=0
while IFS= read -r f; do
    case "$f" in */docs/*|*/refs/*) continue ;; esac
    bad "${f#$ROOT/} 是 extlinux 残留（会抢 bootflow；镜像内由 [assemble].remove_extlinux 清，仓里不许留）"
    HIT3=1
done < <(find "$ROOT/boards" \( -name 'extlinux.conf' -o -name 'extlinux' \) 2>/dev/null)
[[ $HIT3 -eq 0 ]] && echo "  ✓ 无 extlinux 残留"

# ── ④ 整链大件残留在仓位 ──────────────────────────────────────────────────
HIT4=0
for f in "${BIG_FILES[@]}"; do
    bad "${f#$ROOT/} 是 >1MiB 的整链件（载荷走 [payload].url + sha256 pin，仓里再放一份 = 两份真相）"
    HIT4=1
done
[[ $HIT4 -eq 0 ]] && echo "  ✓ 无整链大件残留在仓位（载荷全部走 URL + sha256 pin）"

# ── ⑤ 固定 /tmp 文件名 ────────────────────────────────────────────────────
HIT5=0
for f in "${TEXT_FILES[@]}"; do
    if awk '/\/tmp\/_[A-Za-z0-9._]+/ && $0 !~ /^[[:space:]]*#/ {found=1} END{exit !found}' "$f"; then
        bad "${f#$ROOT/} 用了固定 /tmp 文件名（改 mktemp）"; HIT5=1
    fi
done
[[ $HIT5 -eq 0 ]] && echo "  ✓ 无固定 /tmp 文件名"

echo "------------------------------------------------"
if [[ $FAIL -eq 0 ]]; then echo "仓内静态材料门禁：ALL PASS"; else echo "仓内静态材料门禁：FAIL"; fi
exit $FAIL
