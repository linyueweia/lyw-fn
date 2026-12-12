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
#      —— 唯一放行的是**契约声明的仓内载荷**（[payload].file 指的那一份）。
#      这一条 2026-12-12 改过判：原口径是「载荷一律走 [payload].url + sha256 pin，
#      仓里再放一份 = 两份真相」。那条口径成立的前提是「旧板仓长期在」；旧仓要删了，
#      url 就只指向一个即将消失的仓 —— 守住了「仓体不膨胀」，代价是装配必挂。
#      现在真相源收进仓：契约同时给 file 与 url 会被 board.py verify 判红（两个真相源），
#      所以放行声明件不会退回「两份真相」。
#      仓里再放别的大件（整盘 img、别的板的 itb）仍然红。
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
#      bash common/repo-static.sh --selftest  （在假仓上验判据会红；CI 与本地都跑）
#==========================================================================
set -u
# REPO_STATIC_ROOT：只为 --selftest 存在 —— 让判据能在假仓上跑一遍负例。
# 不设就扫真仓，CI 走的就是这条路。
ROOT="${REPO_STATIC_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
EMMC_UUID="614e0000-0000-4b53-8000-1d28000054a9"
FAIL=0
bad() { echo "  ✗ $*"; FAIL=1; }

ONLY=""
[[ "${1:-}" == "--board" ]] && ONLY="${2:-}"

# ── 判据自测：负例必须红、正例必须绿 ──────────────────────────────────────
# 为什么非要有这个：④「放行契约声明件」如果只在真仓上跑过一次绿，
# 就证明不了它没坏 —— 真仓本来就只有声明件，判据写反（比如永远放行）也 ALL PASS。
if [[ "${1:-}" == "--selftest" ]]; then
    SELF="$0"; REALROOT="$ROOT"
    # 临时目录显式落在 /tmp（POSIX 路径）：Windows 上 mktemp 会给 C:\… 形态，
    # 那样的 ROOT 和 find 的输出对不上，${f#$ROOT/…} 切出来是空板名 —— 判据会静默失效。
    T="$(mktemp -d /tmp/rs-selftest.XXXXXX)" || { echo "✗ mktemp 失败"; exit 2; }
    trap 'rm -rf "$T"' EXIT
    mkdir -p "$T/boards/good/uboot" "$T/boards/stray/uboot" "$T/common" "$T/templates"
    cp "$REALROOT/common/board.py" "$T/common/board.py"
    printf '[payload]\nfile = "uboot/p.bin"\n' > "$T/boards/good/board.toml"
    printf '[payload]\nsha256 = "00"\n'        > "$T/boards/stray/board.toml"
    big() { dd if=/dev/zero of="$1" bs=1024 count=2048 status=none; }   # 2MiB，越过 1MiB 线
    big "$T/boards/good/uboot/p.bin"          # 声明件：必须放行
    rmdir "$T/boards/stray/uboot"             # 第 1 个正例里先不放任何 stray 大件

    fails=0
    chk() {  # chk <标签> <期望 rc(0|1)>
        local label="$1" want="$2" rc=0
        REPO_STATIC_ROOT="$T" bash "$SELF" >"$T/.log" 2>&1 || rc=$?
        if [[ "$rc" -ne "$want" ]]; then
            echo "  ✗ $label：期望 rc=$want 实得 $rc"; sed 's/^/    /' "$T/.log" | tail -6; fails=1
        else
            echo "  ✓ $label（rc=$rc）"
        fi
    }
    chk "正例：大件全是契约声明件" 0
    mkdir -p "$T/boards/stray/uboot"; big "$T/boards/stray/uboot/x.bin"
    chk "负例：大件没有任何契约声明" 1
    printf '[payload]\nfile = "uboot/x.bin"\n' > "$T/boards/stray/board.toml"
    chk "正例：另一块板也声明自己的件" 0
    big "$T/boards/good/uboot/extra.bin"      # 声明之外又多放一份 = 两份真相
    chk "负例：声明之外多放大件" 1
    rm -f "$T/boards/good/uboot/extra.bin"
    printf '[payload]\nfile = "uboot/nope.bin"\n' > "$T/boards/stray/board.toml"
    chk "负例：声明件路径与实际大件对不上" 1

    if [[ $fails -eq 0 ]]; then
        echo "✓ repo-static 自测通过（正例 2 / 负例 3）"
        exit 0
    fi
    exit 1
fi

# 会被装配/引导消费的材料（判据脚本本身不在此列）
MAT_DIRS=()
for b in "$ROOT"/boards/*/; do
    [[ -d "$b" ]] || continue
    bid="$(basename "$b")"
    [[ -n "$ONLY" && "$bid" != "$ONLY" ]] && continue
    for d in assets uboot dts patches modules hooks; do
        # ${b%/} 去掉 boards/<id>/ 的尾斜杠 —— 否则路径里出现 boards//<id>，
        # 下面 ④ 切板名时会切出空串（大件放行判据当场失效，还不报错）
        [[ -d "$b/$d" ]] && MAT_DIRS+=("${b%/}/$d")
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

# ── ④ 整链大件残留在仓位（唯一例外 = 契约声明的仓内载荷）─────────────────
HIT4=0
ALLOWED4=0
for f in "${BIG_FILES[@]}"; do
    relb="${f#$ROOT/boards/}"
    relb="${relb#/}"
    bid="${relb%%/*}"
    rel="${relb#*/}"
    want="$(python3 "$ROOT/common/board.py" get "$bid" payload.file 2>/dev/null | tr -d '\r\n')"
    [[ "$want" == "None" ]] && want=""
    if [[ -n "$want" && "$rel" == "$want" ]]; then
        echo "  ✓ ${f#$ROOT/} = $bid 契约声明的仓内载荷（放行：它就是在用的那一份）"
        ALLOWED4=$((ALLOWED4 + 1))
        continue
    fi
    bad "${f#$ROOT/} 是 >1MiB 的整链件（仓内只允许 [payload].file 声明的那一份；其余进仓 = 两份真相）"
    HIT4=1
done
[[ $HIT4 -eq 0 ]] && echo "  ✓ 无多余整链大件（仓内大件只有契约声明的载荷，${ALLOWED4} 份）"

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
