# uboot/ — T68M（RK3568）u-boot 前 32MiB 全量前缀件

## lyw-istoreos-first32m.bin

产地：`linyueweia/xck-nas` @`76bc4b67296cd261083a50ff616643dbf221954a` 的
`uboot/lyw-istoreos-first32m.bin`（2026-12-12 搬进本仓；旧仓已于 2026-12-12 删库）。

- **全量前缀件**：文件头是原盘 GPT 区，有效载荷是 `[17408:]` 切片
- U-Boot 2025.10-OpenWrt / ddr-v1.23，`boot_targets` 已是 mmc 优先，含 `fdt_fixup_memory`
- 整份 sha256 = `c7d0dd7b…`（契约 `[payload].sha256_source`）
- `[17408:]` 切片 sha256 = `603b9698…`（契约 `[payload].sha256` + `src_offset = 17408`）
- 弃用飞牛官方 2026.04-TRIM：RK3568 上跑不完全链路（实测 `booti` 后无输出）
