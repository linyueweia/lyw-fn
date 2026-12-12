# uboot/ — K1（RK3568B2）u-boot 前 32MiB 全量前缀件

## k1-ki-first32m.bin

产地：`linyueweia/lyw-kf` @`7123a384ecc2983bc89c6eaafdd37d631510def3` 的
`uboot/k1-ki-first32m.bin`（2026-12-12 搬进本仓；旧仓已于 2026-12-12 删库）。

- **全量前缀件**：文件头是原盘 GPT 区，有效载荷是 `[17408:]` 切片
- 整份 sha256 = `cca4477c…`（契约 `[payload].sha256_source`）
- `[17408:]` 切片 sha256 = `dec3a9c0…`（契约 `[payload].sha256` + `src_offset = 17408`）
- 注入目标：官方 fnOS 基镜像 `[17408, 17408+32MiB)`
- 能力核对（字符串在位）：`RKNS@0x8000`、`FIT@0x800000`
