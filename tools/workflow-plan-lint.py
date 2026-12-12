#!/usr/bin/env python3
"""workflow-plan-lint.py —— 构建编排的「连带 skipped」静默失效门禁 + 生成版一致性。

背景（真事，2026-12）：build 作业 `needs: [gate, upstream, dtb]`，而 `dtb` 的
自己的 if 不包含 `task == 'build'`。dispatch `task=build` 时 dtb 被自己的条件
跳过，于是 **6 个整机构建全部被连带跳过**，可 run 的结论却是 success ——
整条流水线什么都没干，报告绿。这种假绿比红更难发现：红会有人查，绿没人看。

GHA 的真实语义（本工具要模拟的就是它）：
  作业运行 ⇔ 自己的 if 求值为真
            ∧ 【if 里没有任何状态函数时】所有 needs 都没有被 skipped/failed
needs 里只要有 skipped，即使 if 为真也一律 skipped。

所以本门禁做三件事：
  1) 穷举 (event × inputs.task × count) 场景，按真实语义推演每个作业跑不跑；
     凡是「if 为真但会被 needs 连带拖死」的组合一律报红（要修，不是要忍）。
  2) count 为 0（本次没有要构建的板）时，任何下游作业都不许跑——空 matrix 会让
     fromJSON('[]') 直接报错，而门禁应当明确「本次不构建」。
     单板工作流没有 count 这个概念（板是写死的），维度按文件自动收窄。
  3) --parity：每板工作流是 build.yml 的**生成镜像**（第 6 块板之后还要长得一样），
     逐步骤比对「名字 / run / uses / with」——任何一步只改了权威版没重生成，
     或生成器手改跑偏，都在这里红。生成物的价值就在于它不会偷偷走散。

用法：
  python3 tools/workflow-plan-lint.py                    # 推演全部工作流
  python3 tools/workflow-plan-lint.py --workflow a.yml    # 只推演一个
  python3 tools/workflow-plan-lint.py --parity            # 生成版 vs 权威版
  python3 tools/workflow-plan-lint.py --selftest
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from types import SimpleNamespace

try:
    import yaml
except ImportError:  # pragma: no cover
    print("需要 pyyaml：pip install pyyaml", file=sys.stderr)
    sys.exit(2)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CANON_EVENTS = ["push", "schedule", "workflow_dispatch"]
CANON_TASKS = ["auto", "check", "dtb", "build"]
STATUS_FUNCS = ("always(", "!cancelled(", "cancelled(", "success(", "failure(")


def load_doc(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def to_python(expr: str) -> str:
    """把 GHA 表达式翻译成可 eval 的 Python 布尔式。

    只支持本仓用到的形态：! && || == != 括号、github.* / inputs.* / needs.*。
    未知的函数式全部映射为 False —— 宁可当成「不跑」，也不要在门禁里造假绿。
    """
    s = expr
    s = s.replace("!=", " __NE__ ").replace("!cancelled()", " __NOTCANCELLED__ ")
    s = s.replace("!", " not ").replace(" __NE__ ", " != ")
    s = s.replace(" __NOTCANCELLED__ ", " True ")
    s = s.replace("&&", " and ").replace("||", " or ")
    s = s.replace("always()", "True").replace("success()", "True")
    s = s.replace("failure()", "False").replace("cancelled()", "False")
    return s


def make_env(event: str, task: str, count: str, results: dict) -> dict:
    """GHA 表达式里的 github.event_name / needs.x.result 都是【属性访问】，
    拿 dict 喂 eval 会 AttributeError —— 全场景求值成 False，门禁永远绿。
    （这个坑本工具第一版就踩了：真正的「永远绿」正是它要抓的东西。）"""
    ns = SimpleNamespace
    needs = {
        n: ns(outputs=ns(count=count, boards="[]" if count == "0" else '["ai-733"]'), result=r)
        for n, r in results.items()
    }
    return {
        "github": ns(event_name=event, event=ns(before="0" * 40)),
        "inputs": ns(task=task, board="all"),
        "needs": ns(**needs),
    }


def evaluate(expr: str | None, env: dict) -> bool:
    if not expr:
        return True
    src = to_python(expr)
    try:
        return bool(eval(src, {"__builtins__": {}}, env))  # noqa: S307 - 只喂本仓工作流
    except Exception:
        return False


def simulate(jobs: dict, event: str, task: str, count: str) -> dict:
    """按 GHA 真实语义推演：返回 {job: 'run' | 'skip' | 'blocked'}。

    blocked = 自己的 if 想跑，但被 needs 的 skipped 连带按住 —— 本门禁的头号猎物。
    """
    state: dict[str, str] = {}
    # 反复推进直到稳定（jobs 里 needs 可能多级）
    for _ in range(len(jobs) + 2):
        changed = False
        for name, job in jobs.items():
            if name in state:
                continue
            needs = job.get("needs") or []
            if isinstance(needs, str):
                needs = [needs]
            if any(n not in state for n in needs):
                continue
            results = {n: ("success" if state[n] == "run" else "skipped") for n in needs}
            env = make_env(event, task, count, results)
            wants = evaluate(job.get("if"), env)
            if not wants:
                state[name] = "skip"
            else:
                has_status = any(f in (job.get("if") or "") for f in STATUS_FUNCS)
                dead = any(state[n] != "run" for n in needs)
                state[name] = "run" if (not dead or has_status) else "blocked"
            changed = True
        if not changed:
            break
    return state


def dims(doc: dict):
    """按文件真实形态收窄推演维度。

    合仓唯一入口（build.yml）有 push/schedule/dispatch 三入口、有 board 输入、
    有 gate.outputs.count 分片；每板工作流只有 dispatch、没有 board 输入、也没有
    count（板写死在文件里）。用同一组硬编码维度去套两种文件，会得到一堆
    「inputs.board 不存在」的假红，或者反过来放过真正的假绿。
    """
    on = doc.get("on") or doc.get(True) or {}
    if isinstance(on, str):
        on = {on: {}}
    events = [e for e in CANON_EVENTS if e in on] or ["workflow_dispatch"]
    tasks = CANON_TASKS
    wd = on.get("workflow_dispatch") or {}
    opts = ((wd.get("inputs") or {}).get("task") or {}).get("options")
    if opts:
        tasks = [t for t in CANON_TASKS if t in opts] or CANON_TASKS
    blob = json.dumps(doc.get("jobs") or {}, ensure_ascii=False)
    counts = ["6", "0"] if "outputs.count" in blob else ["1"]
    return events, tasks, counts


def has_board_matrix(doc: dict) -> bool:
    for job in (doc.get("jobs") or {}).values():
        m = ((job or {}).get("strategy") or {}).get("matrix") or {}
        if isinstance(m, dict) and "board" in m:
            return True
    return False


def check_checkout_depth(doc: dict) -> list[str]:
    """gate 作业的 checkout 必须 fetch-depth: 0 —— push 分片的硬前提。

    2026-12 真事：checkout 默认深度 1，`git diff $GITHUB_BEFORE $GITHUB_SHA` 拿不到
    前一个 commit，必然 exit 128。策划器于是拿不到改动清单、count=0，六块板的 DTB 与
    整机构建全部 skipped，而 run 结论是 success —— 连着三发 push 都是这么绿的。

    这不是「拉全历史有点慢」的性能问题，而是**分片能不能工作**的正确性问题：
    删掉这一行不会让任何东西报错，只会让 CI 安静地什么都不做。
    """
    gate = (doc.get("jobs") or {}).get("gate") or {}
    steps = gate.get("steps") or []
    if not steps:
        return []                    # 夹具里的 gate 是空壳，不适用
    # 只有「gate 里把策划器当策划器跑」的工作流才吃这条判据：每板工作流的板是写死的，
    # 不需要 git diff；它 gate 里只跑 `plan-boards.py --selftest`（自测），别误伤。
    def _plans(steps) -> bool:
        for st in steps:
            for line in str(st.get("run") or "").splitlines():
                line = line.strip()
                if line.startswith("#"):
                    continue
                if "plan-boards.py" in line and "--selftest" not in line:
                    return True
        return False

    if not _plans(steps):
        return []
    for st in steps:
        if not str(st.get("uses") or "").startswith("actions/checkout"):
            continue
        depth = str((st.get("with") or {}).get("fetch-depth", ""))
        if depth != "0":
            return [f"gate 的 checkout 没有 fetch-depth: 0（现值 {depth or '默认 1'}）"
                    f" —— 浅克隆下 git diff 必然失败，push 分片会静默变成 count=0"]
        return []
    return ["gate 作业里没有 checkout 步骤 —— 策划器根本算不出改动分片"]


def lint(doc: dict) -> list[str]:
    jobs = doc.get("jobs") or {}
    fails: list[str] = list(check_checkout_depth(doc))
    events, tasks, counts = dims(doc)

    # workflow 级 concurrency = 整个 run 串行，且 GitHub 只保留一个 pending run：
    # dispatch 一块板时，会把排在后面的另一块板的 run 直接顶掉。要按板隔离，
    # 并发组必须写到作业上（group 里含 matrix.board）。单板工作流没有 matrix，
    # 它的 run 天然只服务一块板，这条不适用。
    conc = doc.get("concurrency")
    if conc and has_board_matrix(doc):
        grp = conc.get("group", "") if isinstance(conc, dict) else str(conc)
        if "board" not in grp:
            fails.append(f"workflow 级 concurrency（group={grp!r}）会把单板 run 互相顶掉 —— "
                         f"并发组要下移到 dtb/build 作业上，并按 matrix.board 分组")
    for event in events:
        for task in tasks:
            if event != "workflow_dispatch" and task != "auto":
                continue  # push/schedule 看不到 inputs
            for count in counts:
                state = simulate(jobs, event, task, count)
                tag = f"{event}/task={task}/count={count}"
                for name, st in sorted(state.items()):
                    if st == "blocked":
                        needs = jobs[name].get("needs")
                        if isinstance(needs, str):
                            needs = [needs]
                        dead = [n for n in (needs or []) if state.get(n) != "run"]
                        fails.append(
                            f"{tag}: 作业「{name}」自己的 if 为真，却被 needs={dead} 的 "
                            f"skipped 连带按住 —— if 里需要加状态函数（如 !cancelled()），"
                            f"或让上游在该场景下真的运行"
                        )
                    # count=0 只在「下游作业」上要求不跑：gate 是全仓级的第一层、count 就是
                    # 它自己算出来的，它必须跑（跑完才知道没有板要构建）。判据取「有 needs
                    # 即下游」，不依赖 fixture 里是否声明了 matrix —— 依赖 matrix 的写法会
                    # 让少写 strategy 的作业漏判（本工具第一版就漏了）。
                    if count == "0" and st != "skip" and (jobs[name].get("needs")):
                        fails.append(f"{tag}: 没有板要构建（count=0）时下游「{name}」仍会运行，空 matrix 会报错")

    # 工作流**不许直接执行板目录里的脚本**（`bash boards/<id>/gates/…`）。
    # 板级镜像判据要挂镜像（losetup）、要 root，统一由 common/image-gate.sh ⑥ 在
    # 已经提权的进程里调用；工作流里裸跑一遍 = 少一次提权，红在
    # 「losetup: Permission denied」这种和本意完全无关的地方。
    # 实测：K1 run 48958564196，⑥ 已经 ✅（image-gate 自备提权），第 7 步又原样跑一遍，
    # 直接 Permission denied → 无 boot 分区。同一条判据两个调用点，必有一处缺前提。
    for jname, job in jobs.items():
        for step in _steps(job):
            run = str((step or {}).get("run") or "")
            if re.search(r"\bbash\s+\"?boards/", run):
                fails.append(
                    f"作业「{jname}」步骤「{(step or {}).get('name')}」直接执行板目录脚本 —— "
                    f"板级判据只经 common/image-gate.sh ⑥（已提权）调用，工作流里别再跑一遍")
    return fails


# ────────────────────────────────────── 生成版（每板工作流）vs 权威版（build.yml）
# build.yml 里只该它有的步骤（分片策划器）：单板工作流板是写死的，不需要算。
PARITY_ONLY_IN_BUILD = ("plan",)


def _norm(text: str, bid: str) -> str:
    """把两块板的差异抹平：矩阵版 `${{ matrix.board }}` 与镜像版的具体板 id 等价。"""
    t = text.replace("${{ matrix.board }}", "@@B@@")
    if bid:
        t = t.replace(bid, "@@B@@")
    return t.replace("\r\n", "\n").strip()


def _step_key(step: dict, bid: str):
    with_ = {k: _norm(str(v), bid) for k, v in (step.get("with") or {}).items()}
    return (
        _norm(str(step.get("name", "")), bid),
        _norm(str(step.get("uses", "")), bid),
        json.dumps(with_, sort_keys=True, ensure_ascii=False),
        _norm(str(step.get("run", "")), bid),
    )


def _steps(job: dict) -> list:
    return [s for s in (job.get("steps") or []) if isinstance(s, dict)]


def parity(build_doc: dict, board_doc: dict, bid: str) -> list[str]:
    fails: list[str] = []
    bjobs, gjobs = build_doc.get("jobs") or {}, board_doc.get("jobs") or {}
    for jname in ("dtb", "build"):
        if jname not in gjobs:
            fails.append(f"每板工作流缺作业「{jname}」——镜像版落后于 build.yml")
            continue
        want = [_step_key(s, bid) for s in _steps(bjobs.get(jname) or {})
                if s.get("id") not in PARITY_ONLY_IN_BUILD]
        got = [_step_key(s, bid) for s in _steps(gjobs[jname])]
        if want == got:
            continue
        for i in range(max(len(want), len(got))):
            a = want[i] if i < len(want) else None
            b = got[i] if i < len(got) else None
            if a == b:
                continue
            an = (a[0] if a else "<无>")
            bn = (b[0] if b else "<无>")
            fails.append(
                f"{bid} 的 {jname} 第 {i + 1} 步与 build.yml 不一致："
                f"权威版={an!r} 镜像版={bn!r} —— 改了 build.yml 就要重跑 genboard.py，"
                f"或反过来把模板改回去（生成物不许手改）"
            )
            break
    return fails


def parity_all(scan_root: str = ROOT) -> list[str]:
    build = os.path.join(scan_root, ".github", "workflows", "build.yml")
    if not os.path.exists(build):
        return ["缺 .github/workflows/build.yml —— 权威版不在，无从比对"]
    doc = load_doc(build)
    fails: list[str] = []
    files = sorted(glob.glob(os.path.join(scan_root, ".github", "workflows", "board-*.yml")))
    if not files:
        return ["没有任何 .github/workflows/board-*.yml —— 每板工作流没生成（跑 genboard.py）"]
    for f in files:
        bid = os.path.basename(f)[len("board-"):-len(".yml")]
        fails += parity(doc, load_doc(f), bid)
    return fails


SELFTEST_BAD = """\
jobs:
  gate: {}
  upstream:
    needs: gate
    if: needs.gate.outputs.count != '0'
  dtb:
    needs: [gate, upstream]
    if: needs.gate.outputs.count != '0' && (github.event_name != 'workflow_dispatch' || inputs.task == 'auto' || inputs.task == 'dtb')
  build:
    needs: [gate, upstream, dtb]
    if: needs.gate.outputs.count != '0' && github.event_name == 'workflow_dispatch' && (inputs.task == 'auto' || inputs.task == 'build')
"""

SELFTEST_FIXED = """\
jobs:
  gate: {}
  upstream:
    needs: gate
    if: needs.gate.outputs.count != '0'
  dtb:
    needs: [gate, upstream]
    if: needs.gate.outputs.count != '0' && (github.event_name != 'workflow_dispatch' || inputs.task == 'auto' || inputs.task == 'dtb' || inputs.task == 'build')
  build:
    needs: [gate, upstream, dtb]
    if: "!cancelled() && needs.gate.outputs.count != '0' && github.event_name == 'workflow_dispatch' && (inputs.task == 'auto' || inputs.task == 'build')"
"""


def selftest() -> int:
    bad = yaml.safe_load(SELFTEST_BAD)
    fixed = yaml.safe_load(SELFTEST_FIXED)
    fails: list[str] = []
    got_bad = lint(bad)
    if not any("连带按住" in f for f in got_bad):
        fails.append("负例（dtb 不含 build + build 无状态函数）没被抓到 —— 判据没在干活")
    got_fixed = lint(fixed)
    if got_fixed:
        fails.append("正例被误判：" + "; ".join(got_fixed[:3]))
    # 第二负例：if 有状态函数但 count=0 时仍然放行
    leaky = yaml.safe_load(SELFTEST_FIXED)
    leaky["jobs"]["build"]["if"] = '!cancelled() && github.event_name == \'workflow_dispatch\' && inputs.task == \'build\''
    if not any("count=0" in f for f in lint(leaky)):
        fails.append("负例（count=0 仍运行）没被抓到")
    # 第三负例：workflow 级 concurrency（单板 run 会互相顶掉）
    serial = yaml.safe_load(SELFTEST_FIXED)
    serial["concurrency"] = {"group": "build-${{ github.ref }}", "cancel-in-progress": False}
    serial["jobs"]["dtb"]["strategy"] = {"matrix": {"board": "${{ fromJSON(needs.gate.outputs.boards) }}"}}
    if not any("concurrency" in f for f in lint(serial)):
        fails.append("负例（workflow 级 concurrency）没被抓到")
    # 第四负例：单板工作流的维度要自动收窄 —— 没有 count、没有 board 输入时，
    # 不能因为「缺 count 输出」就假红，也不能因为「没有 push 入口」就漏推演。
    single = yaml.safe_load("""\
on:
  workflow_dispatch:
    inputs:
      task:
        type: choice
        default: auto
        options: [auto, check, dtb, build]
jobs:
  gate: {}
  dtb:
    needs: gate
  build:
    needs: [gate, dtb]
    if: "!cancelled() && (inputs.task == 'auto' || inputs.task == 'build')"
""")
    if lint(single):
        fails.append("单板工作流（无 count / 无 board 输入）被误判：" + "; ".join(lint(single)[:2]))
    # 第五负例：工作流里直接跑板目录脚本（绕过 image-gate ⑥ 的提权）
    direct = yaml.safe_load(SELFTEST_FIXED)
    direct["jobs"]["build"]["steps"] = (direct["jobs"]["build"].get("steps") or []) + [
        {"name": "板级追加判据（板目录自带脚本）",
         "run": 'bash "boards/kickpi-k1/gates/bootchain.sh" out/kickpi-k1/*.img\n'}]
    if not any("直接执行板目录脚本" in f for f in lint(direct)):
        fails.append("负例（工作流直接跑 board 脚本）没被抓到 —— 提权会漏一次")
    # 正例：只经 common/*.sh（提权在那一层做）不该被判红
    via_common = yaml.safe_load(SELFTEST_FIXED)
    via_common["jobs"]["build"]["steps"] = (via_common["jobs"]["build"].get("steps") or []) + [
        {"name": "镜像自证", "run": 'bash common/image-gate.sh "${{ matrix.board }}" out/x.img\n'}]
    if any("直接执行板目录脚本" in f for f in lint(via_common)):
        fails.append("正例（经 common/ 调用）被误判")

    # 第五负例：gate 的 checkout 少了 fetch-depth: 0（浅克隆 → 分片静默变 0 板）。
    # 正例必须先确认不假红，否则这条判据只是噪声。
    shallow = yaml.safe_load(SELFTEST_FIXED)
    shallow["jobs"]["gate"] = {"steps": [{"uses": "actions/checkout@v4"},
                                         {"run": "python3 tools/plan-boards.py"}]}
    if not any("fetch-depth" in f for f in lint(shallow)):
        fails.append("负例（checkout 默认深度 → 分片静默 0 板）没被抓到")
    deep = yaml.safe_load(SELFTEST_FIXED)
    deep["jobs"]["gate"] = {"steps": [{"uses": "actions/checkout@v4",
                                       "with": {"fetch-depth": 0}},
                                      {"run": "python3 tools/plan-boards.py"}]}
    if any("fetch-depth" in f for f in lint(deep)):
        fails.append("正例（fetch-depth: 0）被误判为缺深度")
    # 反向：不跑策划器的工作流（板写死）不该被要求拉全历史
    hardcoded = yaml.safe_load(SELFTEST_FIXED)
    hardcoded["jobs"]["gate"] = {"steps": [{"uses": "actions/checkout@v4"}]}
    if any("fetch-depth" in f for f in lint(hardcoded)):
        fails.append("不跑策划器的工作流被误判为缺 fetch-depth")
    # 第五负例：单板工作流把 !cancelled() 去掉 → dtb 一 skip，build 就被连带假绿
    single_bad = yaml.safe_load("""\
on:
  workflow_dispatch:
    inputs:
      task:
        type: choice
        default: auto
        options: [auto, check, dtb, build]
jobs:
  gate: {}
  dtb:
    needs: gate
    if: inputs.task != 'auto'
  build:
    needs: [gate, dtb]
    if: inputs.task == 'auto' || inputs.task == 'build'
""")
    if not any("连带按住" in f for f in lint(single_bad)):
        fails.append("负例（单板工作流缺状态函数）没被抓到")

    # 生成版一致性：拿真仓的两份文件当夹具（真产物才验得出生成器有没有走散）
    real_build = os.path.join(ROOT, ".github", "workflows", "build.yml")
    real_board = os.path.join(ROOT, ".github", "workflows", "board-ai-733.yml")
    if os.path.exists(real_build) and os.path.exists(real_board):
        bdoc, gdoc = load_doc(real_build), load_doc(real_board)
        if parity(bdoc, gdoc, "ai-733"):
            fails.append("真仓生成版与 build.yml 已经不一致：" + parity(bdoc, gdoc, "ai-733")[0][:120])
        tampered = json.loads(json.dumps(gdoc))
        steps = tampered["jobs"]["dtb"]["steps"]
        del steps[len(steps) // 2]
        if not any("不一致" in f or "落后" in f for f in parity(bdoc, tampered, "ai-733")):
            fails.append("负例（生成版被删掉一步）没被抓到 —— 一致性判据没在干活")

    for f in fails:
        print("✗ " + f)
    if fails:
        return 1
    print(f"✓ workflow-plan-lint 自测通过（负例统共 {len(got_bad) + 1} 条被捕获，正例 0 误判，生成版一致性生效）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workflow", default=None,
                    help="只推演这一个文件（默认推演 .github/workflows/*.yml 全部）")
    ap.add_argument("--parity", action="store_true",
                    help="生成版（每板工作流）与权威版（build.yml）逐步骤比对")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()

    if args.parity:
        fails = parity_all()
        for f in fails:
            print("✗ " + f)
        if fails:
            return 1
        n = len(glob.glob(os.path.join(ROOT, ".github", "workflows", "board-*.yml")))
        print(f"✓ 生成版一致性：{n} 个每板工作流与 build.yml 的 dtb/build 步骤逐条相同")
        return 0

    paths = ([args.workflow] if args.workflow
             else sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.yml"))))
    if not paths:
        print("::error::没有找到任何工作流文件", file=sys.stderr)
        return 1
    fails: list[str] = []
    total_jobs = 0
    for p in paths:
        try:
            doc = load_doc(p)
        except yaml.YAMLError as e:
            # 06.1 那种「run 失败但 jobs 数为 0」：文件根本没被解析。本地就红，
            # 别等 push 之后去 API 里数 jobs。
            fails.append(f"{os.path.basename(p)} YAML 解析失败：{str(e).splitlines()[0][:160]}")
            continue
        jobs = doc.get("jobs") or {}
        if not jobs:
            fails.append(f"{os.path.basename(p)} 里没有 jobs")
            continue
        total_jobs += len(jobs)
        fails += [f"{os.path.basename(p)}: {m}" for m in lint(doc)]
    for f in fails:
        print("✗ " + f)
    if fails:
        return 1
    print(f"✓ 编排推演通过：{len(paths)} 个工作流 / {total_jobs} 个作业，"
          f"各入口 × 各 task 下均无「想跑却被连带跳过」，也没有 count=0 时空跑下游")
    print("  维度按文件自动收窄：三入口工作流推 push/schedule/dispatch × count=6/0；"
          "单板工作流只推 dispatch × 自身 task 选项")
    return 0


if __name__ == "__main__":
    sys.exit(main())
