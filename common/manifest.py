#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""manifest.py —— 装配清单（image-manifest.json）：装配**声称**做了什么。

为什么要有它
------------
四个板仓原先各自写一份 `verify-image.sh`，逐条断言「DTB 落盘了、fnEnv 键对了、
服务 mask 了」。问题是：那些断言与装配脚本是同一批人同一时刻写的，装配写错时
断言往往跟着错（H88K 的 board.json 内联副本 + 判据同源，一起漏掉 fan 段）。

清单把「装配声称的事实」做成数据，`common/image-gate.sh` 拿它去**独立重读镜像**
复核。声称与实况分开，才有对抗性。

清单只记「可复算的事实」：镜像尺寸/sha256、分区 PARTUUID、DTB sha256、env 文件名、
载荷 sha256。不记「我看过 env 内容」这种自说自话 —— 那由门禁自己挂载去看。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def partuuid(img: str, num: str) -> str:
    p = os.path.join(ROOT, "common", "gpt-fix.py")
    try:
        out = subprocess.run([sys.executable, p, "--print-partuuid", num, img],
                             capture_output=True, text=True, check=True).stdout
        return out.strip().splitlines()[0] if out.strip() else ""
    except Exception:
        return ""


def write(a) -> int:
    sys.path.insert(0, os.path.join(a.root, "common"))
    from board import load  # noqa: E402

    c = load(a.board, os.path.join(a.root, "boards"))
    dtb_path = os.path.join(a.out_dir or os.path.dirname(a.img), a.dtb_name)
    if not os.path.exists(dtb_path):
        dtb_path = a.img.replace(".img", "") and os.path.join(os.path.dirname(a.img), a.dtb_name)
    env_files = [x for x in (a.env_files or "").split(",") if x]
    m = {
        "schema": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "board": a.board,
        "model": c.get("model_name", c.get("name", "")),
        "soc": c.get("soc", ""),
        "image": os.path.basename(a.img),
        "image_size": os.path.getsize(a.img),
        "image_sha256": sha256(a.img),
        "dtb": {
            "name": a.dtb_name,
            "sha256": sha256(dtb_path) if os.path.exists(dtb_path) else "",
            "source": c.get("dtb", {}).get("dts", ""),
        },
        "env": {"files": env_files, "fdtfile": c.get("env", {}).get("fdtfile_prefix", "rockchip/") + a.dtb_name},
        "payload": {
            "sha256": a.payload_sha,
            "offset": c.get("payload", {}).get("offset", 17408),
            "window": c.get("payload", {}).get("window", 0),
            "inherit_base": bool(c.get("payload", {}).get("inherit_base", False)),
        },
        "partitions": {
            "p1_partuuid": partuuid(a.img, "1"),
            "p2_partuuid": partuuid(a.img, "2"),
        },
        "mask": c.get("assemble", {}).get("mask", []),
        "must_not_mask": c.get("assemble", {}).get("must_not_mask", []),
        "injected": [{"dst": i["dst"], "src": i["src"], "mode": str(i.get("mode", "0644"))}
                     for i in c.get("inject", []) or []],
        "enabled": [{"unit": i["unit"], "wants": i["wants"]} for i in c.get("enable", []) or []],
        "identity": {"renew_fs_uuid": bool(c.get("identity", {}).get("renew_fs_uuid", False)),
                     "renew_partuuid": str(c.get("identity", {}).get("renew_partuuid", ""))},
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    print(f"  ✓ {os.path.basename(a.out)}: {m['image']} ({m['image_size']} B) "
          f"dtb={m['dtb']['name']} p1={m['partitions']['p1_partuuid'][:8]}…")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write")
    w.add_argument("--img", required=True)
    w.add_argument("--board", required=True)
    w.add_argument("--root", default=ROOT)
    w.add_argument("--dtb-name", required=True)
    w.add_argument("--env-files", default="")
    w.add_argument("--payload-sha", default="")
    w.add_argument("--out", required=True)
    w.add_argument("--out-dir", default="")
    a = ap.parse_args()
    return write(a)


if __name__ == "__main__":
    sys.exit(main())
