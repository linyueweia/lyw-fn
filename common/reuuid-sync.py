#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/reuuid-sync.py —— 换盘后把 p1 引导件里的旧 UUID/PARTUUID 同步成新值

为什么需要它（2026-12-11 AI733 实机事故）：
  官方基镜像的 p2 文件系统 UUID、p1/p2 的 PARTUUID 是**出厂固定值**。
  AI733 板载 eMMC 里若跑着同源系统（原厂 fnOS / 上一次烧的同一镜像），
  两个盘的 UUID / PARTUUID 完全相同 —— 内核按 `root=UUID=…` 或
  `root=PARTUUID=…` 找根分区时，可能挂到 eMMC 那一份：轻则起的是旧系统，
  重则 eMMC 那份被擦过，直接 `Waiting for root device` / 进 initramfs。
  对策只有一条：装配时就给本镜像换新 UUID + 新 PARTUUID，并且把 p1 里
  所有引用旧值的引导件同步改掉。

改什么：
  · 文本件（fnEnv.txt / boot.cmd / *.txt / *.cfg …）：等长字节替换
  · boot.scr（u-boot legacy uImage，magic 0x27051956）：替换 payload 后
    重算 data CRC（头 offset 24）与 header CRC（offset 4），否则 u-boot
    会以 "Bad header checksum" 拒绝执行 —— 那比不改还糟。

用法：
  python3 tools/reuuid-sync.py <p1挂载点> \
      --old-uuid <旧ext4 UUID> --new-uuid <新ext4 UUID> \
      [--old-partuuid <旧> --new-partuuid <新>]...
  python3 tools/reuuid-sync.py --selftest

替换是**等长**的（UUID/PARTUUID 都是 36 字符），不动文件长度、不动布局。
退出码：0=成功（含"0 处替换"），1=有 boot.scr 但头损坏，2=参数错。
"""
import os
import shutil
import struct
import sys
import tempfile
import zlib

UIMAGE_MAGIC = 0x27051956
HDR = 64


def crc32(b):
    return zlib.crc32(b) & 0xffffffff


def fix_uimage(data, pairs):
    """替换 uImage payload 中的旧值并重算 CRC；返回 (新数据, 替换次数)"""
    if len(data) < HDR or struct.unpack(">I", data[:4])[0] != UIMAGE_MAGIC:
        return data, None  # 不是 uImage
    size = struct.unpack(">I", data[12:16])[0]
    if HDR + size > len(data):
        return data, None  # 头/体长度不符，交给调用方报
    payload = data[HDR:HDR + size]
    new = payload
    n = 0
    for old, newv in pairs:
        ob, nb = old.encode(), newv.encode()
        if ob in new:
            n += new.count(ob)
            new = new.replace(ob, nb)
    if n == 0:
        return data, 0
    buf = bytearray(data)
    buf[HDR:HDR + size] = new
    struct.pack_into(">I", buf, 24, crc32(bytes(new)))  # data CRC
    buf[4:8] = b"\0\0\0\0"                              # header CRC 先清零
    struct.pack_into(">I", buf, 4, crc32(bytes(buf[:HDR])))
    return bytes(buf), n


def selftest():
    """自测：uImage 双 CRC 必须真的重算、文本件必须等长替换、坏头必须判红。"""
    ok = True

    def case(name, cond):
        nonlocal ok
        print("  %s %s" % ("✅" if cond else "❌", name))
        ok &= bool(cond)

    old_u = "11111111-2222-3333-4444-555555555555"
    new_u = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    old_p = "614e0000-0000-4000-8000-ffffffffffff"
    new_p = "99999999-0000-4000-8000-ffffffffffff"

    # ---- 1) 合成 legacy uImage：payload 里放旧 UUID + 旧 PARTUUID ----
    payload = (
        "setenv rootdev UUID=%s\nsetenv p1 PARTUUID=%s\n" % (old_u, old_p)
    ).encode()
    size = len(payload)
    hdr = bytearray(64)
    struct.pack_into(">I", hdr, 0, UIMAGE_MAGIC)
    hdr[4:8] = b"\0\0\0\0"
    struct.pack_into(">I", hdr, 8, 0)            # timestamp
    struct.pack_into(">I", hdr, 12, size)        # data size
    struct.pack_into(">I", hdr, 16, 0)           # load
    struct.pack_into(">I", hdr, 20, 0)           # entry
    hdr[24:28] = b"\0\0\0\0"
    struct.pack_into(">I", hdr, 24, crc32(payload))
    struct.pack_into(">I", hdr, 4, crc32(bytes(hdr)))
    img = bytes(hdr) + payload

    out, n = fix_uimage(img, [(old_u, new_u), (old_p, new_p)])
    case("uImage 替换处数 = 2", n == 2)
    case("uImage 长度不变（不 shift 布局）", len(out) == len(img))
    body = out[HDR:HDR + size]
    case("payload 已换新 UUID/PARTUUID",
         new_u.encode() in body and new_p.encode() in body
         and old_u.encode() not in body and old_p.encode() not in body)
    case("data CRC 重算正确",
         struct.unpack(">I", out[24:28])[0] == crc32(body))
    chk = bytearray(out)
    chk[4:8] = b"\0\0\0\0"
    case("header CRC 重算正确",
         struct.unpack(">I", out[4:8])[0] == crc32(bytes(chk[:HDR])))
    case("未改头时原 CRC 亦自洽（负例基线）",
         struct.unpack(">I", img[24:28])[0] == crc32(payload))

    # ---- 2) 坏头（data size 越界）必须返回 None，不静默改写 ----
    bad = bytearray(img)
    struct.pack_into(">I", bad, 12, size + 4096)
    _o, bn = fix_uimage(bytes(bad), [(old_u, new_u)])
    case("坏 uImage 头判红（返回 None）", bn is None)

    # ---- 3) 走 main()：混合目录（文本件 + uImage），旧值必须清零 ----
    tmp = tempfile.mkdtemp(prefix="reuuid-selftest-")
    try:
        open(os.path.join(tmp, "fnEnv.txt"), "w").write(
            "rootdev=UUID=%s\nptuuid=%s\nsoc=rk3588\n" % (old_u, old_p))
        open(os.path.join(tmp, "boot.scr"), "wb").write(img)
        open(os.path.join(tmp, "big.bin"), "wb").write(b"x" * 1024)
        rc = main([tmp, "--old-uuid=" + old_u, "--new-uuid=" + new_u,
                   "--old-partuuid=" + old_p, "--new-partuuid=" + new_p])
        case("main() 退出码 0", rc == 0)
        env = open(os.path.join(tmp, "fnEnv.txt")).read()
        case("文本件替换且保留其他键",
             new_u in env and "soc=rk3588" in env and old_u not in env)
        scr = open(os.path.join(tmp, "boot.scr"), "rb").read()
        case("boot.scr 换值后 CRC 仍有效",
             struct.unpack(">I", scr[24:28])[0] == crc32(scr[HDR:HDR + size]))
        case("无关文件未被改动",
             open(os.path.join(tmp, "big.bin"), "rb").read() == b"x" * 1024)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("[selftest] %s" % ("通过" if ok else "失败"))
    return 0 if ok else 1


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    root = args[0]
    if not os.path.isdir(root):
        print("✗ p1 挂载点不存在: %s" % root)
        return 2

    kv = {}
    for a in argv:
        if a.startswith("--old-uuid=") or a.startswith("--new-uuid="):
            k, v = a[2:].split("=", 1)
            kv[k] = v.strip()
        elif a.startswith("--old-partuuid=") or a.startswith("--new-partuuid="):
            k, v = a[2:].split("=", 1)
            kv.setdefault(k, []).append(v.strip())

    old_u, new_u = kv.get("old-uuid"), kv.get("new-uuid")
    if not old_u or not new_u:
        print("✗ 必须给 --old-uuid= 与 --new-uuid=")
        return 2
    if len(old_u) != len(new_u):
        print("✗ UUID 长度不一致（%d vs %d），无法等长替换" % (len(old_u), len(new_u)))
        return 2

    pairs = [(old_u, new_u)]
    old_ps = kv.get("old-partuuid", [])
    new_ps = kv.get("new-partuuid", [])
    if len(old_ps) != len(new_ps):
        print("✗ --old-partuuid 与 --new-partuuid 数量不一致")
        return 2
    for o, n in zip(old_ps, new_ps):
        if len(o) != len(n):
            print("✗ PARTUUID 长度不一致（%s vs %s）" % (o, n))
            return 2
        pairs.append((o, n))

    print("[reuuid] 旧值 → 新值：")
    for o, n in pairs:
        print("   %s → %s" % (o, n))

    total_files = replaced_files = total_hits = 0
    bad = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, root)
            try:
                if os.path.islink(path) or not os.path.isfile(path):
                    continue
                st = os.stat(path)
                if st.st_size > 64 * 1024 * 1024:  # 引导件不会这么大，防误伤内核
                    continue
                data = open(path, "rb").read()
            except OSError:
                continue
            total_files += 1

            if data[:4] == b"\x27\x05\x19\x56":
                out, n = fix_uimage(data, pairs)
                if n is None:
                    print("  ✗ %s：uImage 头与长度不符，拒绝改（请人工确认）" % rel)
                    bad = 1
                    continue
                if n:
                    open(path, "wb").write(out)
                    replaced_files += 1
                    total_hits += n
                    print("  ✓ %-28s uImage payload 替换 %d 处，CRC 已重算" % (rel, n))
                continue

            hits = 0
            new = data
            for o, nv in pairs:
                if o.encode() in new:
                    hits += new.count(o.encode())
                    new = new.replace(o.encode(), nv.encode())
            if hits:
                open(path, "wb").write(new)
                replaced_files += 1
                total_hits += hits
                print("  ✓ %-28s 替换 %d 处" % (rel, hits))

    print("[reuuid] 扫描 %d 个文件，改动 %d 个，共 %d 处" %
          (total_files, replaced_files, total_hits))
    if bad:
        print("✗ 有 boot.scr 无法安全改写，终止")
        return 1
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    sys.exit(main(sys.argv[1:]))
