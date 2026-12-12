# uboot/ — H88K（RK3588）u-boot 前 32MiB 载荷

## h88k-istoreos2025-first32m.bin

产地：`linyueweia/lyw-hk` @`93be51cf8a0b931133bb9034e8108d45b31444fc` 的
`uboot/h88k-istoreos2025-first32m.bin`（2026-12-12 搬进本仓；旧仓已于 2026-12-12 删库）。

- 大小 33537024 B —— 恰好等于 32MiB 窗口，不需要 trim/pad
- sha256 = `7749c9b6…`（整份；无 `src_offset`，契约 `[payload].sha256` 即整份哈希）
- 注入目标：官方 fnOS 基镜像 `[17408, 17408+32MiB)`
- 能力核对（字符串在位）：`RKNS@0x8000`、`FIT@0x800000`
- 注：目录里早先那条 `h88k-vendor-first32m.bin` 的 SHA256SUMS 记录是别的件，
  与契约无关，已按实件改正（2026-12-12）
