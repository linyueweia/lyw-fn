#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""flow-lint.py —— 飞牛标准适配流程合规判据（所有板一视同仁）

依据 docs/标准适配流程.md：一块板要被本仓接受，必须走完同一条流程并留下七类
可机器复核的产物（不是靠"看着像完成"）：

  ① 契约       board.toml 存在（schema/字段由 common/board.py verify 另判）
  ② 真值归档   refs/ 有 README.md + SHA256SUMS + 至少一份真值 .dtb/.dts，
               SHA256SUMS 与实际文件一致（可追溯）
  ③ 板级说明   docs/README.md 含「板级事实」表
  ④ 流程记录   docs/ 下有配方/对齐/PORTING 记录，或 legacy 板有 legacy_notes
  ⑤ 板级判据   gates/dts-gate.sh 存在且实现 --selftest 负例（判据不会红=没干活）
  ⑥ U-Boot     uboot/README.md + uboot/SHA256SUMS（自建配置件在位）
  ⑦ 入口       .github/workflows/board-<id>.yml 存在（Actions 侧栏可点）

legacy 板同样检查：流程产物必须齐；缺口登记在 legacy_notes 并按 soft 提示。
用法：
  python3 tools/flow-lint.py
  python3 tools/flow-lint.py --selftest
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def check_board(bid, root=ROOT):
    errs, notes = [], []
    bd = os.path.join(root, "boards", bid)
    # ① 契约
    toml = os.path.join(bd, "board.toml")
    legacy = False
    legacy_notes = ""
    if not os.path.isfile(toml):
        return [f"[{bid}] 缺 board.toml"], notes
    txt = open(toml, encoding="utf-8", errors="replace").read()
    legacy = bool(re.search(r"^\s*legacy\s*=\s*true", txt, re.M))
    m = re.search(r'^\s*legacy_notes\s*=\s*"([^"]+)"', txt, re.M)
    legacy_notes = m.group(1) if m else ""

    # ② 真值归档
    refs = os.path.join(bd, "refs")
    if not os.path.isfile(os.path.join(refs, "README.md")):
        errs.append(f"[{bid}] refs/README.md 缺失（真值来源与用途边界必须写明）")
    sums = os.path.join(refs, "SHA256SUMS")
    if not os.path.isdir(refs) or not any(
            (".dtb" in f or ".dts" in f) for f in os.listdir(refs)
            if os.path.isfile(os.path.join(refs, f))):
        errs.append(f"[{bid}] refs/ 没有真值 .dtb/.dts 归档")
    if not os.path.isfile(sums):
        errs.append(f"[{bid}] refs/SHA256SUMS 缺失（真值指纹必须钉死）")
    elif os.path.isdir(refs):
        seen = {}
        for ln in open(sums, encoding="utf-8"):
            p = ln.split()
            if len(p) == 2:
                seen[p[1]] = p[0]
        found = False
        for fn, h in seen.items():
            clean = fn.lstrip("*")
            fp = os.path.join(refs, clean)
            if not os.path.isfile(fp):
                fp = os.path.join(refs, os.path.basename(clean))
            if not os.path.isfile(fp):
                errs.append(f"[{bid}] refs/SHA256SUMS 指向不存在的 {fn}")
                continue
            if sha(fp) != h:
                errs.append(f"[{bid}] refs/{fn} 与 SHA256SUMS 不一致")
            found = True
        if not seen:
            errs.append(f"[{bid}] refs/SHA256SUMS 为空")

    # ③ 板级说明
    doc = os.path.join(bd, "docs", "README.md")
    if not os.path.isfile(doc):
        errs.append(f"[{bid}] docs/README.md 缺失")
    else:
        dtxt = open(doc, encoding="utf-8", errors="replace").read()
        if "板级事实" not in dtxt and "四事实" not in dtxt:
            errs.append(f"[{bid}] docs/README.md 缺「板级事实」表")

    # ④ 流程记录
    ddocs = os.path.join(bd, "docs")
    rec_ok = False
    if os.path.isdir(ddocs):
        for f in os.listdir(ddocs):
            if f.endswith(".md") and any(k in f for k in ("配方", "PORTING", "align-report", "待对齐")):
                rec_ok = True
                break
    if not rec_ok:
        rec_ok = bool(legacy and legacy_notes and os.path.isfile(os.path.join(bd, legacy_notes)))
    if not rec_ok:
        errs.append(f"[{bid}] docs/ 缺流程记录（配方/PORTING/align-report）且无 legacy_notes")

    # ⑤ 板级判据带自测
    gate = os.path.join(bd, "gates", "dts-gate.sh")
    if not os.path.isfile(gate):
        errs.append(f"[{bid}] gates/dts-gate.sh 缺失")
    else:
        g = open(gate, encoding="utf-8", errors="replace").read()
        if "--selftest" not in g:
            errs.append(f"[{bid}] gates/dts-gate.sh 未实现 --selftest 负例")

    # ⑥ U-Boot
    for f in ("README.md", "SHA256SUMS"):
        if not os.path.isfile(os.path.join(bd, "uboot", f)):
            errs.append(f"[{bid}] uboot/{f} 缺失")

    # ⑦ 入口工作流
    wf = os.path.join(root, ".github", "workflows", f"board-{bid}.yml")
    if not os.path.isfile(wf):
        errs.append(f"[{bid}] 缺 .github/workflows/board-{bid}.yml（运行 genboard.py 生成）")

    if legacy:
        notes.append(f"[{bid}] legacy 板：流程产物按 legacy_notes={legacy_notes or '?'} 处理")
    return errs, notes


def boards_of(root=ROOT):
    d = os.path.join(root, "boards")
    if not os.path.isdir(d):
        return []
    return sorted(x for x in os.listdir(d) if os.path.isfile(os.path.join(d, x, "board.toml")))


def selftest():
    fails = []

    def ck(cond, msg):
        if cond:
            print(f"  ✓ {msg}")
        else:
            print(f"  ✗ {msg}")
            fails.append(msg)

    t = tempfile.mkdtemp(prefix="flowlint-")
    try:
        root = os.path.join(t, "repo")
        bd = os.path.join(root, "boards", "bx")
        os.makedirs(os.path.join(root, ".github", "workflows"))
        for d in ("docs", "refs", "gates", "uboot"):
            os.makedirs(os.path.join(bd, d))
        open(os.path.join(bd, "board.toml"), "w").write('id = "bx"\n')
        open(os.path.join(bd, "docs", "README.md"), "w").write("## 板级事实\n| SoC | RK3588 |\n")
        open(os.path.join(bd, "docs", "bx-配方.md"), "w").write("recipe\n")
        open(os.path.join(bd, "refs", "README.md"), "w").write("refs\n")
        open(os.path.join(bd, "refs", "bx.dtb"), "wb").write(b"dtb")
        open(os.path.join(bd, "refs", "SHA256SUMS"), "w").write(
            sha(os.path.join(bd, "refs", "bx.dtb")) + "  bx.dtb\n")
        open(os.path.join(bd, "gates", "dts-gate.sh"), "w").write('[[ "${1:-}" == "--selftest" ]] && exit 0\n')
        open(os.path.join(bd, "uboot", "README.md"), "w").write("u\n")
        open(os.path.join(bd, "uboot", "SHA256SUMS"), "w").write("x\n")
        open(os.path.join(root, ".github", "workflows", "board-bx.yml"), "w").write("wf\n")

        e, _ = check_board("bx", root)
        ck(not e, "完整骨架 → 绿（实得 %r）" % e)

        os.remove(os.path.join(bd, "refs", "SHA256SUMS"))
        e, _ = check_board("bx", root)
        ck(any("SHA256SUMS" in x for x in e), "缺真值指纹 → 红")
        open(os.path.join(bd, "refs", "SHA256SUMS"), "w").write("0" * 64 + "  bx.dtb\n")
        e, _ = check_board("bx", root)
        ck(any("不一致" in x for x in e), "指纹漂移 → 红")
        open(os.path.join(bd, "refs", "SHA256SUMS"), "w").write(
            sha(os.path.join(bd, "refs", "bx.dtb")) + "  bx.dtb\n")

        open(os.path.join(bd, "gates", "dts-gate.sh"), "w").write("echo gate\n")
        e, _ = check_board("bx", root)
        ck(any("--selftest" in x for x in e), "门禁缺自测负例 → 红")
    finally:
        shutil.rmtree(t, ignore_errors=True)

    if fails:
        print(f"❌ flow-lint 自测失败 {len(fails)} 项")
        return 1
    print("✅ flow-lint 自测通过（判据会红）")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    bad = soft = 0
    for b in boards_of():
        e, n = check_board(b)
        if e:
            for x in e:
                print("✗ " + x, file=sys.stderr)
            bad += 1
        for x in n:
            print("· " + x)
            soft += 1
        if not e:
            print(f"✓ {b} 流程产物齐备")
    if bad:
        print(f"✗ {bad} 块板未按标准适配流程留档", file=sys.stderr)
        return 1
    print(f"✓ 全部 {len(boards_of())} 块板符合标准适配流程（legacy 提示 {soft} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
