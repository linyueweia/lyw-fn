#!/usr/bin/env bash
#==========================================================================
# common/identity.sh —— 换盘身份（rootfs 文件系统 UUID + GPT PARTUUID）
#
# 为什么必须换（2026-12-11 实机事故）：
#   官方基镜像的 ext4/btrfs UUID 与 GPT PARTUUID 都是出厂固定值。板上 eMMC 里
#   若跑着同源系统（原厂 fnOS 或上一次烧的同一镜像），两块盘身份完全相同 →
#   内核按 root=UUID=… / root=PARTUUID=… 找根分区时挂到 eMMC 那份：轻则起的是
#   旧系统，重则 eMMC 被擦过直接 "Waiting for root device"。
#
#   换完还必须同步 p1 里引用旧值的地方（boot.scr 是 uImage，改 payload 要重算
#   CRC，否则 u-boot 拒绝执行）—— 这一段交给 reuuid-sync.py。
#
# 用法：
#   bash common/identity.sh --img IMG --out-env identity.env [--parts 1,2] [--renew-fs true]
# 输出：--out-env 里写 NEW_FS_UUID / NEW_P1_PTUUID / NEW_P2_PTUUID（shell 可 source）
#
# root-guard: caller
#   本脚本只从 common/assemble.sh 里调用，而那个脚本已经 need_root 提过权了。
#   不在这里重复提权：多一层 exec sudo 会让 trap/清理在两层进程里各跑一遍，
#   挂载中的 loop 设备反而更容易漏掉。tools/root-entry-lint.py 认这行声明。
#==========================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMG=""; OUT_ENV=""; PARTS="1,2"; RENEW_FS="false"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --img) IMG="$2"; shift 2 ;;
        --out-env) OUT_ENV="$2"; shift 2 ;;
        --parts) PARTS="$2"; shift 2 ;;
        --renew-fs) RENEW_FS="$2"; shift 2 ;;
        *) echo "未知参数 $1" >&2; exit 2 ;;
    esac
done
[[ -f "$IMG" && -n "$OUT_ENV" ]] || { echo "用法: identity.sh --img IMG --out-env FILE" >&2; exit 2; }
fail() { echo "✗ $*" >&2; exit 1; }
ok()   { echo "  ✓ $*"; }
GPT="$ROOT/common/gpt-fix.py"
[[ -f "$GPT" ]] || fail "缺 $GPT"
command -v losetup >/dev/null || fail "缺 losetup（需要 root/CI）"

LOOP=""; MNT=""
cleanup() {
    sync 2>/dev/null || true
    [[ -n "$MNT" && -d "$MNT" ]] && mountpoint -q "$MNT" 2>/dev/null && umount "$MNT" 2>/dev/null || true
    [[ -n "$LOOP" ]] && losetup -d "$LOOP" 2>/dev/null || true
    [[ -n "$MNT" ]] && rmdir "$MNT" 2>/dev/null || true
}
trap cleanup EXIT

attach() {
    LOOP="$(losetup -fP --show "$IMG")" || fail "losetup 失败"
    for _i in $(seq 1 40); do
        [[ -b "${LOOP}p1" && -b "${LOOP}p2" ]] && return 0
        sleep 0.25
    done
    fail "attach 后 p1/p2 未出现"
}
partuuid_img() { python3 "$GPT" --print-partuuid "$1" "$IMG" 2>/dev/null | head -1; }

attach
OLD_UUID="$(blkid -p -s UUID -o value "${LOOP}p2" 2>/dev/null || true)"
FS_TYPE="$(blkid -p -s TYPE -o value "${LOOP}p2" 2>/dev/null || true)"
[[ -n "$OLD_UUID" ]] || fail "读不到基镜像 p2 文件系统 UUID"
OLD_P1="$(partuuid_img 1)"; OLD_P2="$(partuuid_img 2)"
[[ ${#OLD_P1} -eq 36 && ${#OLD_P2} -eq 36 ]] \
    || fail "读不到 p1/p2 PARTUUID（p1='${OLD_P1}' p2='${OLD_P2}'）—— 换盘身份无法安全进行"

NEW_UUID="$OLD_UUID"
if [[ "${RENEW_FS,,}" == "true" ]]; then
    case "${FS_TYPE:-ext4}" in
        ext2|ext3|ext4)
            tune2fs -U random "$(losetup -j "$IMG" -o NAME | head -1 | cut -d: -f1)p2" >/dev/null 2>&1 \
                || fail "tune2fs 换 UUID 失败"
            NEW_UUID="$(blkid -p -s UUID -o value "${LOOP}p2" 2>/dev/null || true)"
            ;;
        btrfs)
            # btrfs 的 tune2fs 无效，必须 btrfstune -u；打包态常有未清 log tree，需 -f
            BOUT="$(btrfstune -u "${LOOP}p2" 2>&1)" || {
                echo "  · btrfstune -u 首次拒绝：$(tr '\n' ' ' <<<"$BOUT")"
                BOUT="$(btrfstune -f -u "${LOOP}p2" 2>&1)" \
                    || fail "btrfstune -f -u 换 btrfs UUID 失败：$(tr '\n' ' ' <<<"$BOUT")"
            }
            # 换完要重新 attach 才能让 blkid 读到新值（缓存）
            losetup -d "$LOOP"; LOOP=""; attach
            NEW_UUID="$(blkid -p -s UUID -o value "${LOOP}p2" 2>/dev/null || true)"
            ;;
        *) fail "未知 rootfs 类型: $FS_TYPE" ;;
    esac
    [[ -n "$NEW_UUID" && "$NEW_UUID" != "$OLD_UUID" ]] || fail "换过 UUID 但值没变（$NEW_UUID）"
    ok "p2(${FS_TYPE:-ext4}) UUID: $OLD_UUID → $NEW_UUID"
fi

losetup -d "$LOOP"; LOOP=""
GPT_OUT="$(python3 "$GPT" "$IMG" --apply --renew-partuuid="$PARTS")" || { echo "$GPT_OUT"; fail "gpt-fix 换 PARTUUID 失败"; }
echo "$GPT_OUT" | grep -E '新 PARTUUID' || true
attach
NEW_P1="$(partuuid_img 1)"; NEW_P2="$(partuuid_img 2)"
[[ -n "$NEW_P1" && -n "$NEW_P2" ]] || fail "读不到新 PARTUUID（镜像内 GPT 解析失败）"
# 判据必须落在「从镜像读回来的 PARTUUID 变了」，而不是「gpt-fix 说它变了」
# （gpt-fix 曾把新 GUID 写进分区项类型位 +0 而不是 PARTUUID +16，文件里一位没变）
[[ "$NEW_P1" != "$OLD_P1" ]] || fail "p1 PARTUUID 换过但值没变"
[[ "$NEW_P2" != "$OLD_P2" ]] || fail "p2 PARTUUID 换过但值没变"
ok "PARTUUID p1 $OLD_P1 → $NEW_P1"
ok "PARTUUID p2 $OLD_P2 → $NEW_P2"

MNT="$(mktemp -d)"
mount "${LOOP}p1" "$MNT" || fail "重新挂载 p1 失败"
python3 "$ROOT/common/reuuid-sync.py" "$MNT" \
    --old-uuid="$OLD_UUID" --new-uuid="$NEW_UUID" \
    --old-partuuid="$OLD_P1" --new-partuuid="$NEW_P1" \
    --old-partuuid="$OLD_P2" --new-partuuid="$NEW_P2" \
    || fail "p1 引导件 UUID 同步失败（boot.scr CRC 无法安全重算）"
for f in "$MNT"/fnEnv.txt "$MNT"/boot.scr; do
    [[ -f "$f" ]] || continue
    if grep -qa "$OLD_UUID" "$f"; then fail "$(basename "$f") 仍含旧 UUID $OLD_UUID"; fi
done
ok "p1 引导件已无旧 UUID 残留"

cat > "$OUT_ENV" <<EOF
NEW_FS_UUID=$NEW_UUID
OLD_FS_UUID=$OLD_UUID
NEW_P1_PTUUID=$NEW_P1
NEW_P2_PTUUID=$NEW_P2
OLD_P1_PTUUID=$OLD_P1
OLD_P2_PTUUID=$OLD_P2
EOF
echo "  · 身份结果 → $OUT_ENV"
