#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""board.py —— 飞牛线板级契约（boards/<id>/board.toml）的唯一读取入口。

为什么要有这一层
----------------
合仓前是 4 份 244~899 行的 `build-*-fnos.sh`，同一段「复制基镜像 / 注入载荷 /
挂 p1 写三件 / mask 服务 / 锚 fstab / gpt-fix / xz 打包」各写一遍。7 仓时代的
教训已经写明：同一件事有 N 份实现，就一定有 N-1 份正在漂移（H88K 的
board.json 曾与内联副本并存，CI 落地的是缺 fan 段那份）。

所以：**板级事实只许活在 board.toml**，装配脚本（common/assemble.sh）按契约
取参数，判据按契约复核。加一块板 = 加一个目录 + 一份 toml，不改任何脚本。

子命令
------
  python3 common/board.py boards                 # 列出全部板（供策划器/matrix）
  python3 common/board.py get <id> <dotted.key>   # 取单个值（shell 用）
  python3 common/board.py show <id>               # 整份契约（JSON）
  python3 common/board.py verify <id>             # 校验 schema + 实件在位
  python3 common/board.py selftest                # 负例自测

成熟度：`[meta].legacy = true` 的板是**历史起点仓**（偏离标准范式），
必须用 `[meta].legacy_notes` 指向一份待对齐清单；标准范式见 README「范式基线」。
"""
from __future__ import annotations

import json
import os
import re
import sys

try:
    import tomllib
except ImportError:  # pragma: no cover
    print("需要 python3.11+（tomllib）；CI 用 ubuntu-24.04 自带 3.12", file=sys.stderr)
    sys.exit(2)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOARDS = os.path.join(ROOT, "boards")

# 本脚本的 stdout 是 shell 的取值接口（`for b in $(board.py boards)` / `while read`）。
# Windows 下 print() 会写成 \r\n，$() 会把 \r 当 id 的一部分 →
# 表现为「板 id 变成 'ai-733\r'，找不到 board.toml」。这里统一钉死 \n。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(newline="\n")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):  # pragma: no cover
        pass

# 必填项：缺一个，装配/编译就会在某个不经意的分支里静默走错
REQUIRED = ("id", "name", "soc", "dtb", "kernel", "payload")


def bdir(bid, root=None):
    return os.path.join(root or BOARDS, bid)


def load(bid, root=None):
    p = os.path.join(bdir(bid, root), "board.toml")
    with open(p, "rb") as f:
        return tomllib.load(f)


def boards(root=None):
    d = root or BOARDS
    if not os.path.isdir(d):
        return []
    return sorted(x for x in os.listdir(d)
                  if os.path.isfile(os.path.join(d, x, "board.toml")))


def get(dotted, bid=None, root=None):
    """dotted 形如 'dtb.name' / 'env.set.soc'；缺键返回空串（调用方自行判空）。"""
    cfg = load(bid, root)
    cur = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return ""
        cur = cur[part]
    if isinstance(cur, (list, dict)):
        return json.dumps(cur, ensure_ascii=False)
    return "" if cur is None else str(cur)


def rel(bid, path, root=None):
    """把契约里的相对路径解析成绝对路径（相对板目录）。"""
    if not path:
        return ""
    if os.path.isabs(path):
        return path
    return os.path.join(bdir(bid, root), path)


def resolve_src(bid, src, root=None):
    """[[inject]].src 的解析：先按板目录，找不到再看仓根。**唯一实现**。

    root 是「boards 目录」（contract-gate 会传自己的临时 boards），仓根 = 它的上一级。

    为什么必须是唯一实现（2026-12-12 事故）：校验侧（problems）认仓根共享件，
    执行侧（assemble.sh）却只拼 boards/<id>/<src> —— 于是 gate 全绿，构建在
    「注入 fnos-fix-rknn-core.sh」上 FileNotFoundError。两份实现必然漂移。
    """
    base = os.path.abspath(root or BOARDS)
    repo_root = os.path.dirname(base)
    hit = os.path.join(bdir(bid, root), src)
    if not os.path.isfile(hit):
        hit = os.path.join(repo_root, src)
    return hit if os.path.isfile(hit) else ""


def problems(bid, root=None):
    """schema + 实件校验。返回人话清单（空 = 通过）。"""
    errs = []
    try:
        c = load(bid, root)
    except FileNotFoundError:
        return [f"缺 {os.path.join(bdir(bid, root), 'board.toml')}"]
    except Exception as e:  # noqa: BLE001
        return [f"board.toml 解析失败：{e}"]

    for k in REQUIRED:
        if k not in c:
            errs.append(f"缺 [{k}]")
    if errs:
        return errs

    if c["id"] != bid:
        errs.append(f"id={c['id']!r} 与目录名 {bid!r} 不一致"
                    f"（策划器/工作流都按目录名找板，不一致会在别处静默走错）")
    if not str(c["soc"]).startswith("rk35"):
        errs.append(f"soc={c['soc']!r} 不像 Rockchip SoC（本线只做 RK35xx）")

    # ── DTB：源文件必须在，产物名必须是 .dtb ────────────────────────────
    dtb = c["dtb"] or {}
    name = dtb.get("name", "")
    if not name.endswith(".dtb"):
        errs.append(f"[dtb].name={name!r} 必须以 .dtb 结尾")
    dts = dtb.get("dts", "")
    if not dts:
        errs.append("缺 [dtb].dts（板级 DTS 源）")
    elif not os.path.isfile(os.path.join(bdir(bid, root), dts)):
        errs.append(f"[dtb].dts={dts!r} 不存在")
    # Makefile 条目按 <名字>.dtb 登记，名字里带路径会静默不编（H88K 踩过）
    if "/" in name:
        errs.append(f"[dtb].name={name!r} 不能带路径（内核 Makefile 按裸名登记）")

    # ── 载荷：标准 A = 仓内自建 U-Boot（build="uboot"）；旧 file/url 形态保留兼容 ──
    p = c["payload"] or {}
    if p.get("build") == "uboot":
        ub = c.get("uboot") or {}
        for k in ("source", "tag", "rkbin", "rkbin_ref", "defconfig",
                  "defconfig_fragment", "dtb", "uboot_fragment"):
            if not ub.get(k):
                errs.append(f"[uboot].{k} 缺失 —— 自建 U-Boot 契约必须显式锁定")
        if ub.get("defconfig"):
            want = "generic-rk3568_defconfig" if str(c.get("soc")) == "rk3568" else "generic-rk3588_defconfig"
            if str(c.get("soc")) in ("rk3568", "rk3588") and ub["defconfig"] != want:
                errs.append(f"[uboot].defconfig={ub['defconfig']!r} 必须是 {want}（同 SoC 一套标准）")
        for k in ("defconfig_fragment", "uboot_fragment"):
            f = ub.get(k, "")
            if f and not os.path.isfile(os.path.join(bdir(bid, root), f)):
                errs.append(f"[uboot].{k}={f!r} 不存在")
        if p.get("file") or p.get("url") or p.get("sha256") or p.get("sha256_source"):
            errs.append("[payload] build=\"uboot\" 时不许再给 file/url/sha256 —— 载荷由仓内构建产生，旧预构建件已废除")
        if int(p.get("offset", 0)) != 17408:
            errs.append(f"[payload].offset={p.get('offset')} 必须是 17408（LBA34 = GPT 分区项区结束）")
        if int(p.get("window", 0)) <= 0:
            errs.append("[payload].window 必须 > 0")
        if not p.get("require_magic"):
            errs.append("[payload].require_magic 缺失 —— 自建 U-Boot 必须钉 RKNS/FIT 魔数")
        if p.get("pad") is not True:
            errs.append("[payload].pad 必须为 true —— 自建 u-boot-rockchip.bin 只到 FIT 尾部（约 9MB），"
                        "注入需显式补 0xFF 填满 16/32MiB 窗口，否则装配在注入步必红")
        p = {}   # 跳过旧载荷校验
    if not p:
        pass
    elif not (p.get("url") or p.get("file") or p.get("inherit_base")):
        errs.append("[payload] 三者必须给一个：url（仓外 pin）/ file（仓内）/ inherit_base（沿用基镜像自带引导件）")
    if p and not p.get("sha256") and not p.get("inherit_base"):
        errs.append("[payload].sha256 缺失 —— 载荷不做指纹校验等于不校验")
    if p and p.get("url") and "/raw/" not in p["url"] and "/releases/download/" not in p["url"]:
        errs.append("[payload].url 必须是可直取的 raw/release 地址（github.com/<owner>/<repo>/raw/<sha>/…）")
    # ── 载荷自洽：整合仓必须能独立出固件，兄弟仓删了也得活 ──────────────
    # 2026-12-12：五块板的 url 还指着 ai-ff/GF/lyw-hk/lyw-kf/xck-nas 的 raw，
    # 那些仓是「已删库」的兄弟仓 —— 以 url 为真相源的装配等于把产线挂在别人的坟头上。
    # 判据不是「注释里别出现旧仓名」（产地留痕有用），而是「运行时不许去旧仓取件」。
    if p and p.get("file") and p.get("url"):
        errs.append("[payload] file 与 url 同时给 —— 两个真相源必漂，仓内件在位就只留 file")
    if p and p.get("file"):
        pf = os.path.join(bdir(bid, root), p["file"])
        if not os.path.isfile(pf):
            errs.append(f"[payload].file={p['file']!r} 不在仓内（期望 boards/{bid}/{p['file']}）")
        elif os.path.getsize(pf) == 0:
            errs.append(f"[payload].file={p['file']!r} 是空文件")
    if p and p.get("url"):
        m = re.match(r"https?://github\.com/([^/]+)/([^/]+)/", p["url"])
        if m and m.group(1).lower() == "linyueweia" and m.group(2) != "fnnas-base-images":
            errs.append(f"[payload].url 指向旧板仓 linyueweia/{m.group(2)} —— 整合后该仓要删，"
                        f"把载荷搬进 boards/{bid}/uboot/ 并改用 file")
    off = int(p.get("offset", 0))
    win = int(p.get("window", 0))
    if p and not p.get("inherit_base"):
        if off != 17408:
            errs.append(f"[payload].offset={off} 必须是 17408（LBA34 = GPT 分区项区结束）")
        if win <= 0:
            errs.append("[payload].window 必须 > 0")

    # ── env：fdtfile 由装配器生成，契约里不许再写死一份 ────────────────
    env = c.get("env") or {}
    for f in env.get("files", []) or []:
        if "/" in f:
            errs.append(f"[env].files 里 {f!r} 只能是文件名（p1 根下）")
    if "fdtfile" in (env.get("set") or {}):
        errs.append("[env].set 里不许写 fdtfile —— 它由 [dtb].name 推导，写死必漂")
    if "kernelfile" in (env.get("set") or {}):
        errs.append("[env].set 里不许写 kernelfile —— 它由基镜像 p1 实况推导（写死会导致换基镜像必黑屏）")

    # ── 注入件：src 存在、dst 绝对、mode 三段 ──────────────────────────
    for i, item in enumerate(c.get("inject", []) or []):
        src = item.get("src", "")
        dst = item.get("dst", "")
        hit = resolve_src(bid, src, root) if src else ""
        if not hit:
            errs.append(f"[[inject]]#{i} src={src!r} 不存在（板目录与仓根都没找到）")
        if not dst.startswith("/"):
            errs.append(f"[[inject]]#{i} dst={dst!r} 必须是镜像内绝对路径")
        mode = str(item.get("mode", "0644"))
        if len(mode) != 4 or not mode.isdigit():
            errs.append(f"[[inject]]#{i} mode={mode!r} 必须是四位八进制（如 0755）")

    for i, item in enumerate(c.get("enable", []) or []):
        if not item.get("unit", "").endswith(".service"):
            errs.append(f"[[enable]]#{i} unit={item.get('unit')!r} 必须带 .service")
        if not item.get("wants", "").endswith(".wants"):
            errs.append(f"[[enable]]#{i} wants={item.get('wants')!r} 必须是 *.wants 目录名")

    # ── mask：必须提供反向断言清单（防止顺手把风扇关掉）────────────────
    asm = c.get("assemble") or {}
    if asm.get("mask") and not asm.get("must_not_mask"):
        errs.append("[assemble].must_not_mask 为空 —— 必须显式钉住「绝不能 mask」的服务"
                    "（H88K/T68M 都靠这条拦住「顺手把 pwm-fancontrol 也关掉」）")

    # ── 成熟度标记：legacy 板允许偏离标准范式，但必须写明偏离清单 ──────
    # 「标准范式」以 dc-a588（原 GF 仓）为基线：三件套 + 板级精简 DTS + 契约 + hooks。
    # legacy 是历史兼容能力（当前七板均已是标准板、无人使用）——若将来真有临时偏离，
    # 必须挂 legacy 标记并给出整改清单，否则下一个人会把它当模板抄。
    meta = c.get("meta") or {}
    if meta.get("legacy"):
        notes = meta.get("legacy_notes", "")
        if not notes:
            errs.append("[meta].legacy=true 但没给 legacy_notes（偏离清单文件）—— "
                        "没有清单的 legacy 板就是「看起来是标准，其实是例外」")
        elif not os.path.isfile(os.path.join(bdir(bid, root), notes)):
            errs.append(f"[meta].legacy_notes={notes!r} 不存在")

    # ── board.json：同样必须显式表态（有 files → 在位；没有 → 写理由）────────
    # 注意用 is None 判断段是否存在：`[board_json]` 里只剩注释时 tomllib 给的是 {}，
    # 而 {} 是假值 —— `or {}` 会把「写了段但没表态」误判成「没写段」，两条错误混成一条。
    bjsec = c.get("board_json")
    if bjsec is None:
        errs.append("缺 [board_json] —— 每块板都要表态：给 file，或不适用就写 omit_reason")
    else:
        bjf = bjsec.get("file")
        if bjf:
            if not os.path.isfile(os.path.join(bdir(bid, root), bjf)):
                errs.append(f"[board_json].file={bjf!r} 不在仓内")
        elif not bjsec.get("omit_reason"):
            errs.append("[board_json] 既没给 file 也没给 omit_reason —— 必须显式表态"
                        "（不适用就写理由，别沉默）")

    # ── NPU 钉核：板级差异只有一个字段，且必须与 DTB 形态一致（另由 rknn gate 复核）──
    # 框架要求显式表态（2026-12-12）：有 → core_mask；没有 → omit_reason。
    # 沉默 = 跳过，跳过 ≠ 通过 —— 七块板里有钉核的与单核不钉的并存，读者无从分辨
    # 「不需要」与「忘了写」。
    rk = c.get("rknn")
    if rk is not None:
        mask = rk.get("core_mask", "")
        if not mask and not rk.get("omit_reason"):
            errs.append("[rknn] 既没给 core_mask 也没给 omit_reason —— 必须显式表态"
                        "（不适用就写理由，别沉默）")
        if mask and mask not in ("all", "core0"):
            errs.append(f"[rknn].core_mask={mask!r} 只接受 'all'（三核聚合）或 'core0'（仅 core0）")
        bj = (c.get("board_json") or {}).get("npu") or []
        if mask and not bj:
            errs.append("[rknn] 声明了 core_mask，但 [board_json].npu 没写 —— "
                        "运行时脚本从 /boot/board.json 读它，缺了就会退回默认 all")

    # ── 门禁：至少一个 DTS 判据 ────────────────────────────────────────
    g = c.get("gates") or {}
    dts_gates = g.get("dts") or []
    if not dts_gates:
        errs.append("缺 [gates].dts —— 没有判据的 DTB 等于没验")
    for gp in dts_gates:
        if not os.path.isfile(os.path.join(bdir(bid, root), gp)):
            errs.append(f"[gates].dts 里的 {gp!r} 不存在")
    # 媒体簇对标（同 SoC 官方参照件）：声明了就由 build-dtb.sh 统一跑，
    # 免得每块板各写一份 wrapper（两份副本必然漂移，合并前就有两份 parity 实现）
    ref = g.get("parity")
    if ref:
        if not os.path.isfile(os.path.join(bdir(bid, root), ref)):
            errs.append(f"[gates].parity={ref!r} 不存在（应是板内相对路径，如 refs/xxx-official.dtb）")
    al = g.get("parity_allowlist")
    if al and not os.path.isfile(os.path.join(bdir(bid, root), al)):
        errs.append(f"[gates].parity_allowlist={al!r} 不存在")
    if al and not ref:
        errs.append("[gates].parity_allowlist 给了但没有 [gates].parity（例外清单没有裁判对象）")
    # 板级特有静态判据（通用五类已由 common/repo-static.sh 统一覆盖）
    for gp in (g.get("repo") or []):
        if not os.path.isfile(os.path.join(bdir(bid, root), gp)):
            errs.append(f"[gates].repo 里的 {gp!r} 不存在")
    # 镜像侧板级追加判据（由 common/image-gate.sh ⑥ 调用）。
    # 声明了却不存在的后果比「没声明」更坏：image-gate 会 `bash "$BD/$EXTRA"` 直接
    # 报 not found，而那种红看起来像镜像坏了（2026-12-12 K1 六环迁移时差点这么干）。
    ie = g.get("image_extra")
    if ie and not os.path.isfile(os.path.join(bdir(bid, root), ie)):
        errs.append(f"[gates].image_extra={ie!r} 不存在")

    # ── 钩子：文件必须在 ────────────────────────────────────────────────
    for k, hp in (c.get("hooks") or {}).items():
        if hp and not os.path.isfile(os.path.join(bdir(bid, root), hp)):
            errs.append(f"[hooks].{k}={hp!r} 不存在")

    return errs


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "boards":
        for b in boards():
            print(b)
        return 0
    if cmd == "get":
        if len(argv) != 4:
            print("用法: board.py get <id> <dotted.key>", file=sys.stderr)
            return 2
        sys.stdout.write(get(argv[3], argv[2]))
        return 0
    if cmd == "resolve-src":
        # 给 assemble.sh 用：注入源的绝对路径，找不到就非 0（不静默回显原文）
        if len(argv) != 4:
            print("用法: board.py resolve-src <id> <src>", file=sys.stderr)
            return 2
        p = resolve_src(argv[2], argv[3])
        if not p:
            print("✗ 注入源不存在：boards/%s/%s 与仓根 %s 都没有"
                  % (argv[2], argv[3], argv[3]), file=sys.stderr)
            return 1
        print(p)
        return 0
    if cmd == "show":
        print(json.dumps(load(argv[2]), ensure_ascii=False, indent=2))
        return 0
    if cmd == "list":
        # 数组型键，一行一项（shell 里 while read 用；别用 tr 去拆 JSON，引号会出事）
        if len(argv) != 4:
            print("用法: board.py list <id> <key>", file=sys.stderr)
            return 2
        cfg = load(argv[2])
        cur = cfg
        for part in argv[3].split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        for x in (cur or []):
            print(x)
        return 0
    if cmd == "kv":
        # 字典型键，一行 k=v（契约里的 [env].set 这类）
        if len(argv) != 4:
            print("用法: board.py kv <id> <key>", file=sys.stderr)
            return 2
        cfg = load(argv[2])
        cur = cfg
        for part in argv[3].split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        for k, v in (cur or {}).items():
            print(f"{k}={v}")
        return 0
    if cmd == "verify":
        errs = problems(argv[2])
        for e in errs:
            print(f"✗ [{argv[2]}] {e}", file=sys.stderr)
        if errs:
            return 1
        print(f"✓ [{argv[2]}] 契约通过")
        return 0
    if cmd == "verify-all":
        bad = 0
        for b in boards():
            errs = problems(b)
            if errs:
                bad = 1
            for e in errs:
                print(f"✗ [{b}] {e}", file=sys.stderr)
        if bad:
            return 1
        print(f"✓ 全部 {len(boards())} 块板契约通过")
        return 0
    if cmd == "selftest":
        return selftest()
    print(f"未知子命令 {cmd}", file=sys.stderr)
    return 2


def selftest():
    """负例自测：每类致命走样都必须被判红，正例不许误红。

    这里刻意用临时仓造板，而不是扫真仓 —— 扫真仓的自测只能证明「当前恰好绿」，
    证明不了「坏了会红」（lyw-os 的 layout-lint 就栽过一次）。
    """
    import shutil
    import tempfile

    tmp = tempfile.mkdtemp(prefix="fn-board-")
    fails = []

    def mk(bid, mutate=None):
        """造一块板；mutate 是「把正确契约改成错误契约」的文本变换。

        负例必须靠变换文本产生 —— 直接写一份错契约，就只能证明「你写的那份错」，
        证明不了「任何这类错都红」。
        """
        d = os.path.join(tmp, bid)
        os.makedirs(os.path.join(d, "dts"), exist_ok=True)
        os.makedirs(os.path.join(d, "gates"), exist_ok=True)
        open(os.path.join(d, "dts", "x.dts"), "w").close()
        open(os.path.join(d, "gates", "dts-gate.sh"), "w").close()
        txt = f"""\
id = "{bid}"
name = "T"
soc = "rk3588"

[dtb]
name = "rk3588-t.dtb"
dts = "dts/x.dts"

[kernel]
repo = "unifreq/linux-6.18.y"
ref = "main"

[board_json]
omit_reason = "自测夹具：本板不适用 LED/风扇配置"

[payload]
url = "https://github.com/o/r/raw/abc/uboot/p.bin"
sha256 = "00"
offset = 17408
window = 16777216

[assemble]
mask = ["exim4"]
must_not_mask = ["pwm-fancontrol"]

[gates]
dts = ["gates/dts-gate.sh"]
"""
        if mutate:
            txt = mutate(txt)
        with open(os.path.join(d, "board.toml"), "w", encoding="utf-8") as f:
            f.write(txt)

    cnt = {"neg": 0}

    def check(label, bid, want_sub, mutate=None):
        cnt["neg"] += 1
        mk(bid, mutate)
        errs = " | ".join(problems(bid, tmp))
        if want_sub not in errs:
            fails.append(f"{label}：没抓到（期望含 {want_sub!r}，实得 {errs or '通过'!r}）")

    def drop_line(prefix):
        """删掉以 prefix 开头的行（用于「缺某一项」类负例）。"""
        def _f(t):
            keep = [ln for ln in t.splitlines() if not ln.startswith(prefix)]
            return "\n".join(keep) + "\n"
        return _f

    def sub(a, b):
        return lambda t: t.replace(a, b)

    try:
        mk("good")
        if problems("good", tmp):
            fails.append(f"正例被误判：{problems('good', tmp)}")
        check("id 与目录名不一致", "badid", "不一致",
              sub('id = "badid"', 'id = "something-else"'))
        check("载荷缺 sha256", "badsha", "sha256", drop_line("sha256"))
        # 逐个走样点：全部走「改文本」这条路（看见错契约能红 ≠ 任何这类错都能红）
        check("dtb.name 带路径", "baddtb", "不能带路径",
              sub('name = "rk3588-t.dtb"', 'name = "rockchip/rk3588-t.dtb"'))
        check("契约里写死 fdtfile", "badfdt", "fdtfile",
              sub("[gates]", '[env]\nset = { fdtfile = "x.dtb" }\n\n[gates]'))
        check("缺 must_not_mask", "badmask", "must_not_mask",
              sub('must_not_mask = ["pwm-fancontrol"]', ""))
        check("缺 DTS 判据", "badgate", "没验",
              sub('dts = ["gates/dts-gate.sh"]', "dts = []"))
        check("image_extra 声明了但不存在", "badimgx", "image_extra",
              sub("[gates]\ndts", '[gates]\nimage_extra = "gates/nope.sh"\ndts'))
        check("载荷偏移不是 17408", "badoff", "17408",
              sub("offset = 17408", "offset = 16384"))

        # ── 载荷自洽：整合仓必须能独立出固件（兄弟仓删了也得活）──────────────
        # 2026-12-12 实测走样：五块板的 url 全指着 ai-ff/GF/lyw-hk/lyw-kf/xck-nas 的
        # raw —— 那些仓马上要删，装配却还去那儿取件。判据必须能拦住这一整类。
        check("载荷 url 指向旧板仓", "oldurl", "旧板仓",
              sub("https://github.com/o/r/raw/abc/uboot/p.bin",
                  "https://github.com/linyueweia/lyw-hk/raw/abc/uboot/p.bin"))
        # 反例的另一面：基镜像产线仓（fnnas-base-images）是独立仓、不删，不许误红
        d_good_url = os.path.join(tmp, "baseurl")
        mk("baseurl",
           sub("https://github.com/o/r/raw/abc/uboot/p.bin",
               "https://github.com/linyueweia/fnnas-base-images/raw/abc/uboot/p.bin"))
        if any("旧板仓" in e for e in problems("baseurl", tmp)):
            fails.append("基镜像仓 url 被误判成旧板仓（fnnas-base-images 是独立产线，不删）")

        check("file 给了但件不在位", "nofile", "不在仓内",
              sub('url = "https://github.com/o/r/raw/abc/uboot/p.bin"',
                  'file = "uboot/nope.bin"'))
        check("file 与 url 同时给", "twosrc", "两个真相源",
              sub('url = "https://github.com/o/r/raw/abc/uboot/p.bin"',
                  'file = "uboot/p.bin"\nurl = "https://github.com/o/r/raw/abc/uboot/p.bin"'))
        # 正例：file 指到仓内实件（这一路必须绿，否则「件在位了还红」= 逼人回 url）
        os.makedirs(os.path.join(tmp, "okfile", "uboot"), exist_ok=True)
        open(os.path.join(tmp, "okfile", "uboot", "p.bin"), "wb").write(b"\0" * 16)
        mk("okfile", sub('url = "https://github.com/o/r/raw/abc/uboot/p.bin"',
                         'file = "uboot/p.bin"'))
        got = problems("okfile", tmp)
        if got:
            fails.append(f"仓内载荷正例被误判：{got}")
        # 空文件也是走样：在位但 0 字节 = 一个假件，装配到镜像里就是砖
        # （注意先造件再 check —— check 内部会造板并立刻断言）
        os.makedirs(os.path.join(tmp, "emptyfile", "uboot"), exist_ok=True)
        open(os.path.join(tmp, "emptyfile", "uboot", "empty.bin"), "wb").close()
        check("file 指向空文件", "emptyfile", "空文件",
              sub('url = "https://github.com/o/r/raw/abc/uboot/p.bin"',
                  'file = "uboot/empty.bin"'))

        # ── 框架要求：board_json / rknn 必须显式表态（沉默不算「不适用」）──────────
        check("缺 [board_json] 段", "nobj", "缺 [board_json]",
              sub('[board_json]\nomit_reason = "自测夹具：本板不适用 LED/风扇配置"\n\n', ""))
        check("board_json 既无 file 也无理由", "bjempty", "[board_json] 既没给 file",
              sub('omit_reason = "自测夹具：本板不适用 LED/风扇配置"', '# （删掉表态，看判据红不红）'))
        check("rknn 既无 core_mask 也无理由", "rkempty", "[rknn] 既没给 core_mask",
              sub("[assemble]", '[rknn]\n\n[assemble]'))

        # legacy 板必须给出偏离清单：没有清单的 legacy = 「看着标准，其实是例外」
        check("legacy 但没给偏离清单", "badlegacy", "legacy_notes",
              sub("[assemble]", '[meta]\nlegacy = true\n\n[assemble]'))
        check("legacy 清单文件不存在", "badlegacy2", "不存在",
              sub("[assemble]", '[meta]\nlegacy = true\nlegacy_notes = "docs/nope.md"\n\n[assemble]'))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print(f"✓ board.py 契约自测通过（正例 2 / 负例 {cnt['neg']}）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
