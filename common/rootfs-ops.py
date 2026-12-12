#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rootfs-ops.py —— rootfs 侧三件事的唯一实现：mask 服务 / 注入板级件 / 锚 fstab。

四个板仓原先各抄一份，抄出过两次真实事故：

① mask 只查 `*.service` 文件 → `exim4` 只有 SysV `/etc/init.d/exim4`，
   「查不到」= 「不动」，于是每次开机 systemd-sysv-generator 现场生成
   exim4.service 并 start，直接 failed（TLS 证书报错）。
   ⇒ 判定必须同时看 unit（三处路径）与 SysV 脚本；命中任一处就要写 /dev/null 链。

② 「顺手把也没用的服务关掉」→ 有人把 pwm-fancontrol 一起 mask，
   风扇彻底不转（H88K/T68M 都踩过阴影）。⇒ 契约必须给 must_not_mask，
   而且这条是**负向断言**：mask 之后还要回头看它没被 mask。

子命令
------
  mask <root_mnt> --mask a,b --keep x,y
  inject <root_mnt> --spec 'src|dst|mode' ...
  enable <root_mnt> --unit u.service --wants multi-user.target.wants
  fstab <root_mnt> --uuid UUID          # / 项锚到 UUID；无 / 项则不动
  assert <root_mnt> --mask a,b --must-not-mask x --unit u.service --path /usr/local/sbin/x
"""
from __future__ import annotations

import argparse
import os
import sys

UNIT_DIRS = ("etc/systemd/system", "usr/lib/systemd/system", "lib/systemd/system")
# systemd 认识的单元后缀；裸名（exim4 / nut-monitor）要按规则补成 .service
UNIT_SUFFIXES = (".service", ".socket", ".timer", ".mount", ".target", ".path", ".slice", ".scope")


def die(msg):
    print(f"✗ {msg}", file=sys.stderr)
    sys.exit(1)


def canon(u: str) -> str:
    """把契约里的裸服务名补成真正的单元名。

    契约写 `mask = ["nut-monitor", "exim4"]` 是人话，但文件系统里叫
    `nut-monitor.service` / `/etc/init.d/exim4`。按原样去 stat 会「查不到」，
    而「查不到」在 mask 逻辑里等于「不动」—— 那就是 exim4 每开机 failed 的成因。
    """
    return u if u.endswith(UNIT_SUFFIXES) else u + ".service"


def unit_files(root: str, u: str) -> list:
    """该服务在镜像里**原生**存在的位置（unit 三路径 + SysV 脚本）；已 masked 的不算。

    已经写 /dev/null 链的，连 SysV 脚本也不再算「存在」——
    systemd 看到 `etc/systemd/system/<x>.service → /dev/null` 就不会再让
    systemd-sysv-generator 现场生成同名单元。少了这一条，重复 mask 会把
    已 masked 的 SysV 服务判成「新出现的服务」，自证永远过不了（Linux 上必现，
    Windows 因为建不了 symlink 反而看不出来 —— 这正是负例自测存在的理由）。
    """
    c = canon(u)
    if os.path.islink(os.path.join(root, "etc/systemd/system", c)):
        return []
    out = []
    for d in UNIT_DIRS:
        p = os.path.join(root, d, c)
        if os.path.isfile(p) and not os.path.islink(p):
            out.append(p)
    sv = os.path.join(root, "etc/init.d", c.rsplit(".", 1)[0])
    if os.path.isfile(sv) and not os.path.islink(sv):
        out.append(sv)
    return out


def unit_exists(root: str, u: str) -> bool:
    return bool(unit_files(root, u))


def cmd_mask(a) -> int:
    masked, skipped = [], []
    for u in [x for x in a.mask.split(",") if x]:
        dst0 = os.path.join(a.root, "etc/systemd/system", canon(u))
        # 已经 mask 过（重复装配/增量构建）：算已完成，别报成「不在镜像里」
        if os.path.islink(dst0) and os.readlink(dst0) == "/dev/null":
            masked.append(canon(u))
            continue
        if unit_exists(a.root, u):
            os.makedirs(os.path.join(a.root, "etc/systemd/system"), exist_ok=True)
            # 链名必须是**完整单元名**（exim4 → exim4.service），否则 systemd 不认这条 mask
            dst = os.path.join(a.root, "etc/systemd/system", canon(u))
            if os.path.islink(dst):
                os.unlink(dst)
            elif os.path.exists(dst):
                # /etc 下的**同名真件**：基镜像自己就放了一份（K1 的 pwm-fancontrol 就是）。
                # 直接 symlink 会 FileExistsError（run 48957774715 实测），所以先把真件
                # 挪到 .masked-disabled 备份 —— mask 的语义是"不让它启动"，不是"把原始
                # unit 弄丢"：以后排查"这服务为什么起不来"还得看得到原件。
                bak = dst + ".masked-disabled"
                if os.path.exists(bak):
                    os.remove(bak)
                os.replace(dst, bak)
                print(f"  · {canon(u)} 的 /etc 同名真件已备份为 {os.path.basename(bak)}（mask 覆盖了它）")
            os.symlink("/dev/null", dst)
            masked.append(canon(u))
        else:
            skipped.append(u)
    for u in masked:
        print(f"  ✓ mask {u}")
    for u in skipped:
        print(f"  · {u} 不在镜像里（跳过）")
    for u in [x for x in a.keep.split(",") if x]:
        p = os.path.join(a.root, "etc/systemd/system", canon(u))
        if os.path.islink(p):
            die(f"{u} 被 mask 了 —— 它是本板必需服务（契约 must_not_mask）")
    return 0


def cmd_inject(a) -> int:
    for spec in a.spec:
        parts = spec.split("|")
        if len(parts) != 3:
            die(f"--spec 格式必须是 src|dst|mode，实得 {spec!r}")
        src, dst, mode = parts
        real = os.path.join(a.root, dst.lstrip("/"))
        os.makedirs(os.path.dirname(real), exist_ok=True)
        with open(src, "rb") as fi, open(real, "wb") as fo:
            fo.write(fi.read())
        os.chmod(real, int(mode, 8))
        if os.path.getsize(real) != os.path.getsize(src):
            die(f"注入 {dst} 后大小不符（写坏了）")
        if int(mode, 8) & 0o111 and not os.access(real, os.X_OK):
            die(f"注入 {dst} 后不可执行（mode={mode}）")
        print(f"  ✓ {dst} ← {os.path.basename(src)} (mode {mode})")
    return 0


def cmd_enable(a) -> int:
    wants = os.path.join(a.root, "etc/systemd/system", a.wants)
    os.makedirs(wants, exist_ok=True)
    # 链接必须指向**单元真实所在目录**：fnOS 把部分单元放在 /etc/systemd/system，
    # 一律链 /usr/lib/... 会得到一条指向不存在文件的死链，开机照样不启动（AI733 踩过）。
    unit = canon(a.unit)
    src = None
    for d in UNIT_DIRS:
        if os.path.isfile(os.path.join(a.root, d, unit)):
            src = f"/{d}/{unit}"
            break
    if not src:
        die(f"要 enable 的 {a.unit} 在镜像里不存在")
    link = os.path.join(wants, unit)
    if os.path.lexists(link):
        os.unlink(link)
    os.symlink(src, link)
    if os.readlink(link) != src:
        die(f"{a.unit} 的 wants 链接指向不对")
    print(f"  ✓ enable {unit} → {src}")
    return 0


def cmd_fstab(a) -> int:
    p = os.path.join(a.root, "etc/fstab")
    if not os.path.exists(p):
        print("  · rootfs 无 /etc/fstab（跳过）")
        return 0
    lines = open(p, encoding="utf-8", errors="surrogateescape").read().splitlines()
    out, seen, changed = [], False, []
    for ln in lines:
        f = ln.split()
        if f and not ln.lstrip().startswith("#") and len(f) >= 2 and f[1] == "/":
            seen = True
            want = "UUID=" + a.uuid
            if f[0] != want:
                changed.append((f[0], want))
                f[0] = want
                ln = " ".join(f)
        out.append(ln)
    with open(p, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write("\n".join(out) + ("\n" if out else ""))
    if not seen:
        print("  · fstab 无 / 项（保持原样）")
    for old, new in changed:
        print(f"  ✓ fstab / 项 {old} → {new}")
    if not changed and seen:
        print(f"  · fstab / 项已是 UUID={a.uuid}")
    return 0


def cmd_assert(a) -> int:
    bad = 0
    for u in [x for x in a.mask.split(",") if x]:
        p = os.path.join(a.root, "etc/systemd/system", canon(u))
        link_ok = os.path.islink(p) and os.readlink(p) == "/dev/null"
        # 自证只对「镜像里确实存在该服务」的情形生效：不存在就是不必 mask
        if not link_ok and unit_exists(a.root, u):
            print(f"✗ {u} 存在于镜像但未真正 masked", file=sys.stderr)
            bad = 1
    for u in [x for x in a.must_not_mask.split(",") if x]:
        p = os.path.join(a.root, "etc/systemd/system", canon(u))
        if os.path.islink(p) and os.readlink(p) == "/dev/null":
            print(f"✗ {u} 被 mask 了 —— 本板必需服务被误关", file=sys.stderr)
            bad = 1
    for spec in a.path:
        rel, _, mode = spec.partition(":")
        real = os.path.join(a.root, rel.lstrip("/"))
        if not os.path.exists(real):
            print(f"✗ 自证：{rel} 未落盘", file=sys.stderr)
            bad = 1
        elif mode == "x" and not os.access(real, os.X_OK):
            print(f"✗ 自证：{rel} 不可执行", file=sys.stderr)
            bad = 1
    for spec in a.unit:
        wants, _, unit = spec.partition(":")
        link = os.path.join(a.root, "etc/systemd/system", wants, unit)
        if not os.path.islink(link):
            print(f"✗ 自证：{unit} 未 enable（wants 缺链）", file=sys.stderr)
            bad = 1
        elif not os.path.exists(os.path.join(a.root, os.readlink(link).lstrip("/"))):
            print(f"✗ 自证：{unit} 的链指向不存在的单元 {os.readlink(link)}", file=sys.stderr)
            bad = 1
    return bad


def selftest() -> int:
    """负例自测：在假 rootfs 树上把每个判据打红/打绿。

    Windows 下非特权进程不许建 symlink（WinError 1314），mask/enable 类用例会跳过并
    **显式报出跳过条数**（Linux CI 必跑）。跳过不等于通过 —— 宁可看见「跳过了 5 例」，
    也不要看见一行绿灯以为什么都验了。
    """
    import shutil
    import tempfile

    tmp = tempfile.mkdtemp(prefix="fn-rootfs-")
    fails, skipped = [], 0
    stat = {"pos": 0, "neg": 0}

    def mkroot(name):
        d = os.path.join(tmp, name)
        os.makedirs(os.path.join(d, "etc/systemd/system"), exist_ok=True)
        os.makedirs(os.path.join(d, "usr/lib/systemd/system"), exist_ok=True)
        os.makedirs(os.path.join(d, "etc/init.d"), exist_ok=True)
        return d

    def touch(p, content="", mode=0o644):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf-8").write(content)
        os.chmod(p, mode)

    def ns(**kw):
        return argparse.Namespace(**kw)

    def run(fn, a):
        import contextlib
        import io
        buf = io.StringIO()
        try:
            with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
                rc = fn(a)
        except SystemExit as e:
            rc = int(e.code or 0)
        return rc, buf.getvalue()

    HAS_SYMLINK = True
    try:
        probe = os.path.join(tmp, "_probe")
        os.symlink("/dev/null", probe)
        os.unlink(probe)
    except (OSError, NotImplementedError):
        HAS_SYMLINK = False

    try:
        # ① unit_exists 必须看得见 SysV（当年 exim4 事故的正解）
        d = mkroot("sysv")
        touch(os.path.join(d, "etc/init.d/exim4"))
        stat["pos"] += 1
        if not unit_exists(d, "exim4.service"):
            fails.append("unit_exists 看不见 SysV /etc/init.d/exim4（exim4 会每开机 failed）")
        # 已经是 /dev/null 链的 unit 不算「原生存在」，否则重复 mask 会被判成新增服务
        if HAS_SYMLINK:
            os.symlink("/dev/null", os.path.join(d, "etc/systemd/system/exim4.service"))
            if unit_exists(d, "exim4.service"):
                fails.append("已 masked 的 unit 仍被算作「存在」（重复 mask 判据会错）")
        else:
            skipped += 1

        # ② mask：命中才写链；keep 冲突必须判红
        if HAS_SYMLINK:
            d = mkroot("mask")
            touch(os.path.join(d, "etc/init.d/exim4"))
            touch(os.path.join(d, "usr/lib/systemd/system/pwm-fancontrol.service"))
            stat["pos"] += 1
            rc, out = run(cmd_mask, ns(root=d, mask="exim4,nut-monitor", keep="pwm-fancontrol"))
            if rc != 0:
                fails.append(f"mask 正例 rc={rc}（{out.strip()[:120]}）")
            p = os.path.join(d, "etc/systemd/system/exim4.service")
            if not (os.path.islink(p) and os.readlink(p) == "/dev/null"):
                fails.append("mask 没给 SysV-only 的 exim4 写 /dev/null 链")
            stat["neg"] += 1
            rc, out = run(cmd_mask, ns(root=d, mask="pwm-fancontrol", keep="pwm-fancontrol"))
            if rc == 0:
                fails.append("mask 掉了 must_not_mask 里的服务却通过了（风扇会被关）")

            # mask 必须能吃下「/etc 下已有同名真件」的形态：K1 基镜像自带
            # /etc/systemd/system/pwm-fancontrol.service，旧实现直接 os.symlink →
            # FileExistsError（run 48957774715 装配红在这里）。
            d2 = mkroot("mask-real-file")
            touch(os.path.join(d2, "etc/systemd/system/pwm-fancontrol.service"), "[Unit]\n")
            stat["pos"] += 1
            rc, out = run(cmd_mask, ns(root=d2, mask="pwm-fancontrol", keep=""))
            p2 = os.path.join(d2, "etc/systemd/system/pwm-fancontrol.service")
            if rc != 0 or not (os.path.islink(p2) and os.readlink(p2) == "/dev/null"):
                fails.append(f"mask 遇到 /etc 同名真件会炸（rc={rc}）：{out.strip()[:120]}")
            elif not os.path.exists(p2 + ".masked-disabled"):
                fails.append("mask 覆盖真件时没有留备份（原件丢了，以后没法排查）")
        else:
            skipped += 3

        # ③ enable 必须链到单元**真实**所在目录
        if HAS_SYMLINK:
            d = mkroot("enable")
            touch(os.path.join(d, "etc/systemd/system/foo.service"))     # 放在 etc 而不是 /usr/lib
            stat["pos"] += 1
            rc, out = run(cmd_enable, ns(root=d, unit="foo.service", wants="sysinit.target.wants"))
            if rc != 0:
                fails.append(f"enable 正例 rc={rc}（{out.strip()[:120]}）")
            link = os.path.join(d, "etc/systemd/system/sysinit.target.wants/foo.service")
            if not (os.path.islink(link) and os.readlink(link) == "/etc/systemd/system/foo.service"):
                fails.append(f"enable 链没指向单元真实目录（实得 {os.readlink(link) if os.path.islink(link) else '无链'}）")
            stat["neg"] += 1
            rc, _ = run(cmd_enable, ns(root=d, unit="nope.service", wants="sysinit.target.wants"))
            if rc == 0:
                fails.append("enable 不存在的单元却通过了")
        else:
            skipped += 2

        # ④ fstab：只锚 / 项，注释行与其它项一律不动
        d = mkroot("fstab")
        touch(os.path.join(d, "etc/fstab"),
              "# comment\n/dev/mmcblk0p3 / btrfs defaults 0 0\nUUID=OLD /boot ext4 defaults 0 2\n")
        stat["pos"] += 1
        rc, out = run(cmd_fstab, ns(root=d, uuid="NEW-UUID"))
        body = open(os.path.join(d, "etc/fstab"), encoding="utf-8").read()
        if rc != 0:
            fails.append("fstab 正例 rc≠0")
        if "UUID=NEW-UUID / btrfs" not in body:
            fails.append(f"fstab / 项没锚到新 UUID（实得：{body.strip()[:120]!r}）")
        if "UUID=OLD /boot" not in body:
            fails.append("fstab 把非 / 项也改了（/boot 不该动）")
        # 无 / 项 → 保持原样（官方由 boot.scr 给 root=）
        d2 = mkroot("fstab_no_root")
        touch(os.path.join(d2, "etc/fstab"), "UUID=X /data ext4 defaults 0 2\n")
        stat["pos"] += 1
        run(cmd_fstab, ns(root=d2, uuid="NEW"))
        if "/data" not in open(os.path.join(d2, "etc/fstab"), encoding="utf-8").read():
            fails.append("fstab 无 / 项时把文件改坏了")

        # ⑤ inject：大小与权限都要复核
        d = mkroot("inject")
        src = os.path.join(tmp, "tool.sh")
        touch(src, "#!/bin/sh\necho hi\n", 0o755)
        stat["pos"] += 1
        rc, out = run(cmd_inject, ns(root=d, spec=[f"{src}|/usr/local/sbin/tool.sh|0755"]))
        if rc != 0:
            fails.append(f"inject 正例 rc={rc}")
        real = os.path.join(d, "usr/local/sbin/tool.sh")
        if not os.path.exists(real):
            fails.append("inject 没落盘")
        elif os.path.getsize(real) != os.path.getsize(src):
            fails.append("inject 落盘大小不符")
        stat["neg"] += 1
        rc, _ = run(cmd_inject, ns(root=d, spec=[f"{src}|/tmp/x"]))     # 少一段
        if rc == 0:
            fails.append("inject --spec 格式错却通过了")

        # ⑥ assert：四条负向都必须红
        d = mkroot("assert")
        touch(os.path.join(d, "usr/lib/systemd/system/pwm-fancontrol.service"))
        touch(os.path.join(d, "usr/lib/systemd/system/nut-monitor.service"))
        touch(os.path.join(d, "usr/local/sbin/tool.sh"), "x", 0o644)     # 存在但不可执行
        stat["neg"] += 4
        rc, out = run(cmd_assert, ns(root=d, mask="nut-monitor", must_not_mask="",
                                     path=[], unit=[]))
        if rc == 0:
            fails.append("assert：服务存在却未 mask，没判红")
        if HAS_SYMLINK:
            os.symlink("/dev/null", os.path.join(d, "etc/systemd/system/pwm-fancontrol.service"))
            rc, _ = run(cmd_assert, ns(root=d, mask="", must_not_mask="pwm-fancontrol",
                                       path=[], unit=[]))
            if rc == 0:
                fails.append("assert：must_not_mask 被 mask，没判红")
            rc, _ = run(cmd_assert, ns(root=d, mask="", must_not_mask="",
                                       path=["/usr/local/sbin/tool.sh:x"], unit=[]))
            if rc == 0:
                fails.append("assert：注入件不可执行，没判红")
            # 死链：wants 链接指向不存在的单元
            wants = os.path.join(d, "etc/systemd/system/sysinit.target.wants")
            os.makedirs(wants, exist_ok=True)
            os.symlink("/usr/lib/systemd/system/ghost.service", os.path.join(wants, "ghost.service"))
            rc, _ = run(cmd_assert, ns(root=d, mask="", must_not_mask="",
                                       path=[], unit=["sysinit.target.wants:ghost.service"]))
            if rc == 0:
                fails.append("assert：enable 死链，没判红")
        else:
            skipped += 3
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for f in fails:
        print("✗ " + f, file=sys.stderr)
    if fails:
        return 1
    tail = f"，跳过 {skipped} 例（本平台无特权 symlink，Linux CI 必跑）" if skipped else ""
    print(f"✓ rootfs-ops 自测通过（正例 {stat['pos']} / 负例 {stat['neg']}{tail}）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser("mask")
    m.add_argument("root")
    m.add_argument("--mask", default="")
    m.add_argument("--keep", default="")

    i = sub.add_parser("inject")
    i.add_argument("root")
    i.add_argument("--spec", action="append", default=[])

    e = sub.add_parser("enable")
    e.add_argument("root")
    e.add_argument("--unit", required=True)
    e.add_argument("--wants", required=True)

    f = sub.add_parser("fstab")
    f.add_argument("root")
    f.add_argument("--uuid", required=True)

    s = sub.add_parser("assert")
    s.add_argument("root")
    s.add_argument("--mask", default="")
    s.add_argument("--must-not-mask", default="")
    s.add_argument("--path", action="append", default=[])
    s.add_argument("--unit", action="append", default=[])

    a = ap.parse_args()
    return {"mask": cmd_mask, "inject": cmd_inject, "enable": cmd_enable,
            "fstab": cmd_fstab, "assert": cmd_assert}[a.cmd](a)


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    sys.exit(main())
