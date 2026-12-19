#!/usr/bin/env python3
# ==========================================================================
# tools/firmware-name-lint.py —— 「产物文件名必须与整合前一致」
#
# 为什么要有这条判据（2026-12-12）：
#   合仓后 kickpi-k1 的 label 被写成全大写 KICKPI-K1，而整合前（旧仓 lyw-kf）
#   发布的是 fnos_Mainland-PE_arm_12_Kickpi-k1.img.xz。镜像内容一模一样，
#   但用户认不出这是同一块板，历史教程里的路径也全失效 —— 而且构建不报错。
#
# 判据：
#   ① 每块板的 [base].label 拼出的固件名，必须等于 tools/firmware-names.tsv 里登记的；
#   ② 每块板都必须在 TSV 里登记（新增板不登记 = 没人知道它该叫什么）；
#   ③ TSV 里不许出现仓里不存在的板（改了板 id 却忘了改表）。
#
# 用法：
#   python3 tools/firmware-name-lint.py
#   python3 tools/firmware-name-lint.py --selftest   # 判据自身（假树，4 例）
# ==========================================================================
import io
import os
import shutil
import sys
import tempfile

PREFIX = "fnos_Mainland-PE_arm_12_"


def read_tsv(path):
    """返回 {板 id: 固件基名}；跳过注释与空行。"""
    out = {}
    # utf-8-sig：Windows 编辑器/工具常给文件加 BOM，用 utf-8 读会让首行
    # 的 "#" 前面多一个 \ufeff，注释行就不再被当成注释。
    for ln in io.open(path, encoding="utf-8-sig", newline="").read().splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = ln.split("\t")
        if len(parts) < 2:
            raise SystemExit("✗ %s 格式不对（需要 <板>\\t<固件基名>）：%r" % (path, ln))
        out[parts[0].strip()] = parts[1].strip()
    return out


def label_of(board_toml):
    """从 board.toml 里取 [base].label。用 tomllib，不自己解析。"""
    import tomllib
    with open(board_toml, "rb") as f:
        d = tomllib.load(f)
    return (d.get("base") or {}).get("label")


def check_tree(root):
    """root = 仓根。返回 (errors, notes)。"""
    errs, notes = [], []
    tsv = os.path.join(root, "tools", "firmware-names.tsv")
    bdir = os.path.join(root, "boards")
    if not os.path.isfile(tsv):
        return ["缺 tools/firmware-names.tsv（整合前固件名的权威记录）"], notes

    want = read_tsv(tsv)
    have = sorted(d for d in os.listdir(bdir) if os.path.isfile(os.path.join(bdir, d, "board.toml")))

    for b in have:
        label = label_of(os.path.join(bdir, b, "board.toml"))
        if not label:
            errs.append("%s 缺 [base].label —— 产物文件名无从命名" % b)
            continue
        got = PREFIX + label
        if b not in want:
            errs.append(
                "%s 没在 tools/firmware-names.tsv 登记 —— 新增板必须先写明「整合前叫什么」"
                % b)
            continue
        if got != want[b]:
            errs.append(
                "%s 产物名 %s.img 与整合前不一致\n"
                "     整合前：%s.img（旧仓 Release 附件名）\n"
                "     现在：  %s.img\n"
                "     改法：board.toml 的 [base].label 改成 \"%s\""
                % (b, got, want[b], got, want[b][len(PREFIX):]))
        else:
            notes.append("%s → %s.img（与整合前一致）" % (b, got))

    for b in sorted(want):
        if b not in have:
            errs.append("firmware-names.tsv 里有 %s，但 boards/ 下没有这块板（表过期了）" % b)
    return errs, notes


def selftest():
    ok = bad = 0

    def sp(m):
        nonlocal ok
        ok += 1
        print("  ✓ " + m)

    def sf(m):
        nonlocal bad
        bad += 1
        print("  ✗ " + m)

    def fresh(label, tsv_body, extra_board=None):
        root = tempfile.mkdtemp(prefix="fwl-")
        os.makedirs(os.path.join(root, "boards", "b1"))
        os.makedirs(os.path.join(root, "tools"))
        io.open(os.path.join(root, "boards", "b1", "board.toml"), "w", encoding="utf-8").write(
            '[base]\nlabel = "%s"\n' % label)
        if extra_board:
            os.makedirs(os.path.join(root, "boards", extra_board))
            io.open(os.path.join(root, "boards", extra_board, "board.toml"), "w",
                    encoding="utf-8").write('[base]\nlabel = "X"\n')
        io.open(os.path.join(root, "tools", "firmware-names.tsv"), "w",
                encoding="utf-8", newline="\n").write(tsv_body)
        return root

    GOOD = "b1\tfnos_Mainland-PE_arm_12_Right\n"

    # ① 正例
    t = fresh("Right", GOOD)
    e, _ = check_tree(t)
    (sp if not e else sf)("label 与登记表一致 → 绿")
    shutil.rmtree(t, ignore_errors=True)

    # ② 负例：大小写被改（Kickpi-k1 → KICKPI-K1 的形态）
    t = fresh("RIGHT", GOOD)
    e, _ = check_tree(t)
    (sp if e else sf)("label 大小写被改 → 红")
    shutil.rmtree(t, ignore_errors=True)

    # ③ 负例：板存在但没登记
    t = fresh("Right", GOOD, extra_board="b2")
    e, _ = check_tree(t)
    (sp if e else sf)("新增板没在表里登记 → 红")
    shutil.rmtree(t, ignore_errors=True)

    # ④ 负例：表里有仓里没有的板（表过期）
    t = fresh("Right", GOOD + "ghost\tfnos_Mainland-PE_arm_12_Ghost\n")
    e, _ = check_tree(t)
    (sp if e else sf)("表里有不存在的板 → 红")
    shutil.rmtree(t, ignore_errors=True)

    print()
    if bad == 0:
        print("✅ firmware-name-lint 自测通过（判据会红）")
        return 0
    print("❌ firmware-name-lint 自测失败：%d 项" % bad)
    return 1


def main(argv):
    if "--selftest" in argv:
        return selftest()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    errs, notes = check_tree(root)
    for n in notes:
        print("  ✓ " + n)
    for e in errs:
        print("✗ " + e, file=sys.stderr)
    if errs:
        print("\n%d 处固件名与整合前不一致（用户拿到手会认不出是同一块板）" % len(errs),
              file=sys.stderr)
        return 1
    print("\n✅ 全部板固件名与整合前一致（%d 块）" % len(notes))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
