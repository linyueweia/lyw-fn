#!/usr/bin/env bash
#==========================================================================
# common/publish-release.sh <board> [--selftest]
#
# 滚动发布（每板只保留最新一份固件，不随构建次数膨胀）：
#   - 固定 release tag：fnos-<board>-latest；每次构建删掉同名旧 release/tag 后重建，
#     资产整体替换（换基镜像 label 后也不会残留旧文件）。
#   - 同时清理本板历史 fnos-<board>-r<N> release/tag（只删本板，不碰其他板）。
#   - 可追溯信息（commit / run / 校验和 / 更新时间）写进 release notes。
#
# 环境变量：
#   GH_TOKEN      必填（CI 用 github.token；权限 contents: write）
#   BASE_TAG      基镜像 tag（默认 latest）
#   OUT_ROOT      产物根目录（默认 <repo>/out；自测时覆盖）
#   GH_BIN        自测时注入 mock gh
#==========================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GH="${GH_BIN:-gh}"

if [ "${1:-}" = "--selftest" ]; then
    TMP="$(mktemp -d)"
    trap 'rm -rf "$TMP"' EXIT
    LOG="$TMP/gh.log"
    MOCK="$TMP/mock-gh"
    cat > "$MOCK" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$MOCK_GH_LOG"
case "$1 $2" in
  "release list")
    printf '%s\n' fnos-ai-733-r10 fnos-ai-733-r11 fnos-dc-a588-r12 fnos-ai-733-latest v1.0
    ;;
  "release view")
    [ "${MOCK_HAS_LATEST:-1}" = "1" ]
    ;;
  "release delete"|"release create")
    exit 0
    ;;
  *)
    exit 0
    ;;
esac
EOF
    chmod +x "$MOCK"
    LABEL="$(python3 "$ROOT/common/board.py" get ai-733 base.label)"
    mkdir -p "$TMP/out/ai-733"
    echo fakeimage > "$TMP/out/ai-733/fnos_Mainland-PE_arm_12_${LABEL}.img.xz"
    echo "0123456789abcdef  fnos_Mainland-PE_arm_12_${LABEL}.img.xz" > "$TMP/out/ai-733/SHA256SUMS"
    echo '{}' > "$TMP/out/ai-733/image-manifest.json"

    run_mock() {
        : > "$LOG"
        GH_BIN="$MOCK" MOCK_GH_LOG="$LOG" OUT_ROOT="$TMP/out" BASE_TAG="latest" \
        GH_TOKEN="dummy" GITHUB_SHA="deadbeef" GITHUB_RUN_NUMBER="99" GITHUB_RUN_ID="12345" \
        GITHUB_SERVER_URL="https://github.com" GITHUB_REPOSITORY="linyueweia/lyw-fn" \
        MOCK_HAS_LATEST="$1" bash "$ROOT/common/publish-release.sh" ai-733
    }

    fail=0
    check() { if ! eval "$1"; then echo "  ✗ 自测失败: $2"; fail=1; else echo "  ✓ $2"; fi; }

    run_mock 1
    check "grep -q 'release delete fnos-ai-733-r10 --yes --cleanup-tag' '$LOG'" "清理历史 r10"
    check "grep -q 'release delete fnos-ai-733-r11 --yes --cleanup-tag' '$LOG'" "清理历史 r11"
    check "! grep -q 'fnos-dc-a588' '$LOG'" "不碰其他板的 release"
    check "grep -q 'release delete fnos-ai-733-latest --yes --cleanup-tag' '$LOG'" "同名滚动 release 先删后建"
    check "grep -q 'release create fnos-ai-733-latest --latest=false' '$LOG'" "滚动 tag 创建且不抢 Latest 标记"
    check "grep -q 'fnos_Mainland-PE_arm_12_${LABEL}.img.xz' '$LOG'" "上传 .img.xz 资产"
    check "grep -q 'SHA256SUMS' '$LOG' && grep -q 'image-manifest.json' '$LOG'" "上传校验与清单"
    check "grep -q 'deadbeef' '$TMP/out/ai-733/RELEASE-NOTES.md'" "notes 记录 commit"
    check "grep -q 'run \\[#99\\]' '$TMP/out/ai-733/RELEASE-NOTES.md'" "notes 记录 run 链接"
    check "grep -q '0123456789abcdef' '$TMP/out/ai-733/RELEASE-NOTES.md'" "notes 带校验和"

    run_mock 0
    check "! grep -q 'release delete fnos-ai-733-latest' '$LOG'" "首次发布不删不存在的 rolling release"
    check "grep -q 'release create fnos-ai-733-latest' '$LOG'" "首次发布正常创建"

    if [ "$fail" = 0 ]; then echo "✓ publish-release 自测通过"; exit 0; fi
    exit 1
fi

BOARD="${1:-}"
if [ -z "$BOARD" ]; then
    echo "用法: $0 <board>" >&2
    exit 2
fi
if [ -z "${GH_TOKEN:-}" ]; then
    echo "✗ 需要 GH_TOKEN" >&2
    exit 2
fi

OUT_ROOT="${OUT_ROOT:-$ROOT/out}"
OUT="$OUT_ROOT/$BOARD"
BASE_TAG="${BASE_TAG:-latest}"

shopt -s nullglob
IMGS=("$OUT"/*.img.xz)
if [ "${#IMGS[@]}" -ne 1 ]; then
    echo "✗ $OUT 下应恰好有 1 个 *.img.xz，实际 ${#IMGS[@]} 个" >&2
    exit 1
fi
IMG="${IMGS[0]}"
MANIFEST="$OUT/image-manifest.json"
SUMS="$OUT/SHA256SUMS"
for f in "$IMG" "$MANIFEST" "$SUMS"; do
    [ -f "$f" ] || { echo "✗ 缺少发布资产: $f" >&2; exit 1; }
done

NAME="$(python3 "$ROOT/common/board.py" get "$BOARD" name)"
LABELNAME="$(python3 "$ROOT/common/board.py" get "$BOARD" base.label)"
TAG="fnos-${BOARD}-latest"
TITLE="${LABELNAME}（${BOARD}）· 最新固件"
NOTES="$OUT/RELEASE-NOTES.md"

{
    echo "板 · ${NAME}（\`${BOARD}\`）"
    echo
    echo "- 固件: \`$(basename "$IMG")\`"
    echo "- 基镜像 tag: \`${BASE_TAG}\`"
    echo "- 产物 commit: \`${GITHUB_SHA:-local}\`"
    echo "- 产物来源: run [#${GITHUB_RUN_NUMBER:-0}](${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-linyueweia/lyw-fn}/actions/runs/${GITHUB_RUN_ID:-0})"
    echo "- 更新时间: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "- 发布方式: 滚动覆盖（本 tag 每次构建整体替换，只保留最新一份固件）"
    echo
    echo "## 校验"
    echo '```'
    cat "$SUMS"
    echo '```'
    echo
    echo "## 这个固件是什么"
    echo "官方基镜像 + 三件替换（u-boot 载荷 / 板级 DTS+DTB / 引导 env）。"
    echo "rootfs、内核、包源、OTA 通道全部是官方的。装配细节见 \`boards/${BOARD}/docs/README.md\`。"
    echo
    echo "## 实机验收"
    echo "- 串口 \`console=ttyS2,1500000\`"
    echo "- 首启检查项见该板 \`docs/\` 下的验收单"
} > "$NOTES"

# 1) 清理本板历史 fnos-<board>-r<N> release/tag（旧积压一次性清空）
while IFS= read -r old; do
    [ -n "$old" ] || continue
    echo "  清理旧 release: $old"
    "$GH" release delete "$old" --yes --cleanup-tag >/dev/null 2>&1 || \
        echo "  ⚠ 清理失败（继续）: $old" >&2
done < <("$GH" release list --limit 1000 --json tagName --jq '.[].tagName' 2>/dev/null \
         | grep -E "^fnos-${BOARD}-r[0-9]+$" || true)

# 2) 同名滚动 release 先整体删除再重建：资产全量替换，避免旧 label 文件残留
if "$GH" release view "$TAG" >/dev/null 2>&1; then
    echo "  替换滚动 release: $TAG"
    "$GH" release delete "$TAG" --yes --cleanup-tag >/dev/null
fi
"$GH" release create "$TAG" \
    --latest=false \
    --title "$TITLE" \
    --notes-file "$NOTES" \
    "$IMG" "$SUMS" "$MANIFEST"
echo "✓ 已滚动发布 $TAG（只保留最新固件）"
