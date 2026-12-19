# uboot/ — lubancat-4-v1（RK3588）U-Boot 源码配置

本目录**不再放任何预构建 U-Boot 二进制**。U-Boot 由 `common/build-uboot.sh lubancat-4-v1` 在本仓
用统一标准构建（RK3568 / RK3588 各一套）：

- 基线：主线 U-Boot `v2026.04`（与飞牛官方公开 `u-boot-rockchip-spi.bin` 同版本串口径）
- 底层：rkbin DDR TPL + BL31（`rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24.bin` /
  `rk3588_bl31_v1.56.elf`）
- 配置：`generic-rk3588_defconfig` + 本目录 `defconfig.fragment`
- 设备树：rockchip/rk3588-generic.dtb（generic；主线树内没有本板专用 U-Boot DTB 时的官方做法）
- 产物：`u-boot-rockchip.bin`（eMMC 标准件，RKNS@0x0 / FIT@0x7f8000；装配器封装到 [17408, window) 时前置 0x3c00 字节，落盘为 RKNS@0x8000 / FIT@0x800000）
  以及 `u-boot-rockchip-spi.bin`（SPI 变体，FIT@0x60000，供参考/SPI 启动）

`uboot/SHA256SUMS` 记录本目录源码配置件的自校验（由 `tools/uboot-lint.py --update` 生成）；
构建产物指纹由 CI artifact / `image-manifest.json` 记录，不进仓。
