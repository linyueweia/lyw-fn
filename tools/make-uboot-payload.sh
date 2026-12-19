#!/usr/bin/env bash
# 旧入口兼容（2026-12-20 标准 A）：AI733 不再使用预构建 gzip 载荷。
# 统一从仓内源码构建：bash common/build-uboot.sh <board>
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOARD="${1:-ai-733}"
exec bash "$ROOT/common/build-uboot.sh" "$BOARD"
