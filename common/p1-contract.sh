#!/usr/bin/env bash
# common/p1-contract.sh —— 反查 boot.scr 的**真契约**，与 [env] 声明双向自证
#
# 为什么必须有它（2026-12-11 实机「根本起不来」的正面回答）：
#   boot.scr 是编译好的 uImage 脚本。它读哪个 env 文件、加载哪个内核名、DTB 走哪条
#   路径，全在脚本文本里；仓库里写没写 fnEnv.txt 不影响它读什么。实测 fnOS 取件读
#   的是 ${prefix}armbianEnv.txt —— 只写 fnEnv.txt 的镜像：我们写的配置一条都不生效，
#   fdtfile 仍是基镜像那个 DTB，Image 加载失败，实机表现「找不到系统分区」/ 黑屏，
#   而构建过程一句错都不报。
#
# image-gate 的 verify-image 判的是「声明 ↔ 镜像」（每份 env 自己是否自洽）；
# 本文件判的是「脚本 ↔ 镜像」这条**另一侧**，两边都绿才算闭环：
#   ① 脚本要读的每份 env 必须在 p1（缺 → 引导必断，红）
#   ② 脚本读的 env 里至少一份是**我们写的**（否则写成死文件，红）
#   ③ 真生效那份 env 的 fdtfile 必须指向本次装的 DTB（指向别的 = 白装，红）
#   ④ 内核：${kernelfile} 式 → 每份生效 env 的 kernelfile 值必须在 p1；
#      字面名（Image/vmlinuz*）→ 该文件必须在 p1，且与契约 env.kernel_name 一致。
#   ⑤ 脚本按 $soc 分支选串口/load_addr → 生效 env 必须真有 soc= 且等于契约 soc。
#      缺 soc 时 bootstrap 会把 console 拼成 "console=,1500000"（串口静默哑掉，
#      实机表现像「根本没起来」），而装配过程不报错。
#
# 用法（装配器调用；也可手动对着已挂载的 p1 跑）：
#   FN_BOOT_MNT=<p1挂载点> FN_ENV_FILES=fnEnv.txt,armbianEnv.txt \
#   FN_FDTFILE=rockchip/rk3588-ai-733.dtb FN_KERNEL_NAME=Image FN_SOC=rk3588 \
#   bash common/p1-contract.sh
#   bash common/p1-contract.sh --selftest      # 判据自身 13 例，无需镜像/无需 root
#
# 退出码：0 = 通过（或不可判定项已计数+写原因）；1 = 有红；2 = 用法错
set -uo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARSER="$SELF_DIR/bootscr-parse.py"

BAD=0
SKIPPED=0
skip() { echo "  ⓘ 跳过：$*"; SKIPPED=$((SKIPPED + 1)); }
bad()  { echo "  ✗ $*" >&2; BAD=$((BAD + 1)); }
ok()   { echo "  ✓ $*"; }

# 真契约解析。失败=不可判定，不许静默滑过（跳过的账要在总结里对得上）
contract() {  # contract <boot.scr> → stdout key=value，rc 非 0 表示解析不了
    python3 "$PARSER" "$1" 2>/dev/null
}

check() {   # check <p1> <声明文件列表(逗号)> <期望 fdtfile> <契约 kernel_name> <契约 soc>
    local P1="$1" FILES="$2" WANT_FDT="$3" WANT_KN="$4" WANT_SOC="${5:-}"
    local SCR="$P1/boot.scr"

    [[ -f "$SCR" ]] || { bad "p1 没有 boot.scr —— 无法反查引导契约（官方引导链是 boot.scr → env）"; return; }
    local CV
    if ! CV="$(contract "$SCR")"; then
        bad "$SCR 解析失败 —— 认不出引导脚本，无法确认它到底读哪个 env（拒绝当作通过）"
        return
    fi
    cvg() { sed -n "s/^$1=//p" <<<"$CV" | head -1; }
    local ENVS KN DTB_EXPR
    ENVS="$(cvg ENVFILE)"; KN="$(cvg KERNEL)"; DTB_EXPR="$(cvg DTB)"
    echo "  · boot.scr 契约: env=${ENVS:-?} 内核=${KN:-?} dtb=${DTB_EXPR:-?}"

    # ① 脚本要读的 env 必须都在 p1
    local -a RD=()
    IFS=',' read -r -a RD <<<"$ENVS"
    if [[ -z "$ENVS" ]]; then
        skip "脚本里没出现 \${prefix}<name>.txt —— 看不出它 import 哪个 env（可能整份写死，需人工读脚本）"
    else
        local f miss=0
        for f in "${RD[@]}"; do
            [[ -n "$f" ]] || continue
            [[ -f "$P1/$f" ]] || { bad "boot.scr 会读 $f，但 p1 里没有（引导必断）"; miss=1; }
        done
        (( miss == 0 )) && ok "脚本要读的 env 全部在位（$ENVS）"
    fi

    # ② 至少要有一份真生效的 env 是我们写的
    #   LIVE = 脚本读 ∩ 我们写（真生效件，要逐项核对）
    #   DEAD = 我们写 − 脚本读（死文件，只提示：本身自洽但影响不到引导）
    local -a OURS=()
    IFS=',' read -r -a OURS <<<"$FILES"
    local -a LIVE=() DEAD=()
    local f o hit
    for f in "${RD[@]}"; do
        [[ -n "$f" ]] || continue
        for o in "${OURS[@]}"; do [[ "$f" == "$o" ]] && { LIVE+=("$f"); break; }; done
    done
    for o in "${OURS[@]}"; do
        [[ -n "$o" ]] || continue
        hit=0
        for f in "${RD[@]}"; do [[ "$f" == "$o" ]] && { hit=1; break; }; done
        (( hit )) || DEAD+=("$o")
    done

    if [[ -n "$ENVS" && ${#LIVE[@]} -eq 0 ]]; then
        bad "boot.scr 只读 [$ENVS]，我们写的 [${FILES}] 一份都不生效 —— 配置全落空（把它加进 [env].files）"
    elif (( ${#LIVE[@]} > 0 )); then
        ok "真生效的 env：${LIVE[*]}"
    fi
    for o in "${DEAD[@]:-}"; do
        [[ -n "$o" ]] || continue
        echo "  ⓘ $o 写了但 boot.scr 不读（换 boot.scr 版本的兜底，非生效件）"
    done

    # ③④ 逐份**生效** env 核对 fdtfile / kernelfile
    local ef K FDT
    for ef in "${LIVE[@]:-}"; do
        [[ -n "$ef" ]] || continue
        FDT="$(sed -n 's/^fdtfile=//p' "$P1/$ef" | head -1)"
        if [[ -n "$WANT_FDT" ]]; then
            if [[ "$FDT" != "$WANT_FDT" ]]; then
                bad "$ef fdtfile=$FDT，但本次装的是 $WANT_FDT —— 引导会加载另一颗 DTB（本次板级改动白做）"
            else
                ok "$ef fdtfile=$WANT_FDT（与本次安装一致）"
            fi
        else
            skip "装配器没给期望 fdtfile，无法核对 $ef 的 DTB 落点"
        fi
        case "$KN" in
            kernelfile)
                K="$(sed -n 's/^kernelfile=//p' "$P1/$ef" | head -1)"
                if [[ -z "$K" ]]; then
                    bad "$ef 缺 kernelfile，而 boot.scr 按 \${kernelfile} 取件 —— 按名找不到内核（黑屏）"
                elif [[ ! -f "$P1/$K" ]]; then
                    bad "$ef kernelfile=$K 在 p1 不存在（换基镜像后必黑屏）"
                else
                    ok "kernelfile=$K 真实存在（$(stat -c%s "$P1/$K") B）"
                    [[ -n "$WANT_KN" && "$K" != "$WANT_KN" ]] \
                        && bad "kernelfile=$K 与契约 env.kernel_name=$WANT_KN 不一致"
                fi
                ;;
            '')
                skip "脚本里认不出内核加载名（既无 \${kernelfile} 也无 \${prefix}Image|vmlinuz）"
                ;;
            *)
                if [[ ! -f "$P1/$KN" ]]; then
                    bad "boot.scr 直接加载 ${KN}，但 p1 没有这个文件（黑屏）"
                else
                    ok "boot.scr 直接加载 $KN，文件在位"
                    [[ -n "$WANT_KN" && "$KN" != "$WANT_KN" ]] \
                        && bad "boot.scr 加载 $KN，契约却声明 env.kernel_name=$WANT_KN —— 我们写的 env 与脚本口径分叉"
                fi
                ;;
        esac
    done

    # ⑤ 脚本按 $soc 分支时，生效 env 必须真的给 soc
    if [[ "$(cvg USES_SOC)" == "1" ]]; then
        local -a SRC=()
        if (( ${#LIVE[@]} > 0 )); then SRC=("${LIVE[@]}"); else SRC=("${RD[@]}"); fi
        local sv found=""
        for ef in "${SRC[@]:-}"; do
            [[ -n "$ef" ]] || continue
            sv="$(sed -n 's/^soc=//p' "$P1/$ef" | head -1)"
            [[ -n "$sv" ]] && { found="$sv"; break; }
        done
        if [[ -z "$found" ]]; then
            bad "boot.scr 按 \$soc 分支选串口/load_addr，但生效 env 里没有 soc= —— console=serial|both 时 consoleargs 会变成 \"console=,1500000\"（串口哑掉，看着像没起来）"
            echo "      修法：board.toml 加 [env.set] soc = \"${WANT_SOC}\"" >&2
        elif [[ -n "$WANT_SOC" && "$found" != "$WANT_SOC" ]]; then
            bad "env 里 soc=$found，契约 soc=$WANT_SOC —— 脚本会按 $found 的口径选串口/load_addr，与本板不符"
        else
            ok "soc=$found（脚本按它选 console/load_addr）"
        fi
    else
        skip "boot.scr 不用 \$soc 分支（不分架构选串口），未核对 soc= 键"
    fi

    if (( ${#RD[@]} == 0 )); then
        skip "脚本没列 env 文件，无法判断哪份生效（fdtfile/kernelfile 三项核对未做）"
    fi
}

# ── 判据自测：13 例（正 2 / 负 9 / 记账 2），纯文本 boot.scr，无需镜像与 root ─────
selftest() {
    local T n=0 f=0
    T="$(mktemp -d)"; trap 'rm -rf "$T" 2>/dev/null || true' RETURN
    BAD=0; SKIPPED=0
    sp() { echo "  ✓ 自测：$*"; n=$((n + 1)); }
    sf() { echo "  ✗ 自测：$*"; f=$((f + 1)); }

    mk() {  # mk <目录名> <boot.scr 正文>
        rm -rf "$T/$1"; mkdir -p "$T/$1"; printf '%s\n' "$2" > "$T/$1/boot.scr"
    }
    # 一份读 fnEnv.txt、按 ${kernelfile} 取件的脚本（fnOS 常见形态）
    S_FN='if test -e ${devtype} ${devnum}:1 ${prefix}fnEnv.txt; then env import -t ${devnum}:1 ${prefix}fnEnv.txt; fi
bootargs=root=${rootdev} rw
load ${devtype} ${devnum}:1 ${kernel_addr_r} ${prefix}${kernelfile}
load ${devtype} ${devnum}:1 ${fdt_addr_r} ${prefix}dtb/${fdtfile}
booti ${kernel_addr_r} - ${fdt_addr_r}'
    # 一份按 $soc 分支选串口、读 fnEnv.txt、按 ${kernelfile} 取件的脚本（官方 boot.cmd 真实形态）
    S_SOC='test $soc = "rk3588" && setenv serial_port "ttyS2"
if test -e ${devtype} ${devnum}:1 ${prefix}fnEnv.txt; then env import -t ${devnum}:1 ${prefix}fnEnv.txt; fi
load ${devtype} ${devnum}:1 ${kernel_addr_r} ${prefix}${kernelfile}
booti ${kernel_addr_r} - ${fdt_addr_r}'
    # 一份读 armbianEnv.txt、直接加载 Image 的脚本（换基镜像版本后的形态）
    S_AB='env import -t ${devnum}:1 ${prefix}armbianEnv.txt
load mmc 1:1 $kernel_addr_r ${prefix}Image
load mmc 1:1 $fdt_addr_r ${prefix}dtb/${fdtfile}
booti $kernel_addr_r - $fdt_addr_r'

    # ① 正例：契约说读 fnEnv.txt，我们就写 fnEnv.txt，fdtfile/kernelfile 都对
    mk p1a "$S_FN"
    printf 'fdtfile=rockchip/rk3588-t.dtb\nkernelfile=Image\n' > "$T/p1a/fnEnv.txt"
    printf 'x' > "$T/p1a/Image"
    check "$T/p1a" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" >/dev/null 2>&1
    (( BAD == 0 )) && sp "契约与声明一致 → 绿" || sf "正例被误判（BAD=$BAD）"

    # ② 负例：脚本读 armbianEnv.txt，我们只写 fnEnv.txt（AI733 那个坑）
    mk p1b "$S_AB"
    printf 'fdtfile=rockchip/other.dtb\n' > "$T/p1b/armbianEnv.txt"
    printf 'fdtfile=rockchip/rk3588-t.dtb\nkernelfile=Image\n' > "$T/p1b/fnEnv.txt"
    printf 'x' > "$T/p1b/Image"
    BAD=0; check "$T/p1b" "fnEnv.txt" "rockchip/rk3588-t.dtb" "Image" >/dev/null 2>&1
    (( BAD > 0 )) && sp "写的 env 一份都不生效 → 红（AI733 坑）" || sf "死文件被当成通过"

    # ③ 负例：脚本要读的文件 p1 里根本没有
    mk p1c "$S_FN"
    printf 'fdtfile=rockchip/rk3588-t.dtb\nkernelfile=Image\n' > "$T/p1c/otherEnv.txt"
    printf 'x' > "$T/p1c/Image"
    BAD=0; check "$T/p1c" "otherEnv.txt" "rockchip/rk3588-t.dtb" "" >/dev/null 2>&1
    (( BAD > 0 )) && sp "脚本读的 env 缺失 → 红" || sf "缺 env 没抓到"

    # ④ 负例：生效 env 的 fdtfile 指向别的 DTB
    mk p1d "$S_FN"
    printf 'fdtfile=rockchip/baseline.dtb\nkernelfile=Image\n' > "$T/p1d/fnEnv.txt"
    printf 'x' > "$T/p1d/Image"
    BAD=0; check "$T/p1d" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" >/dev/null 2>&1
    (( BAD > 0 )) && sp "fdtfile 指向别的 DTB → 红" || sf "DTB 落点错没抓到"

    # ⑤ 负例：kernelfile 值在 p1 不存在
    mk p1e "$S_FN"
    printf 'fdtfile=rockchip/rk3588-t.dtb\nkernelfile=Image\n' > "$T/p1e/fnEnv.txt"
    BAD=0; check "$T/p1e" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" >/dev/null 2>&1
    (( BAD > 0 )) && sp "kernelfile 指向不存在的文件 → 红" || sf "内核缺失没抓到"

    # ⑥ 负例：kernelfile 与契约 kernel_name 分叉
    mk p1f "$S_FN"
    printf 'fdtfile=rockchip/rk3588-t.dtb\nkernelfile=vmlinuz-6.1\n' > "$T/p1f/fnEnv.txt"
    printf 'x' > "$T/p1f/vmlinuz-6.1"
    BAD=0; check "$T/p1f" "fnEnv.txt" "rockchip/rk3588-t.dtb" "Image" >/dev/null 2>&1
    (( BAD > 0 )) && sp "kernelfile 与契约 kernel_name 分叉 → 红" || sf "口径分叉没抓到"

    # ⑦ 负例：boot.scr 不是可识别脚本
    mk p1g 'echo hello'
    BAD=0; check "$T/p1g" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" >/dev/null 2>&1
    (( BAD > 0 )) && sp "boot.scr 解析失败 → 红（不许静默通过）" || sf "解析失败被放过"

    # ⑧ 负例：没有 boot.scr
    rm -rf "$T/p1h"; mkdir -p "$T/p1h"
    BAD=0; check "$T/p1h" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" >/dev/null 2>&1
    (( BAD > 0 )) && sp "缺 boot.scr → 红" || sf "缺 boot.scr 被放过"

    # ⑨ 跳过要计数：脚本认不出内核名时必须记一笔，不能算通过
    mk p1i 'env import -t ${devnum}:1 ${prefix}fnEnv.txt
setenv bootargs root=${rootdev}
bootm ${loadaddr}'
    printf 'fdtfile=rockchip/rk3588-t.dtb\n' > "$T/p1i/fnEnv.txt"
    BAD=0; SKIPPED=0
    check "$T/p1i" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" >/dev/null 2>&1
    (( BAD == 0 && SKIPPED > 0 )) && sp "不可判定项被计数（跳过≠通过）" || sf "跳过没记账（BAD=$BAD SKIP=$SKIPPED）"

    # ⑩ 负例：脚本按 $soc 分支，但 env 没给 soc（console 会拼成 "console=,1500000"）
    mk p1k "$S_SOC"
    printf 'fdtfile=rockchip/rk3588-t.dtb\nkernelfile=Image\n' > "$T/p1k/fnEnv.txt"
    printf 'x' > "$T/p1k/Image"
    BAD=0; check "$T/p1k" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" "rk3588" >/dev/null 2>&1
    (( BAD > 0 )) && sp "脚本按 \$soc 分支但 env 缺 soc → 红（串口哑掉）" || sf "缺 soc 没抓到"

    # ⑪ 正例：env 给了 soc 且与契约一致
    mk p1l "$S_SOC"
    printf 'fdtfile=rockchip/rk3588-t.dtb\nkernelfile=Image\nsoc=rk3588\n' > "$T/p1l/fnEnv.txt"
    printf 'x' > "$T/p1l/Image"
    BAD=0; check "$T/p1l" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" "rk3588" >/dev/null 2>&1
    (( BAD == 0 )) && sp "soc 与契约一致 → 绿" || sf "正例被误判（BAD=$BAD）"

    # ⑫ 负例：env 的 soc 与契约不符（脚本会按错的口径选串口/load_addr）
    mk p1m "$S_SOC"
    printf 'fdtfile=rockchip/rk3588-t.dtb\nkernelfile=Image\nsoc=rk3568\n' > "$T/p1m/fnEnv.txt"
    printf 'x' > "$T/p1m/Image"
    BAD=0; check "$T/p1m" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" "rk3588" >/dev/null 2>&1
    (( BAD > 0 )) && sp "soc 与契约不符 → 红" || sf "soc 错值没抓到"

    # 比较器本身必须会红：把正例打坏后必须红（防止 check 恒为绿）
    mk p1j "$S_FN"
    printf 'fdtfile=rockchip/WRONG.dtb\nkernelfile=Image\n' > "$T/p1j/fnEnv.txt"
    printf 'x' > "$T/p1j/Image"
    BAD=0; check "$T/p1j" "fnEnv.txt" "rockchip/rk3588-t.dtb" "" >/dev/null 2>&1
    (( BAD > 0 )) && sp "比较器本身会红" || sf "比较器恒绿（判据等于没有）"

    echo "  ── 自测：通过 $n 例，失败 $f 例"
    (( f == 0 )) && return 0 || return 1
}

if [[ "${1:-}" == "--selftest" ]]; then
    selftest || exit 1
    exit 0
elif [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    sed -n '2,30p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
fi

P1="${FN_BOOT_MNT:?需要 FN_BOOT_MNT（p1 挂载点）}"
FILES="${FN_ENV_FILES:-fnEnv.txt}"
WANT_FDT="${FN_FDTFILE:-}"
WANT_KN="${FN_KERNEL_NAME:-}"
WANT_SOC="${FN_SOC:-}"

check "$P1" "$FILES" "$WANT_FDT" "$WANT_KN" "$WANT_SOC"

if (( BAD > 0 )); then
    echo "  ✗ p1 引导契约未通过（红 $BAD 项，跳过 $SKIPPED 项）" >&2
    echo "    修法：先看 boot.scr 到底读哪份 env（bash common/bootscr-parse.py <boot.scr>），" >&2
    echo "          把它补进 board.toml 的 [env].files；fdtfile/kernelfile 由装配器写，别手改。" >&2
    exit 1
fi
if (( SKIPPED > 0 )); then
    echo "  ✓ p1 引导契约通过（另有 $SKIPPED 项不可判定，原因见上；跳过不算通过）"
else
    echo "  ✓ p1 引导契约与 boot.scr 双向自证一致"
fi
exit 0
