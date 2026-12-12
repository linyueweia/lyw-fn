#!/usr/bin/env bash
#==========================================================================
# common/image-gate.sh —— 镜像层独立复核（不信任装配脚本的任何声称）
#
# 与装配的关系：assemble.sh 产出 image-manifest.json（它**声称**做了什么），
# 本门禁拿清单 + 板契约去**重新挂载镜像自己看**。两者分开，才有对抗性 ——
# 四个板仓时代的教训是「装配与断言同源，一起错、一起绿」。
#
# 判据分六段（每条都是真实事故的防回归，注释里标了事故）：
#   ① 清单与镜像自洽（尺寸/sha256 复算）
#   ② GPT 自洽 + 分区身份与清单一致（内核拒表 → Waiting for root device）
#   ③ u-boot 载荷窗口逐字节（写偏 = 静默不启动）
#   ④ p1 三件：DTB 逐字节 / env 键 / 内核真实存在且形态正确
#   ⑤ p2 OS 层：mask 双形态自证 / must_not_mask / 注入件 / enable 链 / fstab 锚定
#   ⑥ 板级追加判据（[gates].image_extra）
#
# 用法：
#   bash common/image-gate.sh <board> <img> [--manifest path] [--selftest]
#
# --selftest 用**假树**造负例（不需要真实镜像），证明判据真的会红：
#   只有「正例绿、负例红」才算门禁在干活，全绿的门禁可能是它根本没查。
#==========================================================================
set -uo pipefail

# 原始参数存一份（与 assemble.sh 同一约定）：need_root 会重启自己，
# 必须带原始参数；本脚本目前不 shift，但约定统一，免得以后加了解析就踩。
ORIG_ARGS=("$@")

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PASS=0; FAIL=0
ck()  { if [[ "$2" == "$3" ]]; then echo "  ✅ $1"; PASS=$((PASS+1)); else echo "  ❌ $1（期望 $3，实得 $2）"; FAIL=$((FAIL+1)); fi; }
ok()  { echo "  ✅ $1"; PASS=$((PASS+1)); }
bad() { echo "  ❌ $1"; FAIL=$((FAIL+1)); }
step() { echo; echo "--- $*"; }

# ── 纯判据 ────────────────────────────────────────────────────────────────
# 全部只吃「文件 / 字节」，不吃环境、不挂载。提成函数是为了让 --selftest 用假件
# 打**同一份判据**；判据写死在主流程里、自测另写一份，那测的是另一份实现。
j_sha() { sha256sum "$1" | awk '{print $1}'; }

j_win_sha() {   # j_win_sha <img> <offset> <window> → 窗口内容的 sha256
    python3 - "$1" "$2" "$3" <<'PY'
import hashlib, sys
p, off, win = sys.argv[1], int(sys.argv[2], 0), int(sys.argv[3], 0)
with open(p, 'rb') as f:
    f.seek(off); print(hashlib.sha256(f.read(win - off)).hexdigest())
PY
}

j_magic_ok() {  # GPT 主头 / RKNS / FIT 三个魔数是否都在位
    python3 - "$1" <<'PY'
import sys
d = open(sys.argv[1], 'rb').read(0x800004)
sys.exit(0 if d[512:520] == b'EFI PART' and d[0x8000:0x8004] == b'RKNS'
         and d[0x800000:0x800004] == bytes.fromhex('d00dfeed') else 1)
PY
}

j_env_get() { sed -n "s/^$2=//p" "$1" | head -1; }   # j_env_get <file> <key>

j_kform_ok() {  # 裸 arm64 Image（ARM\x64 在 0x38）或 gzip
    python3 - "$1" <<'PY'
import sys
h = open(sys.argv[1], 'rb').read(0x40)
sys.exit(0 if h[:2] == b'\x1f\x8b' or h[0x38:0x3c] == b'ARM\x64' else 1)
PY
}

# 清单取值。**不许用 eval**：调用方写 `mj d['image_size']`，bash 会把单引号吃掉
# → 实际传进来的是 `d[image_size]` → eval 去求值一个叫 image_size 的名字 →
# NameError，期望值变空串，判据永远红（2026-12-12 run #18 镜像自证，六板同红）。
# 改成点路径（partitions.p1_partuuid），值不存在输出空串，由 ck 判不一致。
mj() {
    python3 - "$MAN" "$1" <<'PY'
import json, sys
cur = json.load(open(sys.argv[1]))
for part in sys.argv[2].split("."):
    cur = cur.get(part) if isinstance(cur, dict) else None
    if cur is None:
        break
print("" if cur is None else cur)
PY
}

# ── 负例自测：不需要 root、不需要真镜像 ───────────────────────────────────
# 判据全是纯字节运算，假件足以证明「坏了会红」。真镜像跑一次要下载 100+ MiB
# 再 losetup + mount，成本高到没人愿意在每次改动时跑 —— 那自测就等于没有。
selftest() {
    local T fails=0
    T="$(mktemp -d)"
    # 清理由 python 做：Windows 下 rm -rf 会被安全策略拦（临时目录也不行）
    _clean() { python3 -c 'import shutil,sys;shutil.rmtree(sys.argv[1],ignore_errors=True)' "$T"; }
    trap _clean RETURN

    sp() { printf '  ✅ %s\n' "$1"; }
    sf() { printf '  ❌ %s\n' "$1"; fails=$((fails+1)); }
    want() { local label="$1" got="$2" exp="$3"; [[ "$got" == "$exp" ]] && sp "$label" || sf "$label（期望 $exp，实得 $got）"; }

    echo "==== image-gate 负例自测 ===="

    echo "--- ① 比较器本身必须会红"
    want "ck 相同 → 计为通过"   "$( ck t x x >/dev/null; echo $PASS )"  1
    want "ck 不同 → 计为失败"   "$( ck t x y >/dev/null; echo $FAIL )"  1

    echo "--- ③ 载荷窗口逐字节"
    python3 - "$T" <<'PY'
import sys, os
T = sys.argv[1]
with open(os.path.join(T, 'w_good.bin'), 'wb') as f:
    f.truncate(17408 + 4096)          # 窗口前是 GPT 区
    f.seek(17408); f.write(b'A' * 4096)
with open(os.path.join(T, 'w_bad.bin'), 'wb') as f:
    f.truncate(17408 + 4096)
    f.seek(17408); f.write(b'A' * 4095 + b'B')   # 最后一个字节被改
PY
    want "窗口切片就是 [17408, 21504) 那 4096 字节" \
         "$(j_win_sha "$T/w_good.bin" 17408 21504)" \
         "$(python3 -c "import hashlib;print(hashlib.sha256(b'A'*4096).hexdigest())")"
    [[ "$(j_win_sha "$T/w_bad.bin" 17408 21504)" != "$(j_win_sha "$T/w_good.bin" 17408 21504)" ]] \
        && sp "窗口里改 1 字节 → sha 立刻不同（判据会红）" || sf "改 1 字节 sha 没变"

    echo "--- ③ 魔数"
    python3 - "$T" <<'PY'
import sys, os
T = sys.argv[1]
def mk(name, rkns=True, fit=True):
    b = bytearray(0x800008)
    b[512:520] = b'EFI PART'
    if rkns: b[0x8000:0x8004] = b'RKNS'
    if fit:  b[0x800000:0x800004] = bytes.fromhex('d00dfeed')
    open(os.path.join(T, name), 'wb').write(b)
mk('m_good.bin')
mk('m_no_rkns.bin', rkns=False)
mk('m_no_fit.bin', fit=False)
# 写偏窗口最典型的样子：载荷整段前移 17408（LBA34）
b = bytearray(open(os.path.join(T, 'm_good.bin'), 'rb').read())
b[0x8000 - 17408:0x8004 - 17408] = b'RKNS'; b[0x8000:0x8004] = b'\0\0\0\0'
open(os.path.join(T, 'm_shift.bin'), 'wb').write(b)
PY
    j_magic_ok "$T/m_good.bin"    && sp "三魔数齐 → 通过"            || sf "正例被误判"
    j_magic_ok "$T/m_no_rkns.bin" && sf "缺 RKNS 没抓到"             || sp "缺 RKNS → 判红"
    j_magic_ok "$T/m_no_fit.bin"  && sf "缺 FIT 没抓到"              || sp "缺 FIT → 判红"
    j_magic_ok "$T/m_shift.bin"   && sf "窗口写偏没抓到"             || sp "窗口写偏 → 判红"

    echo "--- ④ env 键"
    printf 'fdtfile=rk3588-t.dtb\nkernelfile=Image\n' > "$T/env_good.txt"
    printf 'fdtfile=rk3588-t.dtb\n' > "$T/env_no_ker.txt"
    printf 'fdtfile=rk3588-t.dtb\nkernelfile=Image\ninitrdfile=/initrd.img\n' > "$T/env_initrd.txt"
    want "fdtfile 取值"     "$(j_env_get "$T/env_good.txt" fdtfile)"     "rk3588-t.dtb"
    want "kernelfile 取值"  "$(j_env_get "$T/env_good.txt" kernelfile)"  "Image"
    want "缺 kernelfile → 取到空（判据须走 bad 分支）" "$(j_env_get "$T/env_no_ker.txt" kernelfile)" ""
    [[ -n "$(j_env_get "$T/env_initrd.txt" initrdfile)" ]] \
        && sp "带 initrdfile → 判据会红" || sf "initrdfile 没抓到"

    echo "--- ⑤ 清单取值（mj）：数据源坏了，所有「与清单一致」都会变成永远红或永远空"
    # 这一段是补上来的：run #18 里 mj 因为 eval + 单引号挂了，六板的镜像自证
    # 全部报 NameError，而当时的自测根本不碰 mj —— 判据自己坏了，自测仍绿。
    local OLD_MAN="${MAN:-}"
    MAN="$T/man.json"
    printf '%s' '{"image_size":123,"image_sha256":"ab","partitions":{"p1_partuuid":"p1v"},"payload":{"offset":17408}}' > "$MAN"
    want "mj 取顶层字段"           "$(mj image_size)"              "123"
    want "mj 取嵌套字段"           "$(mj partitions.p1_partuuid)"  "p1v"
    want "mj 不存在的键 → 空串"    "$(mj nope)"                    ""
    want "mj 深一层嵌套"           "$(mj payload.offset)"          "17408"
    MAN="$OLD_MAN"

    echo "--- ④ 内核形态"
    python3 - "$T" <<'PY'
import sys, os
T = sys.argv[1]
def mk(name, head):
    b = bytearray(0x40); b[:len(head)] = head
    open(os.path.join(T, name), 'wb').write(b)
mk('k_image.bin', b'\0' * 0x38 + b'ARM\x64')   # 裸 arm64 Image
mk('k_gz.bin', b'\x1f\x8b\x08\0')              # gzip
mk('k_junk.bin', b'NOT-A-KERNEL' * 4)          # 既不是 Image 也不是 gzip
PY
    j_kform_ok "$T/k_image.bin" && sp "裸 Image → 通过"  || sf "裸 Image 被误判"
    j_kform_ok "$T/k_gz.bin"    && sp "gzip → 通过"      || sf "gzip 被误判"
    j_kform_ok "$T/k_junk.bin"  && sf "非内核没抓到"     || sp "非内核 → 判红"

    echo
    if [[ "$fails" -eq 0 ]]; then
        echo "✅ image-gate 自测通过（判据会红）"
        return 0
    fi
    echo "❌ image-gate 自测失败：$fails 项"
    return 1
}

if [[ " $* " == *" --selftest "* ]]; then selftest; exit $?; fi

# 镜像自证要 losetup + mount p1/p2 —— 只有 root 能做。
# 必须在 --selftest 提前退出【之后】：自测用假树，绝不能变成要 sudo。
# 否则 CI 的 gate 作业跑到这一条会卡在权限上，而它本来该证明判据会红。
# shellcheck source=common/lib/need-root.sh
source "$ROOT/common/lib/need-root.sh"
need_root "${ORIG_ARGS[@]}"

BOARD="${1:-}"; IMG="${2:-}"; MAN="${3:-}"
[[ -n "$BOARD" && -n "$IMG" ]] || { echo "用法: image-gate.sh <board> <img> [--manifest path] | --selftest" >&2; exit 2; }

BD="$ROOT/boards/$BOARD"
MAN="${MAN:-$(dirname "$IMG")/image-manifest.json}"
[[ -f "$MAN" ]] || { echo "✗ 缺清单 $MAN（先跑 assemble.sh）" >&2; exit 2; }
bget() { python3 "$ROOT/common/board.py" get "$BOARD" "$1"; }
truthy() { [[ "${1,,}" == "true" ]]; }


LOOP=""; P1=""; P2=""
cleanup() {
    [[ -n "$P1" && -d "$P1" ]] && mountpoint -q "$P1" 2>/dev/null && umount "$P1" 2>/dev/null || true
    [[ -n "$P2" && -d "$P2" ]] && mountpoint -q "$P2" 2>/dev/null && umount "$P2" 2>/dev/null || true
    [[ -n "$LOOP" ]] && losetup -d "$LOOP" 2>/dev/null || true
    [[ -n "$P1" ]] && rmdir "$P1" 2>/dev/null || true
    [[ -n "$P2" ]] && rmdir "$P2" 2>/dev/null || true
}
trap cleanup EXIT

echo "==== 镜像自证（$BOARD）: $IMG ===="

step "① 清单自洽"
ck "镜像尺寸与清单一致" "$(stat -c%s "$IMG")" "$(mj image_size)"
ck "镜像 sha256 与清单一致" "$(sha256sum "$IMG" | awk '{print $1}')" "$(mj image_sha256)"

step "② GPT 自洽 + 分区身份"
if python3 "$ROOT/common/gpt-fix.py" "$IMG" >/tmp/gpt-diag.txt 2>&1; then ok "GPT 全字段自洽（诊断模式通过）"; else
    bad "GPT 不自洽 —— 内核会整表拒绝，卡死 Waiting for root device"; sed 's/^/     /' /tmp/gpt-diag.txt | tail -8; fi
ck "p1 PARTUUID 与清单一致" "$(python3 "$ROOT/common/gpt-fix.py" --print-partuuid 1 "$IMG" 2>/dev/null | head -1)" "$(mj partitions.p1_partuuid)"
ck "p2 PARTUUID 与清单一致" "$(python3 "$ROOT/common/gpt-fix.py" --print-partuuid 2 "$IMG" 2>/dev/null | head -1)" "$(mj partitions.p2_partuuid)"

step "③ u-boot 载荷窗口"
if truthy "$(mj payload.inherit_base)"; then
    echo "  · 本板沿用基镜像引导件（契约声明），跳过逐字节比对"
else
    OFF="$(mj payload.offset)"; WIN="$(mj payload.window)"
    ck "载荷窗口 [${OFF},${WIN}) 逐字节" "$(j_win_sha "$IMG" "$OFF" "$WIN")" "$(mj payload.sha256)"
    if j_magic_ok "$IMG"; then ok "GPT/RKNS/FIT 魔数在位"
    else bad "魔数缺失（窗口写偏或载荷格式不对）"; fi
fi

LOOP="$(losetup -fP --show "$IMG")" || { echo "✗ losetup 失败（需要 root）" >&2; exit 2; }
for _i in $(seq 1 40); do [[ -b "${LOOP}p1" ]] && break; sleep 0.25; done
P1="$(mktemp -d)"; mount "${LOOP}p1" "$P1" || { echo "✗ 挂载 p1 失败" >&2; exit 2; }

step "④ p1 板级三件"
DTB_NAME="$(bget dtb.name)"
ck "DTB 落盘" "$( [[ -f "$P1/dtb/rockchip/$DTB_NAME" ]] && sha256sum "$P1/dtb/rockchip/$DTB_NAME" | awk '{print $1}' )" "$(mj dtb.sha256)"

ENV_FILES="$(mj env.files)"
[[ -n "$ENV_FILES" && "$ENV_FILES" != "[]" ]] || ENV_FILES="['fnEnv.txt']"
FDT="$(mj env.fdtfile)"
for ef in $(python3 -c "print(' '.join(eval(\"$ENV_FILES\")))"); do
    [[ -f "$P1/$ef" ]] || { bad "缺引导 env $ef"; continue; }
    ck "$ef fdtfile" "$(j_env_get "$P1/$ef" fdtfile)" "$FDT"
    KER="$(j_env_get "$P1/$ef" kernelfile)"
    if [[ -z "$KER" ]]; then bad "$ef 缺 kernelfile（boot.scr 按名找不到内核 → 黑屏）"
    elif [[ ! -f "$P1/$KER" ]]; then bad "$ef kernelfile=$KER 在 p1 不存在（换基镜像后必黑屏）"
    else
        ok "$ef kernelfile=$KER 存在（$(stat -c%s "$P1/$KER") B）"
        if j_kform_ok "$P1/$KER"; then ok "内核形态正常（裸 arm64 Image 或 gzip）"
        else bad "内核既不是 ARMd Image 也不是 gzip —— booti 会失败"; fi
    fi
    if grep -q '^initrdfile=' "$P1/$ef"; then bad "$ef 带 initrdfile（官方无 initrd 启动）"; else ok "$ef 无 initrdfile"; fi
done
[[ -f "$P1/boot.scr" ]] && ok "boot.scr 在位（官方引导链）" || bad "缺 boot.scr —— 引导链断"
if truthy "$(bget assemble.remove_extlinux)"; then
    [[ -e "$P1/extlinux" ]] && bad "extlinux 仍在（会抢 bootflow）" || ok "无 extlinux 目录"
fi
BJ="$(bget board_json.file)"
if [[ -n "$BJ" && -f "$P1/board.json" ]]; then
    ck "board.json 与板目录那份逐字节一致" "$(sha256sum "$P1/board.json" | awk '{print $1}')" "$(sha256sum "$BD/$BJ" | awk '{print $1}')"
    python3 "$ROOT/common/board-json-check.py" "$P1/board.json" "$BOARD" --quiet && ok "board.json 判据通过" || bad "board.json 判据未通过"
fi

# LED 适配判据：「**DTB 里有 GPIO 灯，board.json 就必须声明**」——跳过 ≠ 通过。
# ⑤ 里那段 LED 判据只管「声明了模块类 trigger 就必须预加载模块」，没有 board.json 的板
# 它整个跳过；再加上板子连 board.json 都没有时更没人看 —— 于是 K1 / T68M 这种
# 「DTB 里写死了 work-led / green:power，却没人管」的板一路绿到底：灯按 DTB 初态亮着，
# 装到机器上看起来「亮着、像适配好了」，实际飞牛 led-set 根本不知道有这盏灯，
# OTA 换基镜像/换内核后行为不可控。2026-12-12 实测这两板的 DTB 里确有 gpio-leds。
# 判据只在 common/led-gate.py 一处实现（含 --selftest），这里不加第二份。
LED_BJ="$P1/board.json"; [[ -f "$LED_BJ" ]] || LED_BJ=-
if python3 "$ROOT/common/led-gate.py" "$P1/dtb/rockchip/$DTB_NAME" "$LED_BJ"; then
    ok "LED 适配判据通过（DTB 的 GPIO 灯与 board.json 声明一致）"
else
    bad "LED 适配判据未通过 —— 灯没适配好：DTB 里有 GPIO 灯，但 board.json 没声明或名字写错"
fi
umount "$P1"; P1=""

P2="$(mktemp -d)"; mount "${LOOP}p2" "$P2" || { echo "✗ 挂载 p2 失败" >&2; exit 2; }
step "⑤ p2 OS 层"
FS="$(lsblk -no FSTYPE "${LOOP}p2" | tr -d ' ')"
echo "  · p2 文件系统: $FS"
if [[ "$FS" == "btrfs" ]]; then
    # btrfs 超级块魔数在分区起始 +65600 处 8 字节 "_BHRfS_M" —— 能 mount 上不代表内核认，
    # 而「内核不认 btrfs」的现场表现就是挂根失败进 rescue shell，所以这条要单独看。
    M="$(python3 - "$IMG" <<'PYB'
import struct, sys
p = sys.argv[1]
with open(p, 'rb') as f:
    f.seek(1024)                       # LBA2 = 分区项数组
    ent = f.read(128)                  # p1
    ent2 = f.read(128)                 # p2
start = struct.unpack('<Q', ent2[32:40])[0]
with open(p, 'rb') as f:
    f.seek(start * 512 + 65600)
    print(f.read(8).decode('latin1'))
PYB
)"
    [[ "$M" == "_BHRfS_M" ]] && ok "p2 btrfs 魔数 _BHRfS_M（分区起始 ${SEG:-?} 处）" || bad "p2 btrfs 魔数缺失（内核会拒绝挂根）"
fi
[[ -x "$P2/sbin/init" ]] && ok "/sbin/init 可执行" || bad "/sbin/init 不可执行（起不来）"

MASK="$(python3 "$ROOT/common/board.py" list "$BOARD" assemble.mask | paste -sd, -)"
KEEP="$(python3 "$ROOT/common/board.py" list "$BOARD" assemble.must_not_mask | paste -sd, -)"
ARGS=(--mask "$MASK" --must-not-mask "$KEEP")
while IFS='|' read -r src dst mode; do
    [[ -z "$src" ]] && continue
    real="$P2${dst}"
    # src 已经是【解析后的绝对路径】（下面 python 块调 board.py 的 resolve_src）。
    # 曾经这里自己拼 "$BD/$src" —— 于是共享件（src = "common/fix-rknn-core.sh"，
    # 真身在仓根 common/）判红：期望空、实得有值，三块板一起红（2026-12-12 run
    # 48951232128 / 48951235872 / 48951239213）。同一套「先板目录、再仓根」的规则，
    # assemble.sh 早就改成只走 board.py 一份实现，这里漏改 —— 判据侧是第三份副本。
    [[ -f "$src" ]] || { bad "注入源不存在：$src（契约 [[inject]] 解析不出来）"; continue; }
    ck "注入件 $dst" "$( [[ -f "$real" ]] && sha256sum "$real" | awk '{print $1}' )" "$(sha256sum "$src" | awk '{print $1}')"
    ck "注入件 $dst 权限" "$( [[ -f "$real" ]] && stat -c%a "$real" )" "${mode#0}"
    ARGS+=(--path "$dst$( [[ "${mode: -1}" == "5" || "${mode: -1}" == "7" ]] && echo ':x')")
done < <(python3 - "$BOARD" "$ROOT" <<'PY'
import sys
repo = sys.argv[2]
sys.path.insert(0, repo + "/common")
from board import load, resolve_src
bid = sys.argv[1]
for i in load(bid).get("inject", []) or []:
    src = resolve_src(bid, i["src"], repo + "/boards")
    print(f"{src}|{i['dst']}|{str(i.get('mode','0644'))}")
PY
)
while IFS='|' read -r unit wants; do
    [[ -z "$unit" ]] && continue
    ARGS+=(--unit "$wants:$unit")
done < <(python3 - "$BOARD" "$ROOT" <<'PY'
import sys
sys.path.insert(0, sys.argv[2] + "/common")
from board import load
for i in load(sys.argv[1]).get("enable", []) or []:
    print(f"{i['unit']}|{i['wants']}")
PY
)
python3 "$ROOT/common/rootfs-ops.py" assert "$P2" "${ARGS[@]}" && ok "mask / 注入 / enable 自证全部通过" || bad "rootfs 自证未通过（见上）"

# LED 触发器模块：飞牛自己的 led-set.service 不 modprobe 模块，与 modules-load 之间
# 也没有 ordering。凡 board.json 声明的 trigger 在内核里是 =m，镜像里就必须有
# modules-load.d/fnos-ledtrig.conf + led-set 的 ordering drop-in（由 common/ledconf.py
# 在组装期按声明生成）。这里做**反证**：生成器失效、或有人删了那两件，必须红。
BJ="$(bget board_json.file)"
if [[ -n "$BJ" && -f "$BD/$BJ" ]]; then
    LED_NEED="$(python3 - "$BD/$BJ" "$ROOT" <<'PY'
import os
import sys
sys.path.insert(0, sys.argv[2] + "/common")
from ledconf import plan
try:
    need, unknown = plan(sys.argv[1])
except Exception as e:          # board.json 解析不了，交给上面 board-json-check 去红
    print("")
    raise SystemExit(0)
print("UNKNOWN:" + ",".join("%s=%s" % x for x in unknown) if unknown else " ".join(need))
PY
)"
    case "$LED_NEED" in
        UNKNOWN:*)
            bad "LED trigger 不在已知名单（$LED_NEED）—— 补 common/ledconf.py 的 MODULES/BUILTIN"
            ;;
        "")
            ok "LED trigger 全是内建 → 不需要预加载（led-set 自己就能设）"
            ;;
        *)
            ML="$P2/etc/modules-load.d/fnos-ledtrig.conf"
            DR="$P2/etc/systemd/system/led-set.service.d/10-after-ledtrig-module.conf"
            for m in $LED_NEED; do
                if grep -qx "$m" "$ML" 2>/dev/null; then ok "LED 模块预加载含 $m"
                else bad "缺 $m 的预加载（$ML 不存在或缺行）—— led-set 会 EINVAL 跳过，灯静默不闪"; fi
            done
            if grep -q '^After=systemd-modules-load.service' "$DR" 2>/dev/null; then
                ok "led-set 有 After=systemd-modules-load.service（顺序钉死）"
            else
                bad "缺 led-set 的 ordering drop-in（$DR）—— 并行启动会抢在模块加载前"
            fi
            ;;
    esac
fi

if truthy "$(bget assemble.anchor_fstab)" && [[ -f "$P2/etc/fstab" ]]; then
    UUID="$(blkid -p -s UUID -o value "${LOOP}p2" 2>/dev/null || true)"
    ROOT_LINE="$(awk '$2=="/" && $1 !~ /^#/ {print $1}' "$P2/etc/fstab" | head -1)"
    if [[ -z "$ROOT_LINE" ]]; then ok "fstab 无 / 项（官方由 boot.scr 给 root=，不改）"
    else ck "fstab / 项锚定 p2 UUID" "$ROOT_LINE" "UUID=$UUID"; fi
fi
umount "$P2"; P2=""
losetup -d "$LOOP" 2>/dev/null || true; LOOP=""

EXTRA="$(bget gates.image_extra)"
if [[ -n "$EXTRA" ]]; then
    echo; echo "--- ⑥ 板级追加判据：$EXTRA"
    bash "$BD/$EXTRA" "$IMG" && ok "板级追加判据通过" || bad "板级追加判据未通过"
fi

echo
if [[ "$FAIL" -eq 0 ]]; then
    echo "✅ 镜像自证通过（$PASS 项）"
    exit 0
fi
echo "❌ 镜像自证失败：$FAIL 项 ❌ / $PASS 项 ✅"
exit 1
