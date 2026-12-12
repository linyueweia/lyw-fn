#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""genboard.py —— 从 templates/workflow-board.yml.tmpl 渲染每板工作流。

产物：.github/workflows/board-<id>.yml（每块板一个，Actions 侧栏能直接点）

为什么是生成物：
  5 块板的编排完全相同（gate → dtb → image），差异只有板 id/名字。
  手抄 5 份 = 5 份会各自漂移的副本（7 仓时代同一段编排出过 6 个版本）。
  所以这里有单一模板 + `--check` 门禁：谁手改工作流，CI 就红。

用法：
  python3 tools/genboard.py            # 渲染全部
  python3 tools/genboard.py ai-733     # 只渲染一块
  python3 tools/genboard.py --check    # 只校验，有漂移退出码 1
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "common"))
from board import boards, load  # noqa: E402

TMPL = os.path.join(ROOT, "templates", "workflow-board.yml.tmpl")
WF = os.path.join(ROOT, ".github", "workflows")


def render(bid: str) -> str:
    c = load(bid)
    txt = open(TMPL, encoding="utf-8").read()
    txt = (txt.replace("{{id}}", bid)
              .replace("{{name}}", c.get("name", bid))
              .replace("{{label}}", (c.get("base") or {}).get("label", bid)))
    return txt


def main(argv) -> int:
    check = "--check" in argv
    only = [a for a in argv[1:] if not a.startswith("--")]
    bad = 0
    os.makedirs(WF, exist_ok=True)
    for bid in (only or boards()):
        dst = os.path.join(WF, f"board-{bid}.yml")
        want = render(bid)
        if check:
            got = open(dst, encoding="utf-8").read() if os.path.exists(dst) else ""
            if got != want:
                print(f"✗ board-{bid}.yml 与模板不一致（手改了生成物，或忘了跑 genboard）",
                      file=sys.stderr)
                bad = 1
            continue
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(want)
        print(f"[gen] = {bid} 工作流")
    if check and not bad:
        print(f"✓ {len(only or boards())} 份每板工作流与模板一致")
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv))
