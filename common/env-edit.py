#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""env-edit.py —— p1 引导环境文件的 read-modify-write（唯一实现）。

这条是飞牛线上最贵的一课（2026-10-27，T68M 刷进去必黑）：
把仓库里的静态 fnEnv.txt **整份覆盖**进 p1，里面写死
`kernelfile=vmlinuz-6.18.18.c951-trim`，而基镜像最新已经是 c1145 →
boot.scr 按名找不到内核 → 黑屏。所以：

  · 底稿永远是**镜像自带**的那份（官方键 verbosity/console/earlycon/rootdev…全保留）；
  · 只改该改的键：fdtfile 指本板 DTB、kernelfile 若失效则改成本板真实存在的那个；
  · initrdfile 必须没有（官方就是无 initrd 启动；乱加会喂野地址给 booti）。

用法
----
  env-edit.py <p1 挂载点>
      --files fnEnv.txt[,armbianEnv.txt]
      --fdtfile rockchip/rk3588-x.dtb
      [--kernel-name Image]        # 强制内核落在 boot.scr 会加载的名字上（并解 gzip）
      [--set k=v ...] [--unset k ...]
      [--require-present k]        # 断言某键必须被写到
      [--quiet]
"""
from __future__ import annotations

import argparse
import glob
import gzip
import os
import shutil
import sys

ORDER = ["verbosity", "bootlogo", "console", "earlycon", "extraargs",
         "kernelfile", "fdtfile", "initrdfile", "rootdev", "rootfstype"]


def kind(path: str) -> str:
    with open(path, "rb") as f:
        head = f.read(0x40)
    if head[:2] == b"\x1f\x8b":
        return "gzip"
    if head[0x38:0x3c] == b"ARM\x64":
        return "arm64"
    return "?"


def parse(path: str) -> dict:
    d = {}
    if not os.path.exists(path):
        return d
    for ln in open(path, encoding="utf-8", errors="replace"):
        t = ln.strip()
        if not t or t.startswith("#") or "=" not in t:
            continue
        k, v = t.split("=", 1)
        d.setdefault(k.strip(), v.strip())
    return d


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("boot_mnt")
    ap.add_argument("--files", default="fnEnv.txt")
    ap.add_argument("--fdtfile", required=True)
    ap.add_argument("--kernel-name", default="")
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--unset", action="append", default=[])
    ap.add_argument("--require-present", action="append", default=[])
    a = ap.parse_args()

    files = [x.strip() for x in a.files.split(",") if x.strip()]
    kerns = sorted(os.path.basename(x) for x in glob.glob(os.path.join(a.boot_mnt, "vmlinuz*")))
    if not kerns:
        print("✗ p1 里没有任何 vmlinuz* —— 基镜像异常，无从引导", file=sys.stderr)
        return 1

    # 内核落点：契约给了 kernel-name 就强制落到那个名字（boot.scr 只认它）
    if a.kernel_name:
        dst = os.path.join(a.boot_mnt, a.kernel_name)
        if not os.path.exists(dst):
            src = os.path.join(a.boot_mnt, kerns[0])
            k = kind(src)
            if k == "gzip":
                with gzip.open(src, "rb") as fi, open(dst, "wb") as fo:
                    shutil.copyfileobj(fi, fo, 1 << 20)
                print(f"  · p1 缺 {a.kernel_name}，从 {kerns[0]} 解压派生")
            else:
                shutil.copyfile(src, dst)
                print(f"  · p1 缺 {a.kernel_name}，从 {kerns[0]} 复制派生")
        if kind(dst) == "gzip":
            tmp = dst + ".raw"
            with gzip.open(dst, "rb") as fi, open(tmp, "wb") as fo:
                shutil.copyfileobj(fi, fo, 1 << 20)
            os.replace(tmp, dst)
            print(f"  · {a.kernel_name} 是 gzip，已解成裸 Image（booti 只吃裸 Image）")
        if os.path.getsize(dst) < 5 * 1024 * 1024:
            print(f"✗ {a.kernel_name} 只有 {os.path.getsize(dst)} B（<5MB，疑似占位件）", file=sys.stderr)
            return 1
        if kind(dst) != "arm64":
            print(f"✗ {a.kernel_name} 魔数不是 arm64 Image（booti 会直接失败）", file=sys.stderr)
            return 1
        kernel = a.kernel_name
    else:
        kernel = ""

    for fn in files:
        p = os.path.join(a.boot_mnt, fn)
        base = parse(p)
        kv = dict(base)
        for spec in a.set:
            k, _, v = spec.partition("=")
            kv[k] = v
        for k in a.unset:
            kv.pop(k, None)

        kv["fdtfile"] = a.fdtfile
        if kernel:
            kv["kernelfile"] = kernel
        else:
            ker = kv.get("kernelfile", "")
            if ker and os.path.exists(os.path.join(a.boot_mnt, ker)):
                pass                                   # 基镜像的 kernelfile 有效 → 原样保留
            else:
                kv["kernelfile"] = kerns[0]
                print(f"  ⚠ {fn}: kernelfile {ker!r} 在 p1 不存在 → 改为 {kerns[0]}")
        kv.pop("initrdfile", None)
        kv.setdefault("verbosity", "7")                # 起不来要看内核日志；基镜像默认 1 几乎静默

        seq = [k for k in ORDER if k in kv] + [k for k in kv if k not in ORDER]
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(f"{k}={kv[k]}" for k in seq) + "\n")
        print(f"  · {fn}: 保留底稿 {len(base)} 键，改 fdtfile/kernelfile，共 {len(seq)} 键")

        # 落盘后再读回来断言 —— 不信任刚才自己的写
        got = parse(p)
        if got.get("fdtfile") != a.fdtfile:
            print(f"✗ {fn}: fdtfile 落盘为 {got.get('fdtfile')!r}，期望 {a.fdtfile!r}", file=sys.stderr)
            return 1
        if "initrdfile" in got:
            print(f"✗ {fn}: 仍有 initrdfile（官方无 initrd 启动）", file=sys.stderr)
            return 1
        if not os.path.exists(os.path.join(a.boot_mnt, got.get("kernelfile", ""))):
            print(f"✗ {fn}: kernelfile={got.get('kernelfile')!r} 在 p1 不存在", file=sys.stderr)
            return 1
        for k in a.require_present:
            if k not in got:
                print(f"✗ {fn}: 缺 {k}", file=sys.stderr)
                return 1
        print("     " + "  ".join(f"{k}={got[k]}" for k in seq))

    return 0


def run(argv):
    """跑一次 main() 并抓输出；selftest 靠它把同一份判据打红/打绿。"""
    import contextlib
    import io
    old = sys.argv
    sys.argv = ["env-edit.py"] + argv
    buf = io.StringIO()
    rc = 0
    try:
        with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
            rc = main()          # main 是「返回值」风格，不是 sys.exit 风格
    except SystemExit as e:
        rc = int(e.code or 0)
    finally:
        sys.argv = old
    return rc, buf.getvalue()


def selftest() -> int:
    """负例自测（不需要镜像、不需要 root）。

    这段逻辑最贵的一课是「整份覆盖 fnEnv.txt」导致的黑屏，所以自测的重点不是
    「能不能写」，而是**底稿是否被保住**、**kernelfile 是否指向真实存在的内核**。
    """
    import shutil
    import tempfile

    tmp = tempfile.mkdtemp(prefix="fn-env-")
    fails = []
    stat = {"pos": 0, "neg": 0}

    def p1(name, env=None, kern=None):
        """造一个 p1 挂载点；kern 可以是 raw/gzip/junk。"""
        d = os.path.join(tmp, name)
        os.makedirs(d, exist_ok=True)
        if env is not None:
            open(os.path.join(d, "fnEnv.txt"), "w", encoding="utf-8").write(env)
        if kern:
            open(os.path.join(d, "vmlinuz-6.18.18.c951-trim"), "wb").write(kern)
        return d

    def kraw(size=6 << 20):
        b = bytearray(size)
        b[0x38:0x3c] = b"ARM\x64"
        return bytes(b)

    def kgz(size=6 << 20):
        return gzip.compress(kraw(size), 6)

    OFFICIAL = ("verbosity=1\nbootlogo=false\nconsole=both\nearlycon=uart8250,mmio32,0xfeb50000\n"
                "kernelfile=vmlinuz-6.18.18.c951-trim\nfdtfile=rockchip/rk3588-other.dtb\n"
                "initrdfile=/initrd.img\nrootdev=UUID=1234\nrootfstype=btrfs\n")

    def case(label, argv, want_rc, want_out=(), want_not=()):
        stat["pos" if want_rc == 0 else "neg"] += 1
        rc, out = run(argv)
        if rc != want_rc:
            fails.append(f"{label}：期望 rc={want_rc}，实得 rc={rc}（{out.strip()[:200]}）")
            return
        for s in want_out:
            if s not in out:
                fails.append(f"{label}：输出缺 {s!r}（实得 {out.strip()[:200]!r}）")
        for s in want_not:
            if s in out:
                fails.append(f"{label}：不该出现 {s!r}")

    try:
        # ① 正例：底稿必须被保住，只改该改的
        d = p1("good", OFFICIAL, kgz())
        case("正例（底稿带 initrdfile，kernelfile 指向不存在的名字）",
             [d, "--fdtfile", "rockchip/rk3588-x.dtb"], 0,
             want_out=["保留底稿 9 键", "kernelfile"])
        got = parse(os.path.join(d, "fnEnv.txt"))
        for k, v in (("verbosity", "1"), ("console", "both"), ("rootdev", "UUID=1234"),
                     ("rootfstype", "btrfs")):
            if got.get(k) != v:
                fails.append(f"底稿键被改了：{k}={got.get(k)!r}，期望 {v!r}")
        if got.get("fdtfile") != "rockchip/rk3588-x.dtb":
            fails.append(f"fdtfile 没改成契约值：{got.get('fdtfile')!r}")
        if "initrdfile" in got:
            fails.append("initrdfile 没被清掉（官方无 initrd 启动）")
        if got.get("kernelfile") != "vmlinuz-6.18.18.c951-trim":
            fails.append(f"kernelfile 被无故改掉：{got.get('kernelfile')!r}")

        # ② 底稿里 kernelfile 失效（文件不存在）→ 必须自动改成真实存在的那个
        d = p1("stale", "kernelfile=vmlinuz-9.9.9-gone\nfdtfile=rockchip/old.dtb\n", kgz())
        case("kernelfile 指向不存在的内核", [d, "--fdtfile", "rockchip/x.dtb"], 0,
             want_out=["在 p1 不存在 → 改为"])
        if parse(os.path.join(d, "fnEnv.txt")).get("kernelfile") != "vmlinuz-6.18.18.c951-trim":
            fails.append("失效 kernelfile 没被纠正")

        # ③ p1 里一个内核都没有 → 无从引导
        d = p1("nokern", "fdtfile=x\n")
        case("p1 里没有任何 vmlinuz*", [d, "--fdtfile", "rockchip/x.dtb"], 1,
             want_out=["没有任何 vmlinuz"])

        # ④ kernel-name：gzip 必须解成裸 Image，且大小/魔数都要对
        d = p1("kname", OFFICIAL, kgz())
        case("--kernel-name Image（从 gzip 派生并解压）",
             [d, "--fdtfile", "rockchip/x.dtb", "--kernel-name", "Image"], 0,
             want_out=["解压派生"])
        ip = os.path.join(d, "Image")
        if not os.path.exists(ip) or kind(ip) != "arm64":
            fails.append("Image 没派生成功或解压后不是裸 arm64")
        if parse(os.path.join(d, "fnEnv.txt")).get("kernelfile") != "Image":
            fails.append("kernelfile 没被钉到 Image（boot.scr 只认这个名字）")

        # ⑤ 占位件（<5MB）必须判红 —— 否则 booti 会喂半截内核
        d = p1("tiny", OFFICIAL, b"\0" * (1 << 20))
        case("--kernel-name Image 但源件只 1MB", [d, "--fdtfile", "x", "--kernel-name", "Image"], 1,
             want_out=["占位件"])

        # ⑥ 解出来不是 arm64 Image 必须判红
        d = p1("junk", OFFICIAL, gzip.compress(b"NOT-A-KERNEL" * 600_000, 6))  # 解出来 7.2MB：过大小门，魔数不对
        case("--kernel-name Image 但解出来不是 Image",
             [d, "--fdtfile", "x", "--kernel-name", "Image"], 1, want_out=["魔数不是 arm64"])

        # ⑦ --require-present 缺键必须判红
        d = p1("req", "fdtfile=x\n", kgz())
        case("--require-present soc 但底稿没有", [d, "--fdtfile", "x",
                                                 "--require-present", "soc"], 1, want_out=["缺 soc"])
        d = p1("req_ok", "fdtfile=x\n", kgz())
        case("--require-present soc 且 --set 给了", [d, "--fdtfile", "x",
                                                   "--set", "soc=rk3588",
                                                   "--require-present", "soc"], 0)

        # ⑧ --unset 生效，且多文件一次改完
        d = p1("multi", OFFICIAL, kgz())
        open(os.path.join(d, "armbianEnv.txt"), "w", encoding="utf-8").write(OFFICIAL)
        case("--files 两个文件 + --unset extraargs",
             [d, "--files", "fnEnv.txt,armbianEnv.txt", "--fdtfile", "rockchip/x.dtb",
              "--unset", "extraargs"], 0)
        for fn in ("fnEnv.txt", "armbianEnv.txt"):
            got = parse(os.path.join(d, fn))
            if got.get("fdtfile") != "rockchip/x.dtb":
                fails.append(f"{fn}: 多文件时 fdtfile 没写对")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    print(f"✓ env-edit 自测通过（正例 {stat['pos']} / 负例 {stat['neg']}）")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    sys.exit(main())
