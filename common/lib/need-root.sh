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
    local -a CARGO
    mapfile -t CARGO < <(need_root_argv "$(readlink -f "$0")")
    exec "${CARGO[@]}" "$@"
}

# ── 参数拼装单列出来：顺序错（`sudo -- --preserve-env=…` 会把选项当命令）──
# 是本仓真实踩过的错 —— CI 上表现为 `sudo: --preserve-env=GITHUB_TOKEN:
# command not found`，而本机不设 token，那条分支永远走不到。
# 拆成纯函数后，这个顺序可以离线断言（见自测 ④⑤）。
#
# 只保留 GITHUB_TOKEN：装配走「没有 --base 就自己 fetch-base」那条路时，
# 拉私有 Release 需要它；sudo 默认 env_reset 会抹掉，表现为 404，
# 看着像「基镜像没了」。用 list 而不是 -E —— -E 保留全部变量，
# 等于把调用方的整个环境带进来，出了事根本分不清哪来的。
need_root_argv() {   # need_root_argv <脚本绝对路径> → 每行一个 argv 元素
    local self="$1"
    printf '%s\n' sudo
    if [[ -n "${GITHUB_TOKEN:-}" ]]; then
        printf '%s\n' --preserve-env=GITHUB_TOKEN
    fi
    # `--` 必须在所有选项【之后】：它之后的一切都被 sudo 当成命令
    printf '%s\n' -- bash "$self"
}

#==========================================================================
# ── 自测：证明「提权真的发生」而不是「代码里写了提权」────────────────────
#
# 为什么要能自证：本机（Windows）永远跑不到这一行，CI 上也没人肉眼看过。
# 「代码里有 need_root」和「need_root 真的把 uid 变成 0」是两件事，
# 前者绿、后者红的情况，正是 2026-12-12 run #7 那类事故的形态。
#
# 6 例，分两段：
#   ⓐ 参数拼装（④⑤⑥）—— 纯字符串，**任何机器都能跑**。这一段是补上来的：
#      第一版只有「真跑」那 3 例，而本机没有 losetup 时它们全跳过，
#      于是 `sudo -- --preserve-env=…` 这个顺序错在本地完全看不见，
#      到 CI 才以 `sudo: --preserve-env=GITHUB_TOKEN: command not found` 爆出来。
#      能被跳过的判据，必须有一段跳不过的版本兜底。
#   ⓑ 行为自证（①②③）—— 真跑一次提权，需要 Linux + 免密 sudo；缺任一项记账跳过。
#==========================================================================
selftest() {
    local T; T="$(mktemp -d)" || return 1
    local ok=0 bad=0
    local LIB out
    LIB="$(readlink -f "${BASH_SOURCE[0]}")"

    # ── ⓐ 参数拼装（离线，跳不过）────────────────────────────────────────
    local -a A
    mapfile -t A < <(GITHUB_TOKEN= need_root_argv /x/y.sh)
    if [[ "${A[*]}" == "sudo -- bash /x/y.sh" ]]; then
        echo "  ✓ 无 token：sudo -- bash <self>（4 段）"; ok=$((ok+1))
    else
        echo "  ✗ 无 token 时拼装不对：${A[*]}"; bad=$((bad+1))
    fi

    mapfile -t A < <(GITHUB_TOKEN=t need_root_argv /x/y.sh)
    if [[ "${A[*]}" == "sudo --preserve-env=GITHUB_TOKEN -- bash /x/y.sh" ]]; then
        echo "  ✓ 有 token：选项在 -- 【之前】"; ok=$((ok+1))
    else
        echo "  ✗ 有 token 时拼装不对（选项跑到 -- 后面就会变成命令找不到）：${A[*]}"; bad=$((bad+1))
    fi

    # 结构断言：`--` 之后不允许再出现选项 —— 这是 run #10 那条报错的形态
    local i pos=-1 tail_has_opt=0
    for i in "${!A[@]}"; do
        if [[ "${A[$i]}" == "--" ]]; then pos=$i; break; fi
    done
    if (( pos >= 0 )); then
        for (( i = pos + 1; i < ${#A[@]}; i++ )); do
            [[ "${A[$i]}" == -* ]] && tail_has_opt=1
        done
    fi
    if (( pos >= 0 && tail_has_opt == 0 )); then
        echo "  ✓ -- 之后没有残留选项（sudo -- --opt 会让 sudo 把选项当命令）"; ok=$((ok+1))
    else
        echo "  ✗ -- 缺失或其后仍有选项：${A[*]}"; bad=$((bad+1))
    fi

    # ── ⓑ 行为自证（需要 Linux + 免密 sudo）──────────────────────────────

    # 探针脚本：库路径**内联写死**，不能作为参数传 —— need_root 会 exec 自己，
    # 重启后 $@ 只剩业务参数；若库路径占着 $1，重启后就变成 `source alpha`。
    # （第一版就是这么错的，CI 一跑立刻炸。）
    # 未加引号的 heredoc：$LIB 展开成绝对路径，\$@ / \$* 保持字面量。
    cat >"$T/probe.sh" <<EOS
#!/usr/bin/env bash
set -euo pipefail
source "$LIB"
need_root "\$@"
printf 'UID=%s ARGS=%s\n' "\$(id -u)" "\$*"
EOS

    if ! command -v losetup >/dev/null 2>&1; then
        echo "  ⓘ 行为自证 3 例跳过：本机没有 losetup（不是 Linux 宿主）—— 提权真的发生没法验"
        rm -rf "$T" 2>/dev/null || python3 -c 'import shutil,sys;shutil.rmtree(sys.argv[1])' "$T"
        echo
        if (( bad > 0 )); then
            echo "❌ need-root 自测失败：%d 项（参数拼装就已不成立）" >&2
            echo
            echo "❌ need-root 自测失败：$bad 项"
            return 1
        fi
        echo "ⓘ need-root 自测：参数拼装 $ok 例通过；行为自证 3 例跳过（跳过≠通过）"
        return 0
    fi
    if [[ "${EUID:-$(id -u)}" -ne 0 ]] && ! sudo -n true 2>/dev/null; then
        echo "  ⓘ 行为自证 3 例跳过：本机没有免密 sudo（会卡在密码提示）—— 提权真的发生没法验"
        rm -rf "$T" 2>/dev/null || python3 -c 'import shutil,sys;shutil.rmtree(sys.argv[1])' "$T"
        echo
        if (( bad > 0 )); then
            echo "❌ need-root 自测失败：%d 项（参数拼装就已不成立）" >&2
            echo
            echo "❌ need-root 自测失败：$bad 项"
            return 1
        fi
        echo "ⓘ need-root 自测：参数拼装 $ok 例通过；行为自证 3 例跳过（跳过≠通过）"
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
    #
    #    【2026-12-13 修】当前 EUID 已是 0 时，这一例在物理上无法成立：去掉
    #    need_root 也还是 root，测不出「是不是 need_root 起的作用」。以前这里判红，
    #    于是**任何以 root 直接跑 verify-all 的机器**（NAS 用户很多就是 root 登录）
    #    都会得到一条假红 —— 判据一旦假红，人就学会忽略它，等于自己失效
    #    （docs/pitfalls/01-判据自己失效.md）。正确行为是 skip 并明说，不是判红。
    if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
        echo "  ⓘ 跳过「不提权时 uid≠0」：当前已是 root（跳过≠通过；此项只在非 root 宿主上可验）"
    else
        sed 's/^need_root /: need_root /' "$T/probe.sh" >"$T/probe2.sh"
        out="$(bash "$T/probe2.sh" alpha 2>&1)" || true
        if [[ "$out" != "UID=0 ARGS="* ]]; then
            echo "  ✓ 不提权时 uid 不是 0（证明确实是 need_root 起的作用）"; ok=$((ok+1))
        else
            echo "  ✗ 去掉 need_root 后仍是 root —— 判据失效（非 root 宿主上不该出现）"; bad=$((bad+1))
        fi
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
