#!/usr/bin/env bash
# boards/ai-733/hooks/p1-post.sh —— 反查 boot.scr 的真实契约（读哪个 env / 加载哪个内核）
#
# 这是 2026-12-11「根本起不来」的正面回答：boot.scr 是编译好的 uImage 脚本，
# 它读哪个 env 文件、加载哪个内核文件名，全在脚本正文里；仓库里写了 fnEnv.txt
# 不代表它会读。实测 fnOS 取件读的是 ${prefix}armbianEnv.txt、内核是 ${prefix}Image。
# 只写 fnEnv.txt 的镜像：rootdev 会回落 /dev/mmcblk0p1（= p1 引导分区），Image 加载失败，
# 实机表现就是「找不到系统分区」/ 黑屏 —— 而构建过程一句错都不报。
set -euo pipefail

FN_BOOT_MNT="${FN_BOOT_MNT:?需要 FN_BOOT_MNT}"
FN_BOARD_DIR="${FN_BOARD_DIR:?需要 FN_BOARD_DIR}"
ENVS="${FN_ENV_FILES:?需要 FN_ENV_FILES}"
PARSER="$FN_BOARD_DIR/../../common/bootscr-parse.py"

CONTRACT="$(python3 "$PARSER" "$FN_BOOT_MNT/boot.scr")" || {
    echo "✗ boot.scr 解析失败（无法确认它到底读哪个 env 文件）" >&2
    exit 1
}
cv() { sed -n "s/^$1=//p" <<<"$CONTRACT"; }
WANT="$(cv ENVFILE)"; [[ -n "$WANT" ]] || WANT="armbianEnv.txt,fnEnv.txt"
KN="$(cv KERNEL)"
echo "  · boot.scr 契约: env=$WANT 内核=${KN:-?} dtb=$(cv DTB)"

# 契约要求读的 env 文件必须都在 p1 里（我们写了 env.files 那几张）
IFS=',' read -r -a NEED <<<"$WANT"
for f in "${NEED[@]}"; do
    [[ -f "$FN_BOOT_MNT/$f" ]] || { echo "✗ boot.scr 会读 $f，但 p1 里没有（引导必断）" >&2; exit 1; }
done
echo "  ✓ boot.scr 要读的 env 文件全部就位（$WANT）"

# 内核落点核对：boot.scr 用 kernelfile 变量时，值必须指向真实文件
if [[ "$KN" == "kernelfile" ]]; then
    for f in "${NEED[@]}"; do
        K="$(sed -n 's/^kernelfile=//p' "$FN_BOOT_MNT/$f" | head -1)"
        [[ -n "$K" && -f "$FN_BOOT_MNT/$K" ]] || { echo "✗ $f 的 kernelfile=$K 在 p1 不存在" >&2; exit 1; }
    done
    echo "  ✓ kernelfile 指向真实存在的内核"
fi
