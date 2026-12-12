#!/bin/bash
#==========================================================================
# common/led-blink.sh —— 让面板灯真的闪（唯一实现）
#
# 为什么需要它（2026-12-12 AI733 实机反馈：绿灯常亮不闪）：
#   DTB 里写了 `linux,default-trigger = "timer"`，dts-gate 也判它是对的 —— 但灯就是不闪。
#   原因不在 DTB 写错，而在 **timer 触发器的 delay 没有 DT 绑定**：
#   内核注册 LED 时 `blink_delay_on / blink_delay_off` 都是 0，而 0/0 的语义是
#   「常亮」（led_blink_set：两个都 0 就当作 solid-on）。于是：
#
#       写了 timer  → 触发器生效 → delay 0/0 → 常亮。
#       什么都不写  → default-state 缺省 → 灭。
#
#   两个都不是"闪"。要闪只能在用户态写 delay_on/delay_off —— 这是 timer 触发器的
#   设计如此，不是本板特例（dc-a588 用 heartbeat 就绕开了这事，heartbeat 无参）。
#
# 板级差异全部来自 /boot/board.json 的 led[]：name / sysfs / trigger / delay_on / delay_off。
#   契约里不含任何板名，脚本也不含；换板只改 board.json。
#
# 判据（为什么这个脚本自己就断言）：
#   写进 sysfs 不等于生效 —— 触发器名写错会被 EINVAL 挡回，但写进去之后被别的服务
#   覆盖、或 delay 被截断，都只有**回读**能看出来。所以写完必须回读 active trigger
#   与 delay_on/off，不符就退 1（systemd 记为 failed，`systemctl --failed` 里能看到）。
#   灯不闪这件事在截图上"看起来正常"，只能靠脚本自己留下 nonzero。
#
# 兜底链：timer（亮/灭可调）→ heartbeat（无参，内核自己跳）→ 失败并报错。
#   heartbeat 只在没有 timer 的极简内核上才会用到；空载时它跳得慢，但**会跳**。
#==========================================================================
set -u

BOARD_JSON="${BOARD_JSON:-/boot/board.json}"
LEDS_ROOT="${LEDS_ROOT:-/sys/class/leds}"
TAG="fnos-led-blink"

log() { echo "$TAG: $*" >&2; }

if [ ! -f "$BOARD_JSON" ]; then
    log "缺 $BOARD_JSON —— 本单元只对声明了 led[] 的板生效，跳过"
    exit 0
fi

# 从 board.json 取 led[]：sysfs<TAB>trigger<TAB>delay_on<TAB>delay_off
SPEC="$(python3 - "$BOARD_JSON" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit(0)
for it in d.get("led") or []:
    if not isinstance(it, dict) or not it.get("sysfs"):
        continue
    print("%s\t%s\t%s\t%s" % (
        it["sysfs"],
        it.get("trigger") or "timer",
        it.get("delay_on") or "",
        it.get("delay_off") or "",
    ))
PY
)" || exit 1

if [ -z "$SPEC" ]; then
    log "board.json 没有 led[] —— 无事可做"
    exit 0
fi

RC=0

# 读 sysfs 里方括号标出的「当前生效触发器」
active_trigger() {
    sed -n 's/.*\[\([a-z_-]*\)\].*/\1/p' "$1/trigger" 2>/dev/null | head -1
}

apply_one() {   # apply_one <sysfs> <trigger> <on> <off>
    local name="$1" trig="$2" on="$3" off="$4" dir="$LEDS_ROOT/$1"

    if [ ! -d "$dir" ]; then
        log "✗ $name: $dir 不存在（LED 没被注册：DTB 的 gpio-leds 没探到，或 label 改了名）"
        return 1
    fi

    # 触发器清单里有没有我要的那个（写不存在的名字是 EINVAL，值得先看清有什么）
    local avail; avail="$(tr ' ' '\n' < "$dir/trigger" 2>/dev/null | tr -d '[]' | paste -sd' ' -)"
    if ! printf '%s\n' $avail | grep -qx "$trig"; then
        log "· $name: 内核没有 $trig 触发器（可用: $avail）→ 退 heartbeat"
        if printf '%s\n' $avail | grep -qx heartbeat; then
            trig=heartbeat
        else
            log "✗ $name: 连 heartbeat 都没有（内核没编 LEDS_TRIGGER_*）—— 只能自驱或放弃"
            return 1
        fi
    fi

    echo "$trig" > "$dir/trigger" 2>/dev/null || { log "✗ $name: 写 trigger=$trig 失败"; return 1; }
    if [ "$trig" = timer ] && [ -n "$on" ] && [ -n "$off" ]; then
        echo "$on"  > "$dir/delay_on"  2>/dev/null || true
        echo "$off" > "$dir/delay_off" 2>/dev/null || true
    fi

    # 回读：写进去 ≠ 生效（0/0 的 timer 会显示 timer 但灯是常亮）
    local got; got="$(active_trigger "$dir")"
    if [ "$got" != "$trig" ]; then
        log "✗ $name: 回读 trigger=$got（期望 $trig）—— 被别的服务覆盖或写入没生效"
        return 1
    fi
    if [ "$trig" = timer ]; then
        local g_on g_off
        g_on="$(cat "$dir/delay_on" 2>/dev/null || echo '?')"
        g_off="$(cat "$dir/delay_off" 2>/dev/null || echo '?')"
        if [ "$g_on" = 0 ] || [ "$g_off" = 0 ]; then
            log "✗ $name: timer 生效但 delay=${g_on:-?}/${g_off:-?} —— 0 就是常亮，灯不会闪"
            return 1
        fi
        log "✓ $name: trigger=timer delay_on=$g_on delay_off=$g_off（会闪）"
    else
        log "✓ $name: trigger=$got（heartbeat 自带节奏，无需 delay）"
    fi
    return 0
}

# 最多试 3 轮、每轮间隔 1s：开机后可能还有别的服务（飞牛自己的灯控 / udev 规则）
# 在写同一个节点。写完回读不符就再来一次，最后仍不符才判失败。
while IFS=$'\t' read -r name trig on off; do
    [ -z "$name" ] && continue
    ok=1
    for attempt in 1 2 3; do
        if apply_one "$name" "$trig" "$on" "$off"; then ok=0; break; fi
        [ "$attempt" = 3 ] && break
        sleep 1
    done
    [ "$ok" = 1 ] && RC=1
done <<< "$SPEC"

exit "$RC"
