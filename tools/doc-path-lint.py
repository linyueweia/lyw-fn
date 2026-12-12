#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""doc-path-lint.py —— 文档里点名的仓内文件，必须真的在仓里

为什么要有这条判据（2026-12-12，fly-牛仓整合复查）：
  用户问「你到底有没有完整整合」，我按文件清单逐仓对了一遍 —— 代码与载荷是过来了，
  但**文档还在指着已经没搬过来的件**：
    · `boards/dc-a588/docs/DC-A588-fnOS-配方.md` 说「DTS 留档 refs/vendor-baseline/」，
      那份 vendor DTS 根本没搬进新仓 → 删掉旧仓（GF）后这条「留档」就是永久的空指针；
    · `boards/kickpi-k1/docs/TROUBLESHOOTING.md` 给了三条 `tools/offline-read/...`
      的实战命令，目录没搬 → 照文档操作的人第一步就 `No such file`；
    · `verify-fnos-bootchain.sh`（K1 六环引导链判据）在 REPO-MAP 里写着「CI 第 13 步」，
      新仓里没有这个文件 → 文档承诺的门禁其实不存在。
  这些都是「看起来整合完了」的假象：文件清单是对得上的（少的东西没人列），
  错的是**文档与事实的落差**。人靠文档用仓，文档指错就是仓错。

判据（机器可判，不靠人工巡检）：
  正文里的行内代码（`` `…` ``）若形如仓内路径（含 `/`，且首段是仓内顶层目录或
  末段带已知扩展名），则它必须在下列任一基线下存在：
    ① 仓根           ② 该文档所在目录      ③ 该文档所属板目录 boards/<id>/
  找不到 → 红，并打印 doc:line 与那条基线。

  故意跳过的形态（都不是「仓内文件」）：
    · 含 < > { } $ * ? | 或空格的 —— 占位符 / glob / 命令行
    · 以 / 或 ~ 开头的 —— 镜像内绝对路径（如 /usr/local/sbin/x.sh）
    · 含 :// 的 —— URL
    · 纯文件名（没有 /）—— 历史记录里常写旧仓的 `build-k1-fnos.sh`，那不指向本仓路径；
      真正要判的是「跨目录路径」，因为跨目录路径才是整合时最容易漏搬的那类

  允许例外：tools/doc-path-allowlist.txt，每行 `<路径>\t<理由>`。
  例外必须写理由 —— 没有理由的例外表，三个月后就是第二份真相。

用法：
  python3 tools/doc-path-lint.py             # 判全仓
  python3 tools/doc-path-lint.py --selftest  # 判据自测（假仓 6 例）
"""
from __future__ import annotations

import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TOP_DIRS = {
    "boards", "common", "tools", "docs", "templates", "scripts",
    ".github", "out", "dist",
    "refs", "assets", "dts", "gates", "hooks", "modules", "patches", "uboot",
}
EXTS = {
    ".sh", ".py", ".md", ".toml", ".yml", ".yaml", ".dtb", ".dts", ".dtsi",
    ".bin", ".gz", ".xz", ".json", ".service", ".timer", ".conf", ".txt",
    ".patch", ".ini", ".img", ".tmpl", ".tsv", ".c", ".h", ".ko", ".rules",
}
SKIP_CHARS = set("<>{} $*?|")
INLINE = re.compile(r"`([^`\n]+)`")
PATHLIKE = re.compile(r"^(\./)?[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-]+)+/?$")


def looks_like_span(s):
    if not s or len(s) > 160 or " " in s or "\t" in s:
        return False
    if any(c in SKIP_CHARS for c in s):
        return False
    if s.startswith(("/", "~")) or "://" in s or "@" in s:
        return False
    if s.startswith("."):          # 相对当前目录的写法，基线不定，不判
        return False
    return True


def is_repo_path(s):
    if not PATHLIKE.match(s) or "/" not in s.rstrip("/"):
        return False
    parts = [p for p in s.rstrip("/").split("/") if p]
    if not parts:
        return False
    if parts[0] in TOP_DIRS:
        return True
    return os.path.splitext(parts[-1])[1].lower() in EXTS


def bases_for(doc, root=ROOT):
    """文档里相对路径的候选基线：仓根、文档所在目录、所属板目录。

    再加一条：仓级文档（docs/*.md）里常按板内相对写法列件（`assets/board.json`、
    `refs/fnos-boot/boot.scr`），所以仓级文档还要试**每一块板的目录**。
    代价是「板内相对路径写错一个字」可能撞上另一块板的同名件而漏判 —— 可接受：
    这条判据要抓的是「整件没了/整个目录改名了」（dist/ → refs/、tools/x.sh → gates/x.sh），
    那类错在每块板里同时都不存在，一定会红。
    """
    out = [root, os.path.dirname(doc)]
    p = os.path.abspath(doc)
    segs = p.replace("\\", "/").split("/")
    if "boards" in segs:
        i = len(segs) - 1 - segs[::-1].index("boards")
        if i + 1 < len(segs):
            out.append("/".join(segs[: i + 2]))
    else:
        bdir = os.path.join(root, "boards")
        if os.path.isdir(bdir):
            out.extend(os.path.join(bdir, d) for d in sorted(os.listdir(bdir))
                       if os.path.isdir(os.path.join(bdir, d)))
    return out


def load_allowlist(root):
    p = os.path.join(root, "tools", "doc-path-allowlist.txt")
    allow = {}
    if not os.path.isfile(p):
        return allow
    for ln in io.open(p, encoding="utf-8-sig"):
        ln = ln.rstrip("\r\n")
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        bits = ln.split("\t")
        if len(bits) < 2 or not bits[1].strip():
            print("✗ allowlist 行缺理由（必须 <路径>\\t<理由>）：%r" % ln, file=sys.stderr)
            continue
        allow[bits[0].strip()] = bits[1].strip()
    return allow


def _rel(p, root):
    """relpath 的跨盘安全版：Windows 上仓在 D:、临时树在 C: 时 relpath 会抛 ValueError。"""
    try:
        return os.path.relpath(p, root).replace("\\", "/")
    except ValueError:
        return os.path.abspath(p).replace("\\", "/")


def check(root=ROOT):
    errs = []
    allow = load_allowlist(root)
    docs = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", "out", "node_modules", "__pycache__")]
        for f in files:
            if f.endswith((".md", ".markdown")):
                docs.append(os.path.join(dirpath, f))
    seen = 0
    for doc in sorted(docs):
        bases = bases_for(doc, root)
        for i, line in enumerate(io.open(doc, encoding="utf-8", errors="replace", newline=""), 1):
            # 代码块里的行跳过：示例代码（DTS/脚本片段）里 `foo/bar` 不是仓内路径
            for span in INLINE.findall(line):
                span = span.strip()
                if not looks_like_span(span) or not is_repo_path(span):
                    continue
                rel = span.rstrip("/")
                if rel in allow:
                    continue
                if any(os.path.exists(os.path.join(b, rel)) for b in bases):
                    seen += 1
                    continue
                errs.append("%s:%d 指向 `%s`，但仓里找不到（试过基线：%s）"
                            % (_rel(doc, root), i, span,
                               " / ".join(_rel(b, root) or "." for b in bases)))
    return errs, seen


def selftest():
    import shutil
    import tempfile

    fails = []

    def mk(tree, p, body=""):
        full = os.path.join(tree, p)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        io.open(full, "w", encoding="utf-8", newline="\n").write(body)

    def run(tree):
        e, _ = check(tree)
        return " | ".join(e)

    t = tempfile.mkdtemp(prefix="dpl-")
    try:
        mk(t, "docs/a.md", "见 `common/x.py`。\n")
        mk(t, "common/x.py")
        if run(t):
            fails.append("正例（路径存在）被误判：%s" % run(t))

        mk(t, "boards/b1/docs/b.md", "见 `gates/g.sh` 与 `assets/f.bin`。\n")
        mk(t, "boards/b1/gates/g.sh")
        mk(t, "boards/b1/assets/f.bin")
        if run(t):
            fails.append("板内相对路径（gates/ assets/）被误判：%s" % run(t))

        mk(t, "docs/c.md", "见 `common/nope.py`。\n")
        e = run(t)
        if "nope.py" not in e:
            fails.append("指向不存在的 common/x.py：没抓到")
        os.remove(os.path.join(t, "docs", "c.md"))

        mk(t, "docs/d.md", "镜像内 `/usr/local/sbin/x.sh`；占位符 `boards/<id>/uboot/x.bin`；"
                           "URL `https://github.com/a/b`；纯文件名 `build-k1-fnos.sh`。\n")
        e = run(t)
        if e:
            fails.append("镜像路径/占位符/URL/纯文件名被误判：%s" % e)
        os.remove(os.path.join(t, "docs", "d.md"))

        mk(t, "docs/e.md", "见 `tools/gone.sh`。\n")
        mk(t, "tools/doc-path-allowlist.txt", "# 注释\ntools/gone.sh\t历史记录，故意保留旧路径\n")
        if run(t):
            fails.append("allowlist 里的历史路径被误判：%s" % run(t))
        os.remove(os.path.join(t, "docs", "e.md"))

        # 例外行必须带理由：只写路径的那行不算数（否则例外表会变成第二份真相）
        mk(t, "docs/f.md", "见 `tools/gone.sh`。\n")
        mk(t, "tools/doc-path-allowlist.txt", "tools/gone.sh\n")
        import contextlib
        import io as _io
        _err = _io.StringIO()
        with contextlib.redirect_stderr(_err):
            e = run(t)
        if "gone.sh" not in e:
            fails.append("allowlist 行缺理由时，该路径仍应被判红（不许静默放行）")
        if "缺理由" not in _err.getvalue():
            fails.append("allowlist 行缺理由时，必须把这件事打出来（否则等于静默忽略）")
    finally:
        shutil.rmtree(t, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print("✓ doc-path-lint 自测通过（正例 2 / 负例 1 / 不误判 1 / allowlist 1）")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    errs, seen = check()
    for e in errs:
        print("✗ " + e, file=sys.stderr)
    if errs:
        print("\n%d 处文档指向仓里没有的东西 —— 要么把它搬进来，要么改文档口径，"
              "要么写进 tools/doc-path-allowlist.txt 并给理由" % len(errs), file=sys.stderr)
        return 1
    print("✅ 文档点名的仓内路径全部在位（%d 处已核对）" % seen)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
