#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""boot.scr / boot.cmd 契约解析 —— 装配和自证共用同一份判据

为什么必须有它（2026-12-11 实机「根本起不来」复盘）：
  fnOS/armbian 的 boot.scr 是**编译好的 uImage 脚本**，它到底读哪个 env 文件、
  加载哪个内核文件名、DTB 走什么路径，全写在脚本文本里，不会因为仓库里
  写了 `fnEnv.txt` 就改口径。实测取件（refs/fnos-boot/boot.cmd）读的是
  `${prefix}armbianEnv.txt`、内核是 `${prefix}Image` —— 只写 fnEnv.txt /
  只保留 vmlinuz 的镜像，两者都落空：rootdev 回落 /dev/mmcblk0p1、
  Image 加载失败，实机表现就是「找不到系统分区」/ 黑屏。

本工具只做解析，不猜：
  · 脚本来源：uImage（magic 0x27051956，脚本体前 8 字节是长度）或纯文本 .cmd
  · 输出（stdout，key=value 一行一条）：
      ENVFILE=<a,b,...>   脚本读的 env 文件名（按出现顺序去重）
      KERNEL=<Image|kernelfile|...>   内核加载用的名字
      DTB=<表达式>        DTB 加载路径表达式
      USES_SOC=<0|1>      是否用 $soc 选 console/串口
      LOADADDR=<地址>     脚本里写死的 load_addr（有则给）
退出码：0=解析成功；1=不是可识别的引导脚本；2=用法错
"""
import re
import struct
import sys

UIMAGE_MAGIC = 0x27051956


def read_script(path):
    d = open(path, "rb").read()
    if len(d) >= 72 and struct.unpack(">I", d[:4])[0] == UIMAGE_MAGIC:
        size = struct.unpack(">I", d[12:16])[0]
        body = d[64:64 + size]
        if len(body) < 8:
            raise ValueError("uImage 脚本体太短")
        n = struct.unpack(">I", body[:4])[0]       # mkimage script: 4B len + 4B 0
        return body[8:8 + n].decode("utf-8", "replace")
    txt = d.decode("utf-8", "replace")
    if "bootargs" not in txt and "booti" not in txt and "bootm" not in txt:
        raise ValueError("既不是 uImage 脚本，也不像 boot.cmd")
    return txt


def parse(txt):
    envs = []
    # 直接抓 `${prefix}<name>.txt` 与 `<name>.txt`（env import 两种写法都见过）
    for m in re.finditer(r"\$\{prefix\}([A-Za-z0-9_.\-]+\.txt)", txt):
        name = m.group(1)
        if name not in envs:
            envs.append(name)
    kernel = None
    if re.search(r"\$\{prefix\}\$\{kernelfile\}", txt):
        kernel = "kernelfile"
    m = re.search(r"load[^\n]*?\$\{prefix\}(Image|vmlinuz[A-Za-z0-9_.\-]*)", txt)
    if m:
        kernel = m.group(1)
    dtb = None
    m = re.search(r"\$\{prefix\}(dtb/[^\s]+)", txt)
    if m:
        dtb = m.group(1)
    # load_addr 可能按 soc 分多档；全部列出，别只取第一档误导人
    load_addrs = []
    for m in re.finditer(r"setenv\s+load_addr\s+\"?([0-9a-fA-Fx]+)\"?", txt):
        if m.group(1) not in load_addrs:
            load_addrs.append(m.group(1))
    return {
        "ENVFILE": ",".join(envs),
        "KERNEL": kernel or "",
        "DTB": dtb or "",
        "USES_SOC": "1" if re.search(r"\$\{?soc\}?|test\s+\$soc", txt) else "0",
        "LOADADDR": ",".join(load_addrs),
    }


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    try:
        txt = read_script(argv[1])
    except (OSError, ValueError) as e:
        print("✗ %s" % e, file=sys.stderr)
        return 1
    for k, v in parse(txt).items():
        print("%s=%s" % (k, v))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
