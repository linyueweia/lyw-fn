#!/usr/bin/env bash
#==========================================================================
# K1 板级静态判据（板级特有部分）—— 由 [gates].repo 声明（标准名 gates/static.sh），tools/verify-all.sh 调用
#
# 通用五类（厂商 eMMC 劫持 / PARTUUID / extlinux 残留 / 整链大件 / 固定 /tmp 名）
# 已收进 common/repo-static.sh，所有板共用一份 —— 这里**不再重写**，
# 否则就是合并前的老毛病：同一判据 N 份实现，一定有 N-1 份在漂移。
#
# 本板只剩四件只有 K1 才有的：
#   ① EEE 保持官方默认（2026-10-17 改判：EEE 关闭件让千兆口静默丢包）
#   ② 存量系统在线修复件必须在位、语法正确、且真被装配（查 hooks 的 install 行）
#   ③ 预编 .ko 的 vermagic 必须是官方基镜像口径（写死 c951 会在基镜像升级后误杀）
#   ④ 默认路径必须离线可复现（wifi 源码用仓内 tar；git clone 只能是显式传 URL 的回退）
#   ⑤ 已废弃件不得回归
#   ⑥ 传进 build-modules.sh 的源码包必须真被当成包处理（解包 + 目录断言 + 补丁状态二分）
#==========================================================================
set -u
EMMC_UUID="614e0000-0000-4b53-8000-1d28000054a9"
BD="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$(cd "$BD/../.." && pwd)"
FAIL=0
bad() { echo "  ✗ $*"; FAIL=1; }
good() { echo "  ✓ $*"; }

echo "== K1 板级静态判据（$BD）=="

# ── ② EEE 保持官方默认（开启）：不得出现关闭件 ────────────────────────────
# 2026-10-17 改判：EEE 关闭件曾让千兆口静默丢包。只认「真的在装/在 enable」的写法。
# 只判「真的在装/enable」的行；rootfs.sh 里那段 `for f in …; do rm -f` 是清理 EEE 关件，
# 属于合规动作，一把 grep 全文会把合规判成违规（第一版就误伤过）。
if [[ -f "$BD/assets/kickpi-k1-eee-off.sh" || -f "$BD/assets/kickpi-k1-eee-dispatcher" ]] \
   || awk '/install[^\n]*kickpi-k1-eee-off|ln -s[^\n]*kickpi-k1-eee-off\.service/ && $0 !~ /^[[:space:]]*#/ {found=1} END{exit !found}' \
          "$BD"/hooks/*.sh 2>/dev/null; then
    bad "仍存在 EEE 关闭件（kickpi-k1-eee-off / dispatcher）—— 与官方默认不一致"
else
    good "无 EEE 关闭件（按官方默认保持开启）"
fi

# ── ③ 存量系统在线修复件必须在位、语法正确、且**真被注入**（查契约）──────
FIX="assets/fnos-fix-log-errors.sh"
# K1 的板级件不走 [[inject]]（它要按 rootfs 里的路径/权限就位），由 hooks/rootfs.sh
# 的 install -Dm755 装配 ⇒ 判据要同时认「契约注入」和「钩子里 install」两条路。
if [[ -f "$BD/$FIX" ]] && bash -n "$BD/$FIX" 2>/dev/null \
   && { python3 "$ROOT/common/board.py" get kickpi-k1 inject 2>/dev/null | grep -q 'fnos-fix-log-errors' \
        || grep -q 'install -Dm755 .*fnos-fix-log-errors.sh' "$BD/hooks/rootfs.sh"; }; then
    good "存量系统修复件在位且已由契约注入（$FIX）"
else
    bad "存量系统修复件缺失 / 语法错误 / 契约里没注入（$FIX）"
fi

# ── ④ 预编 .ko 的 vermagic 必须是官方基镜像内核口径 ──────────────────────
# 旧写法写死 c951-trim —— 基镜像升到 v1.1.0（c1145-trim）后那种断言会误杀。
if [[ -f "$BD/modules/maxio.ko" ]]; then
    vm="$(strings "$BD/modules/maxio.ko" | grep -oE 'vermagic=[^"]*' | head -1)"
    if [[ "$vm" =~ 6\.18\.[0-9]+\.c[0-9]+-trim ]]; then
        good "modules/maxio.ko vermagic 是官方基镜像口径（$vm）"
    else
        bad "modules/maxio.ko vermagic 不是官方基镜像口径：$vm（.ko 一律按基镜像 header 现编）"
    fi
fi

# ── ⑤ 已废弃件不得回归 ────────────────────────────────────────────────────
for f in assets/kickpi-k1-build-modules.sh modules/wifi-src.tar.gz.ORIGIN; do
    [[ -e "$BD/$f" ]] && bad "已废弃件回归：$f（编译逻辑只用 modules/ota/modules-ensure.sh）"
done
for f in "$BD"/hooks/*.sh "$BD/modules/ota/modules-ensure.sh" "$BD/assets/zz-kickpi-k1-modules"; do
    [[ -f "$f" ]] || continue
    if awk '/kickpi-k1-build-modules/ && $0 !~ /^[[:space:]]*#/ {found=1} END{exit !found}' "$f"; then
        bad "${f#$BD/} 里仍在调用已废弃的 kickpi-k1-build-modules.sh"
    fi
done
# 默认路径必须离线：pre-build.sh 要传**仓内 tar**，且 tar 必须在位。
# （build-modules.sh 里那个 git clone 是「显式传了上游 URL」时的回退分支，
#   上游基线钉在 commit 上；默认不带 URL 就走 tar，所以这里判的是**默认值**，不是全文禁令。）
if grep -q 'modules/wifi-src.tar.gz' "$BD/hooks/pre-build.sh" 2>/dev/null \
   && [[ -f "$BD/modules/wifi-src.tar.gz" ]]; then
    good "默认路径离线（pre-build.sh → modules/wifi-src.tar.gz）"
else
    bad "默认路径不是仓内 wifi 源码包：pre-build.sh 未指向 modules/wifi-src.tar.gz 或该包缺失"
fi

# ⑥ 传到 build-modules.sh 的「源码包」必须真的被当成包处理 ────────────────
# 2026-12-12 K1 整机 run 48949573841：pre-build.sh 传的是 tar.gz，build-modules.sh 却
# cp -a 成文件 → `cd: Not a directory` → 补丁没打、三模块没产出。
# 判据漏在"上游"：④ 只断言「pre-build.sh 指向 tar 包」，没断言「下游把 tar 当包对付」。
# 这里补的是**跨文件的形状检查**（三步都得在）；行为正确性由 CI 整机 run 兜底 ——
# 静态判据能证明"代码里有解包动作"，证明不了"解出来是对的"，别把它当行为测试用。
BM="$BD/hooks/build-modules.sh"
shape_ok=1
grep -q 'tar -xzf' "$BM" 2>/dev/null || { bad "build-modules.sh 没有 tar -xzf 解包分支（仓内源码包会被 cp 成文件）"; shape_ok=0; }
grep -q 'patch -p1 -R -F0 --dry-run' "$BM" 2>/dev/null || { bad "build-modules.sh 没有「补丁已含」的反向校验（无法区分『已打补丁』与『版本不符』）"; shape_ok=0; }
grep -q '\[\[ -d "\$WD" \]\]' "$BM" 2>/dev/null || { bad "build-modules.sh 解包后没断言 \$WD 是目录"; shape_ok=0; }
if awk '/cp -a "\$WIFI_SRC" "\$WD"[[:space:]]*$/ && $0 !~ /^[[:space:]]*#/ {found=1} END{exit !found}' "$BM"; then
    bad "build-modules.sh 仍把 \$WIFI_SRC 直接 cp -a 到 \$WD（tar 包会变成文件）"; shape_ok=0
fi
[[ $shape_ok -eq 1 ]] && good "仓内源码包按包处理（解包 + 目录断言 + 补丁状态二分）"

# ⑦ 源码包指纹必须与 modules/SHA256SUMS 对得上 ────────────────────────────
# 包是 2 MB 二进制，"看起来没问题"永远不是判据。换了包却不更新指纹 = 静默换基线，
# 而这恰恰是上一版 tar 的病（ORIGIN 里只写「2026-10-13 取」，等于没钉）。
if [[ -f "$BD/modules/SHA256SUMS" ]]; then
    if ( cd "$BD/modules" && sha256sum -c SHA256SUMS >/dev/null 2>&1 ); then
        good "源码包指纹与 modules/SHA256SUMS 一致"
    else
        bad "源码包指纹不符（换了包要同步 modules/SHA256SUMS 与 modules/src/WIFI-SRC-ORIGIN.txt）"
    fi
else
    bad "缺 modules/SHA256SUMS（源码包无指纹 = 无法判断是否被换过）"
fi
# 钩子引用的板内件必须真的在板根（不是 hooks/ 下）。
# run #21：build-modules.sh 里写 $(dirname "$0")/modules/src/maxio.c（= hooks/modules/…），
# 件实际在 boards/kickpi-k1/modules/…；而 `||` 把第一次失败吞掉，gate 阶段全绿，
# 直到 CI 真装配才报 cp: cannot stat。
if [[ -f "$BD/modules/src/maxio.c" ]]; then
    good "树外模块源码在位（modules/src/maxio.c）"
else
    bad "缺 modules/src/maxio.c（maxio.ko 编不出来，双千兆口没有驱动）"
fi
# 判据写成"任何钩子脚本 × 任何板根目录"—— 原来只盯 build-modules.sh 的 modules/，
# 于是 patches/ 从旁边溜过去了（2026-12-12 K1 整机首次真跑：✗ 缺少
# patches/wifi-6.18-port.patch，而件明明在板根）。窄判据 = 只挡住你想到的那一个。
#
# 用 bash case 做子串判定，不用正则：这类模式里全是 $( ) " / ，正则要转义到看不清，
# 写错一次就变"永远不命中"（比不写更坏）。
# 合法写法两种：${FN_BOARD_DIR}/<dir>，或 $(dirname "$0")/../<dir>（往上跳一层）。
ROOTDIRS="modules patches assets dts refs gates uboot docs"
HIT=0
for h in "$BD"/hooks/*.sh; do
    [[ -f "$h" ]] || continue
    n=0
    while IFS= read -r ln; do
        n=$((n + 1))
        # 先去掉行首空白再判注释：缩进的 # 是注释，不是代码（这里栽过一次）
        ln_t="${ln#"${ln%%[![:space:]]*}"}"
        case "$ln_t" in '' | '#'*) continue ;; esac
        for d in $ROOTDIRS; do
            case "$ln" in
                *'$(dirname "$0")/'$d* | *')/'$d*)
                    echo "     $h:$n: $(echo "$ln" | sed 's/^[[:space:]]*//')"
                    bad "$(basename "$h"):$n 按 hooks/ 相对路径找板根的 $d/ —— 应为 FN_BOARD_DIR/$d 或 dirname(+1 层)/$d"
                    HIT=1
                    break ;;
            esac
        done
    done < "$h"
done
[[ $HIT -eq 0 ]] && good "钩子里的板内件路径都指向板根（不按 hooks/ 相对路径）"

[[ $FAIL -eq 0 ]] && good "无废弃件 / 无构建期联网依赖"

# ⑧ 源码包内的文本件必须是 LF ────────────────────────────────────────────
# 上游 swtbt4l/*.c|h 与 skw_util.c 自己就是 CRLF，而补丁是 LF。本地老版 patch(1)
# 会自动剥 CR（「本地绿」），Ubuntu 的 patch 2.7.6 直接判 "different line endings"
# 全 hunk 失败 —— run 48952549132 就是这么红的，而且报错指向补丁，根因在行尾。
# 所以包必须存【已归一为 LF】的源码；这条判据让"下次谁换了包"当场红，
# 不用再等 7 分钟 CI 才看出来。
TARBALL="$BD/modules/wifi-src.tar.gz"
if [[ -f "$TARBALL" ]]; then
    CT="$(mktemp -d /tmp/k1-crlf.XXXXXX)" || { bad "mktemp 失败"; CT=""; }
    if [[ -n "$CT" ]]; then
        tar -xzf "$TARBALL" -C "$CT" 2>/dev/null || bad "源码包解不开：$TARBALL"
        if python3 - "$CT" <<'PY'
import os, sys
root = sys.argv[1]
EXT = ('.c', '.h', '.S', '.s', '.mk', '.conf', '.txt', '.md', '.ini', '.sh', '.py')
NAME = ('Makefile', 'Kconfig', 'dkms.conf')
bad = []
for dp, _ds, fs in os.walk(root):
    for f in fs:
        if not (f.endswith(EXT) or f in NAME):
            continue
        p = os.path.join(dp, f)
        d = open(p, 'rb').read()
        if b'\r' in d:
            bad.append(os.path.relpath(p, root))
if bad:
    print("  ✗ 源码包内 %d 个文本件仍是 CRLF（patch 2.7 会判 different line endings）：%s"
          % (len(bad), ', '.join(bad[:4])), file=sys.stderr)
    sys.exit(1)
PY
        then
            good "源码包内文本件均为 LF（与补丁行尾一致）"
        else
            bad "源码包行尾未归一 —— 重新打包时要先 tr -d '\\r'（见 modules/src/WIFI-SRC-ORIGIN.txt）"
        fi
        rm -rf "$CT"
    fi
fi

# ⑨ 预编模块的「产出目录」与「消费目录」必须是同一个，且缺件不许跳过 ──────
# run 48955242001：三模块真产出、vermagic 全对，却卡在 rootfs 钩子上 ——
# pre-build 写 $FN_OUT/modules/built，rootfs.sh 默认读 $FN_BOARD_DIR/modules/built，
# 后者在 CI 根本不存在，于是整块「注入 .ko / 固件 / modules-load.d」被 -d 判掉，
# 一路静默，直到最后一条断言才崩。**跳过 ≠ 通过**，尤其是"跳过就出个没网口驱动的固件"。
PB="$BD/hooks/pre-build.sh"; RS="$BD/hooks/rootfs.sh"
pair_ok=1
grep -q '\$FN_OUT/modules/built' "$PB" 2>/dev/null \
    || { bad "pre-build.sh 没把模块写到 \$FN_OUT/modules/built"; pair_ok=0; }
grep -q '\${FN_OUT:-}/modules/built' "$RS" 2>/dev/null \
    || { bad "rootfs.sh 的模块目录默认值没跟 pre-build 的产出目录对齐（\$FN_OUT/modules/built）"; pair_ok=0; }
grep -q '找不到预编模块目录' "$RS" 2>/dev/null \
    || { bad "rootfs.sh 缺件时会静默跳过（必须 fail —— 没有 .ko 就没有网口驱动）"; pair_ok=0; }
[[ $pair_ok -eq 1 ]] && good "预编模块：产出目录与消费目录同一，缺件即失败（不静默跳过）"

echo "------------------------------------------------"
if [[ $FAIL -eq 0 ]]; then echo "K1 板级静态判据：ALL PASS"; else echo "K1 板级静态判据：FAIL"; fi
exit $FAIL
