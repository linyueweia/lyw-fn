# NSY G68 Plus（RK3568）—— 飞牛官方适配流程记录

按 `docs/标准适配流程.md` 留档；完整板级说明见 `docs/README.md`。

## 1. 原厂取证
- 原厂 SPI 真值 DTS：`refs/rk3568-nsy-g68-plus.dts.factory-spi`（板级事实来源）
- 对照 DTB：`refs/rk3568-nsy-g68-plus.dtb.fnos-ref`（只对照，不装配）
- 指纹：`refs/SHA256SUMS`；来源边界：`refs/README.md`

## 2. 板级 DTS
- 源：`dts/rk3568-nsy-g68-plus.dts`（飞牛 `unifreq/linux-6.18.y` 树自带同板 DTS）
- 标准 B：`rk3568.dtsi` + `DT_ENABLE_NPU` + `rk3568-ip.dtsi` + `rk3568-ip-rk809.dtsi`
- 事实：双 RGMII（gmac0 经 RTL8367S DSA 五口交换、gmac1 真 PHY）、PCIe×3（MT7916）、`led-power`（GPIO0_PC4）、serial2 1500000n8

## 3. 契约与 U-Boot
- 契约：`board.toml`（标准 A：仓内自建 U-Boot，`generic-rk3568_defconfig`）
- `[board_json]`：`assets/board.json`（model + led-power）
- `[rknn]`：`omit_reason`（RK3568 单核无钉核对象）

## 4. 门禁
- `gates/dts-gate.sh`（身份 / 无 bootargs / 双网口 / DSA / PCIe / 灯，带 `--selftest`）
- 全量覆盖：`tools/dts-coverage.py` + `common/build-dtb.sh`

## 5. 验收
- 静态门禁全绿；DTB 离线编译通过；实机结果记录在 `docs/README.md`
