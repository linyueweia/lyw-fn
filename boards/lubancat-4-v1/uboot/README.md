# uboot/ —— u-boot 载荷（装配用，零网络）

## lubancat4-first16m.bin（16MiB 盘前缀件）

| 项 | 值 |
|---|---|
| sha256（完整前缀件 = sha256_source） | `306ae3c20b35576a2cd9a5f8ff6cfcedfe85d1fb5e1bcde7840d446a59aa5b42` |
| sha256（[17408:] 切片 = 喂进镜像的字节） | `5c031302fcdd41727fec885643f8c78595c619e7524179470d33d63478be279b` |
| 注入 | `src_offset=17408`，`offset=17408`，`window=16777216` |
| 魔数自证 | GPT@512 ✓ / RKNS@0x8000 ✓ / FIT@0x800000 ✓ |

## 产地与构造（2026-12-14）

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

### 为什么不用 ophub / armbian 的引导件

第三方个人适配镜像按本仓口径只能当参考（G68 先例），引导链取野火
官方原厂件 —— 本 payload 的 DDR init（rk3588_ddr_lp4_1848M）与 loader
全部来自野火官方镜像，来源可追溯到一次可复核的拆包 + MD5。

## 验证链（用户口径：载荷必须百分百正确）

1. 源镜像 RKFW 壳 MD5 校验通过（工具回读内容一致）
2. 拆包件尺寸逐一与 RKAF item 表一致（MiniLoaderAll 476.4K / uboot 8M / boot 128M / rootfs 2G）
3. FlashData/FlashBoot 从 LDR 条目表提取（doff/dsize 与 rkimage info 输出一致）
4. idblock：SHA 重算一致 + 模板逐字节对照 + 权威工具解析回读
5. uboot.img：FIT magic `d00dfeed`，rkimage 解析出 uboot+ATF×3+OP-TEE+fdt
6. payload 三魔数（GPT/RKNS/FIT）在镜像口径位置全部在位
7. 布局与官方 parameter.txt 逐项核对（uboot@8MiB = FIT@0x800000 精确对应）
