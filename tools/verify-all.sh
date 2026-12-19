#!/usr/bin/env bash
#==========================================================================
# tools/verify-all.sh —— 离线全仓自检（不需要 root、不需要内核树、不联网）
#
# 只跑「能在任何机器上跑」的判据；DTB 编译与镜像装配需要 Linux + root，
# 由 CI 与实机验收覆盖。这里全绿不代表镜像一定能起，代表**契约与判据本身**没走样。
#==========================================================================
set -uo pipefail
cd "$(dirname "$0")/.." || exit 2

FAIL=0
run() {
    local name="$1"; shift
    printf '\n== %s\n' "$name"
    if "$@" >/tmp/fn-verify.log 2>&1; then
        tail -2 /tmp/fn-verify.log | sed 's/^/   /'
    else
        echo "   ✗ 失败：$name"; sed 's/^/   /' /tmp/fn-verify.log | tail -20; FAIL=1
    fi
}

run "新板脚手架自测"              python3 tools/new-board.py --selftest
run "标准适配流程判据自测"        python3 tools/flow-lint.py --selftest
run "标准适配流程合规（全板）"    python3 tools/flow-lint.py
run "契约 schema 负例自测"        python3 common/board.py selftest
run "契约（全部板）"              python3 common/board.py verify-all
# 框架判据：五块板必须是同一副骨架 —— 这个仓的目的不是"合到一起"，而是"固化成骨架"
run "标准板骨架判据自测"          python3 tools/framework-lint.py --selftest
run "标准板骨架（七板一致）"      python3 tools/framework-lint.py
run "自建 U-Boot 配置判据自测"    python3 tools/uboot-lint.py --selftest
run "自建 U-Boot 配置门禁"        python3 tools/uboot-lint.py
run "生成物一致性"                python3 tools/genboard.py --check
run "全仓契约门禁"                python3 tools/contract-gate.py
run "契约门禁负例自测"            python3 tools/contract-gate.py --selftest
run "分片策划负例自测"            python3 tools/plan-boards.py --selftest
run "编排推演负例自测"            python3 tools/workflow-plan-lint.py --selftest
run "生成版 vs 权威版一致性"      python3 tools/workflow-plan-lint.py --parity
run "编排推演（全工作流）"        python3 tools/workflow-plan-lint.py
run "文档相对链接"                python3 tools/link-audit.py
# 文档里点名的仓内文件必须真的在：整合时最典型的漏搬法就是「文件清单对得上、
# 文档还指着旧路径」——人靠文档用仓，文档指错就是仓错
run "文档点名件判据自测"          python3 tools/doc-path-lint.py --selftest
run "文档点名的仓内件在位"        python3 tools/doc-path-lint.py

# 装配件逐个负例自测：判据不能红，就等于没查（每条都有真实事故背书）
run "载荷注入负例自测"            python3 common/payload-inject.py --selftest
run "引导 env 负例自测"           python3 common/env-edit.py --selftest
run "rootfs 操作负例自测"         python3 common/rootfs-ops.py --selftest
run "GPT 修补负例自测"            python3 common/gpt-fix.py --selftest
run "换盘身份负例自测"            python3 common/reuuid-sync.py --selftest
run "DTS 语法门负例自测"          python3 common/dts-lint.py --selftest
run "DTS 源码形态判据自测"        python3 tools/dts-source-lint.py --selftest
run "DTS 源码形态门禁（标准 B）"  python3 tools/dts-source-lint.py
run "DTS 全量覆盖判据自测"        python3 tools/dts-coverage.py --selftest
run "DTS 全量覆盖门禁（标准 B）"  python3 tools/dts-coverage.py
run "镜像门禁负例自测"            bash common/image-gate.sh --selftest
run "NPU 钉核判据负例自测"        python3 common/rknn-core-gate.py --selftest
run "root 入口提权判据自测"        python3 tools/root-entry-lint.py --selftest
run "固件名一致性负例自测"        python3 tools/firmware-name-lint.py --selftest
run "固件名与整合前一致"          python3 tools/firmware-name-lint.py
run "Release 滚动发布负例自测"    bash common/publish-release.sh --selftest
# 注入源的解析只许有 board.py 一份实现：assemble.sh 自己拼 "$BD/$src" 的话，
# 校验侧认仓根共享件、执行侧找不到 —— gate 全绿而构建 FileNotFoundError（run #15/#16）
run "注入源解析只有一份实现"      bash -c '! grep -q -- "--spec \"\$BD/" common/assemble.sh && grep -q "resolve-src" common/assemble.sh'
run "提权行为自证（真跑一次 sudo）"  bash common/lib/need-root.sh
run "root 入口都自备提权"          python3 tools/root-entry-lint.py
run "引导契约反查负例自测"        bash common/p1-contract.sh --selftest

# 仓内静态材料（通用五类）：所有板共用一份判据
# 自测先跑：④「放行契约声明件」写反成「永远放行」在真仓上也是绿的（真仓本就没有多余大件）
run "仓内静态材料判据自测"        bash common/repo-static.sh --selftest
run "仓内静态材料门禁"            bash common/repo-static.sh

# 板级特有静态判据（契约 [gates].repo 声明的才跑）
printf '\n== 板级静态判据（[gates].repo）\n'
for b in $(python3 common/board.py boards); do
    for g in $(python3 common/board.py list "$b" gates.repo); do
        if bash "boards/$b/$g"; then :; else echo "   ✗ $b/$g"; FAIL=1; fi
    done
done

# board.json：静态件逐板核对（有 board_json 的板才查）
printf '\n== board.json 判据（仓内静态件）\n'
if python3 common/board-json-check.py --selftest; then :; else echo "   ✗ 自测不过（判据本身有问题）"; FAIL=1; fi
for b in $(python3 common/board.py boards); do
    f="$(python3 common/board.py get "$b" board_json.file)"
    [ -n "$f" ] || continue
    if python3 common/board-json-check.py "boards/$b/$f" "$b"; then :; else echo "   ✗ $b"; FAIL=1; fi
done

# LED 触发器模块：飞牛 led-set 不加载模块、也没有 ordering，这两件由构建期按
# board.json 的 trigger 生成。生成器自测不过 = 所有用模块触发器的板都会静默不闪。
printf '\n== LED 触发器模块生成器（common/ledconf.py）\n'
if python3 common/ledconf.py --selftest; then :; else echo "   ✗ 自测不过"; FAIL=1; fi

# LED 适配：DTB 里明明有 GPIO 灯、board.json 却没声明 —— 以前是静默跳过（rc=0），
# 于是 K1/T68M 一路绿到底，灯按 DTB 初态亮着，看起来像适配好了。
# 判据只在 common/led-gate.py 一处，镜像侧由 image-gate 用**产出的 DTB** 交叉验证。
printf '\n== LED 适配判据（common/led-gate.py）\n'
if python3 common/led-gate.py --selftest; then :; else echo "   ✗ 自测不过"; FAIL=1; fi

printf '\n== Python / shell 语法\n'
if python3 - <<'PY'
import ast, glob, sys
bad = 0
for p in glob.glob('common/*.py') + glob.glob('tools/*.py') + glob.glob('boards/*/gates/*.py'):
    try:
        ast.parse(open(p, encoding='utf-8').read(), p)
    except SyntaxError as e:
        print(f"✗ {p}: {e}"); bad = 1
sys.exit(bad)
PY
then :; else echo "   ✗ Python 语法"; FAIL=1; fi
if bash -n common/*.sh boards/*/hooks/*.sh boards/*/gates/*.sh tools/verify-all.sh 2>/tmp/fn-sh.log; then
    echo "   ✓ shell 语法"
else
    echo "   ✗ shell 语法"; cat /tmp/fn-sh.log | head -10; FAIL=1
fi

echo
if [ "$FAIL" = 0 ]; then
    echo "✅ 离线自检全绿（契约 / 生成物 / 门禁自测 / 编排 / 文档 / 语法）"
else
    echo "❌ 离线自检有失败项 —— 逐条见上"
fi
exit "$FAIL"
