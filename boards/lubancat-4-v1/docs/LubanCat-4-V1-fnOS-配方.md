# LubanCat-4 V1（RK3588S）—— 飞牛官方适配流程记录

按 `docs/标准适配流程.md` 留档；关键决策与实机取证见 `docs/README.md`。

## 1. 原厂取证
- 板级真值：野火官方 Debian 镜像 p1 `/dtb/rk3588s-lubancat-4-v1.dtb`（vendor 6.1.99）
- 归档：`refs/`（`refs_rk3588s-lubancat-4-v1.dtb`、`refs_rk3588s-lubancat-4.dtb`、factory dts、boot.scr），指纹 `refs/SHA256SUMS`，说明 `refs/README.md`

## 2. 板级 DTS
- 源：`dts/rk3588s-lubancat-4-v1.dts`（include 飞牛树 `rk3588s-lubancat-4.dts` + `rk3588-vngpu.dtsi` + `rk3588-vgnpu-supply.dtsi` + `dts/fnos-display.dtsi`）
- 板级差异：model/compatible、chosen、msata 决策（sata0 okay + pcie2x1l2 disabled）、gmac1 delay 沿用树值、ES8388 模拟音频（i2c7@11 + i2s0_8ch）、风扇 PWM 改 20kHz
- 加速器：GPU/NPU/VPU/RGA/JPEG/AV1 全量覆盖；NPU 供电域 `domain-supply` 与 `fcs,suspend-voltage-selector` 实机修复

## 3. 契约与 U-Boot
- 契约：`board.toml`（标准 A 自建 U-Boot，`generic-rk3588_defconfig`）
- `[board_json]`：`assets/board.json`（LED/风扇/NPU）；`[rknn].core_mask = "all"`

## 4. 门禁
- `gates/dts-gate.sh`（身份 / 挂根 / 加速器 / msata 成对 / LED/风扇 / 实机修复防回归，带 `--selftest`）
- 全量覆盖：`tools/dts-coverage.py` + `common/build-dtb.sh`

## 5. 验收
- TF 卡实机启动到 `trim login:`，详见 `docs/README.md`「实机验证状态」


## 2026-12-21 硬件事实补齐

- 板载红外接收：原厂 DTS 用 `rockchip,remotectl-pwm`（pwm7m0，GPIO0_PC0），飞牛 6.18 树无该 BSP 驱动；本仓在 DTS 增加 `gpio-ir-receiver` 节点接同一引脚（`gpio0 RK_PC0 GPIO_ACTIVE_LOW`，pinctrl 上拉），按键映射由 rc-core / 用户态 `ir-keytable` 加载。原厂三条 NEC 用户码表见 `refs/refs_rk3588s-lubancat-4-v1.factory.dts` pwm@febd0030。
