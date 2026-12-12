#!/usr/bin/env bash
#==========================================================================
# common/fetch-base.sh —— 取飞牛官方通用基镜像（fnnas-base-images 产线发布件）
#
# 为什么单独成文件：四个板仓各自内联了 30 行「取 tag → 下 gz → 校 gz →
# 解压 → 校 raw」的 curl/gunzip 逻辑，其中两份只校了 gz、没校 raw，
# 而 raw 才是真正被改写的输入。这里一次做完两道校验。
#
# 用法：
#   bash common/fetch-base.sh --out base.img [--tag latest|v1.1.0] [--asset NAME]
#                             [--repo linyueweia/fnnas-base-images]
# 环境：
#   GITHUB_TOKEN 可选（私有仓/限流时用）；CI 里由 github.token 提供
#==========================================================================
set -euo pipefail

OUT=""; TAG="latest"; ASSET="fnnas-official-arm64-image_rockchip.img.gz"
REPO="linyueweia/fnnas-base-images"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --out) OUT="$2"; shift 2 ;;
        --tag) TAG="$2"; shift 2 ;;
        --asset) ASSET="$2"; shift 2 ;;
        --repo) REPO="$2"; shift 2 ;;
        *) echo "未知参数 $1" >&2; exit 2 ;;
    esac
done
[[ -n "$OUT" ]] || { echo "用法: fetch-base.sh --out base.img [--tag latest]" >&2; exit 2; }
fail() { echo "✗ $*" >&2; exit 1; }

AUTH=()
[[ -n "${GITHUB_TOKEN:-}" ]] && AUTH=(-H "Authorization: Bearer $GITHUB_TOKEN")

if [[ "$TAG" == "latest" ]]; then
    # 自适应最新正式版：排除 src-* 源档 / draft / prerelease —— 源档是「未去设备绑定」
    # 的母本，拿它当基镜像会把设备绑定一起带回来（T6 的 fdtfile 还在里面）
    TAG="$(curl -sf "${AUTH[@]}" "https://api.github.com/repos/$REPO/releases" | python3 -c '
import json, sys
d = json.load(sys.stdin)
for r in d:
    t = r.get("tag_name", "")
    if r.get("draft") or r.get("prerelease") or t.startswith("src-"):
        continue
    print(t); break
' || true)"
    [[ -n "$TAG" ]] || fail "拿不到 $REPO 的最新基镜像 tag"
fi
echo "  基镜像 tag = $TAG（$REPO）"

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
BASE_URL="https://github.com/$REPO/releases/download/$TAG"
curl -fL --retry 3 "${AUTH[@]}" -o "$TMP/$ASSET" "$BASE_URL/$ASSET" || fail "下载基镜像失败"
curl -fL --retry 3 "${AUTH[@]}" -o "$TMP/SHA256SUMS" "$BASE_URL/SHA256SUMS" || fail "下载 SHA256SUMS 失败"
gzip -t "$TMP/$ASSET" || fail "基镜像 gz 损坏"
grep " $ASSET\$" "$TMP/SHA256SUMS" | (cd "$TMP" && sha256sum -c -) >/dev/null \
    || fail "基镜像 gz 与 SHA256SUMS 不符"

RAW="$(basename "$ASSET" .gz)"
gunzip -c "$TMP/$ASSET" > "$TMP/$RAW" || fail "解压失败"
if grep -q " $RAW\$" "$TMP/SHA256SUMS"; then
    grep " $RAW\$" "$TMP/SHA256SUMS" | (cd "$TMP" && sha256sum -c -) >/dev/null \
        || fail "解压后的 raw 与 SHA256SUMS 不符（gzip 通过但内容不对，说明发布件被换过）"
    echo "  ✓ gz + raw 双校验通过"
else
    echo "  ⚠ SHA256SUMS 未含 raw 行，只校验了 gz"
fi
mkdir -p "$(dirname "$OUT")"
mv -f "$TMP/$RAW" "$OUT"
parted -s "$OUT" unit s print >/dev/null 2>&1 || echo "  ⚠ parted 读不出分区表（GPT 可能异常，交给 gpt-fix 判）"
echo "  ✓ 基镜像就位: $OUT ($(stat -c%s "$OUT") B)"
