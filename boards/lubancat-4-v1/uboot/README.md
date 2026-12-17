# uboot/ —— u-boot 载荷（装配用，零网络）

## lubancat4-first16m.bin（16MiB 盘前缀件）

| 项 | 值 |
|---|---|
| sha256（完整前缀件 = sha256_source） | `98474f532e449bd93f14e599c8ed9ac2a5ee3b5e7f0ae1a5b595dd65b87de0a5`（armbian 件） |
| sha256（[17408:] 切片 = 喂进镜像的字节） | `14daf61d5706f26dae3a9ecf75ccf46c33f0aeb4574beedf5e562d9522f320a2`（armbian 件） |
| 注入 | `src_offset=17408`，`offset=17408`，`window=16777216` |
| 魔数自证 | GPT@512 ✓ / RKNS@0x8000 ✓ / FIT@0x800000 ✓ |
| 引导件 | armbian 官方主线 U-Boot（SPL `2024.10-OpenWrt` / FIT 内 `2026.07_armbian`，实机验证通过） |

## 【重要】2026-12-17 实机纠正：引导链改用 armbian 官方主线 U-Boot

**原野火 BSP 引导件实测必崩**：飞牛基镜像自带 armbian 风格 boot.scr，把 fnEnv.txt
载到 `load_addr=0x9000000` 再 `env import -t`；野火 BSP U-Boot（`#jiawen`, 2017.09）
的 `0x9000000` 落在保留区，执行 boot.scr 即 `SError (esr 0xbe000011)`，串口全程取证：

```
U-Boot 2017.09-gce67cf027d-241224 #jiawen
Found U-Boot script /boot.scr → ## Executing script at 00500000
"Error" handler, esr 0xbe000011
x0=0x9000000  x2=0x97(fnEnv.txt 151B)  x4="lfile=vm"(kernelfile=vmlinuz 片段)
```

根因是**引导件内存布局与 armbian boot.scr 不兼容**，不是 DTS/内核/fnEnv 问题。
boot.scr 里 load_addr 写死，改 fnEnv 无效，只能换引导件。注意野火官方
refs_boot.scr 自己也用 `env import`，说明野火 U-Boot 支持该命令——冲突的是地址。

**修复实证**：换 armbian 官方 LubanCat-4 主线 U-Boot（SPL `2024.10-OpenWrt` /
FIT 内 `2026.07_armbian`）后，同一张 TF 卡、同一 boot.scr/fnEnv/内核/DTB，
只换引导区（GPT 与 p1/p2 数据不动），2026-12-17 实机从 TF 卡启动成功：

```
U-Boot SPL 2024.10-OpenWrt → Booting using the fdt blob → Starting kernel ...
systemd: boot.mount / led-set / pwm-fancontrol / maligpu-fw-symlink /
        dpdk / containerd / libvirtd / smbd / ssh 全 OK
Hostname: trim / Acquiring IP... / trim login:        ← fnOS 完整起来
```

写入窗口 `[17408, 16MiB)`，尾部全 0x00 填充；`[17408:]` 有效字节与实机写段
逐字节相等，`image-gate` 三魔数断言保持成立。

## 产地与构造（2026-12-14，野火件已被上节取代，留档参考）

**唯一来源**：野火官方 Debian12 镜像
`lubancat-rk3588-debian12-lite-20260904_update.img`（2,282,685,002 B），
RKFW 壳内嵌 RKAF 包（`rkimage.py` 拆包，**壳级 MD5 校验通过**
`e54e7694f5f89d839b09a7bfce23fd49 — matches the content`）。

拆包件与拼装：

```
[0, 17408)      GPT 前缀区（按官方 parameter.txt 构造：uboot 8MiB@8MiB /
                boot 128MiB@16MiB / rootfs grow@144MiB，含官方 uuid；
                CRC 自检通过。装配从 17408 注入，此区不写入镜像，
                仅保证前缀件格式完整 —— 独立烧卡时分区表也是对的）
[32768, ~)      RKNS idblock v2（sector 64）
[8MiB, 16MiB)   uboot.img（FIT，8MiB 恰好填满官方 uboot 分区）
```

### RKNS idblock 构造细节（逐字段可复核）

- 数据段：LDR 容器（MiniLoaderAll.bin）中提取的
  `FlashData`（rk3588_ddr_lp4_1848M，75776 B = 148 blocks）
  与 `FlashBoot`（loader，239616 B = 468 blocks）
- 头 120B：照抄仓内 dc-a588 payload 的 RKNS 头（同为 RK3588 代际
  idblock v2，`RKNS` magic / nimage=2 / hash=SHA-256，逐字段对照）
- 条目 88B ×2：off/size（512B 块）+ 地址 0xFFFFFFFF + 序号 +
  **SHA-256(数据段) 按本板数据重算**（dc-a588 教训：hash 必须随数据重算）
- 双重验证：① 条目内 SHA-256 与数据重算一致；② 与 dc-a588 模板逐字节 diff
  （差异仅在 size/hash 预期位）；③ `rkimage.py info` 权威解析回读
  "ID block v2 — 2 images, DDR init (TPL) 74.0 KB + loader (SPL) 234.0 KB"

### 关于"为什么改用 armbian 引导件"（原决策已被实机推翻）

初版曾按本仓"引导链取野火官方原厂件、不用第三方/ophub/armbian 引导件"
的原则（G68 先例）选定野火 BSP 件，理由见上方 2026-12-14 留档。但 2026-12-17
真板上电证明该决策在本板**不成立**：野火 BSP U-Boot 与飞牛基镜像自带的
armbian boot.scr 内存布局冲突，必崩 SError（见开头取证）。

本仓"第三方个人适配镜像只能当参考"的红线针对的是**来源不可追溯的个人改包**；
本次采用的 armbian 官方 LubanCat-4 引导件是**上游官方件、来源可追溯**（SPL
`2024.10-OpenWrt`，FIT 内 `2026.07_armbian`，从 armbian 官方镜像提取，
sha256 钉死），且是唯一能让飞牛基镜像 armbian boot.scr 正常引导的引导链，
已实机验证。故本板破例采用 armbian 官方引导链，偏离理由完整留档于此。

## 验证链（用户口径：载荷必须百分百正确）

1. 源镜像 RKFW 壳 MD5 校验通过（工具回读内容一致）
2. 拆包件尺寸逐一与 RKAF item 表一致（MiniLoaderAll 476.4K / uboot 8M / boot 128M / rootfs 2G）
3. FlashData/FlashBoot 从 LDR 条目表提取（doff/dsize 与 rkimage info 输出一致）
4. idblock：SHA 重算一致 + 模板逐字节对照 + 权威工具解析回读
5. uboot.img：FIT magic `d00dfeed`，rkimage 解析出 uboot+ATF×3+OP-TEE+fdt
6. payload 三魔数（GPT/RKNS/FIT）在镜像口径位置全部在位
7. 布局与官方 parameter.txt 逐项核对（uboot@8MiB = FIT@0x800000 精确对应）
