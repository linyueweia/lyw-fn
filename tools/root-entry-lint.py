#!/usr/bin/env python3
# ==========================================================================
# tools/root-entry-lint.py —— 「需要 root 的脚本，必须自己解决提权」
#
# 为什么要有这条判据（2026-12-12 run #7）：
#   五块板的整机构建在同一处红：`losetup: ... failed to set up loop device:
#   Permission denied`。原因不是代码逻辑，是**装配脚本默认调用方会给 root**，
#   而 CI 作业以 runner 用户跑 —— 这条路从来没被跑过，所以没人发现。
#   「调用方记得加 sudo」不是判据，是约定；约定漏一次就是一次红灯。
#
# 判据（三条，全部机器可判）：
#   ① 任何在非注释行里用到 losetup / mount / umount 的 common/*.sh，
#      必须 source common/lib/need-root.sh 并调用 need_root "$@"；
#   ② 或者显式声明 `# root-guard: caller`（该脚本只由已提权的父脚本调用）；
#   ③ 同时带 --selftest 的脚本，提权必须发生在「自测提前退出」之后 ——
#      否则本地/CI 跑自测会先要 sudo，自测从此没人跑得起。
#
# 用法：
#   python3 tools/root-entry-lint.py            # 判本仓
#   python3 tools/root-entry-lint.py --selftest # 判据自身（假树，5 例）
# ==========================================================================
import io
import os
import re
import sys

NEED = ("losetup", "mount ", "umount ")
GUARD = re.compile(r"^\s*#\s*root-guard:\s*caller", re.M)
SELFTEST_EXIT = re.compile(r"--selftest.*\bexit\b|selftest\b.*\bexit\b")


def lines_of(path):
    return io.open(path, encoding="utf-8", errors="replace", newline="").read().splitlines()


def code_lines(path):
    """返回 [(行号, 文本)]，跳过注释与空行 —— 判据脚本自己的注释里必然出现危险串。"""
    out = []
    for i, ln in enumerate(lines_of(path), 1):
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        out.append((i, ln))
    return out


def check_tree(root):
    """返回 (errors, notes)。root 指仓根。"""
    errs, notes = [], []
    lib = os.path.join(root, "common", "lib", "need-root.sh")
    if not os.path.isfile(lib):
        return ["缺 common/lib/need-root.sh（提权实现本身没了，其余判据无从谈起）"], notes

    cdir = os.path.join(root, "common")
    for name in sorted(os.listdir(cdir)):
        if not name.endswith(".sh"):
            continue
        path = os.path.join(cdir, name)
        if not os.path.isfile(path):
            continue
        text = io.open(path, encoding="utf-8", errors="replace", newline="").read()
        code = code_lines(path)
        needs_root = [(n, t) for n, t in code if any(k in t for k in NEED)]
        if not needs_root:
            continue

        if GUARD.search(text):
            notes.append("%s：声明了 root-guard: caller，跳过（提权由调用方负责）" % name)
            continue

        if "need-root.sh" not in text or "need_root " not in text:
            errs.append(
                "%s 用到 %s（需要 root），但既没有 source common/lib/need-root.sh 并调用 "
                "need_root \"$@\"，也没有声明 `# root-guard: caller`\n"
                "     首个需要 root 的行：%d: %s"
                % (name, "/".join(k.strip() for k in NEED if any(k in t for _, t in needs_root)),
                   needs_root[0][0], needs_root[0][1].strip())
            )
            continue

        # ③ 自测必须先于提权
        call_line = None
        for i, ln in enumerate(lines_of(path), 1):
            if "need_root " in ln and not ln.strip().startswith("#"):
                call_line = i
                break
        sel_line = None
        for i, ln in enumerate(lines_of(path), 1):
            if SELFTEST_EXIT.search(ln) and not ln.strip().startswith("#"):
                sel_line = i
                break
        if sel_line is not None and call_line is not None and sel_line > call_line:
            errs.append(
                "%s 的 --selftest 提前退出在第 %d 行，晚于提权（第 %d 行）—— "
                "自测会先要 sudo，CI 的 gate 作业从此卡在权限上" % (name, sel_line, call_line)
            )
        else:
            notes.append("%s：用到 %s，已自备提权（第 %d 行）%s" % (
                name,
                "/".join(k.strip() for k in NEED if any(k in t for _, t in needs_root)),
                call_line or 0,
                "，自测在提权之前（第 %d 行）" % sel_line if sel_line else "，无自测分支",
            ))
    return errs, notes


# ── 判据自测：5 例（正 2 / 负 3），假树，不需要 root ────────────────────────
def selftest():
    import shutil
    import tempfile

    ok = bad = 0

    def sp(m):
        nonlocal ok
        ok += 1
        print("  ✓ " + m)

    def sf(m):
        nonlocal bad
        bad += 1
        print("  ✗ " + m)

    def mk(root, name, body):
        os.makedirs(os.path.join(root, "common", "lib"), exist_ok=True)
        io.open(os.path.join(root, "common", "lib", "need-root.sh"), "w", encoding="utf-8").write("# stub\n")
        io.open(os.path.join(root, "common", name), "w", encoding="utf-8", newline="\n").write(body)

    def fresh():
        return tempfile.mkdtemp(prefix="rel-")

    HOOK = 'source "$ROOT/common/lib/need-root.sh"\nneed_root "$@"\n'
    MOUNTY = 'LOOP="$(losetup -fP --show "$IMG")"\nmount "${LOOP}p1" "$MNT"\n'

    # ① 正例：用到 losetup 且自备提权
    t = fresh()
    mk(t, "good.sh", "#!/usr/bin/env bash\n" + MOUNTY + HOOK)
    e, _ = check_tree(t)
    (sp if not e else sf)("用到 losetup 且自备提权 → 绿")
    shutil.rmtree(t, ignore_errors=True)

    # ② 负例：用到 losetup 但没提权（这正是 run #7 的形态）
    t = fresh()
    mk(t, "naked.sh", "#!/usr/bin/env bash\n" + MOUNTY)
    e, _ = check_tree(t)
    (sp if e else sf)("用到 losetup 却没提权 → 红")
    shutil.rmtree(t, ignore_errors=True)

    # ③ 正例：显式声明由调用方提权（identity.sh 那种内部件）
    t = fresh()
    mk(t, "inner.sh", "#!/usr/bin/env bash\n# root-guard: caller\n" + MOUNTY)
    e, _ = check_tree(t)
    (sp if not e else sf)("声明 root-guard: caller → 跳过，不误报")
    shutil.rmtree(t, ignore_errors=True)

    # ④ 负例：自测在提权之后（自测会要 sudo）
    t = fresh()
    mk(t, "late.sh", "#!/usr/bin/env bash\n" + MOUNTY + HOOK +
       'if [[ "$*" == *--selftest* ]]; then echo t; exit 0; fi\n')
    e, _ = check_tree(t)
    (sp if e else sf)("--selftest 在提权之后 → 红")
    shutil.rmtree(t, ignore_errors=True)

    # ⑤ 正例：自测在提权之前
    t = fresh()
    mk(t, "early.sh", "#!/usr/bin/env bash\n" + MOUNTY +
       'if [[ "$*" == *--selftest* ]]; then echo t; exit 0; fi\n' + HOOK)
    e, _ = check_tree(t)
    (sp if not e else sf)("--selftest 在提权之前 → 绿")
    shutil.rmtree(t, ignore_errors=True)

    print()
    if bad == 0:
        print("✅ root-entry-lint 自测通过（判据会红）")
        return 0
    print("❌ root-entry-lint 自测失败：%d 项" % bad)
    return 1


def main(argv):
    if "--selftest" in argv:
        return selftest()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    errs, notes = check_tree(root)
    for n in notes:
        print("  ⓘ " + n)
    for e in errs:
        print("✗ " + e, file=sys.stderr)
    if errs:
        print("\n%d 处需要补提权（见 common/lib/need-root.sh 头部说明）" % len(errs), file=sys.stderr)
        return 1
    print("\n✅ 需要 root 的入口都已自备提权（%d 个文件）" % len(notes))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
