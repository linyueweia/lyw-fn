#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""决定本次要构建哪些板（CI matrix 的唯一输入）。

规则（**默认就是「只跑该跑的板」**，全量只是显式要求）：
  * workflow_dispatch + board=all        → 全部板（用户明确要全量才全量）
  * workflow_dispatch + board=ai-733     → 只这一块
  * workflow_dispatch + board=a,b        → 只这几块（逗号/空格分隔）
  * push                                 → 只看本次改动涉及的 boards/<id>/
                                           （common/ tools/ templates/ .github/ 改动 = 全部板，
                                            因为这些是六板共用层，漏跑等于放过共享层回归）
                                           **拿不到改动清单（浅克隆/首推）= 全部板**：
                                            未知绝不能被当成「改动为空」
  * schedule / 其它                       → 全部板

「加了板但没被跑」是本文件负责防的头号静默失效：boards/ 下只要有目录不带
board.toml，就直接报错，而不是安静地少跑一块板。反向的坑（改了一个板却全量烧
6×90 分钟）由改动路径分片负责。

输出（写 $GITHUB_OUTPUT）：boards=<一行 JSON 数组>、count=<个数>

自证：
  python3 tools/plan-boards.py --selftest
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARED_DIRS = ("common", "templates", "tools", ".github")


def boards_dir() -> str:
    return os.path.join(ROOT, "boards")


def all_boards(bdir: str | None = None) -> list[str]:
    bdir = bdir or boards_dir()
    if not os.path.isdir(bdir):
        return []
    return sorted(d for d in os.listdir(bdir)
                  if os.path.isfile(os.path.join(bdir, d, "board.toml")))


def orphan_dirs(bdir: str | None = None) -> list[str]:
    """boards/ 下有目录却没有 board.toml —— 加了板但 CI 永远看不到它。"""
    bdir = bdir or boards_dir()
    if not os.path.isdir(bdir):
        return []
    return sorted(d for d in os.listdir(bdir)
                  if os.path.isdir(os.path.join(bdir, d))
                  and not os.path.isfile(os.path.join(bdir, d, "board.toml")))


def parse_want(want: str, boards: list[str]) -> list[str]:
    """把 board 输入解析成板列表；未知 id 抛 ValueError（不静默忽略）。"""
    want = (want or "all").strip()
    if want in ("", "all", "*"):
        return list(boards)
    want = want.replace(" ", ",")
    ids = [x for x in (p.strip() for p in want.split(",")) if x]
    unknown = [x for x in ids if x not in boards]
    if unknown:
        raise ValueError(f"未知板 {unknown}；可选：{boards}")
    return [b for b in boards if b in ids]


def select_push(changed: list[str], boards: list[str]) -> list[str]:
    """push 分片：只跑改动涉及的板；共享层改动才全量。"""
    hit, shared = set(), False
    for p in changed:
        parts = p.split("/")
        if parts[0] == "boards" and len(parts) > 1 and parts[1] in boards:
            hit.add(parts[1])
        elif parts[0] in SHARED_DIRS:
            shared = True
    if shared:
        return list(boards)
    return sorted(hit)


def changed_paths() -> list[str] | None:
    """本次改动的文件列表；**None = 拿不到 diff**（调用方必须按全量处理）。

    这里的 None 与 [] 的区别是整套分片的生死线，2026-12 真事：
      checkout 默认 fetch-depth=1，前一个 commit 不在克隆里，`git diff before sha`
      必然 exit 128。旧代码在异常分支里 print 了一句「按全量处理」，却 `return []`，
      于是 select_push([]) = []（看着像「只改了文档」），count=0，六块板的 DTB 与
      整机构建全被跳过，而 run 结论是 success —— 三发 push 全是这么绿的。

    教训：**「拿不到信息」和「信息为空」是两件事**，绝不能用同一个返回值表示。
    拿不到 → None → 全量；真的改动了文档 → [] → 一块不跑。
    """
    fake = os.environ.get("PLAN_CHANGED_PATHS")
    if fake is not None:
        return [x.strip() for x in fake.replace(",", "\n").splitlines() if x.strip()]
    if os.environ.get("PLAN_DIFF_FAIL"):
        return None                     # 测试钩子：模拟 git diff 失败
    before = os.environ.get("GITHUB_BEFORE", "")
    sha = os.environ.get("GITHUB_SHA", "HEAD")
    if not before or set(before) == {"0"}:
        return None                     # 新分支/首推：没有 diff 起点
    try:
        out = subprocess.run(["git", "diff", "--name-only", before, sha],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except Exception as e:
        print(f"::warning::git diff 失败（{e}）—— 拿不到改动清单，本次按全量处理"
              f"（若此处长期出现，说明 checkout 少了 fetch-depth: 0）", file=sys.stderr)
        return None
    return [l.strip() for l in out.splitlines() if l.strip()]


def emit(sel: list[str]) -> int:
    print(json.dumps(sel))
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write("boards=" + json.dumps(sel) + "\n")
            f.write("count=" + str(len(sel)) + "\n")
    return 0


def plan(event: str, want: str, boards: list[str]) -> list[str]:
    if event == "workflow_dispatch":
        return parse_want(want, boards)
    if event == "push":
        ch = changed_paths()
        if ch is None:
            print("::notice::拿不到本次改动清单（checkout 浅克隆或首推）→ 按全量构建，"
                  "宁可多烧 runner 也不许漏板")
            return list(boards)
        return select_push(ch, boards)
    return list(boards)


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()

    bdir = boards_dir()
    orphans = orphan_dirs(bdir)
    if orphans:
        print(f"::error::boards/ 下这些目录没有 board.toml，策划器会静默漏掉它们：{orphans}"
              "（新增板请跑 python3 tools/newboard.py <id>）", file=sys.stderr)
        return 2
    boards = all_boards(bdir)
    if not boards:
        print("::error::boards/ 里一块板都没有", file=sys.stderr)
        return 2
    try:
        sel = plan(os.environ.get("GITHUB_EVENT_NAME", "local"),
                   os.environ.get("INPUT_BOARD", "all"), boards)
    except ValueError as e:
        print(f"::error::{e}", file=sys.stderr)
        return 2
    if not sel:
        print("::notice::本次改动只涉及文档/其它目录，跳过板级作业")
    return emit(sel)


# ── 自证：把这些规则逐条钉住，别让「静默漏板」和「无声全量」回来 ─────────────
def selftest() -> int:
    boards = ["ai-733", "dc-a588", "g68-plus"]
    cases = []

    def chk(name, fn, expect):
        try:
            got = fn()
        except ValueError as e:
            got = f"ValueError:{'未知名' if '未知板' in str(e) else e}"
        cases.append((name, "通过" if got == expect else f"期望 {expect!r}，实得 {got!r}"))

    chk("dispatch 单板 → 只跑这块",
        lambda: parse_want("ai-733", boards), ["ai-733"])
    chk("dispatch 多板（逗号）→ 只跑这几块",
        lambda: parse_want("ai-733, dc-a588", boards), ["ai-733", "dc-a588"])
    chk("dispatch all → 全量",
        lambda: parse_want("all", boards), boards)
    chk("dispatch 未知板 → 报错（不许静默忽略）",
        lambda: parse_want("zz-nope", boards), "ValueError:未知名")
    chk("push 只改一块板的 dts → 只跑这块",
        lambda: select_push(["boards/ai-733/dts/rk3588-ai733.dtsi"], boards), ["ai-733"])
    chk("push 改两块板 → 只跑两块",
        lambda: select_push(["boards/ai-733/board.toml", "boards/g68-plus/board.toml"], boards),
        ["ai-733", "g68-plus"])
    chk("push 改共享层 tools/ → 全量（共享层回归必须全验）",
        lambda: select_push(["tools/stage.py"], boards), boards)
    chk("push 只改文档 → 一块都不跑",
        lambda: select_push(["README.md", "docs/pitfalls/06-CI与门禁.md"], boards), [])

    # ── 2026-12 真事：checkout 默认 fetch-depth=1 → git diff 必然 128 ─────────
    # 旧实现异常分支 `return []`，于是「拿不到改动清单」被当成「只改了文档」，
    # count=0，六块板全跳过，run 却报 success。这一组用例就是钉死这个区别。
    def with_env(**kv):
        old = {k: os.environ.get(k) for k in kv}
        for k, v in kv.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return old

    def restore(old):
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    saved = with_env(PLAN_CHANGED_PATHS=None, PLAN_DIFF_FAIL="1",
                     GITHUB_BEFORE="deadbeef", GITHUB_SHA="HEAD")
    try:
        chk("push 拿不到 diff（浅克隆 / git diff 失败）→ 必须全量，绝不能 0 板",
            lambda: plan("push", "all", boards), boards)
    finally:
        restore(saved)

    saved = with_env(PLAN_CHANGED_PATHS="boards/ai-733/board.toml", PLAN_DIFF_FAIL=None)
    try:
        chk("push 有真实改动清单 → 仍按分片（不被全量兜底污染）",
            lambda: plan("push", "all", boards), ["ai-733"])
    finally:
        restore(saved)

    # 静默漏板：boards/ 下有目录没 board.toml
    import tempfile
    tmp = tempfile.mkdtemp(prefix="plan-boards-")
    try:
        os.makedirs(os.path.join(tmp, "ai-733"))
        open(os.path.join(tmp, "ai-733", "board.toml"), "w").close()
        os.makedirs(os.path.join(tmp, "half-added"))
        got = orphan_dirs(tmp)
        cases.append(("boards/ 下有目录缺 board.toml → 被识别为漏板",
                      "通过" if got == ["half-added"] else f"期望 ['half-added']，实得 {got!r}"))
        got2 = all_boards(tmp)
        cases.append(("缺 toml 的目录不会被当成可构建板",
                      "通过" if got2 == ["ai-733"] else f"期望 ['ai-733']，实得 {got2!r}"))
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    ok = all(v == "通过" for _, v in cases)
    for n, v in cases:
        print(f"  {'✓' if v == '通过' else '✗'} {n}: {v}")
    print(f"selftest {'全过' if ok else '有遗漏'}（{len(cases)} 项）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
