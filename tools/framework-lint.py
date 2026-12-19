#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""framework-lint.py —— 「标准板骨架」判据

这个仓的目的不是"把七块板合到一起"，而是**把飞牛适配固化成一副骨架**：
以后来一块新板，照骨架填事实表就能出固件，不需要读别人的板目录去猜该写什么。
所以判据要判的不是"某块板能不能编"，而是**每块板长得是不是同一副样子**。

  飞牛线 = 官方基镜像 + 三件替换（与 iNextOS 整机构建是两条线，只共享板级事实）：
    ① u-boot 载荷  [17408, window)       —— 板级引导件，不碰母本 GPT
    ② 板级 DTB     p1 /dtb/rockchip/…    —— unifreq/linux-6.18.y 编出来的
    ③ 引导 env     p1 fnEnv.txt(±armbianEnv)
  rootfs / 内核 / 包源 / OTA 通道全部保持官方 —— 改 rootfs 等于造一个不能 OTA 的发行版。

骨架规则（六条，机器可判）：
  ① 目录骨架：每块板必须有 dts/ assets/ refs/ gates/ uboot/ docs/
  ② 入口固定：DTB 判据入口只能是 `gates/dts-gate.sh`（板内再拆 `dts-*.sh` 是自由，
     但契约 `[gates].dts` 只出现这一个名字 —— 否则新板照抄时不知道该抄哪个）
  ③ 说明在位：`docs/README.md`（板级索引）、`uboot/README.md` + `uboot/SHA256SUMS`
  ④ 事实表齐备：`board.toml` 的必填字段全在（缺一项就是"这块板跟别的板不一样"）
  ⑤ 内核口径：`[kernel].repo` 必须是飞牛树 unifreq/linux-6.18.y
     （与 iNextOS 的 linux-rk35xx-vendor 6.1 分属两条线，同一块板的 iommu compatible
      在两棵树里都不叫同一个名字 —— 互抄必翻车）
  ⑥ 载荷标准：`[payload].build` 必须是 `uboot`（仓内自建，不放预构建二进制），
     `[uboot]` 锁定主线 U-Boot tag / rkbin / 每 SoC 基础 defconfig / 配置片段；
     `boards/<id>/uboot/` 里只允许配置与说明，禁止 >1MiB 的 .bin/.img/.itb

明确**不判**的东西（否则就是拿判据替代思考）：
  · 板内静态判据的内容、hooks 里写什么 —— 那是板级自由，判据只管"槽位在不在"
  · `[meta].legacy` 板（T68M 是起点仓）允许有未达标项，但必须挂 `legacy_notes` 清单，
    由 `common/board.py verify` 强制 —— 本判据对 legacy 板只提"提示"，不提红。

用法：
  python3 tools/framework-lint.py             # 判全仓
  python3 tools/framework-lint.py --selftest  # 判据自测（假仓 8 例）
  python3 tools/framework-lint.py --matrix    # 打印七板达标矩阵（贴进文档用）
"""
from __future__ import annotations

import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "common"))
import board as B  # noqa: E402

REQ_DIRS = ("dts", "assets", "refs", "gates", "uboot", "docs")
FN_KERNEL = "unifreq/linux-6.18.y"
# 必填字段（值是 dotted path；None 表示"必须显式表态"由 board.py 管）
REQ_KEYS = (
    "id", "name", "soc", "model_id", "model_name",
    "kernel.repo", "kernel.ref",
    "dtb.name", "dtb.dts",
    "payload.build", "payload.offset", "payload.window", "payload.require_magic", "payload.pad",
    "uboot.source", "uboot.tag", "uboot.rkbin", "uboot.rkbin_ref",
    "uboot.defconfig", "uboot.defconfig_fragment", "uboot.dtb", "uboot.uboot_fragment",
    "base.repo", "base.tag", "base.asset", "base.label",
    "env.files", "env.set.soc", "env.set.extraargs", "env.unset",
    "assemble.mask", "assemble.must_not_mask",
    "assemble.remove_extlinux", "assemble.anchor_fstab",
    "gates.dts",
)


def dig(c, dotted):
    cur = c
    for p in dotted.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return None
        cur = cur[p]
    return cur


def check_board(bid, root=ROOT, boards_dir=None):
    """返回 (errs, notes)。errs 里带 board id 前缀。"""
    bd = os.path.join(boards_dir or os.path.join(root, "boards"), bid)
    errs, notes = [], []
    try:
        c = B.load(bid, boards_dir or os.path.join(root, "boards"))
    except Exception as e:                      # noqa: BLE001
        return ["[%s] board.toml 读不出来：%s" % (bid, e)], notes
    legacy = bool((c.get("meta") or {}).get("legacy"))

    # ① 目录骨架
    for d in REQ_DIRS:
        if not os.path.isdir(os.path.join(bd, d)):
            errs.append("[%s] 缺目录 %s/ —— 骨架七件套之一" % (bid, d))

    # ② 入口固定
    gd = dig(c, "gates.dts") or []
    if gd != ["gates/dts-gate.sh"]:
        errs.append("[%s] [gates].dts=%r —— 标准槽位只能是 [\"gates/dts-gate.sh\"]"
                    "（板内拆多少支 dts-*.sh 是自由，入口只能一个）" % (bid, gd))
    if not os.path.isfile(os.path.join(bd, "gates", "dts-gate.sh")):
        errs.append("[%s] 缺 gates/dts-gate.sh" % bid)

    # ③ 说明在位
    for rel in ("docs/README.md", "uboot/README.md", "uboot/SHA256SUMS"):
        if not os.path.isfile(os.path.join(bd, rel)):
            errs.append("[%s] 缺 %s" % (bid, rel))

    # ④ 事实表齐备
    miss = [k for k in REQ_KEYS if dig(c, k) in (None, "", [])]
    for k in miss:
        errs.append("[%s] 契约缺字段 [%s]" % (bid, k))

    # ⑤ 内核口径
    kre = dig(c, "kernel.repo") or ""
    if kre and FN_KERNEL not in kre:
        errs.append("[%s] [kernel].repo=%r 不是飞牛树 %s —— 飞牛线与 iNextOS 线不共享内核"
                    % (bid, kre, FN_KERNEL))

    # ⑥ 载荷标准 A：仓内自建 U-Boot，禁止预构建二进制
    if dig(c, "payload.build") != "uboot":
        errs.append("[%s] [payload].build=%r —— 标准 A 只接受 \"uboot\"（仓内自建，禁止预构建载荷）"
                    % (bid, dig(c, "payload.build")))
    if dig(c, "payload.file") or dig(c, "payload.url"):
        errs.append("[%s] [payload] 仍有 file/url —— 预构建载荷已废除，改用 build=\"uboot\"" % bid)
    for k in ("defconfig_fragment", "uboot_fragment"):
        f = dig(c, "uboot." + k) or ""
        if f and not f.startswith("uboot/"):
            errs.append("[%s] [uboot].%s=%r 必须在 uboot/ 下" % (bid, k, f))
    ubd = os.path.join(bd, "uboot")
    if os.path.isdir(ubd):
        for fn in os.listdir(ubd):
            fp = os.path.join(ubd, fn)
            if os.path.isfile(fp) and os.path.getsize(fp) > 1024 * 1024 and fn.endswith((".bin", ".img", ".itb", ".gz")):
                errs.append("[%s] uboot/%s 是预构建大件 —— 标准 A 要求仓内构建，只留配置/说明" % (bid, fn))

    # 名字自洽：dtb.name 的基名 == dts 文件名基名（两块真理源必须同名，否则编出来的
    # DTB 名与 env 的 fdtfile 对不上，而 p1 里两个文件都存在 —— 起不来时才看得出来）
    dn = dig(c, "dtb.name") or ""
    ds = dig(c, "dtb.dts") or ""
    if dn and ds:
        if os.path.splitext(os.path.basename(ds))[0] != os.path.splitext(os.path.basename(dn))[0]:
            errs.append("[%s] dtb.name=%r 与 dts=%r 基名不一致" % (bid, dn, ds))

    # 板名 == 目录名（contract-gate 也查一遍，这里保证框架自足）
    if dig(c, "id") and dig(c, "id") != bid:
        errs.append("[%s] id=%r 与目录名不一致" % (bid, dig(c, "id")))

    # ⑦ 钩子不许按 hooks/ 相对路径找板根件
    #   同一类坑复现两次：run #21 是 modules/src/maxio.c，2026-12-12 K1 整机首次真跑
    #   是 patches/wifi-6.18-port.patch。板级钩子住在 <board>/hooks/，所以
    #   `$(dirname "$0")/<dir>` 永远指向 hooks/<dir>（不存在）；合法写法只有
    #   `${FN_BOARD_DIR}/<dir>` 或 `$(dirname "$0")/../<dir>`。
    hooks_dir = os.path.join(bd, "hooks")
    if os.path.isdir(hooks_dir):
        for hf in sorted(os.listdir(hooks_dir)):
            if not hf.endswith(".sh"):
                continue
            for i, ln in enumerate(io.open(os.path.join(hooks_dir, hf), encoding="utf-8",
                                           errors="replace", newline=""), 1):
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                for d in ("modules", "patches", "assets", "dts", "refs", "gates", "uboot", "docs"):
                    if ('$(dirname "$0")/' + d) in s or ("pwd)/" + d) in s:
                        errs.append('[%s] hooks/%s:%d 按 hooks/ 相对路径找板根的 %s/ '
                                    '—— 应为 ${FN_BOARD_DIR}/%s 或 $(dirname "$0")/../%s'
                                    % (bid, hf, i, d, d, d))
                        break

    if legacy:
        notes.append("[%s] legacy 板（起点仓）：骨架缺口按 %s 的清单处理，不计入硬红"
                     % (bid, (c.get("meta") or {}).get("legacy_notes") or "legacy_notes"))
    return errs, notes


def boards_of(root=ROOT):
    d = os.path.join(root, "boards")
    if not os.path.isdir(d):
        return []
    return sorted(x for x in os.listdir(d) if os.path.isfile(os.path.join(d, x, "board.toml")))


def evaluate(root=ROOT):
    """返回 (hard_errs, soft_errs, notes)。legacy 板的缺口记 soft。"""
    hard, soft, notes = [], [], []
    for b in boards_of(root):
        try:
            c = B.load(b, os.path.join(root, "boards"))
        except Exception:                        # noqa: BLE001
            hard.append("[%s] board.toml 读不出来" % b)
            continue
        legacy = bool((c.get("meta") or {}).get("legacy"))
        e, n = check_board(b, root)
        notes += n
        (soft if legacy else hard).extend(e)
    return hard, soft, notes


def matrix(root=ROOT):
    cols = ("目录", "dts入口", "说明件", "字段", "内核", "载荷")
    rows = []
    for b in boards_of(root):
        c = B.load(b, os.path.join(root, "boards"))
        bd = os.path.join(root, "boards", b)
        ok = [
            all(os.path.isdir(os.path.join(bd, d)) for d in REQ_DIRS),
            (dig(c, "gates.dts") == ["gates/dts-gate.sh"]
             and os.path.isfile(os.path.join(bd, "gates", "dts-gate.sh"))),
            all(os.path.isfile(os.path.join(bd, r))
                for r in ("docs/README.md", "uboot/README.md", "uboot/SHA256SUMS")),
            all(dig(c, k) not in (None, "", []) for k in REQ_KEYS),
            FN_KERNEL in (dig(c, "kernel.repo") or ""),
            dig(c, "payload.build") == "uboot" and not dig(c, "payload.file")
            and bool(dig(c, "uboot.defconfig_fragment")),
        ]
        rows.append((b, bool((c.get("meta") or {}).get("legacy")), ok))
    w = max(len(r[0]) for r in rows) if rows else 4
    print("板".ljust(w), " ".join(c.rjust(6) for c in cols), "  成熟度")
    for b, legacy, ok in rows:
        print(b.ljust(w), " ".join(("  ✓   " if x else "  ✗   ") for x in ok),
              "  legacy" if legacy else "  标准")
    return fails_of_matrix(rows)


def fails_of_matrix(rows):
    return sum(1 for _, legacy, ok in rows if not legacy and not all(ok))


def selftest():
    import shutil
    import tempfile

    fails = []

    STUB = """\
id = "{bid}"
name = "T"
soc = "rk3588"
model_id = "M"
model_name = "M"

[kernel]
repo = "https://github.com/unifreq/linux-6.18.y.git"
ref = "main"

[board_json]
omit_reason = "自测"

[rknn]
omit_reason = "自测"

[dtb]
name = "rk3588-t.dtb"
dts = "dts/rk3588-t.dts"

[payload]
build = "uboot"
offset = 17408
window = 16777216
require_magic = ["RKNS@0x8000", "FIT@0x800000"]
pad = true

[uboot]
source = "https://github.com/u-boot/u-boot.git"
tag = "v2026.04"
rkbin = "https://github.com/rockchip-linux/rkbin.git"
rkbin_ref = "master"
defconfig = "generic-rk3588_defconfig"
defconfig_fragment = "uboot/defconfig.fragment"
dtb = "rockchip/rk3588-generic.dtb"
uboot_fragment = "uboot/uboot.fragment"

[base]
repo = "linyueweia/fnnas-base-images"
tag = "v1.0.0"
asset = "x.img.gz"
label = "X"

[env]
files = ["fnEnv.txt"]
unset = ["initrdfile"]
[env.set]
soc = "rk3588"
extraargs = "cma=256M"

[assemble]
remove_extlinux = true
anchor_fstab = true
mask = ["exim4"]
must_not_mask = ["pwm-fancontrol"]

[gates]
dts = ["gates/dts-gate.sh"]
"""

    def mk(root, bid, body=None, dirs=REQ_DIRS, files=None):
        bd = os.path.join(root, "boards", bid)
        for d in dirs:
            os.makedirs(os.path.join(bd, d), exist_ok=True)
        for rel in (files if files is not None else
                    ("gates/dts-gate.sh", "docs/README.md", "uboot/README.md", "uboot/SHA256SUMS",
                     "uboot/defconfig.fragment", "uboot/uboot.fragment")):
            p = os.path.join(bd, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            io.open(p, "w", encoding="utf-8").write("")
        io.open(os.path.join(bd, "board.toml"), "w", encoding="utf-8", newline="\n").write(
            body if body is not None else STUB.replace("{bid}", bid))
        return bd

    def run(root, bid):
        e, _ = check_board(bid, root)
        return " | ".join(e)

    t = tempfile.mkdtemp(prefix="fwl-")
    try:
        mk(t, "good")
        if run(t, "good"):
            fails.append("正例（完整骨架）被误判：%s" % run(t, "good"))

        def bad(tag, mutate, want):
            d = tempfile.mkdtemp(prefix="fwl-%s-" % tag, dir=t)
            shutil.rmtree(d)
            mk(t, tag)
            p = os.path.join(t, "boards", tag, "board.toml")
            s = io.open(p, encoding="utf-8").read()
            io.open(p, "w", encoding="utf-8", newline="\n").write(mutate(s))
            got = run(t, tag)
            if want not in got:
                fails.append("%s：没抓到（期望含 %r，实得 %r）" % (tag, want, got or "通过"))

        bad("baddtsg", lambda s: s.replace('dts = ["gates/dts-gate.sh"]', 'dts = ["gates/a.sh"]'),
            "标准槽位只能是")
        bad("badker", lambda s: s.replace("unifreq/linux-6.18.y", "linux-rk35xx-vendor"),
            "不是飞牛树")
        bad("nodtbname", lambda s: s.replace('name = "rk3588-t.dtb"\n', ""), "契约缺字段 [dtb.name]")
        bad("badpayload", lambda s: s.replace('build = "uboot"', 'build = "prebuilt"'),
            "[payload].build")
        bad("nosrc", lambda s: s.replace('defconfig = "generic-rk3588_defconfig"\n', ""),
            "契约缺字段 [uboot.defconfig]")
        bad("oldbin", lambda s: s.replace('build = "uboot"', 'file = "uboot/p.bin"'),
            "预构建")
        bad("mismatch", lambda s: s.replace('dts = "dts/rk3588-t.dts"', 'dts = "dts/other.dts"'),
            "基名不一致")

        # ⑦ 钩子按 hooks/ 相对路径找板根件 → 红（run #21 与 K1 整机首跑两次复现）
        mk(t, "badhook")
        hp = os.path.join(t, "boards", "badhook", "hooks")
        os.makedirs(hp, exist_ok=True)
        io.open(os.path.join(hp, "x.sh"), "w", encoding="utf-8", newline="\n").write(
            '#!/bin/bash\nP="$(cd "$(dirname "$0")" && pwd)/patches/a.patch"\n')
        got = run(t, "badhook")
        if "按 hooks/ 相对路径" not in got:
            fails.append("钩子按 hooks/ 相对路径找 patches/：没抓到（实得 %r）" % (got or "通过"))
        io.open(os.path.join(hp, "x.sh"), "w", encoding="utf-8", newline="\n").write(
            '#!/bin/bash\nP="${FN_BOARD_DIR}/patches/a.patch"\nQ="$(dirname "$0")/../modules/a.c"\n')
        got = run(t, "badhook")
        if "按 hooks/ 相对路径" in got:
            fails.append("合法写法（FN_BOARD_DIR / ../）被误判：%s" % got)

        # 目录骨架：删掉 refs/ 必须红
        d = tempfile.mkdtemp(prefix="fwl-nodir-", dir=t)
        mk(t, "nodir2")
        shutil.rmtree(os.path.join(t, "boards", "nodir2", "refs"))
        got = run(t, "nodir2")
        if "缺目录 refs/" not in got:
            fails.append("缺 refs/ 目录：没抓到（实得 %r）" % (got or "通过"))

        # legacy 板：同样的缺口只记 soft，不进 hard
        mk(t, "legacy1", body=STUB.replace("{bid}", "legacy1")
           .replace("[env]", '[meta]\nlegacy = true\nlegacy_notes = "docs/x.md"\n\n[env]'))
        shutil.rmtree(os.path.join(t, "boards", "legacy1", "refs"))
        hard, soft, _ = evaluate(t)
        if any("legacy1" in e for e in hard):
            fails.append("legacy 板的缺口不该进 hard（应进 soft）")
        if not any("legacy1" in e for e in soft):
            fails.append("legacy 板的缺口没有进 soft（会被悄悄放过）")
    finally:
        shutil.rmtree(t, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print("✓ framework-lint 自测通过（正例 1 / 负例 8 / legacy 分流 2）")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if "--matrix" in argv:
        return 1 if matrix() else 0
    hard, soft, notes = evaluate()
    for n in notes:
        print("  ⓘ " + n)
    for e in soft:
        print("  ⚠ " + e)
    for e in hard:
        print("✗ " + e, file=sys.stderr)
    if hard:
        print("\n%d 处偏离标准骨架 —— 新板照抄时会不知道该抄哪个板" % len(hard), file=sys.stderr)
        return 1
    print("\n✅ 七板骨架一致（目录 / DTB 入口 / 说明件 / 事实表字段 / 内核口径 / 载荷标准 A）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
