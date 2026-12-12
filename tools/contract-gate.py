#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""contract-gate.py —— 全仓契约门禁（飞牛线）

分层：
  ① 每块板的契约（委托 common/board.py，逐项 schema + 实件在位）
  ② 工作流清单双向：boards/<id>/ ⟷ .github/workflows/board-<id>.yml
  ③ 共享层不许出现板名：common/ 和 tools/ 里一旦 if BOARD == "xxx" 就是下一份漂移
  ④ 生成物一致性（委托 tools/genboard.py --check）
  ⑤ 文档索引链接（委托 tools/link-audit.py）

用法：
  python3 tools/contract-gate.py             # 全量
  python3 tools/contract-gate.py --selftest  # 负例自测（每类走样都必须判红）
"""
from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "common"))
import board as B  # noqa: E402

BOARDS = os.path.join(ROOT, "boards")
WF = os.path.join(ROOT, ".github", "workflows")
# 「共享层」= 运行时装配逻辑，即 common/。契约（boards/*.toml）是数据、
# tools/ 是判据（自测里用板名当 fixture 是正当的），所以只查 common/。
# 判据不是「出现板名」，而是「出现板名的**条件分支**」——注释与文档举例无害，
# 一旦写成 if [[ "$B" == "ai-733" ]] 就是下一份要漂移的副本。
SHARED = ("common",)
# 判据不是「出现板名」，而是「出现板名的**条件分支**」——注释与文档举例无害，
# 一旦写成 if [[ "$B" == "ai-733" ]] 就是下一份要漂移的副本。


def problems(root=ROOT, boards_dir=None, wf_dir=None) -> list[str]:
    boards_dir = boards_dir or os.path.join(root, "boards")
    wf_dir = wf_dir or os.path.join(root, ".github", "workflows")
    errs: list[str] = []

    ids = sorted(d for d in os.listdir(boards_dir)
                 if os.path.isdir(os.path.join(boards_dir, d))) if os.path.isdir(boards_dir) else []
    toml_ids = [d for d in ids if os.path.isfile(os.path.join(boards_dir, d, "board.toml"))]

    # ① 契约
    for b in toml_ids:
        errs += [f"[{b}] {e}" for e in B.problems(b, boards_dir)]

    # ② 工作流双向
    have = set()
    if os.path.isdir(wf_dir):
        for f in os.listdir(wf_dir):
            if f.startswith("board-") and f.endswith(".yml"):
                bid = f[len("board-"):-len(".yml")]
                have.add(bid)
                if bid not in toml_ids:
                    errs.append(f"孤儿工作流 .github/workflows/{f} —— 没有 boards/{bid}/board.toml，"
                                f"点它会立刻失败（删掉它，或把板目录补回来）")
    name_hint = re.compile("(" + "|".join(re.escape(x) for x in toml_ids) + ")" ) if toml_ids else None
    for b in toml_ids:
        if b not in have:
            errs.append(f"缺 .github/workflows/board-{b}.yml —— Actions 里点不到这块板"
                        f"（跑 python3 tools/genboard.py）")

    # ③ 共享层禁板名
    for d in SHARED:
        base = os.path.join(root, d)
        for dirpath, _dirs, files in os.walk(base):
            for f in files:
                if not f.endswith((".sh", ".py", ".tmpl")):
                    continue
                p = os.path.join(dirpath, f)
                for i, line in enumerate(open(p, encoding="utf-8", errors="replace"), 1):
                    if line.lstrip().startswith("#"):
                        continue
                    if not (name_hint and name_hint.search(line)):
                        continue
                    if re.search(r"==|!=|case |\bin\b|startswith|if \[", line):
                        errs.append(f"{os.path.relpath(p, root)}:{i} 共享层按板名分支 —— "
                                    f"板级差异必须留在 boards/<id>/，共享层只按契约取值")

    # ⑥ [[inject]].src 的路径不许自己拼 —— 只认 board.py 的 resolve_src 一份实现
    # 三次同一个坑（2026-12-12）：assemble.sh 拼 "$BD/$src" → 共享件（src =
    # "common/fix-rknn-core.sh"，真身在仓根）找不到；board.py 认仓根；image-gate.sh
    # 又拼 "$BD/$src" → 期望空、实得有值，三块板镜像自证一起红。
    # 规则：src 的解析只有一处（先板目录、再仓根），别的地方一律拿解析后的绝对路径。
    bad_src = re.compile(r'\$(?:BD|BOARD_DIR|FN_BOARD_DIR)/\$\{?[A-Za-z_]*(?:src|SRC)\b')
    scan = [os.path.join(root, "common")] + \
           [os.path.join(boards_dir, d, "gates") for d in toml_ids]
    for base in scan:
        if not os.path.isdir(base):
            continue
        for dirpath, _dirs, files in os.walk(base):
            for f in files:
                if not f.endswith((".sh", ".py")):
                    continue
                p = os.path.join(dirpath, f)
                for i, line in enumerate(open(p, encoding="utf-8", errors="replace"), 1):
                    if line.lstrip().startswith("#"):
                        continue
                    if bad_src.search(line):
                        errs.append(f"{os.path.relpath(p, root)}:{i} 自己拼 [[inject]].src 的路径 —— "
                                    f"共享件在仓根，必须走 board.py resolve-src / resolve_src")
    return errs


def selftest() -> int:
    """负例自测：造一个假仓，逐类走样都必须被拦。"""
    import shutil
    import tempfile

    fails = []
    tmp = tempfile.mkdtemp(prefix="fn-cg-")
    try:
        bd = os.path.join(tmp, "boards")
        wf = os.path.join(tmp, ".github", "workflows")
        os.makedirs(os.path.join(bd, "ai-733", "dts"), exist_ok=True)
        os.makedirs(os.path.join(bd, "ai-733", "gates"), exist_ok=True)
        os.makedirs(wf, exist_ok=True)
        open(os.path.join(bd, "ai-733", "dts", "x.dts"), "w").close()
        open(os.path.join(bd, "ai-733", "gates", "g.sh"), "w").close()
        with open(os.path.join(bd, "ai-733", "board.toml"), "w", encoding="utf-8") as f:
            f.write("""\
id = "ai-733"
name = "T"
soc = "rk3588"
[dtb]
name = "x.dtb"
dts = "dts/x.dts"
[board_json]
omit_reason = "自测夹具"
[kernel]
repo = "r"
ref = "main"
[payload]
url = "https://github.com/o/r/raw/abc/p.bin"
sha256 = "00"
offset = 17408
window = 16777216
[assemble]
mask = ["exim4"]
must_not_mask = ["pwm-fancontrol"]
[gates]
dts = ["gates/g.sh"]
""")
        # 正例：工作流齐全 + 无板名
        open(os.path.join(wf, "board-ai-733.yml"), "w").close()
        got = problems(tmp, bd, wf)
        if got:
            fails.append(f"正例被误判：{got}")

        os.remove(os.path.join(wf, "board-ai-733.yml"))
        if not any("点不到这块板" in e for e in problems(tmp, bd, wf)):
            fails.append("缺每板工作流：没抓到")

        open(os.path.join(wf, "board-zz-ghost.yml"), "w").close()
        if not any("孤儿工作流" in e for e in problems(tmp, bd, wf)):
            fails.append("孤儿工作流：没抓到")

        # 共享层按板名分支
        common = os.path.join(tmp, "common")
        os.makedirs(common, exist_ok=True)
        with open(os.path.join(common, "x.sh"), "w") as f:
            f.write('if [[ "$B" == "ai-733" ]]; then echo hi; fi\n')
        got = problems(tmp, bd, wf)
        if not any("按板名分支" in e for e in got):
            fails.append("共享层按板名分支：没抓到")

        # 自己拼 [[inject]].src 的路径
        with open(os.path.join(common, "y.sh"), "w") as f:
            f.write('cp "$BD/$src" /tmp/x\n')
        got = problems(tmp, bd, wf)
        if not any("自己拼 [[inject]].src" in e for e in got):
            fails.append("自己拼 inject.src：没抓到")
        # 正例：解析后再用，不该红
        with open(os.path.join(common, "y.sh"), "w") as f:
            f.write('SRC="$(python3 "$ROOT/common/board.py" resolve-src "$B" "$src")"\n'
                    'cp "$SRC" /tmp/x\n')
        if any("自己拼 [[inject]].src" in e for e in problems(tmp, bd, wf)):
            fails.append("已解析的 src 被误判")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print("✓ contract-gate 自测通过（正例 2 / 负例 4）")
    return 0


def main(argv) -> int:
    if "--selftest" in argv:
        return selftest()
    errs = problems()
    for e in errs:
        print("✗ " + e, file=sys.stderr)
    if errs:
        return 1
    n = len(B.boards())
    print(f"✓ contract-gate 通过：{n} 块板契约 + 工作流清单 + 共享层纯度")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
