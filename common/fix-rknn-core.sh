#!/bin/bash
#==========================================================================
# common/fix-rknn-core.sh —— 把 rknnlite 的默认 core_mask 钉成板级值（唯一实现）
#
# 为什么需要它（两块板都踩过，根因同一个）：
#   rknnlite 上游默认 `core_mask = NPU_CORE_AUTO`，源码注释原文
#   "NPU_CORE_AUTO = 0  # default, run on NPU core randomly."
#   驱动据此**随机挑核**。而 RK3588 的 NPU 三核在 DTB 里有两种形态：
#     · 三核聚合进主节点（reg 三段 pc/cna/core + 三个中断）→ 三核都能用，钉 ALL
#     · 只启用 core0（分核节点 disabled）→ 只能钉 CORE_0
#   挑错核的现场表现不是报错，而是**静默超时**：core1/2 的完成中断永不触发，
#   每次等满 142s → RKNPU job timeout → soft reset 死循环，
#   trim.txt2vec / trim.img2vec 卡在 rknpu_submit_ioctl（连 systemctl stop 都停不掉）。
#   实测（H88K 2026-10-28）：CORE_0 only 10/10 成功 5.6s 零超时；AUTO 必现 timeout。
#   实测（H88K/DC-A588 三核全开）：ALL 9.41 inf/s vs CORE_0 7.32 inf/s。
#
# 为什么由脚本改而不是改 DTB：
#   用户态 ai-runtime 装在 /vol1/@appcenter（**首启才下载**），构建期改不到库文件，
#   只能首启后 oneshot 修。DTB 一个字节不动 —— 完全跟随官方件的核配置。
#
# 板级差异只有一个字段：/boot/board.json 的 npu[0].core_mask = "all" | "core0"。
#   （放在 board.json 而不是脚本里，是为了让「同一逻辑一份实现」+「板级事实一处声明」；
#     反例就是合并前 dc-a588 与 h88k 各存一份 75 行、逐字相同的脚本，注释还互相矛盾。）
#
# 幂等：已改过则跳过；应用更新把库覆盖回来时，每次开机自动修回。
# 安全：/vol1 由 trim_init.service 挂载，本单元 After=trim_init.service；
#       万一还没挂**立刻退出不等待** —— 库默认值晚一轮开机修也不影响功能，
#       但绝不能让本单元轮询堵住启动链（第一版 90 秒轮询把 ai_manager 一起堵了）。
#==========================================================================
set -u

BOARD_JSON="/boot/board.json"
APPDIRS="/vol1/@appcenter"
TAG="fnos-fix-rknn-core"

# ── 从 board.json 取本板该钉哪个核 ─────────────────────────────────────
WANT="all"
if [ -f "$BOARD_JSON" ]; then
    M="$(python3 - "$BOARD_JSON" <<'PY' 2>/dev/null
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding='utf-8'))
except Exception:
    sys.exit(0)
npu = d.get('npu') or []
if isinstance(npu, list) and npu:
    print((npu[0] or {}).get('core_mask', ''))
elif isinstance(npu, dict):
    print(npu.get('core_mask', ''))
PY
)"
    [ -n "${M:-}" ] && WANT="$M"
fi

case "$WANT" in
    all)   TARGET="NPU_CORE_ALL";  WHY="三核聚合形态（主节点 reg 三段 + 三中断）" ;;
    core0) TARGET="NPU_CORE_0";    WHY="只启用 core0（分核节点 disabled）" ;;
    *)     echo "✗ board.json npu.core_mask=${WANT} 不认识（只接受 all / core0）" >&2; exit 1 ;;
esac

# ── 等存储池就位（不轮询，挂不上就下一轮开机再修）─────────────────────
mountpoint -q /vol1 || exit 0
[ -d "$APPDIRS" ] || exit 0

changed=0
for PY in "$APPDIRS"/trim.ai-runtime-rk35*/penv/lib/python*/site-packages/rknnlite/api/rknn_lite.py; do
    [ -f "$PY" ] || continue
    # 已经是目标值 → 幂等跳过
    grep -q "core_mask=${TARGET}):" "$PY" && continue
    if grep -qE 'core_mask=NPU_CORE_(AUTO|0|1|2|ALL)\):' "$PY"; then
        OLD="$(grep -oE 'core_mask=NPU_CORE_[A-Z0-9]+\):' "$PY" | head -1)"
        cp -a "$PY" "${PY}.bak-$(date +%Y%m%d-%H%M%S)" 2>/dev/null
        sed -i -E "s/core_mask=NPU_CORE_[A-Z0-9]+\):/core_mask=${TARGET}):/" "$PY"
        logger -t "$TAG" "patched ${OLD%):} -> ${TARGET} ($WHY): $PY"
        changed=1
    fi
done

if [ "$changed" = 1 ]; then
    logger -t "$TAG" "restarting ai_manager to pick up new default core_mask=${TARGET}"
    systemctl try-restart ai_manager 2>/dev/null || true
fi
exit 0
