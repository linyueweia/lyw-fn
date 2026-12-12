#!/usr/bin/env bash
#==========================================================================
# common/lib/need-root.sh —— 需要 root 的脚本统一入口（被 source，不单独执行）
#
# 用法：脚本在**解析完参数、且已处理 --selftest 之后**调用一次：
#     source "$ROOT/common/lib/need-root.sh"
#     need_root "$@"
#
# 为什么不让调用方写 `sudo bash xxx.sh`：
#   · 调用点不止一个（CI 工作流、本地、别的脚本），忘一处就是一次红灯，
#     而且红在「losetup: Permission denied」这种和本意无关的地方；
#   · sudo 会重置环境变量（lyw-os 曾踩：env_keep 被 env_reset 抹掉，
#     门禁读到空 BOARD_ID 就按设计拒跑，看起来像门禁坏了）。
# 为什么不用 `sudo -E`：
#   -E 依赖 sudoers 的 env_keep，CI 与本地策略不一致 —— 本机能跑、换台机器红。
# 这里只做一件事：以 root 身份把自己**原样重启一遍**（参数一个不改），
# 所以不需要传递任何环境变量。EUID 已是 0 时直接返回，不会套娃。
#==========================================================================

need_root() {
    # 已经是 root：什么都不做（幂等，可重复调用）
    [[ "${EUID:-$(id -u)}" -eq 0 ]] && return 0

    # 先确认这台机器**真的能**做这件事，再谈提权。
    # 反面教材就在本机：Windows 11 带一个 sudo.exe，`command -v sudo` 能查到，
    # 执行后打印「已在此计算机上禁用 Sudo」并返回 0 —— exec 之后脚本看起来
    # 「成功结束」，实际一步没做。跳过被当成通过，比直接失败更坏。
    if ! command -v losetup >/dev/null 2>&1; then
        echo "✗ 本机没有 losetup —— 这一步（挂载镜像分区）只能在 Linux 上跑" >&2
        echo "  当前宿主: $(uname -s 2>/dev/null || echo unknown)" >&2
        exit 2
    fi

    if ! command -v sudo >/dev/null 2>&1; then
        echo "✗ 这一步需要 root（losetup / mount 只有 root 能做），但本机没有 sudo" >&2
        echo "  修法：以 root 身份重跑，或先装 sudo 并给当前用户放行" >&2
        exit 2
    fi

    # 显式 bash：不依赖脚本的可执行位（git 在部分文件系统上会丢 +x）
    # readlink -f：sudo 不换 cwd，但 $0 可能是相对路径，重启后要能再找到自己
    #
    # --preserve-env=GITHUB_TOKEN：sudo 默认 env_reset，会把 token 抹掉。而装配
    # 走「没有 --base 就自己 fetch-base」那条路时，拉私有 Release 需要它；
    # 抹掉后表现为 404，看着像「基镜像没了」。这里只保留这一个变量：
    # 用 list 而不是 -E —— -E 保留全部变量，等于把调用方的整个环境带进来，
    # 出了事根本分不清哪来的。变量不存在时 sudo 会忽略，不报错。
    local -a CARGO=(sudo --)
    if [[ -n "${GITHUB_TOKEN:-}" ]]; then
        CARGO+=(--preserve-env=GITHUB_TOKEN)
    fi

    exec "${CARGO[@]}" bash "$(readlink -f "$0")" "$@"
}

#==========================================================================
# ── 自测：证明「提权真的发生」而不是「代码里写了提权」────────────────────
#
# 为什么要能自证：本机（Windows）永远跑不到这一行，CI 上也没人肉眼看过。
# 「代码里有 need_root」和「need_root 真的把 uid 变成 0」是两件事，
# 前者绿、后者红的情况，正是 2026-12-12 run #7 那类事故的形态。
#
# 3 例：参数原样传递（含空格） / uid 真的变 0 / 去掉提权后必须判红。
# 没有免密 sudo（本机）或没有 losetup 时**记账跳过**，不冒充通过。
#==========================================================================
selftest() {
    local T; T="$(mktemp -d)" || return 1
    local ok=0 bad=0
    local LIB out
    LIB="$(readlink -f "${BASH_SOURCE[0]}")"

    # 探针脚本：库路径**内联写死**，不能作为参数传 —— need_root 会 exec 自己，
    # 重启后 $@ 只剩业务参数；若库路径占着 $1，重启后就变成 `source alpha`。
    # （本条自测第一版就是这么错的：本机跳过看不到，CI 一跑立刻炸 —— 又一次
    #  「跑不到的路径等于不存在」，只是这次坐在判据自己身上。）
    # 未加引号的 heredoc：$LIB 展开成绝对路径，\$@ / \$* 保持字面量。
    cat >"$T/probe.sh" <<EOS
#!/usr/bin/env bash
set -euo pipefail
source "$LIB"
need_root "\$@"
printf 'UID=%s ARGS=%s\n' "\$(id -u)" "\$*"
EOS

    if ! command -v losetup >/dev/null 2>&1; then
        echo "  ⓘ 跳过 3 例：本机没有 losetup（不是 Linux 宿主）—— 提权行为无法自证"
        rm -rf "$T" 2>/dev/null || python3 -c 'import shutil,sys;shutil.rmtree(sys.argv[1])' "$T"
        echo
        echo "ⓘ need-root 自测：跳过 3 例，通过 0 例（跳过≠通过）"
        return 0
    fi
    if [[ "${EUID:-$(id -u)}" -ne 0 ]] && ! sudo -n true 2>/dev/null; then
        echo "  ⓘ 跳过 3 例：本机没有免密 sudo（会卡在密码提示）—— 提权行为无法自证"
        rm -rf "$T" 2>/dev/null || python3 -c 'import shutil,sys;shutil.rmtree(sys.argv[1])' "$T"
        echo
        echo "ⓘ need-root 自测：跳过 3 例，通过 0 例（跳过≠通过）"
        return 0
    fi

    # ① 参数原样传递：带空格的参数不能被拆开（拆了就是「板名丢了」那类静默错）
    out="$(bash "$T/probe.sh" alpha "b c" 2>&1)" || true
    if [[ "$out" == *"ARGS=alpha b c"* ]]; then
        echo "  ✓ 提权后参数原样传递（含空格）"; ok=$((ok+1))
    else
        echo "  ✗ 参数在提权过程中被改动：$out"; bad=$((bad+1))
    fi

    # ② uid 真的变成 0
    if [[ "$out" == "UID=0 ARGS="* ]]; then
        echo "  ✓ 提权后 uid 真的是 0"; ok=$((ok+1))
    else
        echo "  ✗ 提权后 uid 不是 0：$out"; bad=$((bad+1))
    fi

    # ③ 比较器本身必须会红：把 need_root 调用删掉，uid 就不该是 0
    sed 's/^need_root /: need_root /' "$T/probe.sh" >"$T/probe2.sh"
    out="$(bash "$T/probe2.sh" alpha 2>&1)" || true
    if [[ "$out" != "UID=0 ARGS="* ]]; then
        echo "  ✓ 不提权时 uid 不是 0（证明确实是 need_root 起的作用）"; ok=$((ok+1))
    else
        echo "  ✗ 去掉 need_root 后仍是 root —— 说明测试环境本身就是 root，判据没意义"; bad=$((bad+1))
    fi

    rm -rf "$T" 2>/dev/null || python3 -c 'import shutil,sys;shutil.rmtree(sys.argv[1])' "$T"
    echo
    if (( bad == 0 )); then
        echo "✅ need-root 自测通过（$ok 例，判据会红）"
        return 0
    fi
    echo "❌ need-root 自测失败：$bad 项"
    return 1
}

# 直接执行本文件 = 跑自测；被 source 时不进（BASH_SOURCE[0] != $0）
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    selftest "$@"
    exit $?
fi
