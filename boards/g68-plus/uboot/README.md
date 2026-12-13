# G68 Plus u-boot 载荷

## 产地与口径

- 源件：第三方 G68 飞牛固件 `fnos_Mainland-PE_arm_1.1.31_nsy-g68-plus_1353.img`（3.7 GiB，GPT 整盘）。
  **该镜像是别人个人适配的成品，不是本仓适配成果**；这里只取它的引导载荷作为硬件引导事实，
  与 K1/H88K/T68M 采用第三方 istoreos/u-boot 引导件是同一先例。其 DTS/rootfs/脚本一概不引入仓。
- 载荷：`g68-fnos-first32m.bin` = 源镜像前 32MiB 完整前缀件（含头部 GPT 区），共 33554432 字节。
  源镜像 p1 BOOT 从 32MiB 起，前 32MiB 是 idbloader + FIT 引导区（有效起点 LBA34=17408）。
  装配器按契约 `src_offset=17408` 自动切掉头部 GPT，切片 33537024 字节写进 `[17408, 32MiB)` 窗口——
  **与 K1/T68M 同款做法**（不是预切片：预切片会多 17408 字节溢出窗口）。

## 指纹

| 项 | sha256 |
|---|---|
| 完整 32MiB 前缀件（本文件 = `sha256_source`） | `7fb199974de3000a344a6c75a8b714e4ef98c590c976e51f2c8102334d22173c` |
| `[17408:]` 切片（喂进镜像 = `sha256`） | `7aa473bfac86aa7530de11398b2ac73decb479cc8cf9b54dc58351d5a0ec0646` |

> 装配器先校验完整件指纹（`sha256_source`），再按 `src_offset` 切片、校验切片指纹（`sha256`）。
> 2026-12-13 run 49119697090 / 49120175866 踩过：预切片 + 无 src_offset 会在装配阶段判红。

逐字节核对（镜像绝对偏移）：

| 魔数 | 位置 | 值 |
|---|---|---|
| GPT | 0x200 | `EFI PART` |
| RKNS | 0x8000 | `RKNS` |
| FIT | 0x800000 | `d0 0d fe ed` |

## 为什么 32MiB 窗口

同 K1/H88K/T68M：32MiB 前缀件整段覆盖引导区，window=33554432、offset=17408。
装配时 `payload-inject.py` 断言 GPT/RKNS/FIT 三魔数在位、镜像尺寸不变。
