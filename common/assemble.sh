#!/usr/bin/env bash
#==========================================================================
# common/assemble.sh —— 飞牛 fnOS 镜像装配（官方基镜像 + 三件替换），按板契约驱动
#
# 三件（飞牛路线的全部改动，其余一律不动）：
#   1) u-boot 载荷   [17408B, window)   本板引导件（RKNS idbloader + FIT u-boot）
#   2) 板级 DTB      p1 /dtb/rockchip/<dtb.name>   飞牛内核树编出来的产物
#   3) 引导 env      p1 <env.files>      官方键 + fdtfile（+ 需要时的 kernelfile）
#
# 明确【不做】：extlinux.conf（除非该板 boot.scr 真走它）、initrd、换内核、换 rootfs、
# 改分区表布局。飞牛的 rootfs 是官方件，改得越多，在线更新/OTA 越容易翻车。
#
# 用法：
#   bash common/assemble.sh <board> [--base IMG] [--dtb PATH] [--out DIR] [--no-package]
#
# 板级差异一律走 boards/<id>/board.toml + boards/<id>/hooks/*.sh，本文件里
# 不允许出现任何板名（加了板名就是下一份要漂移的副本）。
#==========================================================================
set -euo pipefail

# 原始参数存一份：下面解析循环会把 $@ shift 光，而 need_root 要重启自己，
# 必须带【原始】的那份。传 "$@"（已空）→ 重启后 BOARD 为空 → 直接报「用法」，
# 在 CI 上表现为「明明写对了参数却一串用法提示」（run #12）。
ORIG_ARGS=("$@")

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOARD=""
BASE_ARG=""; DTB_ARG=""; OUT_DIR=""; PAYLOAD_ARG=""; PACKAGE=1
while [[ $# -gt 0 ]]; do
    case "$1" in
        --base) BASE_ARG="$2"; shift 2 ;;
        --dtb) DTB_ARG="$2"; shift 2 ;;
        --payload) PAYLOAD_ARG="$2"; shift 2 ;;
        --out) OUT_DIR="$2"; shift 2 ;;
        --no-package) PACKAGE=0; shift ;;
        -*) echo "未知参数 $1" >&2; exit 2 ;;
        *) BOARD="$1"; shift ;;
    esac
done
[[ -n "$BOARD" ]] || { echo "用法: assemble.sh <board> [--base IMG] [--dtb PATH]" >&2; exit 2; }

BD="$ROOT/boards/$BOARD"
[[ -d "$BD" ]] || { echo "✗ 没有这块板: $BD" >&2; exit 2; }
python3 "$ROOT/common/board.py" verify "$BOARD" >/dev/null || {
    python3 "$ROOT/common/board.py" verify "$BOARD" >&2; exit 1; }

# 装配必须 root：losetup -fP / mount p1 / 写 p2 文件系统，一个都躲不掉。
# 提权放在【所有不需要 root 的诊断之后】—— 板名写错、契约不合规时先报清楚，
# 别让人在一堆 sudo 提示里猜是哪一步有问题。
# shellcheck source=common/lib/need-root.sh
source "$ROOT/common/lib/need-root.sh"
need_root "${ORIG_ARGS[@]}"

bget() { python3 "$ROOT/common/board.py" get "$BOARD" "$1"; }
# 数组 / 字典型键走专用子命令：用 tr 去拆 JSON 会被引号和空格咬到
blist() { python3 "$ROOT/common/board.py" list "$BOARD" "$1"; }
bkv() { python3 "$ROOT/common/board.py" kv "$BOARD" "$1"; }
truthy() { [[ "${1,,}" == "true" ]]; }

SOC="$(bget soc)"
MODEL_NAME="$(bget name)"
DTB_NAME="$(bget dtb.name)"
ENV_FILES="$(blist env.files | paste -sd, -)"; [[ -n "$ENV_FILES" ]] || ENV_FILES="fnEnv.txt"
PAYLOAD_BUILD="$(bget payload.build)"
PAYLOAD_URL="$(bget payload.url)"
PAYLOAD_SHA="$(bget payload.sha256)"
PAYLOAD_FILE="$(bget payload.file)"
PAYLOAD_GZ="$(bget payload.compression)"
PAYLOAD_OFF="$(bget payload.offset)"; [[ -n "$PAYLOAD_OFF" ]] || PAYLOAD_OFF=17408
PAYLOAD_WIN="$(bget payload.window)"
INHERIT="$(bget payload.inherit_base)"
OUT_DIR="${OUT_DIR:-$ROOT/out/$BOARD}"
IMG_LABEL="$(bget base.label)"; [[ -n "$IMG_LABEL" ]] || IMG_LABEL="$(bget label)"
[[ -n "$IMG_LABEL" ]] || { echo "✗ 契约缺 [base].label（产物文件名用）" >&2; exit 1; }

fail() { echo "✗ $*" >&2; exit 1; }
ok()   { echo "  ✓ $*"; }
step() { echo; echo "==== $* ===="; }

mkdir -p "$OUT_DIR"

# ── 0) DTB 与载荷就位 ──────────────────────────────────────────────────
DTB="${DTB_ARG:-$OUT_DIR/$DTB_NAME}"
[[ -f "$DTB" ]] || fail "DTB 不存在: $DTB（先跑 bash common/build-dtb.sh $BOARD）"

step "0) 载荷准备（$BOARD）"
PAYLOAD=""
if truthy "$INHERIT"; then
    ok "本板沿用基镜像自带引导件（契约 payload.inherit_base）"
else
    PAYLOAD="$OUT_DIR/.payload.bin"
    if [[ "$PAYLOAD_BUILD" == "uboot" ]]; then
        SRC="${PAYLOAD_ARG:-$ROOT/build/uboot/$BOARD/u-boot-rockchip.bin}"
        [[ -f "$SRC" ]] || fail "自建 U-Boot 产物不在位：$SRC（先跑 bash common/build-uboot.sh $BOARD，或 CI uboot job）"
        # build-uboot.sh 的 u-boot-rockchip.bin 是 Rockchip 标准件：RKNS@0x0、FIT@0x7f8000，
        # 必须落到启动介质偏移 0x8000（LBA64）。我们的载荷窗口从 17408（LBA34，
        # GPT 分区项区结束）起，所以这里在文件头补 0x8000-17408=0x3c00 字节，
        # 再按 0xFF 补满到窗口尾；这样注入后才是 RKNS@0x8000 / FIT@0x800000。
        # 直接把标准件 cp 进窗口会让 RKNS 落到 0x4400 —— 能过长度检查但机器不启动。
        RAWSZ="$(stat -c%s "$SRC")"
        PAYLOAD_SHA="$(python3 - "$SRC" "$PAYLOAD" "$PAYLOAD_OFF" "$PAYLOAD_WIN" <<'PY'
import hashlib, sys
src, dst, off, win = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
b = open(src, "rb").read()
assert b[:4] == b"RKNS", f"u-boot 产物缺 RKNS@0x0（实际 {b[:4]!r}）"
fit = 0x7f8000
assert b[fit:fit+4] == b"\xd0\x0d\xfe\xed", f"u-boot 产物 FIT 不在 0x7f8000（实际 {b[fit:fit+4].hex()}）"
lead = 0x8000 - off
need = win - off
buf = b"\x00" * lead + b
if len(buf) > need:
    sys.exit(f"u-boot 载荷 {len(buf)} B 超出窗口 {need} B")
buf += b"\xff" * (need - len(buf))
open(dst, "wb").write(buf)
print(hashlib.sha256(buf).hexdigest())
PY
)" || fail "u-boot 窗口封装失败"
        ok "载荷 = 仓内自建 U-Boot 封装窗口（$(basename "$SRC") ${RAWSZ} B → $(stat -c%s "$PAYLOAD") B, sha256 ${PAYLOAD_SHA:0:16}…，RKNS@0x8000/FIT@0x800000）"
    elif [[ -n "$PAYLOAD_FILE" ]]; then
        SRC="$BD/$PAYLOAD_FILE"
        [[ -f "$SRC" ]] || fail "契约 [payload].file=$PAYLOAD_FILE 不在位（期望 $SRC）—— 仓内件必须随仓走"
    elif [[ -n "$PAYLOAD_URL" ]]; then
        SRC="$OUT_DIR/.payload.dl"
        if [[ ! -f "$SRC" ]]; then
            echo "  下载载荷: $PAYLOAD_URL"
            curl -fL --retry 3 -o "$SRC" "$PAYLOAD_URL" || fail "载荷下载失败"
        fi
    else
        fail "契约既没给 payload.file 也没给 payload.url"
    fi
    if [[ "$PAYLOAD_BUILD" == "uboot" ]]; then
        GOT="$(sha256sum "$PAYLOAD" | awk '{print $1}')"
    else
    WANT_SRC="$(bget payload.sha256_source)"
    if [[ -n "$WANT_SRC" && "$(sha256sum "$SRC" | awk '{print $1}')" != "$WANT_SRC" ]]; then
        fail "载荷源件 sha256 不符（源被换过）"
    fi
    if [[ "$PAYLOAD_GZ" == "gzip" ]]; then
        gzip -dc "$SRC" > "$PAYLOAD" || fail "载荷解压失败"
    else
        cp -f "$SRC" "$PAYLOAD"
    fi
    # [payload].sha256 的语义 = **最终喂给 payload-inject 的那段字节**：
    #   没有 src_offset → 整份（如 ai-733：gzip 解压后喂进镜像的字节）；
    #   有 src_offset   → 从该偏移切片之后（如 K1/T68M 的 first32m 件，头部是 GPT 区）。
    # 2026-12-12 run #18：K1/T68M 在这里红 —— 源件明明是对的（sha256_source 已过），
    # 校验却拿整份去比切片 sha，把对的判成错的。误报的代价是有人去改契约，
    # 而契约是对的。
    SRC_OFF_CHK="$(bget payload.src_offset)"; [[ -n "$SRC_OFF_CHK" ]] || SRC_OFF_CHK=0
    if [[ "$SRC_OFF_CHK" -gt 0 ]]; then
        GOT="$(tail -c +$((SRC_OFF_CHK + 1)) "$PAYLOAD" | sha256sum | awk '{print $1}')"
        if [[ -n "$PAYLOAD_SHA" && "$GOT" != "$PAYLOAD_SHA" ]]; then
            fail "载荷 sha256 不符（已按 src_offset=$SRC_OFF_CHK 切片）：期望 $PAYLOAD_SHA 实得 $GOT"
        fi
    else
        GOT="$(sha256sum "$PAYLOAD" | awk '{print $1}')"
        if [[ -n "$PAYLOAD_SHA" && "$GOT" != "$PAYLOAD_SHA" ]]; then
            fail "载荷 sha256 不符：期望 $PAYLOAD_SHA 实得 $GOT"
        fi
    fi
    fi
    ok "载荷就位（$(stat -c%s "$PAYLOAD") B, sha256 ${GOT:0:16}…）"
fi

# ── 1) 基镜像 ─────────────────────────────────────────────────────────
step "1) 基镜像"
BASE="${BASE_ARG:-${BASE:-}}"
if [[ -z "$BASE" ]]; then
    BASE="$OUT_DIR/.base.img"
    if [[ ! -f "$BASE" ]]; then
        TAG="$(bget base.tag)"; [[ -n "$TAG" ]] || TAG="latest"
        ASSET="$(bget base.asset)"; [[ -n "$ASSET" ]] || ASSET="fnnas-official-arm64-image_rockchip.img.gz"
        bash "$ROOT/common/fetch-base.sh" --out "$BASE" --tag "$TAG" --asset "$ASSET" \
            || fail "取基镜像失败"
    fi
fi
[[ -f "$BASE" ]] || fail "基镜像不存在: $BASE"
ok "基镜像 $(basename "$BASE")（$(stat -c%s "$BASE") B, sha256 $(sha256sum "$BASE" | cut -c1-16)…）"

IMG="$OUT_DIR/fnos_Mainland-PE_arm_12_${IMG_LABEL}.img"
rm -f "$IMG"
cp --reflink=auto "$BASE" "$IMG" || fail "复制基镜像失败"
ok "副本 $IMG"

# ── 1b) 构建前置钩子（如 K1 用基镜像头文件编树外模块）────────────────────
HOOK_PRE="$(bget hooks.pre_build)"
if [[ -n "$HOOK_PRE" ]]; then
    step "1b) 板级前置：$HOOK_PRE"
    FN_BOARD="$BOARD" FN_BOARD_DIR="$BD" FN_OUT="$OUT_DIR" FN_ROOT="$ROOT" FN_BASE="$BASE" \
        bash "$BD/$HOOK_PRE" || fail "板级前置钩子失败"
fi

# ── 2) 注入载荷 ───────────────────────────────────────────────────────
if [[ -n "$PAYLOAD" ]]; then
    step "2) 注入 u-boot 载荷 [${PAYLOAD_OFF}, ${PAYLOAD_WIN})"
    REQ=()
    while IFS= read -r m; do [[ -n "$m" ]] && REQ+=(--require "$m"); done < <(blist payload.require_magic)
    PAD=(); truthy "$(bget payload.pad)" && PAD=(--pad)
    TRIM=(); truthy "$(bget payload.trim)" && TRIM=(--trim)
    SOFF="$(bget payload.src_offset)"; [[ -n "$SOFF" ]] || SOFF=0
    python3 "$ROOT/common/payload-inject.py" --img "$IMG" --payload "$PAYLOAD" \
        --offset "$PAYLOAD_OFF" --window "$PAYLOAD_WIN" \
        --src-offset "$SOFF" \
        "${REQ[@]}" "${PAD[@]}" "${TRIM[@]}" \
        || fail "载荷注入失败"
    HOOK_PP="$(bget hooks.payload_post)"
    if [[ -n "$HOOK_PP" ]]; then
        echo "  · 板级后处理：$HOOK_PP"
        FN_IMG="$IMG" FN_BOARD="$BOARD" FN_BOARD_DIR="$BD" FN_OUT="$OUT_DIR" \
            bash "$BD/$HOOK_PP" || fail "载荷后处理钩子失败"
    fi
fi

# ── 3) p1：三件之 DTB / env / board.json ──────────────────────────────
LOOP=""; BOOT_MNT=""; ROOT_MNT=""
cleanup() {
    sync 2>/dev/null || true
    [[ -n "$ROOT_MNT" && -d "$ROOT_MNT" ]] && mountpoint -q "$ROOT_MNT" 2>/dev/null && umount "$ROOT_MNT" 2>/dev/null || true
    [[ -n "$BOOT_MNT" && -d "$BOOT_MNT" ]] && mountpoint -q "$BOOT_MNT" 2>/dev/null && umount "$BOOT_MNT" 2>/dev/null || true
    [[ -n "$LOOP" ]] && losetup -d "$LOOP" 2>/dev/null || true
    [[ -n "$BOOT_MNT" ]] && rmdir "$BOOT_MNT" 2>/dev/null || true
    [[ -n "$ROOT_MNT" ]] && rmdir "$ROOT_MNT" 2>/dev/null || true
}
trap cleanup EXIT

attach() {
    for _i in $(seq 1 40); do
        [[ -n "$LOOP" ]] && { losetup -d "$LOOP" 2>/dev/null || true; }
        LOOP="$(losetup -fP --show "$IMG")" || fail "losetup 失败"
        [[ -b "${LOOP}p1" ]] && return 0
        sleep 0.25
    done
    fail "镜像没有 p1（BOOT 分区）—— 基镜像不对"
}

step "3) p1 板级件"
attach
BOOT_MNT="$(mktemp -d)"
mount "${LOOP}p1" "$BOOT_MNT" || fail "挂载 p1 失败"
ok "p1 = $(lsblk -no FSTYPE "${LOOP}p1")"

mkdir -p "$BOOT_MNT/dtb/rockchip"
cp -f "$DTB" "$BOOT_MNT/dtb/rockchip/$DTB_NAME"
[[ "$(sha256sum "$BOOT_MNT/dtb/rockchip/$DTB_NAME" | awk '{print $1}')" == "$(sha256sum "$DTB" | awk '{print $1}')" ]] \
    || fail "DTB 落盘 sha256 不符"
ok "DTB → dtb/rockchip/$DTB_NAME（逐字节一致）"

# board.json：**只拷板目录那一份**，绝不内联第二份（H88K 曾因内联副本缺 fan 段，
# 让 pwm-fancontrol 每开机 failed）
BJ="$(bget board_json.file)"
if [[ -n "$BJ" ]]; then
    if [[ -f "$BOOT_MNT/board.json" ]]; then
        cp -f "$BD/$BJ" "$BOOT_MNT/board.json" || fail "board.json 拷贝失败"
        python3 "$ROOT/common/board-json-check.py" "$BOOT_MNT/board.json" "$BOARD" \
            || fail "board.json 判据未通过"
        ok "board.json ← $BJ（判据通过）"
    else
        echo "  · p1 无 board.json（该基镜像不带，跳过）"
    fi
fi

FDT_PREFIX="$(bget env.fdtfile_prefix)"; [[ -n "$FDT_PREFIX" ]] || FDT_PREFIX="rockchip/"
SET_ARGS=()
while IFS= read -r kv; do [[ -n "$kv" ]] && SET_ARGS+=(--set "$kv"); done < <(bkv env.set)
UNSET_ARGS=()
while IFS= read -r k; do [[ -n "$k" ]] && UNSET_ARGS+=(--unset "$k"); done < <(blist env.unset)
python3 "$ROOT/common/env-edit.py" "$BOOT_MNT" \
    --files "$ENV_FILES" --fdtfile "${FDT_PREFIX}${DTB_NAME}" \
    --kernel-name "$(bget env.kernel_name)" "${SET_ARGS[@]}" "${UNSET_ARGS[@]}" \
    || fail "引导 env 写入失败"

if truthy "$(bget assemble.remove_extlinux)"; then
    rm -rf "$BOOT_MNT/extlinux" 2>/dev/null || true
    ok "已清 extlinux（官方链路是 boot.scr → env，不走 extlinux）"
fi
[[ -f "$BOOT_MNT/boot.scr" ]] || fail "p1 缺 boot.scr —— 官方引导链断，刷进去必黑"

# ── 3c) boot.scr 真契约反查（双向自证，全部板统一，不再各写一份钩子）─────────
# 上一步写的是「我们以为该写的」；这一步读 boot.scr 问「它实际读哪份 env、
# 加载哪个内核名、按哪个 soc 选串口。」两侧不一致时，上面所有写入都是静默无效的（AI733 2026-12-11）。
echo "  · 反查引导契约：boot.scr → env / 内核 / DTB"
FN_BOOT_MNT="$BOOT_MNT" FN_ENV_FILES="$ENV_FILES" \
    FN_FDTFILE="${FDT_PREFIX}${DTB_NAME}" FN_KERNEL_NAME="$(bget env.kernel_name)" \
    FN_SOC="$(bget soc)" \
    bash "$ROOT/common/p1-contract.sh" || fail "引导契约双向自证未通过"

HOOK_P1="$(bget hooks.p1)"
if [[ -n "$HOOK_P1" ]]; then
    echo "  · 板级 p1 后处理：$HOOK_P1"
    FN_IMG="$IMG" FN_LOOP="$LOOP" FN_BOOT_MNT="$BOOT_MNT" FN_DTB="$DTB" \
        FN_DTB_NAME="$DTB_NAME" FN_ENV_FILES="$ENV_FILES" FN_BOARD="$BOARD" FN_BOARD_DIR="$BD" \
        bash "$BD/$HOOK_P1" || fail "p1 后处理钩子失败"
fi
sync
umount "$BOOT_MNT"; BOOT_MNT=""

# ── 4) 换盘身份（可选，契约开关）────────────────────────────────────────
RENEW_FS="$(bget identity.renew_fs_uuid)"
RENEW_PT="$(bget identity.renew_partuuid)"
if truthy "$RENEW_FS" || [[ -n "$RENEW_PT" ]]; then
    step "4) 换盘身份（避开与板上 eMMC 同源系统撞车）"
    losetup -d "$LOOP" 2>/dev/null || true; LOOP=""
    ID_ENV="$OUT_DIR/identity.env"
    bash "$ROOT/common/identity.sh" --img "$IMG" --out-env "$ID_ENV" \
        --parts "${RENEW_PT:-}" --renew-fs "$RENEW_FS" || fail "换盘身份失败"
    # shellcheck disable=SC1090
    source "$ID_ENV"
    ok "新身份：p2 fs UUID=${NEW_FS_UUID} p1=${NEW_P1_PTUUID} p2=${NEW_P2_PTUUID}"
    attach
    # identity_set：换完身份才写的键（rootdev=UUID={uuid} 这类）。写早期会写进旧值，
    # 而 reuuid-sync 只替换「旧值→新值」，写错了就变成新写进去的旧值，谁都不管。
    ID_SET=()
    while IFS= read -r kv; do
        [[ -z "$kv" ]] && continue
        kv="${kv//\{uuid\}/$NEW_FS_UUID}"
        kv="${kv//\{fstype\}/$(lsblk -no FSTYPE "${LOOP}p2" | tr -d ' ')}"
        ID_SET+=(--set "$kv")
    done < <(bkv env.identity_set)
    if [[ ${#ID_SET[@]} -gt 0 ]]; then
        IM="$(mktemp -d)"
        mount "${LOOP}p1" "$IM" || fail "identity_set：挂载 p1 失败"
        python3 "$ROOT/common/env-edit.py" "$IM" --files "$ENV_FILES" \
            --fdtfile "${FDT_PREFIX:-rockchip/}${DTB_NAME}" "${ID_SET[@]}" \
            || { umount "$IM"; fail "identity_set 写入失败"; }
        sync; umount "$IM"; rmdir "$IM"
    fi
fi

# ── 5) p2：OS 层修复 + 板级件 ──────────────────────────────────────────
step "5) rootfs 板级件"
[[ -n "$LOOP" ]] || attach
ROOT_MNT="$(mktemp -d)"
mount "${LOOP}p2" "$ROOT_MNT" || fail "挂载 p2 失败"
ok "p2 = $(lsblk -no FSTYPE "${LOOP}p2")"

MASK="$(blist assemble.mask | paste -sd, -)"
KEEP="$(blist assemble.must_not_mask | paste -sd, -)"
if [[ -n "$MASK" ]]; then
    python3 "$ROOT/common/rootfs-ops.py" mask "$ROOT_MNT" --mask "$MASK" --keep "$KEEP" \
        || fail "mask 服务失败"
fi

while IFS='|' read -r src dst mode; do
    [[ -z "$src" ]] && continue
    # 注入源的解析【只走 board.py 一份实现】：先板目录、再仓根（共享件 common/…）。
    # 曾经这里自己拼 "$BD/$src"，而校验侧认仓根 —— gate 全绿、构建在
    # 「注入 fnos-fix-rknn-core.sh」上 FileNotFoundError（2026-12-12 run #15/#16）。
    SRC="$(python3 "$ROOT/common/board.py" resolve-src "$BOARD" "$src")" \
        || fail "注入源解析失败：$src"
    python3 "$ROOT/common/rootfs-ops.py" inject "$ROOT_MNT" --spec "$SRC|$dst|$mode" \
        || fail "注入 $dst 失败"
done < <(python3 - "$BOARD" "$ROOT" <<'PY'
import sys
sys.path.insert(0, sys.argv[2] + "/common")
from board import load
c = load(sys.argv[1])
for i in c.get("inject", []) or []:
    print(f"{i['src']}|{i['dst']}|{str(i.get('mode','0644'))}")
PY
)

while IFS='|' read -r unit wants; do
    [[ -z "$unit" ]] && continue
    python3 "$ROOT/common/rootfs-ops.py" enable "$ROOT_MNT" --unit "$unit" --wants "$wants" \
        || fail "enable $unit 失败"
done < <(python3 - "$BOARD" "$ROOT" <<'PY'
import sys
sys.path.insert(0, sys.argv[2] + "/common")
from board import load
c = load(sys.argv[1])
for i in c.get("enable", []) or []:
    print(f"{i['unit']}|{i['wants']}")
PY
)

# 飞牛的 led-set.service 按 /boot/board.json 的 led[] 设 LED（本仓不再自带灯脚本），
# 但它 (1) 不 modprobe 触发器模块，(2) 与 systemd-modules-load.service 没有 ordering。
# 凡 board.json 声明的 trigger 在内核里是 =m，这两件就必须存在，否则 led-set 会
# EINVAL 之后整条跳过（服务仍 success，灯就是不闪）。**由声明自动推导，所有板通用**：
# 用 timer/oneshot/netdev 的板自动补上，用 heartbeat/default-on 的板一件不生成。
python3 "$ROOT/common/ledconf.py" "$BD" "$ROOT_MNT" || fail "LED 触发器模块预加载生成失败"

if truthy "$(bget assemble.anchor_fstab)"; then
    UUID="${NEW_FS_UUID:-$(blkid -p -s UUID -o value "${LOOP}p2" 2>/dev/null || true)}"
    [[ -n "$UUID" ]] || fail "读不到 p2 文件系统 UUID"
    python3 "$ROOT/common/rootfs-ops.py" fstab "$ROOT_MNT" --uuid "$UUID" || fail "fstab 锚定失败"
fi

HOOK_R="$(bget hooks.rootfs)"
if [[ -n "$HOOK_R" ]]; then
    echo "  · 板级 rootfs 后处理：$HOOK_R"
    FN_IMG="$IMG" FN_LOOP="$LOOP" FN_ROOT_MNT="$ROOT_MNT" FN_BOOT_MNT="" \
        FN_DTB="$DTB" FN_DTB_NAME="$DTB_NAME" FN_BOARD="$BOARD" FN_BOARD_DIR="$BD" \
        FN_OUT="$OUT_DIR" bash "$BD/$HOOK_R" || fail "rootfs 后处理钩子失败"
fi

sync
umount "$ROOT_MNT"; ROOT_MNT=""
losetup -d "$LOOP" 2>/dev/null || true; LOOP=""

# ── 6) GPT 自洽 ───────────────────────────────────────────────────────
# 烧录工具/基镜像可能改 alt-lba / last_usable 却漏算头 CRC：U-Boot 宽容照跑，
# 内核严格校验会整表拒绝 → 只认到卡无分区 → 卡死 "Waiting for root device"。
step "6) GPT 自洽（全字段校验 + 修复 + 复检）"
python3 "$ROOT/common/gpt-fix.py" "$IMG" --apply || fail "GPT 修复/复检失败"

HOOK_POST="$(bget hooks.post)"
if [[ -n "$HOOK_POST" ]]; then
    echo "  · 板级收尾：$HOOK_POST"
    FN_IMG="$IMG" FN_BOARD="$BOARD" FN_BOARD_DIR="$BD" FN_OUT="$OUT_DIR" \
        bash "$BD/$HOOK_POST" || fail "收尾钩子失败"
fi

# ── 7) 清单（镜像自证的数据源）────────────────────────────────────────
python3 "$ROOT/common/manifest.py" write --img "$IMG" --board "$BOARD" --root "$ROOT" \
    --dtb-name "$DTB_NAME" --env-files "$ENV_FILES" --payload-sha "${PAYLOAD_SHA:-}" \
    --out "$OUT_DIR/image-manifest.json" || fail "写清单失败"
ok "清单 → image-manifest.json"

if [[ "$PACKAGE" == 0 ]]; then
    echo; echo "==== 装配完成（不打包）: $IMG ===="
    exit 0
fi

# ── 8) 打包 ───────────────────────────────────────────────────────────
step "7) 打包"
OUT_XZ="$IMG.xz"; rm -f "$OUT_XZ"
xz -T0 -9 -c "$IMG" > "$OUT_XZ"
( cd "$OUT_DIR" && {
    echo "$(sha256sum "$(basename "$IMG")" | awk '{print $1}')  $(basename "$IMG")"
    echo "$(sha256sum "$(basename "$OUT_XZ")" | awk '{print $1}')  $(basename "$OUT_XZ")"
    echo "$(sha256sum "$DTB" | awk '{print $1}')  $(basename "$DTB")"
} > SHA256SUMS )
ok "raw $(basename "$IMG") ($(stat -c%s "$IMG") B)"
ok "xz  $(basename "$OUT_XZ") ($(stat -c%s "$OUT_XZ") B)"
echo
echo "==== 装配完成 ===="
echo "下一步: bash common/image-gate.sh $IMG"
