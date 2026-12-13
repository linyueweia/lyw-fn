# G68 Plus u-boot 载荷

## 产地与口径

- 源件：第三方 G68 飞牛固件 `fnos_Mainland-PE_arm_1.1.31_nsy-g68-plus_1353.img`（3.7 GiB，GPT 整盘）。
  **该镜像是别人个人适配的成品，不是本仓适配成果**；这里只取它的引导载荷作为硬件引导事实，
  与 K1/H88K/T68M 采用第三方 istoreos/u-boot 引导件是同一先例。其 DTS/rootfs/脚本一概不引入仓。
- 载荷：`g68-fnos-first32m.bin` = 源镜像的 `[17408, 17408+32MiB)` 切片，共 33554432 字节。
  源镜像 p1 BOOT 从 32MiB 起，前 32MiB 是 idbloader + FIT 引导区（起点 LBA34=17408）。

## 指纹

| 项 | sha256 |
|---|---|
| 喂进镜像的字节（本文件，切片） | `24ab27e4abc2120e74f41629fd871b803b824003c3d8494ab712ccea3406c775` |
| 源镜像前缀 `[0, 17408+32MiB)` | `023da7cd74161a6c1a7703c834c03caac3face6172e348486f39d029fa78b8af` |

逐字节核对（镜像绝对偏移）：

| 魔数 | 位置 | 值 |
|---|---|---|
| GPT | 0x200 | `EFI PART` |
| RKNS | 0x8000 | `RKNS` |
| FIT | 0x800000 | `d0 0d fe ed` |

## 为什么 32MiB 窗口

同 K1/H88K/T68M：32MiB 前缀件整段覆盖引导区，window=33554432、offset=17408。
装配时 `payload-inject.py` 断言 GPT/RKNS/FIT 三魔数在位、镜像尺寸不变。
